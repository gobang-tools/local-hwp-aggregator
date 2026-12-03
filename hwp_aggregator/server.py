"""Pure-Python localhost HTTP server for HWP/HWPX Form Aggregator & Normalizer (zero external deps)."""
from __future__ import annotations

import base64
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote, unquote, urlparse
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.hancom_bridge import get_hancom_status, open_in_hancom
from hwp_aggregator.hwp5_reader import HwpParseError, read_hwp5_bytes
from hwp_aggregator.hwpx_engine import (
    HwpxFormatError,
    build_canonical_hwpx,
    merge_departments_to_book_hwpx,
    normalize_hwpx_bytes,
    read_hwpx_bytes,
    verify_hwpx_bytes,
)
from hwp_aggregator.models import DocumentModel, NormalizeReport
from hwp_aggregator.normalizer import normalize_document
from hwp_aggregator.org_presets import get_org_presets, sort_items_by_org_order
from hwp_aggregator.profiles import extract_profile_from_document, get_builtin_presets
from hwp_aggregator.xlsx_report import build_audit_xlsx_bytes
from scripts.build_demo_samples import build_demo_documents, build_division_demo_documents

WEB_DIR = ROOT / "web"
OUTPUTS_DIR = ROOT / "outputs"
MAX_JSON_BYTES = 64 * 1024 * 1024

_SAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _safe_name(name: str, fallback: str = "document") -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", (name or "").strip()).strip(".")
    return cleaned or fallback


def _parse_input_document(name: str, raw: bytes) -> tuple[DocumentModel, bytes | None]:
    low = name.lower()
    if low.endswith(".hwpx"):
        return read_hwpx_bytes(raw, filename=name), raw
    if low.endswith(".hwp"):
        return read_hwp5_bytes(raw, filename=name), None
    # Sniff magic bytes
    if raw.startswith(b"PK\x03\x04"):
        return read_hwpx_bytes(raw, filename=name), raw
    if raw.startswith(b"\xD0\xCF\x11\xE0"):
        return read_hwp5_bytes(raw, filename=name), None
    raise HwpParseError(f"지원하지 않는 파일 형식입니다(.hwp 또는 .hwpx만 지원): {name}")


def _guess_dept_name(filename: str) -> str:
    stem = Path(filename).stem
    # Try patterns like "01_기획조정실_2027업무보고" or "2. ..._(부서명)"
    m = re.search(r"_\(([^)]+)\)$", stem)
    if m and m.group(1) != "부서명":
        return m.group(1)
    parts = [p for p in re.split(r"[_\-]+", stem) if p and not p.isdigit() and "업무보고" not in p and "양식" not in p]
    return parts[0] if parts else stem[:24]


def _serialize_doc_preview(doc: DocumentModel, report: NormalizeReport) -> dict:
    """Serialize DocumentModel blocks alongside matched auto-fix/warning highlights for A4 preview."""
    issues_by_loc: dict[str, list[dict]] = {}
    for it in report.issues:
        issues_by_loc.setdefault(it.location, []).append(it.to_dict())

    blocks_out: list[dict] = []
    for b in doc.blocks:
        if b.kind == "paragraph" and b.paragraph is not None:
            p = b.paragraph
            blocks_out.append({
                "kind": "paragraph",
                "role": p.role,
                "align": p.align,
                "text": p.text,
                "runs": [r.to_dict() for r in p.runs],
                "location": p.location,
                "issues": issues_by_loc.get(p.location, []),
            })
        elif b.kind == "table" and b.table is not None:
            t = b.table
            rows_out: list[list[dict]] = []
            for r in range(t.rows):
                if t.is_divider_row(r):
                    continue
                row_cells: list[dict] = []
                for c in t.row_cells(r):
                    cell_issues: list[dict] = []
                    for cp in c.paragraphs:
                        cell_issues.extend(issues_by_loc.get(cp.location, []))
                    row_cells.append({
                        "row": c.row,
                        "col": c.col,
                        "row_span": c.row_span,
                        "col_span": c.col_span,
                        "is_header": c.is_header,
                        "paragraphs": [
                            {
                                "role": cp.role,
                                "text": cp.text,
                                "runs": [rn.to_dict() for rn in cp.runs],
                            }
                            for cp in c.paragraphs
                        ],
                        "issues": cell_issues,
                    })
                if row_cells:
                    rows_out.append(row_cells)
            blocks_out.append({
                "kind": "table",
                "index": t.index,
                "rows": t.rows,
                "cols": t.cols,
                "location": t.location,
                "grid_rows": rows_out,
            })
    return {"blocks": blocks_out}


def _process_payload(payload: dict) -> tuple[list[tuple[NormalizeReport, bytes | None]], dict]:
    files = payload.get("files") or []
    if not files:
        raise ValueError("분석할 부서 파일(.hwp/.hwpx)이 없습니다.")
    preset_id = str(payload.get("preset_id") or "public_report_standard")
    custom_rules = payload.get("custom_rules") or None
    custom_profile = payload.get("custom_profile") or None
    options = payload.get("options") or {}
    use_fixed_space = bool(options.get("use_fixed_space", True))
    font_compat_mode = str(options.get("font_compat_mode") or "legacy_mixed_hft")
    normalize_spacers = bool(options.get("normalize_spacers", False))
    auto_fit_two_lines = bool(options.get("auto_fit_two_lines", False))
    convert_eumseumche = bool(options.get("convert_eumseumche", True))
    body_ls_opt = options.get("body_line_spacing")
    table_ls_opt = options.get("table_line_spacing")
    body_line_spacing = int(body_ls_opt) if isinstance(body_ls_opt, (int, float)) else None
    table_line_spacing = int(table_ls_opt) if isinstance(table_ls_opt, (int, float)) else None
    accepted_suggestions = payload.get("accepted_suggestions") or []

    results: list[tuple[NormalizeReport, bytes | None]] = []
    for item in files:
        name = str(item.get("name") or "untitled.hwpx")
        dept_name = str(item.get("dept_name") or "").strip() or _guess_dept_name(name)
        raw_b64 = item.get("content_b64") or ""
        raw_bytes = base64.b64decode(raw_b64)
        doc, orig_hwpx = _parse_input_document(name, raw_bytes)
        rep = normalize_document(
            doc,
            dept_name=dept_name,
            preset_id=preset_id,
            custom_rules=custom_rules,
            custom_profile=custom_profile,
            body_line_spacing=body_line_spacing,
            table_line_spacing=table_line_spacing,
            use_fixed_space=use_fixed_space,
            font_compat_mode=font_compat_mode,
            normalize_spacers=normalize_spacers,
            auto_fit_two_lines=auto_fit_two_lines,
            convert_eumseumche=convert_eumseumche,
            accepted_suggestions=accepted_suggestions,
        )
        results.append((rep, orig_hwpx))

    return results, options


def _build_normalized_hwpx_for_item(
    rep: NormalizeReport,
    orig_hwpx: bytes | None,
    *,
    font_compat_mode: str = "legacy_mixed_hft",
) -> bytes:
    if orig_hwpx is not None:
        return normalize_hwpx_bytes(orig_hwpx, rep, font_compat_mode=font_compat_mode)
    return build_canonical_hwpx(rep.normalized_doc, title=rep.dept_name, font_compat_mode=font_compat_mode)


class AggregatorHandler(BaseHTTPRequestHandler):
    server_version = "HwpFormAggregator/0.1"

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass  # Keep stdout clean

    def _send_json(self, code: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_binary(self, code: int, data: bytes, content_type: str, filename: str) -> None:
        encoded = quote(filename)
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f"attachment; filename=\"download\"; filename*=UTF-8''{encoded}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > MAX_JSON_BYTES:
            raise ValueError(f"요청 크기가 허용 범위(1B~64MB)를 벗어났습니다: {length}")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True, "service": "local-hwp-aggregator"})
            return
        if path == "/api/hancom-status":
            self._send_json(HTTPStatus.OK, get_hancom_status())
            return
        if path == "/api/presets":
            presets = get_builtin_presets()
            self._send_json(
                HTTPStatus.OK,
                {
                    "presets": [p.to_dict() for p in presets.values()],
                    "default_preset_id": "public_report_standard",
                },
            )
            return
        if path == "/api/org-presets":
            self._send_json(HTTPStatus.OK, {"org_presets": get_org_presets()})
            return

        # Static web assets
        rel = "index.html" if path == "/" else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in target.parents or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/demo-samples":
                demos = build_demo_documents()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "files": [
                            {
                                "dept_name": dept,
                                "name": fname,
                                "content_b64": base64.b64encode(raw).decode("ascii"),
                                "bytes": len(raw),
                            }
                            for dept, fname, raw in demos
                        ]
                    },
                )
                return

            if path == "/api/demo-division":
                demos = build_division_demo_documents()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "division_id": "planning_hq",
                        "preset_id": "public_report_planning",
                        "files": [
                            {
                                "dept_name": dept,
                                "name": fname,
                                "content_b64": base64.b64encode(raw).decode("ascii"),
                                "bytes": len(raw),
                            }
                            for dept, fname, raw in demos
                        ],
                    },
                )
                return

            payload = self._read_json_body()

            if path == "/api/sort-by-org":
                division_id = str(payload.get("division_id") or "")
                items = list(payload.get("files") or [])
                sorted_res = sort_items_by_org_order(
                    items,
                    division_id,
                    set_canonical_name=lambda it, canon: it.__setitem__("dept_name", canon),
                )
                self._send_json(HTTPStatus.OK, sorted_res)
                return

            if path == "/api/extract-template-profile":
                name = str(payload.get("name") or "custom_template.hwpx")
                raw = base64.b64decode(payload.get("content_b64") or "")
                doc, _ = _parse_input_document(name, raw)
                prof = extract_profile_from_document(doc)
                self._send_json(HTTPStatus.OK, {"profile": prof.to_dict()})
                return

            if path == "/api/analyze":
                results, _opts = _process_payload(payload)
                items_out = []
                for rep, _orig_hwpx in results:
                    summary = rep.to_summary_dict()
                    summary["preview"] = _serialize_doc_preview(rep.normalized_doc, rep)
                    items_out.append(summary)
                self._send_json(HTTPStatus.OK, {"departments": items_out})
                return

            if path == "/api/export-single":
                results, opts = _process_payload(payload)
                font_compat_mode = str(opts.get("font_compat_mode") or "legacy_mixed_hft")
                idx = int(payload.get("target_index", 0))
                rep, orig_hwpx = results[idx]
                out_bytes = _build_normalized_hwpx_for_item(rep, orig_hwpx, font_compat_mode=font_compat_mode)
                v = verify_hwpx_bytes(out_bytes, expected_font_compat_mode=font_compat_mode)
                if not v["ok"]:
                    raise HwpxFormatError("; ".join(v["errors"]))
                fname = f"{_safe_name(rep.dept_name)}_양식통일.hwpx"
                self._send_binary(HTTPStatus.OK, out_bytes, "application/hwp+zip", fname)
                return

            if path == "/api/export-merged":
                results, opts = _process_payload(payload)
                font_compat_mode = str(opts.get("font_compat_mode") or "legacy_mixed_hft")
                reports = [r for r, _ in results]
                merged_bytes = merge_departments_to_book_hwpx(
                    reports,
                    report_title=str(opts.get("report_title") or "2027년도 본사부서 업무보고"),
                    report_date=str(opts.get("report_date") or "2026. 12."),
                    division_name=str(opts.get("division_name") or "소관부서 취합본"),
                    font_compat_mode=font_compat_mode,
                )
                v = verify_hwpx_bytes(merged_bytes, expected_font_compat_mode=font_compat_mode)
                if not v["ok"]:
                    raise HwpxFormatError("; ".join(v["errors"]))
                fname = f"{_safe_name(str(opts.get('report_title') or '업무보고_전체합본'))}.hwpx"
                self._send_binary(HTTPStatus.OK, merged_bytes, "application/hwp+zip", fname)
                return

            if path == "/api/export-report-xlsx":
                results, _opts = _process_payload(payload)
                xlsx_bytes = build_audit_xlsx_bytes([r for r, _ in results])
                self._send_binary(
                    HTTPStatus.OK,
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "부서별_양식검수_리포트.xlsx",
                )
                return

            if path == "/api/export-zip":
                results, opts = _process_payload(payload)
                font_compat_mode = str(opts.get("font_compat_mode") or "legacy_mixed_hft")
                reports = [r for r, _ in results]
                merged_bytes = merge_departments_to_book_hwpx(
                    reports,
                    report_title=str(opts.get("report_title") or "2027년도 본사부서 업무보고"),
                    report_date=str(opts.get("report_date") or "2026. 12."),
                    division_name=str(opts.get("division_name") or "소관부서 취합본"),
                    font_compat_mode=font_compat_mode,
                )
                xlsx_bytes = build_audit_xlsx_bytes(reports)

                zbuf = io.BytesIO()
                with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("00_전체합본_업무보고.hwpx", merged_bytes)
                    zf.writestr("00_부서별_양식검수_리포트.xlsx", xlsx_bytes)
                    for i, (rep, orig_hwpx) in enumerate(results, 1):
                        b = _build_normalized_hwpx_for_item(rep, orig_hwpx, font_compat_mode=font_compat_mode)
                        zf.writestr(f"부서별_통일본/{i:02d}_{_safe_name(rep.dept_name)}_통일본.hwpx", b)
                self._send_binary(HTTPStatus.OK, zbuf.getvalue(), "application/zip", "부서양식_취합_통일패키지.zip")
                return

            if path == "/api/open-in-hancom":
                results, opts = _process_payload(payload)
                font_compat_mode = str(opts.get("font_compat_mode") or "legacy_mixed_hft")
                mode = str(payload.get("mode") or "merged")
                OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                if mode == "single":
                    idx = int(payload.get("target_index", 0))
                    rep, orig_hwpx = results[idx]
                    hwpx_bytes = _build_normalized_hwpx_for_item(rep, orig_hwpx, font_compat_mode=font_compat_mode)
                    out_path = OUTPUTS_DIR / f"{stamp}_{_safe_name(rep.dept_name)}_통일본.hwpx"
                else:
                    reports = [r for r, _ in results]
                    hwpx_bytes = merge_departments_to_book_hwpx(
                        reports,
                        report_title=str(opts.get("report_title") or "2027년도 본사부서 업무보고"),
                        report_date=str(opts.get("report_date") or "2026. 12."),
                        division_name=str(opts.get("division_name") or "소관부서 취합본"),
                        font_compat_mode=font_compat_mode,
                    )
                    out_path = OUTPUTS_DIR / f"{stamp}_전체합본_업무보고.hwpx"

                v = verify_hwpx_bytes(hwpx_bytes, expected_font_compat_mode=font_compat_mode)
                if not v["ok"]:
                    raise HwpxFormatError("; ".join(v["errors"]))
                out_path.write_bytes(hwpx_bytes)
                launch = open_in_hancom(out_path, allowed_dir=OUTPUTS_DIR)
                self._send_json(HTTPStatus.OK, {"saved_path": str(out_path), "verify": v, "hancom": launch})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except (ValueError, HwpParseError, HwpxFormatError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"서버 처리 오류: {exc}"})


def create_server(host: str = "127.0.0.1", port: int = 8040) -> ThreadingHTTPServer:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    return ThreadingHTTPServer((host, port), AggregatorHandler)


def main() -> None:
    port = int(os.environ.get("HWP_AGG_PORT", "8040"))
    srv = create_server("127.0.0.1", port)
    print(f"HWP/HWPX 양식 통일·취합기 실행 중: http://127.0.0.1:{srv.server_address[1]}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()

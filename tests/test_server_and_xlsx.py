"""End-to-end HTTP server & Excel (.xlsx) audit report tests."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import sys
import threading
from urllib.request import ProxyHandler, Request, build_opener
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.server import create_server
from tests.test_hwp5_reader import build_synthetic_hwp5_bytes

_NO_PROXY_OPENER = build_opener(ProxyHandler({}))


def _req(url: str, data: dict | None = None) -> tuple[int, dict, bytes]:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(url, data=body, headers=headers, method="POST" if data is not None else "GET")
    with _NO_PROXY_OPENER.open(req, timeout=15) as resp:
        return resp.status, dict(resp.headers), resp.read()


def test_server_endpoints_and_exports() -> None:
    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        st, _, b = _req(f"{base}/api/health")
        assert st == 200
        assert json.loads(b)["ok"] is True

        st, _, b = _req(f"{base}/api/presets")
        assert st == 200
        assert len(json.loads(b)["presets"]) >= 2

        st, _, b = _req(f"{base}/api/demo-samples", {})
        assert st == 200
        demo_files = json.loads(b)["files"]
        assert len(demo_files) == 3

        payload = {
            "preset_id": "public_report_standard",
            "files": demo_files,
            "options": {"use_fixed_space": True, "report_title": "테스트 합본"},
        }

        st, _, b = _req(f"{base}/api/analyze", payload)
        assert st == 200
        analyzed = json.loads(b)
        assert len(analyzed["departments"]) == 3
        assert all(d["auto_fixed_count"] > 0 for d in analyzed["departments"])

        st, _, single_bytes = _req(f"{base}/api/export-single", {**payload, "target_index": 0})
        assert st == 200
        assert single_bytes.startswith(b"PK\x03\x04")

        st, _, merged_bytes = _req(f"{base}/api/export-merged", payload)
        assert st == 200
        assert merged_bytes.startswith(b"PK\x03\x04")

        st, _, xlsx_bytes = _req(f"{base}/api/export-report-xlsx", payload)
        assert st == 200
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
            names = set(zf.namelist())
            assert {"xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"}.issubset(names)
            s1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            assert "기획조정실" in s1
            assert "재무관리실" in s1

        st, _, zip_bytes = _req(f"{base}/api/export-zip", payload)
        assert st == 200
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            znames = set(zf.namelist())
            assert "00_전체합본_업무보고.hwpx" in znames
            assert "00_부서별_양식검수_리포트.xlsx" in znames
            assert any("기획조정실" in n for n in znames)

        synth_hwp = build_synthetic_hwp5_bytes()
        st, _, prof_b = _req(
            f"{base}/api/extract-template-profile",
            {"name": "synthetic_template.hwp", "content_b64": base64.b64encode(synth_hwp).decode("ascii")},
        )
        assert st == 200
        assert json.loads(prof_b)["profile"]["preset_id"] == "custom_extracted"
    finally:
        srv.shutdown()
        srv.server_close()

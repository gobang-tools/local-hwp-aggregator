"""Windows batch converter: .hwp -> .hwpx via Hancom COM, then normalize & merge into 1 book."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.hancom_bridge import convert_hwp_to_hwpx_windows
from hwp_aggregator.hwp5_reader import read_hwp5_bytes
from hwp_aggregator.hwpx_engine import build_canonical_hwpx, merge_departments_to_book_hwpx, normalize_hwpx_bytes, read_hwpx_bytes
from hwp_aggregator.normalizer import normalize_document
from hwp_aggregator.xlsx_report import build_audit_xlsx_bytes


def main() -> int:
    ap = argparse.ArgumentParser(description="부서 한글 파일 일괄 서식 통일 및 취합 (CLI)")
    ap.add_argument("input_dir", help="부서 .hwp/.hwpx 파일이 들어 있는 폴더")
    ap.add_argument("--out-dir", default=str(ROOT / "outputs" / "batch"), help="출력 폴더")
    ap.add_argument("--preset", default="public_report_standard", help="프리셋 ID")
    ap.add_argument("--title", default="2027년도 본사부서 업무보고", help="합본 제목")
    ap.add_argument("--use-com", action="store_true", help="Windows 한컴 COM으로 .hwp를 먼저 .hwpx 변환")
    args = ap.parse_args()

    in_dir = Path(args.input_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    files = sorted([*in_dir.glob("*.hwp"), *in_dir.glob("*.hwpx")])
    if not files:
        print(f"입력 파일이 없습니다: {in_dir}")
        return 1

    reports = []
    for p in files:
        raw_hwpx = None
        if p.suffix.lower() == ".hwp" and args.use_com:
            conv_path = out_dir / "_converted_hwpx" / f"{p.stem}.hwpx"
            res = convert_hwp_to_hwpx_windows(p, conv_path)
            if res.get("converted"):
                raw_hwpx = conv_path.read_bytes()
                doc = read_hwpx_bytes(raw_hwpx, filename=p.name)
            else:
                doc = read_hwp5_bytes(p.read_bytes(), filename=p.name)
        elif p.suffix.lower() == ".hwpx":
            raw_hwpx = p.read_bytes()
            doc = read_hwpx_bytes(raw_hwpx, filename=p.name)
        else:
            doc = read_hwp5_bytes(p.read_bytes(), filename=p.name)

        rep = normalize_document(doc, dept_name=p.stem, preset_id=args.preset)
        reports.append(rep)
        out_bytes = normalize_hwpx_bytes(raw_hwpx, rep) if raw_hwpx else build_canonical_hwpx(rep.normalized_doc, title=p.stem)
        (out_dir / f"{p.stem}_통일.hwpx").write_bytes(out_bytes)
        print(f"[{rep.status}] {p.name}: 교정 {rep.auto_fixed_count}건 / 경고 {rep.warning_count}건")

    merged = merge_departments_to_book_hwpx(reports, report_title=args.title)
    (out_dir / "00_전체합본.hwpx").write_bytes(merged)
    (out_dir / "00_검수리포트.xlsx").write_bytes(build_audit_xlsx_bytes(reports))
    print(f"완료: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

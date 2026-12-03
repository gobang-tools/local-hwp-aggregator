"""Unit tests for HWPX surgical normalization, HWP->HWPX rebuild, multi-dept merger, and verifier."""
from __future__ import annotations

import io
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.hwp5_reader import read_hwp5_bytes
from hwp_aggregator.hwpx_engine import (
    build_canonical_hwpx,
    merge_departments_to_book_hwpx,
    normalize_hwpx_bytes,
    read_hwpx_bytes,
    verify_hwpx_bytes,
)
from hwp_aggregator.normalizer import normalize_document
from hwp_aggregator.profiles import CANONICAL_FONTS
from scripts.build_demo_samples import build_demo_documents
from tests.test_hwp5_reader import build_synthetic_hwp5_bytes


def test_hwp5_normalizes_and_rebuilds_to_valid_hwpx() -> None:
    doc = read_hwp5_bytes(build_synthetic_hwp5_bytes(), filename="sample.hwp")
    rep = normalize_document(doc, dept_name="기획조정실", preset_id="public_report_standard")
    assert len(rep.normalized_doc.blocks) >= 1
    hwpx_bytes = build_canonical_hwpx(rep.normalized_doc, title="기획조정실")
    v = verify_hwpx_bytes(hwpx_bytes, allowed_fonts=CANONICAL_FONTS)
    assert v["ok"] is True, v["errors"]

    doc2 = read_hwpx_bytes(hwpx_bytes, filename="rebuilt.hwpx")
    assert "2027년 추진계획" in doc2.plain_text()


def test_surgical_hwpx_normalization_and_3dept_book_merge() -> None:
    demos = build_demo_documents()
    reports = []
    for dept, fname, raw_hwpx in demos:
        doc = read_hwpx_bytes(raw_hwpx, filename=fname)
        rep = normalize_document(doc, dept_name=dept, preset_id="public_report_standard")
        reports.append(rep)

        norm_hwpx = normalize_hwpx_bytes(raw_hwpx, rep)
        v = verify_hwpx_bytes(norm_hwpx, allowed_fonts=CANONICAL_FONTS)
        assert v["ok"] is True, v["errors"]
        doc_after = read_hwpx_bytes(norm_hwpx, filename=fname)
        for bad_font in ("굴림체", "돋움", "나눔고딕", "바탕체"):
            assert bad_font not in doc_after.fonts_used

    book = merge_departments_to_book_hwpx(
        reports,
        report_title="2027년도 본사부서 업무보고",
        report_date="2026. 12.",
        division_name="테스트 소관부서",
    )
    vb = verify_hwpx_bytes(book, allowed_fonts=CANONICAL_FONTS)
    assert vb["ok"] is True, vb["errors"]

    with zipfile.ZipFile(io.BytesIO(book)) as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED

    book_doc = read_hwpx_bytes(book, filename="book.hwpx")
    txt = book_doc.plain_text()
    assert "목  차" in txt
    assert "Ⅰ 기획조정실" in txt
    assert "Ⅱ 재무관리실" in txt
    assert "Ⅲ 사업총괄처" in txt

"""Tests for Universal Template Shell Lock (.hwp/.hwpx extraction, landscape/emerald/header lock, pre-merged re-norm)."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import sys
import threading
import urllib.request
import zipfile
from xml.etree import ElementTree as ET  # nosemgrep

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.hwp5_reader import read_hwp5_bytes
from hwp_aggregator.hwpx_engine import (
    build_canonical_hwpx,
    normalize_hwpx_bytes,
    read_hwpx_bytes,
    verify_hwpx_bytes,
)
from hwp_aggregator.models import (
    BlockItem,
    DocumentModel,
    ParagraphItem,
    RunStyle,
    TableCell,
    TableItem,
    TextRun,
    default_header_footer,
    default_page_layout,
    default_table_theme,
)
from hwp_aggregator.normalizer import normalize_document
from hwp_aggregator.profiles import extract_profile_from_document
from hwp_aggregator.server import create_server
from scripts.build_demo_samples import (
    build_chaos_01_prose_and_table,
    build_chaos_02_linespacing_and_table,
    build_chaos_03_width_and_table,
)
from tests.test_hwp5_reader import build_synthetic_hwp5_bytes


def build_landscape_emerald_reference_hwpx() -> bytes:
    """Create a custom reference template: A4 Landscape, 15mm margins, 165%/120%, Emerald closed tables, header & pageNum."""
    pg = {
        "width": 84188,
        "height": 59528,
        "landscape": "NARROWLY",
        "left": 4252,
        "right": 4252,
        "top": 3685,
        "bottom": 3685,
        "header": 2834,
        "footer": 2834,
        "gutter": 0,
        "content_width": 75684,
    }
    theme = default_table_theme()
    theme.update({
        "header_fill": "#D8EFE2",
        "header_top_color": "#146C43",
        "header_top_width": "0.5 mm",
        "header_bottom_type": "SOLID",
        "header_bottom_color": "#146C43",
        "header_bottom_width": "0.5 mm",
        "body_border_color": "#4D8A6B",
        "open_sides": False,
        "banner_fill": "#E2F3EA",
        "banner_border_color": "#146C43",
        "badge_fill": "#146C43",
        "badge_outline_color": "#146C43",
        "strip_fill": "#F3FAF6",
        "strip_border_color": "#B7DEC9",
        "callout_fill": "#E2F3EA",
        "callout_border_color": "#146C43",
        "cover_bar_fill": "#146C43",
        "cover_box_color": "#146C43",
    })
    hf = default_header_footer()
    hf.update({
        "header_text": "2027년 국정감사 요구자료 (공공기관 표준)",
        "has_page_num": True,
        "page_num_pos": "BOTTOM_CENTER",
        "page_num_format": "DIGIT",
    })

    def _p(idx: int, text: str, font: str = "휴먼명조", pt: float = 15.0) -> BlockItem:
        return BlockItem(
            kind="paragraph",
            paragraph=ParagraphItem(
                index=idx,
                runs=[TextRun(text=text, style=RunStyle(font=font, size_pt=pt))],
                line_spacing=165,
            ),
        )

    def _c(r: int, c: int, txt: str, *, hdr: bool = False, w: int = 18921, bp: str | None = None) -> TableCell:
        return TableCell(
            row=r,
            col=c,
            width_hwp=w,
            height_hwp=1450,
            is_header=hdr,
            border_preset=bp,
            paragraphs=[
                ParagraphItem(
                    index=0,
                    runs=[TextRun(text=txt, style=RunStyle(font="맑은 고딕", size_pt=12.0, bold=hdr))],
                    align="CENTER" if hdr else "LEFT",
                    in_table=True,
                    line_spacing=120,
                )
            ],
        )

    blocks = [
        BlockItem(
            kind="table",
            table=TableItem(
                index=1,
                rows=1,
                cols=1,
                style_preset="section_banner",
                col_widths_hwp=[75397],
                row_heights_hwp=[2400],
                cells=[_c(0, 0, "1. 일반현황", hdr=False, w=75397, bp="banner_navy")],
            ),
        ),
        _p(1, "□ 기준 양식 개요 — A4 가로 · 여백 15mm · 에메랄드 표 테마", font="HY헤드라인M", pt=15.0),
        _p(2, " ◦\u2007(표준규격) 본문 줄간격 165%, 표 줄간격 120%, 머리말 및 쪽번호 고정", font="휴먼명조", pt=15.0),
        BlockItem(
            kind="table",
            table=TableItem(
                index=2,
                rows=1,
                cols=3,
                style_preset="sub_badge",
                col_widths_hwp=[2856, 566, 71975],
                row_heights_hwp=[1900],
                cells=[
                    TableCell(row=0, col=0, width_hwp=2856, height_hwp=1900, border_preset="badge_dark_navy", paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="1", style=RunStyle(font="HY헤드라인M", size_pt=16.0, bold=True, color="#FFFFFF"))], align="CENTER", in_table=True, line_spacing=120)]),
                    TableCell(row=0, col=1, width_hwp=566, height_hwp=1900, border_preset="badge_spacer", paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="")], in_table=True)]),
                    TableCell(row=0, col=2, width_hwp=71975, height_hwp=1900, border_preset="badge_outline", paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="요구자료 작성 현황", style=RunStyle(font="HY헤드라인M", size_pt=16.0))], in_table=True, line_spacing=120)]),
                ],
            ),
        ),
        BlockItem(
            kind="table",
            table=TableItem(
                index=3,
                rows=2,
                cols=4,
                style_preset="data_table",
                col_widths_hwp=[18849, 18849, 18849, 18850],
                row_heights_hwp=[1500, 1500],
                cells=[
                    _c(0, 0, "구 분", hdr=True, w=18849),
                    _c(0, 1, "요구 건수", hdr=True, w=18849),
                    _c(0, 2, "담당 부서", hdr=True, w=18849),
                    _c(0, 3, "비 고", hdr=True, w=18850),
                    _c(1, 0, "합 계", w=18849),
                    _c(1, 1, "12건", w=18849),
                    _c(1, 2, "기획조정실", w=18849),
                    _c(1, 3, "제출 완료", w=18850),
                ],
            ),
        ),
    ]
    doc = DocumentModel(
        filename="2027_국감요구자료_가로에메랄드양식.hwpx",
        source_format="hwpx",
        blocks=blocks,
        metadata={"page_layout": pg, "header_footer": hf},
    )
    prof = {
        "preset_id": "custom_extracted",
        "page_layout": pg,
        "header_footer": hf,
        "table_theme": theme,
        "body_line_spacing": 165,
        "table_line_spacing": 120,
    }
    return build_canonical_hwpx(doc, title="국감 요구자료 양식", font_compat_mode="legacy_mixed_hft", template_profile=prof)


def test_hwp5_extracts_page_layout_and_line_spacing() -> None:
    doc = read_hwp5_bytes(build_synthetic_hwp5_bytes(), filename="template.hwp")
    prof = extract_profile_from_document(doc)
    assert prof.page_layout["width"] == 59528
    assert prof.page_layout["height"] == 84188
    assert prof.page_layout["left"] == 5669
    assert prof.page_layout["right"] == 5669
    assert prof.page_layout["content_width"] == 48190
    assert prof.body_line_spacing == 150
    assert prof.header_footer["has_page_num"] is True


def test_custom_landscape_emerald_template_lock_e2e_and_api() -> None:
    ref_bytes = build_landscape_emerald_reference_hwpx()
    ref_doc = read_hwpx_bytes(ref_bytes, filename="2027_국감요구자료_가로에메랄드양식.hwpx")
    locked_prof = extract_profile_from_document(ref_doc)

    assert locked_prof.page_layout["width"] == 84188
    assert locked_prof.page_layout["height"] == 59528
    assert locked_prof.page_layout["landscape"] == "NARROWLY"
    assert locked_prof.page_layout["left"] == 4252
    assert locked_prof.page_layout["content_width"] == 75684
    assert locked_prof.body_line_spacing == 165
    assert locked_prof.table_line_spacing == 120
    assert locked_prof.table_theme["header_fill"] == "#D8EFE2"
    assert locked_prof.table_theme["banner_fill"] == "#E2F3EA"
    assert locked_prof.table_theme["open_sides"] is False
    assert locked_prof.header_footer["header_text"] == "2027년 국정감사 요구자료 (공공기관 표준)"
    assert locked_prof.header_footer["has_page_num"] is True

    raw_items = [
        build_chaos_01_prose_and_table(),
        build_chaos_02_linespacing_and_table(),
        build_chaos_03_width_and_table(),
    ]

    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        req1 = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/extract-template-profile",
            data=json.dumps({
                "name": "2027_국감요구자료_가로에메랄드양식.hwpx",
                "content_b64": base64.b64encode(ref_bytes).decode("ascii"),
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req1, timeout=15) as r1:
            extracted_profile = json.loads(r1.read().decode("utf-8"))["profile"]
        assert extracted_profile["page_layout"]["content_width"] == 75684
        assert extracted_profile["table_theme"]["header_fill"] == "#D8EFE2"

        payload = {
            "preset_id": "public_report_planning",
            "custom_profile": extracted_profile,
            "options": {
                "font_compat_mode": "legacy_mixed_hft",
                "normalize_spacers": True,
                "auto_fit_two_lines": True,
                "convert_eumseumche": True,
                "report_title": "2027년 국정감사 요구자료",
                "report_date": "2027. 10.",
                "division_name": "기획경영본부 소관 3개실",
            },
            "files": [
                {"dept_name": d, "name": f, "content_b64": base64.b64encode(raw).decode("ascii")}
                for d, f, raw in raw_items
            ],
        }
        req2 = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/export-merged",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req2, timeout=30) as r2:
            merged_bytes = r2.read()
    finally:
        srv.shutdown()
        srv.server_close()

    vr = verify_hwpx_bytes(merged_bytes, expected_font_compat_mode="legacy_mixed_hft")
    assert vr["ok"] is True
    assert vr["warnings"] == []
    assert vr["legacy_mixed_verified"] is True

    parsed = read_hwpx_bytes(merged_bytes, filename="landscape_merged.hwpx")
    m_pg = (parsed.metadata or {}).get("page_layout") or {}
    m_hf = (parsed.metadata or {}).get("header_footer") or {}
    assert m_pg["width"] == 84188
    assert m_pg["height"] == 59528
    assert m_pg["landscape"] == "NARROWLY"
    assert m_pg["left"] == 4252
    assert m_pg["content_width"] == 75684
    assert m_hf.get("header_text") == "2027년 국정감사 요구자료 (공공기관 표준)"
    assert m_hf.get("has_page_num") is True

    with zipfile.ZipFile(io.BytesIO(merged_bytes)) as zf:
        hdr = ET.fromstring(zf.read("Contents/header.xml"))  # nosemgrep
    bf_by_id = {}
    for bf in hdr.iter():
        if bf.tag.endswith("}borderFill"):
            bid = bf.attrib.get("id")
            bf_by_id[bid] = {c.tag.rsplit("}", 1)[-1]: dict(c.attrib) for c in bf.iter()}
    assert bf_by_id["3"]["winBrush"]["faceColor"] == "#D8EFE2"
    assert bf_by_id["5"]["winBrush"]["faceColor"] == "#E2F3EA"
    assert bf_by_id["13"]["leftBorder"]["type"] == "SOLID"
    assert bf_by_id["14"]["rightBorder"]["type"] == "SOLID"

    ch1_idx = next(i for i, b in enumerate(parsed.blocks) if b.kind == "table" and b.table and "기획조정실" in (b.table.cells[0].text if b.table.cells else ""))
    chap_blocks = parsed.blocks[ch1_idx + 1 :]
    body_ls = {b.paragraph.line_spacing for b in chap_blocks if b.kind == "paragraph" and b.paragraph and b.paragraph.text.strip()}
    tbl_ls = {p.line_spacing for b in chap_blocks if b.kind == "table" and b.table and b.table.style_preset != "cover_box" for c in b.table.cells for p in c.paragraphs if p.text.strip()}
    assert body_ls == {165}
    assert tbl_ls == {120}

    chap_tbl_widths = [sum(b.table.col_widths_hwp) for b in chap_blocks if b.kind == "table" and b.table and b.table.col_widths_hwp]
    assert all(74000 <= w <= 75684 for w in chap_tbl_widths), f"Expected landscape table widths ~75397, got {chap_tbl_widths}"
    assert "완결하겠음" in parsed.plain_text()


def test_single_premerged_hwpx_normalizes_against_locked_template() -> None:
    """Verify uploading a single pre-merged file locks page geometry, margins, line spacing, and 음슴체."""
    ref_doc = read_hwpx_bytes(build_landscape_emerald_reference_hwpx(), filename="ref.hwpx")
    locked_prof = extract_profile_from_document(ref_doc)

    _dept, fname, raw_b = build_chaos_01_prose_and_table()
    single_doc = read_hwpx_bytes(raw_b, filename=fname)
    rep = normalize_document(
        single_doc,
        dept_name="기존합본",
        custom_profile=locked_prof,
        font_compat_mode="legacy_mixed_hft",
        normalize_spacers=True,
        convert_eumseumche=True,
    )
    out_b = normalize_hwpx_bytes(raw_b, rep, font_compat_mode="legacy_mixed_hft")
    parsed_out = read_hwpx_bytes(out_b, filename="single_locked.hwpx")
    pg = (parsed_out.metadata or {}).get("page_layout") or {}
    assert pg["width"] == 84188
    assert pg["height"] == 59528
    assert pg["landscape"] == "NARROWLY"
    assert pg["left"] == 4252
    assert pg["content_width"] == 75684
    assert "완결하겠음" in parsed_out.plain_text()

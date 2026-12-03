"""Regression tests for 3-dept chaos experiment: line spacing, margins, table widths/themes, bullets & tone."""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.hwpx_engine import (
    CONTENT_WIDTH_HWP,
    merge_departments_to_book_hwpx,
    normalize_hwpx_bytes,
    read_hwpx_bytes,
    verify_hwpx_bytes,
)
from hwp_aggregator.korean_tone import convert_to_eumseumche, has_non_eumseumche_ending
from hwp_aggregator.models import BlockItem, DocumentModel, ParagraphItem, RunStyle, TextRun
from hwp_aggregator.normalizer import normalize_document
from hwp_aggregator.org_presets import sort_items_by_org_order
from scripts.build_demo_samples import (
    build_chaos_01_prose_and_table,
    build_chaos_02_linespacing_and_table,
    build_chaos_03_width_and_table,
)


def test_chaos_3dept_line_spacing_width_tables_bullets_and_style_tone() -> None:
    raw_shuffled = [
        build_chaos_03_width_and_table(),
        build_chaos_02_linespacing_and_table(),
        build_chaos_01_prose_and_table(),
    ]
    sorted_items = sort_items_by_org_order(
        raw_shuffled,
        "planning_hq",
        get_dept_name=lambda it: it[0],
        get_filename=lambda it: it[1],
    )["sorted_items"]
    assert [it[0] for it in sorted_items] == ["기획조정실", "재무관리실", "홍보소통실"]

    reports = []
    norm_by_dept: dict[str, bytes] = {}
    for dept, fname, raw_b in sorted_items:
        doc = read_hwpx_bytes(raw_b, filename=fname)
        rep = normalize_document(
            doc,
            dept_name=dept,
            preset_id="public_report_planning",
            font_compat_mode="legacy_mixed_hft",
            normalize_spacers=True,
            auto_fit_two_lines=True,
        )
        reports.append(rep)
        norm_b = normalize_hwpx_bytes(raw_b, rep, font_compat_mode="legacy_mixed_hft")
        norm_by_dept[dept] = norm_b

    hongbo_doc = read_hwpx_bytes(norm_by_dept["홍보소통실"], filename="hongbo_norm.hwpx")
    pg = (hongbo_doc.metadata or {}).get("page_layout") or {}
    assert pg.get("left") == 5669
    assert pg.get("right") == 5669
    assert pg.get("content_width") == CONTENT_WIDTH_HWP

    merged = merge_departments_to_book_hwpx(
        reports,
        report_title="2027년도 본사부서 업무보고",
        report_date="2026. 12.",
        division_name="기획경영본부 소관부서",
        font_compat_mode="legacy_mixed_hft",
    )
    vr = verify_hwpx_bytes(merged, expected_font_compat_mode="legacy_mixed_hft")
    assert vr["ok"] is True
    assert vr["warnings"] == []
    assert vr["legacy_mixed_verified"] is True

    parsed = read_hwpx_bytes(merged, filename="merged.hwpx")
    ch1_idx = next(
        i
        for i, b in enumerate(parsed.blocks)
        if b.kind == "table" and b.table and "기획조정실" in (b.table.cells[0].text if b.table.cells else "")
    )
    chap_blocks = parsed.blocks[ch1_idx + 1 :]

    body_ls = {
        b.paragraph.line_spacing
        for b in chap_blocks
        if b.kind == "paragraph" and b.paragraph and b.paragraph.text.strip()
    }
    assert body_ls == {150}

    tbl_ls = {
        p.line_spacing
        for b in chap_blocks
        if b.kind == "table" and b.table and b.table.style_preset != "cover_box"
        for c in b.table.cells
        for p in c.paragraphs
        if p.text.strip()
    }
    assert tbl_ls == {130}

    chap_tables = [b.table for b in chap_blocks if b.kind == "table" and b.table]
    widths = [sum(t.col_widths_hwp) for t in chap_tables if t.col_widths_hwp]
    assert all(41000 <= w <= CONTENT_WIDTH_HWP for w in widths), f"Out-of-bounds table widths: {widths}"

    preset_counts: dict[str, int] = {}
    for t in chap_tables:
        if t.style_preset == "cover_box":
            continue
        k = t.style_preset or "none"
        preset_counts[k] = preset_counts.get(k, 0) + 1
    assert preset_counts.get("section_banner") == 12
    assert preset_counts.get("sub_badge") == 3
    assert preset_counts.get("task_strip") == 9
    assert preset_counts.get("callout_dashed") == 3

    for b in chap_blocks:
        if b.kind == "paragraph" and b.paragraph:
            s = b.paragraph.text.lstrip()
            assert not s.startswith(("▶", "▸", "◆", "◇"))
            assert not (len(s) >= 2 and s[0].isdigit() and s[1] == ")")

    rep_gijo = reports[0]
    tone_fixed = [it for it in rep_gijo.issues if it.category == "style_tone" and it.auto_fixed]
    assert len(tone_fixed) >= 10
    txt_all = parsed.plain_text()
    for expected in ("완결하겠음", "확립하였음", "재편하고 있음", "완료했음", "필요함", "추진할 예정임", "높이겠음"):
        assert expected in txt_all, f"Missing converted 음슴체 phrase: {expected}"
    for forbidden in ("완결하겠습니다.", "확립하였습니다.", "필요합니다.", "예정입니다."):
        assert forbidden not in txt_all, f"Unconverted polite ending leaked: {forbidden}"


def test_korean_eumseumche_converter_rules_and_edge_cases() -> None:
    samples = [
        ("성과를 달성하였습니다.", "성과를 달성하였음"),
        ("조치를 완료했습니다.", "조치를 완료했음"),
        ("조기에 완결하겠습니다.", "조기에 완결하겠음"),
        ("보완이 필요합니다.", "보완이 필요함"),
        ("확대할 예정입니다.", "확대할 예정임"),
        ("수준을 올립니다.", "수준을 올림"),
        ("정확도를 높이겠습니다.", "정확도를 높이겠음"),
        ("사업을 추진해요.", "사업을 추진함"),
        ("효과가 예상돼요.", "효과가 예상됨"),
        ("핵심 과제예요.", "핵심 과제임"),
        ("적정 여유가 있어요.", "적정 여유가 있음"),
        ("추진이 어려워요.", "추진이 어려움"),
        ("목표를 달성하였다.", "목표를 달성하였음"),
        ("제도 개편을 추진한다.", "제도 개편을 추진함"),
        ("성과가 예상된다.", "성과가 예상됨"),
        ("중요한 과제이다.", "중요한 과제임"),
        ("효율이 높아진다.", "효율이 높아짐"),
        ("연계가 어렵습니다.", "연계가 어려움"),
        ("표준을 만듭니다.", "표준을 만듦"),
        ("비용이 줄어듭니다.", "비용이 줄어듦"),
        ("혁신을 이끕니다.", "혁신을 이끎"),
        ("성과를 달성하였습니다. 향후에도 확대할 예정입니다.", "성과를 달성하였음. 향후에도 확대할 예정임"),
        ("2026. 12. 기준 (’27.2.) 예산 98.4% 집행 완료", "2026. 12. 기준 (’27.2.) 예산 98.4% 집행 완료"),
    ]
    for src, dst in samples:
        out, _chg = convert_to_eumseumche(src)
        assert out == dst, f"Expected {dst!r}, got {out!r} for {src!r}"
        assert has_non_eumseumche_ending(out) is False

    doc = DocumentModel(
        filename="optout.hwpx",
        source_format="hwpx",
        blocks=[
            BlockItem(
                kind="paragraph",
                paragraph=ParagraphItem(
                    index=1,
                    runs=[TextRun(text="□ 제도 개선을 추진하겠습니다.", style=RunStyle(font="휴먼명조", size_pt=15.0))],
                ),
            )
        ],
    )
    rep_off = normalize_document(doc, preset_id="public_report_planning", convert_eumseumche=False)
    assert "추진하겠습니다." in rep_off.normalized_doc.blocks[0].paragraph.text
    assert any(it.category == "style_tone" and not it.auto_fixed for it in rep_off.issues)

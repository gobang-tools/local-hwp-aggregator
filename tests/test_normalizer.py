"""Unit tests for 2-track normalizer, style rules, protections, and audit linters."""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.models import BlockItem, DocumentModel, ParagraphItem, RunStyle, TableCell, TableItem, TextRun
from hwp_aggregator.normalizer import normalize_document


def _para(idx: int, text: str, font: str = "굴림체", size: float = 12.0, *, ratio: int = 95, spacing: int = -3) -> BlockItem:
    return BlockItem(
        kind="paragraph",
        paragraph=ParagraphItem(
            index=idx,
            runs=[TextRun(text=text, style=RunStyle(font=font, size_pt=size, ratio=ratio, spacing=spacing))],
            location=f"Section0/p[{idx}]",
        ),
    )


def _cell(r: int, c: int, text: str, font: str = "함초롬바탕", size: float = 11.0, *, hdr: bool = False) -> TableCell:
    return TableCell(
        row=r,
        col=c,
        is_header=hdr,
        paragraphs=[
            ParagraphItem(
                index=0,
                runs=[TextRun(text=text, style=RunStyle(font=font, size_pt=size))],
                location=f"Section0/tbl[1]/r{r}c{c}/p[0]",
                in_table=True,
            )
        ],
    )


def test_hierarchy_fonts_bullets_and_indent_normalization() -> None:
    doc = DocumentModel(
        filename="dept.hwpx",
        source_format="hwpx",
        fonts_used=["굴림체", "함초롬바탕"],
        blocks=[
            _para(1, "■   대항목   제목  "),
            _para(2, "ㅇ( 소제목 ) 본문   내용( 괄호 )"),
            _para(3, "—  세부   항목"),
            _para(4, "* 주석  항목"),
        ],
    )
    rep = normalize_document(doc, dept_name="테스트부서", use_fixed_space=True)
    paras = [b.paragraph for b in rep.normalized_doc.blocks if b.paragraph is not None]

    assert paras[0].text == "□ 대항목 제목"
    assert paras[0].runs[0].style.font == "HY헤드라인M"
    assert paras[0].runs[0].style.size_pt == 15.0
    assert paras[0].runs[0].style.ratio == 100
    assert paras[0].runs[0].style.spacing == 0

    assert paras[1].text == " ◦\u2007(소제목) 본문 내용(괄호)"
    assert len(paras[1].runs) == 3
    assert paras[1].runs[0].style.font == "휴먼명조"
    assert paras[1].runs[1].text == "(소제목)"
    assert paras[1].runs[1].style.font == "HY울릉도M"
    assert paras[1].runs[2].style.font == "휴먼명조"

    assert paras[2].text == "   -\u2007세부 항목"
    assert paras[2].runs[0].style.font == "휴먼명조"
    assert paras[2].runs[0].style.size_pt == 15.0

    assert paras[3].text == "     *\u2007주석 항목"
    assert paras[3].runs[0].style.font == "맑은 고딕"
    assert paras[3].runs[0].style.size_pt == 12.0


def test_protects_1pt_dividers_cover_titles_and_spaced_headers() -> None:
    doc = DocumentModel(
        filename="protected.hwpx",
        source_format="hwpx",
        blocks=[
            _para(1, "2027년도 업무보고", font="HY헤드라인M", size=33.0, ratio=100, spacing=0),
            BlockItem(
                kind="table",
                table=TableItem(
                    index=1,
                    rows=3,
                    cols=2,
                    cells=[
                        _cell(0, 0, "구   분", hdr=True),
                        _cell(0, 1, "내   용", hdr=True),
                        _cell(1, 0, "", font="휴먼명조", size=1.0),
                        _cell(1, 1, "", font="휴먼명조", size=1.0),
                        _cell(2, 0, "팀 명"),
                        _cell(2, 1, "• 세부내용"),
                    ],
                ),
            ),
        ],
    )
    rep = normalize_document(doc, dept_name="기획")
    p0 = rep.normalized_doc.blocks[0].paragraph
    assert p0.runs[0].style.size_pt == 33.0

    tbl = rep.normalized_doc.blocks[1].table
    assert tbl.row_cells(0)[0].text == "구   분"
    assert tbl.row_cells(0)[0].paragraphs[0].runs[0].style.font == "맑은 고딕"
    assert tbl.row_cells(0)[0].paragraphs[0].runs[0].style.bold is True
    assert tbl.row_cells(1)[0].paragraphs[0].runs[0].style.size_pt == 1.0
    assert tbl.row_cells(2)[0].text == "팀 명"
    assert tbl.row_cells(2)[1].text == "▪ 세부내용"


def test_linters_and_opt_in_korean_spacing() -> None:
    doc = DocumentModel(
        filename="lint.hwpx",
        source_format="hwpx",
        blocks=[
            _para(1, "- '26년 계획은 2026. 12. 3.(금)까지 완료할수있도록 추진", font="휴먼명조", size=15.0),
            _para(2, "- (예시) [대외비] 담당자 900101-1234567 확인", font="휴먼명조", size=15.0),
            _para(3, "- 2026. 11. 25.~26.(목) 기간 및 2020년 5.713%는 오탐 없음", font="휴먼명조", size=15.0),
            BlockItem(
                kind="table",
                table=TableItem(
                    index=1,
                    rows=2,
                    cols=5,
                    cells=[
                        _cell(0, 0, "구 분", hdr=True),
                        _cell(0, 1, "계", hdr=True),
                        _cell(0, 2, "1급", hdr=True),
                        _cell(0, 3, "2∼3급", hdr=True),
                        _cell(0, 4, "4급 이하", hdr=True),
                        _cell(1, 0, "정 원"),
                        _cell(1, 1, "10"),
                        _cell(1, 2, "1"),
                        _cell(1, 3, "3"),
                        _cell(1, 4, "5"),
                    ],
                ),
            ),
        ],
    )
    rep = normalize_document(doc, dept_name="검수부")
    cats = {i.category for i in rep.issues if not i.auto_fixed}
    assert {"korean_spacing", "weekday", "placeholder", "security", "headcount"}.issubset(cats)

    wk_msgs = [i.message for i in rep.issues if i.category == "weekday"]
    assert len(wk_msgs) == 1
    assert "12. 3.(금)" in wk_msgs[0]

    sug_ids = [i.suggestion_id for i in rep.issues if i.category == "korean_spacing" and i.suggestion_id]
    assert len(sug_ids) >= 2
    rep2 = normalize_document(doc, dept_name="검수부", accepted_suggestions=sug_ids)
    p0_text = rep2.normalized_doc.blocks[0].paragraph.text
    assert "’26년" in p0_text
    assert "할 수 있도록" in p0_text

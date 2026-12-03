"""Tests for legacy 휴먼명조 HFT/TTF control, typography/spacers, org sorting, and API endpoints."""
from __future__ import annotations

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

from hwp_aggregator.hwpx_engine import (
    build_canonical_hwpx,
    extract_table_geometries,
    merge_departments_to_book_hwpx,
    normalize_hwpx_bytes,
    read_hwpx_bytes,
    verify_hwpx_bytes,
)
from hwp_aggregator.models import BlockItem, DocumentModel, ParagraphItem, RunStyle, TextRun
from hwp_aggregator.normalizer import normalize_document
from hwp_aggregator.org_presets import ORG_DIVISIONS, sort_items_by_org_order
from hwp_aggregator.profiles import CANONICAL_FONTS
from hwp_aggregator.server import create_server
from hwp_aggregator.typography import (
    LEVEL_INDENT,
    SPACER_PT,
    advance_hwp,
    build_linesegarray_xml,
    find_two_line_fit_spacing,
    inspect_line_layout_warnings,
    measure_runs_layout,
)
from scripts.build_demo_samples import (
    SHUFFLED_DIVISION_ORDER,
    build_division_demo_documents,
    inject_duplicate_human_myeongjo_and_drift,
)


def _http_json(url: str, payload: dict | None = None) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {} if payload is None else {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers)
    with opener.open(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_bytes(url: str, payload: dict) -> bytes:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with opener.open(req, timeout=20) as resp:
        return resp.read()


def test_legacy_hft_and_modern_ttf_modes() -> None:
    doc = DocumentModel(
        filename="sample.hwpx",
        source_format="hwpx",
        blocks=[
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=1, runs=[TextRun(text="□   2026~2027 핵심ㆍ성과 목표", style=RunStyle(font="함초롬바탕", size_pt=14.0))])),
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=2, runs=[TextRun(text="ㅇ (세부계획)  전략사업  5조원  공급", style=RunStyle(font="굴림체", size_pt=13.0))])),
        ],
    )
    rep_hft = normalize_document(doc, dept_name="기획조정실", preset_id="public_report_planning", font_compat_mode="legacy_hft")
    b_hft = build_canonical_hwpx(rep_hft.normalized_doc, title="기획조정실", font_compat_mode="legacy_hft")
    v_hft = verify_hwpx_bytes(b_hft, allowed_fonts=CANONICAL_FONTS, expected_font_compat_mode="legacy_hft")
    assert v_hft["ok"], v_hft["errors"]
    assert v_hft["human_myeongjo_type"] == "HFT"
    assert v_hft["human_myeongjo_subst_ttf"] is True
    assert v_hft["duplicate_human_myeongjo_count"] == 0
    assert "2026∼2027" in rep_hft.normalized_doc.plain_text()
    assert "핵심·성과" in rep_hft.normalized_doc.plain_text()

    rep_ttf = normalize_document(doc, dept_name="기획조정실", preset_id="public_report_planning", font_compat_mode="modern_ttf")
    b_ttf = build_canonical_hwpx(rep_ttf.normalized_doc, title="기획조정실", font_compat_mode="modern_ttf")
    v_ttf = verify_hwpx_bytes(b_ttf, allowed_fonts=CANONICAL_FONTS, expected_font_compat_mode="modern_ttf")
    assert v_ttf["ok"], v_ttf["errors"]
    assert v_ttf["human_myeongjo_type"] == "TTF"


def test_surgical_duplicate_font_dedup_and_dense_reindexing() -> None:
    doc = DocumentModel(
        filename="dup.hwpx",
        source_format="hwpx",
        blocks=[
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=1, runs=[TextRun(text="□   기관ㆍ부서  2026~2027 연계", style=RunStyle(font="휴먼명조", size_pt=15.0))])),
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=2, runs=[TextRun(text="ㅇ (예산)  재원  안정화", style=RunStyle(font="휴먼명조", size_pt=14.0))])),
        ],
    )
    raw = inject_duplicate_human_myeongjo_and_drift(build_canonical_hwpx(doc, font_compat_mode="modern_ttf"))
    parsed = read_hwpx_bytes(raw, filename="dup.hwpx")
    diag = parsed.metadata["font_diagnostics"]
    assert diag["duplicate_human_myeongjo"] is True
    assert diag["lang_ref_drift_count"] > 0

    rep = normalize_document(parsed, dept_name="재무관리실", preset_id="public_report_planning", font_compat_mode="legacy_hft", normalize_spacers=False)
    fixed = normalize_hwpx_bytes(raw, rep, font_compat_mode="legacy_hft")
    v = verify_hwpx_bytes(fixed, allowed_fonts=CANONICAL_FONTS, expected_font_compat_mode="legacy_hft")
    assert v["ok"], v["errors"]
    assert v["duplicate_human_myeongjo_count"] == 0

    with zipfile.ZipFile(io.BytesIO(fixed), "r") as zf:
        hdr = ET.fromstring(zf.read("Contents/header.xml"))  # nosemgrep
    hh = "{http://www.hancom.co.kr/hwpml/2011/head}"
    for ff in hdr.findall(f".//{hh}fontface"):
        ids = [int(f.attrib["id"]) for f in ff if f.tag.endswith("}font")]
        assert ids == list(range(len(ids))), f"{ff.attrib.get('lang')} font IDs not dense: {ids}"
        assert [f.attrib.get("face") for f in ff if f.attrib.get("face") == "휴먼명조"] == ["휴먼명조"]


def test_typography_and_layout_warnings() -> None:
    assert LEVEL_INDENT["box"] == (0, -2100)
    assert LEVEL_INDENT["circle"] == (0, -3040)
    assert LEVEL_INDENT["dash"] == (0, -3810)
    assert LEVEL_INDENT["note"] == (0, -4660)
    assert SPACER_PT["box"] == 10 and SPACER_PT["table"] == 10 and SPACER_PT["circle"] == 8 and SPACER_PT["dash"] == 6 and SPACER_PT["note"] == 3

    lseg_xml = build_linesegarray_xml("○ 세부 추진계획 테스트", face="휴먼명조", size_pt=15.0, left_hwp=0, intent_hwp=-3040)
    assert 'flags="393216"' in lseg_xml
    assert "<hp:linesegarray>" in lseg_xml

    long_sentence = (
        "○ (매우긴문장) 기업의 재무ㆍ기술ㆍ시장ㆍ공급망 데이터를 실시간으로 종합 분석하여 "
        "부서 간 중복 심사를 없애고 맞춤형 지원방안을 한 번에 추천함으로써 처리 속도를 높임"
    )
    warns = inspect_line_layout_warnings(long_sentence, "circle", face="휴먼명조", size_pt=15.0)
    assert any("2줄" in w for w in warns)


def test_planning_hq_org_preset_sort_and_missing() -> None:
    items = [{"id": i, "dept_name": d, "name": f"{d}.hwpx"} for i, d in enumerate(SHUFFLED_DIVISION_ORDER)]
    res = sort_items_by_org_order(items, "planning_hq")
    assert [x["dept_name"] for x in res["sorted_items"]] == ORG_DIVISIONS["planning_hq"]["departments"]
    assert res["missing_departments"] == []

    partial = [x for x in items if x["dept_name"] != "홍보소통실"]
    res_missing = sort_items_by_org_order(partial, "planning_hq")
    assert res_missing["missing_departments"] == ["홍보소통실"]
    assert res_missing["submitted_count"] == 5
    assert res_missing["expected_count"] == 6


def test_server_division_demo_and_org_sort_endpoints() -> None:
    docs = build_division_demo_documents()
    assert [d for d, _, _ in docs] == SHUFFLED_DIVISION_ORDER

    srv = create_server("127.0.0.1", 0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        org_res = _http_json(f"{base}/api/org-presets")
        assert any(o["division_id"] == "planning_hq" for o in org_res["org_presets"])

        demo_res = _http_json(f"{base}/api/demo-division", {})
        assert demo_res["division_id"] == "planning_hq"
        assert len(demo_res["files"]) == 6

        sort_res = _http_json(
            f"{base}/api/sort-by-org",
            {
                "division_id": "planning_hq",
                "files": [{"id": idx, "dept_name": f["dept_name"], "name": f["name"]} for idx, f in enumerate(demo_res["files"])],
            },
        )
        assert [x["dept_name"] for x in sort_res["sorted_items"]] == ORG_DIVISIONS["planning_hq"]["departments"]
        assert sort_res["missing_departments"] == []

        sorted_payload_files = []
        by_name = {f["dept_name"]: f for f in demo_res["files"]}
        for x in sort_res["sorted_items"]:
            orig = by_name[x["dept_name"]]
            sorted_payload_files.append({"dept_name": x["dept_name"], "name": orig["name"], "content_b64": orig["content_b64"]})

        mixed_payload = {
            "preset_id": "public_report_planning",
            "options": {
                "use_fixed_space": True,
                "font_compat_mode": "legacy_mixed_hft",
                "normalize_spacers": True,
                "auto_fit_two_lines": True,
                "report_title": "2027년도 본사부서 업무보고",
                "division_name": "기획경영본부 소관부서",
            },
            "files": sorted_payload_files,
        }
        an_mixed = _http_json(f"{base}/api/analyze", mixed_payload)
        assert len(an_mixed["departments"]) == 6
        assert any(d["counts_by_category"].get("spacer", 0) > 0 for d in an_mixed["departments"])
        merged_mixed = _http_bytes(f"{base}/api/export-merged", mixed_payload)
        vm = verify_hwpx_bytes(merged_mixed, allowed_fonts=CANONICAL_FONTS, expected_font_compat_mode="legacy_mixed_hft")
        assert vm["ok"], vm["errors"]
        assert vm["legacy_mixed_verified"] is True
        assert vm["warnings"] == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_legacy_mixed_hft_canonical_surgical_and_negative_check() -> None:
    doc = DocumentModel(
        filename="mixed.hwpx",
        source_format="hwpx",
        blocks=[
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=1, runs=[TextRun(text="□   2027 부서ㆍ사업 연계", style=RunStyle(font="함초롬바탕", size_pt=14.0))])),
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=2, runs=[TextRun(text="ㅇ (핵심)  AI 지원사업 5.4조원 공급", style=RunStyle(font="굴림체", size_pt=13.0))])),
        ],
    )
    rep = normalize_document(doc, dept_name="기획조정실", preset_id="public_report_planning", font_compat_mode="legacy_mixed_hft")
    canon = build_canonical_hwpx(rep.normalized_doc, title="기획조정실", font_compat_mode="legacy_mixed_hft")
    vc = verify_hwpx_bytes(canon, allowed_fonts=CANONICAL_FONTS, expected_font_compat_mode="legacy_mixed_hft")
    assert vc["ok"], vc["errors"]
    assert vc["legacy_mixed_verified"] is True
    assert vc["warnings"] == []

    merged = merge_departments_to_book_hwpx([rep], division_name="기획경영본부 소관부서", font_compat_mode="legacy_mixed_hft")
    vm = verify_hwpx_bytes(merged, allowed_fonts=CANONICAL_FONTS, expected_font_compat_mode="legacy_mixed_hft")
    assert vm["ok"], vm["errors"]
    assert vm["legacy_mixed_verified"] is True

    raw_dup = inject_duplicate_human_myeongjo_and_drift(build_canonical_hwpx(doc, font_compat_mode="modern_ttf"))
    parsed = read_hwpx_bytes(raw_dup, filename="dup_mixed.hwpx")
    rep_surg = normalize_document(parsed, dept_name="기획조정실", preset_id="public_report_planning", font_compat_mode="legacy_mixed_hft", normalize_spacers=False)
    fixed_surg = normalize_hwpx_bytes(raw_dup, rep_surg, font_compat_mode="legacy_mixed_hft")
    vs = verify_hwpx_bytes(fixed_surg, allowed_fonts=CANONICAL_FONTS, expected_font_compat_mode="legacy_mixed_hft")
    assert vs["ok"], vs["errors"]
    assert vs["legacy_mixed_verified"] is True
    assert vs["duplicate_human_myeongjo_count"] == 0

    with zipfile.ZipFile(io.BytesIO(canon), "r") as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    hdr_txt = entries["Contents/header.xml"].decode("utf-8").replace('latin="4"', 'latin="0"')
    entries["Contents/header.xml"] = hdr_txt.encode("utf-8")
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as zout:
        zout.writestr(zipfile.ZipInfo("mimetype"), entries["mimetype"], compress_type=zipfile.ZIP_STORED)
        for n, d in entries.items():
            if n != "mimetype":
                zout.writestr(zipfile.ZipInfo(n), d, compress_type=zipfile.ZIP_DEFLATED)
    v_bad = verify_hwpx_bytes(bad_buf.getvalue(), expected_font_compat_mode="legacy_mixed_hft")
    assert v_bad["ok"] is False
    assert v_bad["legacy_mixed_verified"] is False


def test_two_line_boundary_detection_and_auto_fit() -> None:
    assert advance_hwp("가", "휴먼명조", 1500, ratio_pct=100, spacing_pct=0) > advance_hwp("가", "휴먼명조", 1500, ratio_pct=100, spacing_pct=-3)

    runs_boundary = [
        TextRun(text="○\u2007", style=RunStyle(font="휴먼명조", size_pt=15.0)),
        TextRun(text="전사 33개 부서·본지부 핵심과제 114건의 예산 연계율 98.4%를 달성하고 전년도 지적사항의 이행점검 및 환류체계까지 완비", style=RunStyle(font="휴먼명조", size_pt=15.0)),
    ]
    mb = measure_runs_layout(runs_boundary, "circle")
    assert mb["line_count"] == 2
    assert mb["boundary_risk"] is True and mb["second_line_fill"] >= 0.93
    fb = find_two_line_fit_spacing(runs_boundary, "circle")
    assert fb is not None and -3 <= fb["spacing"] <= -1 and fb["after"]["second_line_fill"] < 0.93

    runs_ov3 = [
        TextRun(text="○\u2007", style=RunStyle(font="휴먼명조", size_pt=15.0)),
        TextRun(text="(성과지표) ", style=RunStyle(font="HY울릉도M", size_pt=15.0, bold=True)),
        TextRun(text="일자리·상생협력 주요 계량지표 18개 전원 목표치 103% 조기 달성 및 현장 중심 분기별 성과점검 회의를 정례화 추진", style=RunStyle(font="휴먼명조", size_pt=15.0)),
    ]
    m3 = measure_runs_layout(runs_ov3, "circle_bracket")
    assert m3["line_count"] == 3 and m3["overflow_3line_minor"] is True
    f3 = find_two_line_fit_spacing(runs_ov3, "circle_bracket")
    assert f3 is not None and -5 <= f3["spacing"] <= -1 and f3["after"]["line_count"] == 2

    runs_long = [
        TextRun(text="○\u2007기업의 재무·기술·시장·공급망 데이터를 실시간으로 종합 분석하여 부서 간 중복 심사를 없애고 맞춤형 정책사업 처방을 한 번에 추천함으로써 심사 속도를 획기적으로 높이고 데이터 신뢰도를 끝까지 지키고자 추진하는 핵심사업임", style=RunStyle(font="휴먼명조", size_pt=15.0)),
    ]
    assert find_two_line_fit_spacing(runs_long, "circle") is None

    doc = DocumentModel(
        filename="fit.hwpx",
        source_format="hwpx",
        blocks=[
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=1, runs=[TextRun(text="○ 전사 33개 부서·본지부 핵심과제 114건의 예산 연계율 98.4%를 달성하고 전년도 지적사항의 이행점검 및 환류체계까지 완비", style=RunStyle(font="휴먼명조", size_pt=15.0))])),
            BlockItem(kind="paragraph", paragraph=ParagraphItem(index=2, runs=[TextRun(text="○ 기업의 재무·기술·시장·공급망 데이터를 실시간으로 종합 분석하여 부서 간 중복 심사를 없애고 맞춤형 정책사업 처방을 한 번에 추천함으로써 심사 속도를 획기적으로 높이고 데이터 신뢰도를 끝까지 지키고자 추진하는 핵심사업임", style=RunStyle(font="휴먼명조", size_pt=15.0))])),
        ],
    )
    rep_off = normalize_document(doc, dept_name="기획조정실", preset_id="public_report_planning", auto_fit_two_lines=False)
    assert rep_off.counts_by_category.get("layout_fit", 0) == 0
    assert any("2줄 경계 위험" in it.message for it in rep_off.issues)
    assert rep_off.normalized_doc.blocks[0].paragraph.runs[0].style.spacing == 0

    rep_on = normalize_document(doc, dept_name="기획조정실", preset_id="public_report_planning", auto_fit_two_lines=True)
    assert rep_on.counts_by_category.get("layout_fit", 0) == 1
    assert rep_on.normalized_doc.blocks[0].paragraph.runs[0].style.spacing < 0
    assert any(it.category == "layout" and not it.auto_fixed for it in rep_on.issues)


def test_table_geometry_zero_drift_across_normalization() -> None:
    """Verify data table widths and cell dimensions retain exact zero drift during normalization."""
    docs = build_division_demo_documents()
    dept, fname, raw_bytes = next(item for item in docs if item[0] == "데이터전략실")
    raw_geos = extract_table_geometries(raw_bytes)
    raw_data_dims = [
        (g["width"], g["height"], [(c["r"], c["c"], c["rs"], c["cs"], c["w"], c["h"]) for c in g["cells"]])
        for g in raw_geos
        if len(g["cells"]) >= 4
    ]
    assert len(raw_data_dims) >= 2

    for norm_spacers in (False, True):
        doc = read_hwpx_bytes(raw_bytes, filename=fname)
        rep = normalize_document(
            doc,
            dept_name=dept,
            preset_id="public_report_planning",
            font_compat_mode="legacy_mixed_hft",
            normalize_spacers=norm_spacers,
            auto_fit_two_lines=True,
        )
        norm_bytes = normalize_hwpx_bytes(raw_bytes, rep, font_compat_mode="legacy_mixed_hft")
        norm_geos = extract_table_geometries(norm_bytes)
        norm_data_dims = [
            (g["width"], g["height"], [(c["r"], c["c"], c["rs"], c["cs"], c["w"], c["h"]) for c in g["cells"]])
            for g in norm_geos
            if len(g["cells"]) >= 4
        ]
        assert norm_data_dims == raw_data_dims, f"Table geometry drifted with normalize_spacers={norm_spacers}"
        vr = verify_hwpx_bytes(norm_bytes, expected_font_compat_mode="legacy_mixed_hft")
        assert vr["warnings"] == []
        assert vr["legacy_mixed_verified"] is True

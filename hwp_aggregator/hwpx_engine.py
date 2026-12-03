"""Pure-Python OWPML (.hwpx) reader, surgical normalizer, canonical builder, merger, and validator."""
from __future__ import annotations

import hashlib
import io
import re
import stat
import zipfile
from pathlib import Path
try:
    from defusedxml import ElementTree as ET  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - stdlib fallback with explicit DTD/ENTITY guard
    from xml.etree import ElementTree as ET  # nosemgrep
from xml.sax.saxutils import escape  # nosemgrep

from hwp_aggregator.models import (
    BlockItem,
    DocumentModel,
    NormalizeReport,
    ParagraphItem,
    RunStyle,
    TableCell,
    TableItem,
    TextRun,
    default_header_footer,
    default_page_layout,
    default_table_theme,
)
from hwp_aggregator.profiles import CANONICAL_FONTS
from hwp_aggregator.typography import LEVEL_INDENT, SPACER_PT, build_linesegarray_xml, spacer_pt_for_next_block

HWPX_MIME = "application/hwp+zip"
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
NAMESPACES = (
    'xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
    'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" '
    'xmlns:hp10="http://www.hancom.co.kr/hwpml/2016/paragraph" '
    'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
    'xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core" '
    'xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" '
    'xmlns:hhs="http://www.hancom.co.kr/hwpml/2011/history" '
    'xmlns:hm="http://www.hancom.co.kr/hwpml/2011/master-page" '
    'xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:opf="http://www.idpf.org/2007/opf/" '
    'xmlns:ooxmlchart="http://www.hancom.co.kr/hwpml/2016/ooxmlchart" '
    'xmlns:hwpunitchar="http://www.hancom.co.kr/hwpml/2016/HwpUnitChar" '
    'xmlns:epub="http://www.idpf.org/2007/ops" '
    'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0"'
)

MAX_BYTES = 32 * 1024 * 1024
MAX_ENTRIES = 512
MAX_TOTAL = 128 * 1024 * 1024
MAX_ENTRY = 32 * 1024 * 1024
MAX_XML_DEPTH = 96
MAX_XML_NODES = 250_000

# A4 portrait in HWPUNIT (1pt = 100 HWPUNIT, 1mm ≈ 283.465 HWPUNIT)
PAPER_WIDTH_HWP = 59528
PAPER_HEIGHT_HWP = 84188
MARGIN_LEFT_HWP = 5669
MARGIN_RIGHT_HWP = 5669
MARGIN_TOP_HWP = 4252
MARGIN_BOTTOM_HWP = 4252
MARGIN_HEADER_HWP = 2834
MARGIN_FOOTER_HWP = 2834
CONTENT_WIDTH_HWP = PAPER_WIDTH_HWP - MARGIN_LEFT_HWP - MARGIN_RIGHT_HWP  # 48190

_SECTION_RE = re.compile(r"^Contents/section(\d+)\.xml$")
_EXECUTABLE_RE = re.compile(r"(^|/)scripts?/|\.(js|jse|vbs|vba|exe|dll|bat|cmd|ps1|ole|bin)$", re.IGNORECASE)
_UNSAFE_REF_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|/)|(?:^|/)\.\.(?:/|$)", re.IGNORECASE)
_SCHEMA_URIS_RE = re.compile(
    r"http://(www\.hancom\.co\.kr/(?:hwpml|schema)/|purl\.org/dc/|www\.idpf\.org/\d+/|www\.w3\.org/|oasis-open\.org/)",
    re.IGNORECASE,
)
_DTD_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)
_PII_RESIDUAL_RE = re.compile(r"(?:fasoo|traceId|userCode)", re.IGNORECASE)

ROMAN_NUMERALS = ["Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ", "Ⅵ", "Ⅶ", "Ⅷ", "Ⅸ", "Ⅹ", "Ⅺ", "Ⅻ", "ⅩⅢ", "ⅩⅣ", "ⅩⅤ"]


class HwpxFormatError(ValueError):
    """Raised when an HWPX package is invalid or fails safety validation."""


def _safe_fromstring(data: bytes | str) -> ET.Element:
    """Parse XML with defusedxml when installed and reject DOCTYPE/ENTITY declarations."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if b"\x00" in raw or _DTD_RE.search(raw):
        raise HwpxFormatError("허용되지 않는 XML 선언(DOCTYPE/ENTITY)이 포함되어 있습니다.")
    return ET.fromstring(raw)  # nosemgrep


def _tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _roman(idx: int) -> str:
    return ROMAN_NUMERALS[idx] if idx < len(ROMAN_NUMERALS) else f"{idx + 1}."


def _safe_xml_str(text: str) -> str:
    cleaned = "".join(
        ch for ch in str(text or "").replace("\r\n", "\n").replace("\r", "").replace("\t", " ")
        if not (ord(ch) < 32 and ch != "\n")
        and not (0xD800 <= ord(ch) <= 0xDFFF)
        and ord(ch) not in (0xFFFE, 0xFFFF)
    )
    return escape(cleaned).replace("\n", "<hp:lineBreak/>")


def _read_safe_zip_entries(raw: bytes) -> tuple[list[zipfile.ZipInfo], dict[str, bytes]]:
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise HwpxFormatError("HWPX 파일 크기는 32MB 이하여야 합니다.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL:
                raise HwpxFormatError("HWPX 압축 해제 한도를 초과했습니다.")
            seen: set[str] = set()
            entries: dict[str, bytes] = {}
            for info in infos:
                name = info.filename
                if (
                    name in seen
                    or name.startswith("/")
                    or "\\" in name
                    or any(part in {"", ".", ".."} for part in name.split("/"))
                    or (info.flag_bits & 1)
                    or stat.S_ISLNK(info.external_attr >> 16)
                    or _EXECUTABLE_RE.search(name)
                ):
                    raise HwpxFormatError(f"허용되지 않는 HWPX 항목입니다: {name}")
                seen.add(name)
                if info.file_size > MAX_ENTRY:
                    raise HwpxFormatError(f"항목 크기 초과: {name}")
                with zf.open(info, "r") as member:
                    data = member.read(MAX_ENTRY + 1)
                if len(data) != info.file_size or len(data) > MAX_ENTRY:
                    raise HwpxFormatError(f"항목 손상: {name}")
                if name.endswith((".xml", ".hpf", ".rdf")):
                    data.decode("utf-8")
                    if b"\x00" in data or _DTD_RE.search(data):
                        raise HwpxFormatError(f"허용되지 않는 XML 선언 포함: {name}")
                    root = _safe_fromstring(data)  # nosemgrep
                    _check_xml_tree(root, name)
                entries[name] = data
            return infos, entries
    except HwpxFormatError:
        raise
    except (zipfile.BadZipFile, ET.ParseError, UnicodeDecodeError, RuntimeError, OSError) as exc:
        raise HwpxFormatError("올바른 HWPX 파일이 아닙니다.") from exc


def _check_xml_tree(root: ET.Element, name: str) -> None:
    stack = [(root, 1)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > MAX_XML_DEPTH or count > MAX_XML_NODES:
            raise HwpxFormatError(f"{name}: XML 구조 한도 초과")
        for key, val in node.attrib.items():
            if key.rsplit("}", 1)[-1].lower() in {"href", "src", "target"} and val and _UNSAFE_REF_RE.search(val):
                if not _SCHEMA_URIS_RE.match(val):
                    raise HwpxFormatError(f"{name}: 외부 링크 참조 차단 ({val})")
        stack.extend((child, depth + 1) for child in reversed(node))


_LEGACY_MYEONGJO_ALIASES = frozenset(
    ("한양신명조", "신명조", "신명조\\,한컴돋움", "신명조확장둘", "신명조■얒a", "명조", "한컴바탕")
)


_BORDER_PRESET_TO_BF_ID: dict[str, int] = {
    "tbl_header_gray_double": 3,
    "tbl_body_mid": 4,
    "banner_navy": 5,
    "badge_dark_navy": 6,
    "badge_spacer": 7,
    "badge_outline": 8,
    "strip_cream": 9,
    "callout_blue_dash": 10,
    "cover_navy_bar": 11,
    "cover_title_mid": 12,
    "tbl_body_left": 13,
    "tbl_body_right": 14,
    "tbl_header_left": 15,
    "tbl_header_right": 16,
    "tbl_body_bottom_mid": 17,
    "tbl_body_bottom_left": 18,
    "tbl_body_bottom_right": 19,
    "cover_div_box": 20,
}
_BF_ID_TO_BORDER_PRESET: dict[int, str] = {v: k for k, v in _BORDER_PRESET_TO_BF_ID.items()}
_EXPECTED_BF_FILL: dict[int, str] = {
    3: "#D9D9D9",
    4: "#FFFFFF",
    5: "#DFE6F7",
    6: "#003366",
    8: "#FFFFFF",
    9: "#FDFEEB",
    10: "#DFE6F7",
    11: "#154194",
    12: "#FFFFFF",
    15: "#D9D9D9",
    16: "#D9D9D9",
    20: "#FFFFFF",
}


def _infer_table_style_preset(cell_presets: list[str | None]) -> str | None:
    s = {p for p in cell_presets if p}
    if "banner_navy" in s:
        return "section_banner"
    if "badge_dark_navy" in s or "badge_outline" in s:
        return "sub_badge"
    if "strip_cream" in s:
        return "task_strip"
    if "callout_blue_dash" in s:
        return "callout_dashed"
    if "cover_navy_bar" in s or "cover_div_box" in s:
        return "cover_box"
    return None


def _parse_header_styles(header_xml: bytes) -> tuple[dict[str, RunStyle], dict[str, tuple[str, int]], dict]:
    root = _safe_fromstring(header_xml)  # nosemgrep
    hangul_fonts: dict[str, str] = {}
    hft_fonts: set[str] = set()
    ttf_fonts: set[str] = set()
    human_count = 0
    aliases_found: set[str] = set()
    for ff in root.iter():
        if _tag(ff) == "fontface" and ff.attrib.get("lang") == "HANGUL":
            for f in ff:
                if _tag(f) == "font":
                    fid = f.attrib.get("id", "0")
                    face = f.attrib.get("face", "휴먼명조")
                    ftype = f.attrib.get("type", "TTF").upper()
                    hangul_fonts[fid] = face
                    if ftype == "HFT":
                        hft_fonts.add(face)
                    else:
                        ttf_fonts.add(face)
                    if face == "휴먼명조":
                        human_count += 1
                    if face in _LEGACY_MYEONGJO_ALIASES:
                        aliases_found.add(face)

    char_styles: dict[str, RunStyle] = {}
    lang_ref_drift_count = 0
    for cp in root.iter():
        if _tag(cp) == "charPr":
            cid = cp.attrib.get("id", "0")
            height = int(cp.attrib.get("height", "1000"))
            color = cp.attrib.get("textColor", "#000000")
            font_id = "0"
            ratio = 100
            spacing = 0
            bold = False
            for ch in cp:
                t = _tag(ch)
                if t == "fontRef":
                    font_id = ch.attrib.get("hangul", "0")
                    refs = {ch.attrib.get(l, font_id) for l in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user")}
                    if len(refs) > 1:
                        lang_ref_drift_count += 1
                elif t == "ratio":
                    ratio = int(ch.attrib.get("hangul", "100"))
                elif t == "spacing":
                    spacing = int(ch.attrib.get("hangul", "0"))
                elif t == "bold":
                    bold = True
            char_styles[cid] = RunStyle(
                font=hangul_fonts.get(font_id, "휴먼명조"),
                size_pt=round(height / 100.0, 2),
                bold=bold,
                ratio=ratio,
                spacing=spacing,
                color=color,
            )

    para_props: dict[str, tuple[str, int]] = {}
    for pp in root.iter():
        if _tag(pp) == "paraPr":
            pid = pp.attrib.get("id", "0")
            align = "JUSTIFY"
            line_sp = 150
            for ch in pp.iter():
                t = _tag(ch)
                if t == "align":
                    align = ch.attrib.get("horizontal", "JUSTIFY")
                elif t == "lineSpacing" and ch.attrib.get("type", "PERCENT") == "PERCENT":
                    try:
                        line_sp = int(ch.attrib.get("value", "150"))
                    except ValueError:
                        pass
            para_props[pid] = (align, line_sp)

    bf_fills: dict[str, dict[str, str]] = {}
    for bf_el in root.iter():
        if _tag(bf_el) == "borderFill":
            bid = bf_el.attrib.get("id", "")
            bf_info: dict[str, str] = {
                "fill": "",
                "left_type": "",
                "left_color": "",
                "right_type": "",
                "right_color": "",
                "top_type": "",
                "top_width": "",
                "top_color": "",
                "bottom_type": "",
                "bottom_width": "",
                "bottom_color": "",
            }
            for ch in bf_el.iter():
                t = _tag(ch)
                if t == "winBrush":
                    bf_info["fill"] = ch.attrib.get("faceColor", "").upper()
                elif t == "leftBorder":
                    bf_info["left_type"] = ch.attrib.get("type", "").upper()
                    bf_info["left_color"] = ch.attrib.get("color", "").upper()
                elif t == "rightBorder":
                    bf_info["right_type"] = ch.attrib.get("type", "").upper()
                    bf_info["right_color"] = ch.attrib.get("color", "").upper()
                elif t == "topBorder":
                    bf_info["top_type"] = ch.attrib.get("type", "").upper()
                    bf_info["top_width"] = ch.attrib.get("width", "")
                    bf_info["top_color"] = ch.attrib.get("color", "").upper()
                elif t == "bottomBorder":
                    bf_info["bottom_type"] = ch.attrib.get("type", "").upper()
                    bf_info["bottom_width"] = ch.attrib.get("width", "")
                    bf_info["bottom_color"] = ch.attrib.get("color", "").upper()
            bf_fills[bid] = bf_info

    diag = {
        "hft_fonts": sorted(hft_fonts),
        "ttf_fonts": sorted(ttf_fonts),
        "duplicate_human_myeongjo": human_count > 1,
        "lang_ref_drift_count": lang_ref_drift_count,
        "legacy_myeongjo_aliases": sorted(aliases_found),
        "bf_fills": bf_fills,
    }
    return char_styles, para_props, diag


def _extract_run_text(run_node: ET.Element) -> str:
    parts: list[str] = []
    for child in run_node:
        t = _tag(child)
        if t == "t":
            if child.text:
                parts.append(child.text)
            for inner in child:
                it = _tag(inner)
                if it == "lineBreak":
                    parts.append("\n")
                elif it == "tab":
                    parts.append("\t")
                elif it == "fwSpace":
                    parts.append("\u2007")
                if inner.tail:
                    parts.append(inner.tail)
        elif t == "lineBreak":
            parts.append("\n")
        elif t == "tab":
            parts.append("\t")
    return "".join(parts)


def _parse_paragraph_node(
    p_node: ET.Element,
    *,
    index: int,
    location: str,
    char_styles: dict[str, RunStyle],
    para_props: dict[str, tuple[str, int]],
    in_table: bool,
) -> tuple[ParagraphItem, list[ET.Element]]:
    para_pr_id = p_node.attrib.get("paraPrIDRef", "0")
    align, line_sp = para_props.get(para_pr_id, ("JUSTIFY", 160))
    page_brk = p_node.attrib.get("pageBreak") == "1"
    runs: list[TextRun] = []
    embedded_tables: list[ET.Element] = []

    for child in p_node:
        if _tag(child) == "run":
            cid = child.attrib.get("charPrIDRef", "0")
            st = char_styles.get(cid, RunStyle())
            for r_ch in child:
                if _tag(r_ch) == "tbl":
                    embedded_tables.append(r_ch)
            txt = _extract_run_text(child)
            if txt or not runs:
                if runs and runs[-1].style == st and txt:
                    runs[-1].text += txt
                else:
                    runs.append(TextRun(text=txt, style=st))

    if not runs:
        runs.append(TextRun(text="", style=RunStyle()))

    para = ParagraphItem(
        index=index,
        runs=runs,
        align=align,
        page_break=page_brk,
        line_spacing=line_sp,
        location=location,
        raw_para_pr_id=para_pr_id,
        in_table=in_table,
    )
    return para, embedded_tables


def extract_table_geometries(raw_hwpx: bytes) -> list[dict]:
    """Extract exact OWPML table & cell dimensions (HWPUNIT) and borderFillIDRefs per section."""
    _infos, entries = _read_safe_zip_entries(raw_hwpx)
    section_names = sorted(
        (n for n in entries if _SECTION_RE.match(n)),
        key=lambda n: int(_SECTION_RE.match(n).group(1)),  # type: ignore[union-attr]
    )
    out: list[dict] = []
    for sec_name in section_names:
        sec_root = _safe_fromstring(entries[sec_name])  # nosemgrep
        tbl_idx = 0
        for p_node in sec_root:
            if _tag(p_node) != "p":
                continue
            for run_ch in p_node:
                if _tag(run_ch) != "run":
                    continue
                for r_ch in run_ch:
                    if _tag(r_ch) != "tbl":
                        continue
                    tbl_idx += 1
                    sz_w, sz_h = 0, 0
                    for tc_el in r_ch:
                        if _tag(tc_el) == "sz":
                            sz_w = int(tc_el.attrib.get("width", "0"))
                            sz_h = int(tc_el.attrib.get("height", "0"))
                            break
                    cells_geo: list[dict] = []
                    r_fb = 0
                    for tr in r_ch:
                        if _tag(tr) != "tr":
                            continue
                        c_fb = 0
                        for tc in tr:
                            if _tag(tc) != "tc":
                                continue
                            ca, ra = c_fb, r_fb
                            cs, rs = 1, 1
                            cw, ch_v = 0, 0
                            for tc_ch in tc:
                                tt = _tag(tc_ch)
                                if tt == "cellAddr":
                                    ca = int(tc_ch.attrib.get("colAddr", c_fb))
                                    ra = int(tc_ch.attrib.get("rowAddr", r_fb))
                                elif tt == "cellSpan":
                                    cs = int(tc_ch.attrib.get("colSpan", "1"))
                                    rs = int(tc_ch.attrib.get("rowSpan", "1"))
                                elif tt == "cellSz":
                                    cw = int(tc_ch.attrib.get("width", "0"))
                                    ch_v = int(tc_ch.attrib.get("height", "0"))
                            cells_geo.append({
                                "r": ra,
                                "c": ca,
                                "rs": rs,
                                "cs": cs,
                                "w": cw,
                                "h": ch_v,
                                "bf": tc.attrib.get("borderFillIDRef", ""),
                            })
                            c_fb += 1
                        r_fb += 1
                    out.append({
                        "sec": sec_name,
                        "tbl_idx": tbl_idx,
                        "width": sz_w,
                        "height": sz_h,
                        "cells": cells_geo,
                    })
    return out


def read_hwpx_bytes(raw: bytes, filename: str = "document.hwpx") -> DocumentModel:
    """Parse OWPML (.hwpx) bytes into a unified DocumentModel preserving exact table dimensions & styling."""
    _infos, entries = _read_safe_zip_entries(raw)
    if "Contents/header.xml" not in entries:
        raise HwpxFormatError("Contents/header.xml을 찾을 수 없습니다.")
    char_styles, para_props, font_diag = _parse_header_styles(entries["Contents/header.xml"])
    bf_fills: dict[str, dict[str, str]] = font_diag.get("bf_fills") or {}

    section_names = sorted(
        (n for n in entries if _SECTION_RE.match(n)),
        key=lambda n: int(_SECTION_RE.match(n).group(1)),  # type: ignore[union-attr]
    )
    if not section_names:
        raise HwpxFormatError("Contents/section*.xml을 찾을 수 없습니다.")

    blocks: list[BlockItem] = []
    para_counter = 0
    table_counter = 0
    fonts_seen: set[str] = set()

    def parse_table_node(tbl_node: ET.Element, loc_prefix: str) -> TableItem:
        nonlocal para_counter, table_counter
        table_counter += 1
        t_idx = table_counter
        row_cnt = int(tbl_node.attrib.get("rowCnt", "0"))
        col_cnt = int(tbl_node.attrib.get("colCnt", "0"))
        cells: list[TableCell] = []
        nested_tables: list[ET.Element] = []

        r_fallback = 0
        for child in tbl_node:
            if _tag(child) != "tr":
                continue
            c_fallback = 0
            for tc in child:
                if _tag(tc) != "tc":
                    continue
                is_hdr = tc.attrib.get("header") == "1"
                col_addr, row_addr = c_fallback, r_fallback
                col_span, row_span = 1, 1
                cw, ch_hwp = 0, 0
                sub_paras: list[ParagraphItem] = []
                bf_ref = tc.attrib.get("borderFillIDRef", "")
                b_preset: str | None = None
                bm = bf_fills.get(bf_ref, {})
                fill_c = bm.get("fill", "")
                if bf_ref.isdigit() and int(bf_ref) in _BF_ID_TO_BORDER_PRESET:
                    bid_i = int(bf_ref)
                    exp_fill = _EXPECTED_BF_FILL.get(bid_i, "")
                    if not exp_fill or not fill_c or fill_c == exp_fill:
                        b_preset = _BF_ID_TO_BORDER_PRESET[bid_i]
                if b_preset is None and bm:
                    if fill_c == "#DFE6F7":
                        b_preset = "callout_blue_dash" if bm.get("top_type") == "DOT" else "banner_navy"
                    elif fill_c == "#003366":
                        b_preset = "badge_dark_navy"
                    elif fill_c == "#FDFEEB":
                        b_preset = "strip_cream"
                    elif fill_c == "#154194":
                        b_preset = "cover_navy_bar"
                    elif bm.get("top_color") == "#315F97":
                        b_preset = "badge_outline"
                    elif bm.get("top_color") == "#003366" and fill_c == "#FFFFFF":
                        b_preset = "cover_div_box"

                for tc_ch in tc:
                    tt = _tag(tc_ch)
                    if tt == "cellAddr":
                        col_addr = int(tc_ch.attrib.get("colAddr", c_fallback))
                        row_addr = int(tc_ch.attrib.get("rowAddr", r_fallback))
                    elif tt == "cellSpan":
                        col_span = max(1, int(tc_ch.attrib.get("colSpan", "1")))
                        row_span = max(1, int(tc_ch.attrib.get("rowSpan", "1")))
                    elif tt == "cellSz":
                        cw = int(tc_ch.attrib.get("width", "0"))
                        ch_hwp = int(tc_ch.attrib.get("height", "0"))

                for tc_ch in tc:
                    if _tag(tc_ch) != "subList":
                        continue
                    cp_i = 0
                    for p_node in tc_ch:
                        if _tag(p_node) != "p":
                            continue
                        para_counter += 1
                        p_obj, emb = _parse_paragraph_node(
                            p_node,
                            index=para_counter,
                            location=f"{loc_prefix}/tbl[{t_idx}]/r{row_addr}c{col_addr}/p[{cp_i}]",
                            char_styles=char_styles,
                            para_props=para_props,
                            in_table=True,
                        )
                        cp_i += 1
                        for rn in p_obj.runs:
                            if rn.text.strip():
                                fonts_seen.add(rn.style.font)
                        sub_paras.append(p_obj)
                        nested_tables.extend(emb)

                cells.append(
                    TableCell(
                        row=row_addr,
                        col=col_addr,
                        row_span=row_span,
                        col_span=col_span,
                        paragraphs=sub_paras or [ParagraphItem(index=para_counter, runs=[TextRun(text="")], in_table=True)],
                        width_hwp=cw,
                        height_hwp=ch_hwp,
                        is_header=(is_hdr or row_addr == 0),
                        border_preset=b_preset,
                    )
                )
                c_fallback += 1
            r_fallback += 1

        max_r = max([row_cnt] + [c.row + c.row_span for c in cells])
        max_c = max([col_cnt] + [c.col + c.col_span for c in cells])
        col_ws = [max((c.width_hwp for c in cells if c.col == ci and c.col_span == 1), default=0) for ci in range(max_c)]
        row_hs = [max((c.height_hwp for c in cells if c.row == ri and c.row_span == 1), default=0) for ri in range(max_r)]
        style_preset_val = _infer_table_style_preset([c.border_preset for c in cells])

        cell_bfs: dict[tuple[int, int], dict[str, str]] = {}
        r_bf_fb = 0
        for child in tbl_node:
            if _tag(child) != "tr":
                continue
            c_bf_fb = 0
            for tc in child:
                if _tag(tc) != "tc":
                    continue
                ca_bf, ra_bf = c_bf_fb, r_bf_fb
                for tc_ch in tc:
                    if _tag(tc_ch) == "cellAddr":
                        ca_bf = int(tc_ch.attrib.get("colAddr", c_bf_fb))
                        ra_bf = int(tc_ch.attrib.get("rowAddr", r_bf_fb))
                        break
                bf_ref_k = tc.attrib.get("borderFillIDRef", "")
                if bf_ref_k in bf_fills:
                    cell_bfs[(ra_bf, ca_bf)] = bf_fills[bf_ref_k]
                c_bf_fb += 1
            r_bf_fb += 1

        hdr_bf = next((cell_bfs[(c.row, c.col)] for c in cells if c.row == 0 and (c.row, c.col) in cell_bfs), {})
        left_body_bf = next((cell_bfs[(c.row, c.col)] for c in cells if c.row > 0 and c.col == 0 and (c.row, c.col) in cell_bfs), {})
        right_body_bf = next((cell_bfs[(c.row, c.col)] for c in cells if c.row > 0 and c.col + c.col_span >= max_c and (c.row, c.col) in cell_bfs), {})
        single_bf = cell_bfs.get((0, 0), {}) if (max_r == 1 and max_c == 1) else {}
        badge0_bf = cell_bfs.get((0, 0), {}) if (max_r == 1 and max_c in (2, 3)) else {}
        badge2_bf = cell_bfs.get((0, max_c - 1), {}) if (max_r == 1 and max_c in (2, 3)) else {}
        first_txt = cells[0].text.strip() if cells else ""
        table_style_samples.append({
            "rows": max_r,
            "cols": max_c,
            "style_preset": style_preset_val,
            "first_text": first_txt,
            "header_bf": hdr_bf,
            "left_body_bf": left_body_bf,
            "right_body_bf": right_body_bf,
            "single_cell_bf": single_bf,
            "badge0_bf": badge0_bf,
            "badge2_bf": badge2_bf,
        })

        tbl = TableItem(
            index=t_idx,
            rows=max_r,
            cols=max_c,
            cells=cells,
            location=f"{loc_prefix}/tbl[{t_idx}]",
            style_preset=style_preset_val,
            col_widths_hwp=col_ws if all(w > 0 for w in col_ws) else [],
            row_heights_hwp=row_hs if all(h > 0 for h in row_hs) else [],
        )
        return tbl

    page_layout_meta: dict[str, object] = {}
    header_footer_meta: dict[str, object] = {}
    table_style_samples: list[dict] = []
    for sec_name in section_names:
        table_counter = 0
        sec_root = _safe_fromstring(entries[sec_name])  # nosemgrep
        if not page_layout_meta:
            page_pr_el = next((el for el in sec_root.iter() if _tag(el) == "pagePr"), None)
            margin_el = next((el for el in page_pr_el.iter() if _tag(el) == "margin"), None) if page_pr_el is not None else None
            if page_pr_el is not None and margin_el is not None:
                pw = int(page_pr_el.attrib.get("width", PAPER_WIDTH_HWP))
                ph = int(page_pr_el.attrib.get("height", PAPER_HEIGHT_HWP))
                ml = int(margin_el.attrib.get("left", MARGIN_LEFT_HWP))
                mr = int(margin_el.attrib.get("right", MARGIN_RIGHT_HWP))
                mt = int(margin_el.attrib.get("top", MARGIN_TOP_HWP))
                mb = int(margin_el.attrib.get("bottom", MARGIN_BOTTOM_HWP))
                mh = int(margin_el.attrib.get("header", MARGIN_HEADER_HWP))
                mf = int(margin_el.attrib.get("footer", MARGIN_FOOTER_HWP))
                mg = int(margin_el.attrib.get("gutter", "0"))
                raw_land = page_pr_el.attrib.get("landscape", "WIDELY")
                if raw_land == "NARROWLY" and pw < ph:
                    pw, ph = ph, pw
                land_str = "NARROWLY" if pw > ph else "WIDELY"
                page_layout_meta = {
                    "width": pw,
                    "height": ph,
                    "landscape": land_str,
                    "left": ml,
                    "right": mr,
                    "top": mt,
                    "bottom": mb,
                    "header": mh,
                    "footer": mf,
                    "gutter": mg,
                    "content_width": pw - ml - mr,
                }
        if sec_name == section_names[0]:
            for el in sec_root.iter():
                et_name = _tag(el)
                if et_name in ("header", "footer"):
                    sub = next((c for c in el if _tag(c) == "subList"), None)
                    hf_lines: list[str] = []
                    hf_align = "RIGHT" if et_name == "header" else "CENTER"
                    if sub is not None:
                        for idx_hp, hp_el in enumerate(sub):
                            if _tag(hp_el) != "p":
                                continue
                            if idx_hp == 0:
                                pp_id = hp_el.attrib.get("paraPrIDRef", "0")
                                hf_align = para_props.get(pp_id, (hf_align, 150))[0]
                            p_txt = "".join(_extract_run_text(rc) for rc in hp_el if _tag(rc) == "run").strip()
                            if p_txt:
                                hf_lines.append(p_txt)
                    if hf_lines and f"{et_name}_text" not in header_footer_meta:
                        header_footer_meta[f"{et_name}_text"] = "\n".join(hf_lines)
                        header_footer_meta[f"{et_name}_align"] = hf_align
                elif et_name == "pageNum" and not header_footer_meta.get("has_page_num"):
                    header_footer_meta["has_page_num"] = True
                    header_footer_meta["page_num_pos"] = el.attrib.get("pos", "BOTTOM_CENTER")
                    header_footer_meta["page_num_format"] = el.attrib.get("formatType", "DIGIT")
                    header_footer_meta["page_num_side_char"] = el.attrib.get("sideChar", "-")
        p_idx = 0
        for ch in sec_root:
            if _tag(ch) != "p":
                continue
            para_counter += 1
            p_obj, emb_tables = _parse_paragraph_node(
                ch,
                index=para_counter,
                location=f"{sec_name}/p[{p_idx}]",
                char_styles=char_styles,
                para_props=para_props,
                in_table=False,
            )
            p_idx += 1
            if p_obj.text or not emb_tables:
                for rn in p_obj.runs:
                    if rn.text.strip():
                        fonts_seen.add(rn.style.font)
                blocks.append(BlockItem(kind="paragraph", paragraph=p_obj))
            for tbl_el in emb_tables:
                tbl = parse_table_node(tbl_el, sec_name)
                blocks.append(BlockItem(kind="table", table=tbl))

    return DocumentModel(
        filename=filename,
        source_format="hwpx",
        blocks=blocks,
        fonts_used=sorted(fonts_seen),
        metadata={
            "sections": len(section_names),
            "font_diagnostics": font_diag,
            "page_layout": page_layout_meta,
            "header_footer": header_footer_meta,
            "table_style_samples": table_style_samples,
        },
    )


# ---------------------------------------------------------------------------
# Canonical OWPML (.hwpx) Builder & Multi-Dept Book Merger
# ---------------------------------------------------------------------------

LEGACY_MIXED_COMPANIONS: tuple[str, ...] = ("HCI Poppy", "한양신명조", "명조")
_LEGACY_MIXED_LANG_MAP: dict[str, str] = {
    "hangul": "휴먼명조",
    "latin": "HCI Poppy",
    "hanja": "한양신명조",
    "japanese": "한양신명조",
    "other": "한양신명조",
    "symbol": "한양신명조",
    "user": "명조",
}
_FONTREF_LANGS: tuple[str, ...] = ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user")


def _resolve_font_ref_map(font_name: str, font_id_by_name: dict[str, str], mode: str) -> dict[str, str]:
    hm_fid = font_id_by_name.get("휴먼명조", "0")
    if mode == "legacy_mixed_hft" and font_name == "휴먼명조":
        return {lang: font_id_by_name.get(target, hm_fid) for lang, target in _LEGACY_MIXED_LANG_MAP.items()}
    fid = font_id_by_name.get(font_name, hm_fid)
    return {lang: fid for lang in _FONTREF_LANGS}


def _configure_font_node(node: ET.Element, face: str, mode: str, hh_ns: str) -> None:
    """Apply HFT/TTF type and <hh:substFont> fallback rules in-place on an <hh:font> element."""
    for sub in list(node):
        if _tag(sub) == "substFont":
            node.remove(sub)
    need_subst = False
    if mode == "legacy_mixed_hft":
        if face in LEGACY_MIXED_COMPANIONS:
            node.attrib["type"] = "HFT"
            need_subst = True
        else:
            node.attrib["type"] = "TTF"
    elif mode == "legacy_hft" and face == "휴먼명조":
        node.attrib["type"] = "HFT"
        need_subst = True
    else:
        node.attrib["type"] = "TTF"
    node.attrib["isEmbedded"] = "0"
    if need_subst:
        ET.SubElement(
            node,
            f"{hh_ns}substFont",
            {"face": "휴먼명조", "type": "TTF", "isEmbedded": "0", "binaryItemIDRef": ""},
        )


class _StyleRegistry:
    """Dynamically registers fonts, charPrs, paraPrs, and borderFills for clean OWPML generation."""

    def __init__(
        self,
        *,
        font_compat_mode: str = "legacy_mixed_hft",
        table_theme: dict | None = None,
        default_body_ls: int = 150,
    ) -> None:
        self.font_compat_mode = font_compat_mode
        self.table_theme = default_table_theme()
        if table_theme:
            self.table_theme.update(table_theme)
        self.default_body_ls = int(default_body_ls) if 80 <= int(default_body_ls) <= 300 else 150
        self.fonts: list[str] = list(CANONICAL_FONTS)
        if font_compat_mode == "legacy_mixed_hft":
            for comp in LEGACY_MIXED_COMPANIONS:
                if comp not in self.fonts:
                    self.fonts.append(comp)
        self.char_map: dict[tuple[str, int, bool, int, int, str], int] = {}
        self.char_list: list[tuple[int, str, int, bool, int, int, str]] = []
        self.para_map: dict[tuple[str, int, int, int, int, int, str], int] = {}
        self.para_list: list[tuple[int, str, int, int, int, int, int, str]] = []

        # Ensure default id 0 exists (휴먼명조 15pt, JUSTIFY, template body line spacing)
        self.get_char_id(RunStyle(font="휴먼명조", size_pt=15.0, bold=False, ratio=100, spacing=0))
        self.get_para_id(align="JUSTIFY", left=0, intent=0, prev=0, nxt=100, line_sp=self.default_body_ls, break_non_latin="KEEP_WORD")
        # id 1 for header/table cells
        self.get_para_id(align="LEFT", left=0, intent=0, prev=0, nxt=0, line_sp=130, break_non_latin="BREAK_WORD")
        self.get_para_id(align="CENTER", left=0, intent=0, prev=0, nxt=0, line_sp=130, break_non_latin="BREAK_WORD")

    def get_font_id(self, font_name: str) -> int:
        f = font_name.strip() or "휴먼명조"
        if f not in self.fonts:
            self.fonts.append(f)
        return self.fonts.index(f)

    def get_char_id(self, st: RunStyle) -> int:
        height = max(100, int(round(st.size_pt * 100)))
        key = (st.font, height, bool(st.bold), int(st.ratio), int(st.spacing), st.color or "#000000")
        if key in self.char_map:
            return self.char_map[key]
        cid = len(self.char_list)
        self.get_font_id(st.font)
        self.char_map[key] = cid
        self.char_list.append((cid, *key))
        return cid

    def get_para_id(
        self,
        *,
        align: str = "JUSTIFY",
        left: int = 0,
        intent: int = 0,
        prev: int = 0,
        nxt: int = 100,
        line_sp: int = 160,
        break_non_latin: str = "KEEP_WORD",
    ) -> int:
        key = (align, left, intent, prev, nxt, line_sp, break_non_latin)
        if key in self.para_map:
            return self.para_map[key]
        pid = len(self.para_list)
        self.para_map[key] = pid
        self.para_list.append((pid, *key))
        return pid

    def header_xml(self) -> str:
        font_el_parts: list[str] = []
        for i, f in enumerate(self.fonts):
            need_hft_subst = (
                (self.font_compat_mode == "legacy_hft" and f == "휴먼명조")
                or (self.font_compat_mode == "legacy_mixed_hft" and f in LEGACY_MIXED_COMPANIONS)
            )
            if need_hft_subst:
                font_el_parts.append(
                    f'<hh:font id="{i}" face="{escape(f)}" type="HFT" isEmbedded="0">'
                    '<hh:substFont face="휴먼명조" type="TTF" isEmbedded="0" binaryItemIDRef=""/></hh:font>'
                )
            else:
                font_el_parts.append(f'<hh:font id="{i}" face="{escape(f)}" type="TTF" isEmbedded="0"/>')
        font_items = "".join(font_el_parts)
        fontfaces = "".join(
            f'<hh:fontface lang="{lang}" fontCnt="{len(self.fonts)}">{font_items}</hh:fontface>'
            for lang in ("HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER")
        )

        th = self.table_theme
        open_sides = bool(th.get("open_sides", True))
        hdr_fill = escape(str(th.get("header_fill") or "#D9D9D9"))
        body_bc = escape(str(th.get("body_border_color") or "#666666"))
        hdr_top_col = escape(str(th.get("header_top_color") or "#000000"))
        hdr_top_w = escape(str(th.get("header_top_width") or "0.4 mm"))
        hdr_bot_type = escape(str(th.get("header_bottom_type") or "DOUBLE_SLIM"))
        hdr_bot_col = escape(str(th.get("header_bottom_color") or "#000000"))
        hdr_bot_w = escape(str(th.get("header_bottom_width") or "0.5 mm"))
        ban_fill = escape(str(th.get("banner_fill") or "#DFE6F7"))
        ban_col = escape(str(th.get("banner_border_color") or "#002978"))
        bdg_fill = escape(str(th.get("badge_fill") or "#003366"))
        bdg_out_col = escape(str(th.get("badge_outline_color") or "#315F97"))
        str_fill = escape(str(th.get("strip_fill") or "#FDFEEB"))
        str_col = escape(str(th.get("strip_border_color") or "#000000"))
        cal_fill = escape(str(th.get("callout_fill") or "#DFE6F7"))
        cal_col = escape(str(th.get("callout_border_color") or "#315F97"))
        cov_bar_fill = escape(str(th.get("cover_bar_fill") or "#154194"))
        cov_box_col = escape(str(th.get("cover_box_color") or "#003366"))

        none_b = ("NONE", "0.1 mm", "#000000")
        thin_gray = ("SOLID", "0.12 mm", body_bc)
        outer_l = none_b if open_sides else thin_gray
        outer_r = none_b if open_sides else thin_gray
        top_blk = ("SOLID", hdr_top_w, hdr_top_col)
        dbl_blk = (hdr_bot_type, hdr_bot_w, hdr_bot_col)
        bot_close = ("SOLID", hdr_top_w, hdr_top_col) if open_sides else thin_gray
        navy_line = ("SOLID", "0.5 mm", ban_col)
        badge_edge = ("SOLID", "0.12 mm", bdg_fill)
        outline_blue = ("SOLID", "0.25 mm", bdg_out_col)
        strip_line = ("SOLID", "0.15 mm", str_col)
        dot_blue = ("DOT", "0.12 mm", cal_col)
        cover_box_line = ("SOLID", "0.4 mm", cov_box_col)

        def bf(ident: int, left, right, top, bottom, fill: str | None, diag: bool = False) -> str:
            sides = (
                f'<hh:leftBorder type="{left[0]}" width="{left[1]}" color="{left[2]}"/>'
                f'<hh:rightBorder type="{right[0]}" width="{right[1]}" color="{right[2]}"/>'
                f'<hh:topBorder type="{top[0]}" width="{top[1]}" color="{top[2]}"/>'
                f'<hh:bottomBorder type="{bottom[0]}" width="{bottom[1]}" color="{bottom[2]}"/>'
            )
            diag_xml = (
                '<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/>'
                if diag
                else '<hh:diagonal type="NONE" width="0.1 mm" color="#000000"/>'
            )
            brush = (
                f'<hc:fillBrush><hc:winBrush faceColor="{fill}" hatchColor="#999999" alpha="0"/></hc:fillBrush>'
                if fill is not None
                else ""
            )
            return (
                f'<hh:borderFill id="{ident}" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">'
                '<hh:slash type="NONE" Crooked="0" isCounter="0"/><hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
                f"{sides}{diag_xml}{brush}</hh:borderFill>"
            )

        fills = [
            bf(1, none_b, none_b, none_b, none_b, None, diag=True),
            bf(2, none_b, none_b, none_b, none_b, "none", diag=True),
            bf(3, thin_gray, thin_gray, top_blk, dbl_blk, hdr_fill),            # tbl_header_gray_double
            bf(4, thin_gray, thin_gray, thin_gray, thin_gray, "#FFFFFF"),        # tbl_body_mid
            bf(5, none_b, none_b, navy_line, navy_line, ban_fill),               # banner_navy
            bf(6, badge_edge, badge_edge, badge_edge, badge_edge, bdg_fill),     # badge_dark_navy
            bf(7, none_b, none_b, none_b, none_b, None),                         # badge_spacer
            bf(8, outline_blue, outline_blue, outline_blue, outline_blue, "#FFFFFF"),  # badge_outline
            bf(9, none_b, none_b, strip_line, strip_line, str_fill),             # strip_cream
            bf(10, dot_blue, dot_blue, dot_blue, dot_blue, cal_fill),            # callout_blue_dash
            bf(11, none_b, none_b, none_b, none_b, cov_bar_fill),                # cover_navy_bar
            bf(12, none_b, none_b, none_b, none_b, "#FFFFFF"),                   # cover_title_mid
            bf(13, outer_l, thin_gray, thin_gray, thin_gray, "#FFFFFF"),         # tbl_body_left
            bf(14, thin_gray, outer_r, thin_gray, thin_gray, "#FFFFFF"),         # tbl_body_right
            bf(15, outer_l, thin_gray, top_blk, dbl_blk, hdr_fill),              # tbl_header_left
            bf(16, thin_gray, outer_r, top_blk, dbl_blk, hdr_fill),              # tbl_header_right
            bf(17, thin_gray, thin_gray, thin_gray, bot_close, "#FFFFFF"),       # tbl_body_bottom_mid
            bf(18, outer_l, thin_gray, thin_gray, bot_close, "#FFFFFF"),         # tbl_body_bottom_left
            bf(19, thin_gray, outer_r, thin_gray, bot_close, "#FFFFFF"),         # tbl_body_bottom_right
            bf(20, cover_box_line, cover_box_line, cover_box_line, cover_box_line, "#FFFFFF"),  # cover_div_box
        ]

        font_id_map = {f: str(i) for i, f in enumerate(self.fonts)}
        char_props_xml: list[str] = []
        for cid, font_name, height, bold, ratio, spacing, color in self.char_list:
            fref_map = _resolve_font_ref_map(font_name, font_id_map, self.font_compat_mode)
            f_attrs = " ".join(f'{l}="{fref_map[l]}"' for l in _FONTREF_LANGS)
            r_attrs = " ".join(f'{l}="{ratio}"' for l in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user"))
            s_attrs = " ".join(f'{l}="{spacing}"' for l in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user"))
            h_attrs = " ".join(f'{l}="100"' for l in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user"))
            z_attrs = " ".join(f'{l}="0"' for l in ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user"))
            char_props_xml.append(
                f'<hh:charPr id="{cid}" height="{height}" textColor="{escape(color)}" shadeColor="none" '
                f'useFontSpace="0" useKerning="0" symMark="NONE" borderFillIDRef="2">'
                f'<hh:fontRef {f_attrs}/><hh:ratio {r_attrs}/><hh:spacing {s_attrs}/><hh:relSz {h_attrs}/><hh:offset {z_attrs}/>'
                f'{"<hh:bold/>" if bold else ""}'
                '<hh:underline type="NONE" shape="SOLID" color="#000000"/>'
                '<hh:strikeout shape="NONE" color="#000000"/>'
                '<hh:outline type="NONE"/><hh:shadow type="NONE" color="#C0C0C0" offsetX="10" offsetY="10"/></hh:charPr>'
            )

        para_props_xml: list[str] = []
        for pid, align, left, intent, prev, nxt, line_sp, bnl in self.para_list:
            def _margin_block(scale: int) -> str:
                return (
                    f'<hh:margin><hc:intent value="{intent * scale}" unit="HWPUNIT"/>'
                    f'<hc:left value="{left * scale}" unit="HWPUNIT"/><hc:right value="0" unit="HWPUNIT"/>'
                    f'<hc:prev value="{prev * scale}" unit="HWPUNIT"/><hc:next value="{nxt * scale}" unit="HWPUNIT"/></hh:margin>'
                    f'<hh:lineSpacing type="PERCENT" value="{line_sp}" unit="HWPUNIT"/>'
                )

            para_props_xml.append(
                f'<hh:paraPr id="{pid}" tabPrIDRef="0" condense="0" fontLineHeight="0" snapToGrid="1" suppressLineNumbers="0" checked="0">'
                f'<hh:align horizontal="{align}" vertical="BASELINE"/><hh:heading type="NONE" idRef="0" level="0"/>'
                f'<hh:breakSetting breakLatinWord="BREAK_WORD" breakNonLatinWord="{bnl}" '
                f'widowOrphan="0" keepWithNext="0" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/>'
                '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/>'
                f'<hp:switch><hp:case hp:required-namespace="http://www.hancom.co.kr/hwpml/2016/HwpUnitChar">{_margin_block(1)}</hp:case>'
                f'<hp:default>{_margin_block(2)}</hp:default></hp:switch>'
                '<hh:border borderFillIDRef="2" offsetLeft="0" offsetRight="0" top="0" bottom="0" connect="0" ignoreMargin="0"/></hh:paraPr>'
            )

        heads = "".join(
            f'<hh:paraHead start="1" level="{lv}" align="LEFT" useInstWidth="1" autoIndent="1" widthAdjust="0" '
            f'textOffsetType="PERCENT" textOffset="50" numFormat="DIGIT" charPrIDRef="4294967295" checkable="0">^{lv}.</hh:paraHead>'
            for lv in range(1, 8)
        )

        return (
            f'{XML_DECL}<hh:head {NAMESPACES} version="1.5" secCnt="1">'
            '<hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/><hh:refList>'
            f'<hh:fontfaces itemCnt="7">{fontfaces}</hh:fontfaces>'
            f'<hh:borderFills itemCnt="{len(fills)}">{"".join(fills)}</hh:borderFills>'
            f'<hh:charProperties itemCnt="{len(char_props_xml)}">{"".join(char_props_xml)}</hh:charProperties>'
            '<hh:tabProperties itemCnt="1"><hh:tabPr id="0" autoTabLeft="0" autoTabRight="0"/></hh:tabProperties>'
            f'<hh:numberings itemCnt="1"><hh:numbering id="1" start="0">{heads}</hh:numbering></hh:numberings>'
            f'<hh:paraProperties itemCnt="{len(para_props_xml)}">{"".join(para_props_xml)}</hh:paraProperties>'
            '<hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="바탕글" engName="Normal" paraPrIDRef="0" charPrIDRef="0" nextStyleIDRef="0" langID="1042" lockForm="0"/></hh:styles>'
            '</hh:refList><hh:compatibleDocument targetProgram="HWP201X"><hh:layoutCompatibility/></hh:compatibleDocument>'
            '<hh:docOption><hh:linkinfo path="" pageInherit="0" footnoteInherit="0"/></hh:docOption><hh:trackchageConfig flags="56"/></hh:head>'
        )


def _sec_pr_xml(
    page_layout: dict | None = None,
    header_footer: dict | None = None,
    reg: _StyleRegistry | None = None,
    pid_seq: list[int] | None = None,
) -> str:
    pg = default_page_layout()
    if page_layout:
        pg.update(page_layout)
    pw = int(pg.get("width", PAPER_WIDTH_HWP))
    ph = int(pg.get("height", PAPER_HEIGHT_HWP))
    # In Hancom OWPML, landscape="NARROWLY" swaps width/height; keeping "WIDELY" renders (pw, ph) verbatim for both portrait and landscape
    land = "WIDELY"
    ml = int(pg.get("left", MARGIN_LEFT_HWP))
    mr = int(pg.get("right", MARGIN_RIGHT_HWP))
    mt = int(pg.get("top", MARGIN_TOP_HWP))
    mb = int(pg.get("bottom", MARGIN_BOTTOM_HWP))
    mh = int(pg.get("header", MARGIN_HEADER_HWP))
    mf = int(pg.get("footer", MARGIN_FOOTER_HWP))
    mg = int(pg.get("gutter", 0))
    cw = max(10000, pw - ml - mr)

    note = (
        '<hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/>'
        '<hp:noteLine length="-1" type="SOLID" width="0.12 mm" color="#000000"/>'
        '<hp:noteSpacing betweenNotes="283" belowLine="567" aboveLine="850"/><hp:numbering type="CONTINUOUS" newNum="1"/>'
    )
    fills = "".join(
        f'<hp:pageBorderFill type="{kind}" borderFillIDRef="1" textBorder="PAPER" headerInside="0" footerInside="0" fillArea="PAPER">'
        '<hp:offset left="1417" right="1417" top="1417" bottom="1417"/></hp:pageBorderFill>'
        for kind in ("BOTH", "EVEN", "ODD")
    )
    margin = (
        f'<hp:margin header="{mh}" footer="{mf}" gutter="{mg}" '
        f'left="{ml}" right="{mr}" top="{mt}" bottom="{mb}"/>'
    )
    hf_ctrls: list[str] = []
    if header_footer and reg is not None and pid_seq is not None:
        hdr_txt = str(header_footer.get("header_text") or "").strip()
        if hdr_txt:
            hdr_align = str(header_footer.get("header_align") or "RIGHT")
            hp_p = ParagraphItem(
                index=0,
                runs=[TextRun(text=hdr_txt, style=RunStyle(font="맑은 고딕", size_pt=9.5, color="#555555"))],
                align=hdr_align,
                in_table=True,
                line_spacing=130,
            )
            hp_pxml = _render_paragraph_xml(hp_p, reg, pid_seq, is_first_doc_para=False, in_table=True)
            hf_ctrls.append(
                '<hp:ctrl><hp:header id="101" applyPageType="BOTH">'
                f'<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="TOP" linkListIDRef="0" linkListNextIDRef="0" '
                f'textWidth="{cw}" textHeight="{max(800, mh)}" hasTextRef="0" hasNumRef="0">{hp_pxml}</hp:subList>'
                '</hp:header></hp:ctrl>'
            )
        ftr_txt = str(header_footer.get("footer_text") or "").strip()
        if ftr_txt:
            ftr_align = str(header_footer.get("footer_align") or "CENTER")
            fp_p = ParagraphItem(
                index=0,
                runs=[TextRun(text=ftr_txt, style=RunStyle(font="맑은 고딕", size_pt=9.5, color="#555555"))],
                align=ftr_align,
                in_table=True,
                line_spacing=130,
            )
            fp_pxml = _render_paragraph_xml(fp_p, reg, pid_seq, is_first_doc_para=False, in_table=True)
            hf_ctrls.append(
                '<hp:ctrl><hp:footer id="102" applyPageType="BOTH">'
                f'<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="TOP" linkListIDRef="0" linkListNextIDRef="0" '
                f'textWidth="{cw}" textHeight="{max(800, mf)}" hasTextRef="0" hasNumRef="0">{fp_pxml}</hp:subList>'
                '</hp:footer></hp:ctrl>'
            )
        if header_footer.get("has_page_num"):
            pos = escape(str(header_footer.get("page_num_pos") or "BOTTOM_CENTER"))
            fmt = escape(str(header_footer.get("page_num_format") or "DIGIT"))
            side = escape(str(header_footer.get("page_num_side_char") or "-"))
            hf_ctrls.append(f'<hp:ctrl><hp:pageNum pos="{pos}" formatType="{fmt}" sideChar="{side}"/></hp:ctrl>')

    return (
        '<hp:secPr id="" textDirection="HORIZONTAL" spaceColumns="1134" tabStop="8000" tabStopVal="4000" tabStopUnit="HWPUNIT" '
        'outlineShapeIDRef="1" memoShapeIDRef="0" textVerticalWidthHead="0" masterPageCnt="0">'
        '<hp:grid lineGrid="0" charGrid="0" wonggojiFormat="0"/><hp:startNum pageStartsOn="BOTH" page="0" pic="0" tbl="0" equation="0"/>'
        '<hp:visibility hideFirstHeader="0" hideFirstFooter="0" hideFirstMasterPage="0" border="SHOW_ALL" fill="SHOW_ALL" hideFirstPageNum="0" hideFirstEmptyLine="0" showLineNumber="0"/>'
        '<hp:lineNumberShape restartType="0" countBy="0" distance="0" startNumber="0"/>'
        f'<hp:pagePr landscape="{land}" width="{pw}" height="{ph}" gutterType="LEFT_ONLY">{margin}</hp:pagePr>'
        f'<hp:footNotePr>{note}<hp:placement place="EACH_COLUMN" beneathText="0"/></hp:footNotePr>'
        f'<hp:endNotePr>{note}<hp:placement place="END_OF_DOCUMENT" beneathText="0"/></hp:endNotePr>'
        f'{fills}</hp:secPr><hp:ctrl><hp:colPr id="" type="NEWSPAPER" layout="LEFT" colCount="1" sameSz="1" sameGap="0"/></hp:ctrl>'
        f'{"".join(hf_ctrls)}'
    )


def _render_paragraph_xml(
    p: ParagraphItem,
    reg: _StyleRegistry,
    pid_seq: list[int],
    *,
    is_first_doc_para: bool = False,
    in_table: bool = False,
    content_width_hwp: int = CONTENT_WIDTH_HWP,
    page_layout: dict | None = None,
    header_footer: dict | None = None,
    default_body_ls: int = 150,
    default_table_ls: int = 130,
) -> str:
    pid_seq[0] += 1
    pid = pid_seq[0]
    left_hwp, intent_hwp = (0, 0) if in_table else LEVEL_INDENT.get(p.role, (0, 0))
    line_sp = p.line_spacing if 80 <= p.line_spacing <= 300 else (default_table_ls if in_table else default_body_ls)
    para_pr_id = reg.get_para_id(
        align=p.align or ("LEFT" if in_table else "JUSTIFY"),
        left=left_hwp,
        intent=intent_hwp,
        prev=0,
        nxt=0 if in_table else 100,
        line_sp=line_sp,
        break_non_latin="BREAK_WORD" if in_table else "KEEP_WORD",
    )
    runs_xml: list[str] = []
    if is_first_doc_para:
        sec_pr_xml = _sec_pr_xml(page_layout=page_layout, header_footer=header_footer, reg=reg, pid_seq=pid_seq)
        runs_xml.append(f'<hp:run charPrIDRef="0">{sec_pr_xml}</hp:run>')

    for r in p.runs:
        cid = reg.get_char_id(r.style)
        runs_xml.append(f'<hp:run charPrIDRef="{cid}"><hp:t xml:space="preserve">{_safe_xml_str(r.text)}</hp:t></hp:run>')

    if not p.runs:
        runs_xml.append('<hp:run charPrIDRef="0"><hp:t xml:space="preserve"></hp:t></hp:run>')

    lineseg_xml = ""
    if not in_table:
        lead_r = p.runs[-1] if p.runs else None
        primary_face = lead_r.style.font if lead_r else "휴먼명조"
        primary_size = p.max_size_pt or 15.0
        primary_ratio = lead_r.style.ratio if lead_r else 100
        primary_spacing = lead_r.style.spacing if lead_r else 0
        lineseg_xml = build_linesegarray_xml(
            p.text,
            face=primary_face,
            size_pt=primary_size,
            left_hwp=left_hwp,
            intent_hwp=intent_hwp,
            line_spacing_pct=line_sp,
            width_hwp=content_width_hwp,
            ratio_pct=primary_ratio,
            spacing_pct=primary_spacing,
        )

    p_brk = "1" if (p.page_break and not is_first_doc_para and not in_table) else "0"
    return (
        f'<hp:p id="{pid}" paraPrIDRef="{para_pr_id}" styleIDRef="0" pageBreak="{p_brk}" columnBreak="0" merged="0">'
        f'{"".join(runs_xml)}{lineseg_xml}</hp:p>'
    )


def _render_table_xml(
    tbl: TableItem,
    reg: _StyleRegistry,
    pid_seq: list[int],
    tbl_seq: list[int],
    *,
    fit_to_page: bool = False,
    content_width_hwp: int = CONTENT_WIDTH_HWP,
    default_table_ls: int = 130,
) -> str:
    tbl_seq[0] += 1
    tid = 1900000000 + tbl_seq[0]
    rows = max(1, tbl.rows)
    cols = max(1, tbl.cols)

    # Resolve exact column widths without rescaling pre-specified template dimensions
    if len(tbl.col_widths_hwp) == cols and all(w > 0 for w in tbl.col_widths_hwp):
        col_widths = [int(w) for w in tbl.col_widths_hwp]
    else:
        col_widths = [0] * cols
        for c in tbl.cells:
            if c.col_span == 1 and 0 <= c.col < cols and c.width_hwp > 0:
                col_widths[c.col] = max(col_widths[c.col], c.width_hwp)
        if sum(col_widths) <= 0 or any(w <= 0 for w in col_widths):
            even = content_width_hwp // cols
            col_widths = [even] * cols
            col_widths[-1] += content_width_hwp - sum(col_widths)

    if fit_to_page and tbl.style_preset != "cover_box":
        total_w = sum(col_widths)
        under_max = int(content_width_hwp * 0.85)
        target_w = max(10000, content_width_hwp - 287)
        # Preserve standard widths (85%..100% of active content width) at 0 HWPUNIT drift; only repair out-of-bounds widths
        if total_w > content_width_hwp or (
            0 < total_w < under_max
            and (
                tbl.style_preset in ("section_banner", "sub_badge", "task_strip", "callout_dashed", "data_table")
                or cols == 1
                or cols >= 3
            )
        ):
            if tbl.style_preset == "sub_badge" and cols == 3:
                col_widths = [2856, 566, max(5000, target_w - 3422)]
            else:
                scaled = [max(500, int(round(w * target_w / total_w))) for w in col_widths]
                diff = target_w - sum(scaled)
                if diff != 0 and scaled:
                    widest_i = max(range(len(scaled)), key=lambda i: scaled[i])
                    scaled[widest_i] = max(500, scaled[widest_i] + diff)
                col_widths = scaled

    # Build grid occupancy to guarantee valid OWPML row/cell placement
    grid: list[list[TableCell | None]] = [[None] * cols for _ in range(rows)]
    anchors: dict[tuple[int, int], TableCell] = {}
    for cell in tbl.cells:
        r0 = max(0, min(rows - 1, cell.row))
        c0 = max(0, min(cols - 1, cell.col))
        rs = max(1, min(rows - r0, cell.row_span))
        cs = max(1, min(cols - c0, cell.col_span))
        if grid[r0][c0] is not None:
            continue
        anchors[(r0, c0)] = cell
        for rr in range(r0, r0 + rs):
            for cc in range(c0, c0 + cs):
                grid[rr][cc] = cell

    # Fill any uncovered holes with blank 1x1 cells so Hancom never sees gaps
    for rr in range(rows):
        for cc in range(cols):
            if grid[rr][cc] is None:
                blank = TableCell(row=rr, col=cc, paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="")], in_table=True)])
                grid[rr][cc] = blank
                anchors[(rr, cc)] = blank

    if len(tbl.row_heights_hwp) == rows and all(h > 0 for h in tbl.row_heights_hwp):
        row_heights = [int(h) for h in tbl.row_heights_hwp]
    else:
        row_heights = []
        for rr in range(rows):
            cand = [
                anchors[(rr, cc)].height_hwp
                for cc in range(cols)
                if (rr, cc) in anchors and anchors[(rr, cc)].row_span == 1 and anchors[(rr, cc)].height_hwp > 0
            ]
            if cand:
                row_heights.append(max(cand))
            elif tbl.is_divider_row(rr):
                row_heights.append(300)
            else:
                row_heights.append(1600)

    if fit_to_page and tbl.style_preset != "cover_box":
        for rr in range(rows):
            if tbl.is_divider_row(rr):
                continue
            max_lines = max(
                (sum(p.text.count("\n") + 1 for p in anchors[(rr, cc)].paragraphs) for cc in range(cols) if (rr, cc) in anchors and anchors[(rr, cc)].row_span == 1),
                default=1,
            )
            if row_heights[rr] < 950:
                row_heights[rr] = 1350
            elif row_heights[rr] > 3600 and max_lines <= 2:
                row_heights[rr] = 1850

    def _pick_bf_id(cell: TableCell, rr: int, cc: int, rs: int, cs: int) -> int:
        if cell.border_preset and cell.border_preset in _BORDER_PRESET_TO_BF_ID:
            return _BORDER_PRESET_TO_BF_ID[cell.border_preset]
        if tbl.style_preset == "section_banner":
            return 5
        if tbl.style_preset == "task_strip":
            return 9
        if tbl.style_preset == "callout_dashed":
            return 10
        if tbl.style_preset == "sub_badge":
            return 6 if cc == 0 else (7 if cc == 1 else 8)
        if cols == 1:
            return 5
        is_left = cc == 0
        is_right = cc + cs >= cols
        is_bottom = rr + rs >= rows
        if rr == 0 or cell.is_header:
            return 15 if is_left else (16 if is_right else 3)
        if is_bottom:
            return 18 if is_left else (19 if is_right else 17)
        return 13 if is_left else (14 if is_right else 4)

    rows_xml: list[str] = []
    for rr in range(rows):
        cells_xml: list[str] = []
        is_hdr_row = int(rr == 0)
        for cc in range(cols):
            cell = anchors.get((rr, cc))
            if cell is None:
                continue
            rs = max(1, min(rows - rr, cell.row_span))
            cs = max(1, min(cols - cc, cell.col_span))
            cw = sum(col_widths[cc : cc + cs])
            ch = sum(row_heights[rr : rr + rs])
            bf_id = _pick_bf_id(cell, rr, cc, rs, cs)
            if cell.border_preset in ("cover_navy_bar", "badge_spacer"):
                m_lr, m_tb = 0, 0
            elif cell.border_preset in ("banner_navy", "badge_dark_navy", "badge_outline", "strip_cream", "callout_blue_dash"):
                m_lr, m_tb = 141, 60
            else:
                m_lr, m_tb = 141, (40 if cell.is_divider_cell else 85)
            text_w = max(200, cw - m_lr * 2)
            text_h = max(100, ch - m_tb * 2)

            p_xmls = [
                _render_paragraph_xml(
                    p,
                    reg,
                    pid_seq,
                    is_first_doc_para=False,
                    in_table=True,
                    default_table_ls=default_table_ls,
                )
                for p in (cell.paragraphs or [ParagraphItem(index=0, runs=[TextRun(text="")], in_table=True)])
            ]
            cells_xml.append(
                f'<hp:tc name="" header="{is_hdr_row}" hasMargin="1" protect="0" editable="0" dirty="0" borderFillIDRef="{bf_id}">'
                f'<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="CENTER" linkListIDRef="0" linkListNextIDRef="0" '
                f'textWidth="{text_w}" textHeight="{text_h}" hasTextRef="0" hasNumRef="0">{"".join(p_xmls)}</hp:subList>'
                f'<hp:cellAddr colAddr="{cc}" rowAddr="{rr}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/>'
                f'<hp:cellSz width="{cw}" height="{ch}"/>'
                f'<hp:cellMargin left="{m_lr}" right="{m_lr}" top="{m_tb}" bottom="{m_tb}"/></hp:tc>'
            )
        rows_xml.append(f'<hp:tr>{"".join(cells_xml)}</hp:tr>')

    total_w = sum(col_widths)
    total_h = sum(row_heights)
    tbl_xml = (
        f'<hp:tbl id="{tid}" zOrder="{tbl_seq[0]}" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" '
        f'textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="NONE" repeatHeader="1" '
        f'rowCnt="{rows}" colCnt="{cols}" cellSpacing="0" borderFillIDRef="4" noAdjust="0">'
        f'<hp:sz width="{total_w}" widthRelTo="ABSOLUTE" height="{total_h}" heightRelTo="ABSOLUTE" protect="0"/>'
        '<hp:pos treatAsChar="1" affectLSpacing="1" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" '
        'vertRelTo="PARA" horzRelTo="COLUMN" vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>'
        '<hp:outMargin left="0" right="0" top="40" bottom="40"/>'
        '<hp:inMargin left="141" right="141" top="85" bottom="85"/>'
        f'{"".join(rows_xml)}</hp:tbl>'
    )
    pid_seq[0] += 1
    wrap_pid = pid_seq[0]
    return (
        f'<hp:p id="{wrap_pid}" paraPrIDRef="1" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
        f'<hp:run charPrIDRef="0">{tbl_xml}<hp:t/></hp:run></hp:p>'
    )


def _package_owpml_hwpx(
    *,
    title: str,
    header_xml: str,
    section_xml: str,
    preview_text: str,
) -> bytes:
    content_hpf = (
        f'{XML_DECL}<opf:package {NAMESPACES} version="" unique-identifier="" id="">'
        f'<opf:metadata><opf:title>{escape(title)}</opf:title><opf:language>ko</opf:language>'
        '<opf:meta name="creator" content="text">hwp-form-aggregator</opf:meta>'
        '<opf:meta name="subject" content="text">표준 양식 교정·취합본</opf:meta>'
        '</opf:metadata>'
        '<opf:manifest>'
        '<opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>'
        '<opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/>'
        '<opf:item id="settings" href="settings.xml" media-type="application/xml"/>'
        '</opf:manifest>'
        '<opf:spine><opf:itemref idref="header" linear="yes"/><opf:itemref idref="section0" linear="yes"/></opf:spine>'
        '</opf:package>'
    )
    version_xml = (
        f'{XML_DECL}<hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" '
        'tagetApplication="WORDPROCESSOR" major="5" minor="1" micro="1" buildNumber="0" os="10" '
        'xmlVersion="1.5" application="hwp-form-aggregator" appVersion="0.1"/>'
    )
    container_xml = (
        f'{XML_DECL}<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container" '
        'xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf">'
        '<ocf:rootfiles>'
        '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/>'
        '<ocf:rootfile full-path="Preview/PrvText.txt" media-type="text/plain"/>'
        '<ocf:rootfile full-path="META-INF/container.rdf" media-type="application/rdf+xml"/>'
        '</ocf:rootfiles></ocf:container>'
    )
    manifest_xml = f'{XML_DECL}<odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>'
    container_rdf = (
        f'{XML_DECL}<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about=""><ns0:hasPart xmlns:ns0="http://www.hancom.co.kr/hwpml/2016/meta/pkg#" rdf:resource="Contents/header.xml"/></rdf:Description>'
        '<rdf:Description rdf:about="Contents/header.xml"><rdf:type rdf:resource="http://www.hancom.co.kr/hwpml/2016/meta/pkg#HeaderFile"/></rdf:Description>'
        '<rdf:Description rdf:about=""><ns0:hasPart xmlns:ns0="http://www.hancom.co.kr/hwpml/2016/meta/pkg#" rdf:resource="Contents/section0.xml"/></rdf:Description>'
        '<rdf:Description rdf:about="Contents/section0.xml"><rdf:type rdf:resource="http://www.hancom.co.kr/hwpml/2016/meta/pkg#SectionFile"/></rdf:Description>'
        '<rdf:Description rdf:about=""><rdf:type rdf:resource="http://www.hancom.co.kr/hwpml/2016/meta/pkg#Document"/></rdf:Description>'
        '</rdf:RDF>'
    )
    settings_xml = (
        f'{XML_DECL}<ha:HWPApplicationSetting xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
        'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0">'
        '<ha:CaretPosition listIDRef="0" paraIDRef="0" pos="0"/></ha:HWPApplicationSetting>'
    )

    for xml_str in (header_xml, section_xml, content_hpf, version_xml, container_xml, manifest_xml, container_rdf, settings_xml):
        _safe_fromstring(xml_str.encode("utf-8"))  # nosemgrep

    files = [
        ("version.xml", version_xml),
        ("Contents/header.xml", header_xml),
        ("Contents/section0.xml", section_xml),
        ("Contents/content.hpf", content_hpf),
        ("META-INF/container.xml", container_xml),
        ("META-INF/manifest.xml", manifest_xml),
        ("META-INF/container.rdf", container_rdf),
        ("settings.xml", settings_xml),
        ("Preview/PrvText.txt", preview_text[:4000]),
    ]
    buf = io.BytesIO()
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype", stamp), HWPX_MIME, compress_type=zipfile.ZIP_STORED)
        for name, text in files:
            zf.writestr(zipfile.ZipInfo(name, stamp), text.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def build_canonical_hwpx(
    doc: DocumentModel,
    *,
    title: str | None = None,
    font_compat_mode: str | None = None,
    template_profile: dict | None = None,
) -> bytes:
    """Build a fresh, 100% Hancom-compatible OWPML .hwpx from any normalized DocumentModel."""
    meta = doc.metadata or {}
    mode = font_compat_mode or meta.get("font_compat_mode") or "legacy_mixed_hft"
    prof = template_profile or meta.get("locked_profile") or {}
    pg = prof.get("page_layout") or meta.get("page_layout") or None
    hf = prof.get("header_footer") or meta.get("header_footer") or None
    theme = prof.get("table_theme") or None
    body_ls = int(prof.get("body_line_spacing") or 150)
    tbl_ls = int(prof.get("table_line_spacing") or 130)
    cw = int((pg or {}).get("content_width") or CONTENT_WIDTH_HWP)

    reg = _StyleRegistry(font_compat_mode=mode, table_theme=theme, default_body_ls=body_ls)
    pid_seq = [2147480000]
    tbl_seq = [0]
    para_xmls: list[str] = []

    first_para_emitted = False
    for block in doc.blocks:
        if block.kind == "paragraph" and block.paragraph is not None:
            is_first = not first_para_emitted
            para_xmls.append(
                _render_paragraph_xml(
                    block.paragraph,
                    reg,
                    pid_seq,
                    is_first_doc_para=is_first,
                    in_table=False,
                    content_width_hwp=cw,
                    page_layout=pg if is_first else None,
                    header_footer=hf if is_first else None,
                    default_body_ls=body_ls,
                    default_table_ls=tbl_ls,
                )
            )
            first_para_emitted = True
        elif block.kind == "table" and block.table is not None:
            if not first_para_emitted:
                para_xmls.append(
                    _render_paragraph_xml(
                        ParagraphItem(index=0, runs=[TextRun(text="")]),
                        reg,
                        pid_seq,
                        is_first_doc_para=True,
                        in_table=False,
                        content_width_hwp=cw,
                        page_layout=pg,
                        header_footer=hf,
                        default_body_ls=body_ls,
                        default_table_ls=tbl_ls,
                    )
                )
                first_para_emitted = True
            para_xmls.append(
                _render_table_xml(
                    block.table,
                    reg,
                    pid_seq,
                    tbl_seq,
                    content_width_hwp=cw,
                    default_table_ls=tbl_ls,
                )
            )

    if not first_para_emitted:
        para_xmls.append(
            _render_paragraph_xml(
                ParagraphItem(index=0, runs=[TextRun(text="")]),
                reg,
                pid_seq,
                is_first_doc_para=True,
                in_table=False,
                content_width_hwp=cw,
                page_layout=pg,
                header_footer=hf,
                default_body_ls=body_ls,
                default_table_ls=tbl_ls,
            )
        )

    section_xml = f'{XML_DECL}<hs:sec {NAMESPACES}>{"".join(para_xmls)}</hs:sec>'
    header_xml = reg.header_xml()
    return _package_owpml_hwpx(
        title=title or doc.filename,
        header_xml=header_xml,
        section_xml=section_xml,
        preview_text=doc.plain_text(),
    )


def normalize_hwpx_bytes(
    raw_hwpx: bytes,
    report: NormalizeReport,
    *,
    font_compat_mode: str | None = None,
) -> bytes:
    """Surgically normalize an existing .hwpx package while preserving non-text drawings/layout."""
    mode = font_compat_mode or (report.normalized_doc.metadata or {}).get("font_compat_mode") or "legacy_mixed_hft"
    _infos, entries = _read_safe_zip_entries(raw_hwpx)
    if "Contents/header.xml" not in entries:
        return build_canonical_hwpx(report.normalized_doc, title=report.dept_name, font_compat_mode=mode)

    # Register namespaces cleanly before serializing modified XML
    ns_map = {
        "ha": "http://www.hancom.co.kr/hwpml/2011/app",
        "hp": "http://www.hancom.co.kr/hwpml/2011/paragraph",
        "hp10": "http://www.hancom.co.kr/hwpml/2016/paragraph",
        "hs": "http://www.hancom.co.kr/hwpml/2011/section",
        "hc": "http://www.hancom.co.kr/hwpml/2011/core",
        "hh": "http://www.hancom.co.kr/hwpml/2011/head",
        "hhs": "http://www.hancom.co.kr/hwpml/2011/history",
        "hm": "http://www.hancom.co.kr/hwpml/2011/master-page",
        "hpf": "http://www.hancom.co.kr/schema/2011/hpf",
        "dc": "http://purl.org/dc/elements/1.1/",
        "opf": "http://www.idpf.org/2007/opf/",
        "ooxmlchart": "http://www.hancom.co.kr/hwpml/2016/ooxmlchart",
        "hwpunitchar": "http://www.hancom.co.kr/hwpml/2016/HwpUnitChar",
        "epub": "http://www.idpf.org/2007/ops",
        "config": "urn:oasis:names:tc:opendocument:xmlns:config:1.0",
    }
    for prefix, uri in ns_map.items():
        ET.register_namespace(prefix, uri)

    hh_ns = "{http://www.hancom.co.kr/hwpml/2011/head}"
    hp_ns = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
    hc_ns = "{http://www.hancom.co.kr/hwpml/2011/core}"

    hdr_root = _safe_fromstring(entries["Contents/header.xml"])  # nosemgrep

    # Ensure canonical fonts exist, deduplicate '휴먼명조', and enforce HFT/TTF compat
    font_id_by_name: dict[str, str] = {}
    old_to_new_fid: dict[str, str] = {}
    fontfaces_el = hdr_root.find(f".//{hh_ns}fontfaces")
    if fontfaces_el is not None:
        hangul_ff = next((ff for ff in fontfaces_el if _tag(ff) == "fontface" and ff.attrib.get("lang") == "HANGUL"), None)
        if hangul_ff is not None:
            hm_ids = [
                f.attrib.get("id", "0")
                for f in hangul_ff
                if _tag(f) == "font" and f.attrib.get("face", "") == "휴먼명조"
            ]
            has_dup_hm = len(hm_ids) > 1
            if has_dup_hm:
                seen_hm_ref = False
                canonical_hm_new_fid = ""
                dense_idx = 0
                for f in hangul_ff:
                    if _tag(f) != "font":
                        continue
                    old_fid = f.attrib.get("id", "0")
                    face = f.attrib.get("face", "")
                    if face == "휴먼명조":
                        if not seen_hm_ref:
                            seen_hm_ref = True
                            new_fid = str(dense_idx)
                            dense_idx += 1
                            canonical_hm_new_fid = new_fid
                            old_to_new_fid[old_fid] = new_fid
                            font_id_by_name["휴먼명조"] = new_fid
                        else:
                            old_to_new_fid[old_fid] = canonical_hm_new_fid
                    else:
                        new_fid = str(dense_idx)
                        dense_idx += 1
                        old_to_new_fid[old_fid] = new_fid
                        if face and face not in font_id_by_name:
                            font_id_by_name[face] = new_fid
                next_fid = dense_idx
            else:
                for f in hangul_ff:
                    if _tag(f) == "font":
                        face = f.attrib.get("face", "")
                        fid = f.attrib.get("id", "0")
                        if face and face not in font_id_by_name:
                            font_id_by_name[face] = fid
                all_existing_ids = [
                    int(f.attrib["id"])
                    for f in hangul_ff
                    if _tag(f) == "font" and f.attrib.get("id", "").isdigit()
                ]
                next_fid = max(all_existing_ids + [-1]) + 1

            required_fonts = list(CANONICAL_FONTS)
            if mode == "legacy_mixed_hft":
                for comp in LEGACY_MIXED_COMPANIONS:
                    if comp not in required_fonts:
                        required_fonts.append(comp)

            added_fonts: list[tuple[str, str]] = []
            for cname in required_fonts:
                if cname not in font_id_by_name:
                    fid_str = str(next_fid)
                    font_id_by_name[cname] = fid_str
                    added_fonts.append((fid_str, cname))
                    next_fid += 1

            for ff in fontfaces_el:
                if _tag(ff) != "fontface":
                    continue
                seen_hm = False
                surviving_idx = 0
                for f in list(ff):
                    if _tag(f) != "font":
                        continue
                    face = f.attrib.get("face", "")
                    if face == "휴먼명조":
                        if seen_hm:
                            ff.remove(f)
                            continue
                        seen_hm = True
                        _configure_font_node(f, face, mode, hh_ns)
                    elif face in LEGACY_MIXED_COMPANIONS:
                        _configure_font_node(f, face, mode, hh_ns)
                    if has_dup_hm:
                        f.attrib["id"] = str(surviving_idx)
                    surviving_idx += 1
                for fid_str, cname in added_fonts:
                    node = ET.SubElement(ff, f"{hh_ns}font", {"id": fid_str, "face": cname, "type": "TTF", "isEmbedded": "0"})
                    _configure_font_node(node, cname, mode, hh_ns)
                ff.attrib["fontCnt"] = str(sum(1 for x in ff if _tag(x) == "font"))

    # Ensure charPr entries exist for normalized styles & remap duplicate 휴먼명조 fontRefs
    char_props_el = hdr_root.find(f".//{hh_ns}charProperties")
    para_props_el = hdr_root.find(f".//{hh_ns}paraProperties")
    style_to_cid: dict[tuple[str, int, bool, int, int, str], str] = {}
    if char_props_el is not None:
        existing_ids: list[int] = []
        hm_fid_resolved = font_id_by_name.get("휴먼명조", "0")
        for cp in char_props_el:
            if _tag(cp) == "charPr":
                cid = cp.attrib.get("id", "0")
                if cid.isdigit():
                    existing_ids.append(int(cid))
                fref = next((c for c in cp if _tag(c) == "fontRef"), None)
                if fref is not None:
                    if old_to_new_fid:
                        for lang_attr in _FONTREF_LANGS:
                            val = fref.attrib.get(lang_attr)
                            if val in old_to_new_fid:
                                fref.attrib[lang_attr] = old_to_new_fid[val]
                    if mode == "legacy_mixed_hft" and fref.attrib.get("hangul") == hm_fid_resolved:
                        mixed_map = _resolve_font_ref_map("휴먼명조", font_id_by_name, mode)
                        for lang_attr, target_fid in mixed_map.items():
                            fref.attrib[lang_attr] = target_fid
        next_cid = max(existing_ids + [0]) + 1

        para_cache: dict[tuple[str, int, int, int, int, str], str] = {}
        next_pid_pr = 0
        if para_props_el is not None:
            existing_pids = [
                int(pp.attrib["id"])
                for pp in para_props_el
                if _tag(pp) == "paraPr" and pp.attrib.get("id", "").isdigit()
            ]
            next_pid_pr = max(existing_pids + [0]) + 1

        def ensure_para_pr(norm_p: ParagraphItem) -> str | None:
            nonlocal next_pid_pr
            if para_props_el is None:
                return None
            left_hwp, intent_hwp = (0, 0) if norm_p.in_table else LEVEL_INDENT.get(norm_p.role, (0, 0))
            align = norm_p.align or ("LEFT" if norm_p.in_table else "JUSTIFY")
            line_sp = norm_p.line_spacing if 80 <= norm_p.line_spacing <= 300 else (130 if norm_p.in_table else 150)
            nxt_v = 0 if norm_p.in_table else 100
            bnl = "BREAK_WORD" if norm_p.in_table else "KEEP_WORD"
            pkey = (align, left_hwp, intent_hwp, line_sp, nxt_v, bnl)
            if pkey in para_cache:
                return para_cache[pkey]
            pid_str = str(next_pid_pr)
            next_pid_pr += 1
            para_cache[pkey] = pid_str
            pp_xml = (
                f'<hh:paraPr {NAMESPACES} id="{pid_str}" tabPrIDRef="0" condense="0" fontLineHeight="0" '
                f'snapToGrid="1" suppressLineNumbers="0" checked="0">'
                f'<hh:align horizontal="{align}" vertical="BASELINE"/><hh:heading type="NONE" idRef="0" level="0"/>'
                f'<hh:breakSetting breakLatinWord="BREAK_WORD" breakNonLatinWord="{bnl}" '
                'widowOrphan="0" keepWithNext="0" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/>'
                '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/>'
                '<hp:switch>'
                '<hp:case hp:required-namespace="http://www.hancom.co.kr/hwpml/2016/HwpUnitChar">'
                f'<hh:margin><hc:intent value="{intent_hwp}" unit="HWPUNIT"/><hc:left value="{left_hwp}" unit="HWPUNIT"/>'
                f'<hc:right value="0" unit="HWPUNIT"/><hc:prev value="0" unit="HWPUNIT"/><hc:next value="{nxt_v}" unit="HWPUNIT"/></hh:margin>'
                f'<hh:lineSpacing type="PERCENT" value="{line_sp}" unit="HWPUNIT"/></hp:case>'
                '<hp:default>'
                f'<hh:margin><hc:intent value="{intent_hwp * 2}" unit="HWPUNIT"/><hc:left value="{left_hwp * 2}" unit="HWPUNIT"/>'
                f'<hc:right value="0" unit="HWPUNIT"/><hc:prev value="0" unit="HWPUNIT"/><hc:next value="{nxt_v * 2}" unit="HWPUNIT"/></hh:margin>'
                f'<hh:lineSpacing type="PERCENT" value="{line_sp}" unit="HWPUNIT"/></hp:default>'
                '</hp:switch>'
                '<hh:border borderFillIDRef="2" offsetLeft="0" offsetRight="0" top="0" bottom="0" connect="0" ignoreMargin="0"/></hh:paraPr>'
            )
            para_props_el.append(_safe_fromstring(pp_xml))  # nosemgrep
            para_props_el.attrib["itemCnt"] = str(sum(1 for x in para_props_el if _tag(x) == "paraPr"))
            return pid_str

        def ensure_char_pr(st: RunStyle) -> str:
            nonlocal next_cid
            height = max(100, int(round(st.size_pt * 100)))
            key = (st.font, height, bool(st.bold), int(st.ratio), int(st.spacing), st.color or "#000000")
            if key in style_to_cid:
                return style_to_cid[key]
            cid_str = str(next_cid)
            next_cid += 1
            style_to_cid[key] = cid_str
            fref_map = _resolve_font_ref_map(st.font, font_id_by_name, mode)
            cp = ET.SubElement(
                char_props_el,
                f"{hh_ns}charPr",
                {
                    "id": cid_str,
                    "height": str(height),
                    "textColor": key[5],
                    "shadeColor": "none",
                    "useFontSpace": "0",
                    "useKerning": "0",
                    "symMark": "NONE",
                    "borderFillIDRef": "2",
                },
            )
            langs = _FONTREF_LANGS
            ET.SubElement(cp, f"{hh_ns}fontRef", fref_map)
            ET.SubElement(cp, f"{hh_ns}ratio", {l: str(key[3]) for l in langs})
            ET.SubElement(cp, f"{hh_ns}spacing", {l: str(key[4]) for l in langs})
            ET.SubElement(cp, f"{hh_ns}relSz", {l: "100" for l in langs})
            ET.SubElement(cp, f"{hh_ns}offset", {l: "0" for l in langs})
            if key[2]:
                ET.SubElement(cp, f"{hh_ns}bold")
            ET.SubElement(cp, f"{hh_ns}underline", {"type": "NONE", "shape": "SOLID", "color": "#000000"})
            ET.SubElement(cp, f"{hh_ns}strikeout", {"shape": "NONE", "color": "#000000"})
            ET.SubElement(cp, f"{hh_ns}outline", {"type": "NONE"})
            ET.SubElement(cp, f"{hh_ns}shadow", {"type": "NONE", "color": "#C0C0C0", "offsetX": "10", "offsetY": "10"})
            return cid_str

        locked_prof = (report.normalized_doc.metadata or {}).get("locked_profile") or {}
        target_pg = default_page_layout()
        if isinstance(locked_prof.get("page_layout"), dict):
            target_pg.update(locked_prof["page_layout"])
        target_pw = int(target_pg.get("width", PAPER_WIDTH_HWP))
        target_ph = int(target_pg.get("height", PAPER_HEIGHT_HWP))
        target_land = str(target_pg.get("landscape") or ("NARROWLY" if target_pw > target_ph else "WIDELY"))
        target_ml = int(target_pg.get("left", MARGIN_LEFT_HWP))
        target_mr = int(target_pg.get("right", MARGIN_RIGHT_HWP))
        target_mt = int(target_pg.get("top", MARGIN_TOP_HWP))
        target_mb = int(target_pg.get("bottom", MARGIN_BOTTOM_HWP))
        target_mh = int(target_pg.get("header", MARGIN_HEADER_HWP))
        target_mf = int(target_pg.get("footer", MARGIN_FOOTER_HWP))
        target_mg = int(target_pg.get("gutter", 0))
        target_cw = int(target_pg.get("content_width", max(10000, target_pw - target_ml - target_mr)))
        target_body_ls = int(locked_prof.get("body_line_spacing") or 150)

        # Map normalized paragraph locations -> ParagraphItem
        norm_by_loc = {p.location: p for p in report.normalized_doc.all_paragraphs() if p.location}

        # Patch section XMLs in place
        section_names = sorted(
            (n for n in entries if _SECTION_RE.match(n)),
            key=lambda n: int(_SECTION_RE.match(n).group(1)),  # type: ignore[union-attr]
        )
        new_entries = dict(entries)

        def patch_para_el(p_el: ET.Element, norm_p: ParagraphItem) -> None:
            if norm_p.role in ("divider", "spacer", "cover_title"):
                return
            has_tbl = any(
                _tag(rc) == "tbl"
                for ch in p_el
                if _tag(ch) == "run"
                for rc in ch
            )
            new_pp_id = ensure_para_pr(norm_p)
            if new_pp_id is not None and not has_tbl:
                p_el.attrib["paraPrIDRef"] = new_pp_id
            # Preserve secPr / ctrl / tbl runs if present, replace text runs cleanly
            preserved_prefix_children: list[ET.Element] = []
            for ch in list(p_el):
                if _tag(ch) == "run":
                    has_non_text = any(_tag(rc) not in ("t", "lineBreak", "tab", "fwSpace") for rc in ch)
                    if has_non_text:
                        preserved_prefix_children.append(ch)
                elif _tag(ch) != "linesegarray":
                    preserved_prefix_children.append(ch)
            for ch in list(p_el):
                p_el.remove(ch)
            for pch in preserved_prefix_children:
                p_el.append(pch)
            for rn in norm_p.runs:
                cid_str = ensure_char_pr(rn.style)
                run_el = ET.SubElement(p_el, f"{hp_ns}run", {"charPrIDRef": cid_str})
                t_el = ET.SubElement(run_el, f"{hp_ns}t")
                t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                parts = rn.text.split("\n")
                t_el.text = parts[0]
                for extra in parts[1:]:
                    lb = ET.SubElement(t_el, f"{hp_ns}lineBreak")
                    lb.tail = extra
            if not norm_p.in_table and not has_tbl:
                left_hwp, intent_hwp = LEVEL_INDENT.get(norm_p.role, (0, 0))
                line_sp = norm_p.line_spacing if 80 <= norm_p.line_spacing <= 300 else 160
                lead_r = norm_p.runs[-1] if norm_p.runs else None
                primary_face = lead_r.style.font if lead_r else "휴먼명조"
                primary_size = norm_p.max_size_pt or 15.0
                primary_ratio = lead_r.style.ratio if lead_r else 100
                primary_spacing = lead_r.style.spacing if lead_r else 0
                lseg_xml = build_linesegarray_xml(
                    norm_p.text,
                    face=primary_face,
                    size_pt=primary_size,
                    left_hwp=left_hwp,
                    intent_hwp=intent_hwp,
                    line_spacing_pct=line_sp,
                    width_hwp=target_cw,
                    ratio_pct=primary_ratio,
                    spacing_pct=primary_spacing,
                )
                lseg_wrapped = _safe_fromstring(f'<hp:wrap {NAMESPACES}>{lseg_xml}</hp:wrap>')  # nosemgrep
                for child in lseg_wrapped:
                    p_el.append(child)

        def _apply_spacers_surgically(sec_root: ET.Element, sec_name: str, role_by_loc: dict[str, str]) -> None:
            """Normalize blank spacer paragraphs surgically around intact <hp:tbl> nodes (zero table drift)."""
            orig_children = list(sec_root)
            existing_pids = [
                int(c.attrib["id"]) for c in orig_children if _tag(c) == "p" and c.attrib.get("id", "").isdigit()
            ]
            next_sp_pid = max(existing_pids + [2147300000]) + 1

            def _is_sacred_el(p_el: ET.Element) -> tuple[bool, bool]:
                has_non_tbl = False
                has_tbl = False
                for c in p_el:
                    ct = _tag(c)
                    if ct in ("secPr", "ctrl", "pic", "rect", "chart", "ole"):
                        has_non_tbl = True
                    elif ct == "tbl":
                        has_tbl = True
                    elif ct == "run":
                        for rc in c:
                            rct = _tag(rc)
                            if rct in ("secPr", "ctrl", "pic", "rect", "chart", "ole"):
                                has_non_tbl = True
                            elif rct == "tbl":
                                has_tbl = True
                return (has_non_tbl or has_tbl), has_tbl

            def _plain_non_table_text(p_el: ET.Element) -> str:
                parts: list[str] = []
                for c in p_el:
                    if _tag(c) == "run":
                        parts.append(_extract_run_text(c))
                return "".join(parts)

            def _make_or_update_spacer(p_el: ET.Element | None, want_pt: int) -> ET.Element:
                nonlocal next_sp_pid
                cid_str = ensure_char_pr(RunStyle(font="휴먼명조", size_pt=float(want_pt), ratio=100, spacing=0))
                lseg_xml = build_linesegarray_xml("", face="휴먼명조", size_pt=float(want_pt), line_spacing_pct=target_body_ls, width_hwp=target_cw)
                if p_el is None:
                    next_sp_pid += 1
                    node = ET.Element(
                        f"{hp_ns}p",
                        {
                            "id": str(next_sp_pid),
                            "paraPrIDRef": "0",
                            "styleIDRef": "0",
                            "pageBreak": "0",
                            "columnBreak": "0",
                            "merged": "0",
                        },
                    )
                else:
                    node = p_el
                    for c in list(node):
                        node.remove(c)
                    node.attrib["pageBreak"] = "0"
                run_el = ET.SubElement(node, f"{hp_ns}run", {"charPrIDRef": cid_str})
                t_el = ET.SubElement(run_el, f"{hp_ns}t")
                t_el.set("{http://www.gnu.org/XML/1998/namespace}space", "preserve")
                t_el.text = ""
                lseg_wrapped = _safe_fromstring(f'<hp:wrap {NAMESPACES}>{lseg_xml}</hp:wrap>')  # nosemgrep
                for lc in lseg_wrapped:
                    node.append(lc)
                return node

            new_children: list[ET.Element] = []
            pending_spacer: ET.Element | None = None
            seen_body = False
            p_orig_idx = 0

            for ch in orig_children:
                if _tag(ch) != "p":
                    new_children.append(ch)
                    continue
                loc = f"{sec_name}/p[{p_orig_idx}]"
                p_orig_idx += 1
                is_sacred, has_tbl = _is_sacred_el(ch)
                plain_txt = _plain_non_table_text(ch)

                if not is_sacred and not plain_txt.strip():
                    if pending_spacer is None:
                        pending_spacer = ch
                    continue

                if is_sacred and has_tbl and not plain_txt.strip():
                    role = "table"
                    is_pb = ch.attrib.get("pageBreak") == "1"
                    want_pt = None if (not seen_body or is_pb) else SPACER_PT["table"]
                else:
                    role = role_by_loc.get(loc, "body")
                    is_pb = ch.attrib.get("pageBreak") == "1"
                    want_pt = None if (not seen_body or is_pb) else spacer_pt_for_next_block(role, is_table=False)

                if seen_body and want_pt is not None:
                    new_children.append(_make_or_update_spacer(pending_spacer, want_pt))
                elif seen_body and pending_spacer is not None and role not in ("table_unit", "divider") and not is_pb:
                    new_children.append(pending_spacer)
                pending_spacer = None
                seen_body = True
                new_children.append(ch)

            for c in list(sec_root):
                sec_root.remove(c)
            for nc in new_children:
                sec_root.append(nc)

        want_spacers = bool((report.normalized_doc.metadata or {}).get("normalize_spacers"))
        role_by_loc = {k: v.role for k, v in norm_by_loc.items()}

        for sec_name in section_names:
            sec_root = _safe_fromstring(entries[sec_name])  # nosemgrep
            if sec_name == section_names[0]:
                page_pr_el = next((el for el in sec_root.iter() if _tag(el) == "pagePr"), None)
                margin_el = next((el for el in page_pr_el.iter() if _tag(el) == "margin"), None) if page_pr_el is not None else None
                if page_pr_el is not None and margin_el is not None:
                    pw = int(page_pr_el.attrib.get("width", target_pw))
                    ph = int(page_pr_el.attrib.get("height", target_ph))
                    raw_land_cur = page_pr_el.attrib.get("landscape", "WIDELY")
                    if raw_land_cur == "NARROWLY" and pw < ph:
                        pw, ph = ph, pw
                    cur_is_land = pw > ph
                    target_is_land = target_pw > target_ph
                    ml = int(margin_el.attrib.get("left", target_ml))
                    mr = int(margin_el.attrib.get("right", target_mr))
                    mt = int(margin_el.attrib.get("top", target_mt))
                    mb = int(margin_el.attrib.get("bottom", target_mb))
                    if (
                        abs(ml - target_ml) > 300
                        or abs(mr - target_mr) > 300
                        or abs(mt - target_mt) > 300
                        or abs(mb - target_mb) > 300
                        or abs(pw - target_pw) > 300
                        or abs(ph - target_ph) > 300
                        or cur_is_land != target_is_land
                    ):
                        page_pr_el.attrib["width"] = str(target_pw)
                        page_pr_el.attrib["height"] = str(target_ph)
                        page_pr_el.attrib["landscape"] = "WIDELY"
                        margin_el.attrib["left"] = str(target_ml)
                        margin_el.attrib["right"] = str(target_mr)
                        margin_el.attrib["top"] = str(target_mt)
                        margin_el.attrib["bottom"] = str(target_mb)
                        margin_el.attrib["header"] = str(target_mh)
                        margin_el.attrib["footer"] = str(target_mf)
                        margin_el.attrib["gutter"] = str(target_mg)
            p_i = 0
            tbl_seq = [0]

            def walk_table(tbl_el: ET.Element) -> None:
                tbl_seq[0] += 1
                t_idx = tbl_seq[0]
                r_fb = 0
                for tr in tbl_el:
                    if _tag(tr) != "tr":
                        continue
                    c_fb = 0
                    for tc in tr:
                        if _tag(tc) != "tc":
                            continue
                        col_addr, row_addr = c_fb, r_fb
                        for tc_ch in tc:
                            if _tag(tc_ch) == "cellAddr":
                                col_addr = int(tc_ch.attrib.get("colAddr", c_fb))
                                row_addr = int(tc_ch.attrib.get("rowAddr", r_fb))
                        sub = next((x for x in tc if _tag(x) == "subList"), None)
                        if sub is not None:
                            cp_i = 0
                            for p_node in sub:
                                if _tag(p_node) != "p":
                                    continue
                                loc = f"{sec_name}/tbl[{t_idx}]/r{row_addr}c{col_addr}/p[{cp_i}]"
                                if loc in norm_by_loc:
                                    patch_para_el(p_node, norm_by_loc[loc])
                                cp_i += 1
                        c_fb += 1
                    r_fb += 1

            for ch in sec_root:
                if _tag(ch) != "p":
                    continue
                loc = f"{sec_name}/p[{p_i}]"
                if loc in norm_by_loc:
                    patch_para_el(ch, norm_by_loc[loc])
                for run_ch in ch:
                    if _tag(run_ch) == "run":
                        for r_inner in run_ch:
                            if _tag(r_inner) == "tbl":
                                walk_table(r_inner)
                p_i += 1

            if want_spacers:
                _apply_spacers_surgically(sec_root, sec_name, role_by_loc)

            new_entries[sec_name] = ET.tostring(sec_root, encoding="utf-8", xml_declaration=True)

        char_props_el.attrib["itemCnt"] = str(sum(1 for x in char_props_el if _tag(x) == "charPr"))
        new_entries["Contents/header.xml"] = ET.tostring(hdr_root, encoding="utf-8", xml_declaration=True)

        # Clean content.hpf author / Fasoo DRM PII
        if "Contents/content.hpf" in new_entries:
            hpf_root = _safe_fromstring(new_entries["Contents/content.hpf"])  # nosemgrep
            for meta in list(hpf_root.iter()):
                if _tag(meta) == "meta":
                    name_attr = meta.attrib.get("name", "")
                    if name_attr.lower() in {"creator", "lastsavedby", "author"} or _PII_RESIDUAL_RE.search(name_attr + (meta.text or "")):
                        if name_attr.lower() in {"creator", "lastsavedby", "author"}:
                            meta.text = "hwp-form-aggregator"
            new_entries["Contents/content.hpf"] = ET.tostring(hpf_root, encoding="utf-8", xml_declaration=True)

        new_entries["Preview/PrvText.txt"] = report.normalized_doc.plain_text()[:4000].encode("utf-8")
        new_entries.pop("Preview/PrvImage.png", None)

        buf = io.BytesIO()
        stamp = (1980, 1, 1, 0, 0, 0)
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(zipfile.ZipInfo("mimetype", stamp), HWPX_MIME, compress_type=zipfile.ZIP_STORED)
            for name, data in new_entries.items():
                if name == "mimetype":
                    continue
                zf.writestr(zipfile.ZipInfo(name, stamp), data, compress_type=zipfile.ZIP_DEFLATED)
        return buf.getvalue()

    return build_canonical_hwpx(report.normalized_doc, title=report.dept_name, font_compat_mode=mode)


def merge_departments_to_book_hwpx(
    reports: list[NormalizeReport],
    *,
    report_title: str = "2027년도 본사부서 업무보고",
    report_date: str = "2026. 12.",
    division_name: str = "소관부서 취합본",
    font_compat_mode: str = "legacy_mixed_hft",
    template_profile: dict | None = None,
) -> bytes:
    """Merge multiple normalized department reports into one consolidated .hwpx book mirroring locked template."""
    if not reports:
        raise HwpxFormatError("취합할 부서 문서가 없습니다.")

    first_meta = (reports[0].normalized_doc.metadata or {}) if reports else {}
    prof = template_profile or first_meta.get("locked_profile") or {}
    pg = default_page_layout()
    if isinstance(prof.get("page_layout"), dict):
        pg.update(prof["page_layout"])
    cw = int(pg.get("content_width") or CONTENT_WIDTH_HWP)
    theme = prof.get("table_theme") or None
    hf = prof.get("header_footer") or None
    body_ls = int(prof.get("body_line_spacing") or 150)
    tbl_ls = int(prof.get("table_line_spacing") or 130)

    if cw == CONTENT_WIDTH_HWP:
        cover_w, div_w, chap_w = 45073, 46490, 47903
        toc_cols = [5200, 16500, 26200]
    else:
        scale = cw / CONTENT_WIDTH_HWP
        chap_w = max(10000, cw - 287)
        cover_w = int(round(45073 * scale))
        div_w = int(round(46490 * scale))
        c0 = int(round(5200 * scale))
        c1 = int(round(16500 * scale))
        toc_cols = [c0, c1, max(8000, chap_w - c0 - c1)]

    reg = _StyleRegistry(font_compat_mode=font_compat_mode, table_theme=theme, default_body_ls=body_ls)
    pid_seq = [2147400000]
    tbl_seq = [0]
    para_xmls: list[str] = []

    # Page 1: Cover layout (3x1 bar box + date + 1x1 outlined division box)
    cover_top_sp = ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=24.0))], align="CENTER")
    para_xmls.append(
        _render_paragraph_xml(
            cover_top_sp,
            reg,
            pid_seq,
            is_first_doc_para=True,
            in_table=False,
            content_width_hwp=cw,
            page_layout=pg,
            header_footer=hf,
            default_body_ls=body_ls,
            default_table_ls=tbl_ls,
        )
    )

    cover_box = TableItem(
        index=0,
        rows=3,
        cols=1,
        style_preset="cover_box",
        col_widths_hwp=[cover_w],
        row_heights_hwp=[282, 8200, 282],
        cells=[
            TableCell(row=0, col=0, border_preset="cover_navy_bar", paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=4.0))], align="CENTER", in_table=True)]),
            TableCell(row=1, col=0, border_preset="cover_title_mid", paragraphs=[ParagraphItem(index=0, runs=[TextRun(text=report_title, style=RunStyle(font="HY헤드라인M", size_pt=28.0))], align="CENTER", in_table=True)]),
            TableCell(row=2, col=0, border_preset="cover_navy_bar", paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=4.0))], align="CENTER", in_table=True)]),
        ],
    )
    para_xmls.append(_render_table_xml(cover_box, reg, pid_seq, tbl_seq, content_width_hwp=cw, default_table_ls=tbl_ls))

    for cp in [
        ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=24.0))], align="CENTER"),
        ParagraphItem(index=0, runs=[TextRun(text=report_date, style=RunStyle(font="HY헤드라인M", size_pt=22.0))], align="CENTER"),
        ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=28.0))], align="CENTER"),
        ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=28.0))], align="CENTER"),
    ]:
        para_xmls.append(_render_paragraph_xml(cp, reg, pid_seq, is_first_doc_para=False, in_table=False, content_width_hwp=cw, default_body_ls=body_ls, default_table_ls=tbl_ls))

    div_box = TableItem(
        index=0,
        rows=1,
        cols=1,
        style_preset="cover_box",
        col_widths_hwp=[div_w],
        row_heights_hwp=[3600],
        cells=[
            TableCell(row=0, col=0, border_preset="cover_div_box", paragraphs=[ParagraphItem(index=0, runs=[TextRun(text=division_name, style=RunStyle(font="HY헤드라인M", size_pt=24.0))], align="CENTER", in_table=True)]),
        ],
    )
    para_xmls.append(_render_table_xml(div_box, reg, pid_seq, tbl_seq, content_width_hwp=cw, default_table_ls=tbl_ls))

    # Page 2: Auto TOC
    toc_title = ParagraphItem(
        index=0,
        runs=[TextRun(text="목  차", style=RunStyle(font="HY헤드라인M", size_pt=22.0))],
        align="CENTER",
        page_break=True,
    )
    para_xmls.append(_render_paragraph_xml(toc_title, reg, pid_seq, content_width_hwp=cw, default_body_ls=body_ls, default_table_ls=tbl_ls))
    para_xmls.append(_render_paragraph_xml(ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=12.0))]), reg, pid_seq, content_width_hwp=cw, default_body_ls=body_ls, default_table_ls=tbl_ls))
    toc_rows = [
        TableCell(row=0, col=0, is_header=True, paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="순 번", style=RunStyle(font="맑은 고딕", size_pt=12.0, bold=True))], align="CENTER", in_table=True)]),
        TableCell(row=0, col=1, is_header=True, paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="소 관 부 서", style=RunStyle(font="맑은 고딕", size_pt=12.0, bold=True))], align="CENTER", in_table=True)]),
        TableCell(row=0, col=2, is_header=True, paragraphs=[ParagraphItem(index=0, runs=[TextRun(text="제 출 파 일", style=RunStyle(font="맑은 고딕", size_pt=12.0, bold=True))], align="CENTER", in_table=True)]),
    ]
    for idx, rep in enumerate(reports):
        r_idx = idx + 1
        toc_rows.extend([
            TableCell(row=r_idx, col=0, paragraphs=[ParagraphItem(index=0, runs=[TextRun(text=_roman(idx), style=RunStyle(font="맑은 고딕", size_pt=12.0, bold=True))], align="CENTER", in_table=True)]),
            TableCell(row=r_idx, col=1, paragraphs=[ParagraphItem(index=0, runs=[TextRun(text=rep.dept_name, style=RunStyle(font="맑은 고딕", size_pt=12.0))], align="LEFT", in_table=True)]),
            TableCell(row=r_idx, col=2, paragraphs=[ParagraphItem(index=0, runs=[TextRun(text=rep.filename, style=RunStyle(font="맑은 고딕", size_pt=11.0))], align="LEFT", in_table=True)]),
        ])
    para_xmls.append(
        _render_table_xml(
            TableItem(
                index=0,
                rows=len(reports) + 1,
                cols=3,
                style_preset="data_table",
                col_widths_hwp=toc_cols,
                row_heights_hwp=[2000] + [1800] * len(reports),
                cells=toc_rows,
            ),
            reg,
            pid_seq,
            tbl_seq,
            content_width_hwp=cw,
            default_table_ls=tbl_ls,
        )
    )

    # Page 3+: Each department on its own page with Roman chapter banner
    for idx, rep in enumerate(reports):
        para_xmls.append(
            _render_paragraph_xml(
                ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=4.0))], align="LEFT", page_break=True),
                reg,
                pid_seq,
                content_width_hwp=cw,
                default_body_ls=body_ls,
                default_table_ls=tbl_ls,
            )
        )
        dept_banner = TableItem(
            index=0,
            rows=1,
            cols=1,
            style_preset="cover_box",
            col_widths_hwp=[chap_w],
            row_heights_hwp=[3800],
            cells=[
                TableCell(
                    row=0,
                    col=0,
                    border_preset="cover_div_box",
                    paragraphs=[
                        ParagraphItem(
                            index=0,
                            runs=[TextRun(text=f"{_roman(idx)} {rep.dept_name}", style=RunStyle(font="HY헤드라인M", size_pt=22.0))],
                            align="CENTER",
                            in_table=True,
                        )
                    ],
                )
            ],
        )
        para_xmls.append(_render_table_xml(dept_banner, reg, pid_seq, tbl_seq, content_width_hwp=cw, default_table_ls=tbl_ls))
        para_xmls.append(_render_paragraph_xml(ParagraphItem(index=0, runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=8.0))]), reg, pid_seq, content_width_hwp=cw, default_body_ls=body_ls, default_table_ls=tbl_ls))

        # Skip redundant cover/TOC blocks from individual submission if present at very start
        doc = rep.normalized_doc
        started_body = False
        for b in doc.blocks:
            if not started_body:
                txt = (b.paragraph.text if b.kind == "paragraph" and b.paragraph else (b.table.cells[0].text if b.kind == "table" and b.table and b.table.cells else "")).strip()
                if any(tok in txt for tok in ("1. 일반현황", "일반현황", "조직 및 정원", "조직 현황", "주요 업무")) or idx == 0 and len(doc.blocks) < 10:
                    started_body = True
                elif "목  차" in txt or "업무 보고" in txt or "업무보고" in txt or "소관부서" in txt:
                    continue
                elif txt and not txt.startswith(("Ⅰ.", "Ⅱ.", "Ⅲ.", "Ⅳ.", "2026.", "2027.")):
                    started_body = True
                else:
                    continue

            if b.kind == "paragraph" and b.paragraph is not None:
                p_copy = ParagraphItem(
                    index=b.paragraph.index,
                    runs=b.paragraph.runs,
                    align=b.paragraph.align,
                    role=b.paragraph.role,
                    page_break=False,
                    line_spacing=b.paragraph.line_spacing,
                )
                para_xmls.append(_render_paragraph_xml(p_copy, reg, pid_seq, content_width_hwp=cw, default_body_ls=body_ls, default_table_ls=tbl_ls))
            elif b.kind == "table" and b.table is not None:
                para_xmls.append(_render_table_xml(b.table, reg, pid_seq, tbl_seq, fit_to_page=True, content_width_hwp=cw, default_table_ls=tbl_ls))

    section_xml = f'{XML_DECL}<hs:sec {NAMESPACES}>{"".join(para_xmls)}</hs:sec>'
    header_xml = reg.header_xml()
    preview_lines = [report_title, report_date, division_name] + [f"{_roman(i)} {r.dept_name}" for i, r in enumerate(reports)]
    return _package_owpml_hwpx(
        title=report_title,
        header_xml=header_xml,
        section_xml=section_xml,
        preview_text="\n".join(preview_lines),
    )


def verify_hwpx_bytes(
    raw_hwpx: bytes,
    *,
    allowed_fonts: list[str] | None = None,
    expected_font_compat_mode: str | None = None,
) -> dict:
    """Validate OWPML package invariants: mimetype stored first, XML valid, secCnt match, zero leaks, font compat."""
    errors: list[str] = []
    warnings: list[str] = []
    hm_types: list[str] = []
    hm_has_subst = False
    legacy_mixed_verified = False
    try:
        with zipfile.ZipFile(io.BytesIO(raw_hwpx), "r") as zf:
            infos = zf.infolist()
            if not infos or infos[0].filename != "mimetype":
                errors.append("mimetype 항목이 ZIP 첫 번째 파일이 아닙니다.")
            elif infos[0].compress_type != zipfile.ZIP_STORED:
                errors.append("mimetype 항목이 무압축(ZIP_STORED)이 아닙니다.")
            elif zf.read("mimetype") != HWPX_MIME.encode("ascii"):
                errors.append("mimetype 내용이 'application/hwp+zip'이 아닙니다.")

        _infos, entries = _read_safe_zip_entries(raw_hwpx)
        section_files = [n for n in entries if _SECTION_RE.match(n)]
        if "Contents/header.xml" not in entries or not section_files:
            errors.append("Contents/header.xml 또는 section*.xml이 없습니다.")
        else:
            hdr_root = _safe_fromstring(entries["Contents/header.xml"])  # nosemgrep
            sec_cnt = hdr_root.attrib.get("secCnt")
            if sec_cnt is not None and int(sec_cnt) != len(section_files):
                errors.append(f"header.xml secCnt({sec_cnt}) != 실제 섹션 수({len(section_files)})")

            hh_ns = "{http://www.hancom.co.kr/hwpml/2011/head}"
            ff_by_lang = {
                ff.attrib.get("lang", ""): ff
                for ff in hdr_root.findall(f".//{hh_ns}fontface")
            }
            hangul_ff = ff_by_lang.get("HANGUL")
            if hangul_ff is not None:
                hm_nodes = [f for f in hangul_ff if _tag(f) == "font" and f.attrib.get("face") == "휴먼명조"]
                if len(hm_nodes) > 1:
                    errors.append(f"HANGUL fontface에 중복 '휴먼명조' 정의 {len(hm_nodes)}건 잔존")
                hm_types = [f.attrib.get("type", "") for f in hm_nodes]
                hm_has_subst = any(
                    _tag(sub) == "substFont" and sub.attrib.get("face") == "휴먼명조" and sub.attrib.get("type") == "TTF"
                    for f in hm_nodes
                    for sub in f
                )
                if expected_font_compat_mode == "legacy_hft":
                    if not hm_nodes or hm_types[0] != "HFT" or not hm_has_subst:
                        errors.append(
                            f"구버전 HFT+substFont 호환 규칙 미충족 (type={hm_types}, substFont={hm_has_subst})"
                        )
                elif expected_font_compat_mode == "modern_ttf":
                    if not hm_nodes or hm_types[0] != "TTF":
                        errors.append(f"신버전 TTF 모드 미충족 (type={hm_types})")
                elif expected_font_compat_mode == "legacy_mixed_hft":
                    mixed_ok = bool(hm_nodes and len(hm_nodes) == 1 and hm_types[0] == "TTF")
                    if not mixed_ok:
                        errors.append(f"구버전 조합 모드 HANGUL 휴먼명조 TTF 규칙 미충족 (type={hm_types})")
                    else:
                        hm_id = hm_nodes[0].attrib.get("id", "")
                        expected_pair = {
                            "LATIN": "HCI Poppy",
                            "HANJA": "한양신명조",
                            "JAPANESE": "한양신명조",
                            "OTHER": "한양신명조",
                            "SYMBOL": "한양신명조",
                            "USER": "명조",
                        }
                        resolved_target_ids: dict[str, str] = {}
                        for lang_upper, target_face in expected_pair.items():
                            ff_lang = ff_by_lang.get(lang_upper)
                            t_node = (
                                next((f for f in ff_lang if _tag(f) == "font" and f.attrib.get("face") == target_face), None)
                                if ff_lang is not None
                                else None
                            )
                            has_sub = bool(
                                t_node is not None
                                and t_node.attrib.get("type", "").upper() == "HFT"
                                and any(
                                    _tag(sub) == "substFont" and sub.attrib.get("face") == "휴먼명조" and sub.attrib.get("type") == "TTF"
                                    for sub in t_node
                                )
                            )
                            if not has_sub or t_node is None:
                                errors.append(f"구버전 조합 모드 {lang_upper} '{target_face}' HFT+substFont(TTF) 누락")
                                mixed_ok = False
                            else:
                                resolved_target_ids[lang_upper.lower()] = t_node.attrib.get("id", "")
                        if mixed_ok:
                            for cp in hdr_root.findall(f".//{hh_ns}charPr"):
                                fref = next((c for c in cp if _tag(c) == "fontRef"), None)
                                if fref is not None and fref.attrib.get("hangul") == hm_id:
                                    for lattr, expected_fid in resolved_target_ids.items():
                                        if fref.attrib.get(lattr) != expected_fid:
                                            errors.append(
                                                f"charPr(id={cp.attrib.get('id')}) {lattr} fontRef={fref.attrib.get(lattr)} != expected {expected_fid}"
                                            )
                                            mixed_ok = False
                                            break
                        legacy_mixed_verified = mixed_ok

        if "Contents/content.hpf" in entries:
            hpf_txt = entries["Contents/content.hpf"].decode("utf-8", errors="replace")
            if _PII_RESIDUAL_RE.search(hpf_txt):
                errors.append("content.hpf에 잔류 DRM/작성자 추적 정보가 남아 있습니다.")

        doc = read_hwpx_bytes(raw_hwpx, filename="verify.hwpx")
        if allowed_fonts:
            disallowed = sorted(set(doc.fonts_used) - set(allowed_fonts))
            if disallowed:
                warnings.append(f"허용 목록 외 폰트 잔존: {', '.join(disallowed)}")

        return {
            "ok": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "sha256": hashlib.sha256(raw_hwpx).hexdigest(),
            "bytes": len(raw_hwpx),
            "fonts_used": doc.fonts_used,
            "sections": len(section_files) if "Contents/header.xml" in entries else 0,
            "human_myeongjo_type": hm_types[0] if hm_types else None,
            "human_myeongjo_subst_ttf": hm_has_subst,
            "legacy_mixed_verified": legacy_mixed_verified,
            "duplicate_human_myeongjo_count": max(0, len(hm_types) - 1),
        }
    except Exception as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": warnings}

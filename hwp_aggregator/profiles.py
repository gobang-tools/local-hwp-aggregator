"""Canonical fixed template profiles for Korean institutional reports and custom uploaded templates."""
from __future__ import annotations

from collections import Counter
import copy

import re

from hwp_aggregator.models import (
    DocumentModel,
    StyleRule,
    TemplateProfile,
    default_header_footer,
    default_page_layout,
    default_table_theme,
)

_BANNER_SAMPLE_RE = re.compile(r"^(?:\d+\.\s*(?:일반현황|주요\s*현안사항|업무추진|주요업무|’?\d{2}년\s*(?:업무추진|주요업무|성과)))")
_TASK_SAMPLE_RE = re.compile(r"^\d+\.\s+\S+")

CANONICAL_FONTS = ["맑은 고딕", "휴먼명조", "HY울릉도M", "HY헤드라인M"]

PROTECTED_SPACED_LABELS = [
    "목  차",
    "구 분",
    "구   분",
    "정 원",
    "현 원",
    "팀 명",
    "업 무 내 용",
]


def _standard_report_base_rules(*, use_fixed_space: bool = True) -> dict[str, StyleRule]:
    sp = "\u2007" if use_fixed_space else " "
    return {
        "box": StyleRule(
            role="box",
            label="□ 대항목",
            font="HY헤드라인M",
            size_pt=15.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="JUSTIFY",
            prefix="□ ",
        ),
        "circle_bracket": StyleRule(
            role="circle_bracket",
            label="◦ (소제목) 중항목",
            font="휴먼명조",
            size_pt=15.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="JUSTIFY",
            prefix=f" ◦{sp}",
            bracket_font="HY울릉도M",
            bracket_size_pt=15.0,
            bracket_bold=False,
        ),
        "circle": StyleRule(
            role="circle",
            label="◦ 중항목(괄호없음)",
            font="휴먼명조",
            size_pt=15.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="JUSTIFY",
            prefix=f" ◦{sp}",
        ),
        "dash": StyleRule(
            role="dash",
            label="- 세부항목",
            font="휴먼명조",
            size_pt=15.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="JUSTIFY",
            prefix=f"   -{sp}",
        ),
        "note": StyleRule(
            role="note",
            label="* / ※ 주석",
            font="맑은 고딕",
            size_pt=12.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="JUSTIFY",
            prefix=f"     *{sp}",
        ),
        "callout": StyleRule(
            role="callout",
            label="※ 안내박스",
            font="맑은 고딕",
            size_pt=12.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="LEFT",
            prefix="※ ",
        ),
        "body": StyleRule(
            role="body",
            label="일반 본문",
            font="휴먼명조",
            size_pt=15.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="JUSTIFY",
            prefix="",
        ),
        "table_header": StyleRule(
            role="table_header",
            label="표 머리행",
            font="맑은 고딕",
            size_pt=12.0,
            bold=True,
            ratio=100,
            spacing=0,
            align="CENTER",
            prefix="",
        ),
        "table_body": StyleRule(
            role="table_body",
            label="표 본문 셀",
            font="맑은 고딕",
            size_pt=12.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="LEFT",
            prefix="",
        ),
        "table_title": StyleRule(
            role="table_title",
            label="【 표 제목 】",
            font="맑은 고딕",
            size_pt=12.0,
            bold=True,
            ratio=100,
            spacing=0,
            align="CENTER",
            prefix="",
        ),
        "table_unit": StyleRule(
            role="table_unit",
            label="(단위 : ...)",
            font="맑은 고딕",
            size_pt=11.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="RIGHT",
            prefix="",
        ),
        "section_banner": StyleRule(
            role="section_banner",
            label="대단원 배너 (1. 일반현황 등)",
            font="HY헤드라인M",
            size_pt=20.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="LEFT",
            prefix="",
        ),
        "subsection_banner": StyleRule(
            role="subsection_banner",
            label="소단원 배너 (1 조직 및 정원 등)",
            font="HY헤드라인M",
            size_pt=17.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="LEFT",
            prefix="",
        ),
        "task_banner": StyleRule(
            role="task_banner",
            label="과제 제목 (1. ...)",
            font="HY헤드라인M",
            size_pt=15.0,
            bold=False,
            ratio=100,
            spacing=0,
            align="LEFT",
            prefix="",
        ),
    }


def get_builtin_presets() -> dict[str, TemplateProfile]:
    return {
        "public_report_standard": TemplateProfile(
            preset_id="public_report_standard",
            name="공공·기관 표준 업무보고 양식 (사업·일반형)",
            description="공공·기관 표준 업무보고 서식 — □ HY헤드라인M 15pt / ◦ (HY울릉도M) 휴먼명조 15pt / - 휴먼명조 15pt / *·표 맑은 고딕 12pt",
            rules=_standard_report_base_rules(use_fixed_space=True),
            allowed_fonts=list(CANONICAL_FONTS),
            protected_labels=list(PROTECTED_SPACED_LABELS),
        ),
        "public_report_planning": TemplateProfile(
            preset_id="public_report_planning",
            name="공공·기관 표준 업무보고 양식 (기획·일정표 보호형)",
            description="기획·총괄 부서 업무보고 서식 — 연간일정표 1.0pt 얇은 구분행 자동 보호 포함",
            rules=_standard_report_base_rules(use_fixed_space=True),
            allowed_fonts=list(CANONICAL_FONTS),
            protected_labels=list(PROTECTED_SPACED_LABELS),
        ),
        "official_minimal": TemplateProfile(
            preset_id="official_minimal",
            name="공문 표준 (휴먼명조 15pt / 표 맑은 고딕 12pt)",
            description="일반 공문서·보고서용 표준 — □/◦/- 휴먼명조 15pt, ※/표 맑은 고딕 12pt",
            rules=_override_rules(
                _standard_report_base_rules(use_fixed_space=True),
                {
                    "box": {"font": "휴먼명조", "size_pt": 15.0},
                    "circle_bracket": {"font": "휴먼명조", "bracket_font": "휴먼명조", "size_pt": 15.0},
                },
            ),
            allowed_fonts=["휴먼명조", "맑은 고딕"],
            protected_labels=list(PROTECTED_SPACED_LABELS),
        ),
    }


def _override_rules(base: dict[str, StyleRule], overrides: dict[str, dict]) -> dict[str, StyleRule]:
    out = copy.deepcopy(base)
    for role, patch in overrides.items():
        if role not in out:
            continue
        r = out[role]
        for k, v in patch.items():
            if hasattr(r, k) and v is not None:
                setattr(r, k, v)
    return out


def resolve_profile(
    preset_id: str = "public_report_standard",
    custom_rules: dict[str, dict] | None = None,
    use_fixed_space: bool = True,
    custom_profile: dict | TemplateProfile | None = None,
) -> TemplateProfile:
    presets = get_builtin_presets()
    profile = copy.deepcopy(presets.get(preset_id) or presets["public_report_standard"])
    if custom_profile is not None:
        cp_dict = custom_profile.to_dict() if isinstance(custom_profile, TemplateProfile) else dict(custom_profile)
        if cp_dict.get("preset_id"):
            profile.preset_id = str(cp_dict["preset_id"])
        if cp_dict.get("name"):
            profile.name = str(cp_dict["name"])
        if cp_dict.get("description"):
            profile.description = str(cp_dict["description"])
        if cp_dict.get("source_template_name"):
            profile.source_template_name = str(cp_dict["source_template_name"])
        if isinstance(cp_dict.get("rules"), dict):
            profile.rules = _override_rules(profile.rules, cp_dict["rules"])
        if isinstance(cp_dict.get("allowed_fonts"), list) and cp_dict["allowed_fonts"]:
            profile.allowed_fonts = list(cp_dict["allowed_fonts"])
        if isinstance(cp_dict.get("protected_labels"), list) and cp_dict["protected_labels"]:
            profile.protected_labels = list(cp_dict["protected_labels"])
        if isinstance(cp_dict.get("page_layout"), dict):
            pg = default_page_layout()
            pg.update(cp_dict["page_layout"])
            profile.page_layout = pg
        if cp_dict.get("body_line_spacing"):
            bls = int(cp_dict["body_line_spacing"])
            if 80 <= bls <= 300:
                profile.body_line_spacing = bls
        if cp_dict.get("table_line_spacing"):
            tls = int(cp_dict["table_line_spacing"])
            if 80 <= tls <= 300:
                profile.table_line_spacing = tls
        if isinstance(cp_dict.get("table_theme"), dict):
            th = default_table_theme()
            th.update(cp_dict["table_theme"])
            profile.table_theme = th
        if isinstance(cp_dict.get("header_footer"), dict):
            hf = default_header_footer()
            hf.update(cp_dict["header_footer"])
            profile.header_footer = hf

    profile.use_fixed_space = use_fixed_space
    sp = "\u2007" if use_fixed_space else " "
    for role, default_prefix in (
        ("circle_bracket", f" ◦{sp}"),
        ("circle", f" ◦{sp}"),
        ("dash", f"   -{sp}"),
        ("note", f"     *{sp}"),
    ):
        if role in profile.rules:
            profile.rules[role].prefix = default_prefix

    if custom_rules:
        profile.rules = _override_rules(profile.rules, custom_rules)
        fonts = set(profile.allowed_fonts)
        for r in profile.rules.values():
            if r.font:
                fonts.add(r.font)
            if r.bracket_font:
                fonts.add(r.bracket_font)
        profile.allowed_fonts = sorted(fonts)
    return profile


def extract_profile_from_document(doc: DocumentModel, name: str | None = None) -> TemplateProfile:
    """Infer a complete reusable TemplateProfile (fonts, page geometry, line spacing, table theme, headers) from a template."""
    profile = resolve_profile("public_report_standard")
    profile.preset_id = "custom_extracted"
    profile.source_template_name = doc.filename
    profile.name = name or f"사용자 기준 양식 ({doc.filename})"

    role_counters: dict[str, Counter[tuple[str, float, bool, int, int]]] = {}
    bracket_counter: Counter[tuple[str, float, bool]] = Counter()
    body_ls_counter: Counter[int] = Counter()
    table_ls_counter: Counter[int] = Counter()

    def _record(role: str, font: str, sz: float, bold: bool, ratio: int, spacing: int) -> None:
        if sz <= 3.0 or sz >= 24.0:
            return
        role_counters.setdefault(role, Counter())[(font, round(sz, 1), bold, ratio, spacing)] += 1

    for b in doc.blocks:
        if b.kind == "paragraph" and b.paragraph is not None:
            p = b.paragraph
            txt = p.text.lstrip()
            if not txt or p.max_size_pt <= 3.0:
                continue
            if 80 <= p.line_spacing <= 300:
                body_ls_counter[int(p.line_spacing)] += 1
            r0 = p.runs[0] if p.runs else None
            if r0 is None:
                continue
            if txt.startswith(("□", "■", "▶", "▸", "◆")):
                _record("box", r0.style.font, r0.style.size_pt, r0.style.bold, r0.style.ratio, r0.style.spacing)
            elif txt.startswith(("◦", "○", "ㅇ", "•")):
                for run in p.runs:
                    if "(" in run.text and ")" in run.text:
                        bracket_counter[(run.style.font, round(run.style.size_pt, 1), run.style.bold)] += 1
                    elif run.text.strip():
                        _record("circle_bracket", run.style.font, run.style.size_pt, run.style.bold, run.style.ratio, run.style.spacing)
            elif txt.startswith(("-", "–", "—")):
                _record("dash", r0.style.font, r0.style.size_pt, r0.style.bold, r0.style.ratio, r0.style.spacing)
            elif txt.startswith(("*", "※")):
                _record("note", r0.style.font, r0.style.size_pt, r0.style.bold, r0.style.ratio, r0.style.spacing)
            else:
                _record("body", r0.style.font, r0.style.size_pt, r0.style.bold, r0.style.ratio, r0.style.spacing)
        elif b.kind == "table" and b.table is not None:
            for c in b.table.cells:
                if c.is_divider_cell:
                    continue
                for p in c.paragraphs:
                    if p.is_blank or not p.runs:
                        continue
                    if 80 <= p.line_spacing <= 300:
                        table_ls_counter[int(p.line_spacing)] += 1
                    r0 = p.runs[0]
                    role = "table_header" if (c.row == 0 or c.is_header) else "table_body"
                    _record(role, r0.style.font, r0.style.size_pt, r0.style.bold, r0.style.ratio, r0.style.spacing)

    for role, cnt in role_counters.items():
        if cnt and role in profile.rules:
            font, sz, bold, ratio, spacing = cnt.most_common(1)[0][0]
            profile.rules[role].font = font
            profile.rules[role].size_pt = sz
            profile.rules[role].bold = bold
            profile.rules[role].ratio = ratio
            profile.rules[role].spacing = spacing

    if bracket_counter:
        bf, bsz, bbold = bracket_counter.most_common(1)[0][0]
        profile.rules["circle_bracket"].bracket_font = bf
        profile.rules["circle_bracket"].bracket_size_pt = bsz
        profile.rules["circle_bracket"].bracket_bold = bbold

    # 1. Page layout lock
    meta = doc.metadata or {}
    raw_pg = meta.get("page_layout") or {}
    if (
        isinstance(raw_pg, dict)
        and int(raw_pg.get("width", 0)) >= 20000
        and int(raw_pg.get("height", 0)) >= 20000
        and int(raw_pg.get("content_width", 0)) >= 10000
    ):
        pg = default_page_layout()
        pg.update(raw_pg)
        profile.page_layout = pg

    # 2. Modal body/table line spacing lock
    if body_ls_counter:
        profile.body_line_spacing = body_ls_counter.most_common(1)[0][0]
    if table_ls_counter:
        profile.table_line_spacing = table_ls_counter.most_common(1)[0][0]

    # 3. Table color / border theme lock
    theme = default_table_theme()
    samples = meta.get("table_style_samples") or []
    hdr_bf_counter: Counter[tuple[str, str, str, str, str, str]] = Counter()
    body_border_counter: Counter[str] = Counter()
    open_sides_votes: Counter[bool] = Counter()
    custom_banner_found = False
    custom_badge_found = False

    for smp in samples:
        rows_n = int(smp.get("rows", 1))
        cols_n = int(smp.get("cols", 1))
        first_txt = str(smp.get("first_text") or "").strip()
        if rows_n >= 2 and cols_n >= 2:
            hbf = smp.get("header_bf") or {}
            hfill = str(hbf.get("fill") or "").upper()
            if hfill and hfill != "NONE":
                hdr_bf_counter[(
                    hfill,
                    str(hbf.get("top_color") or "#000000").upper(),
                    str(hbf.get("top_width") or "0.4 mm"),
                    str(hbf.get("bottom_type") or "DOUBLE_SLIM").upper(),
                    str(hbf.get("bottom_color") or "#000000").upper(),
                    str(hbf.get("bottom_width") or "0.5 mm"),
                )] += 1
            lbf = smp.get("left_body_bf") or {}
            rbf = smp.get("right_body_bf") or {}
            if lbf and rbf:
                is_open = (str(lbf.get("left_type") or "").upper() == "NONE") and (str(rbf.get("right_type") or "").upper() == "NONE")
                open_sides_votes[is_open] += 1
            bc = str((lbf or rbf).get("top_color") or "").upper()
            if bc:
                body_border_counter[bc] += 1
        elif rows_n == 1 and cols_n == 1:
            sbf = smp.get("single_cell_bf") or {}
            sfill = str(sbf.get("fill") or "").upper()
            bcol = str(sbf.get("top_color") or sbf.get("bottom_color") or "").upper()
            btype = str(sbf.get("top_type") or "").upper()
            if smp.get("style_preset") == "section_banner" or _BANNER_SAMPLE_RE.match(first_txt):
                if sfill and sfill not in ("NONE", "#FFFFFF"):
                    theme["banner_fill"] = sfill
                if bcol:
                    theme["banner_border_color"] = bcol
                custom_banner_found = True
            elif smp.get("style_preset") == "callout_dashed" or first_txt.startswith("※") or btype == "DOT":
                if sfill and sfill not in ("NONE", "#FFFFFF"):
                    theme["callout_fill"] = sfill
                if bcol:
                    theme["callout_border_color"] = bcol
            elif smp.get("style_preset") == "task_strip" or _TASK_SAMPLE_RE.match(first_txt):
                if sfill and sfill not in ("NONE", "#FFFFFF"):
                    theme["strip_fill"] = sfill
                if bcol:
                    theme["strip_border_color"] = bcol
        elif rows_n == 1 and cols_n in (2, 3):
            b0 = smp.get("badge0_bf") or {}
            b2 = smp.get("badge2_bf") or {}
            b0_fill = str(b0.get("fill") or "").upper()
            b2_col = str(b2.get("top_color") or b2.get("left_color") or "").upper()
            if b0_fill and b0_fill not in ("NONE", "#FFFFFF"):
                theme["badge_fill"] = b0_fill
                custom_badge_found = True
            if b2_col:
                theme["badge_outline_color"] = b2_col

    if hdr_bf_counter:
        hf, tc, tw, bt, bc, bw = hdr_bf_counter.most_common(1)[0][0]
        theme["header_fill"] = hf
        theme["header_top_color"] = tc
        theme["header_top_width"] = tw
        theme["header_bottom_type"] = bt
        theme["header_bottom_color"] = bc
        theme["header_bottom_width"] = bw
    if open_sides_votes:
        theme["open_sides"] = open_sides_votes.most_common(1)[0][0]
    if body_border_counter:
        theme["body_border_color"] = body_border_counter.most_common(1)[0][0]

    accent = (
        theme["badge_fill"]
        if custom_badge_found
        else (theme["banner_border_color"] if custom_banner_found else "")
    )
    if accent and accent not in ("#000000", "#003366", "#002978"):
        theme["cover_bar_fill"] = accent
        theme["cover_box_color"] = accent

    profile.table_theme = theme

    # 4. Header / Footer / Page Number lock
    raw_hf = meta.get("header_footer") or {}
    if isinstance(raw_hf, dict) and raw_hf:
        hf_dict = default_header_footer()
        hf_dict.update(raw_hf)
        profile.header_footer = hf_dict

    pg_final = profile.page_layout
    orient_lbl = "가로" if pg_final.get("landscape") == "NARROWLY" or int(pg_final.get("width", 0)) > int(pg_final.get("height", 0)) else "세로"
    border_lbl = "좌우열림" if profile.table_theme.get("open_sides", True) else "닫힌테두리"
    hf_lbl = "쪽번호 있음" if profile.header_footer.get("has_page_num") else "쪽번호 없음"
    profile.description = (
        f"{doc.filename} 추출 — 용지 {orient_lbl}(폭 {pg_final.get('content_width')} HWPUNIT), "
        f"줄간격 본문 {profile.body_line_spacing}%/표 {profile.table_line_spacing}%, "
        f"표 헤더 {profile.table_theme.get('header_fill')}({border_lbl}), {hf_lbl}"
    )

    fonts = set(profile.allowed_fonts)
    for r in profile.rules.values():
        fonts.add(r.font)
        if r.bracket_font:
            fonts.add(r.bracket_font)
    profile.allowed_fonts = sorted(fonts)
    return profile

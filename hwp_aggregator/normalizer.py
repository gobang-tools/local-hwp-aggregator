"""2-Track HWP/HWPX style normalizer and content/layout audit linter."""
from __future__ import annotations

import copy
from datetime import date
import re
from typing import Iterable

from hwp_aggregator.korean_tone import convert_to_eumseumche, has_non_eumseumche_ending
from hwp_aggregator.models import (
    BlockItem,
    DocumentModel,
    IssueItem,
    NormalizeReport,
    ParagraphItem,
    RunStyle,
    StyleRule,
    TableCell,
    TableItem,
    TemplateProfile,
    TextRun,
)
from hwp_aggregator.profiles import resolve_profile
from hwp_aggregator.typography import (
    find_two_line_fit_spacing,
    inspect_line_layout_warnings,
    spacer_pt_for_next_block,
)

# Control / invisible chars cleanup
_ZERO_WIDTH_RE = re.compile(r"[\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\r]")
_ALT_SPACES_RE = re.compile(r"[\u3000\u00a0\u2002\u2003\u2004\u2005\u2006\u2008\u2009\u200a]")
_NUM_TILDE_RE = re.compile(r"(?<=\d)\s*~\s*(?=\d)")
_MULTI_SPACE_RE = re.compile(r" {2,}")
_INNER_PAREN_OPEN_RE = re.compile(r"\(\s+([^)\s])")
_INNER_PAREN_CLOSE_RE = re.compile(r"([^\s(])\s+\)")

# Bullet classifiers
_BOX_PREFIX_RE = re.compile(r"^(?:□|■|▫|口|ㅁ|▶|▸|◆|◇)(?:\s+|\u2007)?(.*)$", re.DOTALL)
_CIRCLE_PREFIX_RE = re.compile(r"^(?:◦|○|ㅇ|•|●)(?:\s+|\u2007)?(.*)$", re.DOTALL)
_NUM_BULLET_RE = re.compile(r"^(?:[①-⑩]|\d{1,2}\))(?:\s+|\u2007)+(.+)$", re.DOTALL)
_LATIN_O_BULLET_RE = re.compile(r"^[oO](?:\s+|\u2007)+([가-힣A-Za-z0-9(\[‘'\"].*)$", re.DOTALL)
_DASH_PREFIX_RE = re.compile(r"^(?:[-–—―·])(?:\s+|\u2007)+(.+)$", re.DOTALL)
_DASH_TIGHT_RE = re.compile(r"^[-–—―]([가-힣A-Za-z(\[‘'\"].+)$", re.DOTALL)
_NOTE_PREFIX_RE = re.compile(r"^\*(?:\s+|\u2007)?(.*)$", re.DOTALL)
_CALLOUT_PREFIX_RE = re.compile(r"^※(?:\s+|\u2007)?(.*)$", re.DOTALL)
_TABLE_ITEM_BULLET_RE = re.compile(r"^(?:▪|▫|•|●|■)(?:\s+|\u2007)?(.*)$", re.DOTALL)

_BRACKET_LEAD_RE = re.compile(r"^(\([^)\n]{1,60}\))(.*)$", re.DOTALL)
_TABLE_TITLE_RE = re.compile(r"^【\s*[^】]+\s*】$")
_TABLE_UNIT_RE = re.compile(r"^\(\s*단위\s*[:：]")
_SECTION_BANNER_RE = re.compile(r"^(?:\d+\.\s*(?:일반현황|주요\s*현안사항|업무추진|주요업무|’?\d{2}년\s*(?:업무추진|주요업무|성과)))")
_TASK_BANNER_RE = re.compile(r"^\d+\.\s*\S+")

# Linter patterns
_PLACEHOLDER_PATTERNS = (
    (re.compile(r"\(예시\)"), "양식 예시 문구 '(예시)'가 남아 있습니다."),
    (re.compile(r"ㅇ{2,}(?:팀|부서|이사|과|실)"), "양식 자리표시자('ㅇㅇㅇ팀/이사')가 남아 있습니다."),
    (re.compile(r"\(부서명\)"), "자리표시자 '(부서명)'을 실제 부서명으로 바꿔주세요."),
    (re.compile(r"(?:HY헤드라인M|HY울릉도M|휴먼명조|맑은\s*고딕)\s*\d+\s*pt"), "양식 서식 안내 텍스트(폰트명/pt)가 남아 있습니다."),
)

# Weekday check
_WDAYS = ("월", "화", "수", "목", "금", "토", "일")
_DATE_FOR_WDAY = re.compile(
    r"(?<!\d)(20\d{2})\s*(?:"
    r"년\s*(\d{1,2})\s*월\s*(\d{1,2})(?!\d)\s*일?"
    r"|([./-])\s*(\d{1,2})\s*\4\s*(\d{1,2})(?!\d)(?:일|\.)?"
    r")"
)
_IMMEDIATE_WDAY = re.compile(r"^\s*(?:\(\s*([월화수목금토일])(?:요일)?\s*\)|([월화수목금토일])요일)")

# Classification stamp & RRN check
_UNICODE_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"), ord("-"))
_ZERO_WIDTH_TRANS = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u200e\u200f\u2060\ufeff"), None)
_FULLWIDTH_TRANS = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_FULLWIDTH_TRANS[0x3000] = ord(" ")
_SCAN_TRANS = {**_FULLWIDTH_TRANS, **_UNICODE_DASHES, **_ZERO_WIDTH_TRANS}
_CLASSIFICATION_STAMP_RE = re.compile(
    r"(?<![\dA-Za-zⅠⅡⅢ])(?:[ⅠⅡⅢI123]|II|III)\s*급\s*비밀"
    r"|비밀\s*\(\s*(?:[ⅠⅡⅢI123]|II|III)\s*급\s*\)"
    r"|[\[\(<【「『]\s*(?:대\s*외\s*비|극\s*비|외부\s*유출\s*금지|외부\s*공개\s*금지|무단\s*배포\s*금지|무단\s*반출\s*금지)\s*[\]\)>】」』]"
    r"|(?:문서|보안)\s*등급\s*[:：]\s*(?:대\s*외\s*비|(?<![\dA-Za-zⅠⅡⅢ])(?:[ⅠⅡⅢI123]|II|III)\s*급\s*비밀|극\s*비)"
    r"|(?:^|\n)\s*(?:대\s*외\s*비(?:\s*\([^)\n]{1,24}\))?|극\s*비|외부\s*유출\s*금지|무단\s*배포\s*금지)\s*(?=$|\n)"
)
_RRN_RE = re.compile(r"(?<!\d)(?:\d\s*){6}-?\s*[1-8](?:\s*\d){6}(?!\d)")

# Opt-in Korean spacing / official notation checks
_KOREAN_SPACING_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"(?<!\d)(20\d{2})\.(\d{1,2})\.(?!\d)"), r"\1. \2.", "연·월 표기 뒤 공백 누락 (예: 2026. 12.)"),
    (re.compile(r"할수(있|없)"), r"할 수 \1", "'할 수 있다/없다' 의존명사 띄어쓰기"),
    (re.compile(r"할예정"), r"할 예정", "'할 예정' 의존명사 띄어쓰기"),
    (re.compile(r"수(있|없)도록"), r"수 \1도록", "'수 있도록/없도록' 띄어쓰기"),
    (re.compile(r"([을를])위한(?=\s|[가-힣])"), r"\1 위한", "조사 뒤 '위한' 띄어쓰기"),
    (re.compile(r"([을를])통한(?=\s|[가-힣])"), r"\1 통한", "조사 뒤 '통한' 띄어쓰기"),
    (re.compile(r"에따른(?=\s|[가-힣])"), r"에 따른", "'에 따른' 띄어쓰기"),
    (re.compile(r"에대한(?=\s|[가-힣])"), r"에 대한", "'에 대한' 띄어쓰기"),
    (re.compile(r"에관한(?=\s|[가-힣])"), r"에 관한", "'에 관한' 띄어쓰기"),
    (re.compile(r"\)및\s*"), ") 및 ", "괄호 뒤 '및' 띄어쓰기"),
    (re.compile(r"\)등(?=\s|[,.]|$)"), ") 등", "괄호 뒤 '등' 띄어쓰기"),
    (re.compile(r"(?<!\S)'(\d{2})년"), r"’\1년", "연도 약칭 따옴표 통일 (’26년)"),
)


def _clean_text_chars(text: str, *, preserve_protected: bool = False) -> str:
    s = _ZERO_WIDTH_RE.sub("", text)
    s = _ALT_SPACES_RE.sub(" ", s)
    s = s.replace("\t", " ")
    s = s.replace("\u318d", "·")  # HFT/구버전 아래아 가운뎃점 -> 표준 U+00B7
    s = s.replace("\uff5e", "∼")  # 전각 물결 -> 표준 U+223C
    s = _NUM_TILDE_RE.sub("∼", s)
    if preserve_protected:
        return s.strip()
    return s


def _collapse_inner_spaces(text: str, protected_labels: set[str]) -> str:
    stripped = text.strip()
    if stripped in protected_labels:
        return stripped
    s = _MULTI_SPACE_RE.sub(" ", stripped)
    s = _INNER_PAREN_OPEN_RE.sub(r"(\1", s)
    s = _INNER_PAREN_CLOSE_RE.sub(r"\1)", s)
    return s


def _classify_and_build_runs(
    para: ParagraphItem,
    profile: TemplateProfile,
    *,
    is_table_cell: bool = False,
    is_header_cell: bool = False,
    table_cols: int = 1,
    table_style_preset: str | None = None,
    cell_border_preset: str | None = None,
    cell_col: int = 0,
    accepted_suggestions: set[str] | None = None,
    suggestion_seq: list[int] | None = None,
    issues: list[IssueItem] | None = None,
    auto_fit_two_lines: bool = False,
    convert_eumseumche: bool = True,
    content_width_hwp: int = 48190,
) -> tuple[str, list[TextRun], str]:
    """Normalize a single ParagraphItem in-place logic, returning (role, new_runs, align)."""
    raw_text = para.text
    orig_style = para.runs[0].style if para.runs else RunStyle()
    orig_sig = orig_style.signature()

    # 1. Protected 1pt divider or small graphic spacer
    if para.max_size_pt <= profile.min_divider_pt and para.is_blank:
        para.role = "divider"
        return "divider", copy.deepcopy(para.runs), para.align

    # 2. Protected blank-line spacer
    if para.is_blank:
        para.role = "spacer"
        clean_runs = [TextRun(text="", style=copy.deepcopy(orig_style))]
        return "spacer", clean_runs, para.align

    # 3. Protected large cover / TOC titles (>= 20pt outside normal section banner)
    stripped_raw = _clean_text_chars(raw_text).strip()
    if para.max_size_pt >= profile.cover_title_min_pt and not _BOX_PREFIX_RE.match(stripped_raw) and not _CIRCLE_PREFIX_RE.match(stripped_raw):
        # Keep large cover/TOC sizes, just strip tabs/zero-width if any and fix spacing if needed
        para.role = "cover_title"
        return "cover_title", copy.deepcopy(para.runs), para.align

    protected_set = set(profile.protected_labels)

    # Check if text is a protected spaced label (e.g., "목  차", "구   분")
    if stripped_raw in protected_set:
        role = "table_header" if (is_table_cell and is_header_cell) else ("table_body" if is_table_cell else "body")
        rule = profile.rules[role]
        new_runs = [TextRun(text=stripped_raw, style=rule.to_run_style())]
        _record_style_diff(
            issues,
            location=para.location,
            before_text=raw_text,
            after_text=stripped_raw,
            orig_runs=para.runs,
            new_runs=new_runs,
        )
        if role == "table_body" and para.align in ("LEFT", "CENTER", "RIGHT"):
            return role, new_runs, para.align
        return role, new_runs, rule.align

    # 4. Determine structural role
    cleaned_no_zw = _clean_text_chars(raw_text).replace("\u2007", " ")
    leading_stripped = cleaned_no_zw.strip()

    role = "body"
    body_text = leading_stripped
    prefix = ""

    if is_table_cell:
        # Handle standard visual banner/badge/strip/callout/cover tables first
        if cell_border_preset == "badge_spacer":
            para.role = "spacer"
            return "spacer", copy.deepcopy(para.runs), para.align
        if table_style_preset == "cover_box" or cell_border_preset in ("cover_navy_bar", "cover_title_mid", "cover_div_box"):
            para.role = "cover_title"
            return "cover_title", copy.deepcopy(para.runs), para.align

        preset_visual: tuple[str, RunStyle, str, bool] | None = None
        if cell_border_preset == "badge_dark_navy" or (table_style_preset == "sub_badge" and cell_col == 0):
            preset_visual = ("section_banner", RunStyle(font="HY헤드라인M", size_pt=16.0, bold=True, color="#FFFFFF"), "CENTER", False)
        elif cell_border_preset == "badge_outline" or (table_style_preset == "sub_badge" and cell_col == 2):
            preset_visual = ("section_banner", RunStyle(font="HY헤드라인M", size_pt=16.0, bold=False, color="#000000"), "LEFT", False)
        elif cell_border_preset == "banner_navy" or table_style_preset == "section_banner":
            preset_visual = ("section_banner", RunStyle(font="HY헤드라인M", size_pt=20.0, bold=False, color="#000000"), "LEFT", True)
        elif cell_border_preset == "strip_cream" or table_style_preset == "task_strip":
            preset_visual = ("task_banner", RunStyle(font="HY헤드라인M", size_pt=15.0, bold=False, color="#000000"), "LEFT", False)
        elif cell_border_preset == "callout_blue_dash" or table_style_preset == "callout_dashed":
            preset_visual = ("callout", RunStyle(font="맑은 고딕", size_pt=12.0, bold=False, color="#000000"), "LEFT", False)

        if preset_visual is not None:
            v_role, v_style, v_align, keep_fw = preset_visual
            v_text = _collapse_inner_spaces(leading_stripped, protected_set)
            if keep_fw and v_text and v_text[0].isdigit():
                v_text = f"\u2007{v_text}"
            new_runs = [TextRun(text=v_text, style=v_style)]
            _record_style_diff(
                issues,
                location=para.location,
                before_text=raw_text,
                after_text=v_text,
                orig_runs=para.runs,
                new_runs=new_runs,
            )
            return v_role, new_runs, v_align

        if table_cols == 1 and _SECTION_BANNER_RE.match(leading_stripped):
            role = "section_banner"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)
        elif table_cols == 1 and _TABLE_TITLE_RE.match(leading_stripped):
            role = "table_title"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)
        elif table_cols == 1 and _TABLE_UNIT_RE.match(leading_stripped):
            role = "table_unit"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)
        elif table_cols == 1 and _CALLOUT_PREFIX_RE.match(leading_stripped):
            m = _CALLOUT_PREFIX_RE.match(leading_stripped)
            role = "callout"
            body_text = _collapse_inner_spaces(m.group(1), protected_set) if m else leading_stripped
            prefix = profile.rules["callout"].prefix
        elif table_cols == 1 and _TASK_BANNER_RE.match(leading_stripped) and not is_header_cell:
            role = "task_banner"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)
        elif is_header_cell:
            role = "table_header"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)
        else:
            role = "table_body"
            # Normalize table inner bullet (e.g. • or ■ -> ▪ )
            lines_out = []
            for ln in leading_stripped.split("\n"):
                ln_s = ln.strip()
                m_t = _TABLE_ITEM_BULLET_RE.match(ln_s)
                if m_t:
                    lines_out.append("▪ " + _collapse_inner_spaces(m_t.group(1), protected_set))
                else:
                    lines_out.append(_collapse_inner_spaces(ln_s, protected_set))
            body_text = "\n".join(lines_out)
    else:
        if _TABLE_TITLE_RE.match(leading_stripped):
            role = "table_title"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)
        elif _TABLE_UNIT_RE.match(leading_stripped):
            role = "table_unit"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)
        elif m := _BOX_PREFIX_RE.match(leading_stripped):
            role = "box"
            prefix = profile.rules["box"].prefix
            body_text = _collapse_inner_spaces(m.group(1), protected_set)
        elif (
            (m := _CIRCLE_PREFIX_RE.match(leading_stripped))
            or (m := _NUM_BULLET_RE.match(leading_stripped))
            or (m := _LATIN_O_BULLET_RE.match(leading_stripped))
        ):
            rest = _collapse_inner_spaces(m.group(1), protected_set)
            if _BRACKET_LEAD_RE.match(rest):
                role = "circle_bracket"
                prefix = profile.rules["circle_bracket"].prefix
            else:
                role = "circle"
                prefix = profile.rules["circle"].prefix
            body_text = rest
        elif (m := _DASH_PREFIX_RE.match(leading_stripped)) or (m := _DASH_TIGHT_RE.match(leading_stripped)):
            role = "dash"
            prefix = profile.rules["dash"].prefix
            body_text = _collapse_inner_spaces(m.group(1), protected_set)
        elif m := _NOTE_PREFIX_RE.match(leading_stripped):
            role = "note"
            prefix = profile.rules["note"].prefix
            body_text = _collapse_inner_spaces(m.group(1), protected_set)
        elif m := _CALLOUT_PREFIX_RE.match(leading_stripped):
            role = "callout"
            prefix = profile.rules["callout"].prefix
            body_text = _collapse_inner_spaces(m.group(1), protected_set)
        else:
            role = "body"
            body_text = _collapse_inner_spaces(leading_stripped, protected_set)

    # 5. Apply opt-in Korean spacing suggestions if user checked them; otherwise emit warnings
    full_candidate = f"{prefix}{body_text}"
    full_candidate = _scan_and_optionally_apply_korean_spacing(
        full_candidate,
        location=para.location,
        accepted_suggestions=accepted_suggestions,
        suggestion_seq=suggestion_seq,
        issues=issues,
    )
    if prefix and full_candidate.startswith(prefix):
        body_text = full_candidate[len(prefix) :]
    elif prefix:
        # fallback keep prefix intact
        pass
    else:
        body_text = full_candidate

    # 5.5 Deterministic Korean narrative/polite -> 음슴체 (~함/~임/~됨/~음) conversion
    if convert_eumseumche and role in ("box", "circle_bracket", "circle", "dash", "note", "callout", "body", "table_body"):
        orig_body = body_text
        converted_body, tone_changes = convert_to_eumseumche(body_text)
        if tone_changes and converted_body != orig_body:
            body_text = converted_body
            if issues is not None:
                issues.append(
                    IssueItem(
                        id=f"fix-tone-{len(issues) + 1}",
                        category="style_tone",
                        severity="fixed",
                        location=para.location,
                        before_text=f"{prefix}{orig_body}",
                        after_text=f"{prefix}{converted_body}",
                        before_style=role,
                        after_style="음슴체(∼함/∼임/∼됨/∼음)",
                        auto_fixed=True,
                        message=f"음슴체 자동 변환 ({', '.join(f'{a}→{b}' for a, b in tone_changes[:3])})",
                    )
                )

    # 6. Build canonical TextRuns
    rule = profile.rules.get(role) or profile.rules["body"]
    new_runs: list[TextRun] = []
    if role == "circle_bracket":
        bm = _BRACKET_LEAD_RE.match(body_text)
        if bm:
            bracket_part, tail_part = bm.group(1), bm.group(2)
            base_style = rule.to_run_style()
            bracket_style = RunStyle(
                font=rule.bracket_font or "HY울릉도M",
                size_pt=rule.bracket_size_pt or rule.size_pt,
                bold=rule.bracket_bold,
                ratio=rule.ratio,
                spacing=rule.spacing,
            )
            new_runs.append(TextRun(text=prefix, style=base_style))
            new_runs.append(TextRun(text=bracket_part, style=bracket_style))
            if tail_part:
                new_runs.append(TextRun(text=tail_part, style=base_style))
        else:
            new_runs.append(TextRun(text=f"{prefix}{body_text}", style=rule.to_run_style()))
    else:
        new_runs.append(TextRun(text=f"{prefix}{body_text}", style=rule.to_run_style()))

    after_text = "".join(r.text for r in new_runs)
    _record_style_diff(
        issues,
        location=para.location,
        before_text=raw_text,
        after_text=after_text,
        orig_runs=para.runs,
        new_runs=new_runs,
    )

    # 7. Run content/audit linters (warnings, never mutating)
    _run_content_linters(after_text, location=para.location, issues=issues)
    if not is_table_cell:
        _check_prose_style_tone(after_text, role, location=para.location, issues=issues)

    # 8. Auto-fit 2-line boundary / 3-line minor overflow, then emit advisory layout warnings
    if not is_table_cell and role in ("circle_bracket", "circle", "dash"):
        if auto_fit_two_lines:
            fit = find_two_line_fit_spacing(new_runs, role, width_hwp=content_width_hwp)
            if fit is not None:
                before_fit_sig = _run_styles_signature(new_runs)
                sp_val = int(fit["spacing"])
                for rn in new_runs:
                    rn.style.spacing = sp_val
                if issues is not None:
                    b_m = fit["before"]
                    a_m = fit["after"]
                    b_pct = int(round(b_m["second_line_fill"] * 100)) if b_m["line_count"] >= 2 else 100
                    a_pct = int(round(a_m["second_line_fill"] * 100)) if a_m["line_count"] >= 2 else 100
                    reason_txt = (
                        f"3줄 미세 넘침('{b_m['last_line_text']}') 해소"
                        if fit["reason"] == "overflow_3line_minor"
                        else f"2줄 경계({b_pct}%) 안전 여백 확보"
                    )
                    issues.append(
                        IssueItem(
                            id=f"fix-fit-{len(issues) + 1}",
                            category="layout_fit",
                            severity="fixed",
                            location=para.location,
                            before_text=after_text,
                            after_text=after_text,
                            before_style=before_fit_sig,
                            after_style=_run_styles_signature(new_runs),
                            auto_fixed=True,
                            message=f"{reason_txt} — 자간 0% → {sp_val}% 자동 맞춤 (2줄 채움 → {a_pct}%)",
                        )
                    )
        if issues is not None:
            lead_run = new_runs[-1] if new_runs else TextRun(text="", style=rule.to_run_style())
            for lmsg in inspect_line_layout_warnings(
                after_text,
                role,
                face=lead_run.style.font,
                size_pt=lead_run.style.size_pt,
                runs=new_runs,
                width_hwp=content_width_hwp,
            ):
                issues.append(
                    IssueItem(
                        id=f"warn-lay-{len(issues) + 1}",
                        category="layout",
                        severity="warn",
                        location=para.location,
                        before_text=after_text,
                        after_text=after_text,
                        before_style=_run_styles_signature(new_runs),
                        after_style=_run_styles_signature(new_runs),
                        auto_fixed=False,
                        message=lmsg,
                    )
                )

    if role == "table_body" and para.align in ("LEFT", "CENTER", "RIGHT"):
        return role, new_runs, para.align
    return role, new_runs, rule.align


def _run_styles_signature(runs: list[TextRun]) -> str:
    if not runs:
        return "-"
    seen: list[str] = []
    for r in runs:
        sig = r.style.signature()
        if sig not in seen:
            seen.append(sig)
    return " / ".join(seen)


def _record_style_diff(
    issues: list[IssueItem] | None,
    *,
    location: str,
    before_text: str,
    after_text: str,
    orig_runs: list[TextRun],
    new_runs: list[TextRun],
) -> None:
    if issues is None:
        return
    orig_fonts = {r.style.font for r in orig_runs if r.text.strip()} or ({orig_runs[0].style.font} if orig_runs else set())
    new_fonts = {r.style.font for r in new_runs if r.text.strip()} or ({new_runs[0].style.font} if new_runs else set())
    orig_sizes = {round(r.style.size_pt, 1) for r in orig_runs if r.text.strip()} or ({round(orig_runs[0].style.size_pt, 1)} if orig_runs else set())
    new_sizes = {round(r.style.size_pt, 1) for r in new_runs if r.text.strip()} or ({round(new_runs[0].style.size_pt, 1)} if new_runs else set())
    orig_rs = {(r.style.ratio, r.style.spacing) for r in orig_runs if r.text.strip()}
    new_rs = {(r.style.ratio, r.style.spacing) for r in new_runs if r.text.strip()}

    before_sig = _run_styles_signature(orig_runs)
    after_sig = _run_styles_signature(new_runs)

    msgs: list[str] = []
    cat = "whitespace"
    if orig_fonts != new_fonts:
        cat = "font"
        msgs.append(f"폰트 교정 ({', '.join(sorted(orig_fonts))} → {', '.join(sorted(new_fonts))})")
    if orig_sizes != new_sizes:
        if cat == "whitespace":
            cat = "size"
        msgs.append(f"크기 교정 ({', '.join(str(x) + 'pt' for x in sorted(orig_sizes))} → {', '.join(str(x) + 'pt' for x in sorted(new_sizes))})")
    if orig_rs != new_rs:
        if cat == "whitespace":
            cat = "ratio_spacing"
        msgs.append("장평/자간 100%/0% 통일")

    if before_text != after_text:
        b_ch = before_text.lstrip()[:1]
        a_ch = after_text.lstrip()[:1]
        if "\u318d" in before_text or "\uff5e" in before_text or _NUM_TILDE_RE.search(before_text):
            if cat == "whitespace":
                cat = "font_compat"
            msgs.append("구버전 호환 기호 교정 (ㆍ→· / ~→∼)")
        if b_ch != a_ch and (
            b_ch in "■▪▫口ㅁㅇ○•●oO–—―·▶▸◆◇①②③④⑤⑥⑦⑧⑨⑩"
            or re.match(r"^\d{1,2}\)", before_text.lstrip())
        ):
            cat = "bullet"
            msgs.append(f"글머리 기호 통일 ('{b_ch}' → '{a_ch}')")
        elif before_text[:6].count(" ") != after_text[:6].count(" ") or ("\u2007" in after_text and "\u2007" not in before_text):
            if cat == "whitespace":
                cat = "indent"
            msgs.append("들여쓰기·기호 공백(고정폭) 통일")
        else:
            msgs.append("불필요 공백/제어문자 정리")

    if msgs:
        issues.append(
            IssueItem(
                id=f"fix-{len(issues) + 1}",
                category=cat,
                severity="fixed",
                location=location,
                before_text=before_text,
                after_text=after_text,
                before_style=before_sig,
                after_style=after_sig,
                auto_fixed=True,
                message=" · ".join(msgs),
            )
        )


def _scan_and_optionally_apply_korean_spacing(
    text: str,
    *,
    location: str,
    accepted_suggestions: set[str] | None,
    suggestion_seq: list[int] | None,
    issues: list[IssueItem] | None,
) -> str:
    if suggestion_seq is None:
        return text
    cur = text
    for pat, repl, desc in _KOREAN_SPACING_RULES:
        if pat.search(cur):
            suggestion_seq[0] += 1
            sug_id = f"sug_{suggestion_seq[0]}"
            proposed = pat.sub(repl, cur)
            if proposed == cur:
                continue
            if accepted_suggestions and sug_id in accepted_suggestions:
                if issues is not None:
                    issues.append(
                        IssueItem(
                            id=f"fix-sp-{len(issues) + 1}",
                            category="korean_spacing",
                            severity="fixed",
                            location=location,
                            before_text=cur,
                            after_text=proposed,
                            before_style="-",
                            after_style="-",
                            auto_fixed=True,
                            message=f"[선택 적용됨] {desc}",
                            suggestion_id=sug_id,
                        )
                    )
                cur = proposed
            else:
                if issues is not None:
                    issues.append(
                        IssueItem(
                            id=f"warn-sp-{len(issues) + 1}",
                            category="korean_spacing",
                            severity="warn",
                            location=location,
                            before_text=cur,
                            after_text=proposed,
                            before_style="-",
                            after_style="-",
                            auto_fixed=False,
                            message=desc,
                            suggestion_id=sug_id,
                        )
                    )
    return cur


def _run_content_linters(text: str, *, location: str, issues: list[IssueItem] | None) -> None:
    if issues is None or not text.strip():
        return
    # 1. Placeholder check
    for pat, msg in _PLACEHOLDER_PATTERNS:
        if pat.search(text):
            issues.append(
                IssueItem(
                    id=f"warn-ph-{len(issues) + 1}",
                    category="placeholder",
                    severity="warn",
                    location=location,
                    before_text=text,
                    after_text=text,
                    before_style="-",
                    after_style="-",
                    auto_fixed=False,
                    message=msg,
                )
            )
            break

    # 2. Weekday mismatch check
    for m in _DATE_FOR_WDAY.finditer(text):
        y = int(m.group(1))
        mo = int(m.group(2) if m.group(2) is not None else m.group(5))
        d = int(m.group(3) if m.group(3) is not None else m.group(6))
        wm = _IMMEDIATE_WDAY.match(text[m.end() :])
        try:
            actual = _WDAYS[date(y, mo, d).weekday()]
        except ValueError:
            issues.append(
                IssueItem(
                    id=f"warn-dt-{len(issues) + 1}",
                    category="weekday",
                    severity="error",
                    location=location,
                    before_text=text,
                    after_text=text,
                    before_style="-",
                    after_style="-",
                    auto_fixed=False,
                    message=f"달력에 없는 날짜입니다: {m.group(0).strip()}",
                )
            )
            continue
        if wm:
            stated = wm.group(1) or wm.group(2)
            if stated != actual:
                span = (m.group(0) + wm.group(0)).strip()
                issues.append(
                    IssueItem(
                        id=f"warn-wk-{len(issues) + 1}",
                        category="weekday",
                        severity="error",
                        location=location,
                        before_text=text,
                        after_text=text,
                        before_style="-",
                        after_style="-",
                        auto_fixed=False,
                        message=f"날짜↔요일 불일치: {span} → 실제 ({actual})요일",
                    )
                )

    # 3. Security stamp & RRN check
    scan = text.translate(_SCAN_TRANS)
    if _CLASSIFICATION_STAMP_RE.search(scan):
        issues.append(
            IssueItem(
                id=f"warn-sec-{len(issues) + 1}",
                category="security",
                severity="error",
                location=location,
                before_text=text,
                after_text=text,
                before_style="-",
                after_style="-",
                auto_fixed=False,
                message="보안등급([대외비]/비밀/외부유출금지) 표식이 포함되어 있습니다.",
            )
        )
    for match in _RRN_RE.finditer(scan):
        digits = "".join(ch for ch in match.group(0) if ch.isdigit())
        if len(digits) == 13:
            mm, dd = int(digits[2:4]), int(digits[4:6])
            if 1 <= mm <= 12 and 1 <= dd <= 31:
                issues.append(
                    IssueItem(
                        id=f"warn-rrn-{len(issues) + 1}",
                        category="security",
                        severity="error",
                        location=location,
                        before_text=text,
                        after_text=text,
                        before_style="-",
                        after_style="-",
                        auto_fixed=False,
                        message="주민등록번호 패턴이 감지되었습니다. 취합 전 마스킹 여부를 확인하세요.",
                    )
                )
                break


def _check_prose_style_tone(text: str, role: str, *, location: str, issues: list[IssueItem] | None) -> None:
    """Detect unconverted narrative/polite endings or unbulleted narrative paragraphs."""
    if issues is None or role not in ("box", "circle_bracket", "circle", "dash", "note", "body"):
        return
    stripped = text.strip()
    if not stripped:
        return
    if has_non_eumseumche_ending(stripped):
        issues.append(
            IssueItem(
                id=f"warn-tone-{len(issues) + 1}",
                category="style_tone",
                severity="warn",
                location=location,
                before_text=text,
                after_text=text,
                before_style=role,
                after_style="음슴체(∼함/∼임/∼됨/∼음) 권장",
                auto_fixed=False,
                message="서술형·경어체 문체 잔존 — 음슴체 자동 변환이 꺼져 있거나 예외 종결어미입니다. 보고서 음슴체(∼함/∼임) 적용을 확인하세요.",
            )
        )
    if role == "body" and len(stripped) >= 15:
        issues.append(
            IssueItem(
                id=f"warn-body-{len(issues) + 1}",
                category="style_tone",
                severity="warn",
                location=location,
                before_text=text,
                after_text=text,
                before_style="일반 본문(기호 누락)",
                after_style="□ / ◦ / - 계층 기호 부여 권장",
                auto_fixed=False,
                message="글머리 기호 누락(일반 서술문) — 계층 기호(□/◦/-) 부여 여부를 확인하세요.",
            )
        )


def _normalize_semantic_table_preset(tbl: TableItem, issues: list[IssueItem]) -> None:
    """Recover standard institutional table presets for unstyled or messy-bordered user tables."""
    if tbl.style_preset in ("section_banner", "sub_badge", "task_strip", "callout_dashed", "cover_box"):
        return

    if tbl.rows == 1 and tbl.cols == 1 and tbl.cells:
        txt = tbl.cells[0].text.strip()
        if _SECTION_BANNER_RE.match(txt):
            tbl.style_preset = "section_banner"
            tbl.cells[0].border_preset = "banner_navy"
            issues.append(
                IssueItem(
                    id=f"fix-tblstyle-{len(issues) + 1}",
                    category="table_style",
                    severity="fixed",
                    location=tbl.location,
                    before_text=txt[:60],
                    after_text=txt[:60],
                    before_style="비표준 단원 표",
                    after_style="표준 대단원 배너(#DFE6F7/#002978)",
                    auto_fixed=True,
                    message="대단원 배너 양식 자동 복구",
                )
            )
            return
        if _CALLOUT_PREFIX_RE.match(txt):
            tbl.style_preset = "callout_dashed"
            tbl.cells[0].border_preset = "callout_blue_dash"
            issues.append(
                IssueItem(
                    id=f"fix-tblstyle-{len(issues) + 1}",
                    category="table_style",
                    severity="fixed",
                    location=tbl.location,
                    before_text=txt[:60],
                    after_text=txt[:60],
                    before_style="비표준 안내 박스",
                    after_style="표준 파란 파선 박스(#DFE6F7/#315F97)",
                    auto_fixed=True,
                    message="안내(※) 파선 박스 양식 자동 복구",
                )
            )
            return
        if _TASK_BANNER_RE.match(txt):
            tbl.style_preset = "task_strip"
            tbl.cells[0].border_preset = "strip_cream"
            issues.append(
                IssueItem(
                    id=f"fix-tblstyle-{len(issues) + 1}",
                    category="table_style",
                    severity="fixed",
                    location=tbl.location,
                    before_text=txt[:60],
                    after_text=txt[:60],
                    before_style="비표준 세부과제 띠",
                    after_style="표준 크림색 과제 띠(#FDFEEB)",
                    auto_fixed=True,
                    message="세부사업 크림색 띠 양식 자동 복구",
                )
            )
            return

    if tbl.rows == 1 and tbl.cols in (2, 3):
        cells_sorted = sorted(tbl.cells, key=lambda c: c.col)
        if len(cells_sorted) >= 2:
            col0_txt = cells_sorted[0].text.strip()
            last_txt = cells_sorted[-1].text.strip()
            if re.fullmatch(r"\d{1,2}", col0_txt) and 1 <= len(last_txt) <= 32:
                tbl.style_preset = "sub_badge"
                if tbl.cols == 2:
                    c0 = cells_sorted[0]
                    c2 = cells_sorted[1]
                    rh = (tbl.row_heights_hwp[0] if tbl.row_heights_hwp else c0.height_hwp) or 1900
                    c0.border_preset = "badge_dark_navy"
                    c0.width_hwp = 2856
                    c0.height_hwp = rh
                    c2.col = 2
                    c2.border_preset = "badge_outline"
                    c2.width_hwp = 44471
                    c2.height_hwp = rh
                    c1 = TableCell(
                        row=0,
                        col=1,
                        width_hwp=566,
                        height_hwp=rh,
                        border_preset="badge_spacer",
                        paragraphs=[
                            ParagraphItem(
                                index=0,
                                runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=10.0))],
                                align="LEFT",
                                in_table=True,
                            )
                        ],
                    )
                    tbl.cols = 3
                    tbl.cells = [c0, c1, c2]
                    tbl.col_widths_hwp = [2856, 566, 44471]
                    tbl.row_heights_hwp = [rh]
                else:
                    for idx_c, c in enumerate(cells_sorted[:3]):
                        c.border_preset = ("badge_dark_navy", "badge_spacer", "badge_outline")[idx_c]
                issues.append(
                    IssueItem(
                        id=f"fix-tblstyle-{len(issues) + 1}",
                        category="table_style",
                        severity="fixed",
                        location=tbl.location,
                        before_text=f"[{col0_txt}] {last_txt}",
                        after_text=f"[{col0_txt}] {last_txt}",
                        before_style="비표준 1x2/1x3 제목표",
                        after_style="표준 짙은남색 배지(#003366)+파란테두리(#315F97)",
                        auto_fixed=True,
                        message="소단원 번호 배지·제목 박스 양식 자동 복구",
                    )
                )
                return

    if tbl.rows >= 2 and tbl.cols >= 2 and tbl.style_preset is None:
        tbl.style_preset = "data_table"
        for c in tbl.cells:
            if not c.is_divider_cell:
                c.border_preset = None
            c.is_header = (c.row == 0)
        issues.append(
            IssueItem(
                id=f"fix-tblstyle-{len(issues) + 1}",
                category="table_style",
                severity="fixed",
                location=tbl.location,
                before_text=f"{tbl.rows}x{tbl.cols} 비규격 표",
                after_text=f"{tbl.rows}x{tbl.cols} 본문 데이터 표(#D9D9D9 이중밑줄·좌우열림)",
                before_style="비표준 표 테두리/배경",
                after_style="표준 데이터 표",
                auto_fixed=True,
                message="본문 데이터 표 테두리·머리행 양식 자동 복구",
            )
        )


def _check_headcount_table(tbl: TableItem, issues: list[IssueItem]) -> None:
    """Verify '조직 및 정원' / '조직 현황' row totals: 계 == sum(1급, 2~3급, 4급 이하)."""
    hdr_texts = [c.text.replace(" ", "").strip() for c in tbl.row_cells(0)]
    if not ("구분" in hdr_texts and "계" in hdr_texts):
        return
    for r in range(1, tbl.rows):
        cells = tbl.row_cells(r)
        if len(cells) < 5:
            continue
        # Extract last 4 numeric-candidate cells (계, 1급, 2~3급, 4급 이하)
        # In row 1 (정 원): [정 원, 계, 1급, 2~3급, 4급 이하] (5 cells)
        # In row 2+ (현 원): [현 원(rowspan), 계/팀명, 계, 1급, 2~3급, 4급 이하] (5 or 6 cells)
        tail = cells[-4:]
        nums: list[int] = []
        for c in tail:
            val = c.text.replace(",", "").strip()
            if re.fullmatch(r"\d+", val):
                nums.append(int(val))
        if len(nums) == 4:
            total, c1, c2, c3 = nums
            if total != c1 + c2 + c3:
                row_label = " / ".join(c.text.strip() for c in cells[:-4] if c.text.strip()) or f"{r + 1}행"
                issues.append(
                    IssueItem(
                        id=f"warn-hc-{len(issues) + 1}",
                        category="headcount",
                        severity="error",
                        location=f"{tbl.location}/r{r}",
                        before_text=f"계 {total} (1급 {c1} + 2~3급 {c2} + 4급이하 {c3})",
                        after_text=f"합계 {c1 + c2 + c3}",
                        before_style="-",
                        after_style="-",
                        auto_fixed=False,
                        message=f"정원/현원표({row_label}) 합계 불일치: 기재된 계={total}, 실제 합={c1 + c2 + c3}",
                    )
                )


def _audit_font_diagnostics(doc: DocumentModel, *, font_compat_mode: str, issues: list[IssueItem]) -> None:
    diag = (doc.metadata or {}).get("font_diagnostics") or {}
    if not diag:
        return
    hft_fonts = diag.get("hft_fonts") or []
    ttf_fonts = diag.get("ttf_fonts") or []
    dup_hm = bool(diag.get("duplicate_human_myeongjo"))
    drift = int(diag.get("lang_ref_drift_count") or 0)
    aliases = diag.get("legacy_myeongjo_aliases") or []

    msgs: list[str] = []
    if dup_hm:
        msgs.append("중복 '휴먼명조' 글꼴 정의 병합")
    if font_compat_mode == "legacy_mixed_hft":
        msgs.append("다운로드 양식 동일 구버전 조합(한글=휴먼명조 / 영문·숫자=HCI Poppy HFT / 기호·한자=한양신명조 HFT / 사용자=명조 HFT + TTF 폴백) 적용")
    elif font_compat_mode == "legacy_hft" and "휴먼명조" in ttf_fonts:
        msgs.append("신버전 TTF 휴먼명조 → 구버전 HFT(+TTF 안전폴백) 정규화")
    elif font_compat_mode == "modern_ttf" and "휴먼명조" in hft_fonts:
        msgs.append("구버전 HFT 휴먼명조 → 신버전 TTF 정규화")
    if drift > 0:
        msgs.append(f"언어별(한글/영문/한자/기호) 글꼴 참조 어긋남 {drift}건 일원화")
    if aliases:
        msgs.append(f"유사 명조 잔존 글꼴({', '.join(aliases[:4])})을 '휴먼명조'로 통일")

    if msgs:
        if font_compat_mode == "legacy_mixed_hft":
            after_txt = "휴먼명조+HCI Poppy+한양신명조 (구버전 HFT+TTF 폴백)"
            after_st = "한글=휴먼명조 · 영문=HCI Poppy · 기호/한자=한양신명조 · 사용자=명조"
        elif font_compat_mode == "legacy_hft":
            after_txt = "휴먼명조 (HFT+TTF 폴백)"
            after_st = "7개 언어군 단일 fontRef 잠금"
        else:
            after_txt = "휴먼명조 (TTF)"
            after_st = "7개 언어군 단일 fontRef 잠금"
        issues.append(
            IssueItem(
                id=f"fix-fc-{len(issues) + 1}",
                category="font_compat",
                severity="fixed",
                location="Contents/header.xml",
                before_text=", ".join(hft_fonts + ttf_fonts + aliases)[:120] or "혼재 글꼴",
                after_text=after_txt,
                before_style=f"중복={dup_hm}, 언어어긋남={drift}",
                after_style=after_st,
                auto_fixed=True,
                message=" · ".join(msgs),
            )
        )


def _normalize_body_spacers(blocks: list[BlockItem], issues: list[IssueItem]) -> list[BlockItem]:
    """Ensure clean 15/10/8/6/3pt spacer blank paragraphs between body hierarchy items."""
    out: list[BlockItem] = []
    in_body = False
    pending_spacer: BlockItem | None = None
    collapsed_dups = 0
    adjusted_or_inserted = 0

    for b in blocks:
        if b.kind == "paragraph" and b.paragraph is not None and b.paragraph.role == "spacer":
            if not in_body:
                out.append(b)
            else:
                if pending_spacer is not None:
                    collapsed_dups += 1
                pending_spacer = b
            continue

        # Determine if we have entered body content (past cover/TOC)
        if not in_body:
            if b.kind == "paragraph" and b.paragraph is not None:
                if b.paragraph.role in ("box", "circle_bracket", "circle", "dash", "note", "callout"):
                    in_body = True
                elif b.paragraph.role == "cover_title":
                    out.append(b)
                    continue
                else:
                    in_body = True
            elif b.kind == "table" and b.table is not None:
                txt = " ".join(c.text for c in b.table.cells[:4])
                if any(k in txt for k in ("1. 일반현황", "일반현황", "조직 현황", "조직 및 정원")):
                    in_body = True
                else:
                    out.append(b)
                    continue

        # Now in_body == True and b is a non-spacer block
        want_pt: int | None = None
        if b.kind == "table":
            want_pt = spacer_pt_for_next_block("table", is_table=True)
        elif b.kind == "paragraph" and b.paragraph is not None:
            want_pt = spacer_pt_for_next_block(b.paragraph.role, is_table=False)

        if want_pt is not None and out:
            prev_block = out[-1]
            prev_is_box = (
                prev_block.kind == "paragraph"
                and prev_block.paragraph is not None
                and prev_block.paragraph.role == "box"
            )
            # Don't add a table spacer right after a □ box or section banner
            if not (b.kind == "table" and prev_is_box):
                if pending_spacer is not None and pending_spacer.paragraph is not None:
                    cur_pt = pending_spacer.paragraph.max_size_pt
                    if abs(cur_pt - want_pt) > 0.1 or (pending_spacer.paragraph.runs and pending_spacer.paragraph.runs[0].style.font != "휴먼명조"):
                        pending_spacer.paragraph.runs = [
                            TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=float(want_pt), ratio=100, spacing=0))
                        ]
                        adjusted_or_inserted += 1
                    out.append(pending_spacer)
                else:
                    out.append(
                        BlockItem(
                            kind="paragraph",
                            paragraph=ParagraphItem(
                                index=0,
                                runs=[TextRun(text="", style=RunStyle(font="휴먼명조", size_pt=float(want_pt), ratio=100, spacing=0))],
                                align="JUSTIFY",
                                role="spacer",
                            ),
                        )
                    )
                    adjusted_or_inserted += 1
        elif pending_spacer is not None:
            out.append(pending_spacer)

        pending_spacer = None
        out.append(b)

    if collapsed_dups or adjusted_or_inserted:
        issues.append(
            IssueItem(
                id=f"fix-sp-{len(issues) + 1}",
                category="spacer",
                severity="fixed",
                location="Section0/간격빈줄",
                before_text=f"중복 빈줄 {collapsed_dups}건",
                after_text="계층별 15/10/8/6/3pt 빈줄 통일",
                before_style="-",
                after_style="휴먼명조 15/10/8/6/3pt",
                auto_fixed=True,
                message=f"본문 간격 빈줄 정규화 (중복 제거 {collapsed_dups}건, 규격 맞춤/삽입 {adjusted_or_inserted}건)",
            )
        )
    return out


def normalize_document(
    doc: DocumentModel,
    *,
    dept_name: str = "부서명",
    preset_id: str = "public_report_standard",
    custom_rules: dict[str, dict] | None = None,
    custom_profile: dict | TemplateProfile | None = None,
    body_line_spacing: int | None = None,
    table_line_spacing: int | None = None,
    use_fixed_space: bool = True,
    font_compat_mode: str = "legacy_mixed_hft",
    normalize_spacers: bool = False,
    auto_fit_two_lines: bool = False,
    convert_eumseumche: bool = True,
    accepted_suggestions: Iterable[str] = (),
) -> NormalizeReport:
    """Audit and normalize an HWP/HWPX DocumentModel against locked template rules."""
    profile = resolve_profile(
        preset_id=preset_id,
        custom_rules=custom_rules,
        use_fixed_space=use_fixed_space,
        custom_profile=custom_profile,
    )
    if body_line_spacing is not None and 80 <= int(body_line_spacing) <= 300:
        profile.body_line_spacing = int(body_line_spacing)
    if table_line_spacing is not None and 80 <= int(table_line_spacing) <= 300:
        profile.table_line_spacing = int(table_line_spacing)

    pg_target = profile.page_layout or {}
    target_w = int(pg_target.get("width", 59528))
    target_h = int(pg_target.get("height", 84188))
    target_land = str(pg_target.get("landscape", "WIDELY"))
    target_left = int(pg_target.get("left", 5669))
    target_right = int(pg_target.get("right", 5669))
    target_cw = int(pg_target.get("content_width", max(10000, target_w - target_left - target_right)))
    target_full_tbl_w = max(10000, target_cw - 287)
    target_min_tbl_w = int(target_cw * 0.85)
    target_body_ls = int(profile.body_line_spacing)
    target_tbl_ls = int(profile.table_line_spacing)

    norm_doc = copy.deepcopy(doc)
    issues: list[IssueItem] = []
    sug_set = set(accepted_suggestions or ())
    sug_seq = [0]
    fonts_after_set: set[str] = set()

    _audit_font_diagnostics(norm_doc, font_compat_mode=font_compat_mode, issues=issues)

    page_layout = (norm_doc.metadata or {}).get("page_layout") or {}
    if page_layout:
        p_w = int(page_layout.get("width", target_w))
        p_h = int(page_layout.get("height", target_h))
        p_land = str(page_layout.get("landscape", target_land))
        p_left = int(page_layout.get("left", target_left))
        p_right = int(page_layout.get("right", target_right))
        p_cw = int(page_layout.get("content_width", target_cw))
        if (
            abs(p_cw - target_cw) > 300
            or abs(p_left - target_left) > 300
            or abs(p_right - target_right) > 300
            or abs(p_w - target_w) > 300
            or abs(p_h - target_h) > 300
            or (p_w > p_h) != (target_w > target_h)
        ):
            issues.append(
                IssueItem(
                    id=f"fix-pg-{len(issues) + 1}",
                    category="page_layout",
                    severity="fixed",
                    location="Contents/section0.xml/pagePr",
                    before_text=f"{p_land} {p_w}x{p_h}, 좌우여백 {p_left}/{p_right} (폭 {p_cw})",
                    after_text=f"{target_land} {target_w}x{target_h}, 좌우여백 {target_left}/{target_right} (폭 {target_cw})",
                    before_style=f"본문폭 {p_cw} HWPUNIT",
                    after_style=f"잠금 본문폭 {target_cw} HWPUNIT",
                    auto_fixed=True,
                    message=f"용지 방향·여백·본문 폭 잠금 양식 맞춤 ({p_cw} → {target_cw} HWPUNIT)",
                )
            )

    for block in norm_doc.blocks:
        if block.kind == "paragraph" and block.paragraph is not None:
            p = block.paragraph
            role, new_runs, align = _classify_and_build_runs(
                p,
                profile,
                is_table_cell=False,
                accepted_suggestions=sug_set,
                suggestion_seq=sug_seq,
                issues=issues,
                auto_fit_two_lines=auto_fit_two_lines,
                convert_eumseumche=convert_eumseumche,
                content_width_hwp=target_cw,
            )
            p.role = role
            p.runs = new_runs
            p.align = align
            if role not in ("divider", "spacer", "cover_title") and p.line_spacing != target_body_ls:
                orig_ls = p.line_spacing
                p.line_spacing = target_body_ls
                issues.append(
                    IssueItem(
                        id=f"fix-ls-{len(issues) + 1}",
                        category="line_spacing",
                        severity="fixed",
                        location=p.location,
                        before_text=p.text[:60],
                        after_text=p.text[:60],
                        before_style=f"줄간격 {orig_ls}%",
                        after_style=f"줄간격 {target_body_ls}%",
                        auto_fixed=True,
                        message=f"본문 줄간격 통일 ({orig_ls}% → {target_body_ls}%)",
                    )
                )
            for rn in new_runs:
                if rn.text.strip():
                    fonts_after_set.add(rn.style.font)
        elif block.kind == "table" and block.table is not None:
            tbl = block.table
            _normalize_semantic_table_preset(tbl, issues)
            total_w = sum(tbl.col_widths_hwp) if tbl.col_widths_hwp else 0
            if total_w > target_cw or (0 < total_w < target_min_tbl_w and (tbl.cols == 1 or tbl.cols >= 3)):
                issues.append(
                    IssueItem(
                        id=f"fix-tw-{len(issues) + 1}",
                        category="table_width",
                        severity="fixed",
                        location=tbl.location,
                        before_text=f"표 전체 너비 {total_w} HWPUNIT",
                        after_text=f"합본 기준 본문폭({target_full_tbl_w} HWPUNIT) 자동 맞춤",
                        before_style=f"표 폭 {total_w}",
                        after_style=f"표 폭 {target_full_tbl_w}",
                        auto_fixed=True,
                        message=f"표 너비 기준 폭 맞춤 ({total_w} → {target_full_tbl_w} HWPUNIT)",
                    )
                )
            for r in range(tbl.rows):
                if tbl.is_divider_row(r):
                    continue
                for cell in tbl.row_cells(r):
                    if cell.is_divider_cell:
                        continue
                    for p in cell.paragraphs:
                        role, new_runs, align = _classify_and_build_runs(
                            p,
                            profile,
                            is_table_cell=True,
                            is_header_cell=(cell.row == 0 or cell.is_header),
                            table_cols=tbl.cols,
                            table_style_preset=tbl.style_preset,
                            cell_border_preset=cell.border_preset,
                            cell_col=cell.col,
                            accepted_suggestions=sug_set,
                            suggestion_seq=sug_seq,
                            issues=issues,
                            convert_eumseumche=convert_eumseumche,
                            content_width_hwp=target_cw,
                        )
                        p.role = role
                        p.runs = new_runs
                        p.align = align
                        if role not in ("divider", "spacer", "cover_title") and p.line_spacing != target_tbl_ls:
                            orig_ls = p.line_spacing
                            p.line_spacing = target_tbl_ls
                            issues.append(
                                IssueItem(
                                    id=f"fix-ls-{len(issues) + 1}",
                                    category="line_spacing",
                                    severity="fixed",
                                    location=p.location,
                                    before_text=p.text[:60],
                                    after_text=p.text[:60],
                                    before_style=f"표 줄간격 {orig_ls}%",
                                    after_style=f"표 줄간격 {target_tbl_ls}%",
                                    auto_fixed=True,
                                    message=f"표 셀 줄간격 통일 ({orig_ls}% → {target_tbl_ls}%)",
                                )
                            )
                        for rn in new_runs:
                            if rn.text.strip():
                                fonts_after_set.add(rn.style.font)
            _check_headcount_table(tbl, issues)

    if normalize_spacers:
        norm_doc.blocks = _normalize_body_spacers(norm_doc.blocks, issues)

    norm_doc.fonts_used = sorted(fonts_after_set)
    norm_doc.metadata["font_compat_mode"] = font_compat_mode
    norm_doc.metadata["normalize_spacers"] = bool(normalize_spacers)
    norm_doc.metadata["auto_fit_two_lines"] = bool(auto_fit_two_lines)
    norm_doc.metadata["convert_eumseumche"] = bool(convert_eumseumche)
    norm_doc.metadata["locked_profile"] = profile.to_dict()
    auto_fixed_count = sum(1 for i in issues if i.auto_fixed)
    warning_count = sum(1 for i in issues if not i.auto_fixed)
    counts: dict[str, int] = {}
    for it in issues:
        counts[it.category] = counts.get(it.category, 0) + 1

    if warning_count > 0:
        status = "WARN"
    elif auto_fixed_count > 0:
        status = "FIXED"
    else:
        status = "PASS"

    return NormalizeReport(
        dept_name=dept_name,
        filename=doc.filename,
        source_format=doc.source_format,
        preset_id=profile.preset_id,
        status=status,
        auto_fixed_count=auto_fixed_count,
        warning_count=warning_count,
        counts_by_category=counts,
        fonts_before=list(doc.fonts_used),
        fonts_after=list(norm_doc.fonts_used),
        issues=issues,
        normalized_doc=norm_doc,
    )

"""Korean HWP/HWPX typography, hanging-indent, spacer, and lineseg math."""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

BODY_WIDTH = 48188
LINE_FIRST_FLAGS = "393216"
LINE_NEXT_FLAGS = "1441792"
MAX_SENTENCE_LINES = 2

# Exact Shift+Tab verified hanging indents (left_hwp, intent_hwp)
LEVEL_INDENT: dict[str, tuple[int, int]] = {
    "box": (0, -2100),
    "circle_bracket": (0, -3040),
    "circle": (0, -3040),
    "dash": (0, -3810),
    "note": (0, -4660),
    "callout": (0, -4660),
    "body": (0, 0),
    "table_title": (0, 0),
    "table_unit": (0, 0),
    "cover_title": (0, 0),
}

# Standard spacer blank paragraph sizes (pt)
SPACER_PT: dict[str, int] = {
    "box": 10,
    "circle_bracket": 8,
    "circle": 8,
    "dash": 6,
    "note": 3,
    "callout": 3,
    "table": 10,
}

# Calibrated glyph advance widths from md2hwpx.py (564 real Hancom-saved paragraphs)
METRICS: dict[str, dict] = {
    "휴먼명조": {
        "hangul": 1.085,
        "space": 0.25,
        "latin": 1.0,
        "fixed_space": 0.54,
        "ascii": [
            0.5, 0.203, 0.5, 0.656, 0.504, 0.75, 0.77, 0.289, 0.312, 0.312, 0.5, 0.5, 0.27, 0.5, 0.27, 0.312,
            0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.27, 0.27, 0.5, 0.5, 0.5, 0.43, 0.777, 0.66,
            0.602, 0.641, 0.68, 0.625, 0.582, 0.703, 0.68, 0.258, 0.395, 0.645, 0.578, 0.781, 0.691, 0.715,
            0.574, 0.688, 0.652, 0.496, 0.625, 0.676, 0.664, 0.934, 0.711, 0.672, 0.598, 0.32, 0.312, 0.32,
            0.363, 0.5, 0.324, 0.508, 0.543, 0.484, 0.508, 0.523, 0.391, 0.516, 0.555, 0.25, 0.266, 0.523, 0.25,
            0.797, 0.551, 0.512, 0.539, 0.539, 0.402, 0.41, 0.34, 0.539, 0.539, 0.723, 0.488, 0.512, 0.453,
            0.293, 0.203, 0.293, 0.5,
        ],
        "sym": {},
    },
    "맑은 고딕": {
        "hangul": 1.0,
        "space": 0.5,
        "latin": 1.0,
        "fixed_space": 0.5,
        "ascii": [
            0.352, 0.289, 0.395, 0.606, 0.551, 0.836, 0.818, 0.232, 0.305, 0.305, 0.425, 0.701, 0.219, 0.41,
            0.219, 0.396, 0.551, 0.551, 0.551, 0.551, 0.551, 0.551, 0.551, 0.551, 0.551, 0.551, 0.219, 0.219,
            0.701, 0.701, 0.701, 0.471, 0.96, 0.646, 0.59, 0.631, 0.713, 0.527, 0.492, 0.707, 0.729, 0.281,
            0.371, 0.601, 0.48, 0.92, 0.758, 0.756, 0.576, 0.756, 0.619, 0.547, 0.549, 0.709, 0.642, 0.979,
            0.604, 0.555, 0.587, 0.305, 0.396, 0.305, 0.701, 0.427, 0.33, 0.521, 0.603, 0.464, 0.604, 0.533,
            0.338, 0.601, 0.579, 0.251, 0.253, 0.506, 0.251, 0.888, 0.579, 0.593, 0.603, 0.604, 0.356, 0.443,
            0.347, 0.579, 0.491, 0.745, 0.471, 0.497, 0.453, 0.305, 0.396, 0.305, 0.701,
        ],
        "sym": {"□": 0.988, "◦": 1.0, "※": 0.988, "▪": 0.85},
    },
    "default": {"hangul": 1.0, "space": 0.5, "latin": 1.0, "fixed_space": 0.5, "ascii": None, "sym": {}},
}


def advance_hwp(
    ch: str,
    face: str,
    size_hwp: int,
    *,
    ratio_pct: int = 100,
    spacing_pct: int = 0,
) -> int:
    m = METRICS.get(face) or METRICS["default"]
    o = ord(ch)
    if ch == " ":
        em = m["space"]
    elif ch == "\u2007":
        em = m["fixed_space"]
    elif 32 < o < 127:
        em = (m["ascii"][o - 32] if m["ascii"] else 0.5) * m["latin"]
    elif o < 128:
        em = 0.5 * m["latin"]
    elif 0xAC00 <= o <= 0xD7A3 or 0x3131 <= o <= 0x318E:
        em = m["hangul"]
    else:
        em = m["sym"].get(ch, 1.0) * m["hangul"]
    adj_em = em * (ratio_pct / 100.0) + (spacing_pct / 100.0)
    return max(10, math.floor(adj_em * size_hwp + 0.5))


def _u16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def compute_line_metrics(
    char_specs: list[tuple[str, str, int, int, int]],
    *,
    width_hwp: int = BODY_WIDTH,
    left_hwp: int = 0,
    intent_hwp: int = 0,
) -> dict:
    """Compute line starts, fill ratios, and overflow diagnostics using Hancom KEEP_WORD rules.

    char_specs: list of (ch, face, size_hwp, ratio_pct, spacing_pct).
    """
    first_w = max(2000, width_hwp - max(0, left_hwp))
    cont_w = max(2000, first_w - max(-intent_hwp, 0))
    if not char_specs:
        return {
            "starts": [0],
            "line_count": 1,
            "line_used_widths": [0],
            "line_avail_widths": [first_w],
            "line_fill_ratios": [0.0],
            "second_line_fill": 0.0,
            "last_line_text": "",
            "last_line_chars": 0,
            "boundary_risk": False,
            "overflow_3line_minor": False,
            "overflow_severe": False,
            "orphan_2line_tail": False,
        }

    starts = [0]
    line_used_widths: list[int] = []
    line_avail_widths: list[int] = [first_w]
    used = 0
    ink_used = 0
    avail = first_w
    pos = 0

    def _new_line(start_pos: int, prev_used: int) -> None:
        nonlocal used, ink_used, avail
        line_used_widths.append(prev_used)
        starts.append(start_pos)
        line_avail_widths.append(cont_w)
        used = 0
        ink_used = 0
        avail = cont_w

    # Split char_specs by '\n' segments first
    segments: list[list[tuple[str, str, int, int, int]]] = [[]]
    for item in char_specs:
        if item[0] == "\n":
            segments.append([])
        else:
            segments[-1].append(item)

    for seg_idx, seg in enumerate(segments):
        if seg_idx > 0:
            pos += 1  # account for '\n'
            _new_line(pos, ink_used)
        i = 0
        n = len(seg)
        while i < n:
            if seg[i][0] == " ":
                sp_w = 0
                sp_u16 = 0
                while i < n and seg[i][0] == " ":
                    c, face, sh, rat, sp = seg[i]
                    sp_w += advance_hwp(c, face, sh, ratio_pct=rat, spacing_pct=sp)
                    sp_u16 += 1
                    i += 1
                used += sp_w
                pos += sp_u16
                continue

            word_items: list[tuple[str, int, int]] = []
            ww = 0
            while i < n and seg[i][0] != " ":
                c, face, sh, rat, sp = seg[i]
                cw = advance_hwp(c, face, sh, ratio_pct=rat, spacing_pct=sp)
                word_items.append((c, cw, _u16_len(c)))
                ww += cw
                i += 1

            if used and used + ww > avail:
                _new_line(pos, ink_used)

            if ww > avail:
                for c, cw, ulen in word_items:
                    if used and used + cw > avail:
                        _new_line(pos, ink_used)
                    used += cw
                    ink_used = used
                    pos += ulen
            else:
                used += ww
                ink_used = used
                pos += sum(it[2] for it in word_items)

    line_used_widths.append(ink_used)
    fill_ratios = [round(u / max(1, a), 4) for u, a in zip(line_used_widths, line_avail_widths)]
    full_text = "".join(item[0] for item in char_specs)
    u16 = full_text.encode("utf-16-le")
    last_line_text = u16[starts[-1] * 2 :].decode("utf-16-le", errors="ignore").strip()
    last_line_chars = len(last_line_text)
    line_count = len(starts)
    second_line_fill = fill_ratios[1] if line_count >= 2 else 0.0

    boundary_risk = line_count == 2 and second_line_fill >= 0.93
    overflow_3line_minor = line_count == 3 and 1 <= last_line_chars <= 4
    overflow_severe = line_count >= 3 and not overflow_3line_minor
    orphan_2line_tail = line_count == 2 and 1 <= last_line_chars <= 4 and len(full_text) >= 15

    return {
        "starts": starts,
        "line_count": line_count,
        "line_used_widths": line_used_widths,
        "line_avail_widths": line_avail_widths,
        "line_fill_ratios": fill_ratios,
        "second_line_fill": second_line_fill,
        "last_line_text": last_line_text,
        "last_line_chars": last_line_chars,
        "boundary_risk": boundary_risk,
        "overflow_3line_minor": overflow_3line_minor,
        "overflow_severe": overflow_severe,
        "orphan_2line_tail": orphan_2line_tail,
    }


def _runs_to_char_specs(runs: Iterable[Any], *, spacing_override: int | None = None) -> list[tuple[str, str, int, int, int]]:
    specs: list[tuple[str, str, int, int, int]] = []
    for r in runs:
        txt = getattr(r, "text", "") or ""
        st = getattr(r, "style", None)
        face = getattr(st, "font", "휴먼명조") if st is not None else "휴먼명조"
        size_pt = float(getattr(st, "size_pt", 15.0) if st is not None else 15.0)
        ratio = int(getattr(st, "ratio", 100) if st is not None else 100)
        sp = int(spacing_override) if spacing_override is not None else int(getattr(st, "spacing", 0) if st is not None else 0)
        size_hwp = max(100, int(round(size_pt * 100)))
        for ch in txt:
            specs.append((ch, face, size_hwp, ratio, sp))
    return specs


def measure_runs_layout(
    runs: Iterable[Any],
    role: str,
    *,
    width_hwp: int = BODY_WIDTH,
    spacing_override: int | None = None,
) -> dict:
    """Measure multi-run line layout metrics using role-specific hanging indent."""
    left_hwp, intent_hwp = LEVEL_INDENT.get(role, (0, 0))
    specs = _runs_to_char_specs(runs, spacing_override=spacing_override)
    return compute_line_metrics(specs, width_hwp=width_hwp, left_hwp=left_hwp, intent_hwp=intent_hwp)


def find_two_line_fit_spacing(
    runs: Iterable[Any],
    role: str,
    *,
    min_spacing: int = -5,
    target_fill: float = 0.91,
    width_hwp: int = BODY_WIDTH,
) -> dict | None:
    """Find minimal negative letter spacing (-1..-5) to fix 3-line minor overflow or 2-line 93%+ boundary risk."""
    if role not in ("circle_bracket", "circle", "dash"):
        return None
    runs_list = list(runs)
    base = measure_runs_layout(runs_list, role, width_hwp=width_hwp)

    if base["overflow_3line_minor"]:
        best_safe_93: dict | None = None
        best_fallback: dict | None = None
        for sp in range(-1, min_spacing - 1, -1):
            m = measure_runs_layout(runs_list, role, width_hwp=width_hwp, spacing_override=sp)
            if m["line_count"] <= 2:
                cand = {"reason": "overflow_3line_minor", "before": base, "after": m, "spacing": sp}
                if m["second_line_fill"] <= target_fill:
                    return cand
                if m["second_line_fill"] < 0.93 and best_safe_93 is None:
                    best_safe_93 = cand
                if best_fallback is None:
                    best_fallback = cand
        return best_safe_93 or best_fallback

    if base["boundary_risk"]:
        best_below_93: dict | None = None
        low_bound = max(min_spacing, -3)
        for sp in range(-1, low_bound - 1, -1):
            m = measure_runs_layout(runs_list, role, width_hwp=width_hwp, spacing_override=sp)
            if m["line_count"] <= 2:
                cand = {"reason": "boundary_risk", "before": base, "after": m, "spacing": sp}
                if m["second_line_fill"] <= target_fill:
                    return cand
                if m["second_line_fill"] < 0.93:
                    best_below_93 = cand
        return best_below_93

    return None


def compute_line_starts(
    text: str,
    face: str,
    size_hwp: int,
    width_hwp: int = BODY_WIDTH,
    intent_hwp: int = 0,
    *,
    ratio_pct: int = 100,
    spacing_pct: int = 0,
) -> list[int]:
    """Compute UTF-16 character start offsets per wrapped line using Hancom KEEP_WORD rules."""
    specs = [(ch, face, size_hwp, ratio_pct, spacing_pct) for ch in text]
    return compute_line_metrics(specs, width_hwp=width_hwp, left_hwp=0, intent_hwp=intent_hwp)["starts"]


def build_linesegarray_xml(
    text: str,
    *,
    face: str = "휴먼명조",
    size_pt: float = 15.0,
    left_hwp: int = 0,
    intent_hwp: int = 0,
    line_spacing_pct: int = 160,
    width_hwp: int = BODY_WIDTH,
    ratio_pct: int = 100,
    spacing_pct: int = 0,
) -> str:
    """Build valid <hp:linesegarray> with calibrated first/next flags (393216 / 1441792)."""
    size_hwp = max(100, int(round(size_pt * 100)))
    baseline = size_hwp * 85 // 100
    spacing_hwp = max(0, size_hwp * max(0, line_spacing_pct - 100) // 100)
    step = size_hwp + spacing_hwp
    horz_size = max(2000, width_hwp - max(0, left_hwp))
    starts = compute_line_starts(
        text,
        face,
        size_hwp,
        width_hwp=horz_size,
        intent_hwp=intent_hwp,
        ratio_pct=ratio_pct,
        spacing_pct=spacing_pct,
    )

    segs: list[str] = []
    for i, textpos in enumerate(starts):
        flags = LINE_FIRST_FLAGS if i == 0 else LINE_NEXT_FLAGS
        segs.append(
            f'<hp:lineseg textpos="{textpos}" vertpos="{i * step}" vertsize="{size_hwp}" '
            f'textheight="{size_hwp}" baseline="{baseline}" spacing="{spacing_hwp}" '
            f'horzpos="{max(0, left_hwp)}" horzsize="{horz_size}" flags="{flags}"/>'
        )
    return f'<hp:linesegarray>{"".join(segs)}</hp:linesegarray>'


def inspect_line_layout_warnings(
    text: str,
    role: str,
    *,
    face: str = "휴먼명조",
    size_pt: float = 15.0,
    runs: Iterable[Any] | None = None,
    width_hwp: int = BODY_WIDTH,
) -> list[str]:
    """Check 2-line sentence guideline, 93%+ boundary risk, 3-line minor overflow, and orphan tails."""
    if role not in ("circle_bracket", "circle", "dash") or not text.strip():
        return []
    left, intent = LEVEL_INDENT.get(role, (0, 0))
    if runs is not None:
        m = measure_runs_layout(runs, role, width_hwp=width_hwp)
    else:
        size_hwp = max(100, int(round(size_pt * 100)))
        specs = [(ch, face, size_hwp, 100, 0) for ch in text]
        m = compute_line_metrics(specs, width_hwp=width_hwp, left_hwp=left, intent_hwp=intent)

    warnings: list[str] = []
    tail = m["last_line_text"]
    if m["overflow_3line_minor"]:
        warnings.append(
            f"3줄 미세 넘침 (마지막 줄 '{tail}' {m['last_line_chars']}자) — 자간 미세조정(-1~-5)으로 2줄 맞춤 권장"
        )
    elif m["overflow_severe"]:
        warnings.append(f"문장 길이 권고 초과: 예상 {m['line_count']}줄 (개조식 2줄 이내 권장)")
    elif m["boundary_risk"]:
        pct = int(round(m["second_line_fill"] * 100))
        warnings.append(f"2줄 경계 위험 (2째 줄 {pct}% 채움) — 구버전 휴먼명조/타 PC 복붙 시 3줄 넘침 주의")

    if m["orphan_2line_tail"]:
        warnings.append(f"마지막 줄 외톨이 단어('{tail}') 발생 — 자간/문구 다듬기 권장")
    return warnings


def spacer_pt_for_next_block(next_role: str, *, is_table: bool = False) -> int | None:
    if is_table:
        return SPACER_PT["table"]
    return SPACER_PT.get(next_role)

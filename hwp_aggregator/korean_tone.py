"""Deterministic offline Korean narrative/polite -> 음슴체 (~함/~임/~됨/~음) converter."""
from __future__ import annotations

import re

# Longest-match exact & irregular endings checked before general Hangul syllable rules.
_EXACT_SUFFIX_RULES: tuple[tuple[str, str], ...] = (
    # Multi-word progressive honorific
    ("하고 계십니다", "하고 있음"),
    ("하고 계세요", "하고 있음"),
    # ㅂ-irregular adjectives (합니다/해라/해요)
    ("까다롭습니다", "까다로움"),
    ("자유롭습니다", "자유로움"),
    ("순조롭습니다", "순조로움"),
    ("어렵습니다", "어려움"),
    ("아쉽습니다", "아쉬움"),
    ("가깝습니다", "가까움"),
    ("무겁습니다", "무거움"),
    ("가볍습니다", "가벼움"),
    ("새롭습니다", "새로움"),
    ("반갑습니다", "반가움"),
    ("고맙습니다", "고마움"),
    ("어둡습니다", "어두움"),
    ("두렵습니다", "두려움"),
    ("쉽습니다", "쉬움"),
    ("까다로워요", "까다로움"),
    ("자유로워요", "자유로움"),
    ("순조로워요", "순조로움"),
    ("어려워요", "어려움"),
    ("아쉬워요", "아쉬움"),
    ("가까워요", "가까움"),
    ("무거워요", "무거움"),
    ("가벼워요", "가벼움"),
    ("새로워요", "새로움"),
    ("반가워요", "반가움"),
    ("고마워요", "고마움"),
    ("어두워요", "어두움"),
    ("두려워요", "두려움"),
    ("쉬워요", "쉬움"),
    ("까다롭다", "까다로움"),
    ("자유롭다", "자유로움"),
    ("순조롭다", "순조로움"),
    ("어렵다", "어려움"),
    ("아쉽다", "아쉬움"),
    ("가깝다", "가까움"),
    ("무겁다", "무거움"),
    ("가볍다", "가벼움"),
    ("새롭다", "새로움"),
    ("반갑다", "반가움"),
    ("고맙다", "고마움"),
    ("어둡다", "어두움"),
    ("두렵다", "두려움"),
    ("쉽다", "쉬움"),
    # ㄹ-stem irregulars
    ("줄어듭니다", "줄어듦"),
    ("줄어든다", "줄어듦"),
    ("줄어들어요", "줄어듦"),
    ("만듭니다", "만듦"),
    ("만든다", "만듦"),
    ("만들어요", "만듦"),
    ("힘듭니다", "힘듦"),
    ("힘든다", "힘듦"),
    ("힘들어요", "힘듦"),
    ("이끕니다", "이끎"),
    ("이끈다", "이끎"),
    ("이끌어요", "이끎"),
    ("베풉니다", "베풂"),
    ("베푼다", "베풂"),
    ("베풀어요", "베풂"),
    ("압니다", "앎"),
    # ㄷ/ㅅ-irregulars
    ("듣습니다", "들음"),
    ("묻습니다", "물음"),
    ("걷습니다", "걸음"),
    ("낫습니다", "나음"),
    ("잇습니다", "이음"),
    ("짓습니다", "지음"),
    # Common tense & honorific endings
    ("하겠습니다", "하겠음"),
    ("하겠어요", "하겠음"),
    ("하겠다", "하겠음"),
    ("할게요", "하겠음"),
    ("할께요", "하겠음"),
    ("하였습니다", "하였음"),
    ("하였어요", "하였음"),
    ("하였다", "하였음"),
    ("했습니다", "했음"),
    ("했어요", "했음"),
    ("했다", "했음"),
    ("되었습니다", "되었음"),
    ("되었어요", "되었음"),
    ("되었다", "되었음"),
    ("됐습니다", "됐음"),
    ("됐어요", "됐음"),
    ("됐다", "됐음"),
    ("이었습니다", "이었음"),
    ("이었어요", "이었음"),
    ("이었다", "이었음"),
    ("였습니다", "였음"),
    ("였어요", "였음"),
    ("였다", "였음"),
    ("있었습니다", "있었음"),
    ("있었어요", "있었음"),
    ("있었다", "있었음"),
    ("없었습니다", "없었음"),
    ("없었어요", "없었음"),
    ("없었다", "없었음"),
    ("이루어집니다", "이루어짐"),
    ("이루어져요", "이루어짐"),
    ("이루어진다", "이루어짐"),
    ("이뤄집니다", "이뤄짐"),
    ("이뤄져요", "이뤄짐"),
    ("이뤄진다", "이뤄짐"),
    ("높아집니다", "높아짐"),
    ("높아져요", "높아짐"),
    ("높아진다", "높아짐"),
    ("커집니다", "커짐"),
    ("커져요", "커짐"),
    ("커진다", "커짐"),
    ("나타납니다", "나타남"),
    ("나타나요", "나타남"),
    ("나타난다", "나타남"),
    ("늘어납니다", "늘어남"),
    ("늘어나요", "늘어남"),
    ("늘어난다", "늘어남"),
    ("보입니다", "보임"),
    ("보여요", "보임"),
    ("보인다", "보임"),
    ("있습니다", "있음"),
    ("있어요", "있음"),
    ("있다", "있음"),
    ("없습니다", "없음"),
    ("없어요", "없음"),
    ("없다", "없음"),
    ("아닙니다", "아님"),
    ("아니에요", "아님"),
    ("아니다", "아님"),
    ("바랍니다", "바람"),
    ("바라요", "바람"),
    ("바란다", "바람"),
    ("않습니다", "않음"),
    ("않아요", "않음"),
    ("않는다", "않음"),
    ("않다", "않음"),
    ("높습니다", "높음"),
    ("높아요", "높음"),
    ("높다", "높음"),
    ("많습니다", "많음"),
    ("많아요", "많음"),
    ("많다", "많음"),
    ("적습니다", "적음"),
    ("적어요", "적음"),
    ("적다", "적음"),
    ("같습니다", "같음"),
    ("같아요", "같음"),
    ("같다", "같음"),
    ("좋습니다", "좋음"),
    ("좋아요", "좋음"),
    ("좋다", "좋음"),
    ("큽니다", "큼"),
    ("커요", "큼"),
    ("크다", "큼"),
    ("작습니다", "작음"),
    ("작아요", "작음"),
    ("작다", "작음"),
    ("됩니다", "됨"),
    ("되어요", "됨"),
    ("돼요", "됨"),
    ("된다", "됨"),
    ("되다", "됨"),
    ("합니다", "함"),
    ("해요", "함"),
    ("한다", "함"),
    ("하다", "함"),
    ("입니다", "임"),
    ("이에요", "임"),
    ("예요", "임"),
    ("이다", "임"),
)

_TENSE_DA_RE = re.compile(r"^(.+?[았었였했됐졌겠])다$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[가-힣]{2})([.!])\s+")
_TRAIL_PUNCT_RE = re.compile(r"([.!\s]+)$")


def _jong_index(ch: str) -> int:
    code = ord(ch)
    if 0xAC00 <= code <= 0xD7A3:
        return (code - 0xAC00) % 28
    return -1


def _rewrite_sentence_clause(clause: str, *, strip_final_punct: bool) -> tuple[str, tuple[str, str] | None]:
    """Convert one clause's ending predicate to 음슴체 if present."""
    if not clause.strip():
        return clause, None

    trailing_punct = ""
    core = clause
    m_trail = _TRAIL_PUNCT_RE.search(clause)
    if m_trail:
        trailing_punct = m_trail.group(1)
        core = clause[: m_trail.start()]

    # Standalone '듭니다'/'든다' guard (only at token boundary)
    for exact, repl in (("듭니다", "듦"), ("든다", "듦")):
        if core == exact or (core.endswith(exact) and len(core) > len(exact) and core[-len(exact) - 1].isspace()):
            new_core = core[: -len(exact)] + repl
            out = new_core if strip_final_punct else (new_core + ("" if trailing_punct in (".", "!") else trailing_punct))
            return out, (exact, repl)

    # 1. Exact & irregular table (ordered longest-first where needed)
    for suffix, repl in _EXACT_SUFFIX_RULES:
        if core.endswith(suffix):
            new_core = core[: -len(suffix)] + repl
            out = new_core if strip_final_punct else new_core
            return out, (suffix, repl)

    # 2. General <X>습니다 where jongseong(X) != 0 -> <X>음
    if len(core) >= 4 and core.endswith("습니다"):
        stem_last = core[-4]
        if _jong_index(stem_last) > 0:
            old_tok = stem_last + "습니다"
            new_tok = stem_last + "음"
            new_core = core[:-3] + "음"
            return new_core, (old_tok, new_tok)

    # 3. General <S>니다 where jongseong(S) == 17 ('ㅂ') -> chr(ord(S) - 1) ('ㅁ')
    if len(core) >= 3 and core.endswith("니다"):
        stem_last = core[-3]
        if _jong_index(stem_last) == 17:
            old_tok = stem_last + "니다"
            new_last = chr(ord(stem_last) - 1)
            new_core = core[:-3] + new_last
            return new_core, (old_tok, new_last)

    # 4. General <X>(았|었|였|했|됐|졌|겠)다 -> <X><tense>음
    m_td = _TENSE_DA_RE.match(core)
    if m_td:
        old_tok = core[-2:]
        new_tok = core[-2] + "음"
        new_core = core[:-1] + "음"
        return new_core, (old_tok, new_tok)

    # 5. General <S>진다 (passive/inchoative해라체) -> <S>짐
    if len(core) >= 3 and core.endswith("진다") and 0xAC00 <= ord(core[-3]) <= 0xD7A3:
        old_tok = core[-2:]
        new_core = core[:-2] + "짐"
        return new_core, (old_tok, "짐")

    return clause, None


def convert_to_eumseumche(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Deterministically convert narrative/polite Korean endings in text to 음슴체 (~함/~임/~됨/~음)."""
    if not text or not text.strip():
        return text, []

    all_changes: list[tuple[str, str]] = []
    out_lines: list[str] = []

    for line in text.split("\n"):
        if not line.strip():
            out_lines.append(line)
            continue

        # Preserve leading indentation / bullet prefix if present by working on parts split by internal sentence breaks
        parts = _SENTENCE_SPLIT_RE.split(line)
        # parts alternates: [clause_0, punct_0, clause_1, punct_1, ..., clause_last]
        if len(parts) == 1:
            rewritten, chg = _rewrite_sentence_clause(parts[0], strip_final_punct=True)
            if chg is not None:
                all_changes.append(chg)
            out_lines.append(rewritten)
            continue

        rebuilt: list[str] = []
        num_clauses = (len(parts) + 1) // 2
        for ci in range(num_clauses):
            clause = parts[ci * 2]
            is_last = ci == num_clauses - 1
            rewritten, chg = _rewrite_sentence_clause(clause, strip_final_punct=is_last)
            if chg is not None:
                all_changes.append(chg)
            rebuilt.append(rewritten)
            if not is_last:
                punct = parts[ci * 2 + 1]
                rebuilt.append(f"{punct} ")
        out_lines.append("".join(rebuilt))

    return "\n".join(out_lines), all_changes


def has_non_eumseumche_ending(text: str) -> bool:
    """Return True if any line or sentence still ends with an unconverted narrative/polite Korean ending."""
    if not text or not text.strip():
        return False
    for line in text.split("\n"):
        if not line.strip():
            continue
        parts = _SENTENCE_SPLIT_RE.split(line)
        for ci in range((len(parts) + 1) // 2):
            _, chg = _rewrite_sentence_clause(parts[ci * 2], strip_final_punct=True)
            if chg is not None:
                return True
    return False

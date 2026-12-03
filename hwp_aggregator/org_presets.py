"""Generic institutional division presets & hierarchical department sorting."""
from __future__ import annotations

import re
from typing import TypeVar

T = TypeVar("T")

ORG_DIVISIONS: dict[str, dict] = {
    "planning_hq": {
        "division_id": "planning_hq",
        "label": "기획경영본부 (예시 직제)",
        "short_label": "기획경영본부",
        "default_preset_id": "public_report_planning",
        "departments": [
            "기획조정실",
            "경영지원실",
            "재무관리실",
            "홍보소통실",
            "데이터전략실",
            "정보보안실",
        ],
    },
    "business_hq": {
        "division_id": "business_hq",
        "label": "사업운영본부 (예시 직제)",
        "short_label": "사업운영본부",
        "default_preset_id": "public_report_standard",
        "departments": [
            "사업총괄처",
            "전략사업처",
            "현장지원처",
            "성과관리처",
        ],
    },
    "innovation_hq": {
        "division_id": "innovation_hq",
        "label": "디지털혁신본부 (예시 직제)",
        "short_label": "디지털혁신본부",
        "default_preset_id": "public_report_standard",
        "departments": [
            "디지털전략실",
            "플랫폼운영실",
            "AI전환실",
            "품질관리실",
        ],
    },
}

_NORM_RE = re.compile(r"[\s·•._\-\(\)\[\]]+")


def _norm_key(text: str) -> str:
    return _NORM_RE.sub("", str(text or "")).lower()


def get_org_presets() -> list[dict]:
    return [dict(v) for v in ORG_DIVISIONS.values()]


def match_dept_rank(dept_name: str, filename: str, division_id: str) -> tuple[int | None, str | None]:
    div = ORG_DIVISIONS.get(division_id)
    if not div:
        return None, None
    depts: list[str] = div["departments"]
    n_dept = _norm_key(dept_name)
    n_file = _norm_key(filename)
    for idx, official in enumerate(depts):
        n_off = _norm_key(official)
        if n_off and (n_off in n_dept or n_dept == n_off or n_off in n_file):
            return idx, official
    return None, None


def sort_items_by_org_order(
    items: list[T],
    division_id: str,
    *,
    get_dept_name=lambda x: x.get("dept_name", ""),
    get_filename=lambda x: x.get("name", ""),
    set_canonical_name=None,
) -> dict:
    """Sort uploaded department items in configured org order and detect missing departments."""
    div = ORG_DIVISIONS.get(division_id)
    if not div:
        return {
            "division_id": division_id,
            "division_label": "",
            "sorted_items": list(items),
            "missing_departments": [],
            "unmatched_departments": [],
            "submitted_count": len(items),
            "expected_count": len(items),
        }

    official_depts: list[str] = div["departments"]
    matched_slots: list[tuple[int, int, T]] = []
    unmatched: list[tuple[int, T]] = []
    seen_official: set[str] = set()

    for orig_idx, item in enumerate(items):
        d_name = get_dept_name(item)
        f_name = get_filename(item)
        rank, canonical = match_dept_rank(d_name, f_name, division_id)
        if rank is not None and canonical is not None:
            seen_official.add(canonical)
            if set_canonical_name is not None:
                set_canonical_name(item, canonical)
            matched_slots.append((rank, orig_idx, item))
        else:
            unmatched.append((orig_idx, item))

    matched_slots.sort(key=lambda x: (x[0], x[1]))
    sorted_items = [x[2] for x in matched_slots] + [x[1] for x in unmatched]
    missing = [d for d in official_depts if d not in seen_official]
    unmatched_names = [get_dept_name(x[1]) or get_filename(x[1]) for x in unmatched]

    return {
        "division_id": division_id,
        "division_label": div["label"],
        "default_preset_id": div["default_preset_id"],
        "sorted_items": sorted_items,
        "missing_departments": missing,
        "unmatched_departments": unmatched_names,
        "submitted_count": len(seen_official),
        "expected_count": len(official_depts),
    }

"""Unified data models for HWP/HWPX parsing, style auditing, normalization, and aggregation."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class RunStyle:
    font: str = "휴먼명조"
    size_pt: float = 15.0
    bold: bool = False
    ratio: int = 100
    spacing: int = 0
    color: str = "#000000"

    def signature(self) -> str:
        b = " Bold" if self.bold else ""
        return f"{self.font} {self.size_pt:g}pt{b} (장평{self.ratio}% 자간{self.spacing}%)"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TextRun:
    text: str
    style: RunStyle = field(default_factory=RunStyle)

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "style": self.style.to_dict()}


@dataclass
class ParagraphItem:
    index: int
    runs: list[TextRun] = field(default_factory=list)
    align: str = "JUSTIFY"
    role: str = "body"
    page_break: bool = False
    line_spacing: int = 160
    location: str = ""
    raw_para_pr_id: str | None = None
    in_table: bool = False

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)

    @property
    def is_blank(self) -> bool:
        return not self.text.strip()

    @property
    def min_size_pt(self) -> float:
        if not self.runs:
            return 10.0
        return min(r.style.size_pt for r in self.runs)

    @property
    def max_size_pt(self) -> float:
        if not self.runs:
            return 10.0
        return max(r.style.size_pt for r in self.runs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "text": self.text,
            "runs": [r.to_dict() for r in self.runs],
            "align": self.align,
            "role": self.role,
            "page_break": self.page_break,
            "line_spacing": self.line_spacing,
            "location": self.location,
        }


@dataclass
class TableCell:
    row: int
    col: int
    row_span: int = 1
    col_span: int = 1
    paragraphs: list[ParagraphItem] = field(default_factory=list)
    width_hwp: int = 0
    height_hwp: int = 0
    is_header: bool = False
    bg_color: str | None = None
    border_preset: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.paragraphs)

    @property
    def is_divider_cell(self) -> bool:
        return all((p.max_size_pt <= 3.0 and p.is_blank) for p in self.paragraphs) if self.paragraphs else False

    def to_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "col": self.col,
            "row_span": self.row_span,
            "col_span": self.col_span,
            "text": self.text,
            "paragraphs": [p.to_dict() for p in self.paragraphs],
            "width_hwp": self.width_hwp,
            "height_hwp": self.height_hwp,
            "is_header": self.is_header,
            "bg_color": self.bg_color,
            "border_preset": self.border_preset,
        }


@dataclass
class TableItem:
    index: int
    rows: int
    cols: int
    cells: list[TableCell] = field(default_factory=list)
    location: str = ""
    style_preset: str | None = None
    col_widths_hwp: list[int] = field(default_factory=list)
    row_heights_hwp: list[int] = field(default_factory=list)

    def row_cells(self, r: int) -> list[TableCell]:
        return sorted((c for c in self.cells if c.row == r), key=lambda c: c.col)

    def is_divider_row(self, r: int) -> bool:
        rc = self.row_cells(r)
        if not rc:
            return False
        return all(c.is_divider_cell for c in rc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "rows": self.rows,
            "cols": self.cols,
            "location": self.location,
            "style_preset": self.style_preset,
            "col_widths_hwp": list(self.col_widths_hwp),
            "row_heights_hwp": list(self.row_heights_hwp),
            "cells": [c.to_dict() for c in self.cells],
        }


@dataclass
class BlockItem:
    kind: str  # "paragraph" | "table"
    paragraph: ParagraphItem | None = None
    table: TableItem | None = None

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "paragraph" and self.paragraph is not None:
            return {"kind": "paragraph", "paragraph": self.paragraph.to_dict()}
        if self.kind == "table" and self.table is not None:
            return {"kind": "table", "table": self.table.to_dict()}
        return {"kind": self.kind}


@dataclass
class DocumentModel:
    filename: str
    source_format: str  # "hwp" | "hwpx"
    blocks: list[BlockItem] = field(default_factory=list)
    fonts_used: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def all_paragraphs(self) -> list[ParagraphItem]:
        out: list[ParagraphItem] = []
        for b in self.blocks:
            if b.kind == "paragraph" and b.paragraph is not None:
                out.append(b.paragraph)
            elif b.kind == "table" and b.table is not None:
                for c in b.table.cells:
                    out.extend(c.paragraphs)
        return out

    def plain_text(self) -> str:
        lines: list[str] = []
        for b in self.blocks:
            if b.kind == "paragraph" and b.paragraph is not None:
                if b.paragraph.text.strip():
                    lines.append(b.paragraph.text)
            elif b.kind == "table" and b.table is not None:
                for r in range(b.table.rows):
                    row_txt = " | ".join(c.text.replace("\n", " ").strip() for c in b.table.row_cells(r))
                    if row_txt.strip(" |"):
                        lines.append(row_txt)
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "source_format": self.source_format,
            "fonts_used": self.fonts_used,
            "metadata": self.metadata,
            "blocks": [b.to_dict() for b in self.blocks],
        }


@dataclass
class StyleRule:
    role: str
    label: str
    font: str
    size_pt: float
    bold: bool = False
    ratio: int = 100
    spacing: int = 0
    align: str = "JUSTIFY"
    prefix: str = ""
    bracket_font: str | None = None
    bracket_size_pt: float | None = None
    bracket_bold: bool = False

    def to_run_style(self) -> RunStyle:
        return RunStyle(
            font=self.font,
            size_pt=self.size_pt,
            bold=self.bold,
            ratio=self.ratio,
            spacing=self.spacing,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_page_layout() -> dict[str, Any]:
    return {
        "width": 59528,
        "height": 84188,
        "landscape": "WIDELY",
        "left": 5669,
        "right": 5669,
        "top": 4252,
        "bottom": 4252,
        "header": 2834,
        "footer": 2834,
        "gutter": 0,
        "content_width": 48190,
    }


def default_table_theme() -> dict[str, Any]:
    return {
        "header_fill": "#D9D9D9",
        "header_top_color": "#000000",
        "header_top_width": "0.4 mm",
        "header_bottom_type": "DOUBLE_SLIM",
        "header_bottom_color": "#000000",
        "header_bottom_width": "0.5 mm",
        "body_border_color": "#666666",
        "open_sides": True,
        "banner_fill": "#DFE6F7",
        "banner_border_color": "#002978",
        "badge_fill": "#003366",
        "badge_outline_color": "#315F97",
        "strip_fill": "#FDFEEB",
        "strip_border_color": "#000000",
        "callout_fill": "#DFE6F7",
        "callout_border_color": "#315F97",
        "cover_bar_fill": "#154194",
        "cover_box_color": "#003366",
    }


def default_header_footer() -> dict[str, Any]:
    return {
        "header_text": "",
        "header_align": "RIGHT",
        "footer_text": "",
        "footer_align": "CENTER",
        "has_page_num": False,
        "page_num_pos": "BOTTOM_CENTER",
        "page_num_format": "DIGIT",
        "page_num_side_char": "-",
    }


@dataclass
class TemplateProfile:
    preset_id: str
    name: str
    description: str
    rules: dict[str, StyleRule]
    allowed_fonts: list[str]
    protected_labels: list[str]
    min_divider_pt: float = 3.0
    cover_title_min_pt: float = 20.0
    use_fixed_space: bool = True
    page_layout: dict[str, Any] = field(default_factory=default_page_layout)
    body_line_spacing: int = 150
    table_line_spacing: int = 130
    table_theme: dict[str, Any] = field(default_factory=default_table_theme)
    header_footer: dict[str, Any] = field(default_factory=default_header_footer)
    source_template_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "name": self.name,
            "description": self.description,
            "rules": {k: v.to_dict() for k, v in self.rules.items()},
            "allowed_fonts": self.allowed_fonts,
            "protected_labels": self.protected_labels,
            "min_divider_pt": self.min_divider_pt,
            "cover_title_min_pt": self.cover_title_min_pt,
            "use_fixed_space": self.use_fixed_space,
            "page_layout": dict(self.page_layout),
            "body_line_spacing": int(self.body_line_spacing),
            "table_line_spacing": int(self.table_line_spacing),
            "table_theme": dict(self.table_theme),
            "header_footer": dict(self.header_footer),
            "source_template_name": self.source_template_name,
        }


@dataclass
class IssueItem:
    id: str
    category: str  # "font" | "size" | "ratio_spacing" | "bullet" | "indent" | "whitespace" | "korean_spacing" | "weekday" | "placeholder" | "headcount" | "security"
    severity: str  # "fixed" | "warn" | "error"
    location: str
    before_text: str
    after_text: str
    before_style: str
    after_style: str
    auto_fixed: bool
    message: str
    suggestion_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NormalizeReport:
    dept_name: str
    filename: str
    source_format: str
    preset_id: str
    status: str  # "PASS" | "FIXED" | "WARN"
    auto_fixed_count: int
    warning_count: int
    counts_by_category: dict[str, int]
    fonts_before: list[str]
    fonts_after: list[str]
    issues: list[IssueItem]
    normalized_doc: DocumentModel

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "dept_name": self.dept_name,
            "filename": self.filename,
            "source_format": self.source_format,
            "preset_id": self.preset_id,
            "status": self.status,
            "auto_fixed_count": self.auto_fixed_count,
            "warning_count": self.warning_count,
            "counts_by_category": self.counts_by_category,
            "fonts_before": self.fonts_before,
            "fonts_after": self.fonts_after,
            "issues": [i.to_dict() for i in self.issues],
        }

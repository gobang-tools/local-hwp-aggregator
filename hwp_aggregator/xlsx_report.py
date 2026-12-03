"""Pure-Python 2-sheet Excel (.xlsx) audit report builder (zero external dependencies)."""
from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape  # nosemgrep

from hwp_aggregator.models import NormalizeReport


def _col_letter(zero_idx: int) -> str:
    n = zero_idx + 1
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def _safe_xml_text(value: object) -> str:
    s = str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(
        ch for ch in s
        if not (ord(ch) < 32 and ch not in ("\n", "\t"))
        and not (0xD800 <= ord(ch) <= 0xDFFF)
        and ord(ch) not in (0xFFFE, 0xFFFF)
    )
    return escape(cleaned)


def _write_xlsx_package(sheets: list[tuple[str, list[int], list[list[str]]]]) -> bytes:
    def make_row(row_num: int, vals: list[str], style_idx: int) -> str:
        cells = [
            f'<c r="{_col_letter(ci)}{row_num}" t="inlineStr" s="{style_idx}">'
            f'<is><t xml:space="preserve">{_safe_xml_text(val)}</t></is></c>'
            for ci, val in enumerate(vals)
        ]
        ht = ' ht="26" customHeight="1"' if row_num == 1 else ' ht="34" customHeight="1"'
        return f'<row r="{row_num}"{ht}>{"".join(cells)}</row>'

    sheet_entries: list[tuple[str, str]] = []
    override_xml: list[str] = []
    sheet_tags: list[str] = []
    wb_rels_tags: list[str] = []

    for s_idx, (sheet_name, col_widths, rows) in enumerate(sheets, 1):
        cols_xml = "".join(
            f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
            for i, w in enumerate(col_widths)
        )
        rows_xml = "".join(make_row(r_idx, row_vals, 1 if r_idx == 1 else 2) for r_idx, row_vals in enumerate(rows, 1))
        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
            f'<cols>{cols_xml}</cols><sheetData>{rows_xml}</sheetData></worksheet>'
        )
        part = f"xl/worksheets/sheet{s_idx}.xml"
        sheet_entries.append((part, sheet_xml))
        override_xml.append(
            f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
        sheet_tags.append(f'<sheet name="{_safe_xml_text(sheet_name)}" sheetId="{s_idx}" r:id="rId{s_idx}"/>')
        wb_rels_tags.append(
            f'<Relationship Id="rId{s_idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{s_idx}.xml"/>'
        )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2"><font><sz val="10"/><name val="맑은 고딕"/></font>'
        '<font><b/><sz val="10"/><name val="맑은 고딕"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE6EEF9"/></patternFill></fill></fills>'
        '<borders count="2"><border><left/><right/><top/><bottom/></border>'
        '<border><left style="thin"/><right style="thin"/><top style="thin"/><bottom style="thin"/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf></cellXfs>'
        '</styleSheet>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        f'{"".join(override_xml)}'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    rels_root = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>{"".join(sheet_tags)}</sheets></workbook>'
    )
    style_rid = f"rId{len(sheets) + 1}"
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'{"".join(wb_rels_tags)}'
        f'<Relationship Id="{style_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )

    buf = io.BytesIO()
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, body in (
            ("[Content_Types].xml", content_types),
            ("_rels/.rels", rels_root),
            ("xl/workbook.xml", wb_xml),
            ("xl/_rels/workbook.xml.rels", wb_rels),
            ("xl/styles.xml", styles_xml),
            *sheet_entries,
        ):
            info = zipfile.ZipInfo(path, stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, body.encode("utf-8"))
    return buf.getvalue()


def build_audit_xlsx_bytes(reports: list[NormalizeReport]) -> bytes:
    """Create a 2-sheet Excel audit workbook summarizing all department style fixes & warnings."""
    summary_rows: list[list[str]] = [
        ["순번", "부서명", "원본파일", "포맷", "검수상태", "자동교정 건수", "확인필요 경고", "사용된 원본 폰트", "교정 후 폰트"]
    ]
    detail_rows: list[list[str]] = [
        ["부서명", "위치", "분류", "심각도", "자동교정", "원본 서식", "교정 후 서식", "원본 내용", "교정 후 내용", "사유"]
    ]

    for idx, rep in enumerate(reports, 1):
        summary_rows.append([
            str(idx),
            rep.dept_name,
            rep.filename,
            rep.source_format.upper(),
            rep.status,
            str(rep.auto_fixed_count),
            str(rep.warning_count),
            ", ".join(rep.fonts_before) or "-",
            ", ".join(rep.fonts_after) or "-",
        ])
        for it in rep.issues:
            detail_rows.append([
                rep.dept_name,
                it.location,
                it.category,
                it.severity,
                "Y" if it.auto_fixed else "N",
                it.before_style,
                it.after_style,
                it.before_text,
                it.after_text,
                it.message,
            ])

    return _write_xlsx_package([
        ("부서별_검수요약", [8, 18, 34, 10, 12, 14, 14, 28, 28], summary_rows),
        ("상세_변경및경고내역", [16, 24, 14, 10, 10, 24, 24, 34, 34, 40], detail_rows),
    ])

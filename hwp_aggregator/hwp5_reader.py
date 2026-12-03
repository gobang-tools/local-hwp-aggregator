"""Pure-Python CFBF (OLE2) + HWP 5.0 binary parser (zero external dependencies)."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Iterator

from hwp_aggregator.models import (
    BlockItem,
    DocumentModel,
    ParagraphItem,
    RunStyle,
    TableCell,
    TableItem,
    TextRun,
)

OLE2_MAGIC = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_STREAM_BYTES = 64 * 1024 * 1024

FREESECT = 0xFFFFFFFF
ENDOFCHAIN = 0xFFFFFFFE
FATSECT = 0xFFFFFFFD
DIFSECT = 0xFFFFFFFC
NOSTREAM = 0xFFFFFFFF

# HWP 5.0 Record Tags
HWPTAG_FACE_NAME = 19
HWPTAG_CHAR_SHAPE = 21
HWPTAG_PARA_SHAPE = 25
HWPTAG_PARA_HEADER = 66
HWPTAG_PARA_TEXT = 67
HWPTAG_PARA_CHAR_SHAPE = 68
HWPTAG_CTRL_HEADER = 71
HWPTAG_LIST_HEADER = 72
HWPTAG_PAGE_DEF = 73
HWPTAG_TABLE = 77

_PARA_ALIGN_MAP = {
    0: "JUSTIFY",
    1: "LEFT",
    2: "RIGHT",
    3: "CENTER",
    4: "DISTRIBUTE",
    5: "DIVIDE",
}

_EXTENDED_CTRL_CHARS = frozenset((1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23))
_INLINE_CTRL_CHARS = frozenset((4, 5, 6, 7, 8, 9, 19, 20))


class HwpParseError(ValueError):
    """Raised when an HWP file is corrupted, encrypted, distribution-only, or malformed."""


class PureCFBF:
    """Minimal, pure-Python Compound File Binary Format (OLE2) reader supporting FAT, DIFAT, and MiniFAT."""

    def __init__(self, data: bytes) -> None:
        if len(data) < 512 or data[:8] != OLE2_MAGIC:
            raise HwpParseError("올바른 HWP(OLE2/CFBF) 파일 시그니처가 아닙니다.")
        if len(data) > MAX_FILE_BYTES:
            raise HwpParseError("HWP 파일 크기가 32MB 상한을 초과했습니다.")
        self._data = data

        sector_shift = struct.unpack_from("<H", data, 0x1E)[0]
        mini_shift = struct.unpack_from("<H", data, 0x20)[0]
        if sector_shift not in (9, 12) or mini_shift != 6:
            raise HwpParseError(f"지원하지 않는 CFBF 섹터 크기입니다 (shift={sector_shift}, mini={mini_shift}).")

        self.sector_size = 1 << sector_shift
        self.mini_sector_size = 1 << mini_shift
        self.num_fat_sectors = struct.unpack_from("<I", data, 0x2C)[0]
        self.first_dir_sector = struct.unpack_from("<I", data, 0x30)[0]
        self.mini_cutoff = struct.unpack_from("<I", data, 0x38)[0]
        self.first_minifat_sector = struct.unpack_from("<I", data, 0x3C)[0]
        self.num_minifat_sectors = struct.unpack_from("<I", data, 0x40)[0]
        self.first_difat_sector = struct.unpack_from("<I", data, 0x44)[0]
        self.num_difat_sectors = struct.unpack_from("<I", data, 0x48)[0]

        self._fat = self._load_fat()
        self._dir_bytes = self._read_chain(self.first_dir_sector, max_bytes=MAX_STREAM_BYTES)
        self._entries = self._parse_directory(self._dir_bytes)
        self._paths = self._build_path_map()

        root = self._entries[0]
        if root["start_sector"] not in (FREESECT, ENDOFCHAIN) and root["size"] > 0:
            self._ministream = self._read_chain(root["start_sector"], exact_size=root["size"])
        else:
            self._ministream = b""

        self._minifat = self._load_minifat()

    def _sector_slice(self, sid: int) -> bytes:
        offset = (sid + 1) * self.sector_size
        if offset < 0 or offset + self.sector_size > len(self._data):
            raise HwpParseError(f"CFBF 섹터 범위 초과: sid={sid}")
        return self._data[offset : offset + self.sector_size]

    def _load_fat(self) -> list[int]:
        difat_entries: list[int] = []
        for i in range(109):
            sid = struct.unpack_from("<I", self._data, 0x4C + i * 4)[0]
            if sid != FREESECT:
                difat_entries.append(sid)

        cur = self.first_difat_sector
        seen: set[int] = set()
        per_sector = (self.sector_size // 4) - 1
        while cur not in (FREESECT, ENDOFCHAIN) and len(seen) < max(1, self.num_difat_sectors + 4):
            if cur in seen:
                raise HwpParseError("CFBF DIFAT 순환 참조가 감지되었습니다.")
            seen.add(cur)
            sec = self._sector_slice(cur)
            for idx in range(per_sector):
                sid = struct.unpack_from("<I", sec, idx * 4)[0]
                if sid != FREESECT:
                    difat_entries.append(sid)
            cur = struct.unpack_from("<I", sec, per_sector * 4)[0]

        fat: list[int] = []
        entries_per_sec = self.sector_size // 4
        for fat_sid in difat_entries[: self.num_fat_sectors or len(difat_entries)]:
            sec = self._sector_slice(fat_sid)
            fat.extend(struct.unpack(f"<{entries_per_sec}I", sec))
        return fat

    def _load_minifat(self) -> list[int]:
        if self.first_minifat_sector in (FREESECT, ENDOFCHAIN) or self.num_minifat_sectors == 0:
            return []
        raw = self._read_chain(self.first_minifat_sector, max_bytes=MAX_STREAM_BYTES)
        count = len(raw) // 4
        return list(struct.unpack(f"<{count}I", raw[: count * 4]))

    def _read_chain(self, start_sid: int, exact_size: int | None = None, max_bytes: int = MAX_STREAM_BYTES) -> bytes:
        if start_sid in (FREESECT, ENDOFCHAIN):
            return b""
        chunks: list[bytes] = []
        seen: set[int] = set()
        sid = start_sid
        total = 0
        while sid not in (FREESECT, ENDOFCHAIN):
            if sid in seen:
                raise HwpParseError("CFBF FAT 체인 순환 참조가 감지되었습니다.")
            if sid >= len(self._fat):
                raise HwpParseError(f"CFBF FAT 인덱스 초과: {sid}")
            seen.add(sid)
            chunks.append(self._sector_slice(sid))
            total += self.sector_size
            if total > max_bytes:
                raise HwpParseError("CFBF 스트림 크기 상한을 초과했습니다.")
            if exact_size is not None and total >= exact_size:
                break
            sid = self._fat[sid]
        out = b"".join(chunks)
        return out[:exact_size] if exact_size is not None else out

    def _read_mini_chain(self, start_sid: int, exact_size: int) -> bytes:
        if exact_size == 0 or start_sid in (FREESECT, ENDOFCHAIN):
            return b""
        chunks: list[bytes] = []
        seen: set[int] = set()
        sid = start_sid
        total = 0
        while sid not in (FREESECT, ENDOFCHAIN):
            if sid in seen:
                raise HwpParseError("CFBF MiniFAT 체인 순환 참조가 감지되었습니다.")
            if sid >= len(self._minifat):
                raise HwpParseError(f"CFBF MiniFAT 인덱스 초과: {sid}")
            seen.add(sid)
            off = sid * self.mini_sector_size
            if off + self.mini_sector_size > len(self._ministream):
                raise HwpParseError("CFBF MiniStream 범위 초과")
            chunks.append(self._ministream[off : off + self.mini_sector_size])
            total += self.mini_sector_size
            if total >= exact_size:
                break
            sid = self._minifat[sid]
        return b"".join(chunks)[:exact_size]

    @staticmethod
    def _parse_directory(dir_bytes: bytes) -> list[dict]:
        entries: list[dict] = []
        for off in range(0, len(dir_bytes) - 127, 128):
            ent = dir_bytes[off : off + 128]
            name_len = struct.unpack_from("<H", ent, 0x40)[0]
            obj_type = ent[0x42]
            raw_name = ent[: max(0, min(64, name_len - 2))] if name_len >= 2 else b""
            name = raw_name.decode("utf-16le", errors="replace")
            left_sid, right_sid, child_sid = struct.unpack_from("<III", ent, 0x44)
            start_sector = struct.unpack_from("<I", ent, 0x74)[0]
            size = struct.unpack_from("<Q", ent, 0x78)[0]
            # CFBF v3 uses low 32 bits
            if len(ent) >= 128 and struct.unpack_from("<I", ent, 0x7C)[0] > 0x1000:
                size = struct.unpack_from("<I", ent, 0x78)[0]
            entries.append(
                {
                    "sid": len(entries),
                    "name": name,
                    "type": obj_type,
                    "left": left_sid,
                    "right": right_sid,
                    "child": child_sid,
                    "start_sector": start_sector,
                    "size": size,
                }
            )
        return entries

    def _build_path_map(self) -> dict[str, dict]:
        paths: dict[str, dict] = {}

        def walk_bst(sid: int, prefix: str, visited: set[int]) -> None:
            if sid == NOSTREAM or sid >= len(self._entries) or sid in visited:
                return
            visited.add(sid)
            e = self._entries[sid]
            walk_bst(e["left"], prefix, visited)
            if e["type"] in (1, 2):
                full = f"{prefix}/{e['name']}" if prefix else e["name"]
                paths[full] = e
                if e["type"] == 1 and e["child"] != NOSTREAM:
                    walk_bst(e["child"], full, set())
            walk_bst(e["right"], prefix, visited)

        if self._entries and self._entries[0]["child"] != NOSTREAM:
            walk_bst(self._entries[0]["child"], "", set())
        return paths

    def list_streams(self) -> list[str]:
        return sorted(p for p, e in self._paths.items() if e["type"] == 2)

    def exists(self, stream_path: str) -> bool:
        e = self._paths.get(stream_path)
        return e is not None and e["type"] == 2

    def read_stream(self, stream_path: str) -> bytes:
        e = self._paths.get(stream_path)
        if e is None or e["type"] != 2:
            raise HwpParseError(f"CFBF 스트림을 찾을 수 없습니다: {stream_path}")
        sz = e["size"]
        if sz > MAX_STREAM_BYTES:
            raise HwpParseError(f"스트림 크기가 상한을 초과했습니다: {stream_path}")
        if sz < self.mini_cutoff:
            return self._read_mini_chain(e["start_sector"], sz)
        return self._read_chain(e["start_sector"], exact_size=sz)


def _iter_hwp_records(data: bytes) -> Iterator[tuple[int, int, bytes]]:
    i = 0
    n = len(data)
    while i + 4 <= n:
        h = struct.unpack_from("<I", data, i)[0]
        tag = h & 0x3FF
        lvl = (h >> 10) & 0x3FF
        size = (h >> 20) & 0xFFF
        i += 4
        if size == 0xFFF:
            if i + 4 > n:
                break
            size = struct.unpack_from("<I", data, i)[0]
            i += 4
        if i + size > n:
            break
        yield tag, lvl, data[i : i + size]
        i += size


def _sanitize_char(ch: str) -> str:
    code = ord(ch)
    if 0xD800 <= code <= 0xDFFF or code in (0xFFFE, 0xFFFF):
        return ""
    if code < 32 and ch not in ("\n", "\t"):
        return ""
    return ch


def _decode_para_text_with_positions(b: bytes) -> tuple[str, list[int]]:
    """Decode HWP PARA_TEXT and return (clean_text, wch_offset_to_text_index_map).

    Note: PARA_CHAR_SHAPE position offsets are measured in uint16 WCHAR units of PARA_TEXT
    (where extended/inline controls advance WCHAR position by 8).
    """
    chars: list[str] = []
    pos_map: list[int] = []  # indexed by WCHAR unit (byte // 2)
    i = 0
    n = len(b)
    while i + 2 <= n:
        ch = struct.unpack_from("<H", b, i)[0]
        if ch in _EXTENDED_CTRL_CHARS or ch in _INLINE_CTRL_CHARS:
            mapped = "\t" if ch == 9 else ""
            cur_idx = len(chars)
            for _ in range(8):
                pos_map.append(cur_idx)
            if mapped:
                chars.append(mapped)
            i += 16
        elif ch == 10:
            pos_map.append(len(chars))
            chars.append("\n")
            i += 2
        elif ch in (0, 13):
            pos_map.append(len(chars))
            i += 2
        elif ch == 24:
            pos_map.append(len(chars))
            chars.append("-")
            i += 2
        elif ch == 30:
            pos_map.append(len(chars))
            chars.append("\u00A0")
            i += 2
        elif ch == 31:
            pos_map.append(len(chars))
            chars.append("\u2007")
            i += 2
        else:
            pos_map.append(len(chars))
            s = _sanitize_char(chr(ch))
            if s:
                chars.append(s)
            i += 2
    pos_map.append(len(chars))
    return "".join(chars), pos_map


def _split_runs(text: str, pos_map: list[int], cs_entries: list[tuple[int, RunStyle]]) -> list[TextRun]:
    if not text:
        base_style = cs_entries[0][1] if cs_entries else RunStyle()
        return [TextRun(text="", style=base_style)]
    if not cs_entries:
        return [TextRun(text=text, style=RunStyle())]

    def map_pos(wch_pos: int) -> int:
        if wch_pos <= 0:
            return 0
        if wch_pos >= len(pos_map):
            return len(text)
        return pos_map[wch_pos]

    runs: list[TextRun] = []
    for idx, (wch_pos, style) in enumerate(cs_entries):
        start = map_pos(wch_pos)
        end = map_pos(cs_entries[idx + 1][0]) if idx + 1 < len(cs_entries) else len(text)
        if end < start:
            end = start
        seg = text[start:end]
        if seg:
            if runs and runs[-1].style == style:
                runs[-1].text += seg
            else:
                runs.append(TextRun(text=seg, style=style))
    if not runs:
        runs.append(TextRun(text=text, style=cs_entries[0][1]))
    return runs


_LEGACY_MYEONGJO_ALIASES = frozenset(
    ("한양신명조", "신명조", "신명조\\,한컴돋움", "신명조확장둘", "신명조■얒a", "명조", "한컴바탕")
)


def read_hwp5_bytes(raw: bytes, filename: str = "document.hwp") -> DocumentModel:
    """Parse HWP 5.x binary bytes into a unified DocumentModel using stdlib only."""
    cfbf = PureCFBF(raw)
    if not cfbf.exists("FileHeader"):
        raise HwpParseError("HWP FileHeader 스트림이 없습니다.")
    fh = cfbf.read_stream("FileHeader")
    if len(fh) < 40 or not fh.startswith(b"HWP Document File"):
        raise HwpParseError("올바른 HWP 5.0 FileHeader가 아닙니다.")
    flags = struct.unpack_from("<I", fh, 36)[0]
    compressed = bool(flags & 1)
    encrypted = bool(flags & 2)
    dist = bool(flags & 4)
    if encrypted:
        raise HwpParseError("암호화된 HWP 파일은 직접 읽을 수 없습니다. 한컴오피스에서 암호 해제 또는 .hwpx로 저장해 주세요.")
    if dist:
        raise HwpParseError("배포용 HWP 파일은 직접 읽을 수 없습니다. 한컴오피스에서 .hwpx로 저장해 주세요.")

    def decompress_if_needed(b: bytes) -> bytes:
        if not compressed:
            return b
        return zlib.decompress(b, -15)

    # 1. Parse DocInfo (fonts, charShapes, paraShapes)
    docinfo = decompress_if_needed(cfbf.read_stream("DocInfo"))
    fonts: list[str] = []
    hft_fonts: set[str] = set()
    ttf_fonts: set[str] = set()
    human_count = 0
    lang_ref_drift_count = 0
    aliases_found: set[str] = set()
    char_styles: list[RunStyle] = []
    para_aligns: list[str] = []
    para_line_spacings: list[int] = []

    for tag, _lvl, b in _iter_hwp_records(docinfo):
        if tag == HWPTAG_FACE_NAME and len(b) >= 3:
            prop = b[0]
            flen = struct.unpack_from("<H", b, 1)[0]
            raw_font = b[3 : 3 + flen * 2].decode("utf-16le", errors="replace")
            clean_font = "".join(_sanitize_char(c) for c in raw_font).strip() or "휴먼명조"
            fonts.append(clean_font)
            ftype_bits = prop & 0x03
            if ftype_bits == 2:
                hft_fonts.add(clean_font)
            elif ftype_bits == 1:
                ttf_fonts.add(clean_font)
            if clean_font == "휴먼명조":
                human_count += 1
            if clean_font in _LEGACY_MYEONGJO_ALIASES:
                aliases_found.add(clean_font)
        elif tag == HWPTAG_CHAR_SHAPE and len(b) >= 50:
            face_ids = struct.unpack_from("<7H", b, 0)
            if len(set(face_ids)) > 1:
                lang_ref_drift_count += 1
            ratios = struct.unpack_from("<7B", b, 14)
            spacings = struct.unpack_from("<7b", b, 21)
            base_size = struct.unpack_from("<i", b, 42)[0] / 100.0
            attr = struct.unpack_from("<I", b, 46)[0]
            bold = bool(attr & 2)
            color_raw = struct.unpack_from("<I", b, 50)[0] if len(b) >= 54 else 0
            r_c, g_c, b_c = color_raw & 0xFF, (color_raw >> 8) & 0xFF, (color_raw >> 16) & 0xFF
            font_name = fonts[face_ids[0]] if face_ids[0] < len(fonts) else "휴먼명조"
            char_styles.append(
                RunStyle(
                    font=font_name,
                    size_pt=round(base_size, 2),
                    bold=bold,
                    ratio=int(ratios[0]),
                    spacing=int(spacings[0]),
                    color=f"#{r_c:02X}{g_c:02X}{b_c:02X}",
                )
            )
        elif tag == HWPTAG_PARA_SHAPE and len(b) >= 32:
            prop1 = struct.unpack_from("<I", b, 0)[0]
            align_code = (prop1 >> 2) & 0x7
            para_aligns.append(_PARA_ALIGN_MAP.get(align_code, "JUSTIFY"))
            line_sp = struct.unpack_from("<i", b, 24)[0] if len(b) >= 28 else 160
            para_line_spacings.append(line_sp if 80 <= line_sp <= 400 else 160)

    # 2. Parse BodyText/Section*
    section_names = sorted(
        (s for s in cfbf.list_streams() if s.startswith("BodyText/Section")),
        key=lambda s: int(s.replace("BodyText/Section", "") or 0),
    )
    if not section_names:
        raise HwpParseError("BodyText/Section 스트림을 찾을 수 없습니다.")

    blocks: list[BlockItem] = []
    para_counter = 0
    table_counter = 0
    fonts_seen: set[str] = set()
    page_layout_meta: dict[str, object] = {}
    has_page_num_ctrl = False

    for sec_name in section_names:
        sec_bytes = decompress_if_needed(cfbf.read_stream(sec_name))
        recs = list(_iter_hwp_records(sec_bytes))

        # Walk records with explicit table/cell nesting stack
        # Stack entry: {"kind": "table", "level": lvl, "table": TableItem, "cell": TableCell|None}
        table_stack: list[dict] = []
        pending_para: dict | None = None
        pending_table_ctrl_lvl: int | None = None

        def flush_para() -> None:
            nonlocal pending_para, para_counter
            if pending_para is None:
                return
            p_lvl = pending_para["level"]
            # Pop closed tables whose level >= p_lvl when returning to outer level
            while table_stack and p_lvl < table_stack[-1]["level"]:
                table_stack.pop()

            raw_text = pending_para["text"]
            pos_map = pending_para["pos_map"]
            cs_entries = pending_para["char_shapes"]
            runs = _split_runs(raw_text, pos_map, cs_entries)
            for rn in runs:
                fonts_seen.add(rn.style.font)

            align = pending_para["align"]
            line_sp = pending_para["line_spacing"]
            page_brk = pending_para["page_break"]

            # Skip pure wrapper paragraph that only holds [OBJ] (table anchor) if empty otherwise
            if not raw_text and pending_para["has_table_ctrl"]:
                pending_para = None
                return

            if table_stack and table_stack[-1]["cell"] is not None:
                cell: TableCell = table_stack[-1]["cell"]
                para_counter += 1
                p = ParagraphItem(
                    index=para_counter,
                    runs=runs,
                    align=align,
                    page_break=page_brk,
                    line_spacing=line_sp,
                    in_table=True,
                    location=f"{sec_name}/tbl[{table_stack[-1]['table'].index}]/r{cell.row}c{cell.col}/p[{len(cell.paragraphs)}]",
                )
                cell.paragraphs.append(p)
            else:
                para_counter += 1
                p = ParagraphItem(
                    index=para_counter,
                    runs=runs,
                    align=align,
                    page_break=page_brk,
                    line_spacing=line_sp,
                    in_table=False,
                    location=f"{sec_name}/p[{para_counter - 1}]",
                )
                blocks.append(BlockItem(kind="paragraph", paragraph=p))
            pending_para = None

        for tag, lvl, b in recs:
            if tag == HWPTAG_PARA_HEADER:
                flush_para()
                while table_stack and lvl < table_stack[-1]["level"]:
                    table_stack.pop()
                para_shape_id = struct.unpack_from("<H", b, 8)[0] if len(b) >= 10 else 0
                divide_sort = b[16] if len(b) >= 17 else 0
                align = para_aligns[para_shape_id] if para_shape_id < len(para_aligns) else "JUSTIFY"
                line_sp = para_line_spacings[para_shape_id] if para_shape_id < len(para_line_spacings) else 160
                pending_para = {
                    "level": lvl,
                    "text": "",
                    "pos_map": [0],
                    "char_shapes": [],
                    "align": align,
                    "line_spacing": line_sp,
                    "page_break": bool(divide_sort & 4),
                    "has_table_ctrl": False,
                }
            elif tag == HWPTAG_PARA_TEXT and pending_para is not None:
                txt, pmap = _decode_para_text_with_positions(b)
                pending_para["text"] = txt
                pending_para["pos_map"] = pmap
            elif tag == HWPTAG_PARA_CHAR_SHAPE and pending_para is not None:
                cs_list: list[tuple[int, RunStyle]] = []
                for j in range(0, len(b) - 7, 8):
                    wch_pos, cid = struct.unpack_from("<II", b, j)
                    st = char_styles[cid] if cid < len(char_styles) else RunStyle()
                    cs_list.append((wch_pos, st))
                pending_para["char_shapes"] = cs_list
            elif tag == HWPTAG_CTRL_HEADER and len(b) >= 4:
                ctrl_id = b[:4][::-1]
                if ctrl_id == b"tbl ":
                    if pending_para is not None:
                        pending_para["has_table_ctrl"] = True
                    pending_table_ctrl_lvl = lvl
                elif ctrl_id == b"pgnp":
                    has_page_num_ctrl = True
            elif tag == HWPTAG_PAGE_DEF and len(b) >= 36 and not page_layout_meta:
                pw, ph, ml, mr, mt, mb, mh, mf, gutter = struct.unpack_from("<9I", b, 0)
                attr = struct.unpack_from("<I", b, 36)[0] if len(b) >= 40 else 0
                is_land = bool(attr & 1)
                landscape_str = "NARROWLY" if is_land else "WIDELY"
                if is_land and pw < ph:
                    pw, ph = ph, pw
                page_layout_meta = {
                    "width": int(pw),
                    "height": int(ph),
                    "landscape": landscape_str,
                    "left": int(ml),
                    "right": int(mr),
                    "top": int(mt),
                    "bottom": int(mb),
                    "header": int(mh),
                    "footer": int(mf),
                    "gutter": int(gutter),
                    "content_width": max(1000, int(pw) - int(ml) - int(mr)),
                }
            elif tag == HWPTAG_TABLE and len(b) >= 8:
                flush_para()
                while table_stack and lvl <= table_stack[-1]["level"]:
                    table_stack.pop()
                rows, cols = struct.unpack_from("<HH", b, 4)
                table_counter += 1
                tbl = TableItem(
                    index=table_counter,
                    rows=rows,
                    cols=cols,
                    location=f"{sec_name}/tbl[{table_counter}]",
                )
                # Only append top-level tables to main block flow (or attach nested tables too so content isn't lost)
                if not table_stack:
                    blocks.append(BlockItem(kind="table", table=tbl))
                else:
                    # Also surface nested table as a block after parent cell if needed; keep stack clean
                    blocks.append(BlockItem(kind="table", table=tbl))
                table_stack.append({"kind": "table", "level": lvl, "table": tbl, "cell": None})
                pending_table_ctrl_lvl = None
            elif tag == HWPTAG_LIST_HEADER and table_stack and lvl == table_stack[-1]["level"]:
                flush_para()
                # Table cell LIST_HEADER (len >= 24 typically: para_cnt(2), flags(4), ... colAddr(2), rowAddr(2), colSpan(2), rowSpan(2), w(4), h(4))
                if len(b) >= 24:
                    col_addr, row_addr, col_span, row_span = struct.unpack_from("<HHHH", b, 8)
                    cell_w, cell_h = struct.unpack_from("<II", b, 16)
                else:
                    col_addr = row_addr = 0
                    col_span = row_span = 1
                    cell_w = cell_h = 0
                tbl = table_stack[-1]["table"]
                cell = TableCell(
                    row=row_addr,
                    col=col_addr,
                    row_span=max(1, row_span),
                    col_span=max(1, col_span),
                    width_hwp=cell_w,
                    height_hwp=cell_h,
                    is_header=(row_addr == 0),
                )
                tbl.cells.append(cell)
                table_stack[-1]["cell"] = cell

        flush_para()

    return DocumentModel(
        filename=filename,
        source_format="hwp",
        blocks=blocks,
        fonts_used=sorted(fonts_seen),
        metadata={
            "sections": len(section_names),
            "compressed": compressed,
            "page_layout": page_layout_meta,
            "header_footer": {"has_page_num": has_page_num_ctrl} if has_page_num_ctrl else {},
            "font_diagnostics": {
                "hft_fonts": sorted(hft_fonts),
                "ttf_fonts": sorted(ttf_fonts),
                "duplicate_human_myeongjo": human_count > 1,
                "lang_ref_drift_count": lang_ref_drift_count,
                "legacy_myeongjo_aliases": sorted(aliases_found),
            },
        },
    )


def read_hwp5_file(path: Path) -> DocumentModel:
    return read_hwp5_bytes(path.read_bytes(), filename=path.name)

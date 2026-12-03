"""Unit tests for pure-Python CFBF + HWP 5.0 parser (zero external dependencies)."""
from __future__ import annotations

from pathlib import Path
import struct
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.hwp5_reader import (
    ENDOFCHAIN,
    FATSECT,
    FREESECT,
    HWPTAG_CHAR_SHAPE,
    HWPTAG_CTRL_HEADER,
    HWPTAG_FACE_NAME,
    HWPTAG_PAGE_DEF,
    HWPTAG_PARA_CHAR_SHAPE,
    HWPTAG_PARA_HEADER,
    HWPTAG_PARA_SHAPE,
    HWPTAG_PARA_TEXT,
    NOSTREAM,
    OLE2_MAGIC,
    HwpParseError,
    PureCFBF,
    read_hwp5_bytes,
)


def _hwp_record(tag: int, lvl: int, payload: bytes) -> bytes:
    header = (tag & 0x3FF) | ((lvl & 0x3FF) << 10) | ((len(payload) & 0xFFF) << 20)
    return struct.pack("<I", header) + payload


def _dir_entry(
    name: str,
    obj_type: int,
    *,
    left: int = NOSTREAM,
    right: int = NOSTREAM,
    child: int = NOSTREAM,
    start_sector: int = ENDOFCHAIN,
    size: int = 0,
) -> bytes:
    buf = bytearray(128)
    raw_name = name.encode("utf-16le")
    buf[0 : len(raw_name)] = raw_name
    struct.pack_into("<H", buf, 0x40, len(raw_name) + 2 if name else 0)
    buf[0x42] = obj_type
    buf[0x43] = 1
    struct.pack_into("<III", buf, 0x44, left, right, child)
    struct.pack_into("<I", buf, 0x74, start_sector)
    struct.pack_into("<Q", buf, 0x78, size)
    return bytes(buf)


def _pad512(data: bytes) -> bytes:
    rem = len(data) % 512
    return data if rem == 0 else data + b"\x00" * (512 - rem)


def build_synthetic_hwp5_bytes() -> bytes:
    """Build a valid uncompressed OLE2/CFBF HWP 5.0 document in pure Python."""
    fh = bytearray(256)
    fh[:17] = b"HWP Document File"
    struct.pack_into("<I", fh, 32, 0x05010000)
    struct.pack_into("<I", fh, 36, 0)

    face = "휴먼명조"
    rec_face = _hwp_record(HWPTAG_FACE_NAME, 0, struct.pack("<BH", 2, len(face)) + face.encode("utf-16le"))

    cs_buf = bytearray(54)
    struct.pack_into("<7B", cs_buf, 14, 100, 100, 100, 100, 100, 100, 100)
    struct.pack_into("<iII", cs_buf, 42, 1500, 0, 0)
    rec_cs = _hwp_record(HWPTAG_CHAR_SHAPE, 0, bytes(cs_buf))

    ps_buf = bytearray(32)
    struct.pack_into("<i", ps_buf, 24, 150)
    rec_ps = _hwp_record(HWPTAG_PARA_SHAPE, 0, bytes(ps_buf))
    docinfo = rec_face + rec_cs + rec_ps

    page_def = struct.pack("<9II", 59528, 84188, 5669, 5669, 4251, 4251, 2834, 2834, 0, 0)
    rec_pg = _hwp_record(HWPTAG_PAGE_DEF, 1, page_def)
    rec_ph = _hwp_record(HWPTAG_PARA_HEADER, 0, bytes(24))
    rec_ctrl = _hwp_record(HWPTAG_CTRL_HEADER, 1, b"pngp")
    rec_pcs = _hwp_record(HWPTAG_PARA_CHAR_SHAPE, 1, struct.pack("<II", 0, 0))
    rec_pt = _hwp_record(HWPTAG_PARA_TEXT, 1, "□ 2027년 추진계획".encode("utf-16le"))
    section0 = rec_ph + rec_pg + rec_ctrl + rec_pcs + rec_pt

    dir_bytes = _pad512(
        b"".join(
            [
                _dir_entry("Root Entry", 5, child=1, start_sector=ENDOFCHAIN, size=0),
                _dir_entry("FileHeader", 2, right=2, start_sector=3, size=len(fh)),
                _dir_entry("DocInfo", 2, right=3, start_sector=4, size=len(docinfo)),
                _dir_entry("BodyText", 1, child=4, start_sector=ENDOFCHAIN, size=0),
                _dir_entry("Section0", 2, start_sector=5, size=len(section0)),
            ]
        )
    )

    fat = [FREESECT] * 128
    fat[0] = FATSECT
    fat[1] = 2
    fat[2] = ENDOFCHAIN
    fat[3] = ENDOFCHAIN
    fat[4] = ENDOFCHAIN
    fat[5] = ENDOFCHAIN
    fat_sec = struct.pack("<128I", *fat)

    hdr = bytearray(512)
    hdr[:8] = OLE2_MAGIC
    struct.pack_into("<HHH", hdr, 0x18, 0x003E, 0x0003, 0xFFFE)
    struct.pack_into("<HH", hdr, 0x1E, 9, 6)
    struct.pack_into("<II", hdr, 0x2C, 1, 1)
    struct.pack_into("<IIIII", hdr, 0x38, 0, ENDOFCHAIN, 0, ENDOFCHAIN, 0)
    difat = [FREESECT] * 109
    difat[0] = 0
    struct.pack_into("<109I", hdr, 0x4C, *difat)

    return bytes(hdr) + fat_sec + dir_bytes + _pad512(bytes(fh)) + _pad512(docinfo) + _pad512(section0)


def test_synthetic_cfbf_hwp5_parses_page_layout_fonts_and_paragraphs() -> None:
    raw = build_synthetic_hwp5_bytes()
    cfbf = PureCFBF(raw)
    assert cfbf.list_streams() == ["BodyText/Section0", "DocInfo", "FileHeader"]

    doc = read_hwp5_bytes(raw, filename="synthetic.hwp")
    assert doc.source_format == "hwp"
    assert "휴먼명조" in doc.fonts_used
    assert "2027년 추진계획" in doc.plain_text()
    pg = doc.metadata["page_layout"]
    assert pg["width"] == 59528
    assert pg["height"] == 84188
    assert pg["content_width"] == 48190
    assert doc.metadata["header_footer"]["has_page_num"] is True
    assert "휴먼명조" in doc.metadata["font_diagnostics"]["hft_fonts"]


def test_invalid_signature_raises_hwp_parse_error() -> None:
    with pytest.raises(HwpParseError):
        read_hwp5_bytes(b"NOT_AN_HWP_FILE" * 60, filename="bad.hwp")

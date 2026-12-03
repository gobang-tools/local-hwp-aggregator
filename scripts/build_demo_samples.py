"""Generate realistic broken institutional .hwpx sample submissions for offline demos and tests."""
from __future__ import annotations

import io
from pathlib import Path
import random
import sys
import zipfile
try:
    from defusedxml import ElementTree as ET  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    from xml.etree import ElementTree as ET  # nosemgrep

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hwp_aggregator.hwpx_engine import build_canonical_hwpx
from hwp_aggregator.models import (
    BlockItem,
    DocumentModel,
    ParagraphItem,
    RunStyle,
    TableCell,
    TableItem,
    TextRun,
)

_HH_NS = "{http://www.hancom.co.kr/hwpml/2011/head}"
_NS_DECL = (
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
    'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0"'
)

SHUFFLED_DIVISION_ORDER = [
    "홍보소통실",
    "데이터전략실",
    "기획조정실",
    "정보보안실",
    "재무관리실",
    "경영지원실",
]


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _p(
    idx: int,
    text: str,
    font: str,
    pt: float,
    *,
    bold: bool = False,
    ratio: int = 100,
    spacing: int = 0,
    align: str = "JUSTIFY",
    line_spacing: int = 150,
    color: str = "#000000",
) -> BlockItem:
    return BlockItem(
        kind="paragraph",
        paragraph=ParagraphItem(
            index=idx,
            runs=[
                TextRun(
                    text=text,
                    style=RunStyle(
                        font=font,
                        size_pt=pt,
                        bold=bold,
                        ratio=ratio,
                        spacing=spacing,
                        color=color,
                    ),
                )
            ],
            align=align,
            line_spacing=line_spacing,
        ),
    )


def _sp(idx: int, pt: float = 10.0, font: str = "함초롬바탕", line_spacing: int = 150) -> BlockItem:
    return BlockItem(
        kind="paragraph",
        paragraph=ParagraphItem(
            index=idx,
            runs=[TextRun(text="", style=RunStyle(font=font, size_pt=pt))],
            align="JUSTIFY",
            line_spacing=line_spacing,
        ),
    )


def _cell(
    r: int,
    c: int,
    text: str,
    font: str = "함초롬바탕",
    pt: float = 11.0,
    *,
    bold: bool = False,
    hdr: bool = False,
    rs: int = 1,
    cs: int = 1,
    w: int = 0,
    h: int = 1500,
    align: str | None = None,
    line_spacing: int = 130,
) -> TableCell:
    return TableCell(
        row=r,
        col=c,
        row_span=rs,
        col_span=cs,
        width_hwp=w,
        height_hwp=h,
        is_header=hdr,
        paragraphs=[
            ParagraphItem(
                index=0,
                runs=[TextRun(text=text, style=RunStyle(font=font, size_pt=pt, bold=bold, color="#000000"))],
                align=align or ("CENTER" if hdr else "LEFT"),
                in_table=True,
                line_spacing=line_spacing,
            )
        ],
    )


def _plain_banner(idx: int, text: str, font: str, w: int = 47900, h: int = 2400) -> BlockItem:
    return BlockItem(
        kind="table",
        table=TableItem(
            index=idx,
            rows=1,
            cols=1,
            col_widths_hwp=[w],
            row_heights_hwp=[h],
            cells=[_cell(0, 0, text, font=font, pt=16.0, bold=True, w=w, h=h, align="LEFT")],
        ),
    )


def _plain_badge_2col(idx: int, num: str, title: str, font: str, w_total: int = 47893, h: int = 1900) -> BlockItem:
    w0 = 3200
    w1 = max(10000, w_total - w0)
    return BlockItem(
        kind="table",
        table=TableItem(
            index=idx,
            rows=1,
            cols=2,
            col_widths_hwp=[w0, w1],
            row_heights_hwp=[h],
            cells=[
                _cell(0, 0, num, font=font, pt=14.0, bold=True, align="CENTER", w=w0, h=h),
                _cell(0, 1, title, font=font, pt=14.0, bold=True, align="LEFT", w=w1, h=h),
            ],
        ),
    )


def inject_duplicate_human_myeongjo_and_drift(raw_hwpx: bytes) -> bytes:
    """Simulate legacy multi-font/langRef drift (duplicate 휴먼명조 & latin!=hangul) in HWPX."""
    with zipfile.ZipFile(io.BytesIO(raw_hwpx), "r") as zin:
        entries = {n: zin.read(n) for n in zin.namelist()}

    hdr = ET.fromstring(entries["Contents/header.xml"])  # nosemgrep
    for ff in hdr.findall(f".//{_HH_NS}fontface"):
        fonts = list(ff.findall(f"{_HH_NS}font"))
        next_id = max((int(f.attrib.get("id", "0")) for f in fonts), default=-1) + 1
        dup = ET.SubElement(
            ff,
            f"{_HH_NS}font",
            {"id": str(next_id), "face": "휴먼명조", "type": "TTF", "isEmbedded": "0"},
        )
        ET.SubElement(
            dup,
            f"{_HH_NS}typeInfo",
            {
                "familyType": "FCAT_MYUNGJO",
                "weight": "5",
                "proportion": "4",
                "contrast": "0",
                "strokeVariation": "1",
                "armStyle": "1",
                "letterform": "1",
                "midline": "1",
                "xHeight": "1",
            },
        )
        ff.attrib["fontCnt"] = str(len(fonts) + 1)

    for fr in hdr.findall(f".//{_HH_NS}fontRef"):
        fr.attrib["latin"] = "0"
        fr.attrib["symbol"] = "0"

    entries["Contents/header.xml"] = ET.tostring(hdr, encoding="utf-8", xml_declaration=True)
    buf = io.BytesIO()
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(buf, "w") as zout:
        zout.writestr(zipfile.ZipInfo("mimetype", stamp), entries["mimetype"], compress_type=zipfile.ZIP_STORED)
        for name, data in entries.items():
            if name != "mimetype":
                zout.writestr(zipfile.ZipInfo(name, stamp), data, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _strip_table_styles_and_inject_messy_borders(raw_hwpx: bytes, *, page_margin_lr: int | None = None) -> bytes:
    """Replace table borderFills with unstyled solid green/white boxes and optional non-standard margins."""
    with zipfile.ZipFile(io.BytesIO(raw_hwpx), "r") as zin:
        entries = {n: zin.read(n) for n in zin.namelist()}

    hdr = ET.fromstring(entries["Contents/header.xml"])  # nosemgrep
    bfs_el = next((el for el in hdr.iter() if _tag(el) == "borderFills"), None)
    plain_box_id = "21"
    green_hdr_id = "22"
    if bfs_el is not None:
        ids = [int(el.attrib["id"]) for el in bfs_el if _tag(el) == "borderFill" and el.attrib.get("id", "").isdigit()]
        base = max(ids + [20]) + 1
        plain_box_id = str(base)
        green_hdr_id = str(base + 1)

        def _make_bf(bid: str, fill_hex: str) -> ET.Element:
            xml = (
                f'<hh:borderFill {_NS_DECL} id="{bid}" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">'
                '<hh:slash type="NONE" Crooked="0" isCounter="0"/><hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
                '<hh:leftBorder type="SOLID" width="0.25 mm" color="#000000"/>'
                '<hh:rightBorder type="SOLID" width="0.25 mm" color="#000000"/>'
                '<hh:topBorder type="SOLID" width="0.25 mm" color="#000000"/>'
                '<hh:bottomBorder type="SOLID" width="0.25 mm" color="#000000"/>'
                '<hh:diagonal type="NONE" width="0.1 mm" color="#000000"/>'
                f'<hc:fillBrush><hc:winBrush faceColor="{fill_hex}" hatchColor="#999999" alpha="0"/></hc:fillBrush>'
                '</hh:borderFill>'
            )
            return ET.fromstring(xml)  # nosemgrep

        bfs_el.append(_make_bf(plain_box_id, "#FFFFFF"))
        bfs_el.append(_make_bf(green_hdr_id, "#CCFFCC"))
        bfs_el.attrib["itemCnt"] = str(sum(1 for x in bfs_el if _tag(x) == "borderFill"))
    entries["Contents/header.xml"] = ET.tostring(hdr, encoding="utf-8", xml_declaration=True)

    sec = ET.fromstring(entries["Contents/section0.xml"])  # nosemgrep
    if page_margin_lr is not None:
        for el in sec.iter():
            if _tag(el) == "margin":
                el.attrib["left"] = str(page_margin_lr)
                el.attrib["right"] = str(page_margin_lr)

    for tbl in sec.iter():
        if _tag(tbl) != "tbl":
            continue
        is_multi_row = int(tbl.attrib.get("rowCnt", "1")) >= 2
        for tr in tbl:
            if _tag(tr) != "tr":
                continue
            for tc in tr:
                if _tag(tc) != "tc":
                    continue
                is_hdr = tc.attrib.get("header") == "1"
                tc.attrib["borderFillIDRef"] = green_hdr_id if (is_multi_row and is_hdr) else plain_box_id

    entries["Contents/section0.xml"] = ET.tostring(sec, encoding="utf-8", xml_declaration=True)
    buf = io.BytesIO()
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(buf, "w") as zout:
        zout.writestr(zipfile.ZipInfo("mimetype", stamp), entries["mimetype"], compress_type=zipfile.ZIP_STORED)
        for name, data in entries.items():
            if name != "mimetype":
                zout.writestr(zipfile.ZipInfo(name, stamp), data, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def build_demo_documents() -> list[tuple[str, str, bytes]]:
    """Return [(dept_name, filename, hwpx_bytes), ...] for 3 realistic broken submissions."""
    # 1. 기획조정실
    doc1 = DocumentModel(
        filename="01_기획조정실_2027업무보고.hwpx",
        source_format="hwpx",
        blocks=[
            _p(1, "1. 일반현황", "굴림체", 18.0, bold=True, align="LEFT"),
            _p(2, "■  2027년   핵심 경영목표  체계  재정립", "함초롬바탕", 14.0, ratio=95, spacing=-3),
            _p(3, "ㅇ(중장기 경영전략 고도화) '26년 성과지표 점검 결과를  기반으로 성과관리 체계를 전면 개편할예정", "굴림체", 13.0),
            _p(4, "—  핵심과제( KPI ) 정합성 제고 및 분기별  모니터링 체계 구축(2026.12. 기준)", "함초롬바탕", 12.0),
            _p(5, "*  경영회의 보고 후  전 부서  공유 예정", "돋움", 11.0),
            BlockItem(
                kind="table",
                table=TableItem(
                    index=1,
                    rows=3,
                    cols=5,
                    cells=[
                        _cell(0, 0, "구 분", "함초롬돋움", 11.0, bold=True, hdr=True),
                        _cell(0, 1, "계", "함초롬돋움", 11.0, bold=True, hdr=True),
                        _cell(0, 2, "1급", "함초롬돋움", 11.0, bold=True, hdr=True),
                        _cell(0, 3, "2∼3급", "함초롬돋움", 11.0, bold=True, hdr=True),
                        _cell(0, 4, "4급 이하", "함초롬돋움", 11.0, bold=True, hdr=True),
                        _cell(1, 0, "정 원", "함초롬바탕", 11.0),
                        _cell(1, 1, "15", "함초롬바탕", 11.0),
                        _cell(1, 2, "1", "함초롬바탕", 11.0),
                        _cell(1, 3, "5", "함초롬바탕", 11.0),
                        _cell(1, 4, "8", "함초롬바탕", 11.0),  # 1+5+8 = 14 != 15 (intentional warning)
                        _cell(2, 0, "현 원", "함초롬바탕", 11.0),
                        _cell(2, 1, "14", "함초롬바탕", 11.0),
                        _cell(2, 2, "1", "함초롬바탕", 11.0),
                        _cell(2, 3, "5", "함초롬바탕", 11.0),
                        _cell(2, 4, "8", "함초롬바탕", 11.0),
                    ],
                ),
            ),
        ],
    )

    # 2. 재무관리실
    doc2 = DocumentModel(
        filename="02_재무관리실_2027업무보고.hwpx",
        source_format="hwpx",
        blocks=[
            _p(1, "1. 일반현황", "HY헤드라인M", 20.0, align="LEFT"),
            _p(2, "□   전략분야   예산   운용   효율화", "나눔고딕", 14.0),
            _p(3, "o ( AI·디지털 투자 트랙 ) 2026. 12. 3.(금) 기준 1조 2,000억원 배정 및 사업타당성 검증 고도화", "바탕체", 13.0),
            _p(4, "-  협력기업의  자금운용 부담 완화를위한  집행절차 간소화 및 분기 점검 강화", "나눔고딕", 13.0),
            _p(5, "* (예시) 지역 권역별 특화사업 지원예산 별도 편성", "굴림", 10.0),
            BlockItem(
                kind="table",
                table=TableItem(
                    index=1,
                    rows=2,
                    cols=2,
                    cells=[
                        _cell(0, 0, "팀 명", "바탕체", 11.0, bold=True, hdr=True),
                        _cell(0, 1, "업 무 내 용", "바탕체", 11.0, bold=True, hdr=True),
                        _cell(1, 0, "예산총괄팀", "굴림체", 11.0),
                        _cell(1, 1, "• 연간 예산 편성 및 배정계획 수립\n• 분기별 집행률 점검 및 이월 최소화", "굴림체", 11.0),
                    ],
                ),
            ),
        ],
    )

    # 3. 사업총괄처
    doc3 = DocumentModel(
        filename="03_사업총괄처_2027업무보고.hwpx",
        source_format="hwpx",
        blocks=[
            _p(1, "1. 일반현황", "HY헤드라인M", 20.0, align="LEFT"),
            _p(2, "□\u3000현장밀착형\u3000권역별\u3000업무혁신\u3000지원", "맑은 고딕", 15.0, bold=True),
            _p(3, "○ (지역거점 협업 네트워크)\t전국 거점센터와  본사 간  데이터 기반 연계 지원 체계 구축", "휴먼명조", 14.0, ratio=97),
            _p(4, "-현장 애로사항을 신속히 해소할수있도록 월간 핫라인 운영", "휴먼명조", 13.0),
            _p(5, "*  지방자치단체 협력 매칭 사업 협의 결과 반영", "함초롬바탕", 12.0),
        ],
    )

    return [
        ("기획조정실", doc1.filename, build_canonical_hwpx(doc1, title="기획조정실")),
        ("재무관리실", doc2.filename, build_canonical_hwpx(doc2, title="재무관리실")),
        ("사업총괄처", doc3.filename, build_canonical_hwpx(doc3, title="사업총괄처")),
    ]


def _dept_fixture_map() -> dict[str, dict]:
    return {
        "기획조정실": {
            "hc_total": ("32", "2", "11", "19"),
            "teams": [("기획팀", "11", "1", "4", "6"), ("예산팀", "11", "1", "4", "6"), ("성과팀", "10", "0", "3", "7")],
            "callout": "※ 중장기 전략과 예산·성과 연계를 통해 전사 실행력을 높이는 핵심 조율 부서임",
            "strip1": "1. ’27년 전략·예산·성과 통합관리 체계 고도화",
            "strip2": "2. 대외 평가 선제 대응 및 성과지표 정교화",
            "strip3": "3. 디지털 기반 통합 보고·데이터 연계 플랫폼 구축",
            "tasks": [
                ("1", "AI 전략예산 별도 풀링", "’27.1월∼12월", "280", "예산팀"),
                ("2", "핵심성과지표(KPI) 고도화", "’27.2월∼11월", "45", "성과팀"),
                ("3", "통합 보고 플랫폼 구축", "’27.3월∼10월", "110", "기획팀"),
                ("4", "권역 균형성장 지수 적용", "’27.1월∼12월", "65", "기획팀"),
            ],
        },
        "재무관리실": {
            "hc_total": ("24", "1", "8", "15"),
            "teams": [("자금운용팀", "9", "1", "3", "5"), ("회계결산팀", "8", "0", "3", "5"), ("지출심사팀", "7", "0", "2", "5")],
            "callout": "※ 유동성 스트레스 테스트와 결산 자동화로 재무 건전성을 지키는 재무 관리 부서임",
            "strip1": "1. 유동성 상시 모니터링 및 자금 조달·운용 최적화",
            "strip2": "2. 결산·감사 대응 자동화 및 지출 증빙 투명화",
            "strip3": "3. 중장기 재무위험 조기경보 지표 운영",
            "tasks": [
                ("1", "유동성 스트레스 테스트 상시화", "’27.1월∼12월", "55", "자금운용팀"),
                ("2", "결산 증빙 자동 검증", "’27.2월∼9월", "90", "회계결산팀"),
                ("3", "여유자금 포트폴리오 다변화", "’27.1월∼12월", "35", "자금운용팀"),
                ("4", "계약·지출 사전 점검 강화", "’27.3월∼12월", "40", "지출심사팀"),
            ],
        },
        "홍보소통실": {
            "hc_total": ("18", "1", "6", "11"),
            "teams": [("언론홍보팀", "6", "1", "2", "3"), ("디지털소통팀", "6", "0", "2", "4"), ("대외협력팀", "6", "0", "2", "4")],
            "callout": "※ 정책 수요자가 이해하기 쉬운 데이터 스토리텔링으로 대국민 소통 접점을 넓힘",
            "strip1": "1. 수요자 중심 통합 소통 캠페인 및 콘텐츠 고도화",
            "strip2": "2. 디지털 미디어·현장 간담회 쌍방향 피드백 강화",
            "strip3": "3. 위기대응 매뉴얼 상시 점검 및 보도 대응 신속화",
            "tasks": [
                ("1", "통합 브랜드 캠페인 전개", "’27.1월∼12월", "120", "디지털소통팀"),
                ("2", "언론·보도 대응 핫라인", "’27.1월∼12월", "40", "언론홍보팀"),
                ("3", "현장 고객 사례 아카이브", "’27.3월∼11월", "60", "대외협력팀"),
                ("4", "모바일 알림 리포트 배포", "’27.4월∼12월", "30", "디지털소통팀"),
            ],
        },
        "경영지원실": {
            "hc_total": ("26", "1", "9", "16"),
            "teams": [("총무인사팀", "10", "1", "3", "6"), ("시설안전팀", "8", "0", "3", "5"), ("교육지원팀", "8", "0", "3", "5")],
            "callout": "※ 근무환경 안전관리와 역량 중심 인력 배치로 전사 지원 기반을 안정화함",
            "strip1": "1. 안전보건 점검 정례화 및 친환경 청사 운영",
            "strip2": "2. 직무역량 기반 교육과정 확대 및 업무환경 개선",
            "strip3": "3. 전자행정·문서보존 표준화 추진",
            "tasks": [
                ("1", "사옥 시설·안전 정밀 점검", "’27.1월∼12월", "95", "시설안전팀"),
                ("2", "실무 직무교육 아카데미", "’27.2월∼11월", "70", "교육지원팀"),
                ("3", "문서 표준화 및 전자화", "’27.3월∼10월", "50", "총무인사팀"),
                ("4", "유연근무 지원 인프라 개선", "’27.1월∼8월", "45", "총무인사팀"),
            ],
        },
        "데이터전략실": {
            "hc_total": ("20", "1", "7", "12"),
            "teams": [("데이터기획팀", "7", "1", "2", "4"), ("분석모델팀", "7", "0", "3", "4"), ("품질관리팀", "6", "0", "2", "4")],
            "callout": "※ 표준 데이터 카탈로그와 품질 검증 체계로 전사 데이터 신뢰도를 제고함",
            "strip1": "1. 기관 표준 메타데이터·데이터 카탈로그 정비",
            "strip2": "2. 업무자동화·분석 모델 현장 적용 확대",
            "strip3": "3. 개인정보 비식별화 및 데이터 품질 상시 점검",
            "tasks": [
                ("1", "표준 데이터 카탈로그 구축", "’27.1월∼10월", "130", "데이터기획팀"),
                ("2", "수요예측 분석모델 고도화", "’27.2월∼11월", "85", "분석모델팀"),
                ("3", "데이터 품질 자동 점검", "’27.1월∼12월", "55", "품질관리팀"),
                ("4", "가명정보 결합·안전 점검", "’27.3월∼12월", "40", "품질관리팀"),
            ],
        },
        "정보보안실": {
            "hc_total": ("16", "1", "5", "10"),
            "teams": [("보안관제팀", "6", "1", "2", "3"), ("인프라보안팀", "5", "0", "2", "3"), ("개인정보팀", "5", "0", "1", "4")],
            "callout": "※ 24시간 침해사고 예방 관제와 제로트러스트 기반 인증 체계로 정보자산을 보호함",
            "strip1": "1. AI 기반 이상징후 탐지 및 보안관제 고도화",
            "strip2": "2. 제로트러스트 접근통제 단계적 적용",
            "strip3": "3. 개인정보 관리수준 진단 및 모의훈련 정례화",
            "tasks": [
                ("1", "보안관제 자동탐지 고도화", "’27.1월∼12월", "140", "보안관제팀"),
                ("2", "제로트러스트 인증 도입", "’27.2월∼11월", "110", "인프라보안팀"),
                ("3", "전직원 보안 모의훈련", "’27.4월∼10월", "35", "개인정보팀"),
                ("4", "클라우드 취약점 상시 점검", "’27.1월∼12월", "60", "인프라보안팀"),
            ],
        },
    }


def _build_org_and_tasks_tables(
    dept_data: dict,
    *,
    next_t,
    font_tbl: str = "바탕체",
    pt_tbl: float = 9.5,
    table_ls: int = 130,
    org_col_w: list[int] | None = None,
    org_row_h: list[int] | None = None,
    task_col_w: list[int] | None = None,
    task_row_h: list[int] | None = None,
) -> tuple[BlockItem, BlockItem]:
    org_w = org_col_w or [7141, 11103, 7407, 7414, 7414, 7414]
    org_h = org_row_h or [1650, 1450, 1450, 1450, 1450]
    t1_cells = [
        _cell(0, 0, "구분", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="RIGHT", w=org_w[0], h=org_h[0], line_spacing=table_ls),
        _cell(0, 1, "계 / 팀명", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="LEFT", w=org_w[1], h=org_h[0], line_spacing=table_ls),
        _cell(0, 2, "계", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=org_w[2], h=org_h[0], line_spacing=table_ls),
        _cell(0, 3, "1급", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=org_w[3], h=org_h[0], line_spacing=table_ls),
        _cell(0, 4, "2~3급", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=org_w[4], h=org_h[0], line_spacing=table_ls),
        _cell(0, 5, "4급 이하", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=org_w[5], h=org_h[0], line_spacing=table_ls),
        _cell(1, 0, "정원", font=font_tbl, pt=pt_tbl, bold=True, align="LEFT", w=org_w[0], h=org_h[1], line_spacing=table_ls),
        _cell(1, 1, "총 계", font=font_tbl, pt=pt_tbl, bold=True, align="CENTER", w=org_w[1], h=org_h[1], line_spacing=table_ls),
        _cell(1, 2, dept_data["hc_total"][0], font=font_tbl, pt=pt_tbl, align="RIGHT", w=org_w[2], h=org_h[1], line_spacing=table_ls),
        _cell(1, 3, dept_data["hc_total"][1], font=font_tbl, pt=pt_tbl, align="RIGHT", w=org_w[3], h=org_h[1], line_spacing=table_ls),
        _cell(1, 4, dept_data["hc_total"][2], font=font_tbl, pt=pt_tbl, align="RIGHT", w=org_w[4], h=org_h[1], line_spacing=table_ls),
        _cell(1, 5, dept_data["hc_total"][3], font=font_tbl, pt=pt_tbl, align="RIGHT", w=org_w[5], h=org_h[1], line_spacing=table_ls),
    ]
    team_count = len(dept_data["teams"])
    for ti, (tname, tot, g1, g2, g3) in enumerate(dept_data["teams"]):
        r = 2 + ti
        rh = org_h[r] if r < len(org_h) else 1450
        if ti == 0:
            t1_cells.append(_cell(r, 0, "현원", font=font_tbl, pt=pt_tbl, bold=True, align="CENTER", rs=team_count, w=org_w[0], h=rh * team_count, line_spacing=table_ls))
        t1_cells.extend([
            _cell(r, 1, tname, font=font_tbl, pt=pt_tbl, align="LEFT", w=org_w[1], h=rh, line_spacing=table_ls),
            _cell(r, 2, tot, font=font_tbl, pt=pt_tbl, align="CENTER", w=org_w[2], h=rh, line_spacing=table_ls),
            _cell(r, 3, g1, font=font_tbl, pt=pt_tbl, align="CENTER", w=org_w[3], h=rh, line_spacing=table_ls),
            _cell(r, 4, g2, font=font_tbl, pt=pt_tbl, align="CENTER", w=org_w[4], h=rh, line_spacing=table_ls),
            _cell(r, 5, g3, font=font_tbl, pt=pt_tbl, align="CENTER", w=org_w[5], h=rh, line_spacing=table_ls),
        ])
    t_org = BlockItem(
        kind="table",
        table=TableItem(
            index=next_t(),
            rows=2 + team_count,
            cols=6,
            col_widths_hwp=org_w,
            row_heights_hwp=org_h[: 2 + team_count],
            cells=t1_cells,
        ),
    )

    tk_w = task_col_w or [4500, 19865, 6800, 7400, 8200]
    tk_h = task_row_h or [1650, 1450, 1450, 1450, 1450]
    t2_cells = [
        _cell(0, 0, "연번", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=tk_w[0], h=tk_h[0], line_spacing=table_ls),
        _cell(0, 1, "세부 추진과제(2026~2027)", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="LEFT", w=tk_w[1], h=tk_h[0], line_spacing=table_ls),
        _cell(0, 2, "추진 일정", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=tk_w[2], h=tk_h[0], line_spacing=table_ls),
        _cell(0, 3, "소요 예산", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=tk_w[3], h=tk_h[0], line_spacing=table_ls),
        _cell(0, 4, "담당 팀", font=font_tbl, pt=pt_tbl, bold=True, hdr=True, align="CENTER", w=tk_w[4], h=tk_h[0], line_spacing=table_ls),
    ]
    for ri, (no, task, sched, budget, team) in enumerate(dept_data["tasks"], 1):
        rh = tk_h[ri] if ri < len(tk_h) else 1450
        t2_cells.extend([
            _cell(ri, 0, no, font=font_tbl, pt=pt_tbl, align="CENTER", w=tk_w[0], h=rh, line_spacing=table_ls),
            _cell(ri, 1, f"■ {task}", font=font_tbl, pt=pt_tbl, align="LEFT", w=tk_w[1], h=rh, line_spacing=table_ls),
            _cell(ri, 2, sched, font=font_tbl, pt=pt_tbl, align="CENTER", w=tk_w[2], h=rh, line_spacing=table_ls),
            _cell(ri, 3, f"{budget}억원", font=font_tbl, pt=pt_tbl, align="RIGHT", w=tk_w[3], h=rh, line_spacing=table_ls),
            _cell(ri, 4, team, font=font_tbl, pt=pt_tbl, align="CENTER", w=tk_w[4], h=rh, line_spacing=table_ls),
        ])
    t_tasks = BlockItem(
        kind="table",
        table=TableItem(
            index=next_t(),
            rows=1 + len(dept_data["tasks"]),
            cols=5,
            col_widths_hwp=tk_w,
            row_heights_hwp=tk_h[: 1 + len(dept_data["tasks"])],
            cells=t2_cells,
        ),
    )
    return t_org, t_tasks


def build_chaos_01_prose_and_table() -> tuple[str, str, bytes]:
    """기획조정실: 서술형/경어체 문체 + 비규격 글머리(▶/1)/●) + 장문 + 비표준 표."""
    d = _dept_fixture_map()["기획조정실"]
    blocks: list[BlockItem] = []
    p_seq, t_seq = [0], [0]

    def add_p(text: str, font: str = "나눔고딕", pt: float = 13.0, **kw) -> None:
        p_seq[0] += 1
        blocks.append(_p(p_seq[0], text, font, pt, **kw))

    def next_t() -> int:
        t_seq[0] += 1
        return t_seq[0]

    t_org, t_tasks = _build_org_and_tasks_tables(d, next_t=next_t, font_tbl="바탕체", pt_tbl=9.5, table_ls=145)
    blocks.append(_plain_banner(next_t(), "1. 일반현황", "굴림체"))
    blocks.append(_plain_badge_2col(next_t(), "1", "조직 현황", "굴림체"))
    blocks.append(t_org)

    blocks.append(_plain_banner(next_t(), "2. ’26년 업무추진 성과 및 반성", "나눔고딕"))
    add_p("▶ ’26년 경영목표 달성 및 전략재원 구조개편 기반을 확립하였습니다.", "굴림체", 13.5, bold=True)
    add_p("1) 전사 20개 본부·부서의 핵심과제 84건에 대해 예산 연계율 98.4%를 달성하였고 전년도 지적사항 이행점검 체계까지 완비하였습니다.", "나눔고딕", 13.5)
    add_p("● 관행적 소액 지원 예산을 디지털·혁신 분야 중심으로 과감하게 재편하고 있습니다.", "바탕체", 13.0)
    add_p("* ’26년 결산 및 감사 지적사항은 전건 시정조치를 완료했습니다.", "돋움", 11.0)
    add_p("▸ 계량지표의 선제 관리 및 예산 집행률 편차 보완이 필요합니다.", "나눔고딕", 13.5, bold=True)
    add_p("기획조정실은 주요 계량지표 18개 전원 목표치 103%를 조기 달성하였으며 앞으로도 현장 중심의 분기별 성과점검 회의를 정례화하여 예산 불용액을 최소화할 수 있도록 다각적인 재정 점검을 추진할 예정입니다.", "굴림체", 13.5)

    blocks.append(_plain_banner(next_t(), "3. ’27년 주요업무 추진계획", "나눔고딕"))
    blocks.append(_plain_banner(next_t(), d["callout"], "돋움", h=1800))
    blocks.append(_plain_banner(next_t(), d["strip1"], "나눔고딕", h=1900))
    add_p("◆ 미래 성장동력 집중 투자를 위해 예산·성과 연동체계를 재설계하겠습니다.", "굴림체", 13.5, bold=True)
    add_p("2) (현황·문제점) 신규 수요가 급증하고 있음에도 기존 경직적 예산배분 구조로 인해 적기 재원 투입에 한계가 있습니다.", "나눔고딕", 13.5)
    add_p("▶ (개선방안) 전략재원 280억원을 별도 풀링하고 분기별 성과연동 탄력 재배정 원칙을 전면 적용해 나갈 계획입니다.", "나눔고딕", 13.5)

    blocks.append(_plain_banner(next_t(), d["strip2"], "굴림체", h=1900))
    add_p("3) (추진방안) 부서별 핵심성과지표(KPI)를 전면 재정비하고 월간 점검회의를 상시 운영할 예정입니다.", "바탕체", 13.5)

    blocks.append(_plain_banner(next_t(), d["strip3"], "굴림체", h=1900))
    add_p("4) (추진내용) 전 부서 업무보고 실시간 데이터 연계를 통해 중복 보고를 폐지하고 분석 정확도를 높이겠습니다.", "굴림체", 13.5)
    add_p("【 ’27년 세부 추진과제 및 소요예산 】", "바탕체", 11.0, bold=True, align="CENTER")
    add_p("(단위 : 억원)", "바탕체", 10.0, align="RIGHT")
    blocks.append(t_tasks)

    blocks.append(_plain_banner(next_t(), "4. 주요 현안사항", "굴림체"))
    add_p("▶ (외부 지적 개선) 반기별 합동 이행점검을 정례화하여 지적사항을 조기에 완결하겠습니다.", "나눔고딕", 13.5)
    add_p("▸ (부서 건의사항) 현장 점검 인력 보강 소요를 반영한 경상경비 탄력 운용방안의 검토가 필요합니다.", "굴림체", 13.5)

    doc = DocumentModel(filename="chaos_01_기획조정실.hwpx", source_format="hwpx", blocks=blocks)
    raw = _strip_table_styles_and_inject_messy_borders(build_canonical_hwpx(doc, title="기획조정실", font_compat_mode="modern_ttf"))
    return "기획조정실", "chaos_01_기획조정실.hwpx", raw


def build_chaos_02_linespacing_and_table() -> tuple[str, str, bytes]:
    """재무관리실: 줄간격(105~260%) 혼용 + 중복 빈줄 + 표 행높이·디자인 불일치."""
    d = _dept_fixture_map()["재무관리실"]
    rng = random.Random(202702)
    ls_cycle = [105, 185, 225, 120, 260, 195]
    blocks: list[BlockItem] = []
    p_seq, t_seq = [0], [0]

    def add_p(text: str, font: str, pt: float, **kw) -> None:
        p_seq[0] += 1
        ls = kw.pop("line_spacing", ls_cycle[p_seq[0] % len(ls_cycle)])
        blocks.append(_p(p_seq[0], text, font, pt, line_spacing=ls, **kw))

    def add_sp_chaos(count: int) -> None:
        for _ in range(count):
            p_seq[0] += 1
            blocks.append(_sp(p_seq[0], pt=float(rng.choice([6, 12, 18])), font="함초롬바탕", line_spacing=rng.choice([110, 180, 240])))

    def next_t() -> int:
        t_seq[0] += 1
        return t_seq[0]

    t_org, t_tasks = _build_org_and_tasks_tables(
        d,
        next_t=next_t,
        font_tbl="굴림체",
        pt_tbl=10.0,
        table_ls=195,
        org_row_h=[650, 3200, 1100, 4600, 1100],
        task_row_h=[700, 3400, 1100, 4500, 1200],
    )
    blocks.append(_plain_banner(next_t(), "1. 일반현황", "굴림체"))
    add_sp_chaos(3)
    blocks.append(_plain_badge_2col(next_t(), "1", "조직 현황", "돋움"))
    blocks.append(t_org)
    add_sp_chaos(3)

    blocks.append(_plain_banner(next_t(), "2. ’26년 업무추진 성과 및 반성", "나눔고딕"))
    add_p("■ 자금유동성 조기경보 지표 구축 및 유휴자금 수익률 개선", "굴림체", 14.0)
    add_sp_chaos(2)
    add_p("ㅇ (운용실적) 단기 여유자금 탄력 운용으로 이자수익 14% 증가", "함초롬바탕", 13.5)
    add_p("- 결제 주기별 적정 시재 유지 및 유동성 비율 125% 이상 확보", "바탕체", 13.5)
    add_p("* 월간 자금수지 점검회의 정례화(총 12회)", "돋움", 11.0)

    blocks.append(_plain_banner(next_t(), "3. ’27년 주요업무 추진계획", "돋움"))
    blocks.append(_plain_banner(next_t(), d["callout"], "함초롬바탕", h=2400))
    blocks.append(_plain_banner(next_t(), d["strip1"], "굴림체", h=2200))
    add_p("□ 자금수지 스트레스 테스트 주기 단축(분기→월간)", "나눔고딕", 14.5)
    add_p("ㅇ (대응체계) 금리 변동 시나리오별 비상 유동성 한도 사전 점검", "함초롬바탕", 14.0)
    add_p("- 일일 자금집행 모니터링 대시보드 가동", "굴림체", 13.5)
    blocks.append(_plain_banner(next_t(), d["strip2"], "돋움", h=1200))
    add_p("□ 결산 증빙 디지털 검증 범위 확대", "굴림체", 14.5)
    blocks.append(_plain_banner(next_t(), d["strip3"], "나눔고딕", h=1900))
    add_p("【 ’27년 세부 추진과제 및 소요예산 】", "굴림체", 10.5, bold=True, align="CENTER")
    add_p("(단위 : 억원)", "굴림체", 9.5, align="RIGHT")
    blocks.append(t_tasks)

    blocks.append(_plain_banner(next_t(), "4. 주요 현안사항", "함초롬바탕"))
    add_p("□ (현안과제) 외부 감사 대비 회계증빙 표준 매뉴얼 개정", "굴림체", 14.0)

    doc = DocumentModel(filename="chaos_02_재무관리실.hwpx", source_format="hwpx", blocks=blocks)
    raw = _strip_table_styles_and_inject_messy_borders(build_canonical_hwpx(doc, title="재무관리실", font_compat_mode="modern_ttf"))
    return "재무관리실", "chaos_02_재무관리실.hwpx", raw


def build_chaos_03_width_and_table() -> tuple[str, str, bytes]:
    """홍보소통실: 12mm 여백·54000 과폭 표·장평/자간 찌그러짐·중복 휴먼명조."""
    d = _dept_fixture_map()["홍보소통실"]
    blocks: list[BlockItem] = []
    p_seq, t_seq = [0], [0]

    def add_p(text: str, font: str, pt: float, **kw) -> None:
        p_seq[0] += 1
        blocks.append(_p(p_seq[0], text, font, pt, **kw))

    def next_t() -> int:
        t_seq[0] += 1
        return t_seq[0]

    wide_org_w = [8200, 12800, 8250, 8250, 8250, 8250]  # sum=54000 (overflows standard A4)
    wide_task_w = [5200, 23200, 7800, 8600, 9200]       # sum=54000
    t_org, t_tasks = _build_org_and_tasks_tables(d, next_t=next_t, font_tbl="맑은 고딕", pt_tbl=11.0, table_ls=140, org_col_w=wide_org_w, task_col_w=wide_task_w)

    blocks.append(_plain_banner(next_t(), "1. 일반현황", "함초롬돋움", w=54000))
    blocks.append(_plain_badge_2col(next_t(), "1", "조직 현황", "함초롬돋움", w_total=54000))
    blocks.append(t_org)

    blocks.append(_plain_banner(next_t(), "2. ’26년 업무추진 성과 및 반성", "함초롬돋움", w=54000))
    add_p("□ 수요자 맞춤형 디지털 홍보 콘텐츠 제작 및 확산 성과 달성", "한양신명조", 14.0, ratio=92, spacing=-4, line_spacing=180)
    add_p("ㅇ (성과요약) 핵심 정책 브리핑 및 카드뉴스 누적 도달 240만건 돌파", "함초롬바탕", 13.0, ratio=94, spacing=-3, line_spacing=175)
    add_p("- 지역 현장 우수사례 발굴·보도 48건 추진", "돋움", 13.0, ratio=95, spacing=-2, line_spacing=170)

    blocks.append(_plain_banner(next_t(), "3. ’27년 주요업무 추진계획", "함초롬돋움", w=54000))
    blocks.append(_plain_banner(next_t(), d["callout"], "함초롬바탕", w=54000, h=1900))
    blocks.append(_plain_banner(next_t(), d["strip1"], "함초롬돋움", w=54000, h=1900))
    add_p("□ 통합 브랜드 스토리라인 정립 및 미디어 채널별 맞춤 배포", "굴림체", 14.0, ratio=95, spacing=-3)
    blocks.append(_plain_banner(next_t(), d["strip2"], "함초롬돋움", w=54000, h=1900))
    blocks.append(_plain_banner(next_t(), d["strip3"], "함초롬돋움", w=54000, h=1900))
    add_p("【 ’27년 세부 추진과제 및 소요예산 】", "돋움", 11.0, bold=True, align="CENTER")
    add_p("(단위 : 억원)", "돋움", 10.0, align="RIGHT")
    blocks.append(t_tasks)

    blocks.append(_plain_banner(next_t(), "4. 주요 현안사항", "함초롬돋움", w=54000))
    add_p("□ (현안) 디지털 홍보 채널 통합 성과지표(KPI) 재정비 추진", "함초롬바탕", 13.5, ratio=95, spacing=-3)

    doc = DocumentModel(filename="chaos_03_홍보소통실.hwpx", source_format="hwpx", blocks=blocks)
    raw = _strip_table_styles_and_inject_messy_borders(
        build_canonical_hwpx(doc, title="홍보소통실", font_compat_mode="modern_ttf"),
        page_margin_lr=3402,  # 12mm narrow margin -> 52724 content width
    )
    raw = inject_duplicate_human_myeongjo_and_drift(raw)
    return "홍보소통실", "chaos_03_홍보소통실.hwpx", raw


def build_chaos_3dept_documents() -> list[tuple[str, str, bytes]]:
    """Return 3 shuffled extreme-chaos department .hwpx tuples."""
    return [
        build_chaos_03_width_and_table(),
        build_chaos_02_linespacing_and_table(),
        build_chaos_01_prose_and_table(),
    ]


def build_division_demo_documents() -> list[tuple[str, str, bytes]]:
    """Return 6 shuffled broken department .hwpx documents matching planning_hq org order."""
    fixtures = _dept_fixture_map()
    builders = {
        "기획조정실": build_chaos_01_prose_and_table,
        "재무관리실": build_chaos_02_linespacing_and_table,
        "홍보소통실": build_chaos_03_width_and_table,
    }
    out: list[tuple[str, str, bytes]] = []
    for dept in SHUFFLED_DIVISION_ORDER:
        if dept in builders:
            out.append(builders[dept]())
            continue
        d = fixtures[dept]
        t_seq = [0]

        def next_t() -> int:
            t_seq[0] += 1
            return t_seq[0]

        t_org, t_tasks = _build_org_and_tasks_tables(d, next_t=next_t, font_tbl="함초롬돋움", pt_tbl=10.0)
        blocks: list[BlockItem] = [
            _plain_banner(next_t(), "1. 일반현황", "굴림체"),
            _plain_badge_2col(next_t(), "1", "조직 현황", "함초롬바탕"),
            t_org,
            _plain_banner(next_t(), "2. ’26년 업무추진 성과 및 반성", "나눔고딕"),
            _p(1, f"■ {dept} ’26년 핵심사업 목표를 조기 달성하였습니다.", "함초롬바탕", 14.0, ratio=96, spacing=-2),
            _p(2, "ㅇ(주요성과) 전담팀 협업 체계를 고도화하고 현장 점검을 강화했습니다.", "굴림체", 13.5),
            _p(3, "- 월간 성과점검 회의를 통해 세부지표 이행률을 96%까지 개선", "바탕체", 13.0),
            _plain_banner(next_t(), "3. ’27년 주요업무 추진계획", "돋움"),
            _plain_banner(next_t(), d["callout"], "함초롬바탕", h=1800),
            _plain_banner(next_t(), d["strip1"], "굴림체", h=1900),
            _p(4, f"□ {dept} ’27년 핵심 추진과제 이행 체계를 확립하겠음", "나눔고딕", 14.5),
            _p(5, "【 ’27년 세부 추진과제 및 소요예산 】", "바탕체", 11.0, bold=True, align="CENTER"),
            _p(6, "(단위 : 억원)", "바탕체", 10.0, align="RIGHT"),
            t_tasks,
            _plain_banner(next_t(), "4. 주요 현안사항", "굴림체"),
            _p(7, "□ (현안과제) 부서 간 연계 협업과제 일정 조율 및 예산 적기 집행", "함초롬바탕", 14.0),
        ]
        fname = f"2027업무보고_{dept}.hwpx"
        raw = build_canonical_hwpx(DocumentModel(filename=fname, source_format="hwpx", blocks=blocks), title=dept, font_compat_mode="modern_ttf")
        if dept == "정보보안실":
            raw = inject_duplicate_human_myeongjo_and_drift(raw)
        out.append((dept, fname, raw))
    return out


def write_demo_samples(out_dir: Path | None = None) -> list[Path]:
    target = out_dir or (ROOT / "outputs" / "demo_samples")
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for _dept, fname, raw in build_demo_documents():
        p = target / fname
        p.write_bytes(raw)
        written.append(p)
    return written


if __name__ == "__main__":
    paths = write_demo_samples()
    for p in paths:
        print(f"Wrote {p} ({p.stat().st_size} bytes)")

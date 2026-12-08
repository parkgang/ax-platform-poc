"""Docling PDF 파싱 (레이아웃·표 구조·OCR) + 한글 PDF 대응.

[한글 PDF 에서 자주 생기는 문제와 대응]

1. 텍스트 레이어가 깨진 PDF
   HWP·일부 워드프로세서가 만든 PDF 는 폰트의 ToUnicode 매핑이 빠져 있어서
   텍스트를 뽑으면 (cid:1234), U+FFFD(�), 사설 영역(PUA) 문자, 낱자모(ㅎㅏㄴ)가 나온다.
   → 2단계로 막는다.
     a. Docling replace_broken_text_layer: 페이지 단위로 깨진 텍스트 레이어를 OCR 로 대체.
        다만 판정 기준이 GLYPH<..>, /G12 같은 라틴 계열 패턴 위주라 한글 깨짐은 놓친다.
     b. 문서 단위 품질 검사(이 파일): 깨진 글자 비율을 재서 기준을 넘으면
        전체 페이지 OCR(OcrMode.FULL_PAGE)로 다시 파싱하고 더 나은 쪽을 쓴다 (OCR_FALLBACK*).

2. 스캔본(이미지 PDF)
   Docling 은 do_ocr=True 면 텍스트 레이어가 없는 비트맵 영역만 OCR 한다.
   OCR 엔진은 한국어 모델을 지원하는 EasyOCR(ko, en)을 쓴다.

3. 유니코드 정규화(NFD/NFC)
   macOS 에서 만든 PDF·파일명은 한글이 자모 분리형(NFD)으로 들어 있는 경우가 있다.
   NFD 로 저장하면 사용자가 입력한 NFC 질의와 글자 단위로 일치하지 않으므로
   청크 텍스트와 파일명은 항상 NFC 로 정규화한다 (chunk_service / DAG).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from app import config
from app.errors import PermanentError

logger = logging.getLogger(__name__)

# 텍스트 레이어가 깨졌을 때 나오는 패턴: (cid:123), /uniAC00, glyph<...>
_BROKEN_GLYPH = re.compile(r"\(cid:\d+\)|/uni[0-9A-Fa-f]{4}|glyph<[^>]{0,40}>")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _is_bad_char(ch: str) -> bool:
    code = ord(ch)
    if ch == "�":  # 대체 문자 �
        return True
    if 0xE000 <= code <= 0xF8FF:  # 사설 영역(PUA): 폰트 내부 코드가 그대로 나온 경우
        return True
    if 0x1100 <= code <= 0x11FF or 0x3130 <= code <= 0x318F:
        # NFC 정규화 후에도 남은 낱자모 → 음절 조합이 깨진 텍스트
        # ("ㄱ." 같은 목록 기호도 여기에 걸리지만 소량이라 비율에 거의 영향이 없다)
        return True
    return unicodedata.category(ch) in ("Cc", "Co", "Cs", "Cn")


@dataclass
class TextQuality:
    chars: int  # 공백 제외 글자 수
    bad_ratio: float  # 깨진 글자 비율
    chars_per_page: float

    @property
    def score(self) -> float:
        """두 파싱 결과 중 어느 쪽이 나은지 비교할 때 쓰는 점수 (정상 글자 수/페이지)."""
        return self.chars_per_page * (1 - self.bad_ratio)

    def as_dict(self) -> dict:
        return {
            "chars": self.chars,
            "bad_ratio": round(self.bad_ratio, 4),
            "chars_per_page": round(self.chars_per_page, 1),
        }


def measure_quality(text: str, page_count: int) -> TextQuality:
    text = nfc(text)
    broken_glyphs = len(_BROKEN_GLYPH.findall(text))
    chars = [c for c in _BROKEN_GLYPH.sub("", text) if not c.isspace()]
    bad = sum(1 for c in chars if _is_bad_char(c)) + broken_glyphs
    total = len(chars) + broken_glyphs
    return TextQuality(
        chars=len(chars),
        bad_ratio=bad / total if total else 1.0,
        chars_per_page=len(chars) / max(page_count, 1),
    )


def document_text(document) -> str:
    """품질 측정용 전체 텍스트 (본문 + 표 셀)."""
    parts = [item.text for item in document.texts if getattr(item, "text", None)]
    for table in document.tables:
        parts.extend(cell.text for cell in table.data.table_cells if cell.text)
    return "\n".join(parts)


@dataclass
class ParseResult:
    document: object  # docling_core DoclingDocument
    page_count: int
    ocr_mode: str  # text_layer / full_page_ocr
    quality: dict


class PdfParser:
    """Worker 프로세스당 1개. 모델 로딩 비용이 커서 converter 를 한 번 만들고 재사용한다."""

    def __init__(self) -> None:
        self._converters: dict[bool, object] = {}

    def _converter(self, force_full_page_ocr: bool):
        if force_full_page_ocr in self._converters:
            return self._converters[force_full_page_ocr]

        from docling.datamodel.accelerator_options import (
            AcceleratorDevice,
            AcceleratorOptions,
        )
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            EasyOcrOptions,
            OcrMode,
            PdfPipelineOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption

        options = PdfPipelineOptions(
            # 이미지 빌드 때 받아 둔 모델 (런타임 다운로드 X)
            artifacts_path=config.DOCLING_ARTIFACTS_PATH,
            do_ocr=True,
            ocr_options=EasyOcrOptions(
                lang=config.OCR_LANGS,
                # FULL_PAGE: 텍스트 레이어를 무시하고 페이지 전체를 OCR (한글 깨짐 fallback 용)
                # DEFAULT  : 텍스트 레이어가 없는 영역(스캔 이미지 등)만 OCR
                mode=OcrMode.FULL_PAGE if force_full_page_ocr else OcrMode.DEFAULT,
                replace_broken_text_layer=True,
                download_enabled=False,
            ),
            # 표 구조(행/열) 인식 → 영수증·강의계획서 표가 한 줄로 뭉개지지 않게
            do_table_structure=True,
            # CUDA 가 있으면 GPU, 없으면 CPU
            accelerator_options=AcceleratorOptions(
                device=AcceleratorDevice.AUTO, num_threads=config.DOCLING_THREADS
            ),
        )
        converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
        )
        converter.initialize_pipeline(InputFormat.PDF)  # 모델을 미리 올려 둔다
        self._converters[force_full_page_ocr] = converter
        return converter

    def warm_up(self) -> None:
        """Worker 시작 시 모델을 올려서 모델 누락 같은 문제를 첫 작업 전에 드러낸다."""
        self._converter(force_full_page_ocr=False)

    def _convert(self, path: Path, force_full_page_ocr: bool):
        from docling.datamodel.base_models import ConversionStatus

        result = self._converter(force_full_page_ocr).convert(path, raises_on_error=False)
        if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
            errors = "; ".join(e.error_message for e in result.errors) or str(result.status)
            raise PermanentError(f"PDF 변환 실패 ({result.status}): {errors}")
        if result.status == ConversionStatus.PARTIAL_SUCCESS:
            logger.warning("일부 페이지 변환 실패: %s", [e.error_message for e in result.errors])
        document = result.document
        page_count = len(document.pages)
        quality = measure_quality(document_text(document), page_count)
        return document, page_count, quality

    def parse(self, path: Path) -> ParseResult:
        document, page_count, quality = self._convert(path, force_full_page_ocr=False)
        mode = "text_layer"

        needs_ocr = (
            quality.bad_ratio > config.OCR_FALLBACK_BAD_RATIO
            or quality.chars_per_page < config.OCR_FALLBACK_MIN_CHARS_PER_PAGE
        )
        if config.OCR_FALLBACK and needs_ocr:
            logger.info("텍스트 품질 낮음 %s → 전체 페이지 OCR 로 재파싱", quality.as_dict())
            ocr_document, ocr_pages, ocr_quality = self._convert(path, force_full_page_ocr=True)
            logger.info("전체 페이지 OCR 결과 %s", ocr_quality.as_dict())
            if ocr_quality.score > quality.score:
                document, page_count, quality = ocr_document, ocr_pages, ocr_quality
                mode = "full_page_ocr"

        if quality.chars == 0:
            raise PermanentError("추출된 텍스트가 없습니다 (빈 PDF 이거나 OCR 로도 글자를 찾지 못함)")

        return ParseResult(document, page_count, mode, quality.as_dict())

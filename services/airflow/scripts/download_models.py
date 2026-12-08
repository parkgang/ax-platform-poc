"""
이미지 빌드 시점에 PDF 처리용 AI 모델을 미리 내려받는 스크립트 (Dockerfile에서 1회 실행)

왜 빌드 시점에 받나?
- Docling / EasyOCR / 토크나이저는 처음 사용할 때 인터넷에서 모델을 내려받는다.
- 태스크 실행 중에 받으면 매번 느리고, 네트워크가 막힌 환경에서는 실패한다.
- 그래서 이미지 안에 모델을 넣어두고, 런타임에는 HF_HUB_OFFLINE=1 로 다운로드를 막는다.

저장 위치는 Dockerfile의 ENV 값을 따른다.
- DOCLING_ARTIFACTS_PATH : Docling 레이아웃/표 인식 모델 + EasyOCR 모델
- HF_HOME                : 청킹용 토크나이저 (BAAI/bge-m3)
"""

import os
from pathlib import Path

from docling.utils.model_downloader import download_models
from docling_core.transforms.chunker.tokenizer.huggingface import (
    HuggingFaceTokenizer,
)

ARTIFACTS_PATH = Path(os.environ["DOCLING_ARTIFACTS_PATH"])

# 1. Docling 모델: 우리 파이프라인에서 실제로 쓰는 것만 받는다 (이미지 용량 절약)
download_models(
    output_dir=ARTIFACTS_PATH,
    progress=False,
    with_layout=True,  # 제목/본문/표 등 페이지 레이아웃 분석
    with_tableformer=True,  # 표 구조(행/열) 인식
    with_easyocr=True,  # OCR 엔진
    easyocr_languages=["ko", "en"],  # 한국어 + 영어 인식 모델
    # 아래는 사용하지 않으므로 받지 않음
    with_form_field_classifier=False,
    with_code_formula=False,
    with_picture_classifier=False,
    with_rapidocr=False,
)

# 2. 청킹용 토크나이저: 임베딩 모델(bge-m3)과 같은 토크나이저로 길이를 재야
#    "청크가 임베딩 모델의 입력 한도를 넘지 않는다"는 보장이 정확해진다.
HuggingFaceTokenizer.from_pretrained("BAAI/bge-m3", max_tokens=512)

print(f"모델 다운로드 완료: {ARTIFACTS_PATH}")

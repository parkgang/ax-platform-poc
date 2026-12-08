"""이미지 빌드 시점에 PDF 처리용 모델을 미리 받아 둔다 (Dockerfile 에서 1회 실행).

- 런타임에 받으면 Worker 를 늘릴 때마다 컨테이너가 각자 다운로드하고, 네트워크가 막힌 환경에서는 실패한다.
- 이미지에 모델을 넣어 두고 런타임에는 HF_HUB_OFFLINE=1 로 다운로드를 막는다.

저장 위치 (Dockerfile ENV)
- DOCLING_ARTIFACTS_PATH : Docling 레이아웃/표 인식 모델 + EasyOCR 한국어·영어 모델
- HF_HOME                : 청킹용 bge-m3 토크나이저 (임베딩 모델 본체는 받지 않는다)
"""

import os
from pathlib import Path

from docling.utils.model_downloader import download_models
from transformers import AutoTokenizer

ARTIFACTS_PATH = Path(os.environ["DOCLING_ARTIFACTS_PATH"])
TOKENIZER = os.getenv("CHUNK_TOKENIZER", "BAAI/bge-m3")

download_models(
    output_dir=ARTIFACTS_PATH,
    progress=False,
    with_layout=True,  # 제목/본문/표 등 레이아웃 분석
    with_tableformer=True,  # 표 구조(행/열) 인식
    with_easyocr=True,
    easyocr_languages=["ko", "en"],  # 한국어 + 영어
    # 쓰지 않는 모델은 받지 않는다 (이미지 용량 절약)
    with_code_formula=False,
    with_picture_classifier=False,
    with_rapidocr=False,
)

# 청크 길이는 임베딩 모델과 같은 토크나이저로 재야 정확하다
AutoTokenizer.from_pretrained(TOKENIZER)

print(f"모델 다운로드 완료: {ARTIFACTS_PATH}, tokenizer={TOKENIZER}")

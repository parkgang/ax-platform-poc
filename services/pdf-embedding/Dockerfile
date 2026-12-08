# PDF 임베딩 Worker 이미지 (Docling + EasyOCR 한국어 + bge-m3 토크나이저)
#
# 같은 이미지를 두 용도로 쓴다.
#   - pdf-embedding-init   : python -m app.init   (스키마/버킷/컬렉션/Iceberg 테이블 준비, 1회)
#   - pdf-embedding-worker : python -m app.main   (작업 큐 처리, 수평 확장 대상)
FROM python:3.12-slim

# EasyOCR(OpenCV)·PDF 렌더링이 쓰는 시스템 라이브러리
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DOCLING_ARTIFACTS_PATH=/models/docling \
    HF_HOME=/models/hf

# 모델은 실행 사용자(worker) 소유로 받는다 (나중에 chown -R 하면 모델 크기만큼 레이어가 중복된다)
RUN useradd --create-home --uid 10001 worker && mkdir -p /models && chown worker /models

WORKDIR /app

# torch 는 CPU 휠을 쓴다 (GPU 노드에서는 CUDA 휠로 바꿔 빌드하면 Docling·임베딩이 자동으로 GPU 를 쓴다)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
      --extra-index-url https://download.pytorch.org/whl/cpu

COPY scripts/download_models.py scripts/download_models.py
USER worker
RUN python scripts/download_models.py

# 런타임에는 모델 다운로드를 막는다 → 모델이 빠졌으면 조용히 받지 않고 바로 실패한다.
# (EMBEDDING_BACKEND=sentence_transformers 로 bge-m3 본체를 처음 받을 때만 compose 에서 0 으로 덮어쓴다)
ENV HF_HUB_OFFLINE=1

COPY app ./app

CMD ["python", "-m", "app.main"]

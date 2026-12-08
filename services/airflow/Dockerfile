# Airflow 커스텀 이미지: 공식 이미지 + PDF 임베딩(Docling/OCR/Qdrant) 의존성
#
# 빌드:  docker compose build   (docker-compose.yaml 의 build: . 로 자동 빌드)
#
# _PIP_ADDITIONAL_REQUIREMENTS 대신 이미지를 빌드하는 이유:
# - 그 옵션은 컨테이너가 뜰 때마다 pip install 을 다시 한다 (Docling은 torch 포함 수 GB).
# - OCR/레이아웃 모델도 이미지에 미리 넣어둬야 태스크가 빠르고 오프라인에서도 동작한다.
FROM apache/airflow:3.4.0

# 모델 저장 위치 (airflow 사용자 홈 아래라서 별도 권한 설정이 필요 없음)
ENV DOCLING_ARTIFACTS_PATH=/home/airflow/models/docling \
    HF_HOME=/home/airflow/models/hf

COPY requirements.txt /tmp/requirements.txt

# - "apache-airflow==${AIRFLOW_VERSION}" 를 함께 적어야 의존성 해결 중에 airflow 버전이 바뀌지 않는다.
# - torch 는 CPU 전용 휠을 사용한다 (GPU 휠은 수 GB 더 크고 로컬에서 쓸 일이 없음).
RUN pip install --no-cache-dir \
      "apache-airflow==${AIRFLOW_VERSION}" \
      -r /tmp/requirements.txt \
      --extra-index-url https://download.pytorch.org/whl/cpu

# 모델 미리 다운로드 (레이아웃, 표 인식, 한국어 OCR, 토크나이저)
COPY scripts/download_models.py /tmp/download_models.py
RUN python /tmp/download_models.py

# 런타임에는 HuggingFace 다운로드를 막아, 모델이 빠졌을 때 조용히 받지 않고 바로 실패하게 한다.
ENV HF_HUB_OFFLINE=1

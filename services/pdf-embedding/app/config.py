"""Worker 설정. 전부 환경변수로 덮어쓸 수 있다 (docker-compose.yml 참고).

기본값은 루트 compose(ax-platform) 네트워크 안에서 바로 동작하는 값이다.
"""

import os
import socket


def _str(name: str, default: str) -> str:
    return os.getenv(name, default)


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _list(name: str, default: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


# ---- 작업 DB (postgres-consumer 의 pdf 스키마) ----
DATABASE_URL = _str(
    "PDF_DATABASE_URL",
    "postgresql://admin:password123@postgres-consumer:5432/consumer",
)

# ---- SeaweedFS (S3 API) ----
S3_ENDPOINT = _str("S3_ENDPOINT", "http://iceberg-seaweedfs:8333")
S3_ACCESS_KEY = _str("S3_ACCESS_KEY", "admin")
S3_SECRET_KEY = _str("S3_SECRET_KEY", "password")
S3_REGION = _str("S3_REGION", "us-east-1")
PDF_BUCKET = _str("PDF_BUCKET", "pdf")  # 원본 PDF
ARTIFACT_BUCKET = _str("PDF_ARTIFACT_BUCKET", "pdf-artifacts")  # 파싱 결과 캐시

# ---- 파싱 (Docling) ----
DOCLING_ARTIFACTS_PATH = _str("DOCLING_ARTIFACTS_PATH", "/models/docling")
OCR_LANGS = _list("OCR_LANGS", "ko,en")
# 텍스트 레이어가 깨진 PDF(한글 폰트 CMap 누락 등)면 전체 페이지 OCR 로 다시 파싱한다
OCR_FALLBACK = _str("OCR_FALLBACK", "true").lower() == "true"
# 깨진 글자 비율이 이 값을 넘으면 fallback (0.0 ~ 1.0)
OCR_FALLBACK_BAD_RATIO = _float("OCR_FALLBACK_BAD_RATIO", 0.05)
# 페이지당 평균 글자 수가 이 값보다 적으면 fallback (텍스트가 거의 안 뽑힌 스캔본)
OCR_FALLBACK_MIN_CHARS_PER_PAGE = _int("OCR_FALLBACK_MIN_CHARS_PER_PAGE", 20)
# 파싱 방식이 바뀌면 올린다 → 파싱 캐시(artifact)를 새로 만든다
PARSER_VERSION = _str("PARSER_VERSION", "docling-2.157-easyocr-ko-v1")
DOCLING_THREADS = _int("DOCLING_THREADS", 4)

# ---- 청킹 ----
CHUNK_TOKENIZER = _str("CHUNK_TOKENIZER", "BAAI/bge-m3")
CHUNK_SIZE = _int("CHUNK_SIZE", 1000)  # 최종 청크 최대 토큰 수 (overlap 포함)
CHUNK_OVERLAP = _int("CHUNK_OVERLAP", 150)
CHUNKING_VERSION = _str(
    "CHUNKING_VERSION", f"hybrid-{CHUNK_SIZE}-{CHUNK_OVERLAP}-mdtable-v1"
)

# ---- 임베딩 ----
# ollama               : 호스트 Ollama 의 bge-m3 HTTP 호출 (Mac 로컬 기본값, Metal GPU 사용)
# sentence_transformers: Worker 프로세스 안에서 모델을 올려 계산 (CUDA 있으면 GPU, 없으면 CPU)
EMBEDDING_BACKEND = _str("EMBEDDING_BACKEND", "ollama")
EMBEDDING_MODEL = _str("EMBEDDING_MODEL", "BAAI/bge-m3")  # payload/Iceberg 에 기록되는 모델 이름
# 같은 모델이라도 backend·전처리를 바꾸면 올린다 → 새 Point ID 로 다시 저장되고 이전 버전은 지워진다
EMBEDDING_VERSION = _str("EMBEDDING_VERSION", "1")
EMBEDDING_BATCH_SIZE = _int("EMBEDDING_BATCH_SIZE", 16)
EMBEDDING_DEVICE = _str("EMBEDDING_DEVICE", "auto")  # auto / cpu / cuda / mps
OLLAMA_URL = _str("OLLAMA_URL", "http://host.docker.internal:11434")
OLLAMA_MODEL = _str("OLLAMA_MODEL", "bge-m3")

# ---- Qdrant ----
QDRANT_URL = _str("QDRANT_URL", "http://qdrant:6333")
QDRANT_COLLECTION = _str("QDRANT_COLLECTION", "documents")
QDRANT_UPSERT_BATCH = _int("QDRANT_UPSERT_BATCH", 64)

# ---- Iceberg ----
ICEBERG_REST_URL = _str("ICEBERG_REST_URL", "http://iceberg-rest:8181")
ICEBERG_NAMESPACE = _str("ICEBERG_NAMESPACE", "pdf")
ICEBERG_TABLE = _str("ICEBERG_TABLE", "document_chunks")

# ---- Worker / 작업 큐 ----
WORKER_ID = _str("WORKER_ID", f"{socket.gethostname()}-{os.getpid()}")
POLL_INTERVAL_SECONDS = _float("POLL_INTERVAL_SECONDS", 5)
# 작업 선점(lease) 유지 시간. 처리 중에는 heartbeat 가 계속 연장한다.
# Worker 가 죽으면 연장이 멈추고, 만료되면 다른 Worker 가 이어받는다.
LEASE_SECONDS = _int("LEASE_SECONDS", 300)
HEARTBEAT_SECONDS = _int("HEARTBEAT_SECONDS", 30)
# 한 작업이 이 시간을 넘기면 heartbeat 연장을 멈춘다 (OCR 이 멈춘 경우 다른 Worker 가 재시도하도록)
JOB_TIMEOUT_SECONDS = _int("JOB_TIMEOUT_SECONDS", 3600)
# 실패 후 재시도 대기: base * 2^(retry-1), 최대 1시간
RETRY_BACKOFF_SECONDS = _int("RETRY_BACKOFF_SECONDS", 60)

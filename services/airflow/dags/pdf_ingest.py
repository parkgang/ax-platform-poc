"""
PDF 임베딩 적재 DAG (비정형 데이터 → 벡터 DB)

SeaweedFS(S3)에 새로 올라온 PDF를 주기적으로 찾아
Docling(OCR 포함)으로 텍스트를 뽑고, bge-m3로 임베딩해서 Qdrant에 저장한다.

[새 파일 감지 방식: 폴더 이동 패턴]

    s3://docs/
      ├─ incoming/    ← 새 PDF는 여기에 업로드한다
      ├─ processed/   ← 처리에 성공하면 이동
      └─ failed/      ← 재시도까지 모두 실패하면 이동

    - incoming/ 에 남아 있는 파일 = 아직 처리 안 된 파일
      → 별도 "처리 이력 테이블" 없이 폴더 위치가 곧 처리 상태다.
    - 다시 처리하고 싶으면 파일을 incoming/ 에 다시 올리면 된다.
      (Qdrant 포인트 ID가 "파일명:청크번호"로 고정이라 중복 저장되지 않고 덮어쓴다)

[실행 흐름]

    list_incoming ──> ingest_pdf.expand(...)   # 파일 1개 = 태스크 1개 (dynamic task mapping)
                        ├─ ingest_pdf[a.pdf]
                        ├─ ingest_pdf[b.pdf]
                        └─ ...

[주기 · 동시 처리 — 헷갈리기 쉬운 부분]
    자세한 설명: services/airflow/docs/pdf_ingest.md

    - 주기(1분)        = incoming/ 을 "확인"하는 간격. 1분에 1개 처리가 아니다.
                         한 번 실행되면 그 시점 incoming/ 의 파일을 "전부" 태스크로 만든다.
    - Pool(pdf_ocr)    = 동시에 "처리"하는 태스크 수. 태스크 1개 ≈ 메모리 1.5GB.
                         슬롯이 1이면 하나 끝나면 다음 것이 시작되는 식으로 연달아 처리된다.
                         슬롯 수는 Airflow UI > Admin > Pools 에서 코드 수정 없이 바꾼다.
    - max_active_runs=1 = DAG 실행은 항상 1개만. 2개 이상이면 두 실행이 같은 파일을
                         동시에 가져가 중복 처리하므로 절대 올리지 않는다.
                         (병렬 처리량은 이 값이 아니라 Pool 슬롯으로 조절한다)

[실행 전 준비]
    - 커스텀 이미지(Dockerfile)에 Docling/EasyOCR/qdrant-client 와 모델이 들어 있어야 한다.
    - Ollama에 bge-m3 모델이 있어야 한다:  ollama pull bge-m3
    - 접속 정보는 docker-compose.yaml 의 환경변수(AIRFLOW_CONN_*, PDF_INGEST_*)로 주입된다.
"""

import hashlib
import os
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.providers.amazon.aws.hooks.s3 import S3Hook
from airflow.providers.postgres.hooks.postgres import PostgresHook
from airflow.sdk import dag, get_current_context, task

# ---------------------------------------------------------------------------
# 설정값 (docker-compose.yaml 환경변수로 덮어쓸 수 있음)
# ---------------------------------------------------------------------------

# Airflow Connection ID
#   - AIRFLOW_CONN_SEAWEEDFS_S3  → "seaweedfs_s3"
#   - AIRFLOW_CONN_UNIVERSITY_DB → "university_db"
#   환경변수 AIRFLOW_CONN_<ID 대문자> 로 정의하면 UI에서 따로 등록하지 않아도 된다.
S3_CONN_ID = "seaweedfs_s3"
SOURCE_DB_CONN_ID = "university_db"

# S3 버킷 / 폴더(prefix)
BUCKET = os.getenv("PDF_INGEST_BUCKET", "docs")
INCOMING_PREFIX = "incoming/"
PROCESSED_PREFIX = "processed/"
FAILED_PREFIX = "failed/"

# 임베딩 (Ollama) / 벡터 DB (Qdrant)
OLLAMA_URL = os.getenv(
    "PDF_INGEST_OLLAMA_URL", "http://host.docker.internal:11434"
)
EMBED_MODEL = os.getenv("PDF_INGEST_EMBED_MODEL", "bge-m3")
QDRANT_URL = os.getenv("PDF_INGEST_QDRANT_URL", "http://qdrant:6333")
COLLECTION = os.getenv("PDF_INGEST_COLLECTION", "pdf_documents")

# 청크 최대 길이(토큰). bge-m3 토크나이저 기준으로 잰다.
CHUNK_MAX_TOKENS = 512
# Ollama 임베딩 API 한 번에 보낼 청크 수
EMBED_BATCH_SIZE = 16

# 동시 처리 개수를 제한하는 Airflow Pool 이름.
# Pool은 docker-compose.yaml 의 airflow-init 에서 (없을 때만) 슬롯 1개로 만들어진다.
OCR_POOL = "pdf_ocr"

# 검색 시 필터로 자주 쓸 payload 필드 → Qdrant에 keyword 인덱스를 만든다
INDEXED_PAYLOAD_FIELDS = [
    "source",
    "doc_id",
    "doc_type",
    "owner_type",
    "owner_id",
]


# ---------------------------------------------------------------------------
# 헬퍼 함수 (태스크 안에서만 호출)
# ---------------------------------------------------------------------------


def _build_converter():
    """Docling PDF 변환기를 만든다 (OCR 켜짐, 한국어+영어).

    - Docling/torch는 import만 해도 수 초가 걸리므로 함수 안에서 import 한다.
      (파일 맨 위에서 import 하면 DAG 파일을 파싱할 때마다 느려진다)
    - artifacts_path: 이미지 빌드 때 미리 받아둔 모델 폴더. 런타임 다운로드를 하지 않는다.
    """
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        EasyOcrOptions,
        PdfPipelineOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption

    pipeline_options = PdfPipelineOptions(
        artifacts_path=os.environ["DOCLING_ARTIFACTS_PATH"],
        # OCR: 텍스트 레이어가 없는 영역(스캔 이미지, 사진 속 글자)만 OCR로 읽는다.
        #      텍스트 레이어가 있는 부분은 원본 텍스트를 그대로 쓴다.
        do_ocr=True,
        ocr_options=EasyOcrOptions(lang=["ko", "en"]),
        # 표 구조(행/열) 인식 → 영수증·강의계획서의 표가 깨지지 않게 한다.
        do_table_structure=True,
    )

    return DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
        }
    )


def _build_chunker():
    """문서 구조(제목/문단/표)를 따라 자르되, 토큰 수 한도를 지키는 청커.

    임베딩 모델(bge-m3)과 같은 토크나이저로 길이를 재야 한도가 정확하다.
    """
    from docling.chunking import HybridChunker
    from docling_core.transforms.chunker.tokenizer.huggingface import (
        HuggingFaceTokenizer,
    )

    tokenizer = HuggingFaceTokenizer.from_pretrained(
        "BAAI/bge-m3", max_tokens=CHUNK_MAX_TOKENS
    )

    # merge_peers: 같은 제목 아래의 짧은 조각들을 한 청크로 합친다.
    return HybridChunker(tokenizer=tokenizer, merge_peers=True)


def _page_numbers(chunk) -> list[int]:
    """청크가 걸쳐 있는 원본 PDF 페이지 번호 목록 (출처 표시용)."""
    pages = {
        prov.page_no
        for item in chunk.meta.doc_items
        for prov in item.prov
        if getattr(prov, "page_no", None) is not None
    }
    return sorted(pages)


def _embed(texts: list[str]) -> list[list[float]]:
    """Ollama 임베딩 API 호출 (여러 문장을 한 번에)."""
    import requests

    response = requests.post(
        f"{OLLAMA_URL}/api/embed",
        json={"model": EMBED_MODEL, "input": texts},
        timeout=300,
    )
    response.raise_for_status()
    return response.json()["embeddings"]


def _find_document_metadata(file_name: str) -> dict:
    """원본 DB(documents 테이블)에서 이 PDF의 메타데이터를 찾는다.

    documents.file_path 는 'pdf/<파일명>' 형태라서 마지막 경로 조각(파일명)으로 매칭한다.
    등록부에 없는 파일이어도 적재는 진행한다 (메타데이터만 비어 있음).
    """
    row = PostgresHook(postgres_conn_id=SOURCE_DB_CONN_ID).get_first(
        """
        SELECT doc_id, doc_type, owner_type, owner_id, title, issued_at
        FROM documents
        WHERE split_part(file_path, '/', -1) = %s
        """,
        parameters=(file_name,),
    )

    if row is None:
        print(f"documents 테이블에 등록되지 않은 파일: {file_name}")
        return {}

    doc_id, doc_type, owner_type, owner_id, title, issued_at = row
    return {
        "doc_id": doc_id,
        "doc_type": doc_type,
        "owner_type": owner_type,
        "owner_id": owner_id,
        "title": title,
        "issued_at": issued_at.isoformat() if issued_at else None,
    }


def _ensure_collection(client, vector_size: int):
    """Qdrant 컬렉션과 payload 인덱스가 없으면 만든다 (이미 있으면 그대로 둠)."""
    from qdrant_client.models import Distance, PayloadSchemaType, VectorParams

    if client.collection_exists(COLLECTION):
        return

    client.create_collection(
        collection_name=COLLECTION,
        vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
    )

    # 인덱스가 있어야 "S2024003 학생의 영수증만" 같은 필터 검색이 빠르다.
    for field in INDEXED_PAYLOAD_FIELDS:
        client.create_payload_index(
            collection_name=COLLECTION,
            field_name=field,
            field_schema=PayloadSchemaType.KEYWORD,
        )


def _move(s3: S3Hook, key: str, to_prefix: str) -> str:
    """incoming/a.pdf → processed/a.pdf 처럼 폴더를 옮긴다.

    S3에는 "이동"이 없어서 복사 후 원본 삭제로 구현한다.
    """
    new_key = to_prefix + key.removeprefix(INCOMING_PREFIX)
    s3.copy_object(
        source_bucket_key=key,
        dest_bucket_key=new_key,
        source_bucket_name=BUCKET,
        dest_bucket_name=BUCKET,
    )
    s3.delete_objects(bucket=BUCKET, keys=[key])
    return new_key


def _process_pdf(local_path: Path, file_name: str) -> int:
    """PDF 1개: 파싱 → 청킹 → 임베딩 → Qdrant 저장. 저장한 청크 수를 반환한다."""
    from qdrant_client import QdrantClient
    from qdrant_client.models import (
        FieldCondition,
        Filter,
        FilterSelector,
        MatchValue,
        PointStruct,
    )

    # 1. 파싱 (레이아웃 분석 + 표 인식 + OCR) — 가장 오래 걸리는 단계
    document = _build_converter().convert(local_path).document

    # 2. 청킹: contextualize() 는 청크 앞에 소속 제목을 붙여서
    #    "이 조각이 문서의 어느 부분인지"까지 임베딩에 담기게 한다.
    chunker = _build_chunker()
    chunks = [
        {
            "index": i,
            "text": chunker.contextualize(chunk),
            "pages": _page_numbers(chunk),
        }
        for i, chunk in enumerate(chunker.chunk(document))
    ]
    chunks = [c for c in chunks if c["text"].strip()]

    if not chunks:
        # 텍스트가 하나도 안 나온 PDF는 실패로 본다 → 재시도 후 failed/ 로 이동
        raise ValueError(f"추출된 텍스트가 없습니다: {file_name}")

    print(f"청크 {len(chunks)}개 생성")

    # 3. 모든 청크에 공통으로 붙일 메타데이터
    base_payload = {
        "source": file_name,
        "sha256": hashlib.sha256(local_path.read_bytes()).hexdigest(),
        **_find_document_metadata(file_name),
    }

    # 4. 임베딩 (배치 단위)
    vectors = []
    for start in range(0, len(chunks), EMBED_BATCH_SIZE):
        batch = chunks[start : start + EMBED_BATCH_SIZE]
        vectors.extend(_embed([c["text"] for c in batch]))

    # 5. Qdrant 저장
    client = QdrantClient(url=QDRANT_URL)
    _ensure_collection(client, vector_size=len(vectors[0]))

    # 같은 파일을 다시 처리하는 경우 이전 청크를 먼저 지운다.
    # (새 버전의 청크 수가 줄었을 때 옛 청크가 남지 않도록)
    client.delete(
        collection_name=COLLECTION,
        points_selector=FilterSelector(
            filter=Filter(
                must=[
                    FieldCondition(
                        key="source", match=MatchValue(value=file_name)
                    )
                ]
            )
        ),
        wait=True,
    )

    points = [
        PointStruct(
            # 같은 파일·같은 청크 번호는 항상 같은 ID → 재처리해도 중복이 생기지 않음
            id=str(
                uuid.uuid5(uuid.NAMESPACE_URL, f"{file_name}:{chunk['index']}")
            ),
            vector=vector,
            payload={
                **base_payload,
                "chunk_index": chunk["index"],
                "page_numbers": chunk["pages"],
                "text": chunk["text"],
            },
        )
        for chunk, vector in zip(chunks, vectors)
    ]
    client.upsert(collection_name=COLLECTION, points=points, wait=True)

    return len(points)


# ---------------------------------------------------------------------------
# DAG 정의
# ---------------------------------------------------------------------------


@dag(
    dag_id="pdf_ingest",
    # 1분마다 incoming/ 폴더를 "확인"한다 (처리 속도가 아니라 새 파일을 집어가는 대기 시간을 정함)
    # 파일이 없으면 list_incoming 만 1~2초 돌고 끝나므로 짧게 잡아도 부담이 적다.
    schedule="* * * * *",
    start_date=pendulum.datetime(2026, 12, 8, tz="Asia/Seoul"),
    # 과거 구간을 몰아서 실행하지 않는다 (폴더 기준이라 과거 실행이 의미 없음)
    catchup=False,
    # DAG 실행은 항상 1개만. 이전 실행이 처리 중이면 다음 1분 주기는 끝날 때까지 기다린다.
    # → 두 실행이 같은 파일을 동시에 집어가 중복 처리하는 일을 막는다. (2 이상으로 올리지 말 것)
    max_active_runs=1,
    # 기본 활성화
    is_paused_upon_creation=False,
    tags=["rag", "pdf", "qdrant"],
)
def pdf_ingest():

    @task
    def list_incoming() -> list[str]:
        """incoming/ 폴더의 PDF 목록을 반환한다. (= 이번에 처리할 파일들)"""
        s3 = S3Hook(aws_conn_id=S3_CONN_ID)

        # 최초 실행 시 버킷이 없으면 만든다
        if not s3.check_for_bucket(BUCKET):
            s3.create_bucket(bucket_name=BUCKET)

        keys = s3.list_keys(bucket_name=BUCKET, prefix=INCOMING_PREFIX) or []
        pdf_keys = sorted(k for k in keys if k.lower().endswith(".pdf"))

        print(f"처리 대상 PDF {len(pdf_keys)}개")
        return pdf_keys

    @task(
        # 일시적인 오류(Ollama 응답 지연 등)에 대비해 2번 더 시도
        retries=2,
        retry_delay=timedelta(minutes=1),
        # OCR이 큰 PDF에서 멈추는 경우를 대비한 파일당 제한 시간
        execution_timeout=timedelta(minutes=30),
        # 동시 처리 개수는 Pool 슬롯 수로 제한한다 (태스크 1개 ≈ 메모리 1.5GB).
        # 슬롯이 1이면: 43개 태스크가 한꺼번에 생성되고, 하나 끝나면 다음 것이 실행된다.
        # 슬롯 수는 UI(Admin > Pools)에서 바로 바꿀 수 있다. 재시도도 같은 Pool을 사용한다.
        pool=OCR_POOL,
        # UI에서 매핑된 태스크를 0,1,2... 대신 파일명으로 보여준다
        map_index_template="{{ pdf_file_name }}",
    )
    def ingest_pdf(key: str):
        """PDF 1개를 처리하고, 결과에 따라 processed/ 또는 failed/ 로 옮긴다."""
        context = get_current_context()
        file_name = key.removeprefix(INCOMING_PREFIX)
        context["pdf_file_name"] = file_name  # map_index_template 에서 사용

        s3 = S3Hook(aws_conn_id=S3_CONN_ID)

        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                # Docling은 파일 경로를 입력으로 받으므로 임시 폴더에 내려받는다
                local_path = Path(tmp_dir) / Path(file_name).name
                s3.get_conn().download_file(BUCKET, key, str(local_path))

                count = _process_pdf(local_path, file_name)

        except Exception:
            # 마지막 시도(try_number > retries)에서도 실패하면 failed/ 로 옮긴다.
            # 그래야 다음 실행에서 같은 파일을 계속 붙잡고 실패하지 않는다.
            # (중간 시도의 실패는 그대로 두고 Airflow 재시도에 맡긴다)
            if context["ti"].try_number > context["task"].retries:
                failed_key = _move(s3, key, FAILED_PREFIX)
                print(f"최종 실패 → {failed_key}")
            raise

        # Qdrant 저장까지 성공한 뒤에만 옮긴다.
        # 중간에 죽으면 파일이 incoming/ 에 남아 다음 실행에서 다시 처리된다.
        processed_key = _move(s3, key, PROCESSED_PREFIX)
        print(f"적재 완료: {file_name} (청크 {count}개) → {processed_key}")

    # 파일 목록 → 파일마다 태스크 1개씩 생성 (목록이 비면 ingest_pdf는 skip)
    ingest_pdf.expand(key=list_incoming())


pdf_ingest()

"""
PDF 임베딩 파이프라인 DAG (SeaweedFS PDF → 작업 큐 등록 → Worker 가 처리 → Qdrant / Iceberg)

이 DAG 는 "오케스트레이션"만 한다. PDF 파싱·임베딩은 하지 않는다.
실제 처리는 services/pdf-embedding 의 Worker 컨테이너들이 PostgreSQL 작업 큐에서 가져가서 한다.

    SeaweedFS s3://pdf/**.pdf
          │  (이 DAG, 2분마다)
          ▼
    scan_storage ──> register_batch[배치] ──┐   신규/변경 PDF: SHA-256 → pdf.documents 등록 → pdf.document_jobs 생성
          └────────> sync_deletions ───────┤   사라진 PDF  : DELETED 표시 → 삭제 작업 생성
                                           ▼
                       requeue_jobs (수동 실행 옵션: 실패 재처리 / 재임베딩 / 전체 재처리)
                                           ▼
                       report_status       작업·Worker 현황 로그
          ...
    pdf-embedding-worker x N   ← FOR UPDATE SKIP LOCKED 로 작업을 1건씩 선점해서 처리
          PARSING → CHUNKING → EMBEDDING → VECTOR_UPSERT → ICEBERG_WRITE

[왜 PDF 1개 = Airflow 태스크 1개로 만들지 않나]
    수십만 개가 되면 Airflow 메타 DB·스케줄러가 감당하지 못한다.
    Airflow 는 "배치 단위 등록"까지만 하고(register_batch: 배치 1개 = 태스크 1개, 기본 100개),
    처리량은 Worker 컨테이너 수로 늘린다.

[중복 방지]
    - 같은 경로        : pdf.documents (bucket, file_path) UNIQUE
    - 같은 내용(해시)  : 다른 경로에 같은 PDF 가 있으면 DUPLICATE 로 등록하고 처리하지 않는다
                         (살아 있는 문서 중 같은 file_hash 는 1개만: partial unique index)
    - 같은 문서 동시 처리: 문서당 PENDING/PROCESSING 작업은 1개만 (partial unique index)
    - 변경 감지        : S3 ETag 가 바뀐 파일만 다시 해시를 계산한다

[수동 실행 옵션]  UI ▶ Trigger DAG w/ config → reprocess
    none        : (기본) 신규/변경/삭제만 반영
    failed      : 재시도 횟수를 다 쓰고 FAILED 가 된 문서를 다시 처리
    reembed     : 임베딩 모델/버전을 바꾼 뒤 실행. Iceberg 에 저장된 청크로 임베딩만 다시 한다 (파싱 X).
                  Worker 의 EMBEDDING_VERSION 과 이미 같은 문서는 Worker 가 건너뛴다.
    reindex_all : 파싱/청킹 설정을 바꾼 뒤 실행. 전체를 다시 처리한다 (파싱 결과는 캐시를 재사용).

[락 순서]  문서 행 → 작업 행 (Worker 와 같은 순서라 데드락이 나지 않는다)
"""

import hashlib
import os
import unicodedata
from collections import Counter
from datetime import timedelta
from pathlib import PurePosixPath

import pendulum
from airflow.sdk import Param, dag, get_current_context, task

# ---------------------------------------------------------------------------
# 설정값 (환경변수로 덮어쓸 수 있음)
# ---------------------------------------------------------------------------

# 작업 DB: postgres-consumer 의 pdf 스키마 (스키마는 pdf-embedding-init 이 만든다)
DB_URI = os.getenv(
    "PDF_PIPELINE_DB_URI",
    "postgresql://admin:password123@postgres-consumer:5432/consumer",
)

# SeaweedFS (S3 API)
S3_ENDPOINT = os.getenv("PDF_PIPELINE_S3_ENDPOINT", "http://iceberg-seaweedfs:8333")
S3_ACCESS_KEY = os.getenv("PDF_PIPELINE_S3_ACCESS_KEY", "admin")
S3_SECRET_KEY = os.getenv("PDF_PIPELINE_S3_SECRET_KEY", "password")
PDF_BUCKET = os.getenv("PDF_PIPELINE_BUCKET", "pdf")
PDF_PREFIX = os.getenv("PDF_PIPELINE_PREFIX", "")  # 버킷 안에서 이 경로 아래만 본다

# 등록 배치 크기 (배치 1개 = register_batch 태스크 1개)
BATCH_SIZE = int(os.getenv("PDF_PIPELINE_BATCH_SIZE", "100"))
# 한 번 실행에서 등록할 최대 파일 수. 나머지는 다음 실행에서 이어서 한다 (XCom 크기 제한)
MAX_REGISTER_PER_RUN = int(os.getenv("PDF_PIPELINE_MAX_REGISTER_PER_RUN", "10000"))
# 작업 최대 재시도 횟수 (Worker 가 실패 시 backoff 후 재시도)
MAX_RETRIES = int(os.getenv("PDF_PIPELINE_MAX_RETRIES", "3"))
# 이 시간 안에 신호가 있었던 Worker 를 "살아 있음"으로 본다
WORKER_ALIVE_SECONDS = 120


# ---------------------------------------------------------------------------
# 헬퍼 함수 (태스크 안에서만 호출)
# ---------------------------------------------------------------------------


def _s3():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        aws_access_key_id=S3_ACCESS_KEY,
        aws_secret_access_key=S3_SECRET_KEY,
        region_name="us-east-1",
        # SeaweedFS 는 path-style 주소만 지원한다
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 5}),
    )


def _connect(autocommit: bool = False):
    import psycopg

    return psycopg.connect(DB_URI, autocommit=autocommit)


def _check_schema(conn) -> None:
    if conn.execute("SELECT to_regclass('pdf.document_jobs')").fetchone()[0] is None:
        raise RuntimeError(
            "pdf 스키마가 없습니다. pdf-embedding-init 컨테이너가 먼저 실행돼야 합니다 "
            "(docker compose up pdf-embedding-init)."
        )


def _sha256(s3, key: str) -> tuple[str, int]:
    """S3 object 를 디스크에 저장하지 않고 흘려 읽으며 SHA-256 을 계산한다."""
    digest, size = hashlib.sha256(), 0
    body = s3.get_object(Bucket=PDF_BUCKET, Key=key)["Body"]
    for block in body.iter_chunks(1024 * 1024):
        digest.update(block)
        size += len(block)
    return digest.hexdigest(), size


def _enqueue(conn, document_id, operation: str, batch_id: str) -> bool:
    """작업을 만든다. 이미 대기/처리 중인 작업이 있으면 만들지 않는다.

    처리 중인 작업이 있는데 문서가 바뀐 경우: Worker 가 작업을 끝낼 때 문서가 바뀐 것을 알아채고
    같은 작업을 다시 대기열에 넣는다. 대기 중인 작업은 Worker 가 가져갈 때 문서의 현재 상태로 할 일을 정한다.
    """
    row = conn.execute(
        """
        INSERT INTO pdf.document_jobs (document_id, operation, batch_id, max_retries)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (document_id) WHERE status IN ('PENDING', 'PROCESSING') DO NOTHING
        RETURNING id
        """,
        (document_id, operation, batch_id, MAX_RETRIES),
    ).fetchone()
    return row is not None


def _promote_duplicate(conn, canonical_id, batch_id: str) -> None:
    """대표 문서가 삭제/변경되면, 같은 내용이던 DUPLICATE 문서 중 가장 오래된 것을 새 대표로 올린다."""
    heir = conn.execute(
        """
        SELECT id FROM pdf.documents
        WHERE duplicate_of = %s AND status = 'DUPLICATE'
        ORDER BY created_at LIMIT 1
        FOR UPDATE
        """,
        (canonical_id,),
    ).fetchone()
    if heir is None:
        return
    conn.execute(
        "UPDATE pdf.documents SET status = 'PENDING', duplicate_of = NULL, updated_at = now() WHERE id = %s",
        (heir[0],),
    )
    conn.execute(
        "UPDATE pdf.documents SET duplicate_of = %s, updated_at = now() WHERE duplicate_of = %s AND status = 'DUPLICATE'",
        (heir[0], canonical_id),
    )
    _enqueue(conn, heir[0], "INDEX", batch_id)
    print(f"  └ 중복본 {heir[0]} 을(를) 대표 문서로 승격")


def _register_one(conn, key: str, etag: str, file_hash: str, size: int, batch_id: str) -> str:
    """PDF 1개를 등록/갱신한다. 반환: new / changed / restored / duplicate / unchanged"""
    file_name = unicodedata.normalize("NFC", PurePosixPath(key).name)

    # 같은 해시를 두 배치가 동시에 등록하면 둘 다 "대표 문서"가 될 수 있다 → 해시 단위로 직렬화
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (file_hash,))
    doc = conn.execute(
        "SELECT id, file_hash, status FROM pdf.documents WHERE bucket = %s AND file_path = %s FOR UPDATE",
        (PDF_BUCKET, key),
    ).fetchone()
    canonical = conn.execute(
        """
        SELECT id FROM pdf.documents
        WHERE file_hash = %s AND status NOT IN ('DUPLICATE', 'DELETED')
          AND NOT (bucket = %s AND file_path = %s)
        """,
        (file_hash, PDF_BUCKET, key),
    ).fetchone()
    canonical_id = canonical[0] if canonical else None
    new_status = "DUPLICATE" if canonical_id else "PENDING"

    if doc is not None and doc[1].strip() == file_hash and doc[2] != "DELETED":
        # 같은 내용을 다시 올림 (ETag 만 바뀜) → 처리할 것 없음
        conn.execute(
            "UPDATE pdf.documents SET etag = %s, file_size = %s, updated_at = now() WHERE id = %s",
            (etag, size, doc[0]),
        )
        return "unchanged"

    if doc is None:
        doc_id = conn.execute(
            """
            INSERT INTO pdf.documents (bucket, file_path, file_name, file_hash, file_size, etag, status, duplicate_of)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """,
            (PDF_BUCKET, key, file_name, file_hash, size, etag, new_status, canonical_id),
        ).fetchone()[0]
        outcome = "duplicate" if canonical_id else "new"
        was_canonical = False
    else:
        doc_id, old_status = doc[0], doc[2]
        conn.execute(
            """
            UPDATE pdf.documents SET
                file_hash = %s, file_size = %s, etag = %s, file_name = %s,
                status = %s, duplicate_of = %s, deleted_at = NULL, last_error = NULL, updated_at = now()
            WHERE id = %s
            """,
            (file_hash, size, etag, file_name, new_status, canonical_id, doc_id),
        )
        outcome = "duplicate" if canonical_id else ("restored" if old_status == "DELETED" else "changed")
        was_canonical = old_status not in ("DUPLICATE", "DELETED")
        if was_canonical:
            # 이 문서를 원본으로 가리키던 중복본이 있으면 그중 하나가 이전 내용의 대표가 된다
            _promote_duplicate(conn, doc_id, batch_id)

    if new_status == "PENDING":
        _enqueue(conn, doc_id, "INDEX", batch_id)
    elif was_canonical:
        # 내용이 다른 문서와 같아져 중복이 됨 → 이전 내용으로 만든 벡터/청크를 지운다
        _enqueue(conn, doc_id, "DELETE", batch_id)
    return outcome


# ---------------------------------------------------------------------------
# DAG 정의
# ---------------------------------------------------------------------------


@dag(
    dag_id="pdf_embedding_pipeline",
    # 2분마다 버킷을 확인한다. 처리는 Worker 가 계속 하고 있으므로 이 주기는 "등록 지연"만 정한다.
    schedule="*/2 * * * *",
    start_date=pendulum.datetime(2026, 12, 9, tz="Asia/Seoul"),
    catchup=False,
    # 두 실행이 같은 파일을 동시에 등록하지 않도록 한 번에 하나씩
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=1)},
    is_paused_upon_creation=False,
    params={
        "reprocess": Param(
            "none",
            enum=["none", "failed", "reembed", "reindex_all"],
            description="none: 신규/변경/삭제만 | failed: 실패 문서 재처리 | "
            "reembed: 임베딩만 다시(모델 변경 후) | reindex_all: 전체 재처리(파싱/청킹 설정 변경 후)",
        )
    },
    tags=["rag", "pdf", "qdrant", "iceberg"],
)
def pdf_embedding_pipeline():

    @task
    def scan_storage() -> list[list[dict]]:
        """버킷의 PDF 목록을 DB 와 비교해 신규/변경 파일과 사라진 파일을 찾는다.

        - 반환값: 신규/변경 파일을 BATCH_SIZE 씩 나눈 배치 목록 → register_batch 가 배치마다 1개씩 매핑된다
        - XCom "missing": 버킷에서 사라진 문서 ID 목록 → sync_deletions
        목록을 임시 테이블에 COPY 한 뒤 SQL 로 비교한다 → 수백만 개여도 Python 메모리에 다 올리지 않는다.
        """
        s3 = _s3()
        with _connect() as conn, conn.cursor() as cur:
            _check_schema(conn)
            cur.execute(
                "CREATE TEMP TABLE scan (file_path text PRIMARY KEY, etag text, size bigint) ON COMMIT DROP"
            )
            listed = 0
            with cur.copy("COPY scan (file_path, etag, size) FROM STDIN") as copy:
                for page in s3.get_paginator("list_objects_v2").paginate(Bucket=PDF_BUCKET, Prefix=PDF_PREFIX):
                    for obj in page.get("Contents", []):
                        if obj["Key"].lower().endswith(".pdf"):
                            copy.write_row((obj["Key"], obj["ETag"].strip('"'), obj["Size"]))
                            listed += 1

            # 신규(DB 에 없음) / 변경(ETag 다름) / 복원(삭제됐다가 다시 올라옴)
            cur.execute(
                """
                SELECT s.file_path, s.etag, s.size FROM scan s
                LEFT JOIN pdf.documents d ON d.bucket = %s AND d.file_path = s.file_path
                WHERE d.id IS NULL OR d.etag IS DISTINCT FROM s.etag OR d.status = 'DELETED'
                ORDER BY s.file_path
                LIMIT %s
                """,
                (PDF_BUCKET, MAX_REGISTER_PER_RUN),
            )
            candidates = [{"key": k, "etag": e, "size": s} for k, e, s in cur.fetchall()]

            # 버킷에서 사라진 문서
            cur.execute(
                """
                SELECT d.id::text FROM pdf.documents d
                LEFT JOIN scan s ON s.file_path = d.file_path
                WHERE d.bucket = %s AND starts_with(d.file_path, %s)
                  AND d.status <> 'DELETED' AND s.file_path IS NULL
                """,
                (PDF_BUCKET, PDF_PREFIX),
            )
            missing = [r[0] for r in cur.fetchall()]

        if listed == 0 and missing:
            # 버킷 설정 실수나 일시 장애로 목록이 비어 보이는 경우 전체 삭제를 막는다
            print(f"⚠️ 버킷이 비어 있는데 DB 에는 문서 {len(missing)}개가 있습니다. 안전을 위해 삭제 처리를 건너뜁니다.")
            missing = []

        batches = [candidates[i : i + BATCH_SIZE] for i in range(0, len(candidates), BATCH_SIZE)]
        print(
            f"s3://{PDF_BUCKET}/{PDF_PREFIX} PDF {listed}개 | 신규·변경 {len(candidates)}개 "
            f"(배치 {len(batches)}개 x 최대 {BATCH_SIZE}) | 삭제 {len(missing)}개"
        )
        get_current_context()["ti"].xcom_push(key="missing", value=missing)
        return batches

    @task(
        map_index_template="{{ batch_label }}",
        # 배치를 동시에 너무 많이 돌리면 SeaweedFS 다운로드(해시 계산)가 몰린다
        max_active_tis_per_dag=4,
    )
    def register_batch(batch: list[dict]) -> dict:
        """[배치 단위] SHA-256 해시 계산 → 문서 등록(중복 판정) → 작업 생성. 파일마다 별도 트랜잭션."""
        context = get_current_context()
        batch_id = f"{context['run_id']}#{context['ti'].map_index}"
        context["batch_label"] = f"#{context['ti'].map_index} ({len(batch)}개)"

        s3 = _s3()
        stats: Counter = Counter()
        with _connect(autocommit=True) as conn:
            for obj in batch:
                try:
                    file_hash, size = _sha256(s3, obj["key"])
                except s3.exceptions.NoSuchKey:
                    # 목록을 읽은 뒤 지워진 파일 → 다음 실행의 scan 에서 삭제로 처리된다
                    print(f"건너뜀 (이미 삭제됨): {obj['key']}")
                    stats["vanished"] += 1
                    continue
                with conn.transaction():
                    outcome = _register_one(conn, obj["key"], obj["etag"], file_hash, size, batch_id)
                stats[outcome] += 1
                print(f"{outcome:9s} {obj['key']} sha256={file_hash[:12]}…")

        print(f"배치 {batch_id}: {dict(stats)}")
        return dict(stats)

    @task
    def sync_deletions(missing: list[str]) -> int:
        """버킷에서 사라진 문서를 DELETED 로 바꾸고, Worker 가 벡터/Iceberg 데이터를 지우도록 작업을 만든다."""
        if not missing:
            print("삭제된 문서 없음")
            return 0

        batch_id = f"{get_current_context()['run_id']}#delete"
        with _connect(autocommit=True) as conn:
            for doc_id in missing:
                with conn.transaction():
                    row = conn.execute(
                        "SELECT status, file_path FROM pdf.documents WHERE id = %s FOR UPDATE", (doc_id,)
                    ).fetchone()
                    if row is None or row[0] == "DELETED":
                        continue
                    conn.execute(
                        """
                        UPDATE pdf.documents
                        SET status = 'DELETED', deleted_at = now(), duplicate_of = NULL, updated_at = now()
                        WHERE id = %s
                        """,
                        (doc_id,),
                    )
                    if row[0] != "DUPLICATE":  # 중복본은 만든 벡터가 없다
                        _enqueue(conn, doc_id, "DELETE", batch_id)
                        _promote_duplicate(conn, doc_id, batch_id)
                print(f"삭제 표시: {row[1]}")
        return len(missing)

    @task(trigger_rule="all_done")
    def requeue_jobs() -> int:
        """수동 실행 옵션(reprocess)에 따라 재처리 작업을 만든다. 기본(none)은 아무것도 하지 않는다."""
        context = get_current_context()
        mode = context["params"]["reprocess"]
        targets = {
            "failed": ("INDEX", ["FAILED"]),
            "reembed": ("REEMBED", ["SUCCESS"]),
            "reindex_all": ("INDEX", ["SUCCESS", "FAILED"]),
        }
        if mode not in targets:
            print("재처리 옵션 없음 (reprocess=none)")
            return 0

        operation, statuses = targets[mode]
        with _connect() as conn:
            created = conn.execute(
                """
                INSERT INTO pdf.document_jobs (document_id, operation, batch_id, max_retries)
                SELECT id, %s, %s, %s FROM pdf.documents WHERE status = ANY(%s)
                ON CONFLICT (document_id) WHERE status IN ('PENDING', 'PROCESSING') DO NOTHING
                RETURNING document_id
                """,
                (operation, f"{context['run_id']}#{mode}", MAX_RETRIES, statuses),
            ).fetchall()
            if mode == "failed" and created:
                conn.execute(
                    "UPDATE pdf.documents SET status = 'PENDING', updated_at = now() WHERE id = ANY(%s)",
                    ([r[0] for r in created],),
                )
        print(f"reprocess={mode}: {operation} 작업 {len(created)}개 생성 (대상 상태 {statuses})")
        return len(created)

    @task(trigger_rule="all_done")
    def report_status() -> dict:
        """작업 현황·Worker 상태·최근 실패를 로그로 남긴다 (모니터링)."""
        with _connect() as conn:
            docs = dict(conn.execute("SELECT status, count(*) FROM pdf.documents GROUP BY 1").fetchall())
            active = conn.execute(
                """
                SELECT status, coalesce(stage, '-'), count(*) FROM pdf.document_jobs
                WHERE status IN ('PENDING', 'PROCESSING') GROUP BY 1, 2 ORDER BY 1, 2
                """
            ).fetchall()
            oldest_pending = conn.execute(
                "SELECT extract(epoch FROM now() - min(created_at))::int FROM pdf.document_jobs WHERE status = 'PENDING'"
            ).fetchone()[0]
            expired = conn.execute(
                "SELECT count(*) FROM pdf.document_jobs WHERE status = 'PROCESSING' AND lease_expires_at < now()"
            ).fetchone()[0]
            workers = conn.execute(
                """
                SELECT worker_id, current_job_id IS NOT NULL, embedding,
                       extract(epoch FROM now() - last_seen_at)::int
                FROM pdf.workers WHERE last_seen_at > now() - make_interval(secs => %s)
                ORDER BY worker_id
                """,
                (WORKER_ALIVE_SECONDS,),
            ).fetchall()
            failed = conn.execute(
                """
                SELECT file_name, left(coalesce(last_error, ''), 200) FROM pdf.documents
                WHERE status = 'FAILED' ORDER BY updated_at DESC LIMIT 10
                """
            ).fetchall()

        print("=== 문서 상태 ===")
        for status in ("PENDING", "PROCESSING", "SUCCESS", "FAILED", "DUPLICATE", "DELETED"):
            print(f"  {status:10s} {docs.get(status, 0)}")
        print("=== 진행 중 작업 (상태 / 단계) ===")
        for status, stage, count in active or [("-", "-", 0)]:
            print(f"  {status:10s} {stage:14s} {count}")
        if oldest_pending is not None:
            print(f"  가장 오래 기다린 작업: {oldest_pending}초")
        print(f"=== 살아 있는 Worker {len(workers)}개 ===")
        for worker_id, busy, embedding, seen in workers:
            print(f"  {worker_id:30s} {'처리 중' if busy else '대기'}  {embedding}  ({seen}초 전)")
        if failed:
            print("=== 최근 실패 문서 (reprocess=failed 로 재처리) ===")
            for name, error in failed:
                print(f"  {name}: {error}")

        pending = sum(c for s, _, c in active if s == "PENDING")
        if pending and not workers:
            print(
                "⚠️ 대기 중인 작업이 있는데 살아 있는 Worker 가 없습니다. "
                "pdf-embedding-worker 컨테이너를 확인하세요."
            )
        if expired:
            print(f"⚠️ lease 가 만료된 작업 {expired}개 (Worker 비정상 종료 추정, 살아 있는 Worker 가 회수함)")

        return {"documents": docs, "workers": len(workers), "pending": pending, "expired_leases": expired}

    scan = scan_storage()
    registered = register_batch.expand(batch=scan)
    deleted = sync_deletions(scan["missing"])
    requeued = requeue_jobs()
    [registered, deleted] >> requeued >> report_status()


pdf_embedding_pipeline()

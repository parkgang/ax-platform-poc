"""작업 큐(pdf.document_jobs)와 문서 상태(pdf.documents)를 다루는 SQL 모음.

[락 순서] 데드락을 피하려고 "문서 행 → 작업 행" 순서로만 잠근다 (Airflow DAG 도 같은 순서).

[fencing] 작업을 선점할 때마다 lease_token 을 새로 발급한다.
    상태를 바꾸는 UPDATE 는 모두 "WHERE lease_token = 내 토큰" 조건을 건다.
    → lease 가 만료돼 다른 Worker 가 이어받은 뒤에 늦게 끝난 이전 Worker 의 결과는 반영되지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app import config

ACTIVE_DOC_STATUSES = ("PENDING", "PROCESSING", "SUCCESS", "FAILED")
INACTIVE_DOC_STATUSES = ("DUPLICATE", "DELETED")


class LeaseLost(Exception):
    """다른 Worker 가 작업을 이어받았다 (lease 만료). 이 Worker 는 결과를 버리고 손을 뗀다."""


@dataclass
class Job:
    id: Any
    document_id: Any
    operation: str  # 실제로 수행할 작업 (문서 상태로 결정: INDEX / REEMBED / DELETE)
    lease_token: Any
    retry_count: int
    max_retries: int
    resume_stage: str | None  # 이전 시도가 실패한 단계 (같은 파일일 때만)
    document: dict = field(default_factory=dict)


def connect() -> psycopg.Connection:
    return psycopg.connect(
        config.DATABASE_URL, autocommit=True, row_factory=dict_row
    )


def apply_schema(conn: psycopg.Connection, sql: str) -> None:
    with conn.transaction():
        # 여러 init 컨테이너가 동시에 떠도 DDL 이 꼬이지 않게
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('pdf.schema'))")
        conn.execute(sql)


# ---------------------------------------------------------------------------
# Worker 생존 신호
# ---------------------------------------------------------------------------


def touch_worker(conn, worker_id: str, current_job_id=None) -> None:
    conn.execute(
        """
        INSERT INTO pdf.workers (worker_id, current_job_id, embedding)
        VALUES (%s, %s, %s)
        ON CONFLICT (worker_id) DO UPDATE
            SET last_seen_at = now(), current_job_id = EXCLUDED.current_job_id,
                embedding = EXCLUDED.embedding
        """,
        (
            worker_id,
            current_job_id,
            f"{config.EMBEDDING_MODEL}@{config.EMBEDDING_VERSION}",
        ),
    )


# ---------------------------------------------------------------------------
# 만료된 lease 회수 (Worker 비정상 종료 대응)
# ---------------------------------------------------------------------------


def recover_expired_leases(conn) -> list[dict]:
    """lease 가 만료된 PROCESSING 작업을 PENDING(재시도) 또는 FAILED(횟수 초과)로 돌린다.

    Airflow 가 없어도 Worker 들끼리 복구되도록 Worker 가 폴링할 때마다 호출한다.
    """
    expired = conn.execute(
        """
        SELECT id, document_id FROM pdf.document_jobs
        WHERE status = 'PROCESSING' AND lease_expires_at < now()
        LIMIT 100
        """
    ).fetchall()

    recovered = []
    for row in expired:
        with conn.transaction():
            conn.execute(
                "SELECT 1 FROM pdf.documents WHERE id = %s FOR UPDATE",
                (row["document_id"],),
            )
            job = conn.execute(
                """
                UPDATE pdf.document_jobs SET
                    retry_count = retry_count + 1,
                    status = CASE WHEN retry_count + 1 > max_retries THEN 'FAILED' ELSE 'PENDING' END,
                    error_message = format('lease 만료: worker %%s 응답 없음 (비정상 종료 또는 처리 시간 초과)', worker_id),
                    lease_token = NULL, lease_expires_at = NULL, available_at = now(),
                    finished_at = CASE WHEN retry_count + 1 > max_retries THEN now() END,
                    updated_at = now()
                WHERE id = %s AND status = 'PROCESSING' AND lease_expires_at < now()
                RETURNING id, document_id, status, worker_id, stage, error_message
                """,
                (row["id"],),
            ).fetchone()
            if job is None:  # 그 사이 다른 Worker 가 처리함
                continue
            _sync_document_after_attempt(conn, job["document_id"], job["status"], job["error_message"])
            _insert_log(conn, job["id"], job["document_id"], job["worker_id"], job["stage"], "WARN", job["error_message"])
            recovered.append(job)
    return recovered


# ---------------------------------------------------------------------------
# 작업 선점
# ---------------------------------------------------------------------------


def claim(conn, worker_id: str) -> Job | None:
    """대기 중인 작업 1건을 선점한다. 없으면 None.

    FOR UPDATE SKIP LOCKED: 다른 Worker 가 잠근 행은 건너뛰므로
    Worker 를 몇 개를 띄워도 같은 작업을 두 번 가져가지 않고, 서로 기다리지도 않는다.
    """
    with conn.transaction():
        job = conn.execute(
            """
            WITH picked AS (
                SELECT id FROM pdf.document_jobs
                WHERE status = 'PENDING' AND available_at <= now()
                ORDER BY available_at, created_at
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE pdf.document_jobs j SET
                status = 'PROCESSING', worker_id = %(worker)s, lease_token = gen_random_uuid(),
                locked_at = now(), lease_expires_at = now() + make_interval(secs => %(lease)s),
                started_at = now(), finished_at = NULL, updated_at = now()
            FROM picked WHERE j.id = picked.id
            RETURNING j.*
            """,
            {"worker": worker_id, "lease": config.LEASE_SECONDS},
        ).fetchone()
    if job is None:
        return None

    # 두 번째 트랜잭션: 문서 → 작업 순서로 잠그고, 문서의 "현재" 상태를 보고 할 일을 정한다.
    with conn.transaction():
        doc = conn.execute(
            "SELECT * FROM pdf.documents WHERE id = %s FOR UPDATE",
            (job["document_id"],),
        ).fetchone()

        if doc["status"] in INACTIVE_DOC_STATUSES:
            operation = "DELETE"  # 삭제됐거나 중복으로 바뀐 문서 → 데이터 정리
        elif job["operation"] == "DELETE":
            operation = "INDEX"  # 삭제 예약 후 파일이 다시 올라옴
        else:
            operation = job["operation"]

        # 같은 파일에 대한 재시도면 실패한 단계부터 이어서 한다
        same_file = (job["file_hash"] or "").strip() == doc["file_hash"].strip()
        resume_stage = job["stage"] if same_file and job["retry_count"] > 0 else None

        updated = conn.execute(
            """
            UPDATE pdf.document_jobs SET operation = %s, file_hash = %s, updated_at = now()
            WHERE id = %s AND lease_token = %s RETURNING id
            """,
            (operation, doc["file_hash"], job["id"], job["lease_token"]),
        ).fetchone()
        if updated is None:
            raise LeaseLost(str(job["id"]))

        if operation != "DELETE":
            conn.execute(
                "UPDATE pdf.documents SET status = 'PROCESSING', updated_at = now() WHERE id = %s",
                (doc["id"],),
            )

    return Job(
        id=job["id"],
        document_id=job["document_id"],
        operation=operation,
        lease_token=job["lease_token"],
        retry_count=job["retry_count"],
        max_retries=job["max_retries"],
        resume_stage=resume_stage,
        document=doc,
    )


def heartbeat(conn, job: Job) -> bool:
    """lease 를 연장한다. False 면 이미 다른 Worker 에게 넘어간 작업이다."""
    row = conn.execute(
        """
        UPDATE pdf.document_jobs
        SET lease_expires_at = now() + make_interval(secs => %s), updated_at = now()
        WHERE id = %s AND lease_token = %s AND status = 'PROCESSING'
        RETURNING id
        """,
        (config.LEASE_SECONDS, job.id, job.lease_token),
    ).fetchone()
    return row is not None


def set_stage(conn, job: Job, stage: str) -> None:
    row = conn.execute(
        """
        UPDATE pdf.document_jobs SET stage = %s, updated_at = now()
        WHERE id = %s AND lease_token = %s AND status = 'PROCESSING'
        RETURNING id
        """,
        (stage, job.id, job.lease_token),
    ).fetchone()
    if row is None:
        raise LeaseLost(str(job.id))


def log(conn, job: Job, worker_id: str, stage: str | None, level: str, message: str, elapsed_ms: int | None = None) -> None:
    _insert_log(conn, job.id, job.document_id, worker_id, stage, level, message, elapsed_ms)


def _insert_log(conn, job_id, document_id, worker_id, stage, level, message, elapsed_ms=None) -> None:
    conn.execute(
        """
        INSERT INTO pdf.document_job_logs (job_id, document_id, worker_id, stage, level, message, elapsed_ms)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (job_id, document_id, worker_id, stage, level, message[:4000], elapsed_ms),
    )


# ---------------------------------------------------------------------------
# 작업 종료
# ---------------------------------------------------------------------------


def complete(conn, job: Job, result: dict) -> str:
    """처리 성공. 처리하는 동안 문서가 바뀌었으면(파일 교체·삭제) 작업을 다시 대기열에 넣는다.

    반환: 'SUCCESS' 또는 'REQUEUED'
    """
    with conn.transaction():
        doc = conn.execute(
            "SELECT status, file_hash FROM pdf.documents WHERE id = %s FOR UPDATE",
            (job.document_id,),
        ).fetchone()

        started_hash = job.document["file_hash"]
        is_active = doc["status"] not in INACTIVE_DOC_STATUSES
        changed = (
            doc["file_hash"] != started_hash
            or is_active != (job.operation != "DELETE")
        )

        if changed:
            row = conn.execute(
                """
                UPDATE pdf.document_jobs SET
                    status = 'PENDING', stage = NULL, operation = %s, lease_token = NULL,
                    lease_expires_at = NULL, available_at = now(), updated_at = now(),
                    error_message = '처리 중 문서가 변경되어 다시 처리합니다'
                WHERE id = %s AND lease_token = %s AND status = 'PROCESSING'
                RETURNING id
                """,
                ("INDEX" if is_active else "DELETE", job.id, job.lease_token),
            ).fetchone()
            if row is None:
                raise LeaseLost(str(job.id))
            if is_active:
                conn.execute(
                    "UPDATE pdf.documents SET status = 'PENDING', updated_at = now() WHERE id = %s",
                    (job.document_id,),
                )
            return "REQUEUED"

        row = conn.execute(
            """
            UPDATE pdf.document_jobs SET
                status = 'SUCCESS', stage = 'SUCCESS', error_message = NULL, lease_token = NULL,
                lease_expires_at = NULL, finished_at = now(), updated_at = now()
            WHERE id = %s AND lease_token = %s AND status = 'PROCESSING'
            RETURNING id
            """,
            (job.id, job.lease_token),
        ).fetchone()
        if row is None:
            raise LeaseLost(str(job.id))

        if job.operation != "DELETE":
            conn.execute(
                """
                UPDATE pdf.documents SET
                    status = 'SUCCESS', last_error = NULL, indexed_at = now(), updated_at = now(),
                    page_count = %(page_count)s, chunk_count = %(chunk_count)s, ocr_mode = %(ocr_mode)s,
                    parser_version = %(parser_version)s, chunking_version = %(chunking_version)s,
                    embedding_model = %(embedding_model)s, embedding_version = %(embedding_version)s
                WHERE id = %(id)s
                """,
                {**result, "id": job.document_id},
            )
        return "SUCCESS"


def fail(conn, job: Job, stage: str | None, error: str, permanent: bool) -> str:
    """처리 실패. 재시도 횟수가 남았으면 backoff 후 PENDING, 아니면 FAILED.

    반환: 바뀐 작업 상태 ('PENDING' / 'FAILED')
    """
    with conn.transaction():
        conn.execute(
            "SELECT 1 FROM pdf.documents WHERE id = %s FOR UPDATE",
            (job.document_id,),
        )
        row = conn.execute(
            """
            UPDATE pdf.document_jobs SET
                retry_count = retry_count + 1,
                status = CASE WHEN %(permanent)s OR retry_count + 1 > max_retries
                              THEN 'FAILED' ELSE 'PENDING' END,
                stage = %(stage)s, error_message = %(error)s,
                lease_token = NULL, lease_expires_at = NULL,
                available_at = now() + make_interval(
                    secs => least(3600, %(backoff)s * power(2, retry_count))),
                finished_at = CASE WHEN %(permanent)s OR retry_count + 1 > max_retries
                                   THEN now() END,
                updated_at = now()
            WHERE id = %(id)s AND lease_token = %(token)s AND status = 'PROCESSING'
            RETURNING status
            """,
            {
                "permanent": permanent,
                "stage": stage,
                "error": error[:4000],
                "backoff": config.RETRY_BACKOFF_SECONDS,
                "id": job.id,
                "token": job.lease_token,
            },
        ).fetchone()
        if row is None:
            raise LeaseLost(str(job.id))
        _sync_document_after_attempt(conn, job.document_id, row["status"], error)
        return row["status"]


def _sync_document_after_attempt(conn, document_id, job_status: str, error: str | None) -> None:
    """작업이 재시도 대기/최종 실패로 바뀌면 문서 상태도 맞춘다 (삭제·중복 문서는 그대로)."""
    conn.execute(
        """
        UPDATE pdf.documents SET status = %s, last_error = %s, updated_at = now()
        WHERE id = %s AND status NOT IN ('DUPLICATE', 'DELETED')
        """,
        ("FAILED" if job_status == "FAILED" else "PENDING", (error or "")[:4000], document_id),
    )

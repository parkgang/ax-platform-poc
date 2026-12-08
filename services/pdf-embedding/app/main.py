"""PDF 임베딩 Worker 진입점: 작업 큐를 폴링하며 1건씩 처리한다.

    while True:
        만료된 lease 회수 (죽은 Worker 의 작업을 재시도 대기열로)
        작업 1건 선점 (FOR UPDATE SKIP LOCKED)
        처리 (heartbeat 스레드가 lease 연장) → 성공 / 재시도 대기 / 실패

- Stateless: 상태는 전부 PostgreSQL·SeaweedFS·Qdrant·Iceberg 에 있다. 컨테이너를 늘리기만 하면 처리량이 늘어난다.
      docker compose up -d --scale pdf-embedding-worker=3
- 종료 신호(SIGTERM)를 받으면 지금 작업을 끝내고 종료한다.
  강제 종료되면 lease 가 만료된 뒤 다른 Worker 가 이어받는다.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
import traceback

import psycopg

from app import config
from app.errors import PermanentError
from app.pipeline import Pipeline, StageReporter
from app.repositories import job_repository as repo
from app.repositories.job_repository import Job, LeaseLost

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("pdf-worker")

stop_event = threading.Event()


class Heartbeat(threading.Thread):
    """처리 중인 작업의 lease 를 주기적으로 연장한다 (별도 DB 연결 사용)."""

    def __init__(self, job: Job) -> None:
        super().__init__(daemon=True)
        self.job = job
        self.lost = False  # 다른 Worker 에게 넘어감
        self._done = threading.Event()
        self._begin = time.monotonic()

    def run(self) -> None:
        conn = None
        while not self._done.wait(config.HEARTBEAT_SECONDS):
            if time.monotonic() - self._begin > config.JOB_TIMEOUT_SECONDS:
                # 처리가 멈춘 것으로 보고 연장을 멈춘다 → lease 만료 후 다른 Worker 가 재시도
                logger.error("작업 시간 초과(%ss): lease 연장 중단 %s", config.JOB_TIMEOUT_SECONDS, self.job.id)
                return
            try:
                conn = conn or repo.connect()
                if not repo.heartbeat(conn, self.job):
                    self.lost = True
                    logger.warning("lease 를 잃음 (다른 Worker 가 이어받음): %s", self.job.id)
                    return
                repo.touch_worker(conn, config.WORKER_ID, self.job.id)
            except psycopg.Error as error:  # DB 순단: lease 여유 시간 안에 다시 시도
                logger.warning("heartbeat 실패: %s", error)
                conn = None
        if conn:
            conn.close()

    def stop(self) -> None:
        self._done.set()


def run_job(conn, pipeline: Pipeline, job: Job) -> None:
    doc = job.document
    logger.info(
        "작업 시작 %s op=%s file=%s retry=%d%s",
        job.id, job.operation, doc["file_name"], job.retry_count,
        f" resume={job.resume_stage}" if job.resume_stage else "",
    )
    heartbeat = Heartbeat(job)
    heartbeat.start()
    report = StageReporter(conn, job, config.WORKER_ID, heartbeat)
    try:
        result = pipeline.run(job, report)
        outcome = repo.complete(conn, job, result)
        logger.info("작업 %s %s: %s", outcome, job.id, doc["file_name"])
    except LeaseLost:
        logger.warning("lease 를 잃어 결과를 버림: %s", job.id)
    except psycopg.OperationalError:
        raise  # DB 연결 문제 → 메인 루프에서 재연결. 작업은 lease 만료 후 재시도된다.
    except Exception as error:
        permanent = isinstance(error, PermanentError)
        message = f"{type(error).__name__}: {error}"
        logger.exception("작업 실패 %s stage=%s", job.id, report.current)
        try:
            status = repo.fail(conn, job, report.current, message, permanent)
            repo.log(conn, job, config.WORKER_ID, report.current, "ERROR",
                     f"{message}\n{traceback.format_exc(limit=5)}")
            logger.info("작업 %s → %s", job.id, status)
        except LeaseLost:
            logger.warning("lease 를 잃어 실패 기록을 건너뜀: %s", job.id)
    finally:
        heartbeat.stop()


def connect_with_retry():
    delay = 2
    while not stop_event.is_set():
        try:
            return repo.connect()
        except psycopg.OperationalError as error:
            logger.warning("DB 연결 실패, %ds 후 재시도: %s", delay, error)
            stop_event.wait(delay)
            delay = min(delay * 2, 30)
    raise SystemExit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
    signal.signal(signal.SIGINT, lambda *_: stop_event.set())

    logger.info(
        "Worker 시작 id=%s embedding=%s(%s@%s) chunk=%d/%d",
        config.WORKER_ID, config.EMBEDDING_BACKEND, config.EMBEDDING_MODEL,
        config.EMBEDDING_VERSION, config.CHUNK_SIZE, config.CHUNK_OVERLAP,
    )
    pipeline = Pipeline()
    pipeline.warm_up()
    logger.info("모델 로딩 완료")

    conn = connect_with_retry()
    while not stop_event.is_set():
        try:
            repo.touch_worker(conn, config.WORKER_ID)
            for job in repo.recover_expired_leases(conn):
                logger.warning("lease 만료 작업 회수 %s → %s (%s)", job["id"], job["status"], job["error_message"])

            job = repo.claim(conn, config.WORKER_ID)
            if job is None:
                stop_event.wait(config.POLL_INTERVAL_SECONDS)
                continue
            run_job(conn, pipeline, job)
        except LeaseLost as error:
            logger.warning("lease 를 잃음: %s", error)
        except psycopg.OperationalError as error:
            logger.warning("DB 오류, 재연결: %s", error)
            try:
                conn.close()
            except Exception:
                pass
            stop_event.wait(3)
            conn = connect_with_retry()

    logger.info("Worker 종료")


if __name__ == "__main__":
    main()

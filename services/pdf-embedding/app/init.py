"""기동 시 1회 실행 (pdf-embedding-init): 작업 DB 스키마, 버킷, Iceberg 테이블을 준비하고 시드 PDF 를 올린다.

모두 "없으면 만든다/올린다"라서 몇 번 실행해도 안전하다.
시드 PDF(PDF_SEED_DIR)는 버킷에 올리기만 한다. 등록·처리는 Airflow DAG 와 Worker 가 한다.
Qdrant 컬렉션은 벡터 차원을 알아야 해서 Worker 가 첫 임베딩 때 만든다.
"""

import logging
import os
import time
from pathlib import Path

from app import config
from app.repositories import job_repository as repo
from app.services import iceberg_service, storage_service
from app.upload import upload_path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("pdf-init")


def wait_for(what: str, fn, timeout: int = 180):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return fn()
        except Exception as error:
            if time.monotonic() > deadline:
                raise
            logger.info("%s 대기 중: %s", what, error)
            time.sleep(3)


def main() -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text()

    def apply_schema():
        with repo.connect() as conn:
            repo.apply_schema(conn, sql)

    wait_for("PostgreSQL", apply_schema)
    logger.info("스키마 적용: pdf.documents / document_jobs / document_job_logs / workers")

    for bucket in (config.PDF_BUCKET, config.ARTIFACT_BUCKET):
        wait_for(f"버킷 {bucket}", lambda b=bucket: storage_service.ensure_bucket(b))
    logger.info("버킷 준비: %s, %s", config.PDF_BUCKET, config.ARTIFACT_BUCKET)

    wait_for("Iceberg", iceberg_service.ensure_table)
    logger.info("Iceberg 테이블 준비: %s", iceberg_service.identifier())

    seed_pdfs()


def seed_pdfs() -> None:
    """PDF_SEED_DIR 의 PDF 를 s3://pdf/<PDF_SEED_PREFIX> 로 올린다 (이미 같은 파일이 있으면 건너뜀).

    시드 파일을 버킷에서 지우면 다음 기동 때 다시 올라온다 (ontology-init 의 MERGE 와 같은 성격).
    끄려면 PDF_SEED_DIR 을 빈 값으로 둔다.
    """
    seed_dir = os.getenv("PDF_SEED_DIR", "")
    prefix = os.getenv("PDF_SEED_PREFIX", "seed/")
    if not seed_dir:
        logger.info("시드 PDF 없음 (PDF_SEED_DIR 미설정)")
        return
    if not Path(seed_dir).is_dir():
        logger.warning("시드 폴더가 없습니다: %s (건너뜀)", seed_dir)
        return
    stats = upload_path(seed_dir, prefix)
    logger.info(
        "시드 PDF: s3://%s/%s 업로드 %d개, 이미 있어서 건너뜀 %d개",
        config.PDF_BUCKET, prefix, stats["uploaded"], stats["skipped"],
    )


if __name__ == "__main__":
    main()

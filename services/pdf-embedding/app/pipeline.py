"""문서 1건 처리: PARSING → CHUNKING → EMBEDDING → VECTOR_UPSERT → ICEBERG_WRITE

각 단계는 멱등하다 (몇 번 다시 실행해도 결과가 같다).
    PARSING       결과를 SeaweedFS 캐시(pdf-artifacts)에 저장 → 재시도 때 OCR 을 다시 하지 않는다
    CHUNKING      캐시된 파싱 결과에서 매번 다시 계산 (빠르고 결정적)
    EMBEDDING     -
    VECTOR_UPSERT 결정적 Point ID 로 upsert → 이전 버전/남는 Point 삭제
    ICEBERG_WRITE document_id 기준 overwrite

실패한 단계부터 이어서 하기:
    - PARSING 이후 단계에서 실패 → 파싱 캐시를 쓰므로 OCR 은 건너뛴다
    - ICEBERG_WRITE 에서 실패 → 임베딩·Qdrant 는 이미 끝났으므로 건너뛴다
Qdrant 와 Iceberg 는 분산 트랜잭션으로 묶지 않는다. 둘 다 멱등이라 실패한 쪽만 다시 하면 맞춰진다.
"""

from __future__ import annotations

import logging
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from app import config
from app.errors import PermanentError
from app.repositories import job_repository as repo
from app.repositories.job_repository import Job, LeaseLost
from app.services import iceberg_service, qdrant_service, storage_service
from app.services.chunk_service import Chunker
from app.services.embedding_service import create_embedder, embed_all
from app.services.parser_service import PdfParser

logger = logging.getLogger(__name__)

PARSED_ARTIFACT = "docling.json.gz"


class StageReporter:
    """단계 전환을 DB 에 기록하고(stage 컬럼 + 로그), lease 를 잃었으면 다음 단계로 넘어가지 않는다."""

    def __init__(self, conn, job: Job, worker_id: str, heartbeat) -> None:
        self.conn, self.job, self.worker_id, self.heartbeat = conn, job, worker_id, heartbeat
        self.current: str | None = None

    @contextmanager
    def stage(self, name: str):
        if self.heartbeat.lost:
            raise LeaseLost(str(self.job.id))
        self.current = name
        repo.set_stage(self.conn, self.job, name)
        started = time.monotonic()
        notes: list[str] = []
        yield notes  # 단계 안에서 notes.append("...") 로 로그 메시지를 덧붙인다
        elapsed = int((time.monotonic() - started) * 1000)
        message = f"{name} 완료" + (f": {', '.join(notes)}" if notes else "")
        repo.log(self.conn, self.job, self.worker_id, name, "INFO", message, elapsed)
        logger.info("[%s] %s (%dms)", self.job.document["file_name"], message, elapsed)


class Pipeline:
    """Worker 프로세스당 1개. 파서·토크나이저·임베딩 모델을 한 번만 올려서 재사용한다."""

    def __init__(self) -> None:
        self.parser = PdfParser()
        self.chunker = Chunker()
        self.embedder = create_embedder()

    def warm_up(self) -> None:
        self.parser.warm_up()

    def run(self, job: Job, report: StageReporter) -> dict:
        doc = job.document

        if job.operation == "DELETE":
            with report.stage("CLEANUP") as notes:
                qdrant_service.delete_document(doc["id"])
                iceberg_service.delete_document(doc["id"])
                notes.append(f"캐시 {storage_service.delete_artifacts(doc['id'])}개 삭제")
            return {}

        if job.operation == "REEMBED" and self._already_current(doc):
            logger.info("[%s] 이미 현재 임베딩 버전이라 건너뜀", doc["file_name"])
            return self._result_from(doc)

        chunks, meta = None, None
        if job.operation == "REEMBED":
            # 모델 변경 재처리: Iceberg 에 보관한 청크를 그대로 쓰고 파싱·청킹을 건너뛴다
            with report.stage("CHUNKING") as notes:
                loaded = iceberg_service.read_chunks(doc)
                if loaded:
                    chunks, versions = loaded
                    meta = {**versions, "page_count": doc["page_count"], "ocr_mode": doc["ocr_mode"]}
                    notes.append(f"Iceberg 에서 청크 {len(chunks)}개 로드")
                else:
                    notes.append("Iceberg 에 청크가 없어 파싱부터 다시")

        if chunks is None:
            parsed, meta = self._parse(job, report)
            with report.stage("CHUNKING") as notes:
                chunks = [c.as_dict() for c in self.chunker.chunk(parsed)]
                if not chunks:
                    raise PermanentError("청크가 0개입니다 (본문 텍스트 없음)")
                notes.append(f"청크 {len(chunks)}개, 최대 {max(c['token_count'] for c in chunks)} 토큰")
            meta = {**meta, "parser_version": config.PARSER_VERSION, "chunking_version": config.CHUNKING_VERSION}

        if job.resume_stage == "ICEBERG_WRITE":
            logger.info("[%s] 이전 시도에서 Qdrant 저장까지 끝남 → ICEBERG_WRITE 부터", doc["file_name"])
        else:
            with report.stage("EMBEDDING") as notes:
                vectors = embed_all(self.embedder, [c["content"] for c in chunks])
                notes.append(f"{len(vectors)}개 x {len(vectors[0])}차원")
            with report.stage("VECTOR_UPSERT"):
                qdrant_service.ensure_collection(len(vectors[0]))
                qdrant_service.upsert_chunks(doc, chunks, vectors)
                qdrant_service.delete_stale(doc["id"], len(chunks))

        with report.stage("ICEBERG_WRITE"):
            iceberg_service.write_chunks(doc, chunks, meta["parser_version"], meta["chunking_version"])

        return {
            "page_count": meta["page_count"],
            "chunk_count": len(chunks),
            "ocr_mode": meta["ocr_mode"],
            "parser_version": meta["parser_version"],
            "chunking_version": meta["chunking_version"],
            "embedding_model": config.EMBEDDING_MODEL,
            "embedding_version": config.EMBEDDING_VERSION,
        }

    def _parse(self, job: Job, report: StageReporter):
        """파싱 결과(DoclingDocument)를 돌려준다. 캐시가 있으면 OCR 없이 캐시를 쓴다."""
        from docling_core.types.doc import DoclingDocument

        doc = job.document
        key = storage_service.artifact_key(doc["id"], doc["file_hash"], PARSED_ARTIFACT)

        with report.stage("PARSING") as notes:
            cached = storage_service.get_json(key)
            if cached is not None:
                notes.append("파싱 캐시 사용")
                return DoclingDocument.model_validate(cached["document"]), cached["meta"]

            with tempfile.TemporaryDirectory() as tmp:
                local = Path(tmp) / "source.pdf"
                storage_service.download(doc["bucket"], doc["file_path"], local)
                result = self.parser.parse(local)

            meta = {"page_count": result.page_count, "ocr_mode": result.ocr_mode, "quality": result.quality}
            storage_service.put_json(key, {"meta": meta, "document": result.document.export_to_dict()})
            notes.append(f"{result.page_count}페이지, {result.ocr_mode}, 품질 {result.quality}")
            return result.document, meta

    @staticmethod
    def _already_current(doc: dict) -> bool:
        return (
            doc["status"] == "SUCCESS"
            and doc["embedding_model"] == config.EMBEDDING_MODEL
            and doc["embedding_version"] == config.EMBEDDING_VERSION
        )

    @staticmethod
    def _result_from(doc: dict) -> dict:
        keys = ("page_count", "chunk_count", "ocr_mode", "parser_version", "chunking_version",
                "embedding_model", "embedding_version")
        return {k: doc[k] for k in keys}

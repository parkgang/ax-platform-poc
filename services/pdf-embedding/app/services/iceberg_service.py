"""Iceberg 저장: 청크 원문·메타데이터 장기 보관 (iceberg.pdf.document_chunks, Trino 로 조회 가능).

- 문서 단위 overwrite(document_id = X 인 행을 지우고 새로 쓰기)를 한 커밋으로 처리한다 → 몇 번 다시 써도 결과가 같다.
- 여러 Worker 가 동시에 커밋하면 Iceberg 낙관적 동시성 충돌(CommitFailedException)이 난다.
  다른 문서끼리의 충돌이라 테이블을 새로 읽고 다시 커밋하면 된다 → 재시도.
- 임베딩 모델을 바꿀 때(REEMBED)는 여기 저장된 청크를 읽어서 파싱 없이 다시 임베딩한다.
- 문서 1개 = 커밋 1번이라 작은 파일이 많이 생긴다. 주기적으로 Trino 에서 정리한다:
    ALTER TABLE iceberg.pdf.document_chunks EXECUTE optimize;
    ALTER TABLE iceberg.pdf.document_chunks EXECUTE expire_snapshots(retention_threshold => '7d');
"""

from __future__ import annotations

import random
import time
from datetime import datetime, timezone
from functools import lru_cache

import pyarrow as pa
from pyiceberg.catalog import load_catalog
from pyiceberg.exceptions import CommitFailedException
from pyiceberg.expressions import And, EqualTo

from app import config
from app.retry import retry

SCHEMA = pa.schema(
    [
        pa.field("document_id", pa.string()),
        pa.field("chunk_id", pa.string()),
        pa.field("chunk_index", pa.int32()),
        pa.field("file_name", pa.string()),
        pa.field("file_path", pa.string()),
        pa.field("page_number", pa.int32()),
        pa.field("page_numbers", pa.list_(pa.int32())),
        pa.field("headings", pa.list_(pa.string())),
        pa.field("content", pa.string()),
        pa.field("token_count", pa.int32()),
        pa.field("file_hash", pa.string()),
        pa.field("parser_version", pa.string()),
        pa.field("chunking_version", pa.string()),
        pa.field("embedding_model", pa.string()),
        pa.field("embedding_version", pa.string()),
        pa.field("processed_at", pa.timestamp("us", tz="UTC")),
    ]
)


@lru_cache(maxsize=1)
def catalog():
    return load_catalog(
        "rest",
        **{
            "type": "rest",
            "uri": config.ICEBERG_REST_URL,
            "s3.endpoint": config.S3_ENDPOINT,
            "s3.access-key-id": config.S3_ACCESS_KEY,
            "s3.secret-access-key": config.S3_SECRET_KEY,
            "s3.region": config.S3_REGION,
            "s3.path-style-access": "true",
        },
    )


def identifier() -> str:
    return f"{config.ICEBERG_NAMESPACE}.{config.ICEBERG_TABLE}"


def ensure_table() -> None:
    catalog().create_namespace_if_not_exists(config.ICEBERG_NAMESPACE)
    catalog().create_table_if_not_exists(identifier(), schema=SCHEMA)


def _load_table():
    return retry(lambda: catalog().load_table(identifier()), what="Iceberg 테이블 로드")


def _commit_with_retry(action, what: str, attempts: int = 8) -> None:
    for attempt in range(1, attempts + 1):
        table = _load_table()  # 매번 최신 메타데이터를 다시 읽는다
        try:
            action(table)
            return
        except CommitFailedException:
            if attempt == attempts:
                raise
            time.sleep(min(10.0, 0.5 * 2 ** (attempt - 1)) * (0.5 + random.random()))


def write_chunks(document: dict, chunks: list[dict], parser_version: str, chunking_version: str) -> None:
    doc_id = str(document["id"])
    now = datetime.now(timezone.utc)
    rows = [
        {
            "document_id": doc_id,
            "chunk_id": f"{doc_id}-{c['chunk_index']:05d}",
            "chunk_index": c["chunk_index"],
            "file_name": document["file_name"],
            "file_path": document["file_path"],
            "page_number": c["page_number"],
            "page_numbers": c["page_numbers"],
            "headings": c["headings"],
            "content": c["content"],
            "token_count": c["token_count"],
            "file_hash": document["file_hash"].strip(),
            "parser_version": parser_version,
            "chunking_version": chunking_version,
            "embedding_model": config.EMBEDDING_MODEL,
            "embedding_version": config.EMBEDDING_VERSION,
            "processed_at": now,
        }
        for c in chunks
    ]
    data = pa.Table.from_pylist(rows, schema=SCHEMA)
    _commit_with_retry(
        lambda table: table.overwrite(data, overwrite_filter=EqualTo("document_id", doc_id)),
        what="Iceberg overwrite",
    )


def read_chunks(document: dict) -> tuple[list[dict], dict] | None:
    """REEMBED 용: 현재 파일 해시로 저장된 청크를 읽는다. 없으면 None (→ 파싱부터 다시)."""
    table = _load_table()
    rows = (
        table.scan(
            row_filter=And(
                EqualTo("document_id", str(document["id"])),
                EqualTo("file_hash", document["file_hash"].strip()),
            )
        )
        .to_arrow()
        .to_pylist()
    )
    if not rows:
        return None
    rows.sort(key=lambda r: r["chunk_index"])
    chunks = [
        {
            "chunk_index": r["chunk_index"],
            "content": r["content"],
            "page_number": r["page_number"],
            "page_numbers": r["page_numbers"] or [],
            "headings": r["headings"] or [],
            "token_count": r["token_count"],
        }
        for r in rows
    ]
    versions = {"parser_version": rows[0]["parser_version"], "chunking_version": rows[0]["chunking_version"]}
    return chunks, versions


def delete_document(document_id) -> None:
    _commit_with_retry(
        lambda table: table.delete(delete_filter=EqualTo("document_id", str(document_id))),
        what="Iceberg delete",
    )

"""Qdrant 저장: 컬렉션 1개(documents)에 모든 PDF 의 청크를 넣는다.

- Point ID = uuid5(document_id, chunk_index, embedding_model, embedding_version)
  → 같은 문서·같은 청크·같은 임베딩 버전은 항상 같은 ID 라서 재처리해도 중복 Point 가 생기지 않는다.
- 벡터는 이름 있는 벡터(named vector) "dense" 로 저장하고, Hybrid Search 용 "sparse" 슬롯을 미리 만들어 둔다.
- 업서트가 끝난 뒤에 "이번 결과에 없는 이전 Point"(청크 수가 줄었거나 이전 임베딩 버전)를 지운다.
  지우기 전에 새 Point 를 먼저 넣으므로 재처리 중에도 검색 결과가 비지 않는다.
"""

from __future__ import annotations

import uuid
from functools import lru_cache

from qdrant_client import QdrantClient, models

from app import config
from app.retry import retry

DENSE = "dense"
SPARSE = "sparse"
POINT_NAMESPACE = uuid.UUID("6f1c7a52-3d0e-4b8e-9c55-8f0d2a1b7e41")

# 검색 필터로 쓸 payload 필드 → 인덱스
PAYLOAD_INDEXES = {
    "document_id": models.PayloadSchemaType.KEYWORD,
    "file_name": models.PayloadSchemaType.KEYWORD,
    "file_hash": models.PayloadSchemaType.KEYWORD,
    "embedding_version": models.PayloadSchemaType.KEYWORD,
    "page_number": models.PayloadSchemaType.INTEGER,
    "chunk_index": models.PayloadSchemaType.INTEGER,
}


@lru_cache(maxsize=1)
def client() -> QdrantClient:
    return QdrantClient(url=config.QDRANT_URL, timeout=60)


def point_id(document_id, chunk_index: int) -> str:
    key = f"{document_id}:{chunk_index}:{config.EMBEDDING_MODEL}:{config.EMBEDDING_VERSION}"
    return str(uuid.uuid5(POINT_NAMESPACE, key))


def ensure_collection(dim: int) -> None:
    c = client()
    name = config.QDRANT_COLLECTION
    if c.collection_exists(name):
        existing = c.get_collection(name).config.params.vectors
        size = existing[DENSE].size if isinstance(existing, dict) and DENSE in existing else None
        if size != dim:
            raise RuntimeError(
                f"Qdrant 컬렉션 '{name}' 의 dense 벡터 차원({size})이 현재 임베딩 차원({dim})과 다릅니다. "
                "차원이 다른 모델로 바꿀 때는 QDRANT_COLLECTION 을 새 이름으로 지정하세요."
            )
        return

    c.create_collection(
        collection_name=name,
        vectors_config={DENSE: models.VectorParams(size=dim, distance=models.Distance.COSINE)},
        sparse_vectors_config={SPARSE: models.SparseVectorParams()},
    )
    for field, schema in PAYLOAD_INDEXES.items():
        c.create_payload_index(collection_name=name, field_name=field, field_schema=schema)


def upsert_chunks(document: dict, chunks: list[dict], vectors: list[list[float]]) -> None:
    doc_id = str(document["id"])
    points = [
        models.PointStruct(
            id=point_id(doc_id, chunk["chunk_index"]),
            vector={DENSE: vector},
            payload={
                "document_id": doc_id,
                "chunk_id": f"{doc_id}-{chunk['chunk_index']:05d}",
                "chunk_index": chunk["chunk_index"],
                "file_name": document["file_name"],
                "file_path": document["file_path"],
                "file_hash": document["file_hash"].strip(),
                "page_number": chunk["page_number"],
                "page_numbers": chunk["page_numbers"],
                "headings": chunk["headings"],
                "content": chunk["content"],
                "embedding_model": config.EMBEDDING_MODEL,
                "embedding_version": config.EMBEDDING_VERSION,
            },
        )
        for chunk, vector in zip(chunks, vectors)
    ]
    for start in range(0, len(points), config.QDRANT_UPSERT_BATCH):
        batch = points[start : start + config.QDRANT_UPSERT_BATCH]
        retry(
            lambda: client().upsert(collection_name=config.QDRANT_COLLECTION, points=batch, wait=True),
            what="Qdrant upsert",
        )


def delete_stale(document_id, chunk_count: int) -> None:
    """이번 처리 결과에 없는 이 문서의 Point 를 지운다: 이전 임베딩 버전 or 줄어든 청크."""
    stale = models.Filter(
        must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=str(document_id)))],
        should=[
            models.Filter(
                must_not=[
                    models.FieldCondition(
                        key="embedding_version", match=models.MatchValue(value=config.EMBEDDING_VERSION)
                    )
                ]
            ),
            models.FieldCondition(key="chunk_index", range=models.Range(gte=chunk_count)),
        ],
    )
    _delete(stale)


def delete_document(document_id) -> None:
    _delete(
        models.Filter(
            must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=str(document_id)))]
        )
    )


def _delete(selector: models.Filter) -> None:
    if not client().collection_exists(config.QDRANT_COLLECTION):
        return
    retry(
        lambda: client().delete(
            collection_name=config.QDRANT_COLLECTION,
            points_selector=models.FilterSelector(filter=selector),
            wait=True,
        ),
        what="Qdrant delete",
    )

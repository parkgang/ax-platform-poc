"""BGE-M3 Dense 임베딩. backend 는 EMBEDDING_BACKEND 로 고른다.

- ollama (기본)          : 호스트의 Ollama(bge-m3)를 HTTP 로 호출. Mac 에서는 Metal GPU 를 써서 빠르다.
                           Worker 를 늘려도 Ollama 1대를 같이 쓰므로, 대량 처리 시에는 임베딩 서버가 병목이 된다.
- sentence_transformers : Worker 프로세스 안에 모델을 올린다. CUDA 가 있으면 GPU, 없으면 CPU.
                           GPU 노드에서 Worker 를 수평 확장할 때 쓴다. (모델 ~2.3GB 를 처음 1회 다운로드)

두 backend 의 벡터는 완전히 같지 않을 수 있으므로 backend 를 바꾸면 EMBEDDING_VERSION 도 올린다.
Hybrid Search 확장: Qdrant 컬렉션에 sparse 벡터 슬롯을 미리 만들어 둔다 (qdrant_service).
BGE-M3 sparse 는 FlagEmbedding(BGEM3FlagModel) backend 를 추가해 같은 Point 에 채우면 된다.
"""

from __future__ import annotations

import logging

import requests

from app import config
from app.retry import retry

logger = logging.getLogger(__name__)


class OllamaEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        def call():
            response = requests.post(
                f"{config.OLLAMA_URL}/api/embed",
                json={"model": config.OLLAMA_MODEL, "input": texts},
                timeout=300,
            )
            response.raise_for_status()
            return response.json()["embeddings"]

        return retry(call, what="Ollama 임베딩")


class SentenceTransformerEmbedder:
    def __init__(self) -> None:
        from sentence_transformers import SentenceTransformer

        device = None if config.EMBEDDING_DEVICE == "auto" else config.EMBEDDING_DEVICE
        self._model = SentenceTransformer(config.EMBEDDING_MODEL, device=device)
        logger.info("임베딩 모델 로드: %s (device=%s)", config.EMBEDDING_MODEL, self._model.device)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(
            texts,
            batch_size=config.EMBEDDING_BATCH_SIZE,
            normalize_embeddings=True,  # cosine 거리 기준
            show_progress_bar=False,
        )
        return vectors.tolist()


def create_embedder():
    if config.EMBEDDING_BACKEND == "ollama":
        return OllamaEmbedder()
    if config.EMBEDDING_BACKEND == "sentence_transformers":
        return SentenceTransformerEmbedder()
    raise ValueError(f"알 수 없는 EMBEDDING_BACKEND: {config.EMBEDDING_BACKEND}")


def embed_all(embedder, texts: list[str]) -> list[list[float]]:
    """EMBEDDING_BATCH_SIZE 단위로 나눠서 임베딩한다."""
    vectors: list[list[float]] = []
    for start in range(0, len(texts), config.EMBEDDING_BATCH_SIZE):
        vectors.extend(embedder.embed(texts[start : start + config.EMBEDDING_BATCH_SIZE]))
    return vectors

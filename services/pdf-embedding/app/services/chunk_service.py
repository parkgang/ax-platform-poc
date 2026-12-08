"""문서 구조 기반 청킹 (Docling HybridChunker) + 같은 절(section) 안에서만 overlap.

- HybridChunker: 제목/문단/표 경계를 따라 자르고, 토큰 한도를 넘는 덩어리만 더 쪼갠다.
  merge_peers=True 로 같은 제목 아래의 짧은 조각들은 합친다.
- 토큰 수는 임베딩 모델(bge-m3)과 같은 토크나이저로 잰다 → 임베딩 입력 한도와 정확히 맞는다.
  bge-m3 토크나이저(XLM-R SentencePiece)는 한국어를 음절/형태 단위로 잘 다룬다.
- overlap: HybridChunker 에는 overlap 이 없어서 직접 붙인다.
  "같은 제목 아래에서 긴 본문이 잘린 경우"에만 앞 청크의 끝부분(CHUNK_OVERLAP 토큰)을 앞에 붙인다.
  절이 바뀌는 경계에서는 붙이지 않는다 (다른 주제가 섞이면 검색 품질이 떨어진다).
- 최종 청크 크기 ≤ CHUNK_SIZE 가 되도록 HybridChunker 한도를 CHUNK_SIZE - CHUNK_OVERLAP 으로 잡는다.
- 각 청크 앞에는 소속 제목(headings)을 붙인다 → "이 조각이 문서의 어느 부분인지"까지 임베딩된다.
- 표는 Markdown 표로 직렬화한다. 기본(triplet: "행, 열 = 값")은 영수증·강의계획서처럼
  "라벨 | 값 | 라벨 | 값" 형태의 서식 표에서 "영수번호, 2 = 발행일자" 처럼 라벨-값 관계를 잃는다.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from app import config
from app.services.parser_service import nfc


@dataclass
class Chunk:
    chunk_index: int
    content: str  # 임베딩·검색에 쓰는 최종 텍스트 (제목 + overlap + 본문, NFC)
    page_number: int | None  # 청크가 시작하는 페이지
    page_numbers: list[int]  # 청크가 걸쳐 있는 모든 페이지
    headings: list[str]
    token_count: int

    def as_dict(self) -> dict:
        return asdict(self)


class Chunker:
    """Worker 프로세스당 1개 (토크나이저 로딩 재사용)."""

    def __init__(self) -> None:
        from docling.chunking import HybridChunker
        from docling_core.transforms.chunker.hierarchical_chunker import (
            ChunkingDocSerializer,
            ChunkingSerializerProvider,
        )
        from docling_core.transforms.chunker.tokenizer.huggingface import (
            HuggingFaceTokenizer,
        )
        from docling_core.transforms.serializer.markdown import MarkdownTableSerializer
        from transformers import AutoTokenizer

        class MarkdownTableProvider(ChunkingSerializerProvider):
            def get_serializer(self, doc):
                return ChunkingDocSerializer(doc=doc, table_serializer=MarkdownTableSerializer())

        if not 0 <= config.CHUNK_OVERLAP < config.CHUNK_SIZE:
            raise ValueError("CHUNK_OVERLAP 은 0 이상, CHUNK_SIZE 미만이어야 합니다")

        self._hf = AutoTokenizer.from_pretrained(config.CHUNK_TOKENIZER)
        self._chunker = HybridChunker(
            tokenizer=HuggingFaceTokenizer(
                tokenizer=self._hf,
                max_tokens=config.CHUNK_SIZE - config.CHUNK_OVERLAP,
            ),
            merge_peers=True,
            serializer_provider=MarkdownTableProvider(),
        )

    def _token_ids(self, text: str) -> list[int]:
        return self._hf(text, add_special_tokens=False)["input_ids"]

    def _tail(self, text: str, n_tokens: int) -> str:
        ids = self._token_ids(text)
        if len(ids) <= n_tokens:
            return text
        return self._hf.decode(ids[-n_tokens:], skip_special_tokens=True).strip()

    def chunk(self, document) -> list[Chunk]:
        chunks: list[Chunk] = []
        prev_body, prev_headings = None, None

        for raw in self._chunker.chunk(document):
            body = nfc(raw.text).strip()
            if not body:
                continue
            headings = [nfc(h).strip() for h in (raw.meta.headings or []) if h and h.strip()]

            text = body
            if config.CHUNK_OVERLAP and prev_body is not None and headings == prev_headings:
                text = f"{self._tail(prev_body, config.CHUNK_OVERLAP)} {body}"

            content = "\n".join([*headings, text])
            pages = sorted(
                {
                    prov.page_no
                    for item in raw.meta.doc_items
                    for prov in item.prov
                    if getattr(prov, "page_no", None) is not None
                }
            )
            chunks.append(
                Chunk(
                    chunk_index=len(chunks),
                    content=content,
                    page_number=pages[0] if pages else None,
                    page_numbers=pages,
                    headings=headings,
                    token_count=len(self._token_ids(content)),
                )
            )
            prev_body, prev_headings = body, headings

        return chunks

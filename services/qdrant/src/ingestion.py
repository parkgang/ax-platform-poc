import hashlib
import uuid
from pathlib import Path

from docling.chunking import HybridChunker
from docling.document_converter import DocumentConverter
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from src.config import BATCH_SIZE, COLLECTION_NAME, PDF_DIR, QDRANT_URL
from src.embedding import create_embeddings

client = QdrantClient(url=QDRANT_URL)

converter = DocumentConverter()

chunker = HybridChunker(max_tokens=512, merge_peers=True)


def sha256_file(path: Path):

    digest = hashlib.sha256()

    with path.open("rb") as file:

        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)

    return digest.hexdigest()


def create_collection(vector_size):

    if not client.collection_exists(COLLECTION_NAME):

        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(
                size=vector_size, distance=Distance.COSINE
            ),
        )


def get_page_numbers(chunk):

    pages = set()

    for item in chunk.meta.doc_items:

        for provenance in item.prov:

            page_no = getattr(provenance, "page_no", None)

            if page_no is not None:
                pages.add(page_no)

    return sorted(pages)


def process_pdf(pdf_path: Path):

    print(f"\nPDF 처리: {pdf_path.name}")

    document_id = sha256_file(pdf_path)

    # 1. PDF 변환
    result = converter.convert(pdf_path)

    # 2. Chunk 분할
    chunks = list(chunker.chunk(result.document))

    print(f"Chunk 개수: {len(chunks)}")

    # 3. Embedding 대상 생성
    documents = []

    for index, chunk in enumerate(chunks):

        text = chunker.contextualize(chunk)

        if not text.strip():
            continue

        documents.append(
            {"index": index, "text": text, "pages": get_page_numbers(chunk)}
        )

    if not documents:
        print("추출할 텍스트가 없습니다.")
        return

    # 4. 첫 Batch로 벡터 차원 확인
    first_batch = documents[:BATCH_SIZE]

    first_vectors = create_embeddings([item["text"] for item in first_batch])

    vector_size = len(first_vectors[0])

    create_collection(vector_size)

    # 5. 기존 동일 문서 데이터 삭제
    # 새 PDF의 변환 및 Embedding 준비가 끝난 후 삭제한다.
    client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=Filter(
            must=[
                FieldCondition(
                    key="document_id", match=MatchValue(value=document_id)
                )
            ]
        ),
        wait=True,
    )

    # 6. Batch 단위 저장
    for start in range(0, len(documents), BATCH_SIZE):

        batch = documents[start : start + BATCH_SIZE]

        if start == 0:
            vectors = first_vectors
        else:
            vectors = create_embeddings([item["text"] for item in batch])

        points = []

        for item, vector in zip(batch, vectors):

            point_id = str(
                uuid.uuid5(uuid.NAMESPACE_URL, f"{document_id}:{item['index']}")
            )

            points.append(
                PointStruct(
                    id=point_id,
                    vector=vector,
                    payload={
                        "document_id": document_id,
                        "source": pdf_path.name,
                        "page_numbers": item["pages"],
                        "chunk_index": item["index"],
                        "text": item["text"],
                    },
                )
            )

        client.upsert(collection_name=COLLECTION_NAME, points=points, wait=True)

        print(
            f"저장: {min(start + BATCH_SIZE, len(documents))}"
            f"/{len(documents)}"
        )

    print(f"적재 완료: {pdf_path.name}")


def ingest_all():

    pdf_files = list(Path(PDF_DIR).glob("*.pdf"))

    if not pdf_files:
        print("PDF 파일이 없습니다.")
        return

    for pdf_path in pdf_files:

        try:
            process_pdf(pdf_path)

        except Exception as error:

            print(f"처리 실패: {pdf_path.name}")

            print(error)


if __name__ == "__main__":

    ingest_all()

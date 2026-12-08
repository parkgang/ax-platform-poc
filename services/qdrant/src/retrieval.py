from qdrant_client import QdrantClient

from src.config import COLLECTION_NAME, QDRANT_URL, TOP_K
from src.embedding import create_embedding

client = QdrantClient(url=QDRANT_URL)


def search_documents(question: str):

    # 1. 질문 Embedding
    query_vector = create_embedding(question)

    # 2. Qdrant 검색
    response = client.query_points(
        collection_name=COLLECTION_NAME,
        query=query_vector,
        limit=TOP_K,
        with_payload=True,
    )

    return response.points


if __name__ == "__main__":

    question = input("질문: ")

    results = search_documents(question)

    for result in results:

        payload = result.payload

        print("\n" + "=" * 50)

        print(f"점수: {result.score:.4f}")

        print(f"파일: {payload['source']}")

        print(f"페이지: {payload['page_numbers']}")

        print(payload["text"])

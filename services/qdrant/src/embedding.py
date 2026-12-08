import requests

from src.config import EMBED_MODEL, OLLAMA_URL


def create_embeddings(texts: list[str]):

    response = requests.post(
        f"{OLLAMA_URL}/api/embed",
        json={"model": EMBED_MODEL, "input": texts},
        timeout=300,
    )

    response.raise_for_status()

    result = response.json()

    return result["embeddings"]


def create_embedding(text: str):

    return create_embeddings([text])[0]

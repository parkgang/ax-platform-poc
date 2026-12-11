import os

from dotenv import load_dotenv

load_dotenv()

QDRANT_URL = os.getenv("QDRANT_URL")
OLLAMA_URL = os.getenv("OLLAMA_URL")

EMBED_MODEL = os.getenv("EMBED_MODEL")
LLM_MODEL = os.getenv("LLM_MODEL")

COLLECTION_NAME = os.getenv("COLLECTION_NAME")

PDF_DIR = os.getenv("PDF_DIR")

BATCH_SIZE = int(os.getenv("BATCH_SIZE", "16"))

TOP_K = int(os.getenv("TOP_K", "5"))

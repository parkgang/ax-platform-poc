from pathlib import Path

from docling.chunking import HybridChunker
from docling.document_converter import DocumentConverter

PDF_PATH = Path("./data/pdf/company_guide.pdf")

converter = DocumentConverter()

result = converter.convert(PDF_PATH)

chunker = HybridChunker(max_tokens=512, merge_peers=True)

chunks = list(chunker.chunk(result.document))

print(f"전체 Chunk: {len(chunks)}")

for index, chunk in enumerate(chunks):

    text = chunker.contextualize(chunk)

    print("\n" + "=" * 60)

    print(f"Chunk {index + 1}")

    print(text)

    print("=" * 60)

from pathlib import Path

from docling.document_converter import DocumentConverter

PDF_PATH = Path("./data/pdf/company_guide.pdf")

converter = DocumentConverter()

result = converter.convert(PDF_PATH)

document = result.document

markdown = document.export_to_markdown()

output_path = Path("./data/company_guide.md")

output_path.write_text(markdown, encoding="utf-8")

print(markdown)

print("\nPDF 변환 완료!")

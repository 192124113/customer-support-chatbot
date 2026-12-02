"""Loads the knowledge-base files (policies + FAQs) as LangChain Documents."""
from pathlib import Path

from langchain_core.documents import Document

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
SOURCES = {"policies": "policy", "faqs": "faq"}


def load_documents(data_dir: Path = DATA_DIR) -> list[Document]:
    docs: list[Document] = []
    for folder, category in SOURCES.items():
        for path in sorted((data_dir / folder).glob("*.md")) + sorted((data_dir / folder).glob("*.txt")):
            text = path.read_text(encoding="utf-8").strip()
            if text:
                docs.append(Document(
                    page_content=text,
                    metadata={"source": path.name, "category": category},
                ))
    return docs

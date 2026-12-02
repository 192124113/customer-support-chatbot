"""Splits documents into chunks small enough to embed and retrieve precisely.

Our documents are organised in '## Heading' sections, so we split on those first.
Chunks are prefixed with the document title so that a chunk about, say, '7 days'
still says it belongs to the *Return* policy.
"""
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter


def split_documents(docs: list[Document], chunk_size: int = 700, chunk_overlap: int = 80) -> list[Document]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n## ", "\n\n", "\n", ". ", " ", ""],
    )
    chunks: list[Document] = []
    for doc in docs:
        title = doc.page_content.splitlines()[0].lstrip("# ").strip()
        for piece in splitter.split_text(doc.page_content):
            piece = piece.strip()
            if not piece or (piece.startswith("# ") and "\n" not in piece):
                continue  # a lone title line carries no policy content
            if not piece.startswith("# "):
                piece = f"[{title}]\n{piece}"
            chunks.append(Document(page_content=piece, metadata=dict(doc.metadata)))
    return chunks

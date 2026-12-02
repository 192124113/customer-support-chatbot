"""Vector store (ChromaDB) + semantic search over policies and FAQs.

    python -m backend.rag.retriever --rebuild     # force re-index after editing docs

Never used for live order data: that always comes from the database / APIs.
"""
import logging
import sys

from backend.config import get_settings
from backend.rag.document_loader import load_documents
from backend.rag.embeddings import embedding_kind, get_embeddings, tokenize
from backend.rag.text_splitter import split_documents

logger = logging.getLogger("support-bot.rag")

_store = None
_chunks: list = []


def _collection_name() -> str:
    # Different embedding models have different dimensions: keep their indexes apart.
    return f"support_docs_{embedding_kind()}"


def _open_store():
    from langchain_chroma import Chroma

    return Chroma(
        collection_name=_collection_name(),
        embedding_function=get_embeddings(),
        persist_directory=get_settings().chroma_dir,
        collection_metadata={"hnsw:space": "cosine"},
    )


def build_index(force: bool = False) -> int:
    """Load -> split -> embed -> store. Skips work if an index already exists."""
    global _store, _chunks
    _chunks = split_documents(load_documents())  # set first so keyword fallback always works
    store = _open_store()
    existing = len(store.get().get("ids", []))
    if force and existing:
        store.delete_collection()
        store = _open_store()
        existing = 0
    if existing == 0:
        store.add_documents(_chunks, ids=[f"chunk-{i}" for i in range(len(_chunks))])
        logger.info("Indexed %d chunks into Chroma (%s embeddings)", len(_chunks), embedding_kind())
    _store = store
    return len(_chunks)


def _overlap(query_tokens: set, text: str) -> int:
    return len(query_tokens & set(tokenize(text)))


def _keyword_search(query: str, k: int) -> list[dict]:
    global _chunks
    if not _chunks:
        _chunks = split_documents(load_documents())
    q = set(tokenize(query))
    scored = sorted(_chunks, key=lambda d: _overlap(q, d.page_content), reverse=True)[:k]
    return [{"source": d.metadata.get("source"), "category": d.metadata.get("category"),
             "text": d.page_content, "distance": None} for d in scored]


def search_policies(query: str, k: int = 4) -> list[dict]:
    """Semantic search. Returns [{source, category, text, distance, overlap}], best first."""
    query = (query or "").strip()
    if not query:
        return []
    try:
        if _store is None:
            build_index()
        pairs = _store.similarity_search_with_score(query, k=k)
        results = [
            {"source": d.metadata.get("source"), "category": d.metadata.get("category"),
             "text": d.page_content, "distance": float(score)}
            for d, score in pairs
        ]
    except Exception:  # noqa: BLE001
        logger.exception("Vector search failed; using keyword fallback")
        results = _keyword_search(query, k)
    q = set(tokenize(query))
    for r in results:
        r["overlap"] = _overlap(q, r["text"])  # cheap relevance signal (0 = unrelated)
    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    n = build_index(force="--rebuild" in sys.argv)
    print(f"Index ready with {n} chunks.")
    for hit in search_policies("how long do refunds take?", k=2):
        print("-", hit["source"], "|", hit["text"][:80].replace("\n", " "))

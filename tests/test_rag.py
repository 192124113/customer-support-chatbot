import pytest


@pytest.fixture
def retriever(client):  # `client` guarantees the app (and index) started
    from backend.rag import retriever

    return retriever


def sources(hits):
    return [h["source"] for h in hits]


def test_loader_and_splitter():
    pytest.importorskip("langchain_core")
    pytest.importorskip("langchain_text_splitters")
    from backend.rag.document_loader import load_documents
    from backend.rag.text_splitter import split_documents

    docs = load_documents()
    assert len(docs) >= 7
    chunks = split_documents(docs)
    assert len(chunks) > len(docs)
    assert all(len(c.page_content) < 1000 for c in chunks)
    assert all(c.metadata["source"].endswith(".md") for c in chunks)


@pytest.mark.parametrize("question,expected_source", [
    ("how long do refunds take", "refund_policy.md"),
    ("can I cancel after my order has shipped", "cancellation_policy.md"),
    ("how many days do I have to return an item", "return_replacement_policy.md"),
    ("do you ship internationally", "shipping_policy.md"),
    ("money deducted but payment failed", "payment_policy.md"),
    ("when are human agents available", "support_policy.md"),
])
def test_retrieval_finds_the_right_document(retriever, question, expected_source):
    hits = retriever.search_policies(question, k=4)
    assert expected_source in sources(hits)


def test_unrelated_query_has_no_word_overlap(retriever):
    hits = retriever.search_policies("capital of France", k=4)
    assert all(h["overlap"] == 0 for h in hits)

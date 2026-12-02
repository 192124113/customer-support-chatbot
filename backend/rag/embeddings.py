"""Embeddings: OpenAI when a key is configured, otherwise a local hashing embedder.

The hashing embedder (bag of stemmed words + bigrams hashed into a fixed vector) needs
no model download and no network. It is far weaker than a neural embedding model but
is enough for demos/tests; use OpenAI (or a sentence-transformers model) for quality.
"""
import hashlib
import math
import re
from functools import lru_cache

from backend.config import get_settings

try:  # langchain-core may be absent in minimal environments
    from langchain_core.embeddings import Embeddings
except ImportError:  # pragma: no cover
    class Embeddings:  # type: ignore[no-redef]
        pass

STOPWORDS = {
    "the", "and", "for", "are", "you", "your", "with", "this", "that", "from", "have",
    "can", "will", "not", "but", "was", "all", "any", "our", "has", "its", "how", "what",
    "when", "where", "why", "who", "does", "did", "get", "got", "may", "also", "into",
    "than", "then", "they", "their", "them", "there", "been", "being", "which", "would",
    "could", "should", "about", "just", "need", "want", "please", "tell", "know", "let",
}


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            if suffix == "s" and word.endswith("ss"):
                continue
            stem = word[: -len(suffix)]
            if len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in "s":
                stem = stem[:-1]  # shipping -> shipp -> ship
            return stem
    return word


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [_stem(w) for w in words if len(w) > 2 and w not in STOPWORDS]


class HashingEmbeddings(Embeddings):
    DIM = 512

    def _vector(self, text: str) -> list[float]:
        tokens = tokenize(text)
        features = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
        vec = [0.0] * self.DIM
        for feat in features:
            h = int(hashlib.md5(feat.encode("utf-8")).hexdigest(), 16)
            sign = 1.0 if (h >> 64) & 1 else -1.0
            weight = 0.5 if "_" in feat else 1.0
            vec[h % self.DIM] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


def embedding_kind() -> str:
    return "openai" if get_settings().openai_embeddings else "local"


@lru_cache
def get_embeddings():
    s = get_settings()
    if s.openai_embeddings:
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(model=s.embedding_model, api_key=s.openai_api_key)
    return HashingEmbeddings()

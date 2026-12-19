"""Embedding adapters. Hashing is a deterministic offline lexical baseline."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from functools import lru_cache
from threading import Lock

from app.config import settings
from app.rag.terms import tokens

_load_lock = Lock()


def model_id() -> str:
    model = "code-v1" if settings.embedding_provider == "hash" else settings.embedding_model
    return f"{settings.embedding_provider}:{model}:{settings.embedding_dim}"


@lru_cache(maxsize=1)
def _transformer(name: str):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(name, trust_remote_code=False)


def _hash(text: str, dim: int) -> list[float]:
    vector = [0.0] * dim
    for word, count in Counter(tokens(text)).items():
        digest = hashlib.blake2s(word.encode(), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % dim
        vector[bucket] += (1 if digest[4] & 1 else -1) * (1 + math.log(count))
    norm = math.sqrt(sum(value**2 for value in vector))
    if norm == 0:
        # Zero vectors have no cosine distance.
        vector[0] = 1.0
        return vector
    return [value / norm for value in vector]


def embed(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    dim = settings.embedding_dim
    if settings.embedding_provider == "hash":
        return [_hash(text, dim) for text in texts]
    if settings.embedding_provider != "sentence-transformers":
        raise ValueError("Unsupported embedding provider")
    with _load_lock:
        model = _transformer(settings.embedding_model)
    vectors = model.encode(
        texts,
        batch_size=32,
        normalize_embeddings=True,
        show_progress_bar=False,
        convert_to_numpy=True,
    )
    if vectors.shape != (len(texts), dim):
        raise ValueError(f"Expected an embedding model with {dim} dimensions")
    return vectors.tolist()

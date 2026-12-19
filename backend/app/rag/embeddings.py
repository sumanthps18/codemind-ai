"""Embedding adapters. Hashing is a deterministic offline lexical baseline."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from functools import lru_cache
from threading import Lock

from app.config import settings
from app.rag.terms import tokens
from download_model import DIRECTORY, MODEL, REVISION

_load_lock = Lock()


def model_id() -> str:
    model = "code-v1" if settings.embedding_provider == "hash" else settings.embedding_model
    if settings.embedding_provider == "onnx":
        model = f"{model}@{REVISION}:quint8"
    return f"{settings.embedding_provider}:{model}:{settings.embedding_dim}"


@lru_cache(maxsize=1)
def _transformer(name: str):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(name, trust_remote_code=False)


@lru_cache(maxsize=1)
def _onnx_model():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(DIRECTORY / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    session = ort.InferenceSession(
        str(DIRECTORY / "model_quint8_avx2.onnx"),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    return tokenizer, session


def _onnx_embed(texts: list[str]) -> list[list[float]]:
    import numpy as np

    if settings.embedding_model != MODEL or settings.embedding_dim != 384:
        raise ValueError("The ONNX adapter requires all-MiniLM-L6-v2 with 384 dimensions.")
    # Serialize short batches so concurrent chat and indexing cannot multiply peak memory.
    results = []
    for start in range(0, len(texts), 4):
        with _load_lock:
            tokenizer, session = _onnx_model()
            batch = tokenizer.encode_batch(texts[start : start + 4])
            inputs = {
                "input_ids": np.array([item.ids for item in batch], dtype=np.int64),
                "attention_mask": np.array([item.attention_mask for item in batch], dtype=np.int64),
                "token_type_ids": np.array([item.type_ids for item in batch], dtype=np.int64),
            }
            hidden = session.run(None, inputs)[0]
            # MiniLM exports token states. Mean-pool non-padding tokens, then L2-normalize.
            mask = inputs["attention_mask"][:, :, None].astype(np.float32)
            pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1).clip(min=1)
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            if (
                pooled.shape != (len(batch), 384)
                or not np.isfinite(norms).all()
                or (norms == 0).any()
            ):
                raise ValueError("Unexpected MiniLM output")
            results.extend((pooled / norms).tolist())
    return results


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
    if settings.embedding_provider == "onnx":
        return _onnx_embed(texts)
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

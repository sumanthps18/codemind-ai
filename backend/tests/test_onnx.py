"""Tests that run offline. Real inference additionally needs the ONNX build artifacts."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

import download_model
from app.config import settings
from app.rag import embeddings


def test_onnx_batching_pooling_and_revision(monkeypatch):
    batches = []

    def encode_batch(texts):
        batches.append(len(texts))
        return [
            SimpleNamespace(ids=[1, 2, 0], attention_mask=[1, 1, 0], type_ids=[0, 0, 0])
            for _ in texts
        ]

    def infer(_, inputs):
        assert inputs["input_ids"].dtype == np.int64
        hidden = np.zeros((len(inputs["input_ids"]), 3, 384), dtype=np.float32)
        hidden[:, 0, 0] = 3
        hidden[:, 1, 1] = 4
        hidden[:, 2, :] = 1000  # Padding must not bias the result.
        return [hidden]

    monkeypatch.setattr(settings, "embedding_provider", "onnx")
    monkeypatch.setattr(settings, "embedding_model", download_model.MODEL)
    fake = SimpleNamespace(encode_batch=encode_batch), SimpleNamespace(run=infer)
    monkeypatch.setattr(embeddings, "_onnx_model", lambda: fake)
    assert download_model.REVISION in embeddings.model_id()
    vectors = embeddings.embed(["text"] * 5)
    assert batches == [4, 1]
    assert len(vectors) == 5
    assert vectors[0] == pytest.approx([0.6, 0.8] + [0] * 382)
    monkeypatch.setattr(settings, "embedding_dim", 768)
    with pytest.raises(ValueError, match="384"):
        embeddings.embed(["text"])


def test_minilm_semantic_match(monkeypatch):
    pytest.importorskip("onnxruntime")
    pytest.importorskip("tokenizers")
    if not download_model.DIRECTORY.exists():
        pytest.skip("Run python download_model.py for local model verification")
    monkeypatch.setattr(settings, "embedding_provider", "onnx")
    monkeypatch.setattr(settings, "embedding_model", download_model.MODEL)
    question, match, other = embeddings.embed(
        [
            "How do I sign in?",
            "def authenticate_user(email,password): return user.login(email, password)",
            "def calculate_rectangle_area(width,height): return width * height",
        ]
    )
    assert len(question) == 384
    assert math.hypot(*question) == pytest.approx(1)
    assert np.dot(question, match) > np.dot(question, other)

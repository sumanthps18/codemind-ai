"""Rerank retrieval candidates with source-level features and an optional cross encoder."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

from app.config import settings
from app.models import Chunk
from app.rag.terms import Query, tokens

log = logging.getLogger(__name__)
_lock = Lock()
ROUTE_TERMS = {"api", "route", "routes", "endpoint", "endpoints"}
_ROUTE_CONTEXT = ROUTE_TERMS | {
    "http",
    "rest",
    "list",
    "available",
    "defined",
    "declared",
    "registered",
    "implemented",
    "exposed",
    "handler",
    "handlers",
    "handles",
    "request",
    "requests",
}


def route_topic(query: Query) -> set[str]:
    """A general route label is insufficient evidence for a named feature."""
    terms = set(query.terms)
    return terms - _ROUTE_CONTEXT if ROUTE_TERMS & terms else set()


@dataclass
class Hit:
    chunk: Chunk
    score: float
    grounded: bool
    exact: int = 0


def score(chunk: Chunk, query: Query, cosine: float, pinned: bool) -> Hit:
    path = set(tokens(chunk.path))
    names = set(tokens(chunk.symbol or ""))
    code = set(tokens(chunk.content))
    fields = code | names | path
    direct = set(query.terms) & fields
    related = set(query.expanded) & fields
    similarity = max(0.0, min(1.0, cosine)) if math.isfinite(cosine) else 0
    semantic = settings.embedding_provider in {"sentence-transformers", "onnx"}
    path_match = chunk.path.casefold() in query.text.casefold()
    points = (
        (3.0 if semantic else 1.25) * similarity
        + 1.45 * len(direct)
        + 1.6 * len(direct & names)
        + 1.15 * len(direct & path)
        + 0.38 * min(5, len(related))
        + 0.55 * len(related & (names | path))
        + 3.0 * path_match
        + (1.8 if query.overview and chunk.start_line <= 5 else 0)
    )
    # Hash collisions alone never constitute evidence. Weak related terms in bodies
    # need corroboration, e.g. "session" alone does not establish authentication.
    topical = (direct | related) - {
        "js",
        "py",
        "ts",
        "tsx",
        "jsx",
        "src",
        "md",
        "json",
        "css",
        "html",
    }
    grounded = (
        pinned
        or query.overview
        or path_match
        or bool(direct & topical)
        or len(related) >= 2
        or bool(related & (names | path))
        or (semantic and similarity >= 0.4 and bool(query.terms))
    )
    topic = route_topic(query)
    if topic and not (pinned or path_match):
        grounded = bool(topic & fields) or (semantic and similarity >= 0.4)
    return Hit(chunk, points, grounded)


@lru_cache(maxsize=1)
def _cross_encoder(name: str):
    from sentence_transformers import CrossEncoder

    return CrossEncoder(name, trust_remote_code=False)


def rank(hits: list[Hit], query: Query) -> list[Hit]:
    ranked = sorted(
        (hit for hit in hits if hit.grounded), key=lambda h: (-h.exact, -h.score, h.chunk.id)
    )[:30]
    if settings.reranker_model and ranked:
        try:
            with _lock:
                encoder = _cross_encoder(settings.reranker_model)
            scores = encoder.predict(
                [
                    (
                        query.text,
                        f"{h.chunk.path} {h.chunk.symbol or ''}\n{h.chunk.content}",
                    )
                    for h in ranked
                ],
                batch_size=16,
                show_progress_bar=False,
            )
            values = [float(value) for value in scores]
            if len(values) != len(ranked):
                raise ValueError("Incomplete reranker response")
        except (OSError, ImportError, RuntimeError, ValueError, TypeError) as exc:
            log.warning(
                "Optional reranking unavailable (%s), retaining hybrid order",
                type(exc).__name__,
            )
            return ranked
        # Reciprocal rank fusion avoids mixing incompatible cross-encoder scales.
        for index, pos in enumerate(sorted(range(len(ranked)), key=lambda i: -values[i])):
            ranked[pos].score = 1 / (10 + pos) + 1.6 / (10 + index)
        ranked.sort(key=lambda h: (-h.exact, -h.score))
    return ranked

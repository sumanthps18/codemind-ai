"""Tenant-scoped hybrid retrieval. Every query, including graph expansion, enforces ownership."""

from __future__ import annotations

import heapq
import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import exists, func, literal_column, select
from sqlalchemy.orm import Session, aliased

from app.models import Chunk, Dependency, Embedding, Endpoint, File, Repository, Symbol
from app.rag.embeddings import embed, model_id
from app.rag.reranker import ROUTE_TERMS, Hit, rank, route_topic, score
from app.rag.terms import Query, rewrite, tokens


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    path: str | None = Field(None, min_length=1, max_length=1024, pattern=r"^[^\x00]+$")
    language: str | None = Field(None, min_length=1, max_length=64, pattern=r"^[^\x00]+$")
    function: str | None = Field(None, min_length=1, max_length=250, pattern=r"^[^\x00]+$")
    class_name: str | None = Field(None, min_length=1, max_length=250, pattern=r"^[^\x00]+$")
    file_type: str | None = Field(None, pattern=r"^\.?[A-Za-z0-9]{1,16}$")

    @property
    def pinned(self) -> bool:
        return bool(self.path or self.function or self.class_name)


@dataclass(frozen=True)
class Evidence:
    path: str
    language: str
    symbol: str | None
    sha: str
    start_line: int
    end_line: int
    code: str

    def source(self) -> dict:
        return {
            "path": self.path,
            "language": self.language,
            "symbol": self.symbol,
            "sha": self.sha,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "snippet": self.code[:800],
        }


def _scope(repo_id: int, user_id: int, filters: Filters):
    query = (
        select(Chunk)
        .join(File, Chunk.file_id == File.id)
        .join(Repository, File.repository_id == Repository.id)
        .where(
            Repository.id == repo_id,
            Repository.user_id == user_id,
            Repository.status == "ready",
        )
    )
    if filters.path:
        query = query.where(File.path == filters.path)
    if filters.language:
        query = query.where(func.lower(File.language) == filters.language.lower())
    if filters.file_type:
        query = query.where(
            func.lower(File.path).endswith("." + filters.file_type.lower().lstrip("."))
        )
    for name, kinds in (
        (filters.function, ["function", "method"]),
        (filters.class_name, ["class"]),
    ):
        if name:
            # Include both whole-class chunks and subchunks of large symbols.
            query = query.where(
                exists().where(
                    Symbol.file_id == File.id,
                    Symbol.name == name,
                    Symbol.kind.in_(kinds),
                    Symbol.start_line <= Chunk.end_line,
                    Symbol.end_line >= Chunk.start_line,
                )
            )
    return query


def _candidates(db: Session, scope, query: Query, vector: list[float], pinned: bool) -> list[Hit]:
    joined = scope.join(Embedding, Embedding.chunk_id == Chunk.id)
    if db.get_bind().dialect.name != "postgresql":
        # Test/local SQLite has no vector operators. Keep only the best bounded set.
        def local():
            for chunk, stored in db.execute(joined.add_columns(Embedding.vector)).yield_per(100):
                cosine = sum(a * b for a, b in zip(vector, stored, strict=True))
                yield score(chunk, query, cosine, pinned)

        return heapq.nlargest(48, (hit for hit in local() if hit.grounded), key=lambda h: h.score)

    distance = Embedding.vector.cosine_distance(vector)
    base = joined.add_columns(distance)
    rows = {
        chunk.id: (chunk, dist) for chunk, dist in db.execute(base.order_by(distance).limit(36))
    }
    if len(rows) < 36:
        # A global HNSW scan may exhaust candidates before the owner, repository
        # and metadata predicates are applied. An expression forces exact ordering
        # over the same authorized scope, including on older pgvector releases.
        exact = base.order_by(distance + 0.0, Chunk.id).limit(36)
        rows = {chunk.id: (chunk, dist) for chunk, dist in db.execute(exact)}
    words = [w for w in (*query.terms, *query.expanded) if w.isalnum()]
    if words:
        # Keep the expression identical to the GIN index in the migration.
        document = literal_column(
            "to_tsvector('simple', coalesce(chunks.symbol, '') || ' ' || chunks.path || ' ' || chunks.content)"
        )
        search = func.to_tsquery(literal_column("'simple'"), " | ".join(words))
        lexical = base.where(document.op("@@")(search)).order_by(
            func.ts_rank_cd(document, search).desc()
        )
        for chunk, dist in db.execute(lexical.limit(36)):
            rows[chunk.id] = (chunk, dist)
    return [score(chunk, query, 1 - dist, pinned) for chunk, dist in rows.values()]


def _targets(query: Query) -> tuple[list[str], list[str]]:
    """Preserve code spelling that keyword splitting discards (e.g. get_user)."""
    paths, names = {}, {}
    if query.overview:
        return [], []
    topic = route_topic(query)
    for raw in re.findall(r"\x60[^\x60\n]+\x60|\S+", query.text):
        word = raw.strip("\x60'\"(),.?!;:").partition(":")[0].replace("\\", "/").removeprefix("/")
        # A parenthesized folder is valid in a Next.js route.
        if "/" not in word:
            word = word.partition("(")[0]
        if "." in word or "/" in word:
            paths[word] = None
        if topic and word.casefold() in ROUTE_TERMS:
            continue
        if re.fullmatch(r"[\w$]+(?:\.[\w$]+)?", word) and (
            raw.startswith(chr(96))
            or "(" in raw
            or word.casefold() in query.terms
            or "_" in word
            or "." in word
        ):
            names[word] = None
    return list(paths)[:8], list(names)[:18]


def _include_targets(db: Session, scope, query: Query, hits: list[Hit], paths, names):
    # A top-k vector or GIN search can miss an uncommon exact declaration.
    # Keep the existing ownership and metadata conditions on both lookups.
    indexed = {hit.chunk.id: hit for hit in hits}

    def include(chunk, priority):
        candidate = indexed.get(chunk.id) or score(chunk, query, 0, True)
        candidate.grounded = True
        candidate.exact = max(priority, candidate.exact)
        indexed[chunk.id] = candidate

    if paths:
        for hit in hits:
            if hit.chunk.path in paths:
                include(hit.chunk, 2)
        files = scope.where(File.path.in_(paths)).order_by(Chunk.start_line, Chunk.path).limit(24)
        for chunk in db.scalars(files):
            include(chunk, 2)
    if names:
        # Alias the symbol to keep any function/class filter's EXISTS independent.
        declaration = aliased(Symbol)
        match = declaration.name.in_(names)
        if qualified := [name for name in names if "." in name]:
            match |= (declaration.parent + "." + declaration.name).in_(qualified)
        definitions = (
            scope.join(declaration, declaration.file_id == File.id)
            .where(match, declaration.start_line.between(Chunk.start_line, Chunk.end_line))
            .order_by(File.path.in_(paths).desc(), Chunk.start_line, Chunk.id)
            .limit(24)
        )
        for chunk in db.scalars(definitions):
            include(chunk, 3 if chunk.path in paths else 1)
    return list(indexed.values())


def _include_routes(db: Session, scope, query: Query, hits: list[Hit]) -> list[Hit]:
    if not ROUTE_TERMS.intersection(query.terms) or route_topic(query):
        return hits
    # A route like @app.get("/") can lack every lexical query term.
    routes = (
        scope.where(
            exists().where(
                Endpoint.file_id == File.id,
                Endpoint.line.between(Chunk.start_line, Chunk.end_line),
            )
        )
        .order_by(Chunk.path, Chunk.start_line)
        .limit(36)
    )
    indexed = {hit.chunk.id: hit for hit in hits}
    for chunk in db.scalars(routes):
        candidate = indexed.get(chunk.id) or score(chunk, query, 0, True)
        candidate.grounded = True
        candidate.score += 2.5
        indexed[chunk.id] = candidate
    return list(indexed.values())


def _neighbors(db: Session, repo: Repository, user_id: int, scope, seed: Chunk, query: Query):
    # Only follow edges resolved by the parser. Unresolved import names cannot
    # establish a relationship, even when filenames happen to be similar.
    edges = (
        select(Dependency.target, File.path)
        .join(File, File.id == Dependency.file_id)
        .join(Repository, Repository.id == File.repository_id)
        .where(
            Repository.id == repo.id,
            Repository.user_id == user_id,
            (Dependency.file_id == seed.file_id) | (Dependency.target == seed.path),
            Dependency.target.is_not(None),
        )
        .limit(24)
    )
    paths = {path for pair in db.execute(edges) for path in pair} - {seed.path}
    if not paths:
        return []
    chunks = db.scalars(
        scope.where(File.path.in_(paths)).order_by(Chunk.start_line, Chunk.id).limit(48)
    )
    names = set(tokens(seed.content))
    hits = []
    for chunk in chunks:
        hit = score(chunk, query, 0, True)
        if names.intersection(tokens(chunk.symbol or "")):
            hit.score += 2
        hits.append(hit)
    return sorted(hits, key=lambda hit: -hit.score)


def _pack(hits: list[Hit], sha: str, budget: int = 13000) -> list[Evidence]:
    evidence = []
    for hit in hits:
        chunk = hit.chunk
        if len(evidence) >= 7 or budget < 250:
            break
        if any(
            x.path == chunk.path
            and x.start_line <= chunk.start_line
            and x.end_line >= chunk.end_line
            for x in evidence
        ):
            continue
        excerpt = chunk.content[: min(3200, budget)]
        if not excerpt.strip():
            continue
        last = min(chunk.end_line, chunk.start_line + len(excerpt.rstrip("\n").split("\n")) - 1)
        evidence.append(
            Evidence(
                path=chunk.path,
                language=chunk.language,
                symbol=chunk.symbol,
                sha=sha,
                start_line=chunk.start_line,
                end_line=last,
                code=excerpt,
            )
        )
        budget -= len(excerpt)
    return evidence


class StaleIndex(Exception):
    pass


class EmbeddingUnavailable(Exception):
    pass


def retrieve(
    db: Session,
    repo: Repository,
    user_id: int,
    text: str,
    filters: Filters | None = None,
    previous: str | None = None,
) -> list[Evidence]:
    if repo.user_id != user_id or repo.status != "ready":
        return []
    if repo.embedding_model != model_id():
        raise StaleIndex("Embedding model changed. Reindex this repository.")
    filters = filters or Filters()
    query = rewrite(text, previous)
    paths, names = _targets(query)
    if not (query.terms or filters.pinned or query.overview or paths or names):
        return []
    try:
        vector = embed([query.text + "\n" + " ".join(query.expanded)])[0]
    except (OSError, ImportError, RuntimeError, ValueError) as exc:
        raise EmbeddingUnavailable("The configured embedding model is unavailable.") from exc
    scope = _scope(repo.id, user_id, filters)
    candidates = _candidates(db, scope, query, vector, filters.pinned)
    candidates = _include_targets(db, scope, query, candidates, paths, names)
    ranked = rank(_include_routes(db, scope, query, candidates), query)
    if not ranked:
        return []
    # Prefer diverse direct hits and reserve space for a bounded two-hop traversal.
    unique: dict[str, Hit] = {}
    for hit in ranked:
        unique.setdefault(hit.chunk.path, hit)
    direct = list(unique.values())
    hops = []
    if not filters.path and not query.overview:
        seed = ranked[0].chunk
        seen = {seed.path}
        for _ in range(2):
            neighbors = _neighbors(db, repo, user_id, scope, seed, query)
            adjacent = next((h for h in neighbors if h.chunk.path not in seen), None)
            if not adjacent:
                break
            seed = adjacent.chunk
            seen.add(seed.path)
            hops.append(unique.get(seed.path, adjacent))
    ordered = direct[:2] + hops + direct[2:]
    # Retained chunks keep their original ingestion SHA even when their contents
    # are unchanged in later revisions. References must open the active snapshot.
    return _pack(ordered + ranked, repo.sha)

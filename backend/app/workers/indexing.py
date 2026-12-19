"""Durable database queue. Claim briefly, compute off-transaction, publish atomically."""

import hashlib
import json
import logging
import threading
from array import array
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update

from app.config import settings
from app.db import SessionLocal
from app.models import (
    Chunk,
    Dependency,
    Embedding,
    Endpoint,
    File,
    Job,
    Repository,
    Symbol,
    Version,
    utcnow,
)
from app.rag import embeddings, parser
from app.rag.chunker import chunk
from app.repository import github
from app.repository.analyzer import resolve, summarize
from app.repository.zip_handler import ArchiveError, read_sources

log = logging.getLogger(__name__)
STALE = timedelta(minutes=30)
MAX_CHUNKS = 20_000
MAX_METADATA = 75_000
# The web process signals this only after committing a job. The database remains
# the source of truth, so a restart drains queued work even if the signal was lost.
worker_wake = threading.Event()


class Superseded(Exception):
    """Job deleted or reclaimed since the last heartbeat."""


@dataclass
class Lease:
    job_id: int
    repository_id: int
    stamp: datetime
    progress: int = 1

    def guard(self):
        return (
            Job.id == self.job_id,
            Job.status == "indexing",
            Job.updated_at == self.stamp,
        )

    def heartbeat(self, progress):
        now = utcnow()
        if progress < self.progress + 3 and now - self.stamp < timedelta(minutes=1):
            return
        with SessionLocal.begin() as db:
            count = db.execute(
                update(Job).where(*self.guard()).values(updated_at=now, progress=progress)
            ).rowcount
            if count != 1:
                raise Superseded
        self.stamp = now
        self.progress = progress

    def fail(self, message: str):
        with SessionLocal.begin() as db:
            result = db.execute(
                update(Job).where(*self.guard()).values(status="failed", error=message)
            )
            if result.rowcount:
                db.execute(
                    update(Repository)
                    .where(Repository.id == self.repository_id)
                    .values(status="failed")
                )


def _claim():
    now = utcnow()
    eligible = or_(
        Job.status == "queued",
        (Job.status == "indexing") & (Job.updated_at < now - STALE),
    )
    with SessionLocal.begin() as db:
        pending = db.execute(
            select(Job.id, Job.repository_id)
            .where(eligible)
            .order_by(Job.created_at, Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if not pending:
            return None
        # Compare-and-set also guards SQLite, which lacks SKIP LOCKED.
        result = db.execute(
            update(Job)
            .where(Job.id == pending.id, eligible)
            .values(
                status="indexing",
                updated_at=now,
                progress=1,
                error=None,
            )
        )
        if not result.rowcount:
            return None
        db.execute(
            update(Repository)
            .where(Repository.id == pending.repository_id)
            .values(status="indexing")
        )
        return Lease(pending.id, pending.repository_id, now)


def _snapshot(lease):
    with SessionLocal() as db:
        repo = db.get(Repository, lease.repository_id)
        if not repo:
            raise Superseded
        if repo.source == "github":
            from app.core.security import github_token

            try:
                token = github_token(db, repo.user_id)
            except ValueError:
                raise github.GitHubError("Reconnect GitHub in settings.") from None
            data = None
        else:
            token = None
            data = repo.archive
    if repo.source == "github":
        sha = github.head(repo.url, repo.branch, token)
    else:
        if not data:
            raise ArchiveError("Upload the repository archive again.")
        sha = hashlib.sha256(data).hexdigest()
    # Bump the version after incompatible parser or filtering changes.
    fingerprint = hashlib.sha256(
        json.dumps(
            [
                "index-v1",
                repo.exclusions,
                settings.exclude_patterns,
                settings.max_file_bytes,
                settings.max_files,
                settings.max_expanded_mb,
                settings.max_upload_mb,
            ]
        ).encode()
    ).hexdigest()
    if (
        repo.sha == sha
        and repo.embedding_model == embeddings.model_id()
        and repo.overview.get("index_config") == fingerprint
    ):
        with SessionLocal.begin() as db:
            job = db.scalar(select(Job).where(*lease.guard()).with_for_update())
            if not job:
                raise Superseded
            current = db.get(Repository, repo.id)
            count = db.scalar(
                select(func.count()).select_from(File).where(File.repository_id == repo.id)
            )
            current.overview = {
                **repo.overview,
                "stats": {
                    **repo.overview["stats"],
                    "added": 0,
                    "modified": 0,
                    "deleted": 0,
                    "unchanged": count,
                },
            }
            current.status = job.status = "ready"
            current.indexed_at = utcnow()
            job.progress = 100
        return
    if data is None:
        data = github.download(repo.url, sha, token)
    files, skipped = read_sources(data, repo.exclusions, github=repo.source == "github")
    lease.heartbeat(10)
    _build(lease, repo, sha, files, skipped, fingerprint)


def _build(lease, repo, sha, files, skipped, fingerprint):
    imports = {}
    with SessionLocal() as db:
        old = {
            row.path: row
            for row in db.execute(
                select(File.path, File.id, File.hash).where(File.repository_id == repo.id)
            )
        }
        reusable = (
            repo.embedding_model == embeddings.model_id()
            and repo.overview.get("index_config") == fingerprint
        )
        unchanged = {
            p for p in old.keys() & files.keys() if reusable and old[p].hash == files[p].digest
        }
        kept = [old[p].id for p in unchanged]
        revisions = []
        for dep in db.execute(
            select(Dependency.id, File.path, Dependency.name, Dependency.target)
            .join(File)
            .where(File.id.in_(kept))
        ):
            target = resolve(dep.path, files[dep.path].language, dep.name, files)
            imports.setdefault(dep.path, {})[dep.name] = target
            if dep.target != target:
                revisions.append({"id": dep.id, "target": target})
        kept_chunks = db.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.file_id.in_(kept))
        )
        metadata = sum(
            db.scalar(select(func.count()).select_from(model).where(model.file_id.in_(kept)))
            for model in (Dependency, Symbol, Endpoint)
        )

    models = [item for item in repo.overview.get("models", []) if item["path"] in unchanged]
    errors = set(repo.overview.get("parse_errors", [])) & unchanged
    changed = sorted(files.keys() - unchanged)
    analyzed, passages = {}, []
    for i, path in enumerate(changed):
        source = files[path]
        result = parser.parse(path, source.language, source.content)
        analyzed[path] = result
        if result.syntax_errors:
            errors.add(path)
        imports[path] = {
            spec: resolve(path, source.language, spec, files) for spec in sorted(result.imports)
        }
        metadata += len(result.endpoints) + len(result.symbols) + len(result.imports)
        if metadata > MAX_METADATA:
            raise ArchiveError(
                "Too many symbols and dependencies. Exclude generated or vendored files."
            )
        for symbol in result.symbols:
            if symbol.model:
                models.append(
                    {
                        "path": path,
                        "name": symbol.name,
                        "line": symbol.start_line,
                        "relationships": symbol.relationships,
                    }
                )
        for item in chunk(source.content, result):
            passages.append((path, item))
            if kept_chunks + len(passages) > MAX_CHUNKS:
                raise ArchiveError("Too many code chunks. Exclude large or generated directories.")
        lease.heartbeat(10 + (i + 1) * 30 // len(changed))
    stats = {
        "added": len(files.keys() - old.keys()),
        "deleted": len(old.keys() - files.keys()),
        "modified": len(old.keys() & files.keys()) - len(unchanged),
        "unchanged": len(unchanged),
        "skipped": skipped,
    }
    primary, frameworks, overview = summarize(files, imports, models, stats, errors)
    overview["index_config"] = fingerprint
    vectors = []
    for offset in range(0, len(passages), 64):
        batch = passages[offset : offset + 64]
        texts = [
            # Keep exact source lines in storage, but cap a single oversized
            # line before tokenization to bound temporary model allocations.
            f"{path} {files[path].language} {item.symbol or ''}\n{item.content[:1800]}"
            for path, item in batch
        ]
        vectors.extend(array("f", vector) for vector in embeddings.embed(texts))
        lease.heartbeat(40 + len(vectors) * 50 // len(passages))
    if len(vectors) != len(passages):
        raise RuntimeError("Incomplete embedding batch")

    # Keep old rows until all fallible processing succeeds. A failed transaction
    # rolls back the entire replacement, including cascaded chunk deletions.
    with SessionLocal.begin() as db:
        job = db.scalar(select(Job).where(*lease.guard()).with_for_update())
        if not job:
            raise Superseded
        current = db.get(Repository, repo.id)
        stale = [old[p].id for p in old.keys() - unchanged]
        if stale:
            db.execute(delete(File).where(File.repository_id == repo.id, File.id.in_(stale)))
        if revisions:
            db.execute(update(Dependency), revisions)
        records = {
            p: File(
                repository_id=repo.id,
                path=p,
                language=files[p].language,
                content=files[p].content,
                hash=files[p].digest,
            )
            for p in changed
        }
        db.add_all(records.values())
        db.flush()
        for path, result in analyzed.items():
            file_id = records[path].id
            db.add_all(
                Symbol(
                    file_id=file_id,
                    name=item.name,
                    kind=item.kind,
                    calls=item.calls,
                    start_line=item.start_line,
                    end_line=item.end_line,
                    parent=item.parent,
                )
                for item in result.symbols
            )
            db.add_all(Endpoint(file_id=file_id, **vars(route)) for route in result.endpoints)
            db.add_all(
                Dependency(file_id=file_id, name=name, target=target)
                for name, target in imports[path].items()
            )
        db.flush()
        for offset in range(0, len(passages), 256):
            rows = [
                Chunk(
                    file_id=records[p].id,
                    path=p,
                    language=files[p].language,
                    sha=sha,
                    **vars(item),
                )
                for p, item in passages[offset : offset + 256]
            ]
            db.add_all(rows)
            db.flush()
            db.add_all(
                Embedding(chunk_id=row.id, vector=vectors[offset + i].tolist())
                for i, row in enumerate(rows)
            )
            db.flush()
        if current.sha != sha:
            db.add(Version(repository_id=repo.id, sha=sha))
        current.sha = sha
        current.embedding_model = embeddings.model_id()
        current.language, current.frameworks, current.overview = (
            primary,
            frameworks,
            overview,
        )
        current.status = job.status = "ready"
        current.indexed_at = utcnow()
        job.progress = 100


def run_once() -> bool:
    lease = _claim()
    if lease is None:
        return False
    try:
        _snapshot(lease)
    except Superseded:
        log.info("Index job %s was cancelled or reclaimed", lease.job_id)
    except (ArchiveError, github.GitHubError) as exc:
        lease.fail(str(exc))
    except Exception as exc:  # noqa: BLE001 - isolate failed jobs
        # Never log uploaded text, access tokens, provider URLs or database parameters.
        log.error("Index job %s failed (%s)", lease.job_id, type(exc).__name__)
        lease.fail("Indexing failed. Check the archive, worker and embedding settings.")
    return True


def _next_recovery() -> float | None:
    """Sleep until the oldest lease can be reclaimed, indefinitely on an empty queue."""
    with SessionLocal() as db:
        active = db.execute(
            select(Job.status, func.min(Job.updated_at))
            .where(Job.status.in_(("queued", "indexing")))
            .group_by(Job.status)
        )
        deadlines = dict(active.all())
    if "queued" in deadlines:
        # Another consumer may have held a row lock during SKIP LOCKED.
        return 1
    if "indexing" in deadlines:
        return max(0.2, (deadlines["indexing"] + STALE - utcnow()).total_seconds())
    return None


def run_worker(stop: threading.Event, *, embedded: bool = False):
    while not stop.is_set():
        try:
            if embedded:
                # Clear before checking the queue. A commit racing the empty
                # check will set this event before or during wait().
                worker_wake.clear()
                if stop.is_set():
                    break
            if run_once():
                continue
            if embedded:
                worker_wake.wait(_next_recovery())
            else:
                stop.wait(1)  # A standalone worker cannot observe local web events.
        except Exception as exc:  # noqa: BLE001 - keep polling after transient failures
            log.error("Index queue unavailable (%s)", type(exc).__name__)
            stop.wait(5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    run_worker(threading.Event())

"""Answer explicit route-list requests from the current repository's static index."""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Endpoint, File, Repository
from app.rag.generator import Answer, redact
from app.rag.retriever import Evidence, Filters

_LIMIT = 50
_BUDGET = 12000
# Match the entire request. A qualifier such as "that require login" needs retrieval.
_LIST = re.compile(
    r"(?:please )?(?:(?:can|could|would) you )?"
    r"(?:(?:list|show|find|display|give|enumerate)(?: me)? |what are |what |which )?"
    r"(?:all (?:of )?)?(?:the |our |my )?(?:available |defined |indexed )?"
    r"(?:(?:api |http )?(?:endpoints|routes)|every (?:api |http )?(?:endpoint|route))"
    r"(?: (?:are )?(?:available|defined|registered|indexed))?"
    r"(?: (?:in|for|of) (?:this|the|our|my) (?:repo|repository|project|codebase|app)"
    r"| does (?:this|the) (?:repo|repository|project|app) (?:have|define|expose))?"
    r"[?!.]*",
    re.IGNORECASE,
)


def _inline(value: str) -> str:
    # Keep repository-controlled Markdown and line breaks inside a single code span.
    value = " ".join(redact(value).splitlines())
    ticks = chr(96)
    if ticks in value:
        ticks *= 1 + max(map(len, re.findall(r"\x60+", value)))
        value = f" {value} "
    return f"{ticks}{value}{ticks}"


def route_inventory(
    db: Session, repo: Repository, user_id: int, text: str, filters: Filters | None = None
) -> Answer | None:
    filters = filters or Filters()
    if filters.function or filters.class_name or not _LIST.fullmatch(" ".join(text.split())):
        return None
    if repo.user_id != user_id or repo.status != "ready" or not repo.sha:
        return None

    # Avoid transferring an entire file for every declaration on Neon.
    postgres = db.get_bind().dialect.name == "postgresql"
    source = func.split_part(File.content, "\n", Endpoint.line) if postgres else File.content
    query = (
        select(
            Endpoint.method,
            Endpoint.path,
            Endpoint.handler,
            Endpoint.line,
            File.path.label("file_path"),
            File.language,
            Repository.sha,
            source.label("source"),
            func.count().over().label("total"),
        )
        .join_from(Endpoint, File, File.id == Endpoint.file_id)
        .join(Repository, Repository.id == File.repository_id)
        .where(
            Repository.id == repo.id,
            Repository.user_id == user_id,
            Repository.status == "ready",
            Repository.sha == repo.sha,
            Endpoint.line > 0,
        )
        .order_by(File.path, Endpoint.line, Endpoint.method, Endpoint.id)
        .limit(_LIMIT)
    )
    if filters.path:
        query = query.where(File.path == filters.path)
    if filters.language:
        query = query.where(func.lower(File.language) == filters.language.lower())
    if filters.file_type:
        query = query.where(
            func.lower(File.path).endswith("." + filters.file_type.lower().lstrip("."))
        )

    rows = db.execute(query).all()
    if not rows:
        return Answer(
            "No indexed routes were found in this scope. Dynamic routes and routes in "
            "unsupported code may still exist.",
            "insufficient",
            [],
        )

    entries, sources = [], []
    remaining = _BUDGET
    for row in rows:
        snippet = row.source
        if not postgres:
            lines = snippet.split("\n", row.line)
            snippet = lines[row.line - 1] if len(lines) >= row.line else ""
        if not snippet.strip():
            continue
        route = (
            f"{row.method} {row.path}"
            if row.method != "ROUTE"
            else f"{row.path} (method unspecified)"
        )
        handler = f" → {_inline(row.handler)}" if row.handler else ""
        entry = f"- {_inline(route)}{handler} [{len(sources) + 1}]"
        remaining -= len(entry) + 1
        if remaining < 0:
            break
        entries.append(entry)
        sources.append(
            Evidence(
                path=row.file_path,
                language=row.language,
                symbol=redact(row.handler) if row.handler else None,
                sha=row.sha,
                start_line=row.line,
                end_line=row.line,
                code=redact(snippet.rstrip("\r")),
            ).source()
        )
    total = rows[0].total
    header = f"Showing {len(entries)} of {total} indexed route declarations."
    if len(entries) < total:
        header += f" {total - len(entries)} omitted. Try filtering by file or language."
    note = "Paths are shown as declared. Router prefixes and dynamic routes may be missing."
    return Answer(f"{header}\n\n{note}\n\n" + "\n".join(entries), "evidence", sources)

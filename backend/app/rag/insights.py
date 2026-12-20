"""Local explanations from the same indexed ranges the reader can open."""

from collections.abc import Callable

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import Dependency, Endpoint, File, Repository, Symbol
from app.rag.parser import parse
from app.rag.retriever import Evidence, Filters
from app.rag.terms import rewrite
from app.repository.analyzer import CONFIG, DOCS

Describe = Callable[[list[Evidence]], str]


def _code(value: str) -> str:
    # Keep repository-controlled text inside one inline Markdown code span.
    value = " ".join(value.split()).replace(chr(96), "'")
    return f"`{value[:120]}{'…' if len(value) > 120 else ''}`"


def _names(values) -> str:
    return ", ".join(_code(name) for name in values[:4])


def _overview(repo: Repository, focus: str) -> str:
    """Summarize only the part of the current repository index the question asks for."""
    data = repo.overview or {}
    folders = data.get("modules", [])
    entries = data.get("entry_points", [])
    if focus == "folders":
        if not folders:
            return "All indexed files are at the repository root."
        return f"Top-level directories include {_names(folders)}."
    if focus == "entry":
        if entries:
            return (
                f"Possible entry points include {_names(entries)}. "
                "These candidates come from filenames or package manifests."
            )
        return "The index found no entry point from filenames or package manifests."

    languages = data.get("languages", {})
    if focus == "stack":
        facts = []
        if repo.frameworks:
            facts.append(f"Dependency analysis suggests {_names(repo.frameworks)}.")
        code = [name for name in languages if name not in CONFIG | DOCS]
        if code:
            code.sort(key=lambda name: (-languages[name], name))
            distribution = ", ".join(f"{name} ({languages[name]})" for name in code[:6])
            facts.append(f"Source languages by indexed file count include {distribution}.")
        if packages := data.get("dependencies"):
            facts.append(f"Imports and manifests mention {_names(packages)}.")
        return (
            " ".join(facts) or "No source languages or dependencies were identified in the index."
        )

    if not languages:
        return ""
    count = sum(languages.values())
    facts = [f"The index covers {count} {'file' if count == 1 else 'files'}."]
    if repo.frameworks:
        facts.append(f"Dependency analysis suggests {_names(repo.frameworks)}.")
    if entries:
        facts.append(f"Possible entry points include {_names(entries)}.")
    if folders:
        facts.append(f"Top-level directories include {_names(folders)}.")
    return " ".join(facts)


def describe_matches(
    db: Session,
    repo: Repository,
    user_id: int,
    question: str,
    filters: Filters | None = None,
    previous: str | None = None,
) -> Describe:
    """Defer metadata lookups until the generator selects local evidence mode."""

    def describe(items: list[Evidence]) -> str:
        if not items or repo.user_id != user_id or any(s.sha != repo.sha for s in items):
            return ""
        scope = (
            Repository.id == repo.id,
            Repository.user_id == user_id,
            Repository.status == "ready",
            Repository.sha == repo.sha,
        )

        def rows(table, start, end):
            # Only use declarations fully contained within a cited range. A partial
            # chunk must never inherit a call from another part of a large function.
            spans = [
                and_(File.path == s.path, start >= s.start_line, end <= s.end_line) for s in items
            ]
            return db.execute(
                select(File.path, table)
                .join(File, File.id == table.file_id)
                .join(Repository, Repository.id == File.repository_id)
                .where(*scope, or_(*spans))
                .order_by(File.path, start, table.id)
                .limit(48)
            ).all()

        parts = []
        query = rewrite(question, previous)
        if query.focus and (not filters or not any(filters.model_dump().values())):
            if overview := _overview(repo, query.focus):
                parts.append(overview)
                # For the focused views, the generator already supplies source excerpts
                # below the answer. Unrelated call lists obscure the requested information.
                if query.focus != "overview":
                    return overview
        declarations = rows(Symbol, Symbol.start_line, Symbol.end_line)
        routes = rows(Endpoint, Endpoint.line, Endpoint.line)
        paths = {s.path for s in items}
        edges = []
        if len(paths) > 1:
            edges = db.execute(
                select(File.path, Dependency.name, Dependency.target)
                .join(File, File.id == Dependency.file_id)
                .join(Repository, Repository.id == File.repository_id)
                .where(*scope, File.path.in_(paths), Dependency.target.in_(paths))
                .order_by(Dependency.id)
                .limit(48)
            ).all()

        for i, item in enumerate(items, 1):
            facts = []
            for path, route in routes:
                if path != item.path or not item.start_line <= route.line <= item.end_line:
                    continue
                if route.path not in item.code:
                    continue
                label = _code(
                    route.path if route.method == "ROUTE" else f"{route.method} {route.path}"
                )
                handler = ""
                if route.handler and route.handler != "inline" and route.handler in item.code:
                    handler = f" with handler {_code(route.handler)}"
                facts.append(f"declares {label}{handler}")
                break
            relevant = [
                symbol
                for path, symbol in declarations
                if path == item.path
                and item.start_line <= symbol.start_line <= symbol.end_line <= item.end_line
                and symbol.name in item.code
            ]
            relevant.sort(
                key=lambda s: (s.name.casefold() not in query.text.casefold(), not s.calls)
            )
            for symbol in relevant[:2]:
                name = _code(f"{symbol.parent}.{symbol.name}" if symbol.parent else symbol.name)
                calls = [call for call in symbol.calls if call in item.code]
                if calls and symbol.kind in {"function", "method"}:
                    facts.append(f"defines {name}, which calls {_names(calls)}")
                elif not facts:
                    facts.append(f"defines the {symbol.kind} {name}")
            # Dependency records are file-level. Require the import itself to be
            # present in this excerpt before linking the cited files.
            if any(path == item.path for path, _, _ in edges):
                parsed = parse(item.path, item.language, item.code)
                for path, spec, target in edges:
                    if path == item.path and spec in parsed.imports and target != path:
                        facts.append(f"imports {_code(spec)}, resolved to {_code(target)}")
                        break
            if facts:
                parts.append(f"- {_code(item.path)} " + " and ".join(facts) + f" [{i}].")
        return "\n\n".join(parts)

    return describe

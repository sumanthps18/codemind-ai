import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import current_user, owned_repo
from app.db import get_db
from app.models import Dependency, Endpoint, File, Symbol, User

router = APIRouter(tags=["Code intelligence"])
DB = Annotated[Session, Depends(get_db)]
Account = Annotated[User, Depends(current_user)]


@router.get("/repositories/{repository_id}/files")
def files(repository_id: int, user: Account, db: DB):
    repo = owned_repo(db, repository_id, user.id)
    return (
        db.execute(
            select(File.id, File.path, File.language)
            .filter_by(repository_id=repo.id)
            .order_by(File.path)
        )
        .mappings()
        .all()
    )


def describe(db, repo_id, path=None):
    cols = [File.id, File.path, File.language]
    if path is not None:
        cols.append(File.content)
    stmt = select(*cols).filter_by(repository_id=repo_id)
    if path is not None:
        stmt = stmt.where(File.path == path)
    records = {
        row.path: dict(**row, symbols=[], dependencies=[], endpoints=[], imported_by=[])
        for row in db.execute(stmt.order_by(File.path)).mappings()
    }
    for table, key, fields in [
        (Symbol, "symbols", "name kind start_line end_line parent calls"),
        (Endpoint, "endpoints", "path method handler line"),
        (Dependency, "dependencies", "name target"),
    ]:
        stmt = (
            select(File.path, table)
            .join(table, table.file_id == File.id)
            .where(File.repository_id == repo_id)
        )
        if path is not None:
            stmt = stmt.where(
                (File.path == path) | (Dependency.target == path)
                if table == Dependency
                else File.path == path
            )
        for source, item in db.execute(stmt.order_by(table.id)):
            if source in records:
                records[source][key].append({f: getattr(item, f) for f in fields.split()})
            if table == Dependency and item.target in records:
                records[item.target]["imported_by"].append(source)
    return records


@router.get("/repositories/{repository_id}/files/content")
def content(
    repository_id: int,
    user: Account,
    db: DB,
    path: str = Query(min_length=1, max_length=1024),
    sha: str | None = None,
):
    repo = owned_repo(db, repository_id, user.id)
    if sha and repo.sha != sha:
        raise HTTPException(
            409,
            "This citation belongs to an older index. Open the latest file in Explorer.",
        )
    record = describe(db, repo.id, path).get(path)
    if not record:
        raise HTTPException(404, "File not found.")
    return record


@router.get("/repositories/{repository_id}/architecture")
def architecture(repository_id: int, user: Account, db: DB):
    repo = owned_repo(db, repository_id, user.id)
    return {"overview": repo.overview, "files": list(describe(db, repo.id).values())}


class Impact(BaseModel):
    repository_id: int
    path: str = Field(min_length=1, max_length=1024)
    symbol: str | None = Field(None, max_length=1024)


@router.post("/impact/analyze")
def impact(body: Impact, user: Account, db: DB):
    repo = owned_repo(db, body.repository_id, user.id)
    graph = describe(db, repo.id)
    file = graph.get(body.path)
    if not file:
        raise HTTPException(404, "File not found.")
    roots = [
        s for s in file["symbols"] if not body.symbol or body.symbol in (s["name"], s["parent"])
    ]
    if body.symbol and not roots:
        raise HTTPException(404, "Symbol not found in this file.")
    direct = {d["target"] for d in file["dependencies"] if d["target"] in graph}
    parents = set(file["imported_by"])
    related = (
        {p for neighbor in parents for p in graph[neighbor]["imported_by"]}
        - {body.path}
        - parents
        - direct
    )
    names = {s["name"] for s in roots}
    called = {call.split(".")[-1] for s in roots for call in s["calls"]}
    functions = set()
    paths = parents | direct | related | {body.path}
    for p in paths:
        for item in graph[p]["symbols"]:
            calls = {call.split(".")[-1] for call in item["calls"]}
            if item["name"] in called or names & calls:
                functions.add(f"{p} · {item['name']}")
    endpoints = [dict(**ep, file=p) for p in sorted(paths) for ep in graph[p]["endpoints"]]
    models = [m["name"] for m in repo.overview.get("models", []) if m["path"] in paths]
    tests = sorted(
        p
        for p in paths
        if re.search(r"(^|/)(__tests__|tests?|spec)(/|_)|[._](test|spec)\.", p, re.IGNORECASE)
    )
    unresolved = sum(d["target"] is None for d in file["dependencies"])
    limitations = [
        "Static import edges show file-level relationships. Call names, neighboring routes, models and tests are candidates. Dynamic imports and runtime dispatch may be missing."
    ]
    if unresolved:
        limitations.append(f"{unresolved} imports in this file are external or unresolved.")
    if not roots:
        limitations.append("No supported function or class declarations were found in this file.")
    label = body.symbol or body.path
    return {
        "summary": f"{label} has {len(parents)} direct file importers and {len(related)} further upstream files within two hops. Check {len(functions)} matching call targets or callers and {len(tests)} connected test files.",
        "direct": sorted(direct),
        "imported_by": sorted(parents),
        "related": sorted(related),
        "tests": tests,
        "endpoints": endpoints,
        "models": models,
        "functions": sorted(functions),
        "limitations": limitations,
    }

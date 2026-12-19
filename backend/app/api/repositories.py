import re
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi import File as Upload
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.security import current_user, github_token, owned_repo
from app.db import get_db
from app.models import File, Job, Repository, Symbol, User
from app.repository.github import preview
from app.repository.zip_handler import validate_archive
from app.workers import indexing

router = APIRouter(prefix="/repositories", tags=["Repositories"])
DB = Annotated[Session, Depends(get_db)]
Account = Annotated[User, Depends(current_user)]
Patterns = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=150, pattern=r"^[^\x00]+$")]],
    Field(max_length=40),
]


class Preview(BaseModel):
    url: str = Field(max_length=300)


class Connect(Preview):
    branch: str = Field(min_length=1, max_length=255)
    exclusions: Patterns = Field(default_factory=list)


def list_records(db, user_id, repo_id=None):
    ids = select(Repository.id).filter_by(user_id=user_id)
    if repo_id:
        ids = ids.where(Repository.id == repo_id)
    counts = (
        select(
            File.repository_id,
            func.count(func.distinct(File.id)).label("files"),
            func.sum(case((Symbol.kind.in_(["method", "function"]), 1), else_=0)).label(
                "functions"
            ),
            func.sum(case((Symbol.kind == "class", 1), else_=0)).label("classes"),
        )
        .outerjoin(Symbol)
        .where(File.repository_id.in_(ids))
        .group_by(File.repository_id)
        .subquery()
    )
    latest = select(func.max(Job.id)).where(Job.repository_id.in_(ids)).group_by(Job.repository_id)
    rows = db.execute(
        select(Repository, Job, counts.c.files, counts.c.functions, counts.c.classes)
        .outerjoin(Job, (Job.repository_id == Repository.id) & Job.id.in_(latest))
        .outerjoin(counts, counts.c.repository_id == Repository.id)
        .where(Repository.id.in_(ids))
        .order_by(Repository.id.desc())
    )
    return [
        {
            "id": r.id,
            "name": r.name,
            "owner": r.owner,
            "source": r.source,
            "url": r.url,
            "branch": r.branch,
            "language": r.language,
            "frameworks": r.frameworks,
            "overview": r.overview,
            "status": r.status,
            "indexed_at": r.indexed_at,
            "created_at": r.created_at,
            "sha": r.sha,
            "file_count": files or 0,
            "function_count": functions or 0,
            "class_count": classes or 0,
            "progress": j.progress if j else 0,
            "error": j.error if j else None,
        }
        for r, j, files, functions, classes in rows
    ]


def enqueue(db, repo):
    repo.status = "queued"
    db.add(repo)
    db.flush()
    db.add(Job(repository_id=repo.id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An indexing job is already in progress.") from None
    if settings.embedded_worker:
        indexing.worker_wake.set()
    return list_records(db, repo.user_id, repo.id)[0]


@router.get("")
def repositories(user: Account, db: DB):
    return list_records(db, user.id)


@router.post("/preview")
def github_preview(body: Preview, user: Account, db: DB):
    try:
        token = github_token(db, user.id)
        db.commit()
        return preview(body.url, token)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/connect", status_code=202)
def connect(body: Connect, user: Account, db: DB):
    info = github_preview(body, user, db)
    if body.branch not in info["branches"]:
        raise HTTPException(422, "Select an available branch.")
    return enqueue(
        db,
        Repository(
            user_id=user.id,
            source="github",
            owner=info["owner"],
            name=info["name"],
            url=info["url"],
            branch=body.branch,
            exclusions=body.exclusions,
        ),
    )


@router.post("/upload", status_code=202)
def upload(
    user: Account,
    db: DB,
    file: UploadFile = Upload(...),
    exclusions: str = Form("", max_length=6100),
):
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(400, "Choose a .zip file.")
    name = re.split(r"[/\\]", file.filename)[-1][:-4].strip()[:120]
    if not name or any(ord(c) < 32 for c in name):
        raise HTTPException(400, "Invalid project name.")
    data = file.file.read(settings.max_upload_mb * 1024**2 + 1)
    if len(data) > settings.max_upload_mb * 1024**2:
        raise HTTPException(413, "ZIP file is too large.")
    try:
        patterns = TypeAdapter(Patterns).validate_python(
            [p.strip() for p in exclusions.splitlines() if p.strip()]
        )
        validate_archive(data)
    except ValidationError:
        raise HTTPException(
            422, "Use up to 40 exclusion patterns of 150 characters each."
        ) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return enqueue(
        db,
        Repository(
            user_id=user.id,
            name=name,
            owner=user.name,
            source="zip",
            archive=data,
            exclusions=patterns,
        ),
    )


@router.get("/{repository_id}")
def detail(repository_id: int, user: Account, db: DB):
    owned_repo(db, repository_id, user.id)
    return list_records(db, user.id, repository_id)[0]


@router.delete("/{repository_id}")
def remove(repository_id: int, user: Account, db: DB):
    db.delete(owned_repo(db, repository_id, user.id))
    db.commit()
    return {"ok": True}


@router.post("/{repository_id}/index", status_code=202)
def reindex(repository_id: int, user: Account, db: DB):
    repo = owned_repo(db, repository_id, user.id)
    if repo.status in ("queued", "indexing"):
        raise HTTPException(409, "Indexing in progress.")
    return enqueue(db, repo)


@router.get("/{repository_id}/index-status")
def status(repository_id: int, user: Account, db: DB):
    owned_repo(db, repository_id, user.id)
    job = db.scalar(select(Job).filter_by(repository_id=repository_id).order_by(Job.id.desc()))
    if not job:
        raise HTTPException(404, "Job not found.")
    return {
        "status": job.status,
        "progress": job.progress,
        "error": job.error,
        "updated_at": job.updated_at,
    }

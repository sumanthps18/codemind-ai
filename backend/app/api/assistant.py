"""Authenticated assistant, conversation history and bug investigations."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import current_user, owned_repo
from app.db import get_db
from app.models import Conversation, Investigation, Message, Repository, User, utcnow
from app.rag.generator import Answer, answer, redact
from app.rag.insights import describe_matches
from app.rag.retriever import EmbeddingUnavailable, Filters, StaleIndex, retrieve
from app.rag.routes import route_inventory

router = APIRouter(tags=["Assistant"])
DB = Annotated[Session, Depends(get_db)]
Account = Annotated[User, Depends(current_user)]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    repository_id: int = Field(gt=0, le=2147483647)

    @field_validator("*")
    @classmethod
    def text_only(cls, value):
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Provide text without binary characters.")
        return value


class Question(Request):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = Field(None, gt=0, le=2147483647)
    filters: Filters | None = None


class BugReport(Request):
    error: str = Field("", max_length=10000)
    description: str = Field("", max_length=4000)
    logs: str = Field("", max_length=50000)

    @model_validator(mode="after")
    def require_description(self):
        if not (self.error or self.description or self.logs):
            raise ValueError("Include an error, description or log.")
        return self


class Source(BaseModel):
    path: str
    language: str
    symbol: str | None
    sha: str
    start_line: int
    end_line: int
    snippet: str


class Result(BaseModel):
    answer: str
    mode: Literal["llm", "evidence", "insufficient"]
    sources: list[Source]


class ChatResponse(Result):
    conversation_id: int


class InvestigationResponse(Result):
    id: int


class ConversationInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    repository_id: int
    updated_at: datetime


class Turn(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    role: str
    content: str
    sources: list[Source]
    mode: str
    created_at: datetime


class History(ConversationInfo):
    messages: list[Turn]


def _conversations(user_id: int, repository_id: int | None):
    query = select(Conversation).join(Repository).where(Repository.user_id == user_id)
    if repository_id is not None:
        query = query.where(Conversation.repository_id == repository_id)
    return query


def _owned_thread(db: Session, user_id: int, thread_id: int, repository_id: int | None = None):
    thread = db.scalar(_conversations(user_id, repository_id).where(Conversation.id == thread_id))
    if not thread:
        raise HTTPException(404, "Conversation not found")
    return thread


def _messages(user_id: int, thread: Conversation):
    return (
        select(Message)
        .join(Conversation)
        .join(Repository)
        .where(
            Repository.user_id == user_id,
            Repository.id == thread.repository_id,
            Conversation.id == thread.id,
        )
    )


@router.get("/conversations/count")
def conversation_count(user: Account, db: DB, repository_id: int | None = None):
    return {
        "count": db.scalar(
            select(func.count()).select_from(_conversations(user.id, repository_id).subquery())
        )
    }


@router.get("/conversations", response_model=list[ConversationInfo])
def conversations(
    user: Account,
    db: DB,
    repository_id: int | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    return db.scalars(
        _conversations(user.id, repository_id)
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()


@router.get("/conversations/{thread_id}", response_model=History)
def history(thread_id: int, user: Account, db: DB):
    thread = _owned_thread(db, user.id, thread_id)
    messages = db.scalars(_messages(user.id, thread).order_by(Message.id))
    return {
        **ConversationInfo.model_validate(thread).model_dump(),
        "messages": messages.all(),
    }


@router.delete("/conversations/{thread_id}")
def delete_conversation(thread_id: int, user: Account, db: DB):
    db.delete(_owned_thread(db, user.id, thread_id))
    db.commit()
    return {"ok": True}


def _respond(
    db: Session,
    user: User,
    repo: Repository,
    text: str,
    *,
    previous: str | None = None,
    filters: Filters | None = None,
    bug: bool = False,
) -> Answer:
    if repo.status != "ready":
        raise HTTPException(409, "Wait for indexing to finish first.")
    user_id, repo_id, sha, provider = user.id, repo.id, repo.sha, user.provider
    indexed_at = repo.indexed_at
    response = None if bug else route_inventory(db, repo, user_id, text, filters)
    if response is None:
        try:
            evidence = retrieve(db, repo, user_id, text, filters, previous)
        except StaleIndex as exc:
            raise HTTPException(409, str(exc)) from exc
        except EmbeddingUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        # Release the DB connection while waiting on the remote provider.
        db.commit()
        response = answer(
            evidence,
            text,
            previous=previous,
            provider=provider,
            bug=bug,
            describe=describe_matches(db, repo, user_id, text, filters, previous=previous),
        )
    # A reindex or deletion during generation would make the sources stale.
    current = db.scalar(
        select(Repository.id)
        .where(
            Repository.id == repo_id,
            Repository.user_id == user_id,
            Repository.status == "ready",
            Repository.sha == sha,
            Repository.indexed_at == indexed_at,
        )
        .with_for_update()
    )
    if current is None:
        raise HTTPException(409, "The repository changed. Retry against its latest index.")
    return response


@router.post("/chat", response_model=ChatResponse)
def chat(data: Question, user: Account, db: DB):
    repo = owned_repo(db, data.repository_id, user.id)
    previous = None
    if data.conversation_id:
        thread = _owned_thread(db, user.id, data.conversation_id, repo.id)
        previous = db.scalar(
            _messages(user.id, thread)
            .with_only_columns(Message.content)
            .where(Message.role == "user")
            .order_by(Message.id.desc())
            .limit(1)
        )
    response = _respond(db, user, repo, data.question, previous=previous, filters=data.filters)
    if data.conversation_id:
        thread = _owned_thread(db, user.id, data.conversation_id, repo.id)
        thread.updated_at = utcnow()
    else:
        thread = Conversation(repository_id=repo.id, title=" ".join(data.question.split())[:96])
        db.add(thread)
        db.flush()
    db.add_all(
        [
            Message(conversation_id=thread.id, role="user", content=data.question),
            Message(
                conversation_id=thread.id,
                role="assistant",
                content=response.answer,
                sources=response.sources,
                mode=response.mode,
            ),
        ]
    )
    db.commit()
    return {"conversation_id": thread.id, **asdict(response)}


@router.post("/bugs/investigate", response_model=InvestigationResponse)
def investigate(data: BugReport, user: Account, db: DB):
    repo = owned_repo(db, data.repository_id, user.id)
    # Keep both ends of a traceback, avoid persisting the raw uploaded log.
    logs = data.logs if len(data.logs) <= 4000 else data.logs[:1200] + "\n…\n" + data.logs[-2800:]
    report = redact("\n".join(filter(None, [data.error, data.description, logs])))
    response = _respond(db, user, repo, report, bug=True)
    investigation = Investigation(
        repository_id=repo.id,
        description=redact(data.description or data.error or "Log upload")[:4000],
        answer=response.answer,
        sources=response.sources,
    )
    db.add(investigation)
    db.commit()
    return {"id": investigation.id, **asdict(response)}

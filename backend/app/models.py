from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped
from sqlalchemy.orm import mapped_column as col

from app.config import settings


def utcnow():
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Record(Base):
    __abstract__ = True
    id: Mapped[int] = col(primary_key=True)
    created_at: Mapped[datetime] = col(default=utcnow)


def parent_id(table):
    return col(ForeignKey(table + ".id", ondelete="CASCADE"), index=True)


class User(Record):
    __tablename__ = "users"
    email: Mapped[str] = col(unique=True)
    name: Mapped[str]
    password_hash: Mapped[str]
    provider: Mapped[str] = col(default="evidence")
    session_version: Mapped[int] = col(default=0)
    reset_digest: Mapped[str | None] = col(unique=True)
    reset_expiry: Mapped[datetime | None]
    oauth_digest: Mapped[str | None]
    oauth_expiry: Mapped[datetime | None]


class GithubAccount(Record):
    __tablename__ = "github_accounts"
    user_id: Mapped[int] = parent_id("users")
    login: Mapped[str]
    encrypted_token: Mapped[str]
    __table_args__ = (UniqueConstraint("user_id"),)


class Repository(Record):
    __tablename__ = "repositories"
    user_id: Mapped[int] = parent_id("users")
    name: Mapped[str]
    owner: Mapped[str]
    source: Mapped[str]
    url: Mapped[str | None]
    branch: Mapped[str | None]
    language: Mapped[str | None]
    frameworks: Mapped[list] = col(JSON, default=list)
    overview: Mapped[dict] = col(JSON, default=dict)
    exclusions: Mapped[list] = col(JSON, default=list)
    status: Mapped[str] = col(default="queued")
    indexed_at: Mapped[datetime | None]
    sha: Mapped[str | None]
    archive: Mapped[bytes | None] = col(LargeBinary, deferred=True)
    embedding_model: Mapped[str | None]


class Version(Record):
    __tablename__ = "versions"
    repository_id: Mapped[int] = parent_id("repositories")
    sha: Mapped[str]


class Job(Record):
    __tablename__ = "jobs"
    repository_id: Mapped[int] = parent_id("repositories")
    status: Mapped[str] = col(default="queued", index=True)
    progress: Mapped[int] = col(default=0)
    error: Mapped[str | None]
    updated_at: Mapped[datetime] = col(DateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        Index(
            "uq_active_job",
            "repository_id",
            unique=True,
            postgresql_where=text("status IN ('queued','indexing')"),
            sqlite_where=text("status IN ('queued','indexing')"),
        ),
    )


class File(Record):
    __tablename__ = "files"
    repository_id: Mapped[int] = parent_id("repositories")
    path: Mapped[str]
    language: Mapped[str]
    content: Mapped[str]
    hash: Mapped[str]
    __table_args__ = (UniqueConstraint("repository_id", "path"),)


class Chunk(Record):
    __tablename__ = "chunks"
    file_id: Mapped[int] = parent_id("files")
    path: Mapped[str]
    language: Mapped[str]
    start_line: Mapped[int]
    end_line: Mapped[int]
    content: Mapped[str]
    symbol: Mapped[str | None]
    sha: Mapped[str]


class Embedding(Record):
    __tablename__ = "embeddings"
    chunk_id: Mapped[int] = parent_id("chunks")
    vector: Mapped[list] = col(Vector(settings.embedding_dim).with_variant(JSON(), "sqlite"))
    __table_args__ = (
        UniqueConstraint("chunk_id"),
        Index(
            "ix_embeddings_cosine",
            "vector",
            postgresql_using="hnsw",
            postgresql_ops={"vector": "vector_cosine_ops"},
            postgresql_with={"m": 12, "ef_construction": 64},
        ).ddl_if(dialect="postgresql"),
    )


class Symbol(Record):
    __tablename__ = "symbols"
    file_id: Mapped[int] = parent_id("files")
    name: Mapped[str] = col(index=True)
    kind: Mapped[str]
    start_line: Mapped[int]
    end_line: Mapped[int]
    calls: Mapped[list] = col(JSON, default=list)
    parent: Mapped[str | None]


class Dependency(Record):
    __tablename__ = "dependencies"
    file_id: Mapped[int] = parent_id("files")
    name: Mapped[str]
    target: Mapped[str | None] = col(index=True)


class Endpoint(Record):
    __tablename__ = "endpoints"
    file_id: Mapped[int] = parent_id("files")
    method: Mapped[str]
    path: Mapped[str]
    handler: Mapped[str | None]
    line: Mapped[int]


class Conversation(Record):
    __tablename__ = "conversations"
    repository_id: Mapped[int] = parent_id("repositories")
    title: Mapped[str]
    updated_at: Mapped[datetime] = col(default=utcnow, onupdate=utcnow)


class Message(Record):
    __tablename__ = "messages"
    conversation_id: Mapped[int] = parent_id("conversations")
    role: Mapped[str]
    content: Mapped[str]
    sources: Mapped[list] = col(JSON, default=list)
    mode: Mapped[str] = col(default="user")


class Investigation(Record):
    __tablename__ = "investigations"
    repository_id: Mapped[int] = parent_id("repositories")
    description: Mapped[str]
    answer: Mapped[str]
    sources: Mapped[list] = col(JSON, default=list)

import os
import secrets
from typing import Literal

import certifi
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def postgres_url(value: str, *, direct: bool = False) -> str:
    """Normalize psycopg DSNs without ever interpolating credentials into errors."""
    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise ValueError("Invalid database connection URL") from None
    if url.drivername not in ("postgres", "postgresql", "postgresql+psycopg"):
        raise ValueError("A PostgreSQL connection URL is required")
    url = url.set(drivername="postgresql+psycopg")
    host = (url.host or "").lower()
    if host.endswith(".neon.tech"):
        if direct and host.split(".")[0].endswith("-pooler"):
            raise ValueError("Migrations require the direct Neon endpoint")
        if url.query.get("sslmode", "require") not in ("require", "verify-ca", "verify-full"):
            raise ValueError("Neon requires TLS")
        url = url.update_query_dict(
            {
                "sslmode": "verify-full",
                "sslrootcert": url.query.get("sslrootcert", certifi.where()),
                "channel_binding": "require",
            }
        )
    return url.render_as_string(hide_password=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )
    environment: Literal["development", "test", "production"] = "development"
    database_url: str = Field(default="sqlite:///./codemind.db", repr=False)
    direct_database_url: str = Field(default="", repr=False)
    jwt_secret: str = Field(default="", repr=False)
    frontend_origin: str = "http://localhost:5173"
    api_origin: str = "http://localhost:8000"
    cookie_cross_site: bool = False
    embedded_worker: bool = True
    github_client_id: str = ""
    github_client_secret: str = Field(default="", repr=False)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = Field(default="", repr=False)
    mail_from: str = ""
    resend_api_key: str = Field(default="", repr=False)
    max_upload_mb: int = Field(default=20, ge=1, le=100)
    max_files: int = 3000
    max_file_bytes: int = 500000
    max_expanded_mb: int = 80
    exclude_patterns: list[str] = []
    embedding_provider: Literal["hash", "sentence-transformers", "onnx"] = "hash"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = Field(384, gt=0, le=2000)
    reranker_model: str = ""
    llm_api_key: str = Field(default="", repr=False)
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4.1-mini"
    llm_provider: Literal["openai", "gemini", "evidence"] = "evidence"
    gemini_api_key: str = Field(default="", repr=False)
    gemini_model: str = Field(default="gemini-3.5-flash-lite", pattern=r"^gemini-[a-z0-9.-]{1,80}$")

    @property
    def active_model(self) -> str | None:
        if self.llm_provider == "gemini" and self.gemini_api_key.strip():
            return self.gemini_model
        if self.llm_provider == "openai" and self.llm_api_key.strip():
            return self.llm_model.strip() or None
        return None

    @property
    def model_preference(self) -> str | None:
        # Only an explicit opt-in for the active service allows sharing excerpts.
        if not self.active_model:
            return None
        return "gemini" if self.llm_provider == "gemini" else "model"

    @property
    def production(self):
        return self.environment == "production"

    @model_validator(mode="after")
    def validate_runtime(self):
        if not self.database_url.startswith("sqlite"):
            self.database_url = postgres_url(self.database_url)
        if self.direct_database_url:
            self.direct_database_url = postgres_url(self.direct_database_url, direct=True)
            direct = make_url(self.direct_database_url)
            app = make_url(self.database_url)
            if direct.database != app.database or direct.host != (app.host or "").replace(
                "-pooler.", ".", 1
            ):
                raise ValueError("Both database URLs must target the same database and branch")
        if self.embedding_provider == "onnx" and self.embedding_dim != 384:
            raise ValueError("The ONNX MiniLM model requires 384 dimensions")
        self.frontend_origin = self.frontend_origin.rstrip("/")
        self.api_origin = self.api_origin.rstrip("/")
        if self.production:
            if not self.database_url.startswith("postgresql+psycopg://"):
                raise ValueError("Production requires PostgreSQL")
            if not all(
                url.startswith("https://")
                for url in (self.frontend_origin, self.api_origin, self.llm_base_url)
            ):
                raise ValueError("Production requires HTTPS origins")
        if not self.jwt_secret and not self.production and not self.github_client_id:
            self.jwt_secret = secrets.token_urlsafe(48)
        if len(self.jwt_secret) < 32:
            raise ValueError("Provide a persistent JWT_SECRET with at least 32 random characters")
        return self


def load_settings():
    if os.getenv("ENVIRONMENT") in {"production", "test"}:
        return Settings(_env_file=None)
    # The optional local Neon override keeps existing local database settings intact.
    return Settings(_env_file=(".env", ".env.neon"))


settings = load_settings()

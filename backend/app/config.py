import os
import secrets
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )
    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./codemind.db"
    jwt_secret: str = ""
    frontend_origin: str = "http://localhost:5173"
    api_origin: str = "http://localhost:8000"
    cookie_cross_site: bool = False
    embedded_worker: bool = True
    github_client_id: str = ""
    github_client_secret: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = ""
    max_upload_mb: int = Field(default=20, ge=1, le=100)
    max_files: int = 3000
    max_file_bytes: int = 500000
    max_expanded_mb: int = 80
    exclude_patterns: list[str] = []
    embedding_provider: Literal["hash", "sentence-transformers"] = "hash"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = Field(384, gt=0, le=2000)
    reranker_model: str = ""
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4.1-mini"
    llm_provider: Literal["openai", "evidence"] = "evidence"

    @property
    def production(self):
        return self.environment == "production"

    @model_validator(mode="after")
    def validate_runtime(self):
        self.database_url = self.database_url.replace(
            "postgres://", "postgresql+psycopg://", 1
        ).replace("postgresql://", "postgresql+psycopg://", 1)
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


settings = Settings(_env_file=None if os.getenv("ENVIRONMENT") == "test" else ".env")

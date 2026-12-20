import os
import tempfile
from pathlib import Path

import pytest

scratch = tempfile.TemporaryDirectory()
os.environ.update(
    DATABASE_URL="sqlite:///" + (Path(scratch.name) / "test.db").as_posix(),
    DIRECT_DATABASE_URL="",
    ENVIRONMENT="test",
    EMBEDDED_WORKER="false",
    EMBEDDING_PROVIDER="hash",
    EMBEDDING_DIM="384",
    LLM_PROVIDER="evidence",
    JWT_SECRET="test-only-" * 5,
)
os.environ["LLM_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["GEMINI_MODEL"] = "gemini-3.5-flash-lite"
os.environ["RESEND_API_KEY"] = ""
os.environ["SMTP_HOST"] = ""
os.environ["MAIL_FROM"] = ""
os.environ["RERANKER_MODEL"] = ""
os.environ["GITHUB_CLIENT_ID"] = ""
os.environ["GITHUB_CLIENT_SECRET"] = ""
from app.db import engine
from app.models import Base


@pytest.fixture(autouse=True)
def fresh_database():
    assert engine.dialect.name == "sqlite"
    assert Path(engine.url.database).resolve().parent == Path(scratch.name).resolve()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    engine.dispose()

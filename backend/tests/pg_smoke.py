"""Run with python -m tests.pg_smoke against a migrated, disposable test database."""

import io
import uuid
from zipfile import ZipFile

from fastapi.testclient import TestClient
from sqlalchemy import delete, text

from app.config import settings
from app.db import engine
from app.main import app
from app.models import User
from app.workers.indexing import run_once


def smoke():
    if (engine.url.host or "").endswith(".neon.tech"):
        raise RuntimeError("Use disposable local PostgreSQL for this cleanup-based test")
    if (
        settings.environment != "test"
        or settings.embedded_worker
        or engine.dialect.name != "postgresql"
    ):
        raise RuntimeError("Use PostgreSQL, ENVIRONMENT=test and EMBEDDED_WORKER=false")
    with engine.connect() as db:
        assert db.scalar(text("select extversion from pg_extension where extname='vector'"))
        assert db.scalar(text("select version_num from alembic_version")) == "0002"
        assert (
            db.scalar(
                text("select indexdef from pg_indexes where indexname='ix_embeddings_cosine'")
            ).find("vector_cosine_ops")
            > 0
        )
        assert db.scalar(text("select relrowsecurity from pg_class where oid='users'::regclass"))
        assert not db.scalar(text("select count(*) from repositories"))
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/register",
            json={
                "name": "Example",
                "email": uuid.uuid4().hex + "@example.org",
                "password": uuid.uuid4().hex,
            },
        )
        assert response.status_code == 201
        user_id = response.json()["id"]
        try:
            data = io.BytesIO()
            with ZipFile(data, "w") as archive:
                archive.writestr("users.py", "def get_user(user_id):\n    return db.find(user_id)")
                archive.writestr(
                    "api.py",
                    'from users import get_user\n@app.get("/profile")\ndef profile(user_id):\n    return get_user(user_id)',
                )
                archive.writestr("geometry.py", "def area(radius):\n    return 3.14 * radius ** 2")
            response = client.post(
                "/api/repositories/upload",
                files={"file": ("demo.zip", data.getvalue())},
            )
            assert response.status_code == 202
            rid = response.json()["id"]
            assert run_once()
            assert client.get(f"/api/repositories/{rid}").json()["status"] == "ready"
            response = client.post(
                "/api/chat",
                json={
                    "repository_id": rid,
                    "question": "How does profile fetch user records using get_user?",
                },
            )
            assert {"api.py", "users.py"} <= {s["path"] for s in response.json()["sources"]}
            assert "which calls `get_user`" in response.json()["answer"]
            inventory = client.post(
                "/api/chat",
                json={"repository_id": rid, "question": "Find all API endpoints"},
            ).json()
            assert "GET /profile" in inventory["answer"]
            (route,) = inventory["sources"]
            assert route["path"] == "api.py" and route["start_line"] == route["end_line"] == 2
            assert route["snippet"] == '@app.get("/profile")'
            assert client.delete(f"/api/repositories/{rid}").is_success
        finally:
            with engine.begin() as db:
                db.execute(delete(User).where(User.id == user_id))
    print("PostgreSQL indexing and hybrid retrieval passed")


if __name__ == "__main__":
    smoke()

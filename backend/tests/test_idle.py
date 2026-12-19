"""Free-tier liveness, durable queue wakeups and bounded HTTP streaming."""

import asyncio
import io
import threading
from queue import Queue
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.db import SessionLocal, engine
from app.main import app
from app.models import Job, Repository, User, utcnow
from app.workers import indexing


def archive():
    data = io.BytesIO()
    with ZipFile(data, "w") as out:
        out.writestr("example.py", "def hello(): return 'hello'")
    return data.getvalue()


def test_liveness_never_contacts_database_and_readiness_fails_safely(monkeypatch):
    def unavailable():
        raise SQLAlchemyError("Never return this diagnostic to callers")

    with TestClient(app) as client:
        assert client.get("/ready").status_code == 200
        monkeypatch.setattr(engine, "connect", unavailable)
        assert client.get("/health").json() == {"status": "ok"}
        result = client.get("/ready")
        assert result.status_code == 503
        assert result.json() == {"detail": "Database is not ready."}


def test_embedded_startup_drain_idle_wait_lease_and_enqueue(monkeypatch):
    now = utcnow()
    waits = Queue()

    class ObservedWake(threading.Event):
        def wait(self, timeout=None):
            # Simulate the recovery deadline without a 30-minute sleep.
            if timeout is not None:
                waits.put(timeout)
                monkeypatch.setattr(indexing, "utcnow", lambda: now + indexing.STALE * 2)
                return False
            waits.put(None)
            return super().wait()

    monkeypatch.setattr(indexing, "utcnow", lambda: now)
    monkeypatch.setattr(indexing, "worker_wake", ObservedWake())
    monkeypatch.setattr(settings, "embedded_worker", True)
    with SessionLocal.begin() as db:
        user = User(name="Test", email="test@example.org", password_hash="unused")
        db.add(user)
        db.flush()
        for status in ("queued", "indexing"):
            repo = Repository(
                user_id=user.id,
                name=status,
                owner=user.name,
                source="zip",
                status=status,
                archive=archive(),
            )
            db.add(repo)
            db.flush()
            db.add(Job(repository_id=repo.id, status=status, updated_at=now))

    with TestClient(app) as client:
        assert waits.get(timeout=5) == indexing.STALE.total_seconds()
        assert waits.get(timeout=5) is None  # No timeout on empty queue.
        with SessionLocal() as db:
            assert db.scalars(select(Job.status)).all() == ["ready", "ready"]

        signup = client.post(
            "/api/auth/register",
            json={"name": "Other", "email": "other@example.org", "password": "test-password"},
        )
        assert signup.status_code == 201
        result = client.post("/api/repositories/upload", files={"file": ("app.zip", archive())})
        assert result.status_code == 202
        assert waits.get(timeout=5) is None
        path = f"/api/repositories/{result.json()['id']}"
        assert client.get(path).json()["status"] == "ready"
        assert client.post(path + "/index").status_code == 202
        assert waits.get(timeout=5) is None
        assert client.get(path).json()["overview"]["stats"]["unchanged"] == 1


def test_no_lost_wake_between_empty_check_and_wait(monkeypatch):
    stop = threading.Event()
    wake = threading.Event()
    calls = []
    observed = []

    def claim():
        calls.append(True)
        if len(calls) == 1:
            wake.set()  # A concurrent enqueue as the empty check finishes.
            return False
        stop.set()
        return True

    def wait(timeout):
        observed.append((wake.is_set(), timeout))

    monkeypatch.setattr(wake, "wait", wait)
    monkeypatch.setattr(indexing, "worker_wake", wake)
    monkeypatch.setattr(indexing, "run_once", claim)
    indexing.run_worker(stop, embedded=True)
    assert len(calls) == 2
    assert observed == [(True, None)]


def test_standalone_worker_polls_across_processes(monkeypatch):
    stop = threading.Event()
    delays = []

    def wait(timeout):
        delays.append(timeout)
        stop.set()

    monkeypatch.setattr(stop, "wait", wait)
    monkeypatch.setattr(indexing, "run_once", lambda: False)
    indexing.run_worker(stop)
    assert delays == [1]


@pytest.mark.parametrize("framing", ["chunked", "missing", "understated"])
def test_stream_limit_counts_bytes_instead_of_trusting_proxy_headers(monkeypatch, framing):
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    start = b'--abc\r\nContent-Disposition: form-data; name="file"; filename="app.zip"\r\n\r\n'
    end = b"\r\n--abc--\r\n"

    async def stream(too_large):
        yield start
        if too_large:
            yield b"a" * (1024**2)
            yield b"b" * 65536
            pytest.fail("The parser kept reading beyond the hard limit.")
        yield archive()
        yield end

    async def exercise():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            result = await client.post(
                "/api/auth/register",
                json={"name": "Tester", "email": "tester@example.org", "password": "test-password"},
            )
            assert result.status_code == 201
            for too_large, expected in ((False, 202), (True, 413)):
                request = client.build_request(
                    "POST",
                    "/api/repositories/upload",
                    content=stream(too_large),
                    headers={"Content-Type": "multipart/form-data; boundary=abc"},
                )
                if framing != "chunked":
                    request.headers.pop("transfer-encoding", None)
                if framing == "understated":
                    request.headers["content-length"] = "1"
                response = await client.send(request)
                assert response.status_code == expected, response.text
            repos = await client.get("/api/repositories")
            assert len(repos.json()) == 1

    asyncio.run(exercise())


def test_post_framing_early_rejections_and_origin_checks():
    with TestClient(app) as client:
        endpoint = "/api/auth/login"
        for headers, expected in [
            ({"Content-Length": "9999999"}, 413),
            ({"Content-Length": "-1"}, 400),
            ({"Content-Length": "2", "Transfer-Encoding": "chunked"}, 400),
            ({"Origin": "https://untrusted.example"}, 403),
        ]:
            result = client.post(endpoint, content=b"{}", headers=headers)
            assert result.status_code == expected

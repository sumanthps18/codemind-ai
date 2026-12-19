"""HTTP tests against the real database, parser, queue and offline retrieval stack."""

import base64
import hashlib
import secrets
from contextlib import contextmanager
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api import auth
from app.config import settings
from app.core.security import SESSION, digest, github_token
from app.db import SessionLocal
from app.main import app
from app.models import Base, GithubAccount, User
from app.workers.indexing import run_once


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "reranker_model", "")
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as http:
        yield http


def register(client, email="owner@example.org"):
    credentials = {"email": email, "password": secrets.token_urlsafe(24)}
    response = client.post("/api/auth/register", json={"name": "Dev", **credentials})
    assert response.status_code == 201 and response.json()["email"] == email
    assert "httponly" in response.headers["set-cookie"].lower()
    assert credentials["password"] not in response.text and "password_hash" not in response.text
    return credentials


def test_session_lifecycle_and_request_guards(client):
    assert client.get("/api/repositories").status_code == 401
    invalid = {"name": "Dev", "email": "bad", "password": "short"}
    rejected = client.post("/api/auth/register", json=invalid)
    assert rejected.status_code == 422 and "short" not in rejected.text
    credentials = register(client)
    with SessionLocal() as db:
        assert db.scalar(select(User.password_hash)).startswith("$argon2")
    assert (
        client.post("/api/auth/register", json={"name": "Duplicate", **credentials}).status_code
        == 409
    )
    change = {"name": "New name", "provider": "evidence"}
    assert (
        client.patch(
            "/api/auth/me", json=change, headers={"Origin": "https://untrusted.invalid"}
        ).status_code
        == 403
    )
    assert client.patch("/api/auth/me", json=change).json()["name"] == "New name"
    original = client.cookies.get(SESSION)
    assert client.post("/api/auth/logout").status_code == 200
    assert client.cookies.get(SESSION) is None
    assert (
        client.get("/api/auth/me", headers={"Cookie": f"{SESSION}={original}"}).status_code == 401
    )
    bad = {**credentials, "password": secrets.token_urlsafe()}
    assert client.post("/api/auth/login", json=bad).status_code == 401
    assert client.post("/api/auth/login", json=credentials).json()["provider"] == "evidence"
    assert client.get("/api/auth/me").status_code == 200


def test_recovery_is_single_use_and_invalidates_prior_sessions(client, monkeypatch):
    credentials = register(client)
    sent = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.invalid")
    monkeypatch.setattr(settings, "mail_from", "sender@example.org")
    monkeypatch.setattr(auth, "deliver_reset", lambda email, token: sent.append((email, token)))
    email = credentials["email"]
    known = client.post("/api/auth/forgot-password", json={"email": email})
    unknown = client.post("/api/auth/forgot-password", json={"email": "other@example.org"})
    assert known.status_code == 200 and known.json() == unknown.json()
    assert len(sent) == 1 and sent[0][0] == email
    token = sent[0][1]
    assert token not in known.text
    with SessionLocal() as db:
        assert db.scalar(select(User.reset_digest)) == digest(token)
    change = {"token": token, "password": secrets.token_urlsafe(24)}
    assert client.post("/api/auth/reset-password", json=change).status_code == 200
    assert client.post("/api/auth/reset-password", json=change).status_code == 400
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json=credentials).status_code == 401
    assert (
        client.post(
            "/api/auth/login", json={"email": email, "password": change["password"]}
        ).status_code
        == 200
    )


def archive(files):
    data = BytesIO()
    with ZipFile(data, "w") as output:
        for path, source in files.items():
            output.writestr(path, source)
    return data.getvalue()


PROJECT = {
    "main.py": "from auth import verify\n@app.post('/login')\ndef login():\n    return verify()\n",
    "auth.py": "from models import Account\ndef verify():\n    return Account()\n",
    "models.py": "class Account(Base):\n    id = Column(Integer)\n",
    "tests/test_login.py": "from main import login\ndef test_login():\n    login()\n",
    "ignore/extra.py": "raise Exception('excluded')",
}


def upload(client):
    response = client.post(
        "/api/repositories/upload",
        files={"file": ("project.zip", archive(PROJECT))},
        data={"exclusions": "ignore"},
    )
    assert response.status_code == 202 and response.json()["status"] == "queued"
    repo_id = response.json()["id"]
    root = f"/api/repositories/{repo_id}"
    assert client.post(root + "/index").status_code == 409
    assert run_once()
    status = client.get(root + "/index-status").json()
    assert status["status"] == "ready" and status["progress"] == 100
    return repo_id, root


def test_rejected_uploads_are_not_enqueued(client, monkeypatch):
    register(client)
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    for name, data, expected in (
        ("bad.txt", archive(PROJECT), 400),
        ("bad.zip", b"not an archive", 400),
        ("bad.zip", archive({"../escape.py": "text"}), 400),
        ("large.zip", b"x" * (1024**2 + 1), 413),
    ):
        assert (
            client.post("/api/repositories/upload", files={"file": (name, data)}).status_code
            == expected
        )
    assert client.get("/api/repositories").json() == []
    assert not run_once()


def test_real_index_explorer_impact_citations_and_cascade(client):
    register(client)
    repo_id, root = upload(client)
    repo = client.get(root).json()
    assert "archive" not in repo and repo["file_count"] == 4 and repo["class_count"] == 1
    expected = set(PROJECT) - {"ignore/extra.py"}
    assert {row["path"] for row in client.get(root + "/files").json()} == expected
    endpoint = root + "/files/content"
    assert client.get(endpoint, params={"path": "auth.py", "sha": "stale"}).status_code == 409
    assert client.get(endpoint, params={"path": "../auth.py"}).status_code == 404
    file = client.get(endpoint, params={"path": "auth.py", "sha": repo["sha"]}).json()
    assert file["content"] == PROJECT["auth.py"] and file["imported_by"] == ["main.py"]
    assert file["dependencies"][0]["target"] == "models.py"
    assert file["symbols"][0]["calls"] == ["Account"]
    graph = {f["path"]: f for f in client.get(root + "/architecture").json()["files"]}
    assert set(graph) == expected and graph["main.py"]["endpoints"][0]["handler"] == "login"
    selected = {"repository_id": repo_id, "path": "auth.py", "symbol": "verify"}
    result = client.post("/api/impact/analyze", json=selected).json()
    assert result["direct"] == ["models.py"] and result["imported_by"] == ["main.py"]
    assert result["tests"] == ["tests/test_login.py"] and result["models"] == ["Account"]
    assert result["endpoints"][0]["path"] == "/login" and result["limitations"]
    question = {
        "repository_id": repo_id,
        "question": "What does verify call?",
        "filters": {"function": "verify"},
    }
    reply = client.post("/api/chat", json=question).json()
    assert reply["mode"] == "evidence" and reply["sources"]
    assert "defines `verify`, which calls `Account` [1]" in reply["answer"]
    for source in reply["sources"]:
        assert source["sha"] == repo["sha"] and source["path"] == "auth.py"
        lines = PROJECT[source["path"]].splitlines()
        assert source["snippet"] == "\n".join(lines[source["start_line"] - 1 : source["end_line"]])
    report = client.post(
        "/api/bugs/investigate",
        json={"repository_id": repo_id, "error": "TypeError in verify"},
    )
    assert report.json()["sources"]
    assert client.post(root + "/index").status_code == 202 and run_once()
    assert client.get(root).json()["overview"]["stats"]["unchanged"] == 4
    assert client.delete(root).status_code == 200
    assert client.get(root).status_code == 404
    with SessionLocal() as db:
        assert db.scalar(select(User.id))
        for table in Base.metadata.sorted_tables:
            if table.name != "users":
                assert db.scalar(select(table.c.id).limit(1)) is None, table.name


def test_indexed_answers_and_route_listing_persist_with_source_lines(client, monkeypatch):
    register(client)
    repo_id, root = upload(client)

    def ask(question, **filters):
        response = client.post(
            "/api/chat",
            json={"repository_id": repo_id, "question": question, "filters": filters},
        )
        assert response.status_code == 200
        result = response.json()
        history = client.get(f"/api/conversations/{result['conversation_id']}").json()
        saved = history["messages"][-1]
        assert saved["content"] == result["answer"] and saved["sources"] == result["sources"]
        return result

    details = ask("Where is the login endpoint?", function="login")
    assert "`POST /login` with handler `login`" in details["answer"]
    assert "which calls `verify` [1]" in details["answer"]
    overview = ask("Explain the project architecture")
    assert "The index covers 4 files" in overview["answer"]
    assert "Possible entry points include `main.py`" in overview["answer"]
    narrowed = ask("Explain the project architecture", path="auth.py")
    assert "The index covers" not in narrowed["answer"] and "main.py" not in narrowed["answer"]
    assert [src["path"] for src in narrowed["sources"]] == ["auth.py", "auth.py"]

    def no_embedding(_):
        raise AssertionError("Route listings should use the parser index")

    monkeypatch.setattr("app.rag.retriever.embed", no_embedding)
    routes = ask("Find all API endpoints")
    assert routes["mode"] == "evidence" and "/login" in routes["answer"]
    (source,) = routes["sources"]
    assert source["path"] == "main.py" and source["start_line"] == 2
    assert source["sha"] == client.get(root).json()["sha"]
    assert ask("Find all API endpoints", language="JavaScript")["mode"] == "insufficient"


def test_model_requires_explicit_consent_even_for_existing_users(client, monkeypatch):
    register(client)
    repo_id, _ = upload(client)
    url = "/api/auth/me"
    assert client.get(url).json()["provider"] == "evidence"
    assert client.patch(url, json={"provider": "model"}).status_code == 409
    with SessionLocal.begin() as db:
        db.scalar(select(User)).provider = "default"
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        content = '{"answer":"The handler calls verify [S1].","insufficient":false}'
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": content}}]},
        )

    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_api_key", secrets.token_urlsafe())
    monkeypatch.setattr(httpx, "post", post)
    body = {"repository_id": repo_id, "question": "Where is login?"}
    assert client.get(url).json()["provider"] == "evidence"
    assert client.post("/api/chat", json=body).json()["mode"] == "evidence"
    bug = {"repository_id": repo_id, "error": "TypeError in login"}
    assert client.post("/api/bugs/investigate", json=bug).json()["mode"] == "evidence"
    assert not calls
    enabled = client.patch(url, json={"provider": "model"})
    assert enabled.json()["provider"] == "model" and settings.llm_api_key not in enabled.text
    assert client.post("/api/chat", json=body).json()["mode"] == "llm"
    assert len(calls) == 1
    assert client.patch(url, json={"provider": "evidence"}).is_success
    assert client.post("/api/chat", json=body).json()["mode"] == "evidence"
    assert len(calls) == 1


def test_other_user_cannot_read_or_mutate_repository_or_thread(client):
    register(client)
    repo_id, root = upload(client)
    question = {"repository_id": repo_id, "question": "How does login work?"}
    thread_id = client.post("/api/chat", json=question).json()["conversation_id"]
    thread = f"/api/conversations/{thread_id}"
    assert client.post("/api/auth/logout").status_code == 200
    register(client, "other@example.org")
    assert client.get("/api/repositories").json() == []
    assert client.get("/api/conversations").json() == []
    for route in (
        root,
        root + "/files",
        root + "/files/content?path=auth.py",
        root + "/architecture",
        root + "/index-status",
        thread,
    ):
        assert client.get(route).status_code == 404, route
    assert client.post(root + "/index").status_code == 404
    assert client.post("/api/chat", json=question).status_code == 404
    assert (
        client.post(
            "/api/impact/analyze", json={"repository_id": repo_id, "path": "auth.py"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/bugs/investigate", json={"repository_id": repo_id, "error": "login"}
        ).status_code
        == 404
    )
    assert client.delete(thread).status_code == 404
    assert client.delete(root).status_code == 404


def test_oauth_pkce_encrypted_token_and_private_import(client, monkeypatch):
    monkeypatch.setattr(settings, "github_client_id", "test-id")
    monkeypatch.setattr(settings, "github_client_secret", secrets.token_urlsafe())
    register(client)
    token = secrets.token_urlsafe()
    exchanged = []

    def post(url, *, data, **kwargs):
        assert url.endswith("/login/oauth/access_token")
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(data["code_verifier"].encode()).digest()
        )
        assert challenge.decode().rstrip("=") == params["code_challenge"][0]
        exchanged.append(data["code"])
        return httpx.Response(200, request=httpx.Request("POST", url), json={"access_token": token})

    def get(url, *, headers, **kwargs):
        assert headers["Authorization"] == f"Bearer {token}"
        if url.endswith("/user"):
            return httpx.Response(200, request=httpx.Request("GET", url), json={"login": "example"})
        if "/branches?" in url:
            return httpx.Response(200, json=[{"name": "main"}])
        if url.endswith("/branches/main"):
            return httpx.Response(200, json={"commit": {"sha": "f" * 40}})
        if "/zipball/" in url:
            return httpx.Response(
                302, headers={"Location": "https://codeload.github.com/example/demo"}
            )
        return httpx.Response(
            200,
            json={
                "owner": {"login": "example"},
                "name": "demo",
                "default_branch": "main",
                "private": True,
            },
        )

    @contextmanager
    def stream(method, url, *, headers, **kwargs):
        assert method == "GET" and "Authorization" not in headers
        data = archive({"demo-f/main.py": PROJECT["main.py"]})
        yield httpx.Response(200, stream=httpx.ByteStream(data))

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "stream", stream)
    callback = "/api/github/callback"
    client.get("/api/github/authorize")
    invalid = client.get(callback, params={"state": "invalid", "code": "test"})
    assert invalid.headers["location"].endswith("github=error") and not exchanged
    start = client.get("/api/github/authorize")
    params = parse_qs(urlsplit(start.json()["url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    payload = {"state": params["state"][0], "code": "test"}
    success = client.get(callback, params=payload)
    assert success.status_code == 303 and success.headers["location"].endswith("github=connected")
    assert client.get(callback, params=payload).headers["location"].endswith("github=error")
    assert exchanged == ["test"]
    profile = client.get("/api/auth/me")
    assert profile.json()["github_login"] == "example" and token not in profile.text
    with SessionLocal() as db:
        encrypted = db.scalar(select(GithubAccount.encrypted_token))
        assert token not in encrypted and github_token(db, profile.json()["id"]) == token
    connect = client.post(
        "/api/repositories/connect",
        json={"url": "https://github.com/example/demo", "branch": "main"},
    )
    assert connect.status_code == 202 and run_once()
    repo = client.get(f"/api/repositories/{connect.json()['id']}").json()
    assert repo["status"] == "ready" and repo["sha"] == "f" * 40 and repo["file_count"] == 1
    assert client.delete("/api/github").json()["github_login"] is None
    with SessionLocal() as db:
        assert not db.scalar(select(GithubAccount.id))

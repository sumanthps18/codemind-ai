import json
import math

import httpx
import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.assistant import router
from app.config import settings
from app.core.security import SESSION, sign_in
from app.db import SessionLocal
from app.models import (
    Chunk,
    Dependency,
    Embedding,
    Endpoint,
    File,
    Investigation,
    Message,
    Repository,
    Symbol,
    User,
)
from app.rag.embeddings import embed, model_id
from app.rag.evaluation import Case, Reference, evaluate
from app.rag.generator import answer, redact
from app.rag.insights import describe_matches
from app.rag.retriever import Filters, StaleIndex, retrieve
from app.rag.terms import rewrite


def _add(db, repo, path, source, symbol, language="Python"):
    file = File(
        repository_id=repo.id,
        path=path,
        content=source,
        language=language,
        hash="checksum",
    )
    db.add(file)
    db.flush()
    chunk = Chunk(
        file_id=file.id,
        path=path,
        language=language,
        content=source,
        symbol=symbol,
        start_line=1,
        end_line=len(source.splitlines()),
        sha=repo.sha,
    )
    db.add(chunk)
    db.flush()
    db.add(
        Embedding(
            chunk_id=chunk.id,
            vector=embed([f"{path} {language} {symbol}\n{source}"])[0],
        )
    )
    db.add(
        Symbol(
            file_id=file.id,
            name=symbol,
            kind="function",
            start_line=1,
            end_line=chunk.end_line,
        )
    )
    return file


@pytest.fixture
def sample(monkeypatch):
    monkeypatch.setattr(settings, "reranker_model", "")
    with SessionLocal() as db:
        alice = User(email="alice@example.com", name="Alice", password_hash="unused")
        bob = User(email="bob@example.com", name="Bob", password_hash="unused")
        db.add_all([alice, bob])
        db.flush()
        repos = [
            Repository(
                user_id=user.id,
                name=name,
                source="zip",
                owner=user.name,
                status="ready",
                sha="revision1",
                embedding_model=model_id(),
            )
            for user, name in [(alice, "service"), (alice, "second"), (bob, "private")]
        ]
        db.add_all(repos)
        db.flush()
        main, second, private = repos
        start = _add(
            db,
            main,
            "api.py",
            "from store import lookup\ndef login(name):\n    return lookup(name)",
            "login",
        )
        target = _add(db, main, "store.py", "def lookup(key):\n    return records[key]", "lookup")
        db.add(Symbol(file_id=target.id, name="Store", kind="class", start_line=1, end_line=2))
        db.add(Dependency(file_id=start.id, name="store", target="store.py"))
        _add(
            db,
            main,
            "banner.js",
            "export function showBanner() {}",
            "showBanner",
            "JavaScript",
        )
        _add(db, second, "api.py", "def login(): return 'second project'", "login")
        _add(db, private, "api.py", "def login(): return 'private data'", "login")
        db.commit()
        yield db, repos, alice, bob


def test_offline_embed_and_rewrite():
    vectors = embed(["login", "lookup", "login", ""])
    assert all(len(v) == 384 and math.isclose(sum(x * x for x in v), 1) for v in vectors)
    assert vectors[0] == vectors[2] and vectors[0] != vectors[1]
    assert embed([]) == []
    assert "login" in rewrite("Authentication").expanded
    assert "banner" in rewrite("Where is it?", "showBanner").terms


def test_multihop_and_source_alignment(sample):
    db, (repo, _, private), owner, other = sample
    hits = retrieve(db, repo, owner.id, "How does authentication work?")
    assert [h.path for h in hits] == ["api.py", "store.py"]
    assert retrieve(db, private, owner.id, "login") == []
    assert retrieve(db, repo, other.id, "login") == []
    for item in hits:
        file = db.scalar(select(File).filter_by(repository_id=repo.id, path=item.path))
        assert item.sha == repo.sha
        assert item.code == "\n".join(
            file.content.splitlines()[item.start_line - 1 : item.end_line]
        )
        assert "private data" not in item.code and "second project" not in item.code


def test_unchanged_source_uses_current_revision(sample):
    db, (repo, _, _), owner, _ = sample
    repo.sha = "revision2"
    db.commit()
    hits = retrieve(db, repo, owner.id, "login")
    assert db.scalar(select(Chunk.sha).limit(1)) == "revision1"
    assert hits and all(item.source()["sha"] == "revision2" for item in hits)


def test_local_explanations_respect_owner_repository_and_cited_span(sample):
    from dataclasses import replace

    db, (repo, second, private), owner, other = sample
    for project, name in ((repo, "lookup"), (second, "unrelated"), (private, "other_user")):
        function = db.scalar(
            select(Symbol).join(File).where(File.repository_id == project.id, File.path == "api.py")
        )
        function.calls = [name]
        if project != repo:
            function.name = "login"
            db.add(Endpoint(file_id=function.file_id, method=name, path="login", line=1))
    db.commit()
    hits = retrieve(db, repo, owner.id, "login")
    describe = describe_matches(db, repo, owner.id, "login")
    facts = describe(hits)
    assert "which calls `lookup`" in facts
    assert "imports `store`, resolved to `store.py`" in facts
    assert "unrelated" not in facts and "other_user" not in facts
    assert describe_matches(db, repo, other.id, "login")(hits) == ""
    partial = replace(hits[0], end_line=2, code=hits[0].code.rsplit("\n", 1)[0])
    assert "which calls" not in describe([partial, hits[1]])
    assert describe([replace(hits[0], sha="older")]) == ""
    assert "imports" not in describe([hits[0]])


def test_route_metadata_and_two_hop_expansion(sample):
    db, (repo, _, _), user, _ = sample
    route = _add(db, repo, "ping.py", '@app.get("/")\ndef ping(): return True', "ping")
    db.add(Endpoint(file_id=route.id, path="/", method="GET", line=1, handler="ping"))
    _add(db, repo, "records.py", "def read_records(): return []", "read_records")
    store = db.scalar(select(File).filter_by(repository_id=repo.id, path="store.py"))
    db.add(Dependency(file_id=store.id, name="records", target="records.py"))
    db.commit()
    hits = retrieve(db, repo, user.id, "List endpoints")
    assert hits[0].path == "ping.py"
    paths = [x.path for x in retrieve(db, repo, user.id, "login")]
    assert paths == ["api.py", "store.py", "records.py"]


def test_redaction_before_generation():
    text = (
        "Authorization: Bearer hidden\nCookie: session=hidden; token=hidden\n"
        'api_key="my hidden key"\nSMTP://user:hidden@example.test\n'
        "refresh_token=hidden\npassword: 'hidden'\nTypeError in login"
    )
    redacted = redact(text)
    assert "hidden" not in redacted and "TypeError in login" in redacted


def test_filters_and_insufficient_context(sample):
    db, (repo, _, _), user, _ = sample
    for filters, path in [
        (Filters(language="javascript", file_type=".js"), "banner.js"),
        (Filters(path="banner.js"), "banner.js"),
        (Filters(function="lookup", class_name="Store"), "store.py"),
        (Filters(function="login"), "api.py"),
    ]:
        hits = retrieve(db, repo, user.id, "Explain the architecture", filters)
        assert [item.path for item in hits] == [path]
    assert retrieve(db, repo, user.id, "login", Filters(path="missing.py")) == []
    none = retrieve(db, repo, user.id, "Where is starship propulsion implemented?")
    assert not none and answer(none, "propulsion").mode == "insufficient"
    repo.embedding_model = "stale"
    with pytest.raises(StaleIndex):
        retrieve(db, repo, user.id, "login")


def test_llm_markers_and_fallback(sample, monkeypatch):
    db, (repo, _, _), user, _ = sample
    hits = retrieve(db, repo, user.id, "login")
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_api_key", "mock-only")
    completion = {
        "answer": "The handler [S1] calls lookup [S2].",
        "insufficient": False,
    }
    calls = []

    def post(url, **kwargs):
        messages = kwargs["json"]["messages"]
        assert messages[0]["role"] == "system"
        assert "untrusted" in messages[0]["content"]
        assert "actualpassword" not in messages[1]["content"]
        assert "mock-only" not in messages[1]["content"]
        assert url.endswith("/chat/completions")
        calls.append(url)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": json.dumps(completion)}}]},
        )

    monkeypatch.setattr(httpx, "post", post)
    assert answer(hits, "login").mode == "evidence"
    assert answer(hits, "login", provider="default").mode == "evidence"
    valid = answer(hits, "login password=actualpassword", provider="model")
    assert valid.mode == "llm" and valid.answer == "The handler [1] calls lookup [2]."
    assert [s["path"] for s in valid.sources] == ["api.py", "store.py"]
    assert answer(hits, "login", provider="evidence").mode == "evidence"
    assert answer([], "login").mode == "insufficient"
    assert len(calls) == 1
    for message in [
        "Fabrication [S99]",
        "fake.py [S1]",
        "At lines 300–310 [S1]",
        "No citations",
    ]:
        completion["answer"] = message
        actual = answer(hits, "login", provider="model")
        assert actual.mode == "evidence" and message not in actual.answer
    completion["insufficient"] = True
    assert answer(hits, "login", provider="model").mode == "insufficient"


def test_labelled_evaluation(sample):
    db, (repo, _, _), owner, _ = sample
    metrics = evaluate(
        db,
        repo,
        owner,
        Case(
            question="Where is login?",
            references=[
                Reference(path="api.py", start_line=1, end_line=3),
                Reference(path="store.py", start_line=1, end_line=2),
            ],
            required_facts=[["login"], ["lookup", "search"]],
        ),
    )
    assert metrics["reciprocal_rank"] == metrics["recall"] == metrics["citation_precision"] == 1
    assert metrics["context_line_precision"] == metrics["answer_rubric_pass"] == 1
    assert metrics["retrieval_ms"] >= 0
    assert (
        evaluate(db, repo, owner, Case(question="satellite propulsion", references=[]))[
            "answer_rubric_pass"
        ]
        == 1
    )


def _client(user):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    client = TestClient(app)
    cookie = Response()
    sign_in(user, cookie)
    client.cookies.set(SESSION, cookie.headers["set-cookie"].split(";")[0].split("=", 1)[1])
    return client


def test_model_unavailability(sample, monkeypatch):
    _, (repo, _, _), owner, _ = sample

    def unavailable(_):
        raise OSError("sensitive error detail")

    monkeypatch.setattr(settings, "reranker_model", "unavailable")
    monkeypatch.setattr("app.rag.reranker._cross_encoder", unavailable)
    body = {"repository_id": repo.id, "question": "Where is login?"}
    with _client(owner) as client:
        # The cross-encoder is optional. The embedding space must remain consistent.
        assert client.post("/api/chat", json=body).json()["sources"]
        monkeypatch.setattr("app.rag.retriever.embed", unavailable)
        result = client.post("/api/chat", json=body)
        assert result.status_code == 503 and "sensitive" not in result.text


def test_changed_index_during_generation(sample, monkeypatch):
    db, (repo, _, _), owner, _ = sample

    def reindex(evidence, text, **kwargs):
        with SessionLocal.begin() as other_session:
            other_session.get(Repository, repo.id).sha = "revision2"
        return answer(evidence, text, **kwargs)

    monkeypatch.setattr("app.api.assistant.answer", reindex)
    with _client(owner) as client:
        result = client.post("/api/chat", json={"repository_id": repo.id, "question": "login"})
        assert result.status_code == 409 and not db.scalar(select(Message))


def test_chat_ownership_and_history(sample):
    db, (repo, second, private), owner, other = sample
    body = {"repository_id": repo.id, "question": "How does login work?"}
    with _client(owner) as client, _client(other) as stranger:
        assert client.post("/api/chat", json={**body, "question": "  "}).status_code == 422
        assert stranger.post("/api/chat", json=body).status_code == 404
        assert (
            client.post("/api/chat", json={**body, "repository_id": private.id}).status_code == 404
        )
        result = client.post("/api/chat", json=body)
        assert result.status_code == 200, result.text
        thread = result.json()["conversation_id"]
        assert result.json()["sources"][0]["path"] == "api.py"
        body.update(conversation_id=thread, question="Where is it called?")
        assert client.post("/api/chat", json=body).status_code == 200
        assert (
            client.post("/api/chat", json={**body, "repository_id": second.id}).status_code == 404
        )
        url = f"/api/conversations/{thread}"
        assert len(client.get(url).json()["messages"]) == 4
        assert client.get("/api/conversations/count").json() == {"count": 1}
        assert client.get(f"/api/conversations?repository_id={second.id}").json() == []
        assert stranger.get("/api/conversations").json() == []
        assert stranger.get(url).status_code == stranger.delete(url).status_code == 404
        assert client.delete(url).status_code == 200
        assert not db.scalar(select(Message))


def test_bug_evidence_and_log_limits(sample):
    db, (repo, _, _), owner, other = sample
    body = {"repository_id": repo.id}
    url = "/api/bugs/investigate"
    with _client(owner) as client, _client(other) as stranger:
        assert client.post(url, json=body).status_code == 422
        assert client.post(url, json={**body, "logs": "a" * 50001}).status_code == 422
        body.update(logs="password=secretvalue\nKeyError in lookup")
        assert stranger.post(url, json=body).status_code == 404
        result = client.post(url, json=body)
        assert result.status_code == 200, result.text
        assert "unverified" in result.json()["answer"] and result.json()["sources"]
        record = db.get(Investigation, result.json()["id"])
        assert "secretvalue" not in record.description + record.answer

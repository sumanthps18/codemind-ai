import pytest
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import Chunk, Endpoint, Repository, Symbol, User
from app.rag import retriever
from app.rag.embeddings import model_id
from app.rag.reranker import Hit
from app.rag.retriever import Filters, retrieve
from tests.test_rag import _add


@pytest.fixture
def index():
    with SessionLocal() as db:
        projects = []
        for email in ("owner@example.org", "stranger@example.org"):
            user = User(name="Developer", email=email, password_hash="unused")
            db.add(user)
            db.flush()
            repo = Repository(
                user_id=user.id,
                owner="owner",
                name="library",
                source="zip",
                status="ready",
                sha="current",
                embedding_model=model_id(),
            )
            db.add(repo)
            db.flush()
            projects.append(repo)
            target = _add(
                db,
                repo,
                "src/pricing.py",
                "class Catalog:\n    def resolve_price(self): return 14"
                if len(projects) == 1
                else "class Catalog:\n    def resolve_price(self): return 99",
                "Catalog",
            )
            db.scalar(select(Symbol).where(Symbol.file_id == target.id)).kind = "class"
            db.add(
                Symbol(
                    file_id=target.id,
                    kind="method",
                    parent="Catalog",
                    name="resolve_price",
                    start_line=2,
                    end_line=2,
                )
            )
        repo = projects[0]
        noise = _add(db, repo, "guide.py", "def explain(): return 'overview'", "explain")
        route = _add(db, repo, "api.py", '@app.get("/ping")\ndef ping(): return True', "ping")
        db.add(Endpoint(file_id=route.id, path="/ping", method="GET", line=1, handler="ping"))
        db.commit()
        yield db, repo, db.scalar(select(Chunk).where(Chunk.file_id == noise.id))


@pytest.mark.parametrize(
    "question",
    [
        "What's in `src/pricing.py`?",
        "Where does resolve_price() live?",
        "Where is Catalog.resolve_price defined?",
    ],
)
def test_explicit_targets_survive_candidate_cutoff_and_neural_reranking(
    index, monkeypatch, question
):
    db, repo, noise = index
    # Simulate a vector/keyword cutoff which only retrieved a misleading candidate.
    monkeypatch.setattr(retriever, "_candidates", lambda *args: [Hit(noise, 99, True)])
    monkeypatch.setattr(settings, "reranker_model", "test")

    class Encoder:
        def predict(self, pairs, **kwargs):
            return [int("guide.py" in content) for _, content in pairs]

    monkeypatch.setattr("app.rag.reranker._cross_encoder", Encoder)
    result = retrieve(db, repo, repo.user_id, question)
    assert result[0].path == "src/pricing.py"
    assert "return 14" in result[0].code
    assert all("return 99" not in source.code for source in result)


def test_target_lookup_applies_all_filters_and_owner_checks(index, monkeypatch):
    db, repo, _ = index
    monkeypatch.setattr(retriever, "_candidates", lambda *args: [])
    question = "Where is resolve_price in src/pricing.py?"
    selected = Filters(function="resolve_price", class_name="Catalog", language="python")
    assert retrieve(db, repo, repo.user_id, question, selected)[0].path == "src/pricing.py"
    for filters in [
        Filters(language="JavaScript"),
        Filters(path="api.py"),
        Filters(file_type="tsx"),
        Filters(class_name="Other"),
        Filters(function="ping"),
    ]:
        assert not retrieve(db, repo, repo.user_id, question, filters)
    assert not retrieve(db, repo, repo.user_id + 1, question)


def test_named_api_question_needs_more_than_an_unrelated_route(index):
    db, repo, _ = index
    assert not retrieve(db, repo, repo.user_id, "Where is the invoicing API endpoint?")
    assert retrieve(db, repo, repo.user_id, "Where is the ping API endpoint?")[0].path == "api.py"
    assert retrieve(db, repo, repo.user_id, "Where are the API routes defined?")[0].path == "api.py"

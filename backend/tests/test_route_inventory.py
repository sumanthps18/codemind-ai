import pytest

from app.db import SessionLocal
from app.models import Endpoint, File, Repository, User
from app.rag.retriever import Filters
from app.rag.routes import route_inventory


def _repo(db, name):
    owner = User(name=name, email=f"{name}@example.org", password_hash="unused")
    db.add(owner)
    db.flush()
    repo = Repository(
        user_id=owner.id, name=name, owner=name, source="zip", status="ready", sha="active"
    )
    db.add(repo)
    db.flush()
    return repo


def _file(db, repo, path, language, content):
    file = File(repository_id=repo.id, path=path, language=language, content=content, hash="test")
    db.add(file)
    db.flush()
    return file.id


@pytest.fixture
def sample():
    with SessionLocal() as db:
        repo = _repo(db, "alice")
        py = _file(db, repo, "api.py", "Python", '# header\n@app.get("/ping")\ndef ping(): pass')
        js = _file(db, repo, "app.js", "JavaScript", 'router.post("/items", create)')
        other = _file(db, _repo(db, "bob"), "api.py", "Python", '@app.get("/private")')
        db.add_all(
            [
                Endpoint(file_id=js, method="POST", path="/items", handler="create", line=1),
                Endpoint(file_id=py, method="GET", path="/ping", handler="ping", line=2),
                Endpoint(file_id=other, method="GET", path="/private", handler="secret", line=1),
            ]
        )
        db.flush()
        yield db, repo


def test_inventory_cites_only_the_active_repository_in_file_order(sample):
    db, repo = sample
    result = route_inventory(db, repo, repo.user_id, "Find all API endpoints")
    assert result.mode == "evidence"
    assert "2 of 2" in result.answer
    assert "GET /ping" in result.answer and "POST /items" in result.answer
    assert "/private" not in result.answer
    assert (
        result.answer.index("[1]") < result.answer.index("POST /items") < result.answer.index("[2]")
    )
    assert result.sources[0] == {
        "path": "api.py",
        "language": "Python",
        "symbol": "ping",
        "sha": "active",
        "start_line": 2,
        "end_line": 2,
        "snippet": '@app.get("/ping")',
    }
    assert result.sources[1]["path"] == "app.js"


def test_inventory_verifies_persisted_owner_status_and_revision(sample):
    db, repo = sample
    assert route_inventory(db, repo, repo.user_id + 1, "List routes") is None
    stale = Repository(id=repo.id, user_id=repo.user_id, status="ready", sha=repo.sha)
    for change in ({"user_id": repo.user_id + 1}, {"status": "indexing"}, {"sha": "new"}):
        with db.begin_nested() as tx:
            for key, value in change.items():
                setattr(repo, key, value)
            db.flush()
            result = route_inventory(db, stale, stale.user_id, "List routes")
            assert result.mode == "insufficient" and not result.sources
            assert "/ping" not in result.answer
            tx.rollback()


@pytest.mark.parametrize(
    "filters",
    [Filters(path="app.js"), Filters(language="JAVASCRIPT"), Filters(file_type=".JS")],
)
def test_file_filters(sample, filters):
    db, repo = sample
    result = route_inventory(db, repo, repo.user_id, "What are the API routes?", filters)
    assert "1 of 1" in result.answer
    assert [source["path"] for source in result.sources] == ["app.js"]


def test_empty_scope_does_not_rule_out_unsupported_routes(sample):
    db, repo = sample
    filters = Filters(language="Python", file_type="js")
    result = route_inventory(db, repo, repo.user_id, "Show all endpoints in this repo.", filters)
    assert not result.sources
    assert "No indexed routes" in result.answer and "unsupported" in result.answer


@pytest.mark.parametrize(
    ("question", "filters"),
    [
        ("List all endpoints that require login", None),
        ("Show GET endpoints", None),
        ("Find the /users API endpoint", None),
        ("How are API routes registered?", None),
        ("List all API endpoints", Filters(function="ping")),
        ("List all routes", Filters(class_name="Api")),
    ],
)
def test_specific_questions_fall_through(sample, question, filters):
    db, repo = sample
    assert route_inventory(db, repo, repo.user_id, question, filters) is None


def test_bounded_inventory_reports_omitted_count(sample):
    db, repo = sample
    lines = [f'@app.get("/item/{i}")' for i in range(54)]
    file = _file(db, repo, "many.py", "Python", "\n".join(lines))
    db.add_all(
        Endpoint(file_id=file, method="GET", path=f"/item/{i}", line=i + 1) for i in range(54)
    )
    result = route_inventory(db, repo, repo.user_id, "List endpoints", Filters(path="many.py"))
    assert len(result.sources) == 50
    assert "50 of 54" in result.answer and "4 omitted" in result.answer
    assert result.sources[-1]["snippet"] == lines[49]


def test_unknown_method_and_untrusted_source(sample):
    db, repo = sample
    path = "/odd\x60/path?token=example"
    file = _file(db, repo, "odd.py", "Python", f'@app.route("{path}")')
    db.add(Endpoint(file_id=file, method="ROUTE", path=path, line=1))
    result = route_inventory(db, repo, repo.user_id, "List routes", Filters(path="odd.py"))
    assert "method unspecified" in result.answer
    assert "GET" not in result.answer and "\x60\x60" in result.answer
    assert "example" not in result.answer and "example" not in result.sources[0]["snippet"]

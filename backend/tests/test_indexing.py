from datetime import timedelta
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import httpx
import pytest
from sqlalchemy import func, select

from app.config import settings
from app.db import SessionLocal
from app.models import (
    Chunk,
    Dependency,
    Embedding,
    Endpoint,
    File,
    Job,
    Repository,
    Symbol,
    User,
    Version,
    utcnow,
)
from app.rag.chunker import chunk
from app.rag.parser import parse
from app.repository import github
from app.repository.zip_handler import ArchiveError, read_sources, validate_archive
from app.workers import indexing


def bundle(files):
    data = BytesIO()
    with ZipFile(data, mode="w", compression=ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


@pytest.mark.parametrize(
    "path",
    ["../x", "src/../../x", "/absolute", "C:/dev/x", r"folder\..\x", "a//b", "./foo"],
)
def test_zip_paths(path):
    # Python's writer normalizes backslashes on Windows, so inject raw ZIP names.
    data = bundle({path: "text"}).replace(path.replace("\\", "/").encode(), path.encode())
    with pytest.raises(ArchiveError):
        validate_archive(data)


def test_windows_archive_names():
    data = bundle({"src/example.py": "code"}).replace(b"src/example.py", rb"src\example.py")
    files, _ = read_sources(data, [])
    assert set(files) == {"src/example.py"}


def test_zip_limits_and_filters(monkeypatch):
    target = ZipInfo("alias")
    target.external_attr = 0o120777 << 16
    with pytest.raises(ArchiveError):
        validate_archive(bundle({target: "other.py"}))
    with pytest.raises(ArchiveError):
        validate_archive(b"not a zip")
    monkeypatch.setattr(settings, "max_expanded_mb", 1)
    with pytest.raises(ArchiveError):
        validate_archive(bundle({"a.py": "x" * 1_200_000}))
    data = bundle(
        {
            ".env": "skip",
            "src/file.py": "print('ok')",
            "b.js": b"\x00\x01",
            "private_docs/a.md": "skip",
            "src/node_modules/x.js": "skip",
            "credentials.json": "skip",
            "test/test.js": "skip",
            "gen/foo.c": "skip",
            "bundle.min.js": "skip",
        }
    )
    monkeypatch.setattr(settings, "exclude_patterns", ["gen/*"])
    files, skipped = read_sources(data, ["test"])
    assert set(files) == {"src/file.py"} and skipped == 8


def test_github_guards_and_preview(monkeypatch):
    for url in (
        "https://github.com@evil.org/a/b",
        "https://github.com.evil.org/a/b",
        "https://github.com/a/..",
        "http://github.com/a/b",
        "https://github.com/a/b?redirect",
    ):
        with pytest.raises(github.GitHubError):
            github.parse_url(url)
    url = "https://github.com/user/app.git"
    calls = []

    def get(endpoint, headers, **kwargs):
        assert endpoint.startswith("https://api.github.com/repos/user/app")
        assert headers["Authorization"] == "Bearer test"
        calls.append(endpoint)
        if "/branches?" in endpoint:
            return httpx.Response(200, json=[{"name": "release/v1"}])
        if "/branches/" in endpoint:
            return httpx.Response(200, json={"commit": {"sha": "a" * 40}})
        if "/zipball/" in endpoint:
            return httpx.Response(302, headers={"Location": "https://other.example/path"})
        return httpx.Response(
            200,
            json={
                "owner": {"login": "user"},
                "name": "app",
                "default_branch": "main",
                "private": True,
            },
        )

    monkeypatch.setattr(github.httpx, "get", get)
    meta = github.preview(url, "test")
    assert meta["branches"] == ["main", "release/v1"] and meta["private"]
    sha = github.head(url, "release/v1", "test")
    assert sha == "a" * 40 and calls[-1].endswith("release%2Fv1")
    with pytest.raises(github.GitHubError):
        github.download(url, sha, "test")


def test_js_and_ts():
    code = """import { load } from './db'
const signIn = async (req: Request) => load(req)
router.post("/login", signIn)
class Manager { check() { return signIn() } }
"""
    tree = parse("routes.ts", "TypeScript", code)
    assert tree.imports == {"./db"}
    assert tree.endpoints[0].handler == "signIn"
    assert {s.name: s.calls for s in tree.symbols} == {
        "signIn": ["load"],
        "Manager": [],
        "check": ["signIn"],
    }
    assert tree.symbols[-1].parent == "Manager"
    jsx = parse("ui.tsx", "TypeScript", "export const Home = () => <p>Hello</p>")
    assert jsx.symbols[0].name == "Home" and not jsx.syntax_errors


def test_route_candidates_and_trailing_comments():
    js = """api.post('/orders', payload)
    app.get('/items', {headers})
    router.get('/events', (req, res) => res.send('ok'))"""
    routes = parse("index.js", "JavaScript", js).endpoints
    assert [r.path for r in routes] == ["/events"]
    py = """def first():
    return 42  # trailing
# second
@router.get(path='/second')
def second():
    return first()
"""
    parsed = parse("main.py", "Python", py)
    first, second = chunk(py, parsed)
    assert first.end_line == 2 and second.start_line == 3
    assert parsed.endpoints[0].handler == "second"


def test_chunks_cover_every_line_and_keep_context():
    code = "class Store:\n    def get(self):\n" + "".join(f"        x = {i}\n" for i in range(110))
    code += "\n# Runs the server\ndef start():\n    return Store()\n"
    parsed = parse("main.py", "Python", code)
    ranges = list(chunk(code, parsed))
    assert ranges[1].symbol == "Store.get" and ranges[2].symbol == "Store.get"
    assert ranges[-1].symbol == "start" and ranges[-1].content.startswith("# Runs the server")
    covered = set()
    for item in ranges:
        assert item.content == "\n".join(code.splitlines()[item.start_line - 1 : item.end_line])
        covered.update(range(item.start_line, item.end_line + 1))
    assert all(i in covered for i, text in enumerate(code.splitlines(), 1) if text.strip())


def queue(files, repository_id=None):
    with SessionLocal.begin() as db:
        if repository_id:
            repo = db.get(Repository, repository_id)
        else:
            owner = User(name="Tester", email="test@example.org", password_hash="test")
            db.add(owner)
            db.flush()
            repo = Repository(user_id=owner.id, name="example", owner="Tester", source="zip")
            db.add(repo)
        repo.archive = bundle(files)
        repo.status = "queued"
        db.flush()
        db.add(Job(repository_id=repo.id))
        return repo.id


def count(db, table):
    return db.scalar(select(func.count()).select_from(table))


def test_index_then_modify_add_delete_and_skip(monkeypatch):
    files = {
        "main.py": "from fastapi import FastAPI\nfrom auth import verify\n@app.post('/login')\ndef login():\n    return verify()\n",
        "auth.py": "def verify():\n    return True\n",
        "unused.py": "def nothing():\n    pass\n",
        "db.py": "class Account(Base):\n    id = Column(Integer)\n    owner = relationship('User')\n",
    }
    repo_id = queue(files)
    assert indexing.run_once()
    assert not indexing.run_once()
    with SessionLocal() as db:
        repo = db.get(Repository, repo_id)
        assert repo.status == "ready"
        assert repo.frameworks == ["FastAPI"] and repo.language == "Python"
        assert repo.overview["models"][0]["relationships"] == ["User"]
        assert db.scalar(select(Endpoint)).path == "/login"
        assert db.scalar(select(Symbol).where(Symbol.name == "login")).calls == ["verify"]
        assert db.scalar(select(Dependency).where(Dependency.name == "auth")).target == "auth.py"
        assert count(db, Embedding) == count(db, Chunk) > 0
        original_id = db.scalar(select(File.id).where(File.path == "main.py"))

    parsed = []
    monkeypatch.setattr(
        indexing.parser, "parse", lambda *args: parsed.append(args[0]) or parse(*args)
    )
    files["auth.py"] = "def verify():\n    return False\n"
    files["utils.py"] = "def helper():\n    return 2\n"
    del files["unused.py"]
    queue(files, repo_id)
    assert indexing.run_once()
    assert parsed == ["auth.py", "utils.py"]
    with SessionLocal() as db:
        stats = db.get(Repository, repo_id).overview["stats"]
        assert stats == {
            "added": 1,
            "deleted": 1,
            "modified": 1,
            "unchanged": 2,
            "skipped": 0,
        }
        assert db.scalar(select(File.id).where(File.path == "main.py")) == original_id
        assert not db.scalar(select(Symbol).where(Symbol.name == "nothing"))
        assert count(db, Version) == 2
    del files["auth.py"]
    queue(files, repo_id)
    assert indexing.run_once()
    with SessionLocal() as db:
        assert db.scalar(select(Dependency).where(Dependency.name == "auth")).target is None
    assert parsed == ["auth.py", "utils.py"]


def test_stale_claim_and_failed_reindex_keep_prior_snapshot(monkeypatch):
    repo_id = queue({"ok.py": "first = 1"})
    original = indexing._claim()
    assert not indexing._claim()
    with SessionLocal.begin() as db:
        db.get(Job, original.job_id).updated_at = utcnow() - timedelta(hours=1)
    assert indexing.run_once()
    with pytest.raises(indexing.Superseded):
        original.heartbeat(75)
    queue({"ok.py": "next_version = 2"}, repo_id)

    def fail(_):
        raise ValueError("this must not appear in the job")

    monkeypatch.setattr(indexing.embeddings, "embed", fail)
    assert indexing.run_once()
    with SessionLocal() as db:
        job = db.scalar(select(Job).order_by(Job.id.desc()))
        assert job.status == "failed" and "must not" not in job.error
        assert db.scalar(select(File.content)) == "first = 1"
        assert count(db, Version) == 1

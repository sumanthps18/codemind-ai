"""Question intent and local responses when the same passages match several questions."""

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import File, Repository, Symbol, User
from app.rag.generator import answer
from app.rag.insights import describe_matches
from app.rag.retriever import Evidence, Filters
from app.rag.terms import is_follow_up, rewrite
from app.repository.analyzer import summarize
from app.repository.zip_handler import Source


@pytest.fixture
def index():
    code = "export function main() { return render() }"
    files = [
        Source("src/main.ts", "TypeScript", code, "main"),
        Source("docs/notes.md", "Markdown", "# Usage", "notes"),
        Source("package.json", "JSON", '{"dependencies":{"react":"*"}}', "pkg"),
    ]
    _, frameworks, overview = summarize({s.path: s for s in files}, {}, [], {}, set())
    with SessionLocal() as db:
        owner = User(name="Dev", email="dev@example.org", password_hash="unused")
        db.add(owner)
        db.flush()
        repo = Repository(
            name="demo",
            owner=owner.name,
            user_id=owner.id,
            status="ready",
            source="zip",
            sha="revision",
            frameworks=frameworks,
            overview=overview,
        )
        db.add(repo)
        db.flush()
        file = File(
            repository_id=repo.id,
            path="src/main.ts",
            language="TypeScript",
            content=code,
            hash="main",
        )
        db.add(file)
        db.flush()
        db.add(
            Symbol(
                file_id=file.id,
                name="main",
                kind="function",
                start_line=1,
                end_line=1,
                calls=["render"],
            )
        )
        db.flush()
        yield db, repo, [Evidence(file.path, file.language, "main", repo.sha, 1, 1, code)]


def test_same_sources_and_failed_provider_return_question_specific_facts(index, monkeypatch):
    db, repo, passages = index
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_api_key", "mock-only")

    def rejected(url, **kwargs):
        return httpx.Response(401, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", rejected)

    def ask(question, previous=None):
        return answer(
            passages,
            question,
            provider="model",
            previous=previous,
            describe=describe_matches(db, repo, repo.user_id, question, previous=previous),
        )

    question = "What tech stack is used in this project?"
    stack = ask(question)
    folders = ask("Explain the folder structure of this project.", question)
    assert stack.mode == folders.mode == "evidence"
    assert "401" in stack.answer and "401" in folders.answer
    assert stack.sources == folders.sources and stack.answer != folders.answer
    assert "React" in stack.answer and "TypeScript (1)" in stack.answer
    assert "JSON (1)" not in stack.answer and "Top-level directories" not in stack.answer
    assert "Top-level directories include `docs`, `src`" in folders.answer
    assert "React" not in folders.answer
    entry = ask("Where are the main entry points?")
    assert "Possible entry points include `src/main.ts`" in entry.answer
    assert "Top-level directories" not in entry.answer and "React" not in entry.answer
    architecture = ask("Explain the architecture of this repository")
    assert "The index covers 3 files" in architecture.answer
    assert "which calls `render` [1]" in architecture.answer


def test_narrow_queries_never_inherit_whole_project_metadata(index):
    db, repo, passages = index
    for question, filters, previous in (
        ("What calls main in this project?", None, "Explain the architecture"),
        ("What is the tech stack?", Filters(path="src/main.ts"), None),
        ("What are its dependencies?", None, "Where is the main function?"),
    ):
        summary = describe_matches(db, repo, repo.user_id, question, filters, previous)(passages)
        assert "which calls `render` [1]" in summary
        assert "React" not in summary and "The index covers" not in summary


@pytest.mark.parametrize(
    ("question", "focus"),
    [
        ("How does this project work?", "overview"),
        ("Explain the project architecture.", "overview"),
        ("Which frameworks are used in this repo?", "stack"),
        ("How is the codebase organized?", "folders"),
        ("List entry points for this application", "entry"),
        ("What handles payments in this project?", None),
        ("Explain the authentication architecture", None),
        ("Describe the database schema in this repository", None),
        ("What calls src/main.ts?", None),
        ("What is the imported helper in this file?", None),
        ("How is toggleTheme implemented in this app?", None),
    ],
)
def test_new_topics_do_not_inherit_previous_question(question, focus):
    previous = "What is calculateTax?"
    query = rewrite(question, previous)
    assert query.focus == focus
    assert query.overview is (focus is not None)
    assert previous not in query.text
    assert not is_follow_up(question)


def test_short_follow_up_still_resolves_subject():
    query = rewrite("Where is it called?", "Explain calculateTax")
    assert "calculatetax" in query.terms and not query.overview

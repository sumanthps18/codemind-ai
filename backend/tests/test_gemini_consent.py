"""Integration checks for per-service consent. No provider receives any requests."""

import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import User
from tests.test_api import upload

ME = "/api/auth/me"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "llm_api_key", secrets.token_urlsafe())
    monkeypatch.setattr(settings, "gemini_api_key", secrets.token_urlsafe())
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("Unexpected provider request"))
    with TestClient(app, base_url="https://testserver") as http:
        credentials = {
            "name": "Dev",
            "email": "dev@example.org",
            "password": secrets.token_urlsafe(),
        }
        result = http.post("/api/auth/register", json=credentials)
        assert result.status_code == 201
        profile = result.json()
        assert profile["provider"] == "evidence"
        assert profile["llm_provider"] == "gemini" and profile["llm_model"] == settings.gemini_model
        assert (
            settings.gemini_api_key not in result.text and settings.llm_api_key not in result.text
        )
        yield http


def test_user_must_opt_in_again_when_provider_changes(client, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    saved = client.patch(ME, json={"provider": "model"})
    assert saved.json()["provider"] == "model" and saved.json()["llm_provider"] == "openai"
    repo_id, _ = upload(client)
    question = {"repository_id": repo_id, "question": "Where is login?"}

    monkeypatch.setattr(settings, "llm_provider", "gemini")
    assert client.get(ME).json()["provider"] == "evidence"
    stale = client.patch(ME, json={"name": "Stale", "provider": "model"})
    assert stale.status_code == 409
    assert settings.gemini_api_key not in stale.text and settings.llm_api_key not in stale.text
    assert client.get(ME).json()["name"] == "Dev"
    assert client.post("/api/chat", json=question).json()["mode"] == "evidence"
    bug = {"repository_id": repo_id, "error": "TypeError in login"}
    assert client.post("/api/bugs/investigate", json=bug).json()["mode"] == "evidence"

    opted_in = client.patch(ME, json={"provider": "gemini"})
    assert opted_in.json()["provider"] == "gemini"
    assert (
        settings.gemini_api_key not in opted_in.text and settings.llm_api_key not in opted_in.text
    )
    assert client.get(ME).json()["provider"] == "gemini"
    monkeypatch.setattr(settings, "llm_provider", "openai")
    assert client.get(ME).json()["provider"] == "evidence"
    assert client.patch(ME, json={"provider": "gemini"}).status_code == 409
    assert client.post("/api/chat", json=question).json()["mode"] == "evidence"


def test_paused_gemini_can_be_revoked_without_an_active_key(client, monkeypatch):
    assert client.patch(ME, json={"provider": "gemini"}).is_success
    key = settings.gemini_api_key
    monkeypatch.setattr(settings, "gemini_api_key", "")
    paused = client.get(ME).json()
    assert paused["llm_provider"] is None and paused["llm_model"] is None
    assert paused["provider"] == "gemini"
    assert client.patch(ME, json={"provider": "evidence"}).json()["provider"] == "evidence"
    assert client.patch(ME, json={"provider": "gemini"}).status_code == 409
    assert client.patch(ME, json={"provider": "model"}).status_code == 409
    monkeypatch.setattr(settings, "gemini_api_key", key)
    assert client.get(ME).json()["provider"] == "evidence"


def test_legacy_default_never_enables_gemini(client):
    user_id = client.get(ME).json()["id"]
    with SessionLocal.begin() as db:
        db.get(User, user_id).provider = "default"
    assert client.get(ME).json()["provider"] == "evidence"
    assert client.patch(ME, json={"provider": "gemini"}).json()["provider"] == "gemini"
    assert client.patch(ME, json={"provider": "default"}).json()["provider"] == "evidence"

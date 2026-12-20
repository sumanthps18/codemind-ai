"""Gateway compatibility, fallback categories and prompt isolation."""

import json
import secrets

import httpx
import pytest

from app.config import settings
from app.rag.generator import answer
from app.rag.provider import GATEWAY
from app.rag.retriever import Evidence


@pytest.fixture()
def configured(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_base_url", GATEWAY)
    monkeypatch.setattr(settings, "llm_model", "openai/gpt-4.1-mini")
    monkeypatch.setattr(settings, "llm_api_key", secrets.token_urlsafe())
    return [Evidence("app.py", "Python", "login", "sha", 1, 1, "def login(): return verify()")]


@pytest.mark.parametrize(
    "status,category",
    [
        (400, "request"),
        (401, "authentication"),
        (402, "credits"),
        (403, "access"),
        (404, "endpoint"),
        (413, "size"),
        (422, "request"),
        (429, "rate_limit"),
        (503, "upstream"),
    ],
)
def test_status_diagnostics_exclude_secrets(configured, monkeypatch, caplog, status, category):
    private = secrets.token_urlsafe()

    def reject(url, **kwargs):
        return httpx.Response(
            status,
            request=httpx.Request("POST", url + "?test=" + private, headers=kwargs["headers"]),
            json={"error": {"message": private, "test": settings.llm_api_key}},
        )

    monkeypatch.setattr(httpx, "post", reject)
    result = answer(configured, private, provider="model")
    assert result.mode == "evidence" and result.sources[0]["path"] == "app.py"
    assert (
        f"HTTP {status}" in result.answer and f"category={category} status={status}" in caplog.text
    )
    for secret in (private, settings.llm_api_key, GATEWAY):
        assert secret not in result.answer + caplog.text
    assert configured[0].code not in caplog.text


def _reply(url, raw):
    return httpx.Response(
        200, request=httpx.Request("POST", url), json={"choices": [{"message": {"content": raw}}]}
    )


@pytest.mark.parametrize(
    "base", [GATEWAY, GATEWAY + "/", GATEWAY + "/chat/completions", "https://ai-gateway.vercel.sh"]
)
def test_only_targeted_context_is_shared(configured, monkeypatch, base):
    prompts = []
    monkeypatch.setattr(settings, "llm_base_url", base)

    def complete(url, **kwargs):
        assert url == GATEWAY + "/chat/completions"
        payload = kwargs["json"]
        assert payload["max_tokens"] == 1800 and "max_completion_tokens" not in payload
        assert payload["response_format"] == {"type": "json_object"}
        prompts.append(json.loads(payload["messages"][1]["content"]))
        return _reply(url, json.dumps({"answer": "Calls verify [S1].", "insufficient": False}))

    monkeypatch.setattr(httpx, "post", complete)
    first = "How does login work?"
    follow = "Where is it called?"
    for question in (first, follow):
        result = answer(configured, question, previous="unrelated", provider="model")
        assert result.mode == "llm" and result.answer == "Calls verify [1]."
    assert [p["question"] for p in prompts] == [first, follow]
    assert [p["previous_question"] for p in prompts] == ["", "unrelated"]


@pytest.mark.parametrize("kind", ["timeout", "format", "citation"])
def test_safe_non_http_errors(configured, monkeypatch, caplog, kind):
    def complete(url, **kwargs):
        if kind == "timeout":
            raise httpx.ReadTimeout(settings.llm_api_key)
        if kind == "format":
            return _reply(url, settings.llm_api_key)
        return _reply(url, json.dumps({"answer": "Source [S80]", "insufficient": False}))

    monkeypatch.setattr(httpx, "post", complete)
    result = answer(configured, "where is login?", provider="model")
    assert result.mode == "evidence" and f"category={kind}" in caplog.text
    assert settings.llm_api_key not in result.answer + caplog.text


def test_mismatched_credentials_stay_on_server(configured, monkeypatch, caplog):
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: pytest.fail("must not contact a provider"))
    monkeypatch.setattr(settings, "llm_api_key", "AIza" + secrets.token_urlsafe())
    result = answer(configured, "describe login", provider="model")
    assert result.mode == "evidence" and "category=configuration" in caplog.text
    assert settings.llm_api_key not in result.answer + caplog.text


@pytest.mark.parametrize(
    "detail",
    [
        {"error": {"type": "customer_verification_required"}},
        {"error": {"code": "customer_verification_required"}},
        {"error": "customer_verification_required"},
        {"code": "customer_verification_required"},
        {
            "error": {
                "message": "To use free AI Gateway credit, add a credit card in the Vercel dashboard"
            }
        },
    ],
)
def test_verification_403_is_actionable_and_private(configured, monkeypatch, caplog, detail):
    def reject(url, **kwargs):
        return httpx.Response(
            403,
            request=httpx.Request("POST", url),
            json={**detail, "private": settings.llm_api_key},
        )

    monkeypatch.setattr(httpx, "post", reject)
    result = answer(configured, "login", provider="model")
    assert "verify a payment method" in result.answer and result.mode == "evidence"
    assert "category=verification status=403" in caplog.text
    assert settings.llm_api_key not in result.answer + caplog.text
    monkeypatch.setattr(settings, "llm_base_url", "https://example.org/v1")
    other = answer(configured, "login", provider="model")
    assert "verify a payment method" not in other.answer


def test_missing_evidence_and_abstention_are_distinct(configured, monkeypatch):
    def abstain(url, **kwargs):
        return _reply(url, json.dumps({"answer": "", "insufficient": True}))

    monkeypatch.setattr(httpx, "post", abstain)
    missing = answer([], "login", provider="model")
    declined = answer(configured, "login", provider="model")
    assert missing.mode == declined.mode == "insufficient"
    assert "No indexed passages" in missing.answer
    assert "model couldn't support" in declined.answer

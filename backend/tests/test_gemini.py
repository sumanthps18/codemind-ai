import json

import httpx
import pytest

from app.config import settings
from app.rag import gemini
from app.rag.generator import answer
from app.rag.retriever import Evidence

SOURCES = [
    Evidence("api.py", "python", "profile", "abc", 1, 2, "def profile():\n    return lookup()"),
    Evidence("users.py", "python", "lookup", "abc", 3, 4, "def lookup():\n    return db.find()"),
]
URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
)


@pytest.fixture
def direct(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", "synthetic-google-only")
    monkeypatch.setattr(settings, "llm_api_key", "synthetic-other-service")
    monkeypatch.setattr(settings, "llm_base_url", "https://ai-gateway.vercel.sh/v1")
    monkeypatch.setattr(settings, "llm_model", "openai/gpt-4.1-mini")
    calls = []

    def respond(payload, status=200):
        def post(url, **kwargs):
            assert url == URL
            assert kwargs["headers"] == {"x-goog-api-key": "synthetic-google-only"}
            assert kwargs["follow_redirects"] is False
            calls.append(kwargs["json"])
            if isinstance(payload, Exception):
                raise payload
            return httpx.Response(status, json=payload, request=httpx.Request("POST", url))

        monkeypatch.setattr(httpx, "post", post)
        return calls

    return respond


def completion(text, reason="STOP"):
    parts = [{"text": "private reasoning", "thought": True}, {"text": text}]
    return {"candidates": [{"finishReason": reason, "content": {"parts": parts}}]}


def generated(*paragraphs):
    return completion(
        json.dumps(
            {
                "insufficient": False,
                "paragraphs": [{"text": text, "sources": sources} for text, sources in paragraphs],
            }
        )
    )


@pytest.mark.parametrize("bug", [True, False])
def test_direct_transport_and_citations(direct, bug):
    calls = direct(generated(("Uses find.", ["S2"])))
    extra = Evidence(
        "settings.py", "python", None, "abc", 1, 1, "key = 'AQ.syntheticsynthetictest'"
    )
    result = answer(
        [*SOURCES, extra],
        "Explain lookup. password=private-value",
        previous="unrelated history",
        bug=bug,
        provider="gemini",
    )
    assert result.mode == "llm"
    assert result.answer == "Uses find. [1]"
    assert result.sources == [SOURCES[1].source()]
    (body,) = calls
    assert ("bug report" in body["systemInstruction"]["parts"][0]["text"]) == bug
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    schema = config["responseJsonSchema"]
    assert schema["required"] == ["insufficient", "paragraphs"]
    ids = schema["properties"]["paragraphs"]["items"]["properties"]["sources"]
    assert ids["minItems"] == 1 and ids["items"]["enum"] == ["S1", "S2", "S3"]
    prompt = json.loads(body["contents"][0]["parts"][0]["text"])
    assert prompt["previous_question"] == ""
    assert "[redacted]" in prompt["question"]
    assert "[redacted]" in prompt["excerpts"][2]["code"]
    for value in ("private-value", "synthetic", "unrelated history"):
        assert value not in json.dumps(body)


def test_multiple_paragraphs_with_validated_filenames(direct):
    direct(
        generated(
            ("Lookup uses find in users.py.", ["S2", "S2"]), ("Profile calls lookup.", ["S1", "S2"])
        )
    )
    result = answer(SOURCES, "Describe the workflow.", provider="gemini")
    assert result.mode == "llm"
    assert result.answer == "Lookup uses find in users.py. [1]\n\nProfile calls lookup. [2] [1]"
    assert result.sources == [SOURCES[1].source(), SOURCES[0].source()]


def test_framework_name_with_package_evidence_is_not_a_filename(direct):
    manifest = Evidence("package.json", "json", None, "abc", 1, 1, '{"dependencies":{"next":"1"}}')
    direct(generated(("This project uses Next.js.", ["S1"])))
    assert answer([manifest], "What stack?", provider="gemini").mode == "llm"
    assert answer(SOURCES, "What stack?", provider="gemini").mode == "evidence"
    direct(generated(("See lib/Next.js", ["S1"])))
    assert answer([manifest], "What stack?", provider="gemini").mode == "evidence"


def test_only_opted_in_users_with_retrieved_code(direct, monkeypatch):
    calls = direct({})
    for pref in ("default", "evidence", "model"):
        assert answer(SOURCES, "lookup", provider=pref).mode == "evidence"
    assert answer([], "lookup", provider="gemini").mode == "insufficient"
    for key in ("", "vck_fake", "sk-fake", "bad key"):
        monkeypatch.setattr(settings, "gemini_api_key", key)
        assert answer(SOURCES, "lookup", provider="gemini").mode == "evidence"
    assert not calls


@pytest.mark.parametrize(
    "status,reason,category",
    [
        (400, "API_KEY_INVALID", "authentication"),
        (401, "", "authentication"),
        (403, "FREE_TIER_VERIFICATION_REQUIRED", "verification"),
        (403, "customer_verification_required", "access"),
        (429, "", "rate_limit"),
        (500, "", "upstream"),
    ],
)
def test_safe_upstream_error(direct, caplog, status, reason, category):
    calls = direct(
        {"error": {"message": "sensitive-detail", "details": [{"reason": reason}]}}, status
    )
    result = answer(SOURCES, "lookup", provider="gemini")
    assert result.mode == "evidence"
    assert f"HTTP {status}" in result.answer
    assert f"category={category} status={status}" in caplog.text
    assert len(calls) == 1
    for text in ("sensitive-detail", "synthetic-google-only", "Vercel"):
        assert text not in result.answer + caplog.text


@pytest.mark.parametrize(
    "payload,category",
    [
        (generated(("See this.", ["S9"])), "citation"),
        (generated(("No citation.", [])), "citation"),
        (generated(("Unsupported [S1]", ["S2"])), "citation"),
        (generated(("Look at api.py", ["S2"])), "citation"),
        (generated(("See fake/api.py", ["S1"])), "citation"),
        (generated(("See api.py:999", ["S1"])), "citation"),
        (generated(("See lines 1000-1050", ["S1"])), "citation"),
        (generated(("Look at https://example.org", ["S1"])), "citation"),
        (generated(("Supported.", ["S1"]), ("No source.", [])), "citation"),
        (generated(), "citation"),
        (completion("malformed"), "format"),
        (completion("incomplete", "MAX_TOKENS"), "response"),
        (completion("withheld", "SAFETY"), "blocked"),
        ({"promptFeedback": {"blockReason": "SAFETY"}}, "blocked"),
        ({"candidates": []}, "format"),
        (httpx.ReadTimeout("sensitive-detail"), "timeout"),
    ],
)
def test_invalid_completion_falls_back_once(direct, caplog, payload, category):
    calls = direct(payload)
    result = answer(SOURCES, "lookup", provider="gemini")
    assert result.mode == "evidence" and result.sources
    assert len(calls) == 1
    assert f"category={category} " in caplog.text
    assert "sensitive-detail" not in result.answer + caplog.text


@pytest.mark.parametrize("recovers", [True, False])
def test_one_retry_for_temporary_unavailability(direct, monkeypatch, recovers):
    calls, waits = [], []
    monkeypatch.setattr(gemini, "sleep", waits.append)

    def post(url, **options):
        assert url == URL
        calls.append(options)
        request = httpx.Request("POST", url)
        if recovers and len(calls) == 2:
            return httpx.Response(200, request=request, json=generated(("Uses find.", ["S2"])))
        return httpx.Response(503, request=request, headers={"Retry-After": "2"})

    monkeypatch.setattr(httpx, "post", post)
    result = answer(SOURCES, "lookup", provider="gemini")
    assert waits == [2] and len(calls) == 2
    assert calls[0]["json"] == calls[1]["json"]
    assert calls[1]["timeout"].read <= calls[0]["timeout"].read
    if recovers:
        assert result.mode == "llm" and result.answer == "Uses find. [1]"
    else:
        assert result.mode == "evidence" and "HTTP 503" in result.answer


@pytest.mark.parametrize("delay,elapsed", [("60", 1), ("invalid", 1), ("1", 52)])
def test_long_wait_or_slow_failure_does_not_retry(direct, monkeypatch, delay, elapsed):
    times = iter([0, elapsed])
    monkeypatch.setattr(gemini, "monotonic", lambda: next(times))
    monkeypatch.setattr(gemini, "sleep", lambda _: pytest.fail("Unexpected retry"))
    response = httpx.Response(
        503, request=httpx.Request("POST", URL), headers={"Retry-After": delay}
    )
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: response)
    result = answer(SOURCES, "lookup", provider="gemini")
    assert result.mode == "evidence" and "HTTP 503" in result.answer


def test_gemini_can_abstain(direct):
    direct(completion('{"paragraphs":[],"insufficient":true}'))
    result = answer(SOURCES, "lookup", provider="gemini")
    assert result.mode == "insufficient" and not result.sources

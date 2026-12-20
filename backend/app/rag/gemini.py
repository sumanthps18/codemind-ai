"""Direct Gemini generation. All transport credentials stay on the API server."""

import re

import httpx

from app.config import settings
from app.rag.provider import BlockedCompletion, ProviderConfigurationError

_API = "https://generativelanguage.googleapis.com/v1beta/models"
_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string", "description": "Markdown with citations such as [S1]."},
        "insufficient": {"type": "boolean"},
    },
    "required": ["answer", "insufficient"],
}


def generate(system: str, prompt: str) -> str:
    key = settings.gemini_api_key.strip()
    model = settings.gemini_model
    if (
        not key
        or not key.isascii()
        or not key.isprintable()
        or " " in key
        or key.startswith(("vck_", "sk-", "ghp_", "github_pat_"))
        or not re.fullmatch(r"gemini-[a-z0-9.-]+", model)
    ):
        raise ProviderConfigurationError

    response = httpx.post(
        f"{_API}/{model}:generateContent",
        headers={"x-goog-api-key": key},
        json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": _SCHEMA,
                "maxOutputTokens": 2048,
            },
        },
        timeout=httpx.Timeout(55, connect=8),
        follow_redirects=False,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Unexpected response format")
    feedback = data.get("promptFeedback")
    if isinstance(feedback, dict) and feedback.get("blockReason"):
        raise BlockedCompletion
    candidate = data["candidates"][0]
    if not isinstance(candidate, dict):
        raise ValueError("Unexpected candidate format")
    if candidate.get("finishReason") in {
        "SAFETY",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "RECITATION",
        "SPII",
    }:
        raise BlockedCompletion
    if candidate.get("finishReason") != "STOP":
        raise ValueError("Incomplete completion")
    parts = candidate["content"]["parts"]
    # Do not expose thought parts, signatures, or provider-specific metadata.
    answer = "".join(
        part["text"]
        for part in parts
        if isinstance(part, dict) and not part.get("thought") and isinstance(part.get("text"), str)
    )
    if not answer.strip():
        raise ValueError("Empty completion")
    return answer

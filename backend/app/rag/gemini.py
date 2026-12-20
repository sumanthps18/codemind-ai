"""Direct Gemini generation. All transport credentials stay on the API server."""

import re
from time import monotonic, sleep

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.config import settings
from app.rag.provider import BlockedCompletion, ProviderConfigurationError

_API = "https://generativelanguage.googleapis.com/v1beta/models"


class Paragraph(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=14000)
    sources: list[str]


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    insufficient: bool
    paragraphs: list[Paragraph] = Field(max_length=24)


def _schema(source_ids: list[str]) -> dict:
    # Ask for IDs separately so the model never needs to format a source link.
    return {
        "type": "object",
        "properties": {
            "insufficient": {"type": "boolean"},
            "paragraphs": {
                "type": "array",
                "maxItems": 24,
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Explanation without citations."},
                        "sources": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": len(source_ids),
                            "items": {"type": "string", "enum": source_ids},
                        },
                    },
                    "required": ["text", "sources"],
                },
            },
        },
        "required": ["insufficient", "paragraphs"],
    }


def generate(system: str, prompt: str, source_ids: list[str]) -> Reply:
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

    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": _schema(source_ids),
            "maxOutputTokens": 2048,
        },
    }

    def send(timeout: float) -> httpx.Response:
        return httpx.post(
            f"{_API}/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json=payload,
            timeout=httpx.Timeout(timeout, connect=8),
            follow_redirects=False,
        )

    deadline = monotonic() + 55
    response = send(55)
    # Retry only an explicit temporary outage. Never replay an ambiguous timeout,
    # quota failure or rejected credential, or ignore a longer server wait.
    if response.status_code == 503:
        delay = response.headers.get("Retry-After", "1").strip()
        if delay in {"0", "1", "2", "3"} and deadline - monotonic() > 10 + int(delay):
            sleep(max(1, int(delay)))
            remaining = deadline - monotonic()
            if remaining > 8:
                response = send(remaining)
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
    return Reply.model_validate_json(answer)

"""Translate provider failures into safe, actionable diagnostics."""

import json
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.config import settings

GATEWAY = "https://ai-gateway.vercel.sh/v1"


class InvalidCitation(ValueError):
    pass


class BlockedCompletion(ValueError):
    pass


class ProviderConfigurationError(ValueError):
    pass


def completion_url() -> str:
    base = settings.llm_base_url.strip().rstrip("/")
    if base == "https://ai-gateway.vercel.sh":
        base = GATEWAY
    return base.removesuffix("/chat/completions") + "/chat/completions"


def is_gateway() -> bool:
    return completion_url() == GATEWAY + "/chat/completions"


def check_configuration() -> None:
    """Avoid forwarding recognizable credentials to the wrong service."""
    key = settings.llm_api_key.strip()
    model = settings.llm_model.strip()
    host = urlsplit(completion_url()).hostname
    if not key or not key.isascii() or any(c.isspace() for c in key):
        raise ProviderConfigurationError
    if host == "ai-gateway.vercel.sh" and (
        not is_gateway() or key.startswith(("AIza", "AQ.", "sk-")) or "/" not in model
    ):
        raise ProviderConfigurationError
    if host == "api.openai.com" and key.startswith(("vck_", "AIza", "AQ.")):
        raise ProviderConfigurationError


@dataclass(frozen=True)
class Failure:
    category: str
    message: str
    status: int | None = None

    def notice(self) -> str:
        code = f" (HTTP {self.status})" if self.status else ""
        return f"**Model unavailable{code}.** {self.message} Showing indexed evidence."


_HTTP = {
    400: ("request", "The provider rejected the request. Check the model and supported options."),
    401: (
        "authentication",
        "The provider rejected the API credentials. Check the server key and endpoint.",
    ),
    402: ("credits", "Check the gateway's free credit balance and usage limits."),
    403: (
        "access",
        "The provider denied access. Check the key permissions and model availability.",
    ),
    404: ("endpoint", "Check the model identifier and chat endpoint on the server."),
    408: ("timeout", "The provider timed out. Try again later."),
    413: ("size", "The request was too large. Narrow the question or select a file."),
    422: (
        "request",
        "The provider rejected the request format. Check the selected model's options.",
    ),
    429: ("rate_limit", "The provider reached a request or usage limit. Try again later."),
}


def _verification_required(response: httpx.Response) -> bool:
    # A gateway 403 can indicate account verification, a blocked model, or an
    # access policy. Only match the documented code or the explicit notice.
    if response.status_code != 403 or not is_gateway() or len(response.content) > 16384:
        return False
    try:
        payload = response.json()
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    error = payload.get("error", payload)
    for obj in (payload, error):
        if isinstance(obj, dict) and any(
            obj.get(key) == "customer_verification_required" for key in ("code", "type", "error")
        ):
            return True
    message = error.get("message") if isinstance(error, dict) else error
    return isinstance(message, str) and message.lower().startswith(
        "to use free ai gateway credit, add a credit card"
    )


def _gemini_failure(response: httpx.Response) -> Failure | None:
    # Match documented reasons, never include raw provider text in the result.
    status = response.status_code
    if status == 429:
        return Failure(
            "rate_limit",
            "Gemini reached a usage limit. Try again later or use Evidence only.",
            status,
        )
    if status not in (400, 401, 403):
        return None
    if len(response.content) <= 16384:
        try:
            err = response.json()
        except ValueError:
            err = None
        if isinstance(err, dict) and isinstance(err.get("error"), dict):
            reasons = err["error"].get("details")
            if isinstance(reasons, list):
                codes = [item.get("reason") for item in reasons if isinstance(item, dict)]
                if "FREE_TIER_VERIFICATION_REQUIRED" in codes:
                    return Failure(
                        "verification", "Verify this free-tier project in Google AI Studio.", status
                    )
                if "API_KEY_INVALID" in codes or "API_KEY_EXPIRED" in codes:
                    return Failure(
                        "authentication",
                        "Google rejected the Gemini API key. Check the server credential.",
                        status,
                    )
    if status == 403:
        return Failure(
            "access",
            "Check the Gemini project's free-tier eligibility, verification and key permissions in Google AI Studio.",
            status,
        )
    return None


def failure(exc: Exception) -> Failure:
    # Never interpolate the exception, any response text, credentials or the request URL.
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if settings.llm_provider == "gemini":
            if issue := _gemini_failure(exc.response):
                return issue
        elif _verification_required(exc.response):
            return Failure(
                "verification",
                "Vercel requires the team owner to verify a payment method before using free AI Gateway credits.",
                status,
            )
        default = (
            ("upstream", "The provider encountered a server error. Try again later.")
            if status >= 500
            else ("http", "Check the server's model endpoint and provider settings.")
        )
        category, message = _HTTP.get(status, default)
        return Failure(category, message, status)
    if isinstance(exc, BlockedCompletion):
        return Failure("blocked", "The provider declined to return this completion.")
    if isinstance(exc, ProviderConfigurationError):
        return Failure(
            "configuration", "Check that the server key, model ID and endpoint belong together."
        )
    if isinstance(exc, httpx.TimeoutException):
        return Failure("timeout", "The provider timed out. Try again later.")
    if isinstance(exc, (httpx.HTTPError, httpx.InvalidURL)):
        return Failure("connection", "CodeMind could not connect to the configured model service.")
    if isinstance(exc, InvalidCitation):
        return Failure("citation", "The generated answer had missing or unverifiable citations.")
    if isinstance(exc, (ValidationError, json.JSONDecodeError, KeyError, TypeError, IndexError)):
        return Failure("format", "The provider returned an incomplete or unexpected answer format.")
    return Failure("response", "CodeMind could not verify the generated answer.")

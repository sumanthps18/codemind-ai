import secrets
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import auth
from app.config import settings
from app.main import app

OWNER = "owner@example.org"
FORGOT = "/api/auth/forgot-password"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "mail_from", "sender@example.org")
    monkeypatch.setattr(settings, "resend_api_key", secrets.token_urlsafe())
    monkeypatch.setattr(auth.smtplib, "SMTP", MagicMock())
    monkeypatch.setattr(auth.httpx, "post", MagicMock())
    with TestClient(app, base_url="https://testserver") as http:
        registration = {"name": "Dev", "email": OWNER, "password": secrets.token_urlsafe()}
        profile = http.post("/api/auth/register", json=registration)
        assert profile.status_code == 201 and profile.json()["recovery_enabled"] is True
        assert settings.resend_api_key not in profile.text
        yield http


def test_https_reset_link(client, caplog):
    url = "https://api.resend.com/emails"
    auth.httpx.post.return_value = httpx.Response(200, request=httpx.Request("POST", url))
    response = client.post(FORGOT, json={"email": OWNER})
    unknown = client.post(FORGOT, json={"email": "other@example.org"})
    assert response.status_code == unknown.status_code == 200
    assert response.json() == unknown.json()
    auth.httpx.post.assert_called_once()
    auth.smtplib.SMTP.assert_not_called()
    args, kwargs = auth.httpx.post.call_args
    assert args == (url,)
    assert kwargs["headers"]["Authorization"] == f"Bearer {settings.resend_api_key}"
    body = kwargs["json"]
    assert body["from"] == settings.mail_from and body["to"] == [OWNER]
    link = body["text"].splitlines()[1]
    prefix = f"{settings.frontend_origin}/reset-password#token="
    assert link.startswith(prefix)
    token = link.removeprefix(prefix)
    assert token not in response.text + caplog.text
    change = {"token": token, "password": secrets.token_urlsafe()}
    assert client.post("/api/auth/reset-password", json=change).status_code == 200


@pytest.mark.parametrize("failure", ["timeout", "rejected"])
def test_delivery_errors_keep_account_and_secrets_private(client, monkeypatch, caplog, failure):
    monkeypatch.setattr(settings, "smtp_host", "smtp.invalid")
    if failure == "timeout":
        auth.httpx.post.side_effect = httpx.ReadTimeout(settings.resend_api_key)
    else:
        request = httpx.Request("POST", "https://api.resend.com/emails")
        auth.httpx.post.return_value = httpx.Response(403, request=request, text=OWNER)

    known = client.post(FORGOT, json={"email": OWNER})
    unknown = client.post(FORGOT, json={"email": "other@example.org"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    auth.httpx.post.assert_called_once()
    auth.smtplib.SMTP.assert_not_called()
    token = auth.httpx.post.call_args.kwargs["json"]["text"].split("#token=")[1].splitlines()[0]
    assert "Password reset mail delivery failed" in caplog.text
    for private in (token, settings.resend_api_key, OWNER):
        assert private not in caplog.text + known.text


def test_smtp_only_and_disabled_recovery(client, monkeypatch):
    monkeypatch.setattr(settings, "resend_api_key", "")
    assert client.get("/api/auth/me").json()["recovery_enabled"] is False
    assert client.post(FORGOT, json={"email": OWNER}).status_code == 503
    monkeypatch.setattr(settings, "smtp_host", "smtp.invalid")
    assert client.get("/api/auth/me").json()["recovery_enabled"] is True
    assert client.post(FORGOT, json={"email": OWNER}).status_code == 200
    auth.httpx.post.assert_not_called()
    smtp = auth.smtplib.SMTP.return_value.__enter__.return_value
    smtp.starttls.assert_called_once()
    smtp.send_message.assert_called_once()
    mail = smtp.send_message.call_args.args[0]
    assert mail["To"] == OWNER
    assert f"{settings.frontend_origin}/reset-password#token=" in mail.get_content()

    monkeypatch.setattr(settings, "mail_from", "")
    monkeypatch.setattr(settings, "resend_api_key", secrets.token_urlsafe())
    assert client.get("/api/auth/me").json()["recovery_enabled"] is False
    assert client.post(FORGOT, json={"email": OWNER}).status_code == 503

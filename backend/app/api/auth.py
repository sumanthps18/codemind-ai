import logging
import secrets
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel, EmailStr, Field, StringConstraints
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.security import (
    SESSION,
    cookie_flags,
    current_user,
    digest,
    dummy_hash,
    hasher,
    matches,
    sign_in,
)
from app.db import get_db
from app.models import GithubAccount, User, utcnow

router = APIRouter(prefix="/auth", tags=["Account"])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Password = Annotated[str, Field(min_length=10, max_length=128)]
Email = Annotated[EmailStr, Field(max_length=254)]


class Login(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=128)


class Registration(BaseModel):
    name: Name
    email: Email
    password: Password


class Profile(BaseModel):
    name: Name | None = None
    provider: Literal["default", "evidence", "model", "gemini"] | None = None
    current_password: str | None = Field(None, max_length=128)
    password: Password | None = None


class Forgot(BaseModel):
    email: Email


class Reset(BaseModel):
    token: str = Field(min_length=30, max_length=128)
    password: Password


def recovery_enabled() -> bool:
    return bool(settings.mail_from and (settings.resend_api_key or settings.smtp_host))


def profile(db, user):
    handle = db.scalar(select(GithubAccount.login).filter_by(user_id=user.id))
    # Consent follows the selected service. Keep a paused choice visible for revocation.
    active = settings.model_preference
    preference = user.provider if user.provider in ("model", "gemini") else "evidence"
    if active and preference != active:
        preference = "evidence"
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "provider": preference,
        "llm_provider": settings.llm_provider if active else None,
        "llm_model": settings.active_model,
        "max_upload_mb": settings.max_upload_mb,
        "github_login": handle,
        "github_enabled": bool(settings.github_client_id and settings.github_client_secret),
        "recovery_enabled": recovery_enabled(),
    }


@router.post("/register", status_code=201)
def register(body: Registration, response: Response, db: Session = Depends(get_db)):
    user = User(
        email=body.email.lower(),
        name=body.name,
        password_hash=hasher.hash(body.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Unable to register this email. Try signing in.") from None
    sign_in(user, response)
    return profile(db, user)


@router.post("/login")
def login(body: Login, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).filter_by(email=body.email.lower()))
    if not matches(body.password, user.password_hash if user else dummy_hash) or not user:
        raise HTTPException(401, "Email or password is incorrect.")
    sign_in(user, response)
    return profile(db, user)


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return profile(db, user)


@router.patch("/me")
def change(
    body: Profile,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if body.password:
        if not matches(body.current_password or "", user.password_hash):
            raise HTTPException(400, "Current password is incorrect.")
        user.password_hash = hasher.hash(body.password)
        user.session_version += 1
        user.reset_digest = user.reset_expiry = None
    if body.provider:
        if body.provider in ("default", "evidence"):
            user.provider = "evidence"
        else:
            # A stale form must never opt the account into a different provider.
            if body.provider != settings.model_preference:
                raise HTTPException(409, "That model provider is unavailable. Refresh Settings.")
            user.provider = body.provider
    if body.name:
        user.name = body.name
    db.commit()
    if body.password:
        sign_in(user, response)
    return profile(db, user)


@router.post("/logout")
def logout(
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    db.execute(
        update(User).where(User.id == user.id).values(session_version=User.session_version + 1)
    )
    db.commit()
    response.delete_cookie(SESSION, **cookie_flags)
    return {"ok": True}


def deliver_reset(recipient, token):
    subject = "Reset your CodeMind AI password"
    message = (
        "Open this link within 20 minutes to choose a new password.\n"
        f"{settings.frontend_origin}/reset-password#token={token}\n"
        "If you didn't request this, ignore this email."
    )
    try:
        if settings.resend_api_key:
            httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {settings.resend_api_key}"},
                json={
                    "from": settings.mail_from,
                    "to": [recipient],
                    "subject": subject,
                    "text": message,
                },
                timeout=12,
            ).raise_for_status()
            return

        mail = EmailMessage()
        mail["Subject"] = subject
        mail["From"] = settings.mail_from
        mail["To"] = recipient
        mail.set_content(message)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=12) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(mail)
    except (httpx.HTTPError, OSError, ValueError):
        logging.getLogger(__name__).error("Password reset mail delivery failed")


@router.post("/forgot-password")
def forgot(body: Forgot, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    if not recovery_enabled():
        raise HTTPException(
            503,
            "Password recovery is unavailable. The administrator must configure email delivery.",
        )
    token = secrets.token_urlsafe(32)
    result = db.execute(
        update(User)
        .where(User.email == body.email.lower())
        .values(reset_digest=digest(token), reset_expiry=utcnow() + timedelta(minutes=20))
    )
    db.commit()
    if result.rowcount:
        tasks.add_task(deliver_reset, body.email.lower(), token)
    return {"message": "If your email is registered, check your inbox for a reset link."}


@router.post("/reset-password")
def reset(body: Reset, db: Session = Depends(get_db)):
    result = db.execute(
        update(User)
        .where(User.reset_digest == digest(body.token), User.reset_expiry > utcnow())
        .values(
            password_hash=hasher.hash(body.password),
            reset_digest=None,
            reset_expiry=None,
            session_version=User.session_version + 1,
        )
    )
    db.commit()
    if not result.rowcount:
        raise HTTPException(400, "This link is invalid or expired. Request another reset.")
    return {"ok": True}

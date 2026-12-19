import base64
import hashlib
import secrets
from datetime import timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import GithubAccount, Repository, User, utcnow

hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe())
SESSION = "cm_session"
DURATION = 12 * 3600
cookie_flags = {
    "httponly": True,
    "secure": settings.production or settings.cookie_cross_site,
    "samesite": "none" if settings.cookie_cross_site else "lax",
    "path": "/api",
}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def cipher():
    key = hashlib.sha256(("github:" + settings.jwt_secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def github_token(db, user_id):
    record = db.scalar(select(GithubAccount).filter_by(user_id=user_id))
    if record:
        try:
            return cipher().decrypt(record.encrypted_token.encode()).decode()
        except InvalidToken:
            raise ValueError("Reconnect GitHub in settings.") from None


def matches(password, encoded):
    try:
        return hasher.verify(encoded, password)
    except VerificationError:
        return False


def sign_in(user, response: Response):
    token = jwt.encode(
        {
            "sub": str(user.id),
            "v": user.session_version,
            "exp": utcnow() + timedelta(seconds=DURATION),
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    response.set_cookie(SESSION, token, max_age=DURATION, **cookie_flags)


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    try:
        payload = jwt.decode(
            request.cookies.get(SESSION, ""),
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp", "v"]},
        )
        user = db.get(User, int(payload["sub"]))
        if user and user.session_version == payload["v"]:
            return user
    except (jwt.InvalidTokenError, ValueError):
        pass
    raise HTTPException(401, "Sign in to continue.")


def owned_repo(db: Session, repository_id: int, user_id: int) -> Repository:
    repo = db.scalar(select(Repository).filter_by(id=repository_id, user_id=user_id))
    if not repo:
        raise HTTPException(404, "Repository not found.")
    return repo

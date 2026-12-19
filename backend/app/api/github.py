import base64
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.api.auth import profile
from app.config import settings
from app.core.security import cipher, cookie_flags, current_user, digest
from app.db import get_db
from app.models import GithubAccount, User, utcnow

router = APIRouter(prefix="/github", tags=["GitHub"])
callback = settings.api_origin + "/api/github/callback"


@router.get("/authorize")
def authorize(
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not settings.github_client_id or not settings.github_client_secret:
        raise HTTPException(503, "GitHub OAuth is not configured.")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    user.oauth_digest = digest(state)
    user.oauth_expiry = utcnow() + timedelta(minutes=10)
    db.commit()
    response.set_cookie(
        "cm_pkce",
        verifier,
        max_age=600,
        **{**cookie_flags, "path": "/api/github/callback"},
    )
    return {
        "url": "https://github.com/login/oauth/authorize?"
        + urlencode(
            {
                "client_id": settings.github_client_id,
                "redirect_uri": callback,
                "scope": "repo",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
    }


@router.get("/callback")
def complete(
    request: Request,
    code: str = "",
    state: str = "",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    def finish(status):
        redirect = RedirectResponse(
            settings.frontend_origin + "/app/settings?github=" + status, status_code=303
        )
        redirect.delete_cookie("cm_pkce", path="/api/github/callback")
        return redirect

    verifier = request.cookies.get("cm_pkce")
    if not verifier or not code or not state:
        return finish("error")
    used = db.execute(
        update(User)
        .where(
            User.id == user.id,
            User.oauth_digest == digest(state),
            User.oauth_expiry > utcnow(),
        )
        .values(oauth_digest=None, oauth_expiry=None)
    )
    db.commit()
    if not used.rowcount:
        return finish("error")
    try:
        auth = httpx.post(
            "https://github.com/login/oauth/access_token",
            timeout=10,
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": callback,
                "code_verifier": verifier,
            },
        )
        token = auth.raise_for_status().json()["access_token"]
        info = httpx.get(
            "https://api.github.com/user",
            headers={"Authorization": "Bearer " + token},
            timeout=10,
        )
        login = info.raise_for_status().json()["login"]
    except (ValueError, KeyError, TypeError, httpx.HTTPError):
        return finish("error")
    account = db.scalar(select(GithubAccount).filter_by(user_id=user.id)) or GithubAccount(
        user_id=user.id
    )
    account.login = login
    account.encrypted_token = cipher().encrypt(token.encode()).decode()
    db.add(account)
    db.commit()
    return finish("connected")


@router.delete("")
def disconnect(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(delete(GithubAccount).where(GithubAccount.user_id == user.id))
    user.oauth_digest = user.oauth_expiry = None
    db.commit()
    return profile(db, user)

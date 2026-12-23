import hmac
import secrets
from datetime import timedelta
from functools import cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from grabbelkiste.db import get_db
from grabbelkiste.models import LoginSession, Option, User, utcnow
from grabbelkiste.security import hash_password, hash_token, verify_password

COOKIE = "grabbelkiste_session"
SESSION_LIFETIME = timedelta(days=30)

router = APIRouter(prefix="/auth", tags=["auth"])


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class NewCredentials(Credentials):
    password: str = Field(min_length=8, max_length=256)


class AuthStatus(BaseModel):
    auth_enabled: bool
    setup_required: bool
    authenticated: bool
    username: str | None


def current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return db.scalar(
        select(User)
        .join(LoginSession, LoginSession.user_id == User.id)
        .where(LoginSession.token_hash == hash_token(token), LoginSession.expires_at > utcnow())
    )


def _has_key(request: Request, db: Session) -> bool:
    """Other programs send a key instead of logging in, as with Sonarr and Radarr."""
    key = request.headers.get("X-Api-Key")
    option = db.get(Option, "api_key") if key else None
    return option is not None and hmac.compare_digest(hash_token(key), option.value["hash"])


def require_access(
    request: Request,
    user: User | None = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    if request.app.state.settings.auth_enabled and user is None and not _has_key(request, db):
        raise HTTPException(401, "not_authenticated")


@cache
def _dummy_hash() -> str:
    return hash_password(secrets.token_hex())


def _start_session(user: User, request: Request, response: Response, db: Session) -> None:
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= utcnow()))
    db.add(
        LoginSession(
            token_hash=hash_token(token), user_id=user.id, expires_at=utcnow() + SESSION_LIFETIME
        )
    )
    db.commit()
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )


@router.get("/status")
def status(
    request: Request,
    user: User | None = Depends(current_user),
    db: Session = Depends(get_db),
) -> AuthStatus:
    enabled = request.app.state.settings.auth_enabled
    return AuthStatus(
        auth_enabled=enabled,
        setup_required=enabled and db.scalar(select(User.id).limit(1)) is None,
        authenticated=not enabled or user is not None,
        username=user.username if user else None,
    )


@router.post("/setup", status_code=204)
def setup(
    body: NewCredentials, request: Request, response: Response, db: Session = Depends(get_db)
) -> None:
    """Create the one user. Only works while there is none."""
    if not request.app.state.settings.auth_enabled:
        raise HTTPException(409, "auth_disabled")
    # The fixed id makes the database reject a second, concurrent setup.
    user = User(id=1, username=body.username, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "already_set_up") from None
    _start_session(user, request, response, db)


@router.post("/login", status_code=204)
def login(
    body: Credentials, request: Request, response: Response, db: Session = Depends(get_db)
) -> None:
    user = db.scalar(select(User).where(User.username == body.username))
    # Hash either way, so timing does not reveal whether the name exists.
    valid = verify_password(body.password, user.password_hash if user else _dummy_hash())
    if user is None or not valid:
        raise HTTPException(401, "invalid_credentials")
    _start_session(user, request, response, db)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> None:
    if token := request.cookies.get(COOKIE):
        db.execute(delete(LoginSession).where(LoginSession.token_hash == hash_token(token)))
        db.commit()
    response.delete_cookie(COOKIE)

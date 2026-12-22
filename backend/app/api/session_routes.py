"""Signing in and out."""

from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr

from app.api.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    CurrentDatabase,
    CurrentSession,
    CurrentSettings,
    Now,
    require_sign_in,
)
from app.core import accounts, sessions
from app.core.sessions import NewSession
from app.core.settings import Settings

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])


class SignInRequest(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: SecretStr = Field(min_length=1, max_length=accounts.MAX_PASSWORD_LENGTH)
    code: SecretStr = Field(min_length=6, max_length=12)


class SessionInfo(BaseModel):
    username: str
    expires_at: datetime


class ActiveSession(BaseModel):
    id: int
    current: bool
    created_at: datetime
    last_seen_at: datetime
    ip_address: str | None
    user_agent: str | None


@public.post("/session", response_model=SessionInfo)
def sign_in(
    body: SignInRequest,
    request: Request,
    response: Response,
    settings: CurrentSettings,
    database: CurrentDatabase,
    now: Now,
) -> SessionInfo | JSONResponse:
    with database.begin() as db:
        result = accounts.sign_in(
            db,
            settings,
            now,
            body.username,
            body.password.get_secret_value(),
            body.code.get_secret_value(),
        )
        if result.user is not None:
            new = sessions.start(
                db,
                settings,
                now,
                result.user,
                request.client.host if request.client else None,
                request.headers.get("user-agent"),
            )
    # The transaction is committed by now, so a failed attempt has been counted.
    if result.user is None:
        return _refusal(result.locked_until, now)
    _set_cookies(response, settings, new)
    return SessionInfo(username=result.user.username, expires_at=new.expires_at)


@private.get("/session")
def current_session(signed_in: CurrentSession) -> SessionInfo:
    return SessionInfo(username=signed_in.username, expires_at=signed_in.expires_at)


@private.delete("/session", status_code=204)
def sign_out(
    signed_in: CurrentSession, response: Response, database: CurrentDatabase, now: Now
) -> None:
    with database.begin() as db:
        sessions.end(db, now, signed_in)
    _clear_cookies(response)


@private.get("/sessions")
def active_sessions(
    signed_in: CurrentSession, settings: CurrentSettings, database: CurrentDatabase, now: Now
) -> list[ActiveSession]:
    with database.begin() as db:
        rows = sessions.list_active(db, settings, now)
    return [
        ActiveSession(
            id=row.id,
            current=row.id == signed_in.session_id,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            ip_address=row.ip_address,
            user_agent=row.user_agent,
        )
        for row in rows
    ]


@private.delete("/sessions", status_code=204)
def sign_out_everywhere(
    signed_in: CurrentSession, response: Response, database: CurrentDatabase, now: Now
) -> None:
    with database.begin() as db:
        sessions.end_all(db, now, signed_in.username)
    _clear_cookies(response)


def _refusal(locked_until: datetime | None, now: datetime) -> JSONResponse:
    if locked_until is None:
        # Does not say which part was wrong, because that would help someone guessing.
        return JSONResponse({"detail": "The username, password or code is wrong."}, 401)
    seconds = max(1, round((locked_until - now).total_seconds()))
    minutes = -(-seconds // 60)
    wait = "1 minute" if minutes == 1 else f"{minutes} minutes"
    return JSONResponse(
        {"detail": f"Too many wrong attempts. Try again in {wait}."},
        429,
        headers={"Retry-After": str(seconds)},
    )


def _set_cookies(response: Response, settings: Settings, new: NewSession) -> None:
    age = int(settings.session_max.total_seconds())
    response.set_cookie(
        SESSION_COOKIE, new.token, max_age=age, secure=True, httponly=True, samesite="strict"
    )
    # The page reads this one and sends it back in a header, which another site cannot do.
    response.set_cookie(CSRF_COOKIE, new.csrf_token, max_age=age, secure=True, samesite="strict")


def _clear_cookies(response: Response) -> None:
    for name in (SESSION_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, secure=True, samesite="strict")

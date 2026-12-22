"""What every endpoint needs: settings, database, the time, and who is signed in."""

from datetime import datetime
from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request

from app.core import sessions
from app.core.clock import utc_now
from app.core.db import Database
from app.core.sessions import SignedIn
from app.core.settings import Settings

# Browsers refuse a cookie named __Host- unless it is Secure and was set by this exact site.
SESSION_COOKIE = "__Host-session"
CSRF_COOKIE = "__Host-csrf"
CSRF_HEADER = "X-CSRF-Token"

READ_ONLY = {"GET", "HEAD"}


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_database(request: Request) -> Database:
    return cast(Database, request.app.state.database)


CurrentSettings = Annotated[Settings, Depends(get_settings)]
CurrentDatabase = Annotated[Database, Depends(get_database)]
Now = Annotated[datetime, Depends(utc_now)]


def refuse_other_sites(request: Request, settings: CurrentSettings) -> None:
    """Browsers say which site a request comes from. Only the dashboard may change anything."""
    if request.method in READ_ONLY:
        return
    origin = request.headers.get("origin")
    if origin is not None:
        allowed = origin in settings.allowed_origins
    else:
        allowed = request.headers.get("sec-fetch-site", "none") in {"same-origin", "none"}
    if not allowed:
        raise HTTPException(403, "This request came from another site and was refused.")


def require_sign_in(
    request: Request, settings: CurrentSettings, database: CurrentDatabase, now: Now
) -> SignedIn:
    token = request.cookies.get(SESSION_COOKIE)
    signed_in = None
    if token:
        with database.begin() as db:
            signed_in = sessions.find(db, settings, now, token)
    if signed_in is None:
        raise HTTPException(401, "Sign in to continue.")
    if request.method not in READ_ONLY and not signed_in.csrf_matches(
        request.headers.get(CSRF_HEADER, "")
    ):
        raise HTTPException(403, "The page is out of date. Reload it and try again.")
    return signed_in


CurrentSession = Annotated[SignedIn, Depends(require_sign_in)]

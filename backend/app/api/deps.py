"""What every endpoint needs: settings, database, the time, and who is signed in."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.core import accounts, sessions
from app.core.clock import utc_now
from app.core.db import Database
from app.core.sessions import SignedIn
from app.core.settings import Settings
from app.portfolio.connection import current_account
from app.portfolio.models import ExchangeAccount

# Browsers refuse a cookie named __Host- unless it is Secure and was set by this exact site.
SESSION_COOKIE = "__Host-session"
CSRF_COOKIE = "__Host-csrf"
CSRF_HEADER = "X-CSRF-Token"
# On what a page asks by itself while nobody is using it.
AWAY_HEADER = "X-Away"

READ_ONLY = {"GET", "HEAD"}


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_database(request: Request) -> Database:
    return cast(Database, request.app.state.database)


CurrentSettings = Annotated[Settings, Depends(get_settings)]
CurrentDatabase = Annotated[Database, Depends(get_database)]
Now = Annotated[datetime, Depends(utc_now)]


def require_account(db: Session, settings: Settings) -> ExchangeAccount:
    """The connected account, or the last one that was: its history stays."""
    account = current_account(db, settings.binance_account)
    if account is None:
        raise HTTPException(409, "Binance is not connected.")
    return account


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
            signed_in = sessions.find(
                db, settings, now, token, in_use=AWAY_HEADER not in request.headers
            )
    if signed_in is None:
        raise HTTPException(401, "Sign in to continue.")
    if request.method not in READ_ONLY and not signed_in.csrf_matches(
        request.headers.get(CSRF_HEADER, "")
    ):
        raise HTTPException(403, "The page is out of date. Reload it and try again.")
    return signed_in


CurrentSession = Annotated[SignedIn, Depends(require_sign_in)]


def get_code_check(
    signed_in: CurrentSession, settings: CurrentSettings, database: CurrentDatabase, now: Now
) -> Callable[[str], None]:
    """For changes that ask for the authenticator code again, such as connecting a key."""

    def confirm(code: str) -> None:
        with database.begin() as db:
            result = accounts.confirm_code(db, settings, now, signed_in.user_id, code)
            if result.right:
                sessions.note_confirmation(db, now, signed_in)
        # The transaction is committed by now, so a wrong attempt has been counted.
        if result.locked_until is not None:
            raise too_many_attempts(result.locked_until, now)
        if not result.right:
            raise HTTPException(
                403, "That code is wrong or was used already. Wait for the next one, then try it."
            )

    return confirm


ConfirmCode = Annotated[Callable[[str], None], Depends(get_code_check)]


def require_code(code: SecretStr | None, confirm: Callable[[str], None]) -> None:
    """For changes that only sometimes ask for it. The page then shows a field for the code."""
    if code is None or not code.get_secret_value().strip():
        raise HTTPException(
            428,
            "This lets the bot risk more than before, so it needs the code from your "
            "authenticator app.",
        )
    confirm(code.get_secret_value())


def too_many_attempts(locked_until: datetime, now: datetime) -> HTTPException:
    seconds = max(1, round((locked_until - now).total_seconds()))
    minutes = -(-seconds // 60)
    wait = "1 minute" if minutes == 1 else f"{minutes} minutes"
    return HTTPException(
        429, f"Too many wrong attempts. Try again in {wait}.", {"Retry-After": str(seconds)}
    )

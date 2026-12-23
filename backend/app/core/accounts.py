"""The account: its password, its authenticator, and what happens after wrong attempts."""

import hmac
import threading
from base64 import b64decode
from dataclasses import dataclass
from datetime import datetime, timedelta

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from nacl.secret import SecretBox
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.models import User
from app.core.settings import Settings

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 200
CODE_SECONDS = 30

FREE_ATTEMPTS = 5
FIRST_LOCK = timedelta(minutes=1)
LONGEST_LOCK = timedelta(hours=1)

_hasher = PasswordHasher()
# Hashing a password needs 64 MB. This stops a burst of sign-in attempts from using up the memory.
_hashing = threading.BoundedSemaphore(2)
# Checked when the username is unknown, so that a wrong username takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash("no account has this password")


class AccountError(Exception):
    """Something the person can fix. The message is written for them."""


@dataclass(frozen=True)
class SignInResult:
    user: User | None = None
    locked_until: datetime | None = None


@dataclass(frozen=True)
class CodeCheck:
    right: bool
    locked_until: datetime | None = None


def check_new_password(password: str, username: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AccountError(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AccountError(f"Use at most {MAX_PASSWORD_LENGTH} characters.")
    if username.lower() in password.lower():
        raise AccountError("The password must not contain your username.")


def refuse_second_account(db: Session) -> None:
    if db.scalar(select(User.id)) is not None:
        raise AccountError(
            "An account already exists. To replace its password, run: uv run bot reset-account"
        )


def create_account(
    db: Session, settings: Settings, now: datetime, username: str, password: str, totp_secret: str
) -> User:
    refuse_second_account(db)
    if not username.strip():
        raise AccountError("Enter a username.")
    check_new_password(password, username)
    user = User(
        username=username.strip(),
        password_hash=_hash(password),
        totp_secret_encrypted=_box(settings).encrypt(totp_secret.encode()),
    )
    db.add(user)
    db.flush()
    audit.record(db, now, actor="command line", category="account", event="Account created")
    return user


def existing_username(db: Session) -> str:
    username: str | None = db.scalar(select(User.username))
    if username is None:
        raise AccountError("There is no account yet. Run: uv run bot create-account")
    return username


def replace_credentials(
    db: Session, settings: Settings, now: datetime, password: str, totp_secret: str
) -> User:
    user = db.scalar(select(User).with_for_update())
    if user is None:
        raise AccountError("There is no account yet. Run: uv run bot create-account")
    check_new_password(password, user.username)
    user.password_hash = _hash(password)
    user.totp_secret_encrypted = _box(settings).encrypt(totp_secret.encode())
    user.totp_last_step = None
    user.failed_logins = 0
    user.locked_until = None
    audit.record(
        db,
        now,
        actor="command line",
        category="account",
        event="Password and authenticator replaced",
        severity="warning",
    )
    return user


def sign_in(
    db: Session, settings: Settings, now: datetime, username: str, password: str, code: str
) -> SignInResult:
    """Checks all three parts. The caller must commit, also when sign-in fails."""
    # The row lock makes simultaneous attempts wait for each other, so none escapes the count.
    user = db.scalar(select(User).where(User.username == username.strip()).with_for_update())
    if user is None:
        _password_matches(_DUMMY_HASH, password)
        _record_failure(db, now, "Sign-in failed: unknown username")
        return SignInResult()

    if user.locked_until is not None and user.locked_until > now:
        return SignInResult(locked_until=user.locked_until)

    password_ok = _password_matches(user.password_hash, password)
    step = _matching_step(settings, user, now, code)
    if not password_ok or step is None:
        wrong = "code" if password_ok else "password"
        _count_failure(db, user, now, f"Sign-in failed: wrong {wrong}")
        return SignInResult(locked_until=user.locked_until)

    _accept_code(user, step)
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hash(password)
    return SignInResult(user=user)


def confirm_code(
    db: Session, settings: Settings, now: datetime, user_id: int, code: str
) -> CodeCheck:
    """For changes that need more than being signed in. The caller must commit, also on failure.

    Wrong codes count towards the same lock as sign-in, so nobody can keep guessing here instead.
    """
    user = db.scalars(select(User).where(User.id == user_id).with_for_update()).one()
    if user.locked_until is not None and user.locked_until > now:
        return CodeCheck(right=False, locked_until=user.locked_until)
    step = _matching_step(settings, user, now, code)
    if step is None:
        _count_failure(db, user, now, "A protected change was refused: wrong code")
        return CodeCheck(right=False, locked_until=user.locked_until)
    _accept_code(user, step)
    return CodeCheck(right=True)


def new_totp_secret() -> str:
    return pyotp.random_base32()


def code_matches(totp_secret: str, now: datetime, code: str) -> bool:
    return _find_step(totp_secret, now, code) is not None


def _matching_step(settings: Settings, user: User, now: datetime, code: str) -> int | None:
    """The time step of a code that is right and has not been used before."""
    secret = _box(settings).decrypt(user.totp_secret_encrypted).decode()
    step = _find_step(secret, now, code)
    if step is not None and user.totp_last_step is not None and step <= user.totp_last_step:
        return None
    return step


def _find_step(totp_secret: str, now: datetime, code: str) -> int | None:
    totp = pyotp.TOTP(totp_secret, interval=CODE_SECONDS)
    typed = code.replace(" ", "")
    current = int(now.timestamp()) // CODE_SECONDS
    # One step either side allows for a phone clock that is slightly off.
    for step in (current, current - 1, current + 1):
        if hmac.compare_digest(totp.at(step * CODE_SECONDS).encode(), typed.encode()):
            return step
    return None


def _accept_code(user: User, step: int) -> None:
    user.failed_logins = 0
    user.locked_until = None
    user.totp_last_step = step


def _count_failure(db: Session, user: User, now: datetime, event: str) -> None:
    user.failed_logins += 1
    user.locked_until = _lock_after(user.failed_logins, now)
    _record_failure(db, now, event, failed_logins=user.failed_logins)


def _lock_after(failures: int, now: datetime) -> datetime | None:
    """No wait for the first few attempts, then 1 minute, 2, 4 and so on up to an hour."""
    if failures < FREE_ATTEMPTS:
        return None
    doublings = min(failures - FREE_ATTEMPTS, 10)
    return now + min(FIRST_LOCK * 2**doublings, LONGEST_LOCK)


def _record_failure(db: Session, now: datetime, event: str, **details: int) -> None:
    # The username typed is left out: people sometimes type their password there by mistake.
    audit.record(
        db, now, actor="web", category="sign-in", event=event, severity="warning", details=details
    )


def _hash(password: str) -> str:
    with _hashing:
        return _hasher.hash(password)


def _password_matches(password_hash: str, password: str) -> bool:
    with _hashing:
        try:
            return _hasher.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return False


def _box(settings: Settings) -> SecretBox:
    return SecretBox(b64decode(settings.secret_key.get_secret_value()))

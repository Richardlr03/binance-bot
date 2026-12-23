"""Passwords, authenticator codes and the lock after wrong attempts."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from argon2 import Type
from sqlalchemy import Engine, select, text

from app.core import accounts
from app.core.accounts import AccountError, SignInResult
from app.core.accounts import _hasher as real_hasher
from app.core.db import Database
from app.core.models import AuditEntry, User, UserSession
from app.core.settings import Settings
from conftest import Person
from owner import Clock

type Attempt = Callable[..., SignInResult]


@pytest.fixture
def attempt(database: Database, settings: Settings, person: Person, clock: Clock) -> Attempt:
    """Tries to sign in with the right details, apart from the ones a test changes."""

    def attempt(**changes: str) -> SignInResult:
        form = person.form(clock.now, **changes)
        with database.begin() as db:
            return accounts.sign_in(
                db, settings, clock.now, form["username"], form["password"], form["code"]
            )

    return attempt


def wrong_code(person: Person, now: datetime) -> str:
    near = {person.code(now + timedelta(seconds=30 * step)) for step in range(-2, 3)}
    return next(code for code in ("000000", "111111", "222222", "333333") if code not in near)


def test_right_details_sign_in(attempt: Attempt, person: Person) -> None:
    result = attempt()
    assert result.user is not None
    assert result.user.username == person.username


def test_each_part_must_be_right(attempt: Attempt, person: Person, clock: Clock) -> None:
    assert attempt(username="someone-else") == SignInResult()
    assert attempt(password="not the password") == SignInResult()
    assert attempt(code=wrong_code(person, clock.now)) == SignInResult()
    assert attempt(code="") == SignInResult()
    full_width_digits = "\uff11\uff12\uff13\uff14\uff15\uff16"
    assert attempt(code=full_width_digits) == SignInResult()


def test_a_code_works_only_once(attempt: Attempt, person: Person, clock: Clock) -> None:
    code = person.code(clock.now)
    assert attempt(code=code).user is not None
    assert attempt(code=code).user is None

    # The code from just before must not work after a newer one was used either.
    assert attempt(code=person.code(clock.now - timedelta(seconds=30))).user is None

    clock.advance(seconds=30)
    assert attempt().user is not None


@pytest.mark.parametrize(
    ("drift", "accepted"), [(-60, False), (-30, True), (30, True), (60, False)]
)
def test_a_phone_clock_may_be_slightly_off(
    attempt: Attempt, person: Person, clock: Clock, drift: int, accepted: bool
) -> None:
    code = person.code(clock.now + timedelta(seconds=drift))
    assert (attempt(code=code).user is not None) == accepted


def test_wrong_attempts_lock_sign_in_for_longer_each_time(attempt: Attempt, clock: Clock) -> None:
    for _ in range(4):
        assert attempt(password="wrong").locked_until is None

    waits = []
    for _ in range(8):
        locked_until = attempt(password="wrong").locked_until
        assert locked_until is not None
        waits.append((locked_until - clock.now).total_seconds() / 60)
        clock.now = locked_until
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60]


def test_right_details_are_refused_while_locked(attempt: Attempt, clock: Clock) -> None:
    for _ in range(5):
        locked = attempt(password="wrong")

    clock.advance(seconds=59)
    assert attempt() == SignInResult(locked_until=locked.locked_until)

    clock.advance(seconds=1)
    assert attempt().user is not None


def test_signing_in_clears_the_count(attempt: Attempt, clock: Clock) -> None:
    for _ in range(4):
        attempt(password="wrong")
    assert attempt().user is not None
    clock.advance(minutes=1)
    for _ in range(4):
        assert attempt(password="wrong").locked_until is None


def test_attempts_at_the_same_moment_are_all_counted(attempt: Attempt, database: Database) -> None:
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: attempt(password="wrong"), range(8)))

    # Five are counted and lock the account. The rest find it locked.
    assert sum(result.locked_until is not None for result in results) == 4
    with database.begin() as db:
        assert db.scalar(select(User.failed_logins)) == 5


def test_guessing_passwords_from_a_stolen_database_is_slow() -> None:
    # The minimum that OWASP recommends for Argon2id is 19 MiB and 2 passes.
    assert real_hasher.type is Type.ID
    assert real_hasher.memory_cost >= 19 * 1024
    assert real_hasher.time_cost >= 2


def test_an_unknown_username_takes_the_same_work(
    attempt: Attempt, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[str] = []

    def check(stored_hash: str, _: str) -> bool:
        checked.append(stored_hash)
        return False

    monkeypatch.setattr(accounts, "_password_matches", check)
    attempt(username="nobody")
    attempt()
    assert len(checked) == 2


def test_only_one_account_can_exist(
    database: Database, engine: Engine, settings: Settings, person: Person, clock: Clock
) -> None:
    with pytest.raises(AccountError, match="already exists"), database.begin() as db:
        accounts.create_account(db, settings, clock.now, "second", "a long password", "A" * 32)

    # The database refuses a second one as well, in case two commands run at once.
    with pytest.raises(Exception, match="one_account"), engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (username, password_hash, totp_secret_encrypted) "
                "VALUES ('second', '', '')"
            )
        )


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("elevenchars", "at least 12"),
        ("x" * 201, "at most 200"),
        ("my-Tester-password", "must not contain"),
    ],
)
def test_weak_passwords_are_refused(password: str, message: str) -> None:
    with pytest.raises(AccountError, match=message):
        accounts.check_new_password(password, "tester")


def test_database_holds_no_readable_secret(
    engine: Engine, person: Person, attempt: Attempt
) -> None:
    attempt(password="a wrong password")
    attempt(username="typed-my-password-here")
    assert attempt().user is not None

    with engine.connect() as connection:
        stored = " ".join(
            repr(connection.execute(select(table)).all())
            for table in (User, UserSession, AuditEntry)
        )
    for secret in (person.password, person.totp_secret, "a wrong password", "typed-my-password"):
        assert secret not in stored


def test_replacing_credentials(
    database: Database, settings: Settings, person: Person, attempt: Attempt, clock: Clock
) -> None:
    for _ in range(5):
        attempt(password="wrong")
    new = Person()
    with database.begin() as db:
        accounts.replace_credentials(db, settings, clock.now, new.password, new.totp_secret)

    assert attempt().user is None
    assert attempt(password=new.password, code=new.code(clock.now)).user is not None


def test_failures_are_in_the_audit_log(
    attempt: Attempt, person: Person, clock: Clock, database: Database
) -> None:
    attempt(password="wrong")
    attempt(code=wrong_code(person, clock.now))
    attempt(username="nobody")

    with database.begin() as db:
        entries = db.scalars(select(AuditEntry).order_by(AuditEntry.id)).all()
    assert [entry.event for entry in entries] == [
        "Account created",
        "Sign-in failed: wrong password",
        "Sign-in failed: wrong code",
        "Sign-in failed: unknown username",
    ]

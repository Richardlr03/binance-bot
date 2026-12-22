"""The commands typed by hand: preparing the database and looking after the account."""

import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app import cli
from app.core import accounts, sessions
from app.core.clock import utc_now
from app.core.db import Database, make_engine
from app.core.migrate import set_up_database
from app.core.models import AuditEntry, User
from app.core.settings import Settings
from conftest import NewDatabase, Person

type Run = Callable[..., str]


@pytest.fixture
def typed(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Answers the prompts with the given lines. "CODE" stands for the authenticator's code."""

    def typed(*lines: str) -> None:
        answers = iter(lines)
        secret: list[str] = []
        real_secret = accounts.new_totp_secret

        def new_secret() -> str:
            secret.append(real_secret())
            return secret[-1]

        def answer(_: str = "") -> str:
            line = next(answers)
            return Person(totp_secret=secret[-1]).code(utc_now()) if line == "CODE" else line

        monkeypatch.setattr(accounts, "new_totp_secret", new_secret)
        monkeypatch.setattr("builtins.input", answer)
        monkeypatch.setattr("getpass.getpass", answer)

    return typed


@pytest.fixture
def run(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Iterator[Run]:
    """Runs a command as if it was typed, and returns what it printed."""
    engine = make_engine(settings)
    monkeypatch.setattr(cli, "make_engine", lambda _: engine)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)

    def run(*arguments: str) -> str:
        monkeypatch.setattr(sys, "argv", ["bot", *arguments])
        cli.main()
        return capsys.readouterr().out

    yield run
    engine.dispose()


def test_creating_an_account(run: Run, typed: Callable[..., None], database: Database) -> None:
    typed(
        "richer",
        "short",  # refused
        "a long password",
        "a long passwrod",  # different, so it asks again
        "a long password",
        "a long password",
        "000000",  # not the code
        "CODE",
    )
    output = run("create-account")

    assert "Use at least 12 characters." in output
    assert "The two passwords are different." in output
    assert "That code is not right." in output
    assert output.endswith("Your account is ready. You can sign in now.\n")
    assert "a long password" not in output
    with database.begin() as db:
        assert db.scalar(select(User.username)) == "richer"


def test_a_second_account_is_refused(
    run: Run, typed: Callable[..., None], person: Person, database: Database
) -> None:
    typed()  # nothing may be asked
    with pytest.raises(SystemExit, match="An account already exists"):
        run("create-account")
    with database.begin() as db:
        assert list(db.scalars(select(User.username))) == [person.username]


def test_replacing_the_password_signs_out_everywhere(
    run: Run,
    typed: Callable[..., None],
    person: Person,
    database: Database,
    settings: Settings,
) -> None:
    now = utc_now()
    with database.begin() as db:
        user = db.scalars(select(User)).one()
        token = sessions.start(db, settings, now, user, None, None).token

    typed("another password", "another password", "CODE")
    assert "Every browser was signed out." in run("reset-account")

    with database.begin() as db:
        assert sessions.find(db, settings, now, token) is None
        old = accounts.sign_in(db, settings, now, person.username, person.password, "000000")
        assert old.user is None


def test_reset_needs_an_account(run: Run) -> None:
    with pytest.raises(SystemExit, match="There is no account yet"):
        run("reset-account")


def test_ending_sessions(run: Run, person: Person, database: Database, settings: Settings) -> None:
    with database.begin() as db:
        user = db.scalars(select(User)).one()
        for _ in range(2):
            sessions.start(db, settings, utc_now(), user, None, None)

    assert run("end-sessions") == "Signed out 2 browsers.\n"
    assert run("end-sessions") == "Signed out 0 browsers.\n"
    with database.begin() as db:
        assert db.scalars(select(AuditEntry.actor).order_by(AuditEntry.id)).all()[-1] == (
            "command line"
        )


def test_commands_refuse_a_live_database(
    empty_database: NewDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = empty_database()
    engine = make_engine(live)
    set_up_database(engine, "live")
    monkeypatch.setattr(cli, "make_engine", lambda _: engine)
    monkeypatch.setattr(cli, "load_settings", lambda: live)
    monkeypatch.setattr("uvicorn.run", lambda *_, **__: pytest.fail("the API started"))

    for command in cli.COMMANDS:
        monkeypatch.setattr(sys, "argv", ["bot", command])
        with pytest.raises(SystemExit, match="the database is marked live"):
            cli.main()
    engine.dispose()


def test_database_that_is_not_running(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    # Nothing listens on port 1.
    address = settings.database_url.get_secret_value().replace(":5434/", ":1/")
    unreachable = Settings(
        _env_file=None,
        database_url=SecretStr(address),
        secret_key=settings.secret_key,
    )
    monkeypatch.setattr(cli, "load_settings", lambda: unreachable)
    monkeypatch.setattr(sys, "argv", ["bot", "end-sessions"])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == "Cannot reach the database. Start it with: pnpm db:up"


def test_new_env_never_replaces_an_existing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / ".env"
    monkeypatch.setattr(cli, "LOCAL_ENV_FILE", file)

    cli.new_env()
    first = file.read_text(encoding="utf-8")
    cli.new_env()
    assert file.read_text(encoding="utf-8") == first
    assert "Nothing was changed" in capsys.readouterr().out

    made = Settings(_env_file=file)
    assert made.environment == "paper"
    assert made.database_url.get_secret_value().endswith("@127.0.0.1:5433/bot_paper")
    assert made.secret_key.get_secret_value() not in capsys.readouterr().out

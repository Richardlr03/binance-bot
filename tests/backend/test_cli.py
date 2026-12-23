"""The commands typed by hand: preparing the database and looking after the account."""

import signal
import sys
import traceback
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app import cli
from app.core import accounts, sessions
from app.core.clock import utc_now
from app.core.db import Database, make_engine
from app.core.migrate import set_up_database
from app.core.models import AuditEntry, User
from app.core.settings import Settings, WorkerSettings
from app.portfolio.worker import Worker
from conftest import NewDatabase, Only, Person
from owner import Clock, Owner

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
        sealing_public_key=settings.sealing_public_key,
    )
    monkeypatch.setattr(cli, "load_settings", lambda: unreachable)
    monkeypatch.setattr(sys, "argv", ["bot", "end-sessions"])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == "Cannot reach the database. Start it with: pnpm db:up"


def test_new_env_makes_what_is_missing_and_shows_no_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file, worker_file = tmp_path / ".env", tmp_path / ".env.worker"
    monkeypatch.setattr(cli, "LOCAL_ENV_FILE", env_file)
    monkeypatch.setattr(cli, "WORKER_ENV_FILE", worker_file)
    monkeypatch.setattr(sys, "argv", ["bot", "new-env"])

    cli.main()
    first = capsys.readouterr().out
    assert first == f"Wrote {env_file}\nWrote {worker_file}\n"
    cli.main()
    assert capsys.readouterr().out == "The local passwords are in place.\n"

    made = WorkerSettings(_env_file=(env_file, worker_file))
    for secret in (made.secret_key, made.sealing_private_key):
        assert secret.get_secret_value() not in first


def test_a_missing_setting_is_named_and_the_others_are_not_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Like a file made before this app could connect to Binance."""
    env_file = tmp_path / ".env"
    env_file.write_text("BOT_DATABASE_URL=not-shown\nBOT_SECRET_KEY=not-shown\n")
    monkeypatch.setitem(cast(dict[str, object], Settings.model_config), "env_file", env_file)
    monkeypatch.setattr(sys, "argv", ["bot", "create-account"])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == (
        "Missing or wrong in the settings: BOT_SEALING_PUBLIC_KEY. "
        "This command adds what is missing: uv run bot new-env"
    )
    shown = "".join(traceback.format_exception(stopped.value))
    assert "not-shown" not in shown


def test_an_empty_history_cannot_be_worked_out_again(run: Run) -> None:
    with pytest.raises(SystemExit, match=r"There is no history yet\."):
        run("rebuild-history")


def test_working_the_history_out_again(run: Run, owner: Owner, clock: Clock, only: Only) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - timedelta(days=3))
    me.deposit("ETH", "2", clock.now - timedelta(days=2))
    owner.connect(me)
    before = owner.history()
    assert run("rebuild-history") == "Worked out your history again from 2 records.\n"
    owner.assert_adds_up(me)
    after = owner.history()
    assert after["raw_records"] == before["raw_records"]
    # New numbers, because every entry was made again.
    assert len(after["ledger_entries"]) == 2
    assert after["ledger_entries"] != before["ledger_entries"]


def test_the_sync_program_runs_until_it_is_stopped(
    run: Run, worker_settings: WorkerSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    handlers: dict[int, Callable[..., None]] = {}
    monkeypatch.setattr("signal.signal", lambda number, handler: handlers.update({number: handler}))
    monkeypatch.setattr(cli, "load_worker_settings", lambda: worker_settings)

    def one_look(worker: Worker) -> None:
        # What Ctrl+C does.
        handlers[signal.SIGINT]()

    monkeypatch.setattr(Worker, "do_what_is_due", one_look)
    assert "The sync program is running, for your real account." in run("sync")
    assert set(handlers) == {signal.SIGINT, signal.SIGTERM}

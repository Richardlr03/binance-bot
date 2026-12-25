"""The `bot` command. Run `uv run bot --help` for the list."""

import argparse
import getpass
import signal
import sys
from collections.abc import Callable
from io import StringIO

import pyotp
import segno
import uvicorn
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from app.core import accounts, audit, local_env, sessions
from app.core.accounts import AccountError
from app.core.clock import utc_now
from app.core.db import make_database, make_engine
from app.core.local_env import LocalEnvError
from app.core.logs import set_up_logging
from app.core.migrate import set_up_database
from app.core.programs import AlreadyRunning
from app.core.settings import (
    LOCAL_ENV_FILE,
    WORKER_ENV_FILE,
    Settings,
    SettingsProblem,
    load_settings,
    load_worker_settings,
)
from app.core.stamp import WrongDatabaseError, require_environment
from app.portfolio import ledger
from app.portfolio.compare import compare
from app.portfolio.connection import current_account

ISSUER = "Binance bot"


def new_env() -> None:
    """Make the passwords and keys in deploy/local, or add the ones that are missing"""
    changed = local_env.prepare(LOCAL_ENV_FILE, WORKER_ENV_FILE)
    print("\n".join(f"Wrote {file}" for file in changed) or "The local passwords are in place.")


def init_db(settings: Settings, engine: Engine) -> None:
    """Create or update the database tables"""
    set_up_database(engine, settings.environment)
    print(f"The {settings.environment} database is ready.")


def create_account(settings: Settings, engine: Engine) -> None:
    """Create your account: username, password and authenticator app"""
    require_environment(engine, settings.environment)
    database = make_database(engine)
    # Checked first, so nobody sets up an authenticator for nothing.
    with database.begin() as db:
        accounts.refuse_second_account(db)
    username = input("Username: ").strip()
    password = _ask_new_password(username)
    secret = _connect_authenticator(username)
    with database.begin() as db:
        accounts.create_account(db, settings, utc_now(), username, password, secret)
    print("Your account is ready. You can sign in now.")


def reset_account(settings: Settings, engine: Engine) -> None:
    """Replace the password and authenticator, and sign out everywhere"""
    require_environment(engine, settings.environment)
    database = make_database(engine)
    with database.begin() as db:
        username = accounts.existing_username(db)
    password = _ask_new_password(username)
    secret = _connect_authenticator(username)
    with database.begin() as db:
        now = utc_now()
        accounts.replace_credentials(db, settings, now, password, secret)
        sessions.end_all(db, now, "command line")
    print("Your password and authenticator were replaced. Every browser was signed out.")


def end_sessions(settings: Settings, engine: Engine) -> None:
    """Sign out every browser"""
    require_environment(engine, settings.environment)
    with make_database(engine).begin() as db:
        ended = sessions.end_all(db, utc_now(), "command line")
    print(f"Signed out {ended} {'browser' if ended == 1 else 'browsers'}.")


def api(settings: Settings, engine: Engine) -> None:
    """Start the web API for the dashboard on this computer"""
    # Checked before the server starts, so a wrong database gives a clear message.
    require_environment(engine, settings.environment)
    with make_database(engine).begin() as db:
        audit.record(
            db, utc_now(), actor="command line", category="system", event="Web API started"
        )
    set_up_logging()
    uvicorn.run(
        "app.api.main:create_app",
        factory=True,
        host="127.0.0.1",
        port=8000,
        log_config=None,
        server_header=False,
        proxy_headers=False,
    )


def sync(settings: Settings, engine: Engine) -> None:
    """Read your Binance history. It keeps running, next to the web API"""
    # Loaded only here, so that the web API never has the code that contacts Binance.
    from app.portfolio.worker import Worker

    require_environment(engine, settings.environment)
    set_up_logging()
    worker = Worker(load_worker_settings(), engine)
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: worker.stop())
    place = "Demo Trading" if settings.binance_account == "demo" else "your real account"
    print(f"The sync program is running, for {place}. Stop it with Ctrl+C.", flush=True)
    try:
        worker.run()
    except AlreadyRunning as error:
        sys.exit(str(error))


def trade(settings: Settings, engine: Engine) -> None:
    """Run the trading engine. It keeps running, and trades once you start the bot"""
    from app.engine.program import TradingEngine

    require_environment(engine, settings.environment)
    set_up_logging()
    program = TradingEngine(load_worker_settings(), engine)
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: program.stop())
    print("The trading engine is running, for Demo Trading only. Stop it with Ctrl+C.", flush=True)
    try:
        program.run()
    except AlreadyRunning as error:
        sys.exit(str(error))


def rebuild_history(settings: Settings, engine: Engine) -> None:
    """Work out your history again from the records that were read, after a correction"""
    require_environment(engine, settings.environment)
    now = utc_now()
    with make_database(engine).begin() as db:
        account = current_account(db, settings.binance_account)
        if account is None:
            sys.exit("There is no history yet.")
        records = ledger.rebuild(db, account.id)
        compare(db, account.id, now)
        audit.record(
            db, now, actor="command line", category="portfolio", event="History worked out again"
        )
    print(f"Worked out your history again from {records} records.")


def _ask_new_password(username: str) -> str:
    while True:
        password = getpass.getpass(
            f"New password (at least {accounts.MIN_PASSWORD_LENGTH} characters): "
        )
        try:
            accounts.check_new_password(password, username)
        except AccountError as error:
            print(error)
            continue
        if getpass.getpass("Type it again: ") == password:
            return password
        print("The two passwords are different. Try again.")


def _connect_authenticator(username: str) -> str:
    """Shows a QR code and waits for a right code, so nobody is locked out by a failed scan."""
    secret = accounts.new_totp_secret()
    link = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)
    print("\nScan this with your authenticator app:\n")
    print(_drawn(segno.make(link, error="l")))
    print(f"\nIf you cannot scan it, type this key into the app: {secret}\n")
    while True:
        code = input("Code shown in the app: ")
        if accounts.code_matches(secret, utc_now(), code):
            return secret
        print("That code is not right. Check that your phone's clock is correct and try again.")


def _drawn(code: segno.QRCode) -> str:
    """White on black, whatever the colours of the terminal. Phones often miss the reverse."""
    drawing = StringIO()
    code.terminal(drawing, border=2, compact=True)
    lines = drawing.getvalue().splitlines()
    return "\n".join(f"\x1b[97;40m{line}\x1b[0m" for line in lines)


type Command = Callable[[Settings, Engine], None]

COMMANDS: dict[str, Command] = {
    "init-db": init_db,
    "create-account": create_account,
    "reset-account": reset_account,
    "end-sessions": end_sessions,
    "api": api,
    "sync": sync,
    "engine": trade,
    "rebuild-history": rebuild_history,
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="bot", description="Runs and maintains the bot.")
    choices = parser.add_subparsers(dest="command", required=True, metavar="command")
    choices.add_parser("new-env", help=new_env.__doc__)
    for name, command in COMMANDS.items():
        choices.add_parser(name, help=command.__doc__)
    chosen = parser.parse_args().command

    try:
        if chosen == "new-env":
            new_env()
            return
        settings = load_settings()
        engine = make_engine(settings)
        COMMANDS[chosen](settings, engine)
    except (AccountError, LocalEnvError, SettingsProblem, WrongDatabaseError) as error:
        sys.exit(str(error))
    except OperationalError:
        # The full error includes the database address, so it is not shown.
        sys.exit("Cannot reach the database. Start it with: pnpm db:up")
    except KeyboardInterrupt:
        sys.exit("\nStopped. Nothing was saved.")

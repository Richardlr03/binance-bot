"""The `bot` command. Run `uv run bot --help` for the list."""

import argparse
import getpass
import secrets
import sys
from base64 import b64encode
from collections.abc import Callable
from io import StringIO

import pyotp
import segno
import uvicorn
from nacl.secret import SecretBox
from nacl.utils import random as random_bytes
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from app.core import accounts, audit, sessions
from app.core.accounts import AccountError
from app.core.clock import utc_now
from app.core.db import make_database, make_engine
from app.core.logs import set_up_logging
from app.core.migrate import set_up_database
from app.core.settings import LOCAL_ENV_FILE, Settings, load_settings
from app.core.stamp import WrongDatabaseError, require_environment

ISSUER = "Binance bot"


def new_env() -> None:
    """Create deploy/local/.env with new random passwords, unless it already exists"""
    if LOCAL_ENV_FILE.exists():
        print(f"{LOCAL_ENV_FILE} already exists. Nothing was changed.")
        return
    password = secrets.token_urlsafe(24)
    key = b64encode(random_bytes(SecretBox.KEY_SIZE)).decode()
    lines = [
        "# Made by `uv run bot new-env`. Never share this file or commit it to Git.",
        "BOT_ENVIRONMENT=paper",
        f"POSTGRES_PASSWORD={password}",
        f"BOT_DATABASE_URL=postgresql+psycopg://bot:{password}@127.0.0.1:5433/bot_paper",
        "# Encrypts the authenticator secret. If it is lost, run `uv run bot reset-account`.",
        f"BOT_SECRET_KEY={key}",
    ]
    # Mode "x" fails if the file appeared in the meantime, so a key can never be overwritten.
    with LOCAL_ENV_FILE.open("x", encoding="utf-8", newline="\n") as file:
        file.write("\n".join(lines) + "\n")
    print(f"Created {LOCAL_ENV_FILE}")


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
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="bot", description="Runs and maintains the bot.")
    choices = parser.add_subparsers(dest="command", required=True, metavar="command")
    choices.add_parser("new-env", help=new_env.__doc__)
    for name, command in COMMANDS.items():
        choices.add_parser(name, help=command.__doc__)
    chosen = parser.parse_args().command

    if chosen == "new-env":
        new_env()
        return
    try:
        settings = load_settings()
        engine = make_engine(settings)
        COMMANDS[chosen](settings, engine)
    except (AccountError, WrongDatabaseError) as error:
        sys.exit(str(error))
    except OperationalError:
        # The full error includes the database address, so it is not shown.
        sys.exit("Cannot reach the database. Start it with: pnpm db:up")
    except KeyboardInterrupt:
        sys.exit("\nStopped. Nothing was saved.")

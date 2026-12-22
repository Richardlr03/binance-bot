"""Starts the web API for the browser tests, with a new database and a test account.

Everything lives in the in-memory test database, so it can never touch the real one.
"""

import os
import secrets
from base64 import b64encode

import psycopg
import uvicorn
from pydantic import SecretStr

from app.api.main import create_app
from app.core import accounts
from app.core.clock import utc_now
from app.core.db import make_database, make_engine
from app.core.logs import set_up_logging
from app.core.migrate import set_up_database
from app.core.settings import Settings

SERVER = "test:test@127.0.0.1:5434"


def main() -> None:
    name = f"e2e_{secrets.token_hex(6)}"
    with psycopg.connect(f"postgresql://{SERVER}/postgres", autocommit=True) as connection:
        connection.execute(f"CREATE DATABASE {name}".encode())
    settings = Settings(
        _env_file=None,
        environment="paper",
        database_url=SecretStr(f"postgresql+psycopg://{SERVER}/{name}"),
        secret_key=SecretStr(b64encode(secrets.token_bytes(32)).decode()),
        allowed_origins=["http://localhost:4173"],
    )
    engine = make_engine(settings)
    set_up_database(engine, "paper")
    with make_database(engine).begin() as db:
        accounts.create_account(
            db,
            settings,
            utc_now(),
            os.environ["E2E_USERNAME"],
            os.environ["E2E_PASSWORD"],
            os.environ["E2E_TOTP_SECRET"],
        )
    engine.dispose()
    set_up_logging()
    uvicorn.run(create_app(settings), host="127.0.0.1", port=8100, log_config=None)


if __name__ == "__main__":
    main()

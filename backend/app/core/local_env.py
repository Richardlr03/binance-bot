"""Makes the passwords and keys that this computer needs, in deploy/local.

Existing values are never replaced, because losing one can lock you out of what it protects.
"""

import re
import secrets
from base64 import b64encode
from pathlib import Path

from nacl.secret import SecretBox

from app.core.sealing import new_private_key, public_key_of

PUBLIC = "BOT_SEALING_PUBLIC_KEY"
PRIVATE = "BOT_SEALING_PRIVATE_KEY"


class LocalEnvError(Exception):
    """The files do not fit together. The message says what to do about it."""


def prepare(env_file: Path, worker_file: Path) -> list[Path]:
    """Creates what is missing, and returns the files that were created or added to."""
    changed: list[Path] = []
    if not env_file.exists():
        _create(env_file, _first_lines())
        changed.append(env_file)

    public = _value(env_file, PUBLIC)
    if not worker_file.exists():
        if public is not None:
            raise LocalEnvError(
                f"{worker_file} is missing, and it cannot be made again: it opens the Binance key "
                "you stored. Put it back if you have a copy. Otherwise remove the line that starts "
                f"with {PUBLIC} from {env_file}, run this again, and connect Binance once more."
            )
        _create(
            worker_file,
            [
                "# Made by `uv run bot new-env`. Never share this file or commit it to Git.",
                "# Opens your stored Binance key. Only the sync worker reads this file.",
                f"{PRIVATE}={new_private_key()}",
            ],
        )
        changed.append(worker_file)

    private = _value(worker_file, PRIVATE)
    if private is None:
        raise LocalEnvError(f"{worker_file} has no line that starts with {PRIVATE}.")
    if public is None:
        _add(
            env_file,
            [
                "# Locks your Binance key. It cannot open it: that needs .env.worker.",
                f"{PUBLIC}={public_key_of(private)}",
            ],
        )
        if env_file not in changed:
            changed.append(env_file)
    elif public != public_key_of(private):
        raise LocalEnvError(
            f"The sealing keys in {env_file} and {worker_file} do not belong together."
        )
    return changed


def _first_lines() -> list[str]:
    password = secrets.token_urlsafe(24)
    key = b64encode(secrets.token_bytes(SecretBox.KEY_SIZE)).decode()
    return [
        "# Made by `uv run bot new-env`. Never share this file or commit it to Git.",
        "BOT_ENVIRONMENT=paper",
        f"POSTGRES_PASSWORD={password}",
        f"BOT_DATABASE_URL=postgresql+psycopg://bot:{password}@127.0.0.1:5433/bot_paper",
        "# Encrypts the authenticator secret. If it is lost, run `uv run bot reset-account`.",
        f"BOT_SECRET_KEY={key}",
    ]


def _value(file: Path, name: str) -> str | None:
    found = re.search(rf"^{name}=(\S+)\s*$", file.read_text(encoding="utf-8"), re.MULTILINE)
    return found.group(1) if found else None


def _create(file: Path, lines: list[str]) -> None:
    # Mode "x" fails if the file appeared in the meantime, so a key can never be overwritten.
    with file.open("x", encoding="utf-8", newline="\n") as output:
        output.write("\n".join(lines) + "\n")


def _add(file: Path, lines: list[str]) -> None:
    ends_with_newline = file.read_text(encoding="utf-8").endswith("\n")
    with file.open("a", encoding="utf-8", newline="\n") as output:
        output.write(("" if ends_with_newline else "\n") + "\n".join(lines) + "\n")

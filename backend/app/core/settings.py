"""Settings come from environment variables, or from the files in deploy/local on this computer."""

from datetime import timedelta
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
LOCAL_ENV_FILE = REPO_ROOT / "deploy" / "local" / ".env"
# Kept apart, because only the sync worker may open a stored Binance key.
WORKER_ENV_FILE = REPO_ROOT / "deploy" / "local" / ".env.worker"

type Environment = Literal["paper", "live"]
# "demo" is Binance Demo Trading, Binance's own practice environment with virtual money.
type AccountKind = Literal["demo", "real"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOT_", env_file=LOCAL_ENV_FILE, extra="ignore")

    # Paper is the default because a paper program can never place a real order.
    environment: Environment = "paper"
    # Which Binance account the app uses. Each kind has its own key and its own history.
    binance_account: AccountKind = Field(default="demo", validate_default=True)
    database_url: SecretStr
    # 32 random bytes in base64. Encrypts the authenticator secret in the database.
    secret_key: SecretStr
    # Locks your Binance key. It cannot open it again: see core/sealing.py.
    sealing_public_key: str

    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    allowed_origins: list[str] = ["http://localhost:5173"]

    session_idle: timedelta = timedelta(hours=12)
    session_max: timedelta = timedelta(days=7)

    sync_every: timedelta = timedelta(hours=1)

    @field_validator("binance_account")
    @classmethod
    def live_means_real(cls, account: AccountKind, info: ValidationInfo) -> AccountKind:
        """So that virtual money can never be taken for real money on the live dashboard."""
        if info.data.get("environment") == "live" and account != "real":
            raise ValueError("A live program only works with the real account.")
        return account


class WorkerSettings(Settings):
    """For the sync program and the engine. The web API must never load these, and a test checks
    that it does not."""

    model_config = SettingsConfigDict(env_file=(LOCAL_ENV_FILE, WORKER_ENV_FILE))

    sealing_private_key: SecretStr

    strategies_folder: Path = REPO_ROOT / "strategies"
    # In seconds, for one run. After that it is ended.
    strategy_time_limit: float = 10


class SettingsProblem(Exception):
    """A setting is missing or wrong. The message names it, and never shows a value."""


def load_settings() -> Settings:
    return _load(Settings)


def load_worker_settings() -> WorkerSettings:
    return _load(WorkerSettings)


def _load[Loaded: Settings](kind: type[Loaded]) -> Loaded:
    try:
        return kind()
    except ValidationError as error:
        names = sorted({f"BOT_{problem['loc'][0]}".upper() for problem in error.errors()})
    # Not the error itself, because it repeats the other settings, such as the database password.
    raise SettingsProblem(
        f"Missing or wrong in the settings: {', '.join(names)}. "
        "This command adds what is missing: uv run bot new-env"
    )

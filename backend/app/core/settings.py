"""Settings come from environment variables, or from deploy/local/.env on this computer."""

from datetime import timedelta
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
LOCAL_ENV_FILE = REPO_ROOT / "deploy" / "local" / ".env"

type Environment = Literal["paper", "live"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOT_", env_file=LOCAL_ENV_FILE, extra="ignore")

    # Paper is the default because a paper program can never place a real order.
    environment: Environment = "paper"
    database_url: SecretStr
    # 32 random bytes in base64. Encrypts the authenticator secret in the database.
    secret_key: SecretStr

    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    allowed_origins: list[str] = ["http://localhost:5173"]

    session_idle: timedelta = timedelta(hours=12)
    session_max: timedelta = timedelta(days=7)


def load_settings() -> Settings:
    return Settings()

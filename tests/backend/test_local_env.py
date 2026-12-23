"""The files with this computer's own passwords and keys."""

from pathlib import Path

import pytest
from pydantic import SecretStr

from app.core.local_env import LocalEnvError, prepare
from app.core.sealing import new_private_key, seal, unseal
from app.core.settings import Settings, WorkerSettings


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    return tmp_path / ".env"


@pytest.fixture
def worker_file(tmp_path: Path) -> Path:
    return tmp_path / ".env.worker"


def test_both_files_are_made_and_fit_together(env_file: Path, worker_file: Path) -> None:
    assert prepare(env_file, worker_file) == [env_file, worker_file]

    api = Settings(_env_file=env_file)
    assert api.environment == "paper"
    assert api.database_url.get_secret_value().endswith("@127.0.0.1:5433/bot_paper")
    sync = WorkerSettings(_env_file=(env_file, worker_file))
    sealed = seal(api.sealing_public_key, SecretStr("a key"))
    assert unseal(sync.sealing_private_key, sealed).get_secret_value() == "a key"
    # The web API reads the first file only, so it cannot open what it locked.
    assert sync.sealing_private_key.get_secret_value() not in env_file.read_text("utf-8")


def test_nothing_that_exists_is_ever_replaced(env_file: Path, worker_file: Path) -> None:
    prepare(env_file, worker_file)
    before = env_file.read_text("utf-8"), worker_file.read_text("utf-8")
    assert prepare(env_file, worker_file) == []
    assert (env_file.read_text("utf-8"), worker_file.read_text("utf-8")) == before


@pytest.mark.parametrize("ending", ["", "\n"])
def test_a_file_from_before_the_binance_connection_is_added_to(
    env_file: Path, worker_file: Path, ending: str
) -> None:
    old = f"BOT_ENVIRONMENT=paper\nBOT_DATABASE_URL=postgresql://x\nBOT_SECRET_KEY=abc{ending}"
    env_file.write_text(old, encoding="utf-8")
    assert prepare(env_file, worker_file) == [worker_file, env_file]
    assert env_file.read_text("utf-8").startswith(old)
    assert Settings(_env_file=env_file).secret_key.get_secret_value() == "abc"
    assert prepare(env_file, worker_file) == []


def test_a_lost_worker_file_is_explained_and_not_made_again(
    env_file: Path, worker_file: Path
) -> None:
    prepare(env_file, worker_file)
    before = env_file.read_text("utf-8")
    worker_file.unlink()
    with pytest.raises(LocalEnvError, match="connect Binance once more"):
        prepare(env_file, worker_file)
    assert not worker_file.exists()
    assert env_file.read_text("utf-8") == before

    # What the message says to do works.
    kept = [line for line in before.splitlines() if not line.startswith("BOT_SEALING_PUBLIC_KEY")]
    env_file.write_text("\n".join(kept), encoding="utf-8")
    prepare(env_file, worker_file)
    assert WorkerSettings(_env_file=(env_file, worker_file)).sealing_private_key


def test_keys_that_do_not_belong_together_are_noticed(env_file: Path, worker_file: Path) -> None:
    prepare(env_file, worker_file)
    worker_file.write_text(f"BOT_SEALING_PRIVATE_KEY={new_private_key()}\n", encoding="utf-8")
    with pytest.raises(LocalEnvError, match="do not belong together"):
        prepare(env_file, worker_file)
    worker_file.write_text("", encoding="utf-8")
    with pytest.raises(LocalEnvError, match="has no line that starts with BOT_SEALING_PRIVATE_KEY"):
        prepare(env_file, worker_file)

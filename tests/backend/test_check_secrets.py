"""The check for leaked secrets reads every file, and says so when it cannot."""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Made up, in the form of an AWS key. In two parts, so that the check does not find it here.
KEY = "AKIA" + "Q7ZP4M2XW9RT6BND"


def check(folder: Path) -> tuple[int, list[str]]:
    """Runs the check on a repository of its own, the way the Git hook does."""
    (folder / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "check_secrets.py", folder / "scripts")
    subprocess.run(["git", "init", "--quiet"], cwd=folder, check=True)  # noqa: S607
    result = subprocess.run(
        [sys.executable, "scripts/check_secrets.py"],
        cwd=folder,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=False,
    )
    return result.returncode, result.stdout.splitlines()


def test_a_key_is_found_in_every_kind_of_file(tmp_path: Path) -> None:
    ours = subprocess.check_output(["git", "ls-files"], cwd=ROOT, encoding="utf-8")  # noqa: S607
    names = {f"file{Path(name).suffix}" for name in ours.splitlines()}
    assert {"file.py", "file.tsx", "file.css", "file.svg"} <= names
    for name in names:
        # Windows cannot read a curly quote in its own encoding.
        (tmp_path / name).write_text(f"“Special” characters\n{KEY}\n", encoding="utf-8")
    assert check(tmp_path) == (1, [f"{name}:2: AWS Access Key" for name in sorted(names)])


def test_a_file_that_cannot_be_read_is_reported(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text(KEY, encoding="utf-16")
    (tmp_path / "picture.png").write_bytes(b"\x89PNG\r\n")
    assert check(tmp_path) == (1, ["notes.txt: cannot be checked, because it is not UTF-8 text"])


def test_a_line_can_be_allowed(tmp_path: Path) -> None:
    line = f'example = "{KEY}"  # pragma: allowlist secret\n'
    (tmp_path / "file.py").write_text(line, encoding="utf-8")
    assert check(tmp_path) == (0, ["No secrets in 2 files."])

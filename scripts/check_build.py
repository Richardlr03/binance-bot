"""Builds the dashboard and makes sure that no made-up figures are in it."""

import shutil
import subprocess
import sys
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
# Words that only the design preview and the browser tests use.
MADE_UP = [b"Example figures", b"design-preview", b"0.00001184", b"browser-test"]


def main() -> int:
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        print("pnpm is not installed.")
        return 1
    if subprocess.run([pnpm, "build"], cwd=FRONTEND, check=False).returncode != 0:
        return 1
    files = [file for file in (FRONTEND / "dist").rglob("*") if file.is_file()]
    if not any(file.suffix == ".js" for file in files):
        print("The build made no scripts.")
        return 1
    found = [
        f"{file.relative_to(FRONTEND)} contains {word.decode()}"
        for file in files
        for word in MADE_UP
        if word in file.read_bytes()
    ]
    print("\n".join(found) or "No made-up figures in the build.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())

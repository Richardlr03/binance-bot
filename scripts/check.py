"""Runs every check: style, types, tests, leaked secrets and the browser tests.

    pnpm check          everything, as before a commit
    pnpm check --quick  leaves out the browser tests

Checks that do not depend on each other run at the same time. Only failures are printed in full.
"""

import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    "deploy/local/.env",
    "-f",
    "deploy/local/compose.yaml",
]

type Check = tuple[str, list[str], Path]

# The slow tests in parts of about the same length, so that they can run next to each other.
PARTS = {
    "sync": ["sync"],
    "figures": ["figures"],
    "pages": ["performance", "activity"],
    "Demo Trading": ["demo"],
    "the engine": ["engine", "engine_program"],
    "unclear answers": ["engine_answers"],
    "failures": ["engine_failures"],
    "random stories": ["engine_stories"],
    "strategy files": ["strategies"],
    "limits": ["sizing"],
    "shorts": ["engine_shorts"],
    "the bot's pages": ["bot_api"],
}
SLOW = {part: [f"tests/backend/test_{name}.py" for name in names] for part, names in PARTS.items()}
TOGETHER: list[Check] = [
    ("Python style", ["ruff", "check", "."], ROOT),
    ("Python layout", ["ruff", "format", "--check", "."], ROOT),
    ("Python types", ["mypy"], ROOT),
    *((f"Python tests, {part}", ["pytest", *files], ROOT) for part, files in SLOW.items()),
    (
        "Python tests, the rest",
        ["pytest", *(f"--ignore={file}" for files in SLOW.values() for file in files)],
        ROOT,
    ),
    ("Leaked secrets", ["python", "scripts/check_secrets.py"], ROOT),
    ("Dashboard style", ["pnpm", "lint"], FRONTEND),
    ("Dashboard types", ["pnpm", "types"], FRONTEND),
    ("Dashboard tests", ["pnpm", "test"], FRONTEND),
    ("Dashboard build", ["python", "scripts/check_build.py"], ROOT),
]
# These need the computer to themselves, because they wait for a real browser.
AFTERWARDS: list[Check] = [("Browser tests", ["pnpm", "e2e"], FRONTEND)]


def run(command: list[str], folder: Path) -> subprocess.CompletedProcess[str]:
    # Finds pnpm.cmd on Windows, which cannot be started by its short name.
    program = shutil.which(command[0])
    if program is None:
        return subprocess.CompletedProcess(command, 127, f"{command[0]} is not installed.")
    return subprocess.run(
        [program, *command[1:]],
        cwd=folder,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def run_check(check: Check) -> bool:
    name, command, folder = check
    started = time.monotonic()
    result = run(command, folder)
    passed = result.returncode == 0
    print(
        f"{'ok  ' if passed else 'FAIL'}  {name} ({time.monotonic() - started:.0f} s)", flush=True
    )
    if not passed:
        print(result.stdout, flush=True)
    return passed


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    checks = TOGETHER if "--quick" in sys.argv else TOGETHER + AFTERWARDS
    database = run([*COMPOSE, "up", "-d", "--wait", "test-db"], ROOT)
    if database.returncode != 0:
        print("The test database did not start. Is Docker running?\n", database.stdout)
        return 1
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            running = [pool.submit(run_check, check) for check in TOGETHER]
            results = [done.result() for done in as_completed(running)]
        results += [run_check(check) for check in checks if check in AFTERWARDS]
    finally:
        # It holds nothing worth keeping, and gives its memory back.
        run([*COMPOSE, "rm", "--stop", "--force", "test-db"], ROOT)
    failed = results.count(False)
    print("Everything passed." if not failed else f"{failed} of {len(results)} checks failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

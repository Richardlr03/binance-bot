"""Looks for passwords and keys in every file that Git would store.

A line that only looks like a secret can end with the comment "pragma: allowlist secret".
"""

import re
import subprocess
import sys
from pathlib import Path

from detect_secrets.core.secrets_collection import SecretsCollection
from detect_secrets.settings import transient_settings

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = "pragma: allowlist secret"
# Lock files are full of checksums, which look exactly like keys.
SKIPPED = {"uv.lock", "pnpm-lock.yaml"}
# Everything else has to be text, so that it can be checked.
PICTURES_AND_FONTS = {".ico", ".jpg", ".png", ".webp", ".woff2"}
FORBIDDEN = re.compile(r"(^|/)\.env($|\.(?!example$))|\.(pem|key)$")
# Binance keys and HMAC secrets are 64 letters and digits. Checksums only use 0-9 and a-f.
BINANCE_KEY = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]*[G-Zg-z])[A-Za-z0-9]{64}(?![A-Za-z0-9])")
DETECTORS: list[dict[str, str | float]] = [
    {"name": "PrivateKeyDetector"},
    {"name": "BasicAuthDetector"},
    {"name": "AWSKeyDetector"},
    {"name": "GitHubTokenDetector"},
    {"name": "JwtTokenDetector"},
    {"name": "SlackDetector"},
    {"name": "Base64HighEntropyString", "limit": 4.5},
    {"name": "HexHighEntropyString", "limit": 3.0},
]
# Flags every line like password = "...". Tests are full of those, with made-up values.
NAMED_VALUES: dict[str, str | float] = {"name": "KeywordDetector"}
TEST_FOLDERS = ("tests/", "frontend/e2e/")
# With these, detect-secrets leaves out files because of their name, such as .css and .svg.
LEAVE_OUT_BY_NAME = [
    "detect_secrets.filters.heuristic.is_lock_file",
    "detect_secrets.filters.heuristic.is_non_text_file",
    "detect_secrets.filters.heuristic.is_swagger_file",
]


def files_for_git() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return sorted(name for name in listed.split("\0") if name and (ROOT / name).is_file())


def problems_in(name: str) -> list[str]:
    if FORBIDDEN.search(name):
        return [f"{name}: this kind of file must never be stored in Git"]
    if Path(name).name in SKIPPED:
        return []
    try:
        lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        if Path(name).suffix in PICTURES_AND_FONTS:
            return []
        return [f"{name}: cannot be checked, because it is not UTF-8 text"]
    found = {
        number: "looks like a Binance key"
        for number, line in enumerate(lines, start=1)
        if BINANCE_KEY.search(line)
    }
    secrets = SecretsCollection(root=str(ROOT))
    detectors = DETECTORS if name.startswith(TEST_FOLDERS) else [*DETECTORS, NAMED_VALUES]
    with transient_settings({"plugins_used": detectors}) as settings:
        settings.disable_filters(*LEAVE_OUT_BY_NAME)
        secrets.scan_file(name)
    found.update({secret.line_number: secret.type for _, secret in secrets})
    return [
        f"{name}:{number}: {reason}"
        for number, reason in sorted(found.items())
        if ALLOWED not in lines[number - 1]
    ]


def main() -> int:
    if not sys.flags.utf8_mode:
        # Otherwise detect-secrets uses the encoding of Windows, and leaves out every file that it
        # cannot read that way, without a word.
        again = [sys.executable, "-X", "utf8", __file__]
        return subprocess.run(again, check=False).returncode
    names = files_for_git()
    problems = [problem for name in names for problem in problems_in(name)]
    print("\n".join(problems) or f"No secrets in {len(names)} files.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

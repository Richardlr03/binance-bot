"""Log output, with secrets removed as a second line of defence.

The first line of defence is never logging a secret at all: settings and passwords are held in
SecretStr, which prints as asterisks.
"""

import logging
import re
import sys

HIDDEN = "[hidden]"

_PATTERNS = [
    # A password inside a database address.
    (re.compile(r"(?P<keep>://[^:/@\s]+:)[^@\s]+(?=@)"), rf"\g<keep>{HIDDEN}"),
    # Named values such as "password=..." or "signature": "...".
    (
        re.compile(
            r"(?P<keep>(?:password|secret|token|signature|api[-_]?key|cookie|totp)"
            r"\w*[\"']?\s*[=:]\s*[\"']?)[^\s\"'&,;}]+",
            re.IGNORECASE,
        ),
        rf"\g<keep>{HIDDEN}",
    ),
    # Binance keys and secrets are 64 letters and digits.
    (re.compile(r"\b[A-Za-z0-9]{64}\b"), HIDDEN),
]


def hide_secrets(message: str) -> str:
    for pattern, replacement in _PATTERNS:
        message = pattern.sub(replacement, message)
    return message


class SafeFormatter(logging.Formatter):
    """Cleans the finished line, so error traces are covered as well."""

    def format(self, record: logging.LogRecord) -> str:
        return hide_secrets(super().format(record))


def set_up_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)

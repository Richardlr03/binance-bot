"""Your strategies folder: which files are in it, and exactly which code. Runs nothing."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

_USABLE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,59}")
LARGEST = 1_000_000


@dataclass(frozen=True)
class Sources:
    """All files as they were at one moment. Two are equal when nothing changed."""

    strategies: Mapping[str, bytes]
    # Files that start with _ hold code that several strategies share.
    helpers: Mapping[str, bytes]
    # Files that cannot be a strategy, and why.
    unusable: Mapping[str, str]

    def code_hash(self, name: str) -> str:
        """Changes with the file itself and with every helper file."""
        code = sha256()
        for part in (
            name,
            self.strategies[name],
            *(x for item in self.helpers.items() for x in item),
        ):
            data = part.encode() if isinstance(part, str) else part
            code.update(len(data).to_bytes(8) + data)
        return code.hexdigest()


def read_folder(folder: Path) -> Sources:
    strategies: dict[str, bytes] = {}
    helpers: dict[str, bytes] = {}
    unusable: dict[str, str] = {}
    for file in sorted(folder.glob("*.py")) if folder.is_dir() else []:
        name = file.stem
        try:
            if not _USABLE.fullmatch(name.removeprefix("_")):
                raise ValueError("Rename this file. Only letters, digits and _ are possible.")
            code = file.read_bytes()
            if len(code) > LARGEST:
                raise ValueError("This file is larger than 1 MB.")
        except ValueError as error:
            unusable[name] = str(error)
        except OSError:
            unusable[name] = "This file cannot be read."
        else:
            (helpers if name.startswith("_") else strategies)[name] = code
    return Sources(strategies, helpers, unusable)

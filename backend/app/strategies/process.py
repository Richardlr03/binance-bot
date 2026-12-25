"""The engine's side of the process that runs your strategies.

A strategy that takes too long is ended together with that process, and a new one is started for the
next run.
"""

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, SimpleQueue
from typing import Any

from pydantic import ValidationError

from app.binance.answers import storable
from app.strategies.files import Sources, read_folder
from app.strategies.interface import DataNeeded, Snapshot
from app.strategies.wire import Answer, needs, signals, snapshots

# Starting Python and loading a file can take a while, such as when it uses a large library.
TIME_TO_LOAD = 60.0
# Everything else stays with the engine, such as the settings and the way to the database.
_PASSED_ON = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "HOME", "USERPROFILE", "LANG", "TZ")


class StrategyProblem(Exception):
    """A strategy could not answer. The message explains it to you."""


class Stopping(Exception):
    """The engine is being stopped."""


@dataclass(frozen=True)
class FoundFile:
    name: str
    code_hash: str | None
    description: str | None = None
    fields: list[dict[str, Any]] | None = None
    # Why it cannot be used.
    error: str | None = None


class StrategyProcess:
    def __init__(
        self, folder: Path, time_limit: float, stopping: threading.Event | None = None
    ) -> None:
        self._folder = folder
        self._time_limit = time_limit
        self._stopping = stopping or threading.Event()
        self._sources: Sources | None = None
        self._process: subprocess.Popen[str] | None = None
        self._answers: SimpleQueue[str | None] = SimpleQueue()

    def sources(self) -> Sources:
        """What is in the folder now. Reads the files, and runs nothing."""
        return read_folder(self._folder)

    def describe(self, name: str, code_hash: str) -> FoundFile:
        try:
            request = {"do": "describe", "file": name, "hash": code_hash}
            answer = self._ask(request, TIME_TO_LOAD)
        except StrategyProblem as problem:
            return FoundFile(name, code_hash, error=str(problem))
        return FoundFile(name, code_hash, answer["description"], answer["fields"])

    def needs(self, name: str, code_hash: str, params: dict[str, Any]) -> DataNeeded:
        request = {"do": "needs", "file": name, "hash": code_hash, "params": params}
        return needs.validate_python(self._ask(request))

    def evaluate(
        self,
        name: str,
        code_hash: str,
        params: dict[str, Any],
        snapshot: Snapshot,
        memory: dict[str, Any],
    ) -> Answer:
        answer = self._ask(
            {
                "do": "evaluate",
                "file": name,
                "hash": code_hash,
                "params": params,
                "snapshot": snapshots.dump_python(snapshot, mode="json"),
                "memory": memory,
            }
        )
        try:
            return Answer(signals.validate_python(answer["signals"]), answer["memory"])
        except ValidationError:
            raise StrategyProblem("The answer of the strategy cannot be read.") from None

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait()
        for pipe in (process.stdin, process.stdout):
            if pipe is not None:
                pipe.close()

    def _ask(self, request: dict[str, Any], time_limit: float | None = None) -> dict[str, Any]:
        process = self._ready()
        assert process.stdin is not None  # noqa: S101
        try:
            process.stdin.write(json.dumps(request) + "\n")
            process.stdin.flush()
            line = self._wait_for_answer(time_limit or self._time_limit)
        except OSError:
            line = None
        except (StrategyProblem, Stopping):
            self.close()
            raise
        if line is None:
            code = process.wait()
            self.close()
            raise StrategyProblem(f"The program that runs your strategies crashed (code {code}).")
        answer: dict[str, Any] = storable(json.loads(line))
        if "problem" in answer:
            raise StrategyProblem(answer["problem"])
        found: dict[str, Any] = answer["answer"]
        return found

    def _wait_for_answer(self, time_limit: float) -> str | None:
        until = time.monotonic() + time_limit
        while time.monotonic() < until:
            try:
                # In short steps, so that the engine can be stopped in the meantime.
                return self._answers.get(timeout=0.2)
            except Empty:
                if self._stopping.is_set():
                    raise Stopping from None
        raise StrategyProblem(f"It took longer than {time_limit:g} seconds, so it was ended.")

    def _ready(self) -> subprocess.Popen[str]:
        """The process with the code that is in the folder now."""
        sources = self.sources()
        if self._process is not None and (
            sources != self._sources or self._process.poll() is not None
        ):
            self.close()
        if self._process is None:
            self._process = self._start()
            self._sources = sources
            try:
                started = self._wait_for_answer(TIME_TO_LOAD) is not None
            except (StrategyProblem, Stopping):
                self.close()
                raise
            if not started:
                self.close()
                raise StrategyProblem("The program that runs your strategies does not start.")
        return self._process

    def _start(self) -> subprocess.Popen[str]:
        python, launcher = sys.executable, {}
        if sys.platform == "win32":
            # The one in .venv only starts the real one, which would live on when it is ended.
            python = sys._base_executable  # type: ignore[attr-defined]
            launcher = {"__PYVENV_LAUNCHER__": sys.executable}
        environment = {name: os.environ[name] for name in _PASSED_ON if name in os.environ}
        process = subprocess.Popen(  # noqa: S603
            [python, "-I", "-X", "utf8", "-m", "app.strategies.host", str(self._folder)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=environment | launcher,
        )
        answers = self._answers = SimpleQueue()

        def listen() -> None:
            assert process.stdout is not None  # noqa: S101
            try:
                for line in process.stdout:
                    answers.put(line)
            except (OSError, ValueError):
                pass
            answers.put(None)

        threading.Thread(target=listen, daemon=True).start()
        return process

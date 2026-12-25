"""Runs your strategies, in a process of its own. process.py starts it and talks to it.

It gets no keys, no database and no settings. Every request is one line of JSON, and so is every
answer. What a strategy prints appears in the terminal of the engine.
"""

import json
import os
import signal
import sys
import threading
import traceback
from collections.abc import Sequence
from dataclasses import fields
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec, spec_from_loader
from inspect import cleandoc, isabstract
from pathlib import Path
from queue import SimpleQueue
from types import ModuleType
from typing import Any

from pydantic import ValidationError

from app.strategies.fields import CannotShow, describe
from app.strategies.files import Sources, read_folder
from app.strategies.interface import (
    DataNeeded,
    Signal,
    Snapshot,
    Strategy,
    StrategyContext,
    in_one_answer,
)
from app.strategies.wire import (
    LARGEST_MEMORY,
    LONGEST_REASON,
    needs,
    pack,
    shown,
    signals,
    snapshots,
    unpack,
)

LONGEST_ERROR = 600


class Problem(Exception):
    """Something about a strategy that the message explains to you."""


class _FromFolder(MetaPathFinder, Loader):
    """Loads exactly the code that was read, so what runs is always what you accepted."""

    def __init__(self, folder: Path, sources: Sources) -> None:
        self._files = {
            **{name: (folder / f"{name}.py", code) for name, code in sources.helpers.items()},
            **{
                _module(name): (folder / f"{name}.py", code)
                for name, code in sources.strategies.items()
            },
        }

    def find_spec(
        self, fullname: str, path: Sequence[str] | None, target: ModuleType | None = None
    ) -> ModuleSpec | None:
        if fullname not in self._files:
            return None
        return spec_from_loader(fullname, self, origin=str(self._files[fullname][0]))

    def exec_module(self, module: ModuleType) -> None:
        file, code = self._files[module.__name__]
        exec(compile(code, str(file), "exec"), module.__dict__)  # noqa: S102


def _module(name: str) -> str:
    # So that a file called json.py does not replace Python's own json.
    return f"strategy_{name}"


class Host:
    def __init__(self, folder: Path) -> None:
        self._folder = folder.resolve()
        self._sources = read_folder(folder)
        self._finder = _FromFolder(self._folder, self._sources)
        self._loaded: dict[str, type[Strategy]] = {}
        sys.meta_path.insert(0, self._finder)

    def answer(self, request: dict[str, Any]) -> dict[str, Any]:
        name = request["file"]
        try:
            return {"answer": self._do(name, request)}
        except Problem as problem:
            return {"problem": str(problem)}
        except (KeyboardInterrupt, MemoryError):
            raise
        except BaseException as error:
            # Everything that a strategy can do wrong, also leaving with sys.exit().
            traceback.print_exc()
            return {"problem": self._explain(error)}

    def _do(self, name: str, request: dict[str, Any]) -> dict[str, Any]:
        if name not in self._sources.strategies:
            raise Problem(f"There is no file {name}.py in the strategies folder.")
        if request["hash"] != self._sources.code_hash(name):
            raise Problem(f"{name}.py was changed just now.")
        strategy = self._load(name)
        if request["do"] == "describe":
            return _describe(strategy)
        try:
            params = strategy.Params.model_validate(request["params"])
        except ValidationError as error:
            raise Problem(f"The settings do not fit. {_problems(error)}") from None
        if request["do"] == "needs":
            data = strategy().data_needed(params)
            if not isinstance(data, DataNeeded):
                raise Problem("data_needed() must return DataNeeded(...).")
            needed: dict[str, Any] = needs.dump_python(data, mode="json")
            return needed
        snapshot = snapshots.validate_python(request["snapshot"])
        memory = unpack(request["memory"])
        context = StrategyContext(
            **{part.name: getattr(snapshot, part.name) for part in fields(Snapshot)},
            params=params,
            memory=memory,
        )
        answer = strategy().evaluate(context)
        try:
            given = in_one_answer(answer)
        except ValueError as problem:
            raise Problem(str(problem)) from None
        packed = pack(memory)
        if len(json.dumps(packed)) > LARGEST_MEMORY:
            raise Problem(f"ctx.memory is larger than {LARGEST_MEMORY} characters.")
        return {"signals": [_as_json(signal) for signal in given], "memory": packed}

    def _load(self, name: str) -> type[Strategy]:
        if name not in self._loaded:
            spec = self._finder.find_spec(_module(name), None)
            assert spec is not None  # noqa: S101
            module = module_from_spec(spec)
            sys.modules[_module(name)] = module
            self._finder.exec_module(module)
            found = [
                thing
                for thing in vars(module).values()
                if isinstance(thing, type)
                and issubclass(thing, Strategy)
                and thing.__module__ == module.__name__
                and not isabstract(thing)
            ]
            if len(found) != 1:
                many = "There is no" if not found else "There is more than one"
                raise Problem(f"{many} complete strategy class in {name}.py. It needs exactly one.")
            self._loaded[name] = found[0]
        return self._loaded[name]

    def _explain(self, error: BaseException) -> str:
        """Such as: ZeroDivisionError: division by zero (my_strategy.py, line 14)"""
        text = _problems(error) if isinstance(error, ValidationError) else str(error)
        text = f"{type(error).__name__}: {text}"[:LONGEST_ERROR]
        if isinstance(error, SyntaxError) and error.filename:
            return f"{text.partition(' (')[0]} ({Path(error.filename).name}, line {error.lineno})"
        for step in reversed(traceback.extract_tb(error.__traceback__)):
            if Path(step.filename).parent == self._folder:
                return f"{text} ({Path(step.filename).name}, line {step.lineno})"
        return text


def _as_json(signal: Signal) -> dict[str, Any]:
    packed: list[dict[str, Any]] = signals.dump_python(
        (signal,), mode="json", exclude={"__all__": {"indicators"}}
    )
    return packed[0] | {
        "reason": signal.reason[:LONGEST_REASON],
        "indicators": shown(signal.indicators),
    }


def _describe(strategy: type[Strategy]) -> dict[str, Any]:
    try:
        found = describe(strategy.Params)
    except CannotShow as error:
        raise Problem(str(error)) from None
    about = strategy.__dict__.get("__doc__") or sys.modules[strategy.__module__].__doc__ or ""
    return {
        "description": cleandoc(about)[:2000] or None,
        "fields": [field.model_dump(mode="json") for field in found],
    }


def _problems(error: ValidationError) -> str:
    return " ".join(
        f"{'.'.join(str(part) for part in problem['loc']) or 'All together'}: {problem['msg']}."
        for problem in error.errors(include_url=False)
    )


def main() -> None:
    # The engine ends this process. Ctrl+C in its terminal also arrives here.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    # From here on, whatever a strategy prints goes to the terminal, and not between the answers.
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    requests: SimpleQueue[str] = SimpleQueue()

    def listen() -> None:
        for line in sys.stdin:
            requests.put(line)
        # The engine is gone. Also ends a strategy that never does.
        os._exit(0)

    threading.Thread(target=listen, daemon=True).start()
    host = Host(Path(sys.argv[1]))
    answer: dict[str, Any] = {"answer": "ready"}
    while True:
        answers.write(json.dumps(answer) + "\n")
        answers.flush()
        answer = host.answer(json.loads(requests.get()))


if __name__ == "__main__":
    main()

"""Strategy files: how they are found and run, and that their mistakes stay with them."""

import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic import Field

from app.core.forms import WrongValues
from app.strategies import OpenPosition, Signal, StrategyParams
from app.strategies.fields import CannotShow, check_values, describe
from app.strategies.files import read_folder
from app.strategies.interface import INTERVALS, Candle, DataNeeded, Price, Snapshot, length
from app.strategies.process import FoundFile, Stopping, StrategyProblem, StrategyProcess
from app.strategies.wire import Answer

NOW = datetime(2026, 3, 2, 9, tzinfo=UTC)
SNAPSHOT = Snapshot(
    symbol="BTCUSDT",
    time=NOW,
    candles=(
        Candle(
            NOW - timedelta(hours=1),
            Decimal("48000.10"),
            Decimal(48100),
            Decimal(47900),
            Decimal("48050.123456789012345678"),
            Decimal("12.5"),
        ),
    ),
    price=Price(Decimal("48049.99"), Decimal(48050), Decimal(48050), 0.4),
    open_positions=(
        OpenPosition(7, "long", Decimal(47000), Decimal("0.01"), NOW, Decimal(45000), None),
        OpenPosition(8, "short", Decimal(49000), Decimal("0.02"), NOW, Decimal(51000), None),
    ),
    cash_available=Decimal("1234.56"),
    coins_available=Decimal(2),
)
START = """
from decimal import Decimal
from app.strategies import DataNeeded, Signal, Strategy, StrategyParams
"""
HOLDS = """
class Holds(Strategy):
    def evaluate(self, ctx):
        return Signal.hold("nothing to do")
"""

# What is in the file, and what the page says about it.
UNUSABLE: list[tuple[str, str]] = [
    ("", "There is no complete strategy class in {name}.py. It needs exactly one."),
    (START, "There is no complete strategy class in {name}.py. It needs exactly one."),
    (
        START + "class Half(Strategy):\n    pass\n",
        "There is no complete strategy class in {name}.py. It needs exactly one.",
    ),
    (
        START + HOLDS + HOLDS.replace("Holds", "Second"),
        "There is more than one complete strategy class in {name}.py. It needs exactly one.",
    ),
    ("x = 1\ny = = 2\n", "SyntaxError: invalid syntax ({name}.py, line 2)"),
    (
        "x = 1\nimport nowhere",
        "ModuleNotFoundError: No module named 'nowhere' ({name}.py, line 2)",
    ),
    ("x = 1 / 0", "ZeroDivisionError: division by zero ({name}.py, line 1)"),
    ("raise SystemExit(3)", "SystemExit: 3 ({name}.py, line 1)"),
]
# What `evaluate` does, and how that is explained.
MISTAKES: list[tuple[str, str]] = [
    ("return None", "evaluate() must return Signal.hold(...), .open_long(...), .open_short(...)"),
    ("return [Signal.hold('x'), 'y']", "or .close(...), or a list of them."),
    ("return []", 'To do nothing, return Signal.hold("why").'),
    ("return [Signal.hold('x')] * 2", "Signal.hold(...) cannot be in one list with other signals."),
    ("return [Signal.open_long('x')] * 51", "cannot return more than 50 signals."),
    (
        "return [Signal.close('x', 7, 0.5), Signal.close('x', ctx.longs[0])]",
        "evaluate() cannot close the same position twice in one list.",
    ),
    ("return Signal.hold('')", "ValueError: Give a reason"),
    ("return Signal.open_long('x', stop_loss=-1)", "ValueError: stop_loss must be more than 0."),
    ("return Signal.open_long('x', stop_loss=float('nan'))", "stop_loss must be more than 0."),
    ("return Signal.open_short('x', take_profit='low')", "take_profit must be a number."),
    ("return Signal.close('x')", "missing 1 required positional argument: 'position'"),
    ("return Signal.close('x', ctx.longs)", "position must be an open position"),
    ("return Signal.close('x', True)", "position must be an open position"),
    ("return Signal.close('x', 7, fraction=1.01)", "fraction cannot be more than 1"),
    ("return Signal.close('x', 7, fraction=0)", "fraction must be more than 0"),
    ("ctx.memory['x'] = {1, 2}\nreturn Signal.hold('x')", "ctx.memory can keep numbers"),
    ("ctx.memory['x'] = 1 / 3e-320 * 9\nreturn Signal.hold('x')", "ctx.memory cannot keep inf"),
    ("ctx.memory['x'] = 'x' * 200_000\nreturn Signal.hold('x')", "ctx.memory is larger than"),
    ("ctx.symbol = 'ETHUSDT'\nreturn Signal.hold('x')", "FrozenInstanceError"),
    ("\n\nreturn ctx.nothing", "has no attribute 'nothing' (run{number}.py, line "),
    ("return Signal.hold(f'{ctx.price.bid * 0.5}')", "TypeError"),
    ("import sys\nsys.exit('bye')", "SystemExit: bye"),
    ("import os\nos._exit(9)", "The program that runs your strategies crashed (code 9)."),
]


def only(answer: Answer) -> Signal:
    [signal] = answer.signals
    return signal


class Folder:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.stopping = threading.Event()
        # Short, but long enough for a computer that is busy with other tests.
        self.process = StrategyProcess(path, time_limit=5, stopping=self.stopping)

    def write(self, name: str, code: str) -> None:
        (self.path / f"{name}.py").write_text(textwrap.dedent(code), encoding="utf-8")

    def evaluates(self, body: str, name: str = "mine", top: str = "") -> str:
        """A strategy file whose `evaluate` has this body. Returns its hash."""
        lines = textwrap.indent(textwrap.dedent(body).strip("\n"), " " * 8)
        self.write(
            name, f"{START}\n{top}\nclass Mine(Strategy):\n    def evaluate(self, ctx):\n{lines}\n"
        )
        return self.process.sources().code_hash(name)

    def run_file(self, name: str) -> Any:
        code_hash = self.process.sources().code_hash(name)
        return self.process.evaluate(name, code_hash, {}, SNAPSHOT, {})

    def look(self, name: str = "mine") -> FoundFile:
        return self.process.describe(name, self.process.sources().code_hash(name))

    def run(self, body: str, memory: dict[str, Any] | None = None, top: str = "") -> Any:
        code_hash = self.evaluates(body, top=top)
        return self.process.evaluate("mine", code_hash, {}, SNAPSHOT, memory or {})

    def problem(self, body: str, top: str = "") -> str:
        with pytest.raises(StrategyProblem) as caught:
            self.run(body, top=top)
        return str(caught.value)


@pytest.fixture
def folder(tmp_path: Path) -> Iterator[Folder]:
    folder = Folder(tmp_path)
    yield folder
    folder.process.close()


@pytest.fixture(scope="module")
def full_of_mistakes(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Folder]:
    """Every file with a mistake at once. They share one process, as they do in the engine."""
    folder = Folder(tmp_path_factory.mktemp("strategies"))
    folder.write("fine", START + HOLDS)
    for number, (code, _) in enumerate(UNUSABLE):
        folder.write(f"file{number}", code)
    for number, (body, _) in enumerate(MISTAKES):
        folder.evaluates(body, name=f"run{number}")
    yield folder
    folder.process.close()


# --- Finding files ---


def test_what_is_in_the_folder(folder: Folder) -> None:
    folder.write("mine", START + HOLDS)
    folder.write("_shared", "x = 1")
    folder.write("my-strategy", HOLDS)
    (folder.path / "README.md").write_text("not a strategy", encoding="utf-8")
    sources = folder.process.sources()
    assert set(sources.strategies) == {"mine"}
    assert set(sources.helpers) == {"_shared"}
    assert sources.unusable == {
        "my-strategy": "Rename this file. Only letters, digits and _ are possible."
    }


def test_a_folder_that_does_not_exist_is_empty(tmp_path: Path) -> None:
    assert not read_folder(tmp_path / "nowhere").strategies


def test_the_hash_changes_with_the_code_and_with_shared_files(folder: Folder) -> None:
    def code_hash() -> str:
        return folder.process.sources().code_hash("mine")

    folder.write("mine", START + HOLDS)
    folder.write("other", START + HOLDS)
    first = code_hash()
    assert folder.process.sources().code_hash("other") != first
    folder.write("other", START)
    assert code_hash() == first
    folder.write("_shared", "x = 1")
    second = code_hash()
    folder.write("_shared", "x = 2")
    third = code_hash()
    folder.write("mine", START + HOLDS + "\n")
    assert len({first, second, third, code_hash()}) == 4


def test_a_strategy_and_its_settings(folder: Folder) -> None:
    folder.write(
        "mine",
        f'''{START}
class Dips(Strategy):
    """Buys after a fall.

    Sells after a rise.
    """

    class Params(StrategyParams):
        lookback: int
        fall: Decimal = Decimal("0.03")

    def data_needed(self, params):
        return DataNeeded(candles="4h", count=params.lookback)

    def evaluate(self, ctx):
        return Signal.hold(f"{{ctx.params.lookback}} {{ctx.params.fall}}")
''',
    )
    found = folder.look()
    assert found.error is None
    assert found.description == "Buys after a fall.\n\nSells after a rise."
    assert [field["name"] for field in found.fields or []] == ["lookback", "fall"]
    assert found.code_hash is not None
    needed = folder.process.needs("mine", found.code_hash, {"lookback": 30})
    assert needed == DataNeeded("4h", 30)
    values = {"lookback": 30, "fall": "0.0500"}
    answer = folder.process.evaluate("mine", found.code_hash, values, SNAPSHOT, {})
    assert only(answer).reason == "30 0.0500"
    with pytest.raises(StrategyProblem, match=r"settings do not fit\. lookback: Field required"):
        folder.process.needs("mine", found.code_hash, {})


def test_a_strategy_without_settings_or_candles(folder: Folder) -> None:
    folder.write("mine", START + HOLDS)
    found = folder.look()
    assert (found.fields, found.description, found.error) == ([], None, None)
    assert folder.process.needs("mine", found.code_hash or "", {}) == DataNeeded()


def test_shared_code_comes_from_the_folder(folder: Folder) -> None:
    folder.write("_shared", "from decimal import Decimal\nHALF = Decimal('0.5')")
    # Also when it has the name of something else.
    folder.write("json", START + HOLDS)
    body = "return Signal.close('half', ctx.longs[0], fraction=HALF)"
    answer = folder.run(body, top="from _shared import HALF")
    assert only(answer).fraction == Decimal("0.5")
    assert folder.look("json").error is None


@pytest.mark.parametrize("number", range(len(UNUSABLE)))
def test_a_file_that_cannot_be_used(full_of_mistakes: Folder, number: int) -> None:
    name = f"file{number}"
    assert full_of_mistakes.look(name).error == UNUSABLE[number][1].format(name=name)
    # The others are not affected.
    assert full_of_mistakes.look("fine").error is None


# --- Running ---


def test_what_a_strategy_sees_is_exact(folder: Folder) -> None:
    answer = folder.run(
        """
        [candle], [long], [short] = ctx.candles, ctx.longs, ctx.shorts
        assert ctx.open_positions == (long, short)
        seen = [ctx.symbol, ctx.time.isoformat(), candle.close, candle.open_time.isoformat(),
                ctx.price.bid, ctx.price.ask, ctx.price.last, ctx.price.age,
                long.id, long.side, long.price, long.quantity, long.stop_loss, long.take_profit,
                short.id, short.side, ctx.cash_available, ctx.coins_available]
        return Signal.hold(" ".join(str(value) for value in seen))
        """
    )
    assert only(answer).reason == (
        "BTCUSDT 2026-03-02T09:00:00+00:00 48050.123456789012345678 2026-03-02T08:00:00+00:00 "
        "48049.99 48050 48050 0.4 7 long 47000 0.01 45000 None 8 short 1234.56 2"
    )


def test_numbers_come_without_zeros_at_the_end(folder: Folder) -> None:
    """The database keeps 18 decimals, and a strategy may write a price in its reason."""
    [candle] = SNAPSHOT.candles
    long = replace(
        SNAPSHOT,
        candles=(replace(candle, high=Decimal("48100.500000000000000000")),),
        cash_available=Decimal("0E-18"),
        coins_available=Decimal("12345678901234567890.123456789012345678"),
    )
    code_hash = folder.evaluates(
        """
        seen = [ctx.candles[0].high, ctx.cash_available, ctx.coins_available]
        return Signal.hold(" ".join(str(value) for value in seen),
                           indicators={"limit": Decimal(1200).normalize()})
        """
    )
    signal = only(folder.process.evaluate("mine", code_hash, {}, long, {}))
    assert signal.reason == "48100.5 0 12345678901234567890.123456789012345678"
    assert signal.indicators == {"limit": "1200"}


def test_every_kind_of_signal(folder: Folder) -> None:
    long = only(
        folder.run(
            "return Signal.open_long('up', stop_loss=ctx.price.bid * Decimal('0.9'),"
            " take_profit=60000.5, indicators={'rsi': 28.123, 'trend': True, 'none': None})"
        )
    )
    assert long == Signal(
        "open long",
        "up",
        stop_loss=Decimal("43244.991"),
        take_profit=Decimal("60000.5"),
        indicators={"rsi": "28.123", "trend": True, "none": None},
    )
    short = only(folder.run("return Signal.open_short('down', stop_loss=50000)"))
    assert short == Signal("open short", "down", stop_loss=Decimal(50000))
    close = only(folder.run("return Signal.close('enough', ctx.shorts[0])"))
    assert close == Signal("close", "enough", position=8, fraction=Decimal(1))
    part = only(folder.run("return Signal.close('some', 9, fraction=0.25)"))
    assert (part.position, part.fraction) == (9, Decimal("0.25"))


def test_several_signals_stay_in_their_order(folder: Folder) -> None:
    """Such as closing a long and opening a short in the same run."""
    answer = folder.run(
        """
        closing = [Signal.close(f"close {each.id}", each) for each in ctx.open_positions]
        return (*closing, Signal.open_short("falls", stop_loss=50000, indicators={"a": 1}))
        """
    )
    assert [(signal.kind, signal.reason) for signal in answer.signals] == [
        ("close", "close 7"),
        ("close", "close 8"),
        ("open short", "falls"),
    ]
    assert answer.signals[2].indicators == {"a": "1"}


def test_memory_comes_back_exactly(folder: Folder) -> None:
    body = """
        if "count" in ctx.memory:
            ctx.memory["count"] += Decimal("0.000000000000000001")
            assert ctx.memory["since"].tzinfo is not None
            assert ctx.memory["levels"] == [1, 2.5, None, {"a": True}]
        else:
            ctx.memory.update(count=Decimal("1.10"), since=ctx.time,
                              levels=(1, 2.5, None, {"a": True}))
        return Signal.hold(str(ctx.memory["count"]))
    """
    first = folder.run(body)
    second = folder.run(body, first.memory)
    assert only(second).reason == "1.100000000000000001"


def test_nothing_else_is_remembered(folder: Folder) -> None:
    body = """
        self.count = getattr(self, "count", 0) + 1
        return Signal.hold(str(self.count))
    """
    assert [only(folder.run(body)).reason for _ in range(2)] == ["1", "1"]


@pytest.mark.parametrize("number", range(len(MISTAKES)))
def test_a_mistake_is_explained_and_the_next_run_works(
    full_of_mistakes: Folder, number: int
) -> None:
    with pytest.raises(StrategyProblem) as caught:
        full_of_mistakes.run_file(f"run{number}")
    assert MISTAKES[number][1].replace("{number}", str(number)) in str(caught.value)
    assert only(full_of_mistakes.run_file("fine")).reason == "nothing to do"


def test_one_that_never_answers_is_ended(folder: Folder) -> None:
    folder.process = StrategyProcess(folder.path, time_limit=1)
    begin = time.monotonic()
    assert folder.problem("while True: pass") == "It took longer than 1 seconds, so it was ended."
    assert time.monotonic() - begin < 30
    assert only(folder.run("return Signal.hold('fine')")).reason == "fine"


def test_the_engine_can_stop_while_a_strategy_runs(folder: Folder) -> None:
    folder.run("return Signal.hold('warm')")
    threading.Timer(0.3, folder.stopping.set).start()
    begin = time.monotonic()
    with pytest.raises(Stopping):
        folder.run("import time; time.sleep(4); return Signal.hold('x')")
    assert time.monotonic() - begin < 4


def test_changed_code_never_runs_under_the_old_hash(folder: Folder) -> None:
    accepted = folder.evaluates("return Signal.hold('old')")
    folder.process.evaluate("mine", accepted, {}, SNAPSHOT, {})
    changed = folder.evaluates("return Signal.hold('new')")
    with pytest.raises(StrategyProblem, match=r"mine\.py was changed just now"):
        folder.process.evaluate("mine", accepted, {}, SNAPSHOT, {})
    answer = folder.process.evaluate("mine", changed, {}, SNAPSHOT, {})
    assert only(answer).reason == "new"
    (folder.path / "mine.py").unlink()
    with pytest.raises(StrategyProblem, match=r"There is no file mine\.py"):
        folder.process.evaluate("mine", changed, {}, SNAPSHOT, {})


def test_it_gets_no_settings_and_its_prints_do_no_harm(
    folder: Folder, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOT_SEALING_PRIVATE_KEY", "a secret")
    monkeypatch.setenv("DATABASE_PASSWORD", "another one")
    answer = folder.run(
        """
        import os, subprocess, sys
        print('{"answer": "a trick"}')
        os.write(1, b"straight to the output\\n")
        return Signal.hold(" ".join(sorted(os.environ)).upper())
        """
    )
    names = only(answer).reason.split()
    assert "PATH" in names
    assert not [name for name in names if "BOT" in name or "DATABASE" in name]
    printed = capfd.readouterr()
    assert "a trick" in printed.err
    assert "straight to the output" in printed.err


def test_it_ends_together_with_the_engine(folder: Folder, tmp_path: Path) -> None:
    """Also when the engine crashes while a strategy never answers."""
    mark = tmp_path / "alive"
    folder.write(
        "mine",
        f"{START}\nimport pathlib, time\nMARK = pathlib.Path({str(mark)!r})\n"
        "class Mine(Strategy):\n    def evaluate(self, ctx):\n        while True:\n"
        "            MARK.write_text(str(time.time()))\n",
    )
    engine = f"""
import os, sys, threading, time
from pathlib import Path
sys.path.insert(0, {str(Path(__file__).parent)!r})
from test_strategies import SNAPSHOT
from app.strategies.process import StrategyProcess
process = StrategyProcess(Path({str(folder.path)!r}), 60)
def crash():
    while not Path({str(mark)!r}).exists():
        time.sleep(0.05)
    os._exit(0)
threading.Thread(target=crash).start()
process.evaluate("mine", process.sources().code_hash("mine"), {{}}, SNAPSHOT, {{}})
"""
    subprocess.run([sys.executable, "-c", engine], check=False, timeout=60)  # noqa: S603

    def moves() -> bool:
        before = mark.read_text(encoding="utf-8")
        time.sleep(0.5)
        return mark.read_text(encoding="utf-8") != before

    for _ in range(20):
        if not moves():
            break
    assert not moves()


# --- The form ---


class Mode(Enum):
    FAST = "fast"
    SLOW = "slow"


class Everything(StrategyParams):
    count: int = Field(ge=1, le=100, description="How many candles")
    share: Decimal = Field(default=Decimal("0.10"), gt=0, lt=1)
    factor: float = 1.5
    loud: bool = False
    note: str = ""
    mode: Mode = Mode.FAST
    size: Literal[1, 2, 3] = 2
    limit: Decimal | None = None


def test_the_fields_of_the_form() -> None:
    fields = {field.name: field for field in describe(Everything)}
    assert {name: field.kind for name, field in fields.items()} == {
        "count": "whole number",
        "share": "number",
        "factor": "number",
        "loud": "yes or no",
        "note": "text",
        "mode": "choice",
        "size": "choice",
        "limit": "number",
    }
    count, share = fields["count"], fields["share"]
    assert (count.has_default, count.help, count.at_least, count.at_most) == (
        False,
        "How many candles",
        "1",
        "100",
    )
    assert (share.default, share.more_than, share.less_than) == ("0.10", "0", "1")
    assert (fields["mode"].choices, fields["mode"].default) == (("fast", "slow"), "fast")
    assert fields["size"].choices == (1, 2, 3)
    assert fields["limit"].optional
    assert not fields["share"].optional


@pytest.mark.parametrize("kind", [list[int], dict[str, int], timedelta, int | str, datetime])
def test_a_setting_without_a_field(kind: Any) -> None:
    params = type("Params", (StrategyParams,), {"__annotations__": {"odd": kind}})
    with pytest.raises(CannotShow, match='no field for the setting "odd"'):
        describe(params)


def test_the_values_are_checked_and_stay_exact() -> None:
    fields = describe(Everything)
    values = {"count": "20", "share": "0.12345678901234567890", "mode": "slow", "size": "3"}
    checked = check_values(fields, values)
    assert checked == {
        "count": 20,
        "share": "0.12345678901234567890",
        "factor": "1.5",
        "loud": False,
        "note": "",
        "mode": "slow",
        "size": 3,
        "limit": None,
    }
    # What the strategy gets out of that.
    params = Everything.model_validate(checked)
    assert (params.share, params.mode) == (Decimal("0.12345678901234567890"), Mode.SLOW)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"count": ""}, "Fill this in."),
        ({"count": None}, "Fill this in."),
        ({"count": "many"}, "Enter a number."),
        ({"count": True}, "Enter a number."),
        ({"count": "2.5"}, "Enter a whole number."),
        ({"count": "0"}, "This must be at least 1."),
        ({"count": "101"}, "This must be at most 100."),
        ({"share": "0"}, "This must be more than 0."),
        ({"share": "1"}, "This must be less than 1."),
        ({"share": "NaN"}, "Enter a number."),
        ({"share": "1e-900"}, "Enter a number."),
        ({"share": 0.1}, "Enter a number."),
        ({"loud": "yes"}, "Choose yes or no."),
        ({"note": "x" * 1001}, "Enter text of at most 1000 characters."),
        ({"note": "\x00"}, "Enter text of at most 1000 characters."),
        ({"mode": "medium"}, "Choose one of the list."),
        ({"gone": 1}, "This setting does not exist (any more)."),
    ],
)
def test_a_wrong_value(change: dict[str, object], problem: str) -> None:
    with pytest.raises(WrongValues) as caught:
        check_values(describe(Everything), {"count": 5} | change)
    assert caught.value.problems == {next(iter(change)): problem}


# --- The interface ---


def test_the_lengths_of_candles() -> None:
    assert [length(interval) // timedelta(minutes=1) for interval in INTERVALS] == [
        1,
        3,
        5,
        15,
        30,
        60,
        120,
        240,
        360,
        480,
        720,
        1440,
    ]


@pytest.mark.parametrize(
    "make",
    [
        lambda: DataNeeded("2m", 5),  # type: ignore[arg-type]
        lambda: DataNeeded("1h", 0),
        lambda: DataNeeded("1h", 1001),
        lambda: DataNeeded(count=5),
    ],
)
def test_candles_that_do_not_exist(make: Callable[[], object]) -> None:
    with pytest.raises(ValueError, match=r"candles|count"):
        make()


def test_a_stop_loss_from_a_calculation_with_decimals_is_kept() -> None:
    assert Signal.open_long("x", stop_loss=0.1).stop_loss == Decimal("0.1")

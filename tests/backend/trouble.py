"""What can go wrong between the bot and Binance, for tests."""

from collections.abc import Callable
from typing import Any

import httpx2

from bot import Bot, Step
from exchange import Crash, Lost

type Trouble = Callable[[], httpx2.Response | None]


def lose() -> None:
    raise Lost


def crash() -> None:
    raise Crash


def answer(status: int, body: Any = None, **headers: str) -> Trouble:
    return lambda: httpx2.Response(status, json=body, headers=headers)


# What can happen to one request, and whether Binance had carried it out by then.
UNCLEAR: dict[str, tuple[Trouble, bool]] = {
    "lost on the way there": (lose, False),
    "the answer was lost": (lose, True),
    "an error at Binance, and nothing happened": (answer(503, {"code": -1000, "msg": "?"}), False),
    "an error at Binance, but it happened": (answer(500), True),
    "Binance does not know itself": (answer(200, {"code": -1007, "msg": "Timeout"}), True),
    "an answer that cannot be read": (lambda: httpx2.Response(200, content=b"<html>"), True),
    "an answer without an order": (answer(200, {}), True),
    "a crash just before it": (crash, False),
    "a crash just after it": (crash, True),
}


def once(bot: Bot, path: str, trouble: Trouble, *, carried_out: bool) -> None:
    """The next request to this address goes wrong, and those after it work again."""

    def interfere(asked: str, _: dict[str, str]) -> httpx2.Response | None:
        if asked != path:
            return None
        bot.exchange.interfere = bot.exchange.interfere_after = lambda *_: None
        return trouble()

    if carried_out:
        bot.exchange.interfere_after = interfere
    else:
        bot.exchange.interfere = interfere


def try_run(bot: Bot, step: Step) -> None:
    """The next hour with this signal. After a crash, a new program starts."""
    bot.scripted.next(step)
    bot.until(bot.next_run())
    try:
        bot.round()
    except Crash:
        bot.restart()


def recover(bot: Bot) -> None:
    """The next minute."""
    for _ in range(30):
        bot.round(seconds=2)
    assert bot.state().trouble is None


def sent(bot: Bot, path: str) -> int:
    return [asked for asked, _ in bot.sent()].count(path)

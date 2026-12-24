"""What can go wrong between this app and Binance. Every message is written for you to read."""


class BinanceProblem(Exception):
    """Something Binance did, or did not do."""


class Unreachable(BinanceProblem):
    """No answer, or an error on Binance's side. Trying again later can help."""


class SlowDown(BinanceProblem):
    """Binance wants fewer requests."""

    def __init__(self, seconds: float) -> None:
        minutes = max(1, round(seconds / 60))
        wait = "a minute" if minutes == 1 else f"{minutes} minutes"
        super().__init__(f"Binance asked this app to send nothing for {wait}.")
        self.seconds = seconds


class KeyRefused(BinanceProblem):
    """Binance does not accept the key, or not from here."""


class RequestRefused(BinanceProblem):
    """Binance understood the request and said no."""

    def __init__(self, code: int | str, message: str) -> None:
        super().__init__(f"Binance refused a request: {message} (code {code})")
        self.code = code


class UnexpectedAnswer(BinanceProblem):
    """The answer does not look the way Binance's documentation says."""

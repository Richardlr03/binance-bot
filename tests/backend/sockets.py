"""A WebSocket server on this computer, for tests of the connections that stay open."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from websockets.http11 import Request, Response
from websockets.sync.server import ServerConnection, serve


@contextmanager
def open_server(
    talk: Callable[[ServerConnection], None], refuse: Response | None = None
) -> Iterator[str]:
    """Returns its address. The connection ends when `talk` returns."""

    def first(_: ServerConnection, __: Request) -> Response | None:
        return refuse

    with serve(talk, "127.0.0.1", 0, process_request=first) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"ws://127.0.0.1:{server.socket.getsockname()[1]}"
        finally:
            server.shutdown()
            thread.join()

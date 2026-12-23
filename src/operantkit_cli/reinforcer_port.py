"""The connection that ``--reinforcer-port`` opens: written to, not read.

Several sessions may send commands to one feeder, and the feeder may hang on
a port whose lines another program reads. Reading here would take those
lines away, so a serial port is only written to and no lock is asked for.
"""

from __future__ import annotations

from typing import Any

# pyserial URL schemes whose connection belongs to this process alone
# (``loop://`` returns what was written and blocks once its queue is full).
# ``hwgrep://``, ``alt://`` and ``spy://`` open an ordinary serial port.
_OWN_CONNECTION = ("socket://", "rfc2217://", "loop://")
_CHUNK = 4096

DEFAULT_BAUD = 115200


class ReinforcerPort:
    """Write side of an open port, for ``experiment_io``'s ``SerialReinforcer``.

    A serial port that is gone fails on the next write. A network connection
    does not: after the other end hangs up, one more write succeeds and goes
    nowhere. Each network connection carries its own copy of the stream, so
    there the input is read and dropped before every write; pyserial raises
    ``SerialException`` at the end of the stream. A peer that vanishes without
    closing the connection is not seen until the operating system gives up.
    """

    def __init__(self, port: Any, name: str) -> None:
        self._port = port
        self._own_connection = name.lower().startswith(_OWN_CONNECTION)

    def write(self, data: bytes) -> Any:
        if self._own_connection:
            while self._port.read(_CHUNK):
                pass
        return self._port.write(data)

    def flush(self) -> None:
        self._port.flush()

    def close(self) -> None:
        self._port.close()

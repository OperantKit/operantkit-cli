"""Tell from the log of a running session when a port goes away and comes back.

The log is written line by line as things happen, so ``run-boxes`` reads the
end of it instead of being told by the session. The session then depends on
nobody: it goes on if ``run-boxes`` is stopped or killed.
"""

from __future__ import annotations

from pathlib import Path

from session_recorder import (
    APPARATUS_CODEBOOK,
    EVENT_TYPE_APPARATUS_DISCONNECTED,
    EVENT_TYPE_APPARATUS_RECONNECTED,
    parse_event_line,
)

_WATCHED = (
    [EVENT_TYPE_APPARATUS_DISCONNECTED.encode()],
    [EVENT_TYPE_APPARATUS_RECONNECTED.encode()],
)


class PortWatch:
    """The outages in one log, each returned once by :meth:`changes`."""

    def __init__(
        self, log: Path, port: str | None = None, reinforcer_port: str | None = None
    ) -> None:
        self._log = log
        self._port = port
        self._reinforcer_port = reinforcer_port
        self._read = 0  # bytes of the log that have been looked at

    def changes(self) -> list[tuple[str, str]]:
        """Return the state and the details of every change since the last call."""
        found = []
        for line in self._new_lines():
            if line.split(b"\t", 2)[1:2] not in _WATCHED:
                continue
            try:
                record = parse_event_line(line.decode("utf-8"), APPARATUS_CODEBOOK)
            except ValueError:  # not worth leaving the boxes alone for
                continue
            only_reinforcers = record.args["connection"] == "reinforcers"
            port = self._reinforcer_port if only_reinforcers else self._port
            if record.type == EVENT_TYPE_APPARATUS_DISCONNECTED:
                found.append(("disconnected", f"{port}: trying to open it again"))
            else:
                found.append(("reconnected", f"{port}: gone for {record.args['outage']:.1f} s"))
        return found

    def _new_lines(self) -> list[bytes]:
        """Return the lines completed since the last call."""
        try:
            if not self._log.is_file():  # not there yet, or a pipe, which is not ours to read
                return []
            with self._log.open("rb") as file:
                file.seek(self._read)
                new = file.read()
        except OSError:
            return []
        whole = new[: new.rfind(b"\n") + 1]
        self._read += len(whole)
        return whole.split(b"\n")

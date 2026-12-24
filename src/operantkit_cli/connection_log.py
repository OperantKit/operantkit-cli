"""What the log says about ports that go away and come back.

``experiment_io.drive`` keeps the session going without the port and tells
:meth:`ConnectionLog.on_connection` what happened; this module writes it to
the OKL log at once, so that the log alone shows afterwards when responses
were not recorded and which reinforcers were not sent.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from experiment_core import ReinforcerStartEvent
from experiment_io import (
    ConnectionEvent,
    DeviceDisconnected,
    PortDisconnected,
    PortReconnected,
    ReinforcerUndelivered,
)
from experiment_io.hw import ResponseSample
from session_recorder import OklSink

# How far the device's clock may be from the host's over the time between two
# responses and still count as having gone on: a fixed part for the delays of
# arrival, and a part that grows with the time for the clocks' drift.
_CLOCK_SLACK_S = 0.1
_CLOCK_DRIFT = 0.001


def cause(exc: DeviceDisconnected) -> str:
    """Return the text of the error the port raised."""
    return str(exc if exc.__cause__ is None else exc.__cause__)


@dataclass
class _Outages:
    """The outages of one connection."""

    count: int = 0
    total: float = 0.0
    since: float | None = None  # set while the port is gone


class ConnectionLog:
    """Write the outages of one session to ``sink`` and add them up.

    ``ports`` maps what a connection carries (``"both"``, ``"responses"``,
    ``"reinforcers"``) to the name of its port. ``events`` returns the
    session's events so far.
    """

    def __init__(
        self, sink: OklSink, ports: dict[str, str], events: Callable[[], Sequence[object]]
    ) -> None:
        self._sink = sink
        self._ports = ports
        self._events = events
        self._outages: dict[str, _Outages] = {}
        self._undelivered = 0
        self._last_response: tuple[float, float] | None = None  # host time, device time
        self._awaiting_response = False

    def on_response(self, sample: ResponseSample, now: float) -> None:
        """Take note of the device's clock; to be called for every response."""
        if self._awaiting_response:
            self._awaiting_response = False
            self._sink.write_apparatus_resumed(
                timestamp=now,
                device_time=sample.timestamp,
                device_restarted=self._restarted(sample.timestamp, now),
            )
        self._last_response = (now, sample.timestamp)

    def _restarted(self, device_time: float, now: float) -> bool | None:
        """Say whether the device's clock began again, if that can be told.

        A clock that is behind its last value did; one that advanced as much
        as the host's did not. Anything else can also be a response that the
        device kept and sent late.
        """
        if self._last_response is None:
            return None
        host_before, device_before = self._last_response
        if device_time < device_before:
            return True
        elapsed = now - host_before
        off = abs((device_time - device_before) - elapsed)
        return False if off <= _CLOCK_SLACK_S + _CLOCK_DRIFT * elapsed else None

    def on_connection(self, event: ConnectionEvent) -> None:
        """Write ``event`` to the log; for ``drive``'s ``on_connection``."""
        if isinstance(event, ReinforcerUndelivered):
            self._write_undelivered(event)
            return
        carried = _carried(event)
        outages = self._outages.setdefault(carried, _Outages())
        if isinstance(event, PortDisconnected):
            outages.count += 1
            outages.since = event.timestamp
            last = self._last_response if event.operanda else None
            self._sink.write_apparatus_disconnected(
                timestamp=event.timestamp,
                operation=event.error.operation,
                host_time=event.timestamp,
                device_time=None if last is None else last[1],
                cause=cause(event.error),
                connection=carried,
            )
            return
        outage = event.timestamp - event.disconnected_at
        outages.total += outage
        outages.since = None
        self._sink.write_apparatus_reconnected(
            timestamp=event.timestamp,
            connection=carried,
            host_time=event.timestamp,
            outage=outage,
        )
        if event.operanda:
            self._awaiting_response = True

    def _write_undelivered(self, event: ReinforcerUndelivered) -> None:
        # ``drive`` sends the command after the session has begun the reinforcer.
        start = next(e for e in reversed(self._events()) if isinstance(e, ReinforcerStartEvent))
        self._undelivered += 1
        self._sink.write_reinforcer_undelivered(
            timestamp=event.timestamp,
            id=start.id,
            operandum=start.operandum,
            reason="write_failed" if event.attempted else "disconnected",
        )

    def summary(self, now: float, log: Path) -> list[str]:
        """Return what to tell the user at the end, or nothing without an outage."""
        lines = []
        for carried, outages in self._outages.items():
            gone = 0.0 if outages.since is None else now - outages.since
            times = "1 time" if outages.count == 1 else f"{outages.count} times"
            lines.append(
                f"{self._ports[carried]} was disconnected {times}, "
                f"{outages.total + gone:.1f} s in total"
                + ("" if outages.since is None else ", and is still gone")
            )
        if self._undelivered == 1:
            lines.append("1 reinforcer command was not sent")
        elif self._undelivered:
            lines.append(f"{self._undelivered} reinforcer commands were not sent")
        return [*lines, f"the times are in the log: {log}"] if lines else []


def _carried(event: PortDisconnected | PortReconnected) -> str:
    if event.operanda and event.reinforcers:
        return "both"
    return "responses" if event.operanda else "reinforcers"

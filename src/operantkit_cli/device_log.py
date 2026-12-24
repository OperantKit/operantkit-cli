"""The log of a session that the device decides (``--decision device``).

Every line is on session time as ``experiment_io.device`` gives it: the
device's clock, joined with the host's where the device's started again.
"""

from __future__ import annotations

from pathlib import Path

from experiment_core import (
    ReinforcerEndEvent,
    ReinforcerStartEvent,
    ResponseEvent,
    SessionState,
    StateChangeEvent,
)
from experiment_io.device import DeviceEvent, DeviceRun, DeviceStatus
from session_recorder import OklSink

from .connection_log import cause

_STATES = {
    "stopped": SessionState.PAUSED,
    "started": SessionState.RUNNING,
    "finished": SessionState.FINISHED,
}


class DeviceLog:
    """Write what the device did, and what happened to it, to ``sink``."""

    def __init__(self, sink: OklSink, session_start: float) -> None:
        self._sink = sink
        self._state = SessionState.IDLE
        self._outage_total = 0.0
        self._gone_since: float | None = None
        self._enter(SessionState.RUNNING, session_start)

    def _enter(self, state: SessionState, timestamp: float) -> None:
        if state is self._state:  # started again without a word of the stop
            return
        self._sink.emit(StateChangeEvent(self._state, state, timestamp))
        self._state = state

    def on_event(self, event: DeviceEvent) -> None:
        if event.kind == "response":
            # The timestamp is the device's own time unless the two differ.
            own = None if event.device_time == event.ts else event.device_time
            self._sink.emit(
                ResponseEvent(
                    id=event.index, timestamp=event.ts, operandum=event.op, device_time=own
                )
            )
            return
        edge = ReinforcerStartEvent if event.kind == "reinforcer_start" else ReinforcerEndEvent
        self._sink.emit(edge(id=event.index, timestamp=event.ts, operandum=event.op))

    def on_status(self, status: DeviceStatus) -> None:
        if status.kind == "disconnected":
            assert status.error is not None
            self._gone_since = status.host_time
            self._sink.write_apparatus_disconnected(
                timestamp=status.ts,
                operation=status.error.operation,
                host_time=status.host_time,
                device_time=status.device_time,
                cause=cause(status.error),
                connection="both",
            )
        elif status.kind == "reconnected":
            assert status.outage is not None
            self._outage_total += status.outage
            self._gone_since = None
            self._sink.write_apparatus_reconnected(
                timestamp=status.ts,
                connection="both",
                host_time=status.host_time,
                outage=status.outage,
            )
        elif status.kind == "resumed":
            assert status.device_time is not None
            self._sink.write_apparatus_resumed(
                timestamp=status.ts,
                device_time=status.device_time,
                device_restarted=status.clock_restarted,
                lost_lines=status.lost_lines,
            )
        else:
            self._enter(_STATES[status.kind], status.ts)
            if status.kind == "finished" and self._gone_since is not None:
                self._outage_total += status.host_time - self._gone_since

    def summary(self, run: DeviceRun, port: str, log: Path) -> list[str]:
        """Return what to tell the user at the end, or nothing if all went well."""
        lines = []
        if run.outages:
            times = "1 time" if run.outages == 1 else f"{run.outages} times"
            lines.append(
                f"{port} was disconnected {times}, {self._outage_total:.1f} s in total"
                + ("" if self._gone_since is None else ", and is still gone")
            )
        if not run.reinforcers_exact:
            lines.append(
                "the device may have delivered more reinforcers than the "
                f"{run.n_reinforcers} in the log"
            )
        if run.outages and run.device is None:
            lines.append("the device may still be running the schedule on its own")
        return [*lines, f"the times are in the log: {log}"] if lines else []

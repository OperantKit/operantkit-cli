"""``operantkit-py run --decision device`` when the port, the device or its run goes away.

The session goes on to ``--exit-reinforcers`` or ``--max-duration``, and the
log alone says what happened, in session times that never go back. The last
test runs the command as a process on pseudo-terminals.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from experiment_io import connection
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import ParsedRecord, read_log

import operantkit_cli.cli as cli
from operantkit_cli.cli import main

from .test_decision import DEVICE_START, FakeDevice
from .test_disconnect import GONE, SerialException
from .test_reinforcer_port import TIMEOUT_S, Pty, _wait_for, new_pty  # noqa: F401
from .test_serial_backend import CLOCK_START

LEVER = "/dev/cu.lever"
STARTED = CLOCK_START + 0.2  # the command waits that long before ``load``


class Firmware(FakeDevice):
    """``FakeDevice`` with the counts, and with a run that can stop or restart."""

    connected = True

    def advance_unread(self) -> None:
        """Go on without a reader: what is sent is lost."""
        self._advance()
        self.out.clear()

    def reboot(self) -> None:
        self.running, self.seq, self.n_sr = False, 0, 0

    def run_again(self, device_time: float) -> None:
        """Somebody starts the schedule at the device, whose clock reads ``device_time``."""
        self.running, self.seq, self.n_sr = True, 0, 0
        self.host_start = self.clock() - (device_time - DEVICE_START)
        self.next_press = self.clock() + self.interval
        self.out.append({"kind": "started", "ts": device_time, "seq": 0})

    def halt(self) -> None:
        self.running = False
        self._emit("stopped", ts=self._device_ts(self.clock()))

    def _emit(self, kind: str, **fields: object) -> None:
        if kind == "stopped":
            fields["n_reinforcers"] = self.n_sr
        super()._emit(kind, **fields)

    def write(self, data: object) -> int:
        size = super().write(data)
        if self.out and self.out[-1]["kind"] == "report":
            self.out[-1]["n"] = self.n_sr
        return size


class Plug:
    """One opening of the port of a ``Firmware``."""

    def __init__(self, bench: Bench) -> None:
        self.bench = bench
        self.closed = 0

    def _check(self) -> None:
        bench = self.bench
        while bench.script and bench.script[0][0] <= bench.clock() - CLOCK_START:
            bench.script.pop(0)[1]()
        if not bench.device.connected or bench.plugs[-1] is not self:
            raise SerialException(GONE)

    def readline(self) -> bytes:
        self._check()
        return self.bench.device.readline()

    def write(self, data: object) -> int:
        self._check()
        return self.bench.device.write(data)

    def flush(self) -> None:
        pass

    def reset_input_buffer(self) -> None:
        self.bench.device.reset_input_buffer()

    def close(self) -> None:
        self.closed += 1


class Bench:
    """The device, and a script of ``(seconds since the command began, action)``."""

    def __init__(self, clock: ManualClock) -> None:
        self.clock = clock
        self.device = Firmware(clock)
        self.plugs: list[Plug] = []
        self.script: list[tuple[float, object]] = []
        self.back_at = 0.0

    def unplug(self) -> None:
        self.device.connected = False

    def open(self, _name: str, _baud: int, **_: object) -> Plug:
        if self.plugs:
            if self.clock() - CLOCK_START < self.back_at:
                raise OSError(2, "No such file or directory")
            self.device.advance_unread()
            self.device.connected = True
        self.plugs.append(Plug(self))
        return self.plugs[-1]


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch) -> Bench:
    clock = ManualClock()
    clock.advance(CLOCK_START)
    made = Bench(clock)
    monkeypatch.setattr(cli, "_serial_clock", lambda: clock)
    monkeypatch.setattr(cli, "_open_serial", made.open)
    # Reopen in the loop's own thread, so that the simulated clock waits for it.
    monkeypatch.setattr(connection, "_spawn", lambda run: run())
    return made


def _argv(output: Path, reinforcers: int, *extra: str, port: str = LEVER) -> list[str]:
    return [
        "run", "--backend", "serial", "--port", port, "--schedule", "CRF",
        "--output", str(output), "--exit-reinforcers", str(reinforcers),
        "--reinforcer-duration", "0.05", "--decision", "device", *extra,
    ]  # fmt: skip


def _records(output: Path) -> list[ParsedRecord]:
    records = read_log(output, on_unknown="error").raw_records
    times = [r.timestamp for r in records]
    assert times == sorted(times)
    return records


def _of(records: list[ParsedRecord], kind: str) -> list[ParsedRecord]:
    return [r for r in records if r.type == kind]


def _states(records: list[ParsedRecord]) -> list[tuple[str, str]]:
    return [(r.args["from"], r.args["to"]) for r in _of(records, "state_change")]


@pytest.mark.integration
def test_an_undisturbed_session_begins_and_finishes(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    assert main(_argv(output, 5)) == 0
    records = _records(output)
    assert _states(records) == [("IDLE", "RUNNING"), ("RUNNING", "FINISHED")]
    assert records[0].type == records[-1].type == "state_change"
    assert not [r for r in records if r.type.startswith("apparatus_")]
    assert all(r.args["device_time"] is None for r in _of(records, "response"))
    assert capsys.readouterr().err == ""


@pytest.mark.integration
def test_the_log_tells_a_short_outage_and_goes_on(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    bench.script = [(2.0, bench.unplug)]
    bench.back_at = 3.1

    assert main(_argv(output, 20)) == 0

    records = _records(output)
    (gone,), (back,), (resumed,) = (
        _of(records, f"apparatus_{kind}") for kind in ("disconnected", "reconnected", "resumed")
    )
    assert gone.timestamp == gone.args["device_time"]
    assert gone.args["host_time"] == pytest.approx(CLOCK_START + 2.0, abs=0.06)
    assert (gone.args["cause"], gone.args["connection"]) == (GONE, "both")
    assert back.args["outage"] == pytest.approx(
        back.args["host_time"] - gone.args["host_time"]
    )
    assert back.args["connection"] == "both"
    assert resumed.args["device_restarted"] is False
    assert resumed.args["lost_lines"] % 3 == 0 and resumed.args["lost_lines"] > 0
    responses = _of(records, "response")
    assert not [r for r in responses if gone.timestamp < r.timestamp <= back.timestamp]
    assert [r for r in responses if r.timestamp > back.timestamp]
    assert _states(records)[-1] == ("RUNNING", "FINISHED")
    assert [c["cmd"] for c in bench.device.commands].count("load") == 1
    assert [c["cmd"] for c in bench.device.commands].count("start") == 1
    err = capsys.readouterr().err
    assert f"operantkit-py: {LEVER} was disconnected 1 time" in err
    assert "may have delivered more reinforcers than the" in err
    assert str(output) in err


@pytest.mark.integration
def test_a_device_that_finished_during_the_outage_ends_the_session(
    tmp_path: Path, bench: Bench
) -> None:
    output = tmp_path / "x.okl"
    bench.script = [(1.3, bench.unplug)]
    bench.back_at = 4.0
    assert main(_argv(output, 5)) == 0
    records = _records(output)
    assert len(_of(records, "reinforcer_start")) < 5
    assert _states(records)[-1] == ("RUNNING", "FINISHED")
    assert bench.clock() < CLOCK_START + 10


@pytest.mark.integration
def test_a_restarted_device_goes_on_in_the_same_log(tmp_path: Path, bench: Bench) -> None:
    output = tmp_path / "x.okl"
    device = bench.device
    bench.script = [
        (1.3, bench.unplug),
        (6.0, lambda: device.run_again(3.0)),
    ]
    bench.back_at = 2.0
    device.advance_unread = lambda: (device.out.clear(), device.reboot())  # type: ignore[method-assign]

    assert main(_argv(output, 8)) == 0

    records = _records(output)
    assert len(_of(records, "reinforcer_start")) == 8
    (resumed,) = _of(records, "apparatus_resumed")
    assert resumed.args["device_restarted"] is True
    assert resumed.args["lost_lines"] is None
    assert resumed.args["device_time"] == 3.0
    assert resumed.timestamp - DEVICE_START == pytest.approx(5.8, abs=0.12)
    after = [r for r in _of(records, "response") if r.timestamp > resumed.timestamp]
    joined = resumed.timestamp - 3.0
    assert after
    assert all(r.timestamp - r.args["device_time"] == pytest.approx(joined) for r in after)
    # Nothing told of the end of the first run, so there is no transition.
    assert _states(records) == [("IDLE", "RUNNING"), ("RUNNING", "FINISHED")]
    ids = [r.args["id"] for r in _of(records, "response")]
    assert ids == list(range(1, 9))


@pytest.mark.integration
def test_a_stop_and_a_start_are_a_pause(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    device = bench.device
    bench.script = [
        (1.0, device.halt),
        (4.0, lambda: device.run_again(DEVICE_START + 3.8)),
    ]
    assert main(_argv(output, 6)) == 0
    records = _records(output)
    assert _states(records) == [
        ("IDLE", "RUNNING"), ("RUNNING", "PAUSED"), ("PAUSED", "RUNNING"), ("RUNNING", "FINISHED"),
    ]  # fmt: skip
    assert len(_of(records, "reinforcer_start")) == 6
    assert "may have delivered" not in capsys.readouterr().err


@pytest.mark.integration
def test_a_port_that_stays_away_ends_at_max_duration(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    bench.script = [(1.0, bench.unplug)]
    bench.back_at = float("inf")
    assert main(_argv(output, 50, "--max-duration", "8")) == 0
    records = _records(output)
    assert not _of(records, "apparatus_reconnected")
    assert _states(records)[-1] == ("RUNNING", "FINISHED")
    assert records[-1].timestamp - DEVICE_START == pytest.approx(8.0, abs=0.1)
    err = capsys.readouterr().err
    assert "and is still gone" in err
    assert "may still be running the schedule on its own" in err


# ----------------------------------------------------------------------
# The command as a process
# ----------------------------------------------------------------------


class _PtyDevice:
    """A CRF device on the wall clock, moved from one pseudo-terminal to another."""

    def __init__(self, pty: Pty) -> None:
        self.pty: Pty | None = pty
        self.read = 0
        self.commands: list[str] = []
        self.seq = self.n = 0
        self.target: int | None = None
        self.running = False
        self.over = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def plug(self, pty: Pty | None) -> None:
        self.read, self.pty = 0, pty

    def _say(self, kind: str, *, numbered: bool = True, **more: object) -> None:
        line: dict[str, object] = {"kind": kind, **more}
        if numbered:
            line |= {"op": 0, "ts": round(time.monotonic(), 6), "seq": self.seq}
            self.seq += 1
        pty = self.pty
        if pty is not None:
            try:
                os.write(pty.master, (json.dumps(line) + "\n").encode())
            except OSError:
                pass

    def _run(self) -> None:
        due = 0.0
        while not self.over:
            pty = self.pty
            while pty is not None and self.read < len(pty.lines):
                command = json.loads(pty.lines[self.read])
                self.read += 1
                self.commands.append(command["cmd"])
                if command["cmd"] == "load":
                    self.target = command["stop_after"]["reinforcers"]
                    self._say("loaded", numbered=False, firmware="pty")
                elif command["cmd"] == "start":
                    self.running, self.seq, self.n = True, 0, 0
                    self._say("started")
                    due = time.monotonic() + 0.05
                elif command["cmd"] == "stop" and self.running:
                    self.running = False
                    self._say("stopped", n_reinforcers=self.n)
                elif command["cmd"] == "report":
                    self._say("report", numbered=False, n=self.n)
            if self.running and time.monotonic() >= due:
                due += 0.05
                self.n += 1
                for kind in ("response", "reinforcer_start", "reinforcer_end"):
                    self._say(kind)
                if self.n >= (self.target or 0):
                    self.running = False
                    self._say("stopped", n_reinforcers=self.n)
            time.sleep(0.002)

    def close(self) -> None:
        self.over = True
        self._thread.join()


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals")
@pytest.mark.integration
def test_unplugged_and_plugged_in_again(tmp_path: Path, new_pty) -> None:  # noqa: F811
    pytest.importorskip("serial", reason="needs pyserial")
    output, port = tmp_path / "x.okl", tmp_path / "port"
    first, second = new_pty(), new_pty()
    port.symlink_to(first.name)
    device = _PtyDevice(first)
    run = subprocess.Popen(
        [sys.executable, "-m", "operantkit_cli", *_argv(output, 60, port=str(port))],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        _wait_for(lambda: device.n >= 5)
        port.unlink()
        device.plug(None)
        first.close()
        _wait_for(lambda: "\tapparatus_disconnected\t" in output.read_text(encoding="utf-8"))
        time.sleep(0.6)
        device.plug(second)
        port.symlink_to(second.name)
        _, err = run.communicate(timeout=TIMEOUT_S)
    finally:
        run.kill()
        device.close()
    assert run.returncode == 0, err
    records = _records(output)
    (resumed,) = _of(records, "apparatus_resumed")
    assert resumed.args["device_restarted"] is False
    assert _states(records)[-1] == ("RUNNING", "FINISHED")
    assert device.commands.count("start") == 1
    assert [r for r in _of(records, "response") if r.timestamp > resumed.timestamp]

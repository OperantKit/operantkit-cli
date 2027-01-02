"""``--backend serial`` when the disk stalls or takes no more lines.

The session runs on the real clock: what is tested is that the time a write
to the log takes is not added to the responses and the reinforcer commands.
"""

from __future__ import annotations

import errno
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from experiment_core import ReinforcerStartEvent, ResponseEvent
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import read_log

import operantkit_cli.cli as cli
from operantkit_cli import boxes, session_log
from operantkit_cli.cli import main

from .test_decision import FakeDevice
from .test_serial_backend import FakeSerial

STALL_S = 0.5


class TimedSerial(FakeSerial):
    """Notes when each reinforcer command came. Its clock is the host's.

    The lever is pressed ``presses`` times only, so that a session that is
    slower than the presses ends all the same.
    """

    presses = 8

    def __init__(self, clock) -> None:
        super().__init__(clock, interval=0.1, device_offset=0.0)
        self.delivered: list[float] = []

    def _line(self, ts: float) -> bytes:
        self.presses -= 1
        if self.presses == 0:
            self.next_press = float("inf")
        return super()._line(ts)

    def write(self, data: object) -> int:
        n = super().write(data)
        if self.commands[-1]["cmd"] == "reinforcer":
            self.delivered.append(self.clock())
        return n


class Disk:
    def __init__(self) -> None:
        self.stall = 0.0
        self.full = False


@pytest.fixture
def disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Disk:
    """Opening the log to append to it takes ``stall`` seconds, or fails."""
    disk, real_open = Disk(), Path.open

    def open_(self: Path, mode: str = "r", *args: object, **kwargs: object):
        if self.name == "x.okl" and "a" in mode and self.exists():
            time.sleep(disk.stall)
            if disk.full:
                raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_)
    return disk


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch):
    def use(kind: type = TimedSerial, clock: Callable[[], float] = time.monotonic):
        made = kind(clock)
        monkeypatch.setattr(cli, "_open_serial", lambda *_a, **_k: made)
        monkeypatch.setattr(cli, "_serial_clock", lambda: clock)
        return made

    return use


def _argv(output: Path, *extra: str) -> list[str]:
    return [
        "run", "--backend", "serial", "--port", "/dev/cu.fake", "--schedule", "CRF",
        "--output", str(output), "--exit-reinforcers", "4",
        "--reinforcer-duration", "0.02", "--max-duration", "3", *extra,
    ]  # fmt: skip


def _counts(output: Path) -> tuple[int, int]:
    events = read_log(output, on_unknown="error").events
    return (
        sum(isinstance(e, ResponseEvent) for e in events),
        sum(isinstance(e, ReinforcerStartEvent) for e in events),
    )


def test_a_slow_disk_delays_neither_responses_nor_reinforcers(
    tmp_path: Path, disk: Disk, port
) -> None:
    disk.stall = STALL_S
    device = port()

    assert main(_argv(tmp_path / "x.okl")) == 0

    pressed, late, waited = 0.0, [], []
    commands = iter(device.delivered)
    for event in read_log(tmp_path / "x.okl", on_unknown="error").events:
        if isinstance(event, ResponseEvent):
            pressed = event.device_time
            late.append(event.timestamp - pressed)
        elif isinstance(event, ReinforcerStartEvent):
            waited.append(next(commands) - pressed)
    assert len(late) >= 4 and max(late) < 0.1, late
    assert len(waited) == 4 and max(waited) < 0.1, waited


@pytest.mark.parametrize("exc", [RuntimeError("bug"), KeyboardInterrupt()])
def test_every_line_is_in_the_log_after_an_interruption(
    tmp_path: Path, disk: Disk, port, monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    disk.stall = 0.2
    device = port()
    write = device.write

    def fail_on_the_third(data: object) -> int:
        if len(device.delivered) == 2:
            raise exc
        return write(data)

    monkeypatch.setattr(device, "write", fail_on_the_third)
    with pytest.raises(type(exc)):
        main(_argv(tmp_path / "x.okl"))
    assert _counts(tmp_path / "x.okl") == (3, 3)


@pytest.mark.parametrize("kind,decision", [(TimedSerial, "host"), (FakeDevice, "device")])
def test_a_full_disk_is_told_at_once_and_ends_in_an_error(
    tmp_path: Path, disk: Disk, port, monkeypatch, capsys, kind: type, decision: str
) -> None:
    monkeypatch.setattr(session_log, "GIVE_UP_AFTER_S", 0.0)
    disk.full = True
    device = port(kind, time.monotonic if decision == "host" else ManualClock())
    argv = _argv(tmp_path / "x.okl", "--decision", decision)

    assert main(argv) == 1

    err = capsys.readouterr().err.splitlines()
    assert err[0].startswith(session_log.FAILING) and "No space left on device" in err[0]
    assert "lines were not written" in err[-1] and "x.okl" in err[-1]
    if decision == "host":
        assert len(device.delivered) == 4  # the session went on to its end


def test_a_disk_that_has_room_again_gets_every_line(
    tmp_path: Path, disk: Disk, port, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(session_log, "RETRY_INTERVAL_S", 0.01)
    device = port()
    write = device.write

    def full_for_a_while(data: object) -> int:
        disk.full = len(device.delivered) in (1, 2)
        return write(data)

    monkeypatch.setattr(device, "write", full_for_a_while)
    assert main(_argv(tmp_path / "x.okl")) == 0
    assert _counts(tmp_path / "x.okl")[1] == 4
    err = capsys.readouterr().err
    assert session_log.FAILING in err and session_log.RECOVERED in err


def test_the_virtual_backend_writes_as_before(tmp_path: Path, disk: Disk) -> None:
    disk.full = True
    with pytest.raises(OSError, match="No space left"):
        main(["run", "--schedule", "CRF", "--output", str(tmp_path / "x.okl"),
              "--exit-reinforcers", "3"])  # fmt: skip


@pytest.mark.skipif(sys.platform == "win32", reason="shown when the box has ended")
def test_run_boxes_says_at_once_that_a_log_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    session = f"""
import sys, time
print({boxes.READY!r}, flush=True); sys.stdin.readline()
def say(line):
    print(line, file=sys.stderr, flush=True); time.sleep(0.5)
say({session_log.FAILING!r} + "[Errno 28] No space left on device; more")
say("operantkit-py: something else")
say({session_log.RECOVERED!r})
"""
    monkeypatch.setattr(boxes, "command", lambda _argv: [sys.executable, "-c", session])
    table = tmp_path / "boxes.toml"
    table.write_text(
        '[[box]]\nname = "a"\nsubject = "S"\noutput = "a.okl"\n'
        'schedule = "CRF"\nexit_reinforcers = 1\n'
    )
    assert boxes.run_boxes(table, lambda _argv: None) == 0
    lines = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
    assert [line[3] for line in lines] == ["running", "log-failing", "log-recovered", "finished"]
    assert "No space left on device" in lines[1][4]

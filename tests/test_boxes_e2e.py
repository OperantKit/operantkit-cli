"""Eight boxes at once on pseudo-terminals: what one failure does to the others."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from session_recorder import read_log

from .test_boxes import _boxes, _serial_box, _states, _table
from .test_reinforcer_port import TIMEOUT_S, Pty, new_pty  # noqa: F401  (new_pty is a fixture)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and pseudo-terminals"),
]

BOXES = 8
REINFORCERS = 60
FAIL_AFTER = 10  # reinforcers of the box that fails
DEFAULTS = (
    f'[defaults]\nschedule = "CRF"\nexit_reinforcers = {REINFORCERS}\n'
    "reinforcer_duration = 0.005\nmax_duration = 20\n"
)


@dataclass(frozen=True)
class _Running:
    """``run-boxes`` with every session started."""

    command: subprocess.Popen
    started: str  # what it has printed
    pids: list[int]
    levers: list[Pty]
    logs: list[Path]
    port: Path  # the device name of box 0; its lever can be exchanged

    def press_until(self, done: Callable[[], bool]) -> None:
        """Respond in every box that is still connected until ``done``."""
        deadline = time.monotonic() + TIMEOUT_S
        n = 0
        while not done():
            if time.monotonic() > deadline:
                pytest.fail("the boxes did not get there in time")
            n += 1
            for lever in self.levers:
                if lever._open:
                    lever.respond(n * 0.02)
            time.sleep(0.02)

    def fail_midway(self, fail: Callable[[], None]) -> None:
        """Call ``fail`` when box 0 has had some reinforcers and none has ended."""
        self.press_until(lambda: len(self.levers[0].lines) >= FAIL_AFTER)
        assert not any(_finished(log) for log in self.logs)
        fail()

    def unplug(self) -> None:
        """Take the device of box 0 away, name and all."""
        self.levers[0].close()
        self.port.unlink()

    def next_line(self) -> str:
        """Return the next line the command prints, while the boxes run."""
        too_long = threading.Timer(TIMEOUT_S, self.command.kill)
        too_long.start()
        try:
            return self.command.stdout.readline()
        finally:
            too_long.cancel()


@pytest.fixture
def eight(request: pytest.FixtureRequest, tmp_path: Path, new_pty):  # noqa: F811
    """Eight boxes; a parameter is added to the row of box 0."""
    levers = [new_pty() for _ in range(BOXES)]
    port = tmp_path / "ttyBox0"
    port.symlink_to(levers[0].name)
    names = [str(port), *(lever.name for lever in levers[1:])]
    rows = [_serial_box(f"b{i}", name, f"b{i}.okl") for i, name in enumerate(names)]
    rows[0] += getattr(request, "param", "")
    command = _boxes(_table(tmp_path, DEFAULTS + "".join(rows)))
    pids: list[int] = []
    too_long = threading.Timer(TIMEOUT_S, command.kill)  # ends ``readline`` below
    too_long.start()
    try:
        lines = [command.stdout.readline() for _ in range(BOXES)]
        pids += [int(line.split("pid ")[1].split(",")[0]) for line in lines]
        too_long.cancel()
        logs = [tmp_path / f"b{i}.okl" for i in range(BOXES)]
        yield _Running(command, "".join(lines), pids, levers, logs, port)
    finally:
        too_long.cancel()
        command.kill()
        command.wait()
        command.stdout.close()
        command.stderr.close()
        for pid in pids:  # only a failed test leaves any of them
            if _alive(pid):
                os.kill(pid, signal.SIGKILL)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _finished(log: Path) -> bool:
    return log.exists() and log.read_bytes().endswith(b"\tRUNNING\tFINISHED\n")


def _assert_complete(running: _Running, i: int) -> None:
    """Box ``i`` ran to its exit condition, and its log agrees with its device."""
    assert _finished(running.logs[i])
    log = read_log(running.logs[i])
    kinds = [record.type for record in log.raw_records]
    assert log.meta.metadata["box"] == f"b{i}"
    assert kinds.count("reinforcer_start") == kinds.count("reinforcer_end") == REINFORCERS
    assert "apparatus_disconnected" not in kinds
    commands = [json.loads(line) for line in running.levers[i].lines]
    assert commands == [{"cmd": "reinforcer", "op": 0, "duration": 0.005}] * REINFORCERS


def _assert_the_others_finished(running: _Running, *states: str, read: str = "") -> None:
    """Box 0 went through ``states``; ``read`` is what was read since the start."""
    out = running.started + read + running.command.stdout.read()
    others = {f"b{i}": ["running", "finished"] for i in range(1, BOXES)}
    assert _states(out) == {"b0": ["running", *states], **others}
    for i in range(1, BOXES):
        _assert_complete(running, i)


@pytest.mark.parametrize("eight", ["exit_time = 8\n"], ids=["exit_time"], indirect=True)
def test_a_port_that_stays_away_stops_no_box(eight: _Running) -> None:
    eight.fail_midway(eight.unplug)
    line = eight.next_line()
    assert "\tb0\tS-b0\tdisconnected\t" in line and str(eight.port) in line
    assert not _finished(eight.logs[0])  # the line comes while the box runs
    eight.press_until(lambda: eight.command.poll() is not None)

    # Box 0 goes on without its port until its exit_time.
    assert eight.command.returncode == 0
    _assert_the_others_finished(eight, "disconnected", "finished", read=line)
    assert _finished(eight.logs[0])
    records = read_log(eight.logs[0]).raw_records
    assert records[-1].timestamp - records[0].timestamp == pytest.approx(8, abs=0.5)
    kinds = [record.type for record in records]
    assert kinds.count("apparatus_disconnected") == 1
    assert "apparatus_reconnected" not in kinds
    assert FAIL_AFTER <= kinds.count("reinforcer_start") < REINFORCERS


def test_a_port_that_comes_back_is_used_again(eight: _Running, new_pty) -> None:  # noqa: F811
    eight.fail_midway(eight.unplug)
    gone = eight.next_line()
    first, eight.levers[0] = eight.levers[0], new_pty()
    eight.port.symlink_to(eight.levers[0].name)
    eight.press_until(lambda: eight.command.poll() is not None)

    assert eight.command.returncode == 0
    _assert_the_others_finished(eight, "disconnected", "reconnected", "finished", read=gone)
    # Box 0, too, got to its number of reinforcers, the last ones by the new port.
    assert _finished(eight.logs[0])
    kinds = [record.type for record in read_log(eight.logs[0]).raw_records]
    assert kinds.count("apparatus_disconnected") == kinds.count("apparatus_reconnected") == 1
    assert kinds.count("reinforcer_start") == kinds.count("reinforcer_end") == REINFORCERS
    sent = len(first.lines) + len(eight.levers[0].lines)
    assert eight.levers[0].lines
    assert REINFORCERS - kinds.count("reinforcer_undelivered") - 1 <= sent <= REINFORCERS


def test_a_box_that_is_killed_stops_only_itself(eight: _Running) -> None:
    eight.fail_midway(lambda: os.kill(eight.pids[0], signal.SIGKILL))
    eight.press_until(lambda: eight.command.poll() is not None)

    assert eight.command.returncode == 1
    _assert_the_others_finished(eight, "error")
    # A killed process writes nothing more: its log just stops.
    kinds = [record.type for record in read_log(eight.logs[0]).raw_records]
    assert kinds.count("reinforcer_start") >= FAIL_AFTER
    assert "apparatus_disconnected" not in kinds
    assert not _finished(eight.logs[0])


def test_every_box_finishes_when_the_starter_is_killed(eight: _Running) -> None:
    eight.fail_midway(eight.command.kill)
    eight.command.wait()
    assert not any(_finished(log) for log in eight.logs)
    eight.press_until(lambda: not any(_alive(pid) for pid in eight.pids))

    for i in range(BOXES):
        _assert_complete(eight, i)

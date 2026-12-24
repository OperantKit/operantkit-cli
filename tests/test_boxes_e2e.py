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


@pytest.fixture
def eight(tmp_path: Path, new_pty):  # noqa: F811
    levers = [new_pty() for _ in range(BOXES)]
    rows = [_serial_box(f"b{i}", lever.name, f"b{i}.okl") for i, lever in enumerate(levers)]
    command = _boxes(_table(tmp_path, DEFAULTS + "".join(rows)))
    pids: list[int] = []
    too_long = threading.Timer(TIMEOUT_S, command.kill)  # ends ``readline`` below
    too_long.start()
    try:
        lines = [command.stdout.readline() for _ in range(BOXES)]
        pids += [int(line.split("pid ")[1].split(",")[0]) for line in lines]
        too_long.cancel()
        logs = [tmp_path / f"b{i}.okl" for i in range(BOXES)]
        yield _Running(command, "".join(lines), pids, levers, logs)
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


def _assert_the_others_finished(running: _Running, state: str) -> None:
    out = running.started + running.command.stdout.read()
    others = {f"b{i}": ["running", "finished"] for i in range(1, BOXES)}
    assert _states(out) == {"b0": ["running", state], **others}
    for i in range(1, BOXES):
        _assert_complete(running, i)


def test_a_port_that_closes_stops_no_box(eight: _Running) -> None:
    eight.fail_midway(eight.levers[0].close)
    eight.press_until(lambda: eight.command.poll() is not None)

    # Box 0 goes on without its port until its max_duration.
    assert eight.command.returncode == 0
    _assert_the_others_finished(eight, "finished")
    records = read_log(eight.logs[0]).raw_records
    assert [r.type for r in records].count("apparatus_disconnected") == 1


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

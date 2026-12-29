"""Concurrent schedules on one serial port: ``op`` says which operandum.

The tests with fakes follow ``test_serial_backend``; the others run the
command as a process on a pseudo-terminal.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import ParsedRecord, read_log

from operantkit_cli.cli import main

from .test_boxes import _boxes, _serial_box, _table
from .test_reconnect import FEEDER, LEVER, Bench, bench  # noqa: F401  (bench is a fixture)
from .test_reinforcer_port import (  # noqa: F401
    TIMEOUT_S,
    FakeFeeder,
    Pty,
    _wait_for,
    new_pty,
)
from .test_serial_backend import FakeSerial

SCHEDULE = "Conc(FR2, FR3)"


class TwoLevers(FakeSerial):
    """Responds on operandum 0 and 1 in turn, from ``dies_at`` on not at all."""

    dies_at = float("inf")

    def __init__(self, clock: ManualClock, **kwargs: object) -> None:
        self.presses = 0
        super().__init__(clock, **kwargs)  # type: ignore[arg-type]

    def _line(self, ts: float) -> bytes:
        op = self.presses % 2
        self.presses += 1
        return (json.dumps({"op": op, "ts": ts, "kind": "response"}) + "\n").encode()

    def readline(self) -> bytes:
        if self.clock() >= self.dies_at:
            raise OSError(6, "Device not configured")
        return super().readline()


def _argv(output: Path, *extra: str, port: str = LEVER) -> list[str]:
    return [
        "run", "--backend", "serial", "--port", port, "--schedule", SCHEDULE,
        "--output", str(output), "--reinforcer-duration", "0.05", *extra,
    ]  # fmt: skip


def _of(output: Path, kind: str) -> list[ParsedRecord]:
    return [r for r in read_log(output, on_unknown="error").raw_records if r.type == kind]


def _operanda(output: Path, kind: str) -> list[int]:
    return [r.args["operandum"] for r in _of(output, kind)]


@pytest.mark.integration
def test_both_components_are_reinforced(tmp_path: Path, bench: Bench) -> None:  # noqa: F811
    port = TwoLevers(bench.clock)
    bench.ports[LEVER] = [port]
    output = tmp_path / "x.okl"
    assert main(_argv(output, "--exit-reinforcers", "10")) == 0

    responses = _operanda(output, "response")
    assert responses == [i % 2 for i in range(len(responses))]
    reinforcers = _operanda(output, "reinforcer_start")
    assert len(reinforcers) == 10 and set(reinforcers) == {0, 1}
    assert [c["op"] for c in port.commands] == reinforcers
    assert port.resets == 1 and port.closed


@pytest.mark.integration
def test_the_commands_can_go_to_another_port(tmp_path: Path, bench: Bench) -> None:  # noqa: F811
    lever, feeder = TwoLevers(bench.clock), FakeFeeder(bench.clock)
    bench.ports.update({LEVER: [lever], FEEDER: [feeder]})
    output = tmp_path / "x.okl"
    assert main(_argv(output, "--exit-reinforcers", "10", "--reinforcer-port", FEEDER)) == 0
    assert lever.commands == []
    assert {c["op"] for c in feeder.commands} == {0, 1}
    assert [c["op"] for c in feeder.commands] == _operanda(output, "reinforcer_start")


@pytest.mark.integration
def test_both_operanda_go_on_after_an_outage(tmp_path: Path, bench: Bench) -> None:  # noqa: F811
    first = TwoLevers(bench.clock)
    first.dies_at = bench.clock() + 2.0
    bench.ports[LEVER] = [first, bench.back_at(3.0, lambda: TwoLevers(bench.clock))]
    output = tmp_path / "x.okl"
    assert main(_argv(output, "--exit-time", "8")) == 0

    (gone,) = _of(output, "apparatus_disconnected")
    (back,) = _of(output, "apparatus_reconnected")
    assert gone.args["connection"] == back.args["connection"] == "both"
    for kind in ("response", "reinforcer_start"):
        after = {r.args["operandum"] for r in _of(output, kind) if r.timestamp > back.timestamp}
        assert after == {0, 1}


@pytest.mark.integration
def test_the_device_still_does_not_decide_a_concurrent_schedule(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    output = tmp_path / "x.okl"
    assert main(_argv(output, "--exit-reinforcers", "1", "--decision", "device")) == 2
    assert "--decision host" in capsys.readouterr().err
    assert bench.opened == [] and not output.exists()


def _press_until_over(command: subprocess.Popen, lever: Pty) -> None:
    """Respond on both operanda in turn until ``command`` has ended."""
    deadline = time.monotonic() + TIMEOUT_S
    n = 0
    while command.poll() is None:
        if time.monotonic() > deadline:
            command.kill()
            pytest.fail("the session did not end in time")
        lever.respond(n * 0.01, op=n % 2)
        n += 1
        time.sleep(0.01)


def _assert_both_components(output: Path, lever: Pty) -> None:
    assert set(_operanda(output, "response")) == {0, 1}
    reinforcers = _operanda(output, "reinforcer_start")
    assert len(reinforcers) == 6 and set(reinforcers) == {0, 1}
    _wait_for(lambda: len(lever.lines) == 6)
    assert [json.loads(line)["op"] for line in lever.lines] == reinforcers


@pytest.mark.integration
def test_on_a_pseudo_terminal(tmp_path: Path, new_pty) -> None:  # noqa: F811
    lever, output = new_pty(), tmp_path / "x.okl"
    argv = _argv(output, "--exit-reinforcers", "6", "--max-duration", "30", port=lever.name)
    command = subprocess.Popen([sys.executable, "-m", "operantkit_cli", *argv])
    _press_until_over(command, lever)
    assert command.returncode == 0
    _assert_both_components(output, lever)


@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals")
def test_a_box_with_a_concurrent_schedule(tmp_path: Path, new_pty) -> None:  # noqa: F811
    lever = new_pty()
    row = _serial_box(
        "b1", lever.name, "b1.okl",
        f'schedule = "{SCHEDULE}"\nexit_reinforcers = 6\n'
        "reinforcer_duration = 0.05\nmax_duration = 30\n",
    )  # fmt: skip
    command = _boxes(_table(tmp_path, row))
    _press_until_over(command, lever)
    out, err = command.communicate()
    assert command.returncode == 0, out + err
    _assert_both_components(tmp_path / "b1.okl", lever)

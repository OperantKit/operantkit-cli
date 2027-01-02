"""``operantkit-py run --backend serial`` (``--decision host``) when a port goes away.

The session goes on to its exit condition, and the log alone says when the
port was gone and which reinforcers were not sent. The fakes run on a
``ManualClock``; the last tests run the command as a process on
pseudo-terminals.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from experiment_io import connection
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import OklSink, ParsedRecord, read_log

import operantkit_cli.cli as cli
from operantkit_cli.cli import main

from .test_disconnect import GONE, NOT_WRITTEN, DyingSerial
from .test_reinforcer_port import TIMEOUT_S, Pty, _wait_for, new_pty  # noqa: F401
from .test_serial_backend import CLOCK_START, FakeSerial

LEVER, FEEDER = "/dev/cu.lever", "/dev/cu.feeder"
DEVICE_OFFSET = 1000.0  # ``FakeSerial``'s clock is ahead of the host's


class Bench:
    """Device names, and what each successive opening of one returns.

    The first opening is the command's; the later ones are attempts to
    reconnect. An exception in the list is raised, and the last entry is
    used again. A function is called to make the port when it is opened.
    """

    def __init__(self, clock: ManualClock) -> None:
        self.clock = clock
        self.ports: dict[str, list] = {}
        self.opened: list[tuple[str, float, bool]] = []
        self.bauds: set[tuple[str, int]] = set()

    def open(self, name: str, baud: int, *, exclusive: bool = False) -> object:
        self.bauds.add((name, baud))
        self.opened.append((name, self.clock() - CLOCK_START, exclusive))
        queue = self.ports[name]
        found = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(found, Exception):
            raise found
        return found() if callable(found) else found

    def back_at(self, seconds: float, make: Callable[[], object]) -> Callable[[], object]:
        """Return an opening that fails until ``seconds`` into the session."""

        def attempt() -> object:
            if self.clock() < CLOCK_START + seconds:
                raise OSError(2, "No such file or directory")
            return make()

        return attempt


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


def _argv(output: Path, *extra: str) -> list[str]:
    return [
        "run", "--backend", "serial", "--port", LEVER, "--schedule", "CRF",
        "--output", str(output), "--reinforcer-duration", "0.05", *extra,
    ]  # fmt: skip


def _of(output: Path, kind: str) -> list[ParsedRecord]:
    return [r for r in read_log(output, on_unknown="error").raw_records if r.type == kind]


def _since_start(record: ParsedRecord) -> float:
    return record.timestamp - CLOCK_START


@pytest.mark.integration
def test_the_log_alone_tells_the_outage(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    first = DyingSerial(bench.clock)  # gone 1.0 s into the session
    bench.ports[LEVER] = [first, bench.back_at(2.9, lambda: FakeSerial(bench.clock))]

    assert main(_argv(output, "--exit-time", "5")) == 0

    (gone,) = _of(output, "apparatus_disconnected")
    (back,) = _of(output, "apparatus_reconnected")
    (resumed,) = _of(output, "apparatus_resumed")
    assert _since_start(gone) == pytest.approx(1.0, abs=0.01)
    assert gone.args == {
        "operation": "read",
        "host_time": gone.timestamp,
        "device_time": pytest.approx(CLOCK_START + 0.9 + DEVICE_OFFSET),
        "cause": GONE,
        "connection": "both",
    }
    assert _since_start(back) == pytest.approx(3.0, abs=0.02)  # an attempt every 0.5 s
    assert back.args["connection"] == "both"
    assert back.args["host_time"] == back.timestamp
    assert back.args["outage"] == pytest.approx(back.timestamp - gone.timestamp)

    records = read_log(output).raw_records
    responses = [r for r in records if r.type == "response"]
    assert not [r for r in responses if gone.timestamp <= r.timestamp <= back.timestamp]
    after = next(r for r in responses if r.timestamp > back.timestamp)
    assert records.index(resumed) > records.index(after)
    assert resumed.args == {
        "device_time": after.args["device_time"],
        "device_restarted": False,  # the clock went on at the host's pace
        "lost_lines": None,
    }
    times = [r.timestamp for r in records]
    assert times == sorted(times)
    assert _since_start(records[-1]) == pytest.approx(5.0, abs=0.1)
    assert records[-1].args["to"] == "FINISHED"
    assert first.closed
    # The lock is asked for again, as in the first opening.
    assert all(name == LEVER and exclusive for name, _, exclusive in bench.opened)
    err = capsys.readouterr().err
    assert f"operantkit-py: {LEVER} was disconnected 1 time, 2.0 s in total" in err
    assert str(output) in err


@pytest.mark.integration
@pytest.mark.parametrize(
    ("offset", "restarted"),
    [
        (-CLOCK_START - 3.0, True),  # the clock began again near zero
        (DEVICE_OFFSET - 1.0, None),  # behind, as when kept responses are sent late
        (DEVICE_OFFSET + 60.0, None),
    ],
)
def test_a_device_clock_that_did_not_just_go_on(
    tmp_path: Path, bench: Bench, offset: float, restarted: bool | None
) -> None:
    output = tmp_path / "x.okl"
    back = bench.back_at(2.9, lambda: FakeSerial(bench.clock, device_offset=offset))
    bench.ports[LEVER] = [DyingSerial(bench.clock), back]
    assert main(_argv(output, "--exit-time", "5")) == 0
    (resumed,) = _of(output, "apparatus_resumed")
    assert resumed.args["device_restarted"] is restarted


@pytest.mark.integration
def test_without_a_response_before_the_outage_a_restart_cannot_be_told(
    tmp_path: Path, bench: Bench
) -> None:
    output = tmp_path / "x.okl"
    bench.ports[LEVER] = [
        DyingSerial(bench.clock, interval=9.0),
        lambda: FakeSerial(bench.clock),
    ]
    assert main(_argv(output, "--exit-time", "3")) == 0
    assert _of(output, "apparatus_disconnected")[0].args["device_time"] is None
    assert _of(output, "apparatus_resumed")[0].args["device_restarted"] is None


@pytest.mark.integration
def test_a_port_that_stays_away_does_not_end_the_session(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    bench.ports[LEVER] = [DyingSerial(bench.clock), OSError(2, "No such file or directory")]

    assert main(_argv(output, "--exit-time", "5")) == 0

    assert len(_of(output, "apparatus_disconnected")) == 1
    assert _of(output, "apparatus_reconnected") == _of(output, "apparatus_resumed") == []
    last = read_log(output).raw_records[-1]
    assert (last.type, last.args["to"]) == ("state_change", "FINISHED")
    assert _since_start(last) == pytest.approx(5.0, abs=0.01)
    err = capsys.readouterr().err
    assert f"{LEVER} was disconnected 1 time, 4.0 s in total, and is still gone" in err


@pytest.mark.integration
def test_every_outage_is_in_the_log(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"

    def dying_again() -> DyingSerial:
        port = DyingSerial(bench.clock)
        port.dies_at = CLOCK_START + 3.0
        return port

    bench.ports[LEVER] = [
        DyingSerial(bench.clock),
        OSError(2, "gone"),
        dying_again,
        OSError(2, "gone"),
        lambda: FakeSerial(bench.clock),
    ]
    assert main(_argv(output, "--exit-time", "6")) == 0
    kinds = [
        r.type for r in read_log(output).raw_records if r.type.startswith("apparatus_")
    ]
    one = ["apparatus_disconnected", "apparatus_reconnected", "apparatus_resumed"]
    assert kinds == one * 2
    assert f"{LEVER} was disconnected 2 times" in capsys.readouterr().err


@pytest.mark.integration
def test_a_command_that_fails_is_a_reinforcer_that_may_not_have_arrived(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    first = DyingSerial(bench.clock)
    first.read_fails, first.dies_at = False, CLOCK_START + 0.5
    second = FakeSerial(bench.clock)
    bench.ports[LEVER] = [first, second]

    assert main(_argv(output, "--exit-reinforcers", "5")) == 0

    (gone,) = _of(output, "apparatus_disconnected")
    assert (gone.args["operation"], gone.args["cause"]) == ("write", NOT_WRITTEN)
    (lost,) = _of(output, "reinforcer_undelivered")
    starts = _of(output, "reinforcer_start")
    assert len(starts) == len(_of(output, "reinforcer_end")) == 5
    assert lost.args["id"] == starts[1].args["id"]  # the second command did not go out
    assert lost.args["operandum"] == starts[1].args["operandum"]
    assert lost.args["reason"] == "write_failed"
    assert (len(first.commands), len(second.commands)) == (1, 3)  # and is not sent later
    assert "1 reinforcer command was not sent" in capsys.readouterr().err


@pytest.mark.integration
def test_a_lost_feeder_leaves_the_responses_alone(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    feeder = DyingSerial(bench.clock)
    lever = FakeSerial(bench.clock)
    second = FakeSerial(bench.clock)
    bench.ports = {
        LEVER: [lever],
        FEEDER: [feeder, bench.back_at(2.9, lambda: second)],
    }
    argv = _argv(output, "--exit-time", "5", "--reinforcer-port", FEEDER)
    assert main([*argv, "--reinforcer-baud", "9600"]) == 0

    (gone,) = _of(output, "apparatus_disconnected")
    (back,) = _of(output, "apparatus_reconnected")
    assert gone.args["connection"] == back.args["connection"] == "reinforcers"
    assert gone.args["device_time"] is None  # nothing the feeder sends is read
    assert _of(output, "apparatus_resumed") == []
    during = [r for r in _of(output, "response") if gone.timestamp < r.timestamp < back.timestamp]
    assert len(during) >= 5
    lost = _of(output, "reinforcer_undelivered")
    assert [r.args["reason"] for r in lost] == ["write_failed"] + ["disconnected"] * (len(lost) - 1)
    assert len(lost) > 1
    starts = {r.args["id"]: r.timestamp for r in _of(output, "reinforcer_start")}
    assert [starts[r.args["id"]] for r in lost] == [
        t for t in starts.values() if gone.timestamp - 0.001 <= t < back.timestamp
    ]
    assert len(starts) - len(lost) == len(feeder.commands) + len(second.commands)
    assert [name for name, _, _ in bench.opened].count(LEVER) == 1
    # The feeder is opened again the way it was: at its own rate and without a lock.
    assert bench.bauds == {(LEVER, 115200), (FEEDER, 9600)}
    assert not any(exclusive for name, _, exclusive in bench.opened if name == FEEDER)
    err = capsys.readouterr().err
    assert f"{FEEDER} was disconnected 1 time" in err
    assert f"{LEVER} was" not in err
    assert f"{len(lost)} reinforcer commands were not sent" in err


@pytest.mark.integration
def test_a_lost_response_port_leaves_the_feeder_alone(tmp_path: Path, bench: Bench) -> None:
    output = tmp_path / "x.okl"
    bench.ports = {
        LEVER: [DyingSerial(bench.clock), lambda: FakeSerial(bench.clock)],
        FEEDER: [FakeSerial(bench.clock)],
    }
    assert main(_argv(output, "--reinforcer-port", FEEDER, "--exit-time", "3")) == 0
    assert _of(output, "apparatus_disconnected")[0].args["connection"] == "responses"
    assert _of(output, "apparatus_resumed")
    assert _of(output, "reinforcer_undelivered") == []


@pytest.mark.integration
def test_share_port_holds_for_the_reopened_port(tmp_path: Path, bench: Bench) -> None:
    bench.ports[LEVER] = [DyingSerial(bench.clock), lambda: FakeSerial(bench.clock)]
    assert main(_argv(tmp_path / "x.okl", "--share-port", "--exit-time", "3")) == 0
    assert [exclusive for _, _, exclusive in bench.opened] == [False, False]


@pytest.mark.integration
@pytest.mark.parametrize("dies_at", [CLOCK_START + 1.0, float("inf")])
def test_a_port_that_does_not_close_does_not_fail_a_finished_session(
    tmp_path: Path, bench: Bench, dies_at: float
) -> None:
    first = DyingSerial(bench.clock)
    first.dies_at, first.close_fails_from = dies_at, 1
    bench.ports[LEVER] = [first, lambda: FakeSerial(bench.clock)]
    assert main(_argv(tmp_path / "x.okl", "--exit-time", "3")) == 0


@pytest.mark.integration
def test_an_error_after_an_outage_still_reports_the_outage(
    tmp_path: Path, bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    bench.ports[LEVER] = [DyingSerial(bench.clock), lambda: FakeSerial(bench.clock)]
    with pytest.raises(RuntimeError, match="did not finish"):
        main(_argv(output, "--exit-time", "60", "--max-steps", "3000"))
    assert f"{LEVER} was disconnected 1 time" in capsys.readouterr().err


# ----------------------------------------------------------------------
# The command as a process
# ----------------------------------------------------------------------

posix = pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals and signals")


def _spawn(output: Path, port: Path, *extra: str) -> subprocess.Popen:
    argv = _argv(output, "--reinforcer-duration", "0.005", *extra)
    argv[argv.index(LEVER)] = str(port)
    return subprocess.Popen(
        [sys.executable, "-m", "operantkit_cli", *argv],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _press(lever: Pty, until: Callable[[], object]) -> None:
    """Respond every 20 ms on one clock until ``until``."""
    deadline = time.monotonic() + TIMEOUT_S
    while not until():
        assert time.monotonic() < deadline, "timed out"
        lever.respond(time.monotonic())
        time.sleep(0.02)


@posix
@pytest.mark.integration
def test_unplugged_and_plugged_in_again(tmp_path: Path, new_pty) -> None:  # noqa: F811
    pytest.importorskip("serial", reason="needs pyserial")
    output, port = tmp_path / "x.okl", tmp_path / "port"
    first, second = new_pty(), new_pty()
    port.symlink_to(first.name)
    run = _spawn(output, port, "--exit-time", "4")
    _press(first, lambda: len(first.lines) >= 3)
    port.unlink()
    first.close()
    _wait_for(lambda: "\tapparatus_disconnected\t" in output.read_text(encoding="utf-8"))
    time.sleep(0.7)
    port.symlink_to(second.name)
    _press(second, lambda: run.poll() is not None)

    _, err = run.communicate()
    assert run.returncode == 0, err
    assert "was disconnected 1 time" in err
    assert second.lines  # reinforcers go out again
    (gone,) = _of(output, "apparatus_disconnected")
    (back,) = _of(output, "apparatus_reconnected")
    (resumed,) = _of(output, "apparatus_resumed")
    assert 0.6 < back.args["outage"] == pytest.approx(back.timestamp - gone.timestamp)
    assert resumed.args["device_restarted"] is False


@posix
@pytest.mark.integration
def test_a_kill_during_the_outage_leaves_the_disconnect_in_the_log(
    tmp_path: Path, new_pty  # noqa: F811
) -> None:
    pytest.importorskip("serial", reason="needs pyserial")
    output = tmp_path / "x.okl"
    lever = new_pty()
    run = _spawn(output, Path(lever.name), "--exit-time", "60")
    _press(lever, lambda: len(lever.lines) >= 3)
    lever.close()
    time.sleep(1.0)
    assert run.poll() is None
    os.kill(run.pid, signal.SIGKILL)
    run.communicate()

    records = read_log(output, on_unknown="error").raw_records
    assert [r.type for r in records].count("apparatus_disconnected") == 1
    assert output.read_text(encoding="utf-8").endswith("\n")


def test_the_disconnect_is_written_without_a_later_line(
    tmp_path: Path, bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No line about the port waits for a later one."""
    order: list[str] = []
    append = OklSink._append

    def record(self: OklSink, line: str) -> None:
        append(self, line)
        kind = line.split("\t")[1]
        _wait_for(lambda: self.output_path.read_text("utf-8").endswith(line + "\n"))
        order.append(kind)

    monkeypatch.setattr(OklSink, "_append", record)
    seen_at_reopen: list[str] = []

    def reopened() -> FakeSerial:
        seen_at_reopen.extend(order)
        return FakeSerial(bench.clock)

    bench.ports[LEVER] = [DyingSerial(bench.clock), reopened]
    assert main(_argv(tmp_path / "x.okl", "--exit-time", "3")) == 0
    assert seen_at_reopen[-1] == "apparatus_disconnected"

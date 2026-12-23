"""``--port`` belongs to one reader; writers may join, and so may ``--share-port``.

Two programs that read one serial port split its lines between them, so the
second is refused before it touches the port. The tests run the command as
separate processes on pseudo-terminals.
"""

from __future__ import annotations

import errno
import subprocess
import sys
import time
from pathlib import Path

import pytest
from session_recorder import read_log

import operantkit_cli.cli as cli
from operantkit_cli.cli import main

from .test_reinforcer_port import (  # noqa: F401  (new_pty is a fixture)
    TIMEOUT_S,
    Pty,
    _press_until_done,
    _spawn,
    _starts,
    _wait_for,
    new_pty,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows opens a serial port for one program at a time"
)


def _run(output: Path, port: str, *extra: str, n: int = 40) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable, "-m", "operantkit_cli", "run", "--backend", "serial",
            "--port", port, "--schedule", "CRF", "--output", str(output),
            "--exit-reinforcers", str(n), "--reinforcer-duration", "0.005",
            "--max-duration", "30", *extra,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )  # fmt: skip


def _run_until(output: Path, port: str, exit_time: str, max_duration: str) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable, "-m", "operantkit_cli", "run", "--backend", "serial",
            "--port", port, "--schedule", "CRF", "--output", str(output),
            "--exit-time", exit_time, "--max-duration", max_duration,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )  # fmt: skip


@pytest.mark.integration
def test_a_second_reader_is_refused_and_the_first_log_stays_whole(
    tmp_path: Path, new_pty  # noqa: F811
) -> None:
    lever = new_pty()
    first = _run(tmp_path / "first.okl", lever.name, n=100_000)
    _wait_for((tmp_path / "first.okl").exists)
    time.sleep(0.2)

    def responses() -> int:
        records = read_log(tmp_path / "first.okl").raw_records
        return [r.type for r in records].count("response")

    try:
        lever.respond(0.0)
        _wait_for(lambda: responses() == 1)
        sent = 1
        second = _run(tmp_path / "second.okl", lever.name)
        while second.poll() is None and sent < 1000:  # responding goes on meanwhile
            lever.respond(sent * 0.02)
            sent += 1
            time.sleep(0.02)
        _, err = second.communicate(timeout=TIMEOUT_S)
        assert second.returncode == 2
        assert lever.name in err and "another program" in err and "--share-port" in err
        assert not (tmp_path / "second.okl").exists()
        _wait_for(lambda: responses() == sent)
        assert first.poll() is None
    finally:
        first.kill()
        first.communicate()
    assert "shared_port" not in read_log(tmp_path / "first.okl").meta.metadata


@pytest.mark.integration
def test_a_writer_can_join_a_port_that_is_being_read(tmp_path: Path, new_pty) -> None:  # noqa: F811
    """The first session's response device is also the second one's feeder."""
    both, lever = new_pty(), new_pty()
    first = _run(tmp_path / "first.okl", both.name, n=30)
    _wait_for((tmp_path / "first.okl").exists)
    second = _spawn(tmp_path / "second.okl", lever, both.name, 25)
    _press_until_done([(first, both), (second, lever)])
    for run in (first, second):
        _, err = run.communicate()
        assert run.returncode == 0, err
    time.sleep(0.1)
    assert [_starts(tmp_path / f"{n}.okl") for n in ("first", "second")] == [30, 25]
    assert len(both.lines) == 55


@pytest.mark.integration
def test_share_port_runs_anyway_and_the_log_says_so(tmp_path: Path, new_pty) -> None:  # noqa: F811
    lever = new_pty()
    holder = cli._open_serial(lever.name, 115200, exclusive=True)
    try:
        run = _run(tmp_path / "x.okl", lever.name, "--share-port", "--exit-reinforcers", "3")
        _press_until_done([(run, lever)])
        _, err = run.communicate()
        assert run.returncode == 0, err
    finally:
        holder.close()
    assert read_log(tmp_path / "x.okl").meta.metadata["shared_port"] is True


@pytest.mark.integration
def test_share_port_still_locks_a_free_port(new_pty) -> None:  # noqa: F811
    """A later session without the option must see that the port is read."""
    lever = new_pty()
    holder = cli._open_response_port(lever.name, 115200, share=True)
    try:
        with pytest.raises(ValueError, match="--share-port"):
            cli._open_response_port(lever.name, 115200, share=False)
    finally:
        holder.close()


@pytest.mark.integration
def test_a_shared_port_stays_locked_until_the_last_reader_is_gone(new_pty) -> None:  # noqa: F811
    lever = new_pty()
    first = cli._open_response_port(lever.name, 115200, share=True)
    second = cli._open_response_port(lever.name, 115200, share=True)
    first.close()
    try:
        with pytest.raises(ValueError, match="--share-port"):
            cli._open_response_port(lever.name, 115200, share=False)
    finally:
        second.close()
    cli._open_response_port(lever.name, 115200, share=False).close()


@pytest.mark.integration
def test_a_session_without_a_time_limit_can_still_be_asked_for(
    tmp_path: Path, new_pty  # noqa: F811
) -> None:
    run = _run_until(tmp_path / "x.okl", new_pty().name, "inf", "1")
    _, err = run.communicate(timeout=TIMEOUT_S)
    assert run.returncode == 0, err


@pytest.mark.unit
def test_a_device_without_locks_is_opened_without_one(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[bool] = []

    def open_fake(port: str, baud: int, *, exclusive: bool = False) -> str:
        asked.append(exclusive)
        if exclusive:
            raise OSError(errno.ENOTSUP, "Could not exclusively lock port")
        return "opened"

    monkeypatch.setattr(cli, "_open_serial", open_fake)
    assert cli._open_response_port("/dev/x", 115200, share=False) == "opened"
    assert asked == [True, False]


@pytest.mark.integration
def test_share_port_needs_the_serial_backend(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    argv = ["run", "--schedule", "CRF", "--output", str(output), "--exit-reinforcers", "1"]
    assert main([*argv, "--share-port"]) == 2
    assert "--share-port requires --backend serial" in capsys.readouterr().err

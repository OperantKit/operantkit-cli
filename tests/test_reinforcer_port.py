"""``--reinforcer-port``: responses from one connection, reinforcers to another.

The tests with fakes follow ``test_serial_backend``. The others run the
command as separate processes on pseudo-terminals or a local TCP socket, so
they use pyserial and the wall clock; they are skipped where those are missing.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import read_log

import operantkit_cli.cli as cli
from operantkit_cli.cli import main
from operantkit_cli.reinforcer_port import ReinforcerPort

from .test_disconnect import NOT_WRITTEN, DyingSerial
from .test_serial_backend import CLOCK_START, FakeSerial

LEVER = "/dev/cu.lever"
FEEDER = "/dev/cu.feeder"
TIMEOUT_S = 60


class FakeFeeder(FakeSerial):
    """A port that must only be written to."""

    def readline(self) -> bytes:
        raise AssertionError("the reinforcer port was read")

    def read(self, size: int = 1) -> bytes:
        raise AssertionError("the reinforcer port was read")

    def reset_input_buffer(self) -> None:
        raise AssertionError("the reinforcer port's input was discarded")


class DyingFeeder(DyingSerial):
    """A feeder whose writes fail from ``dies_at`` on."""


def _argv(output: Path, *extra: str, port: str = LEVER) -> list[str]:
    return [
        "run", "--backend", "serial", "--port", port, "--schedule", "CRF",
        "--output", str(output), "--exit-reinforcers", "5",
        "--reinforcer-duration", "0.05", *extra,
    ]  # fmt: skip


@pytest.fixture
def ports(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Open ``LEVER`` as a responding device and ``FEEDER`` as a write-only one."""
    clock = ManualClock()
    clock.advance(CLOCK_START)
    state: dict = {"lever": FakeSerial(clock), "feeder": FakeFeeder(clock), "opened": []}

    def open_fake(port: str, baud: int, **_: object) -> FakeSerial:
        state["opened"].append((port, baud))
        found = state["lever"] if port == LEVER else state["feeder"]
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(cli, "_open_serial", open_fake)
    monkeypatch.setattr(cli, "_serial_clock", lambda: clock)
    return state


def _starts(output: Path) -> int:
    return [r.type for r in read_log(output).raw_records].count("reinforcer_start")


@pytest.mark.integration
def test_commands_go_to_the_reinforcer_port_only(tmp_path: Path, ports: dict) -> None:
    output = tmp_path / "x.okl"
    assert main(_argv(output, "--reinforcer-port", FEEDER)) == 0
    assert ports["opened"] == [(LEVER, 115200), (FEEDER, 115200)]
    assert ports["lever"].commands == []
    assert ports["feeder"].commands == [{"cmd": "reinforcer", "op": 0, "duration": 0.05}] * 5
    assert ports["lever"].closed and ports["feeder"].closed
    assert _starts(output) == 5
    assert read_log(output).meta.metadata.get("reinforcer_port") == FEEDER


@pytest.mark.integration
@pytest.mark.parametrize("extra", [(), ("--reinforcer-port", LEVER)])
def test_one_connection_when_both_are_the_same_port(
    tmp_path: Path, ports: dict, extra: tuple[str, ...]
) -> None:
    output = tmp_path / "x.okl"
    assert main(_argv(output, *extra)) == 0
    assert ports["opened"] == [(LEVER, 115200)]
    assert len(ports["lever"].commands) == 5
    assert "reinforcer_port" not in read_log(output).meta.metadata


@pytest.mark.integration
def test_the_reinforcer_port_can_have_its_own_baud_rate(tmp_path: Path, ports: dict) -> None:
    argv = _argv(
        tmp_path / "x.okl", "--baud", "57600",
        "--reinforcer-port", FEEDER, "--reinforcer-baud", "9600",
    )  # fmt: skip
    assert main(argv) == 0
    assert ports["opened"] == [(LEVER, 57600), (FEEDER, 9600)]


@pytest.mark.integration
def test_the_reinforcer_port_follows_baud_by_default(tmp_path: Path, ports: dict) -> None:
    argv = _argv(tmp_path / "x.okl", "--baud", "57600", "--reinforcer-port", FEEDER)
    assert main(argv) == 0
    assert ports["opened"] == [(LEVER, 57600), (FEEDER, 57600)]


@pytest.mark.integration
def test_a_reinforcer_port_that_does_not_open_closes_the_other(
    tmp_path: Path, ports: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    ports["feeder"] = OSError(2, "No such file or directory", FEEDER)
    output = tmp_path / "x.okl"
    assert main(_argv(output, "--reinforcer-port", FEEDER)) == 2
    assert FEEDER in capsys.readouterr().err
    assert ports["lever"].closed
    assert not output.exists()


@pytest.mark.integration
def test_losing_the_reinforcer_port_ends_the_log(
    tmp_path: Path, ports: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    feeder = DyingFeeder(ports["lever"].clock)
    feeder.read_fails = False
    ports["feeder"] = feeder
    output = tmp_path / "x.okl"

    assert main(_argv(output, "--reinforcer-port", FEEDER)) == 3

    last = output.read_text(encoding="utf-8").splitlines()[-1].split("\t")
    assert (last[1], last[2], last[5]) == ("apparatus_disconnected", "write", NOT_WRITTEN)
    err = capsys.readouterr().err
    assert f"reinforcer port: {FEEDER}" in err
    assert f"the log is valid up to the disconnect: {output}\n" in err
    assert ports["lever"].closed and feeder.closed


@pytest.mark.integration
@pytest.mark.parametrize(
    ("argv_tail", "reason"),
    [
        (["--reinforcer-port", FEEDER], "--reinforcer-port requires --backend serial"),
        (["--reinforcer-baud", "9600"], "--reinforcer-baud requires --backend serial"),
        (
            ["--backend", "serial", "--port", LEVER, "--reinforcer-baud", "9600"],
            "--reinforcer-baud requires --reinforcer-port",
        ),
        (
            ["--backend", "serial", "--port", LEVER, "--reinforcer-port", LEVER,
             "--reinforcer-baud", "9600"],
            "are the same port",
        ),
        (
            ["--backend", "serial", "--port", LEVER, "--decision", "device",
             "--reinforcer-port", FEEDER],
            "--reinforcer-port cannot be used with --decision device",
        ),
    ],
)  # fmt: skip
def test_options_that_do_not_fit_are_refused(
    tmp_path: Path,
    ports: dict,
    capsys: pytest.CaptureFixture[str],
    argv_tail: list[str],
    reason: str,
) -> None:
    output = tmp_path / "x.okl"
    argv = ["run", "--schedule", "CRF", "--output", str(output), "--exit-reinforcers", "1"]
    assert main([*argv, *argv_tail]) == 2
    assert reason in capsys.readouterr().err
    assert ports["opened"] == []
    assert not output.exists()


# --- separate processes on real file descriptors ---------------------------


class Pty:
    """A pseudo-terminal: ``name`` for the command, ``master`` for the device."""

    def __init__(self) -> None:
        pty = pytest.importorskip("pty", reason="needs pseudo-terminals")
        pytest.importorskip("serial", reason="needs pyserial")
        import tty

        self.master, self._slave = pty.openpty()
        tty.setraw(self._slave)
        os.set_blocking(self.master, False)
        self.name = os.ttyname(self._slave)
        self.lines: list[bytes] = []
        self._rest = b""
        self._open = True
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        import select

        while self._open:
            ready, _, _ = select.select([self.master], [], [], 0.02)
            if not ready:
                continue
            try:
                self._rest += os.read(self.master, 4096)
            except OSError:
                return
            *whole, self._rest = self._rest.split(b"\n")
            self.lines += whole

    def respond(self, ts: float) -> None:
        line = json.dumps({"op": 0, "ts": ts, "kind": "response"}) + "\n"
        try:
            os.write(self.master, line.encode())
        except BlockingIOError:  # nobody reads the port any more
            pass

    def close(self) -> None:
        if self._open:
            self._open = False
            self._thread.join()
            os.close(self.master)
            os.close(self._slave)


@pytest.fixture
def new_pty():
    made: list[Pty] = []

    def make() -> Pty:
        made.append(Pty())
        return made[-1]

    yield make
    for each in made:
        each.close()


def _spawn(output: Path, lever: Pty, feeder: str, n: int) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable, "-m", "operantkit_cli", "run", "--backend", "serial",
            "--port", lever.name, "--reinforcer-port", feeder, "--schedule", "CRF",
            "--output", str(output), "--exit-reinforcers", str(n),
            "--reinforcer-duration", "0.005", "--max-duration", "30",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )  # fmt: skip


def _press_until_done(runs: list[tuple[subprocess.Popen, Pty]]) -> None:
    """Press every lever at the same moment, again and again, until all runs end."""
    deadline = time.monotonic() + TIMEOUT_S
    n = 0
    while any(run.poll() is None for run, _ in runs):
        if time.monotonic() > deadline:
            for run, _ in runs:
                run.kill()
            pytest.fail("the sessions did not end")
        n += 1
        for run, lever in runs:
            if run.poll() is None:
                lever.respond(n * 0.02)
        time.sleep(0.02)


@pytest.mark.integration
def test_two_sessions_share_one_feeder(tmp_path: Path, new_pty) -> None:
    """Every command of both sessions reaches the feeder whole, and is logged once."""
    levers = [new_pty(), new_pty()]
    feeder = new_pty()
    outputs = [tmp_path / "a.okl", tmp_path / "b.okl"]
    wanted = [60, 80]
    runs = [
        (_spawn(out, lever, feeder.name, n), lever)
        for out, lever, n in zip(outputs, levers, wanted, strict=True)
    ]
    _press_until_done(runs)
    for run, _ in runs:
        _, err = run.communicate()
        assert run.returncode == 0, err
    time.sleep(0.1)

    assert [_starts(out) for out in outputs] == wanted
    commands = [json.loads(line) for line in feeder.lines]  # a broken line raises
    assert commands == [{"cmd": "reinforcer", "op": 0, "duration": 0.005}] * sum(wanted)
    assert feeder._rest == b""
    assert [lever.lines for lever in levers] == [[], []]


class TcpFeeder:
    """A feeder that listens on the network and takes several connections."""

    def __init__(self) -> None:
        self.server = socket.create_server(("127.0.0.1", 0))
        self.url = f"socket://127.0.0.1:{self.server.getsockname()[1]}"
        self.received: list[bytes] = []
        self.connections: list[socket.socket] = []
        self.threads: list[threading.Thread] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.connections.append(conn)
            thread = threading.Thread(target=self._read, args=(conn,), daemon=True)
            self.threads.append(thread)
            thread.start()

    def _read(self, conn: socket.socket) -> None:
        data = b""
        try:
            while chunk := conn.recv(4096):
                data += chunk
                *whole, data = data.split(b"\n")
                self.received += whole
        except OSError:
            pass
        if data:
            self.received.append(data)

    def hang_up(self) -> None:
        for conn in self.connections:
            conn.shutdown(socket.SHUT_RDWR)
            conn.close()

    def close(self) -> None:
        self.server.close()


@pytest.fixture
def tcp_feeder():
    pytest.importorskip("serial", reason="needs pyserial")
    feeder = TcpFeeder()
    yield feeder
    feeder.close()


@pytest.mark.integration
def test_two_sessions_share_a_feeder_on_the_network(
    tmp_path: Path, new_pty, tcp_feeder: TcpFeeder
) -> None:
    levers = [new_pty(), new_pty()]
    outputs = [tmp_path / "a.okl", tmp_path / "b.okl"]
    runs = [
        (_spawn(out, lever, tcp_feeder.url, 20), lever)
        for out, lever in zip(outputs, levers, strict=True)
    ]
    _press_until_done(runs)
    for run, _ in runs:
        _, err = run.communicate()
        assert run.returncode == 0, err
    for thread in tcp_feeder.threads:
        thread.join(timeout=5)

    assert [_starts(out) for out in outputs] == [20, 20]
    commands = [json.loads(line) for line in tcp_feeder.received]
    assert commands == [{"cmd": "reinforcer", "op": 0, "duration": 0.005}] * 40


def _wait_for(condition) -> None:
    deadline = time.monotonic() + TIMEOUT_S
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["pty", "network"])
def test_a_feeder_that_goes_away_is_not_logged_as_delivering(
    tmp_path: Path, new_pty, tcp_feeder: TcpFeeder, kind: str
) -> None:
    """The first command after the loss ends the session; none is lost silently."""
    lever = new_pty()
    wired = new_pty()
    target = wired.name if kind == "pty" else tcp_feeder.url
    received = wired.lines if kind == "pty" else tcp_feeder.received
    output = tmp_path / "x.okl"
    run = _spawn(output, lever, target, 1000)
    sent = 0
    while len(received) < 3:
        assert run.poll() is None and sent < 3000
        sent += 1
        lever.respond(sent * 0.02)
        time.sleep(0.02)
    time.sleep(0.2)  # let the last delivery end
    delivered = len(received)
    if kind == "pty":
        wired.close()
    else:
        tcp_feeder.hang_up()
    time.sleep(0.1)
    lever.respond(1e3)

    _, err = run.communicate(timeout=TIMEOUT_S)
    assert run.returncode == 3, err
    types = [r.type for r in read_log(output).raw_records]
    assert types.count("reinforcer_end") == delivered
    assert types.count("reinforcer_start") == delivered + 1
    last = output.read_text(encoding="utf-8").splitlines()[-1].split("\t")
    assert last[1:3] == ["apparatus_disconnected", "write"]
    assert f"reinforcer port: {target}" in err


@pytest.mark.unit
def test_what_a_loopback_port_returns_does_not_fill_it_up() -> None:
    pytest.importorskip("serial", reason="needs pyserial")
    port = ReinforcerPort(cli._open_serial("loop://", 115200), "loop://")
    writer = threading.Thread(
        target=lambda: [port.write(b"x" * 100) for _ in range(100)], daemon=True
    )
    writer.start()
    writer.join(timeout=10)
    assert not writer.is_alive()
    port.close()


@pytest.mark.integration
def test_an_unknown_url_scheme_is_an_input_error(
    tmp_path: Path, new_pty, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    argv = _argv(output, "--reinforcer-port", "nosuch://feeder", port=new_pty().name)
    assert main(argv) == 2
    assert "nosuch" in capsys.readouterr().err
    assert not output.exists()

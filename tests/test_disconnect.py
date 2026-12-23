"""``operant run --backend serial`` when the port goes away mid-session.

The fakes follow pyserial opened with ``timeout=0`` (see
``test_serial_backend`` and ``test_decision``); from ``dies_at`` on, reads
and/or writes raise an ``OSError`` the way ``serial.SerialException`` does.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import ReinforcerEndEvent, ReinforcerStartEvent, read_log

import operantkit_cli.cli as cli
from operantkit_cli.cli import main

from .test_decision import DEVICE_START, FakeDevice
from .test_serial_backend import CLOCK_START, FakeSerial

GONE = "read failed: [Errno 6] Device not configured"
NOT_WRITTEN = "write failed: [Errno 6] Device not configured"


class SerialException(OSError):  # noqa: N818 - named after pyserial's class
    """Stands in for ``serial.SerialException``."""


class _Dying:
    """Mixin: from ``dies_at`` on, the port raises."""

    dies_at = CLOCK_START + 1.0
    read_fails = True
    write_fails = True
    closes = 0
    close_fails_from: float = float("inf")  # the n-th close and later ones raise

    def readline(self) -> bytes:
        if self.read_fails and self.clock() >= self.dies_at:
            raise SerialException(GONE)
        return super().readline()

    def write(self, data: object) -> int:
        if self.write_fails and self.clock() >= self.dies_at:
            raise SerialException(NOT_WRITTEN)
        return super().write(data)

    def close(self) -> None:
        super().close()
        self.closes += 1
        if self.closes >= self.close_fails_from:
            raise SerialException("close failed")


class DyingSerial(_Dying, FakeSerial):
    pass


class DyingDevice(_Dying, FakeDevice):
    pass


@pytest.fixture
def serial_port(monkeypatch: pytest.MonkeyPatch):
    """Return a function that routes ``--backend serial`` to a dying fake."""
    clock = ManualClock()
    clock.advance(CLOCK_START)
    monkeypatch.setattr(cli, "_serial_clock", lambda: clock)

    def use(kind: type, **attributes: object):
        port = kind(clock)
        for name, value in attributes.items():
            setattr(port, name, value)
        monkeypatch.setattr(cli, "_open_serial", lambda _port, _baud, **_: port)
        return port

    return use


def _argv(output: Path, decision: str) -> list[str]:
    return [
        "run", "--backend", "serial", "--port", "/dev/cu.fake", "--schedule", "CRF",
        "--output", str(output), "--exit-reinforcers", "20",
        "--reinforcer-duration", "0.05", "--decision", decision,
    ]  # fmt: skip


def _last(output: Path) -> list[str]:
    return output.read_text(encoding="utf-8").splitlines()[-1].split("\t")


@pytest.mark.integration
def test_host_read_failure_ends_the_log_and_exits_3(
    tmp_path: Path, serial_port, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    port = serial_port(DyingSerial)

    assert main(_argv(output, "host")) == 3

    timestamp, kind, operation, host_time, device_time, cause = _last(output)
    assert (kind, operation, cause) == ("apparatus_disconnected", "read", GONE)
    assert float(timestamp) == float(host_time) == pytest.approx(CLOCK_START + 1.0, abs=0.01)
    # The third response, stamped by a device clock 1000 s ahead.
    assert float(device_time) == pytest.approx(CLOCK_START + 0.9 + 1000.0)
    log = read_log(output, on_unknown="error")
    assert sum(isinstance(e, ReinforcerEndEvent) for e in log.events) == 3
    assert port.closed
    err = capsys.readouterr().err
    assert err.startswith(f"operant: error: device disconnected during read: {GONE}\n")
    assert f"the log is valid up to the disconnect: {output}\n" in err
    assert "Traceback" not in err
    assert "may still be running" not in err  # the host decides


@pytest.mark.integration
def test_host_write_failure_says_the_reinforcer_command_failed(
    tmp_path: Path, serial_port
) -> None:
    output = tmp_path / "x.okl"
    serial_port(DyingSerial, read_fails=False, dies_at=CLOCK_START + 0.5)

    assert main(_argv(output, "host")) == 3

    _, kind, operation, _, device_time, cause = _last(output)
    assert (kind, operation, cause) == ("apparatus_disconnected", "write", NOT_WRITTEN)
    assert float(device_time) == pytest.approx(CLOCK_START + 0.6 + 1000.0)
    events = read_log(output).events
    starts = sum(isinstance(e, ReinforcerStartEvent) for e in events)
    ends = sum(isinstance(e, ReinforcerEndEvent) for e in events)
    assert (starts, ends) == (2, 1)  # the second command did not go out


@pytest.mark.integration
def test_host_disconnect_before_any_response_has_no_device_time(
    tmp_path: Path, serial_port
) -> None:
    output = tmp_path / "x.okl"
    serial_port(DyingSerial, dies_at=CLOCK_START + 0.1)

    assert main(_argv(output, "host")) == 3
    assert _last(output)[4] == "-"


@pytest.mark.integration
def test_device_disconnect_is_stamped_with_the_last_device_time(
    tmp_path: Path, serial_port, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    port = serial_port(DyingDevice, dies_at=CLOCK_START + 1.2)

    assert main(_argv(output, "device")) == 3

    timestamp, kind, operation, host_time, device_time, cause = _last(output)
    assert (kind, operation, cause) == ("apparatus_disconnected", "read", GONE)
    log = read_log(output, on_unknown="error")
    last_event = log.events[-1].timestamp
    assert float(timestamp) == float(device_time) == last_event
    assert DEVICE_START < last_event < DEVICE_START + 1.2
    assert float(host_time) >= CLOCK_START + 1.2
    assert log.meta.clock_type == "device"
    assert port.closed
    err = capsys.readouterr().err
    assert err.startswith(f"operant: error: device disconnected during read: {GONE}\n")
    assert f"the log is valid up to the disconnect: {output}\n" in err
    assert "the device may still be running" in err


@pytest.mark.integration
def test_device_disconnect_before_any_event_uses_the_session_start(
    tmp_path: Path, serial_port
) -> None:
    output = tmp_path / "x.okl"
    # The settle wait before load takes 0.2 s; the first press comes 0.3 s after start.
    serial_port(DyingDevice, dies_at=CLOCK_START + 0.35)

    assert main(_argv(output, "device")) == 3
    timestamp, kind, _, _, device_time, _ = _last(output)
    assert kind == "apparatus_disconnected"
    assert float(timestamp) == float(device_time) == DEVICE_START


@pytest.mark.integration
def test_device_disconnect_while_loading_leaves_no_log(
    tmp_path: Path, serial_port, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    port = serial_port(DyingDevice, dies_at=CLOCK_START + 0.1)

    assert main(_argv(output, "device")) == 3

    assert not output.exists()
    assert not port.sent("start")
    err = capsys.readouterr().err
    assert err.startswith(f"operant: error: device disconnected during write: {NOT_WRITTEN}\n")
    assert "no log was written" in err
    assert "valid up to" not in err


@pytest.mark.integration
@pytest.mark.parametrize("decision", ["host", "device"])
def test_a_close_that_fails_after_the_disconnect_does_not_hide_it(
    tmp_path: Path, serial_port, decision: str
) -> None:
    output = tmp_path / "x.okl"
    serial_port(DyingSerial if decision == "host" else DyingDevice, close_fails_from=1)

    assert main(_argv(output, decision)) == 3
    assert _last(output)[1] == "apparatus_disconnected"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("decision", "cli_close"), [("host", 3), ("device", 2)]  # after the driver's own closes
)
def test_a_close_that_fails_without_a_disconnect_is_still_an_error(
    tmp_path: Path, serial_port, decision: str, cli_close: int
) -> None:
    output = tmp_path / "x.okl"
    kind = DyingSerial if decision == "host" else DyingDevice
    serial_port(kind, close_fails_from=cli_close, dies_at=float("inf"))

    with pytest.raises(SerialException, match="close failed"):
        main(_argv(output, decision))


@pytest.mark.integration
@pytest.mark.parametrize("decision", ["host", "device"])
def test_a_session_that_finishes_has_no_disconnect_line(
    tmp_path: Path, serial_port, decision: str
) -> None:
    output = tmp_path / "x.okl"
    kind = DyingSerial if decision == "host" else DyingDevice
    serial_port(kind, dies_at=float("inf"))

    assert main(_argv(output, decision)) == 0
    log = read_log(output, on_unknown="error")
    assert all(r.type != "apparatus_disconnected" for r in log.raw_records)
    assert "#   apparatus_disconnected" in output.read_text(encoding="utf-8")


def test_virtual_logs_do_not_declare_the_extension(tmp_path: Path) -> None:
    output = tmp_path / "x.okl"
    argv = ["run", "--schedule", "FR3", "--output", str(output), "--exit-reinforcers", "2"]
    assert main(argv) == 0
    assert "apparatus_disconnected" not in output.read_text(encoding="utf-8")

"""``operantkit-py run --backend serial`` when the port goes away for good.

See ``test_reconnect`` and ``test_device_reconnect`` for ports that come back.

The fakes follow pyserial opened with ``timeout=0`` (see
``test_serial_backend`` and ``test_decision``); from ``dies_at`` on, reads
and/or writes raise an ``OSError`` the way ``serial.SerialException`` does.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import StateChangeEvent, read_log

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
        openings = iter([port])

        def open_once(_port: str, _baud: int, **_: object) -> object:
            found = next(openings, None)
            if found is None:
                raise OSError(2, "No such file or directory")
            return found

        monkeypatch.setattr(cli, "_open_serial", open_once)
        return port

    return use


def _argv(output: Path, decision: str = "device", *extra: str) -> list[str]:
    return [
        "run", "--backend", "serial", "--port", "/dev/cu.fake", "--schedule", "CRF",
        "--output", str(output), "--exit-reinforcers", "20",
        "--reinforcer-duration", "0.05", "--decision", decision, *extra,
    ]  # fmt: skip


def _disconnected(output: Path) -> list[str]:
    lines = [line.split("\t") for line in output.read_text(encoding="utf-8").splitlines()]
    (found,) = [line for line in lines if len(line) > 1 and line[1] == "apparatus_disconnected"]
    return found


@pytest.mark.integration
def test_device_disconnect_is_stamped_with_the_last_device_time(
    tmp_path: Path, serial_port, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    port = serial_port(DyingDevice, dies_at=CLOCK_START + 1.2)

    assert main(_argv(output, "device", "--max-duration", "5")) == 0

    timestamp, kind, operation, host_time, device_time, cause, connection = _disconnected(output)
    assert (kind, operation, cause) == ("apparatus_disconnected", "read", GONE)
    assert connection == "both"
    log = read_log(output, on_unknown="error")
    last_event = [e for e in log.events if not isinstance(e, StateChangeEvent)][-1].timestamp
    assert float(timestamp) == float(device_time) == last_event
    assert DEVICE_START < last_event < DEVICE_START + 1.2
    assert float(host_time) >= CLOCK_START + 1.2
    assert log.meta.clock_type == "device"
    assert port.closed
    err = capsys.readouterr().err
    assert "/dev/cu.fake was disconnected 1 time" in err and "and is still gone" in err
    assert f"the times are in the log: {output}\n" in err
    assert "the device may still be running" in err


@pytest.mark.integration
def test_device_disconnect_before_any_event_uses_the_session_start(
    tmp_path: Path, serial_port
) -> None:
    output = tmp_path / "x.okl"
    # The settle wait before load takes 0.2 s; the first press comes 0.3 s after start.
    serial_port(DyingDevice, dies_at=CLOCK_START + 0.35)

    assert main(_argv(output, "device", "--max-duration", "2")) == 0
    timestamp, kind, _, _, device_time, _, _ = _disconnected(output)
    assert kind == "apparatus_disconnected"
    assert float(timestamp) == float(device_time) == DEVICE_START


@pytest.mark.integration
def test_device_disconnect_while_loading_leaves_no_log(
    tmp_path: Path, serial_port, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "x.okl"
    port = serial_port(DyingDevice, dies_at=CLOCK_START + 0.1)

    assert main(_argv(output)) == 2

    assert not output.exists()
    assert not port.sent("start")
    err = capsys.readouterr().err
    assert err.startswith(f"operantkit-py: error: device disconnected during write: {NOT_WRITTEN}\n")
    assert "no log was written" in err
    assert "the times are in the log" not in err


@pytest.mark.integration
def test_a_close_that_fails_does_not_undo_the_disconnect(tmp_path: Path, serial_port) -> None:
    output = tmp_path / "x.okl"
    serial_port(DyingDevice, close_fails_from=1)

    assert main(_argv(output, "device", "--max-duration", "3")) == 0
    assert _disconnected(output)


@pytest.mark.integration
@pytest.mark.parametrize("decision", ["host", "device"])
def test_a_close_that_fails_does_not_fail_a_finished_session(
    tmp_path: Path, serial_port, decision: str
) -> None:
    output = tmp_path / "x.okl"
    kind = DyingSerial if decision == "host" else DyingDevice
    serial_port(kind, close_fails_from=1, dies_at=float("inf"))

    assert main(_argv(output, decision)) == 0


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
    assert not [r for r in log.raw_records if r.type.startswith("apparatus_")]
    assert "#   apparatus_disconnected" in output.read_text(encoding="utf-8")


def test_virtual_logs_do_not_declare_the_extension(tmp_path: Path) -> None:
    output = tmp_path / "x.okl"
    argv = ["run", "--schedule", "FR3", "--output", str(output), "--exit-reinforcers", "2"]
    assert main(argv) == 0
    text = output.read_text(encoding="utf-8")
    assert "apparatus_" not in text and "undelivered" not in text

"""Outages read from the log of a session while the session writes it."""

from __future__ import annotations

from pathlib import Path

import pytest
from session_recorder import APPARATUS_CODEBOOK, OklSink

from operantkit_cli.port_watch import PortWatch


def _sink(path: Path) -> OklSink:
    sink = OklSink(path)
    sink.write_header(
        session_name="s", clock_type="monotonic", session_start=0.0, codebook=APPARATUS_CODEBOOK
    )
    return sink


def _disconnect(sink: OklSink, connection: str = "both", cause: str = "gone") -> None:
    sink.write_apparatus_disconnected(
        timestamp=1.0,
        operation="read",
        host_time=1.0,
        device_time=None,
        cause=cause,
        connection=connection,
    )


@pytest.mark.unit
def test_each_change_is_returned_once(tmp_path: Path) -> None:
    log = tmp_path / "x.okl"
    watch = PortWatch(log, port="/dev/lever", reinforcer_port="/dev/feeder")
    assert watch.changes() == []  # the session has not made its log yet

    sink = _sink(log)
    assert watch.changes() == []
    _disconnect(sink)
    assert watch.changes() == [("disconnected", "/dev/lever: trying to open it again")]
    assert watch.changes() == []
    sink.write_apparatus_reconnected(timestamp=3.5, connection="both", host_time=3.5, outage=2.5)
    _disconnect(sink, "reinforcers")
    _disconnect(sink, "responses")
    assert watch.changes() == [
        ("reconnected", "/dev/lever: gone for 2.5 s"),
        ("disconnected", "/dev/feeder: trying to open it again"),
        ("disconnected", "/dev/lever: trying to open it again"),
    ]


@pytest.mark.unit
def test_a_line_is_read_when_it_is_complete(tmp_path: Path) -> None:
    whole = tmp_path / "whole.okl"
    _disconnect(_sink(whole), cause="\u5207\u65ad")
    data = whole.read_bytes()
    log = tmp_path / "x.okl"
    watch = PortWatch(log, port="/dev/lever")
    for end in range(len(data)):  # also in the middle of a character
        log.write_bytes(data[:end])
        assert watch.changes() == []
    log.write_bytes(data)
    assert len(watch.changes()) == 1


@pytest.mark.unit
def test_what_cannot_be_read_is_passed_over(tmp_path: Path) -> None:
    """The boxes must not be left alone because of a line in a log."""
    log = tmp_path / "x.okl"
    sink = _sink(log)
    with log.open("ab") as file:
        file.write(b"1.0\tapparatus_disconnected\tread\n\xff\tapparatus_disconnected\t\xff\n")
    _disconnect(sink)
    assert len(PortWatch(log, port="/dev/lever").changes()) == 1
    assert PortWatch(tmp_path, port="/dev/lever").changes() == []

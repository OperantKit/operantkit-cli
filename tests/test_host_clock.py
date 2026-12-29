"""The clock of a serial session where ``time.monotonic`` is coarse."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from operantkit_cli import cli


@pytest.mark.parametrize(
    ("resolution", "expected"), [(1e-9, time.monotonic), (0.015625, time.perf_counter)]
)
def test_the_serial_clock_is_never_coarser_than_1_ms(
    monkeypatch: pytest.MonkeyPatch, resolution: float, expected: object
) -> None:
    monkeypatch.setattr(
        time, "get_clock_info", lambda name: SimpleNamespace(resolution=resolution)
    )
    assert cli._serial_clock() is expected

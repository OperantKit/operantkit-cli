"""The logs of simulated sessions are those of the Rust command ``operantkit``.

The logs are in ``tests/fixtures/okl`` of the repositories operantkit and
experiment-core-rs, next to this one. They leave out the lines that say which
software wrote them (OperantKitLog, ``spec/header.md`` 5.1).
"""

from __future__ import annotations

import json
import math
import os
import platform
from pathlib import Path

import pytest

from operantkit_cli.cli import main

from . import phase_sessions, tick_sessions

ROOT = Path(__file__).resolve().parent.parent
# They were written there; elsewhere the last digits of a number can differ, as
# the logarithm and the exponential come from the platform.
EXACT = (platform.system(), platform.machine()) == ("Darwin", "arm64")


def _logs(repository: str) -> Path:
    places = [ROOT.parent / repository, ROOT.parent.parent / "experiment" / repository]
    for place in places:
        if (place / "tests/fixtures/okl").is_dir():
            return place / "tests/fixtures/okl"
    message = f"{repository} is not next to this repository"
    if "CI" in os.environ:
        pytest.fail(message)
    pytest.skip(message)


def _same(got: str, want: str) -> bool:
    if got == want:
        return True
    if EXACT or "." not in want:
        return False
    try:
        return repr(float(got)) == got and math.isclose(float(got), float(want), rel_tol=1e-12)
    except ValueError:
        return False


def _compare(log: Path, want: Path) -> None:
    got = [x for x in log.read_text("utf-8").split("\n") if not x.startswith("#   version.")]
    expected = want.read_text("utf-8").split("\n")
    for number, (x, y) in enumerate(zip(got, expected, strict=False), 1):
        xs, ys = x.split("\t"), y.split("\t")
        assert len(xs) == len(ys) and all(map(_same, xs, ys)), f"line {number}: {x!r}, not {y!r}"
    assert len(got) == len(expected)


@pytest.mark.parametrize(
    "name", ["conc", "cut", "ext", "fi10", "fr3", "ft", "fttick", "lines", "vi30", "vr5"]
)
def test_command(tmp_path: Path, name: str) -> None:
    logs = _logs("operantkit")
    options = json.loads((logs / "cases.json").read_text("utf-8"))[name]
    assert main(["run", "--output", str(tmp_path / "log.txt"), *options]) == 0
    _compare(tmp_path / "log.txt", logs / f"{name}.txt")


def test_every_log_of_the_command_is_compared() -> None:
    logs = _logs("operantkit")
    (mark,) = test_command.pytestmark
    names = set(mark.args[1])
    assert names == set(json.loads((logs / "cases.json").read_text("utf-8")))
    assert names == {path.stem for path in logs.glob("*.txt")}


@pytest.mark.parametrize("name", list(phase_sessions.RUNS))
def test_phases(tmp_path: Path, name: str) -> None:
    phase_sessions.run(name, tmp_path / "log.txt")
    _compare(tmp_path / "log.txt", _logs("experiment-core-rs") / f"{name}.txt")


def test_phases_around_a_session(tmp_path: Path) -> None:
    phase_sessions.habituation(tmp_path / "log.txt")
    _compare(tmp_path / "log.txt", _logs("experiment-core-rs") / "habituation.txt")


@pytest.mark.parametrize("name", list(tick_sessions.RUNS))
def test_ticks(tmp_path: Path, name: str) -> None:
    tick_sessions.run(name, tmp_path / "log.txt")
    _compare(tmp_path / "log.txt", _logs("experiment-core-rs") / f"{name}.txt")

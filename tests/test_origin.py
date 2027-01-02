"""What made the log: the seeds and the versions in the header."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

import pytest
from session_recorder import read_log, read_provenance

from operantkit_cli import crash
from operantkit_cli.cli import main


def _run(path: Path, schedule: str, *options: str):
    argv = ["run", "--schedule", schedule, "--output", str(path), *options]
    assert main(argv) == 0
    return read_log(path)


def _origin(log):
    return read_provenance(log.meta.metadata)


def test_the_versions_are_those_of_the_installed_packages(tmp_path: Path) -> None:
    origin = _origin(_run(tmp_path / "a.okl", "FR 3", "--exit-reinforcers", "1"))
    for name in ("operantkit-cli", "operantkit-session-recorder", "operantkit-contingency-core"):
        assert origin.versions[name] == version(name)
    assert "pyserial" not in origin.versions


def test_the_seed_of_the_subject(tmp_path: Path) -> None:
    log = _run(tmp_path / "a.okl", "FR 3", "--exit-reinforcers", "1", "--seed", "5")
    assert (_origin(log).seed, _origin(log).schedule_seed) == (5, None)


def test_a_session_without_a_seed_in_its_text_can_be_drawn_again(tmp_path: Path) -> None:
    options = ("--exit-reinforcers", "6", "--seed", "1")
    first = _run(tmp_path / "a.okl", "Conc(VI 10-s, VI 10-s, COD=1-s)", *options)
    seed = _origin(first).schedule_seed
    assert seed is not None
    text = f'@algorithm("fleshler-hoffman", seed={seed})\nConc(VI 10-s, VI 10-s, COD=1-s)'
    again = _run(tmp_path / "b.okl", text, *options)
    assert again.events == first.events
    assert _origin(again).schedule_seed is None


def test_each_session_draws_its_own_seed(tmp_path: Path) -> None:
    seeds = {
        _origin(_run(tmp_path / f"{i}.okl", "VI 10-s", "--exit-reinforcers", "1")).schedule_seed
        for i in range(3)
    }
    assert len(seeds) == 3


@pytest.mark.parametrize("schedule", ["MTS(comparisons=2, consequence=CRF, ITI=5s)"])
def test_the_trials_of_a_session_can_be_drawn_again(tmp_path: Path, schedule: str) -> None:
    options = ("--exit-trials", "8", "--seed", "1")
    first = _run(tmp_path / "a.okl", schedule, *options)
    seed = _origin(first).schedule_seed
    assert seed is not None
    text = f'@algorithm("fleshler-hoffman", seed={seed})\n{schedule}'
    _run(tmp_path / "b.okl", text, *options)
    bodies = [(tmp_path / n).read_text().split("# ---\n")[1] for n in ("a.okl", "b.okl")]
    assert bodies[0] == bodies[1]


def test_the_version_option_gives_the_packages_of_the_bundle(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0
    lines = dict(line.split(" ", 1) for line in capsys.readouterr().out.splitlines())
    packages = crash.packages()
    assert lines == {n: "not installed" if v is None else v for n, v in packages.items()}
    assert lines["operantkit-cli"] == version("operantkit-cli")

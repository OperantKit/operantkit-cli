"""``operantkit-py run`` with the respondent (CS-US) procedures."""

from __future__ import annotations

from pathlib import Path

import pytest
from contingency.respondent import expand
from contingency_dsl import parse
from contingency_dsl.serializer import to_dict

from operantkit_cli.cli import main

DELAY = "Pair.ForwardDelay(tone, food, isi=10-s, cs_duration=10-s)"
TRACE = "Pair.ForwardTrace(tone, food, trace_interval=5-s)"


def _run(tmp_path: Path, schedule: str, *extra: str) -> list[list[str]]:
    path = tmp_path / "r.okl"
    path.unlink(missing_ok=True)
    assert main(["run", "--schedule", schedule, "--output", str(path), *extra]) == 0
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.split("\t") for line in lines if not line.startswith("#")]


def _times(rows: list[list[str]], kind: str, stimulus: str) -> list[float]:
    return [float(r[0]) for r in rows if r[1] == kind and r[2] == stimulus]


def _refused(capsys, tmp_path: Path, schedule: str, *extra: str) -> str:
    path = tmp_path / "no.okl"
    assert main(["run", "--schedule", schedule, "--output", str(path), *extra]) == 2
    assert not path.exists()
    return capsys.readouterr().err


@pytest.mark.integration
def test_delay_conditioning_follows_the_expansion(tmp_path: Path) -> None:
    rows = _run(tmp_path, DELAY, "--trials", "3", "--iti", "60")
    starts = [float(r[0]) for r in rows if r[1] == "trial_start"]
    assert starts == [60.0, 130.5, 201.0]  # each trial: 10 s to the US + 0.5 s of US
    trials = expand(to_dict(parse(DELAY))["schedule"], {"trials": 3})
    for key, kind, stimulus in (
        ("cs_on", "stimulus_on", "tone"),
        ("cs_off", "stimulus_off", "tone"),
        ("us_on", "stimulus_on", "food"),
    ):
        expected = [s + t["time"][key] for s, t in zip(starts, trials, strict=True)]
        assert _times(rows, kind, stimulus) == expected
    assert _times(rows, "stimulus_off", "food") == [s + 10.5 for s in starts]
    assert rows[0][1:] == ["state_change", "IDLE", "RUNNING"]
    assert rows[-1] == ["211.5", "state_change", "RUNNING", "FINISHED"]


@pytest.mark.integration
def test_the_header_says_what_the_arguments_gave(tmp_path: Path) -> None:
    _run(tmp_path, DELAY, "--trials", "1", "--iti", "60")
    header = (tmp_path / "r.okl").read_text(encoding="utf-8")
    assert 'us = "food"' in header
    assert "iti_s = 60.0" in header


@pytest.mark.integration
def test_trace_conditioning_leaves_the_gap_after_the_cs(tmp_path: Path) -> None:
    rows = _run(tmp_path, TRACE, "--trials", "2", "--iti", "30", "--cs-duration", "2")
    offs, us = _times(rows, "stimulus_off", "tone"), _times(rows, "stimulus_on", "food")
    assert [b - a for a, b in zip(offs, us, strict=True)] == [5.0, 5.0]


@pytest.mark.integration
def test_extinction_presents_no_us(tmp_path: Path) -> None:
    rows = _run(tmp_path, "Extinction(tone)", "--trials", "4", "--iti", "30", "--cs-duration", "10")
    assert len(_times(rows, "stimulus_on", "tone")) == 4
    assert {r[2] for r in rows if r[1] == "stimulus_on"} == {"tone"}


@pytest.mark.integration
def test_backward_pairing_counts_the_gap_from_the_end_of_the_us(tmp_path: Path) -> None:
    schedule = "Pair.Backward(food, tone, isi=5-s)"
    extra = ("--trials", "1", "--iti", "30", "--cs-duration", "10", "--reinforcer-duration", "3")
    rows = _run(tmp_path, schedule, *extra)
    assert _times(rows, "stimulus_on", "food") == [30.0]
    assert _times(rows, "stimulus_on", "tone") == [38.0]


@pytest.mark.integration
def test_serial_compound_presents_the_stimuli_in_the_written_order(tmp_path: Path) -> None:
    schedule = "Serial(cs_list=[tone, light], isi=5-s)"
    rows = _run(tmp_path, schedule, "--trials", "1", "--iti", "30", "--cs-duration", "10")
    assert _times(rows, "stimulus_on", "tone") == [30.0]
    assert _times(rows, "stimulus_on", "light") == [45.0]


@pytest.mark.integration
def test_contingency_follows_the_seeded_draws(tmp_path: Path) -> None:
    schedule = "Contingency(0.8, 0.2)"
    extra = ("--trials", "20", "--iti", "0", "--cs-duration", "120", "--us-onset", "60")
    rows = _run(tmp_path, schedule, *extra, "--cs", "tone", "--us", "shock", "--seed", "5")
    trials = expand(
        to_dict(parse(schedule))["schedule"],
        {"trials": 20, "seed": 5, "labels": {"cs": "tone", "us": "shock"}},
    )
    expected = [i * 120.0 + 60.0 for i, t in enumerate(trials) if t["us"]]
    assert _times(rows, "stimulus_on", "shock") == expected
    assert float(rows[-1][0]) == 40 * 120.0


@pytest.mark.integration
@pytest.mark.parametrize(
    ("schedule", "extra"),
    [
        ("Pair.Simultaneous(tone, food)", ("--trials", "2", "--cs-duration", "5")),
        ("CSOnly(tone, trials=2)", ("--cs-duration", "5")),
        ("USOnly(food, trials=2)", ()),
        (
            "TrulyRandom(tone, food, p=0.5)",
            ("--trials", "2", "--cs-duration", "9", "--us-onset", "3"),
        ),
        (
            "ExplicitlyUnpaired(tone, food, min_separation=20-s)",
            ("--trials", "2", "--cs-duration", "5"),
        ),
        ("Compound(cs_list=[tone, light])", ("--trials", "2", "--cs-duration", "5")),
        (
            "Differential(tone, light, food)",
            ("--trials", "2", "--cs-duration", "5", "--us-onset", "5"),
        ),
    ],
)
def test_every_other_tier_a_procedure_runs(tmp_path: Path, schedule: str, extra) -> None:
    rows = _run(tmp_path, schedule, "--iti", "30", *extra)
    assert rows[-1][1:] == ["state_change", "RUNNING", "FINISHED"]
    on = [r[2] for r in rows if r[1] == "stimulus_on"]
    assert on and sorted(on) == sorted(r[2] for r in rows if r[1] == "stimulus_off")


@pytest.mark.integration
def test_the_iti_element_supplies_its_own_intervals(tmp_path: Path) -> None:
    rows = _run(tmp_path, "ITI(fixed, mean=60-s)", "--trials", "3")
    assert float(rows[-1][0]) == 180.0


@pytest.mark.unit
@pytest.mark.parametrize(
    ("schedule", "extra", "missing"),
    [
        (DELAY, ("--iti", "60"), "--trials"),
        (DELAY, ("--trials", "3"), "--iti"),
        (TRACE, ("--trials", "3", "--iti", "60"), "--cs-duration"),
        ("Contingency(0.8, 0.2)", ("--trials", "3", "--iti", "9", "--us", "food"), "--cs"),
        (
            "Differential(tone, light, food)",
            ("--trials", "3", "--iti", "9", "--cs-duration", "5"),
            "--us-onset",
        ),
        ("TrulyRandom(tone, food)", ("--trials", "3", "--iti", "9"), "p"),
    ],
)
def test_a_value_the_expression_lacks_is_named(
    tmp_path: Path, capsys, schedule: str, extra, missing: str
) -> None:
    err = _refused(capsys, tmp_path, schedule, *extra)
    assert f"needs {missing}" in err


@pytest.mark.unit
@pytest.mark.parametrize(
    ("schedule", "extra", "message"),
    [
        (DELAY, ("--trials", "3", "--iti", "60", "--cs-duration", "5"), "--cs-duration"),
        (
            "CSOnly(tone, trials=2)",
            ("--trials", "3", "--iti", "9", "--cs-duration", "5"),
            "--trials",
        ),
        (DELAY, ("--trials", "3", "--iti", "60", "--exit-time", "100"), "--exit-time"),
        (DELAY, ("--trials", "0", "--iti", "60"), "--trials must be >= 1"),
        (DELAY, ("--trials", "3", "--iti", "-1"), "--iti must be >= 0"),
        (DELAY, ("--trials", "3", "--iti", "60", "--backend", "serial", "--port", "x"), "present"),
        ("FR3", ("--exit-reinforcers", "3", "--trials", "3"), "--trials"),
        ("FR3", ("--exit-reinforcers", "3", "--iti", "3"), "--iti"),
        (
            "ExplicitlyUnpaired(tone, food, min_separation=20-s)",
            ("--trials", "2", "--cs-duration", "5", "--iti", "10"),
            "min_separation",
        ),
        (
            "Contingency(0.8, 0.2)",
            (
                "--trials",
                "3",
                "--iti",
                "0",
                "--cs",
                "t",
                "--us",
                "f",
                "--cs-duration",
                "5",
                "--us-onset",
                "5",
            ),
            "--us-onset",
        ),
    ],
)
def test_what_does_not_fit_is_refused(
    tmp_path: Path, capsys, schedule: str, extra, message: str
) -> None:
    assert message in _refused(capsys, tmp_path, schedule, *extra)


@pytest.mark.integration
def test_dry_run_reports_the_length_and_the_trials(capsys) -> None:
    argv = ["run", "--dry-run", "--schedule", DELAY, "--trials", "10", "--iti", "60"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    rows = {line[:32].strip(): line[32:].split() for line in out.splitlines()}
    assert rows["session length (s)"] == ["705.00"] * 3
    assert rows["trials"] == ["10"] * 3
    assert rows["US presentations"] == ["10"] * 3

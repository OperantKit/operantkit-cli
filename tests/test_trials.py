"""``operantkit-py run`` with matching-to-sample and Go/NoGo."""

from __future__ import annotations

from pathlib import Path

import pytest
from contingency.schedules.trial_based import MatchingToSample
from experiment_io.hw.backends.trial_subject import TrialSubject
from experiment_io.hw.backends.virtual import ManualClock

from operantkit_cli.cli import main
from operantkit_cli.trials import MemoryTrialSink, phase_durations, run_trials

MTS = "MTS(comparisons=3, consequence=CRF, ITI=5-s)"
GONOGO = "GoNoGo(responseWindow=5s, consequence=CRF, ITI=10s)"
SEEDED = '@algorithm("fleshler-hoffman", seed=4)\n'


def _run(tmp_path: Path, schedule: str, *extra: str, name: str = "a.okl") -> list[list[str]]:
    path = tmp_path / name
    assert main(["run", "--schedule", schedule, "--output", str(path), *extra]) == 0
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.split("\t") for line in lines if not line.startswith("#")]


def _of(rows: list[list[str]], kind: str) -> list[list[str]]:
    return [row for row in rows if row[1] == kind]


@pytest.mark.integration
@pytest.mark.parametrize("schedule", [MTS, GONOGO])
def test_session_ends_after_three_reinforcers(tmp_path: Path, schedule: str) -> None:
    rows = _run(tmp_path, schedule, "--exit-reinforcers", "3")
    assert len(_of(rows, "reinforcer_start")) == 3
    assert len(_of(rows, "reinforcer_end")) == 3
    assert rows[-1][1:] == ["state_change", "RUNNING", "FINISHED"]
    ends = _of(rows, "trial_end")
    assert len(ends) == len(_of(rows, "trial_start")) >= 3
    assert {row[3] for row in ends} == {"true"}
    times = [float(row[0]) for row in rows]
    assert times == sorted(times)


@pytest.mark.integration
def test_a_matching_trial_is_recorded_in_order(tmp_path: Path) -> None:
    rows = _run(tmp_path, MTS, "--exit-trials", "1")
    assert [row[1] for row in rows] == [
        "state_change",
        "trial_start",
        "stimulus_on",
        "stimulus_on",
        "response",
        "stimulus_off",
        "stimulus_off",
        "trial_end",
        "reinforcer_start",
        "state_change",
        "reinforcer_end",
        "state_change",
        "state_change",
    ]
    (start,), (response,), (end,) = (_of(rows, k) for k in ("trial_start", "response", "trial_end"))
    correct = start[3]
    assert correct in {"choice_0", "choice_1", "choice_2"}
    assert response[3] == correct[-1]
    assert end[2:] == ["1", "true", "correct", correct]


@pytest.mark.integration
def test_trials_are_separated_by_the_iti(tmp_path: Path) -> None:
    rows = _run(tmp_path, MTS, "--exit-trials", "4", "--virtual-accuracy", "0.5")
    starts = [float(row[0]) for row in _of(rows, "trial_start")]
    ends = [float(row[0]) for row in _of(rows, "trial_end")]
    for end, start in zip(ends, starts[1:], strict=False):
        assert start - end == pytest.approx(5.0, abs=1e-6)


@pytest.mark.integration
@pytest.mark.parametrize("schedule", [MTS, GONOGO])
def test_accuracy_zero_ends_by_trials_without_a_reinforcer(tmp_path: Path, schedule: str) -> None:
    rows = _run(tmp_path, schedule, "--exit-trials", "10", "--virtual-accuracy", "0")
    assert [row[3] for row in _of(rows, "trial_end")] == ["false"] * 10
    assert not _of(rows, "reinforcer_start")
    assert rows[-1][1:] == ["state_change", "RUNNING", "FINISHED"]


@pytest.mark.integration
def test_go_nogo_records_the_stimulus_and_both_kinds_of_correct_trial(tmp_path: Path) -> None:
    rows = _run(tmp_path, SEEDED + GONOGO, "--exit-trials", "20")
    kinds = {row[2]: row[3] for row in _of(rows, "trial_start")}
    assert set(kinds.values()) == {"go", "nogo"}
    go = sum(kind == "go" for kind in kinds.values())
    assert len(_of(rows, "response")) == go
    assert len(_of(rows, "reinforcer_start")) == go
    windows = [
        float(end[0]) - float(start[0])
        for start, end in zip(_of(rows, "trial_start"), _of(rows, "trial_end"), strict=True)
        if start[3] == "nogo"
    ]
    assert windows == pytest.approx([5.0] * len(windows))


@pytest.mark.integration
def test_go_nogo_errors_are_misses_and_false_alarms(tmp_path: Path) -> None:
    rows = _run(tmp_path, SEEDED + GONOGO, "--exit-trials", "20", "--virtual-accuracy", "0")
    nogo = sum(row[3] == "nogo" for row in _of(rows, "trial_start"))
    assert len(_of(rows, "response")) == nogo
    assert sum(row[4] == "false_alarm" for row in _of(rows, "trial_end")) == nogo


@pytest.mark.integration
@pytest.mark.parametrize("schedule", [MTS, GONOGO])
def test_the_same_seeds_write_the_same_log(tmp_path: Path, schedule: str) -> None:
    extra = ("--exit-trials", "30", "--virtual-accuracy", "0.7")
    first = _run(tmp_path, SEEDED + schedule, *extra, name="a.okl")
    assert first == _run(tmp_path, SEEDED + schedule, *extra, name="b.okl")
    assert first != _run(tmp_path, SEEDED + schedule, *extra, "--seed", "9", name="c.okl")


@pytest.mark.integration
def test_exit_time_ends_the_session_at_the_limit(tmp_path: Path) -> None:
    rows = _run(tmp_path, MTS, "--exit-time", "60")
    assert float(rows[-1][0]) == pytest.approx(60.0)
    assert rows[-1][1:] == ["state_change", "RUNNING", "FINISHED"]


class _Lines(MemoryTrialSink):
    """Keeps what happens to the stimuli as ``(time, sign, stimulus)``."""

    def __init__(self) -> None:
        super().__init__()
        self.stimuli: list[tuple[float, str, str]] = []

    def write_stimulus_on(self, *, timestamp: float, stimulus: str) -> None:
        self.stimuli.append((round(timestamp, 6), "+", stimulus))

    def write_stimulus_off(self, *, timestamp: float, stimulus: str) -> None:
        self.stimuli.append((round(timestamp, 6), "-", stimulus))


@pytest.mark.unit
def test_the_comparisons_come_on_when_the_sample_period_ends() -> None:
    sink = _Lines()
    params = {"sample_duration": 3.0, "choice_timeout": 5.0, "iti": 6.0}
    run_trials(
        MatchingToSample(2, seed=1, **params),
        phase_durations({"type": "MatchingToSample", "params": params}),
        subject=TrialSubject(),
        clock=ManualClock(),
        sink=sink,
        name="s",
        exit_condition=None,
        max_trials=1,
        reinforcer_duration=0.5,
        max_duration=None,
        max_steps=100,
    )
    assert sink.stimuli[:3] == [
        (0.0, "+", "sample"),
        (3.0, "-", "sample"),
        (3.0, "+", "comparisons"),
    ]
    assert [line[1:] for line in sink.stimuli[3:]] == [("-", "comparisons")]


@pytest.mark.integration
def test_dry_run_reports_trials_and_correct_trials(capsys) -> None:
    argv = ["run", "--dry-run", "--schedule", MTS, "--exit-trials", "8", "--virtual-accuracy", "0"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    rows = {line[:32].strip(): line[32:].split() for line in out.splitlines()}
    assert rows["trials"] == ["8", "8", "8"]
    assert rows["correct trials"] == ["0", "0", "0"]
    assert "TrialSubject" in out


@pytest.mark.integration
def test_a_session_that_cannot_end_stops_at_the_step_cap(tmp_path: Path) -> None:
    argv = ["run", "--schedule", MTS, "--output", str(tmp_path / "x.okl")]
    with pytest.raises(RuntimeError, match="did not finish within 200 steps"):
        main([*argv, "--exit-reinforcers", "1", "--virtual-accuracy", "0", "--max-steps", "200"])


@pytest.mark.unit
@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--schedule", MTS, "--exit-trials", "0"], "--exit-trials must be >= 1"),
        (["--schedule", "FR3", "--exit-trials", "3"], "--exit-trials"),
        (["--schedule", "FR3", "--exit-reinforcers", "3", "--virtual-accuracy", "0.5"], "accuracy"),
        (["--schedule", MTS, "--exit-trials", "3", "--virtual-accuracy", "1.5"], "accuracy"),
        (["--schedule", MTS, "--exit-trials", "3", "--reinforcer-duration", "6"], "ITI"),
        (
            ["--schedule", MTS, "--exit-trials", "3", "--backend", "serial", "--port", "x"],
            "present",
        ),
        (["--schedule", MTS], "--exit-trials"),
        (
            ["--schedule", MTS.replace("5-s", "5-s, delay=4-s"), "--exit-trials", "3"],
            "when the sample goes off",
        ),
        (["--schedule", f"Mult({MTS}, FR3)", "--exit-reinforcers", "3"], "inside another schedule"),
    ],
)
def test_what_cannot_run_is_refused_before_the_log(
    tmp_path: Path, capsys, argv: list[str], message: str
) -> None:
    path = tmp_path / "x.okl"
    assert main(["run", *argv, "--output", str(path)]) == 2
    assert message in capsys.readouterr().err
    assert not path.exists()

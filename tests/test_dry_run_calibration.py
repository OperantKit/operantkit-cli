"""Calibration of ``operantkit-py run --dry-run`` against real virtual runs.

The dry run predicts a session with the subject seeds ``--seed`` ..
``--seed + reps - 1``. These tests run the real command
(``operantkit-py run --backend virtual --output``) and read the OKL log back:

1. With the same subject seed, a dry-run repetition and the real run give
   the same session length, reinforcer count and inter-reinforcer interval.
2. Real runs with other seeds (100-109) fall inside the predicted
   min-max range in at least 9 of 10 runs (session length and reinforcers).
3. Over many seed groups, the min-max range of 20 repetitions covers a new
   run with the rate expected for exchangeable runs, 19/21 (about 0.905),
   for all three quantities. A single group of 10 can fall below 9/10 by
   chance (for the inter-reinforcer interval of FR 20 with seeds 100-109,
   5 of 10 are inside), so that quantity is checked over many groups.
"""

from __future__ import annotations

import statistics
from pathlib import Path

import pytest
from session_recorder import read_log

from operantkit_cli.cli import build_parser, dry_run, main
from operantkit_cli.dry_run import RunResult, result_from_reinforcer_times

SEEDED_VI = '@algorithm("fleshler-hoffman", n=12, seed=1)\nVI30s'
SEEDED_VR = '@algorithm("fleshler-hoffman", n=12, seed=1)\nVR10'
SEEDED_CONC = '@algorithm("fleshler-hoffman", n=12, seed=1)\nConc(VI30s, VI60s)'
UNSEEDED_CONC = "Conc(VI30s, VI60s)"

CONDITIONS: list[tuple[str, tuple[str, ...]]] = [
    ("FR5", ("--exit-reinforcers", "10")),
    ("FR20", ("--exit-reinforcers", "10")),
    ("FI30s", ("--exit-reinforcers", "10")),
    (SEEDED_VI, ("--exit-reinforcers", "10")),
    (SEEDED_VI, ("--exit-time", "600")),
    (SEEDED_VR, ("--exit-reinforcers", "10")),
    (SEEDED_CONC, ("--exit-time", "600")),
]
IDS = [f"{s.splitlines()[-1]}-{e[0].removeprefix('--')}" for s, e in CONDITIONS]

# Two runs of an unseeded schedule can end at the same response by chance (about
# 1 in 50 for VI 30 s and 10 reinforcers), so a difference is looked for over
# several subject seeds; all of them agreeing by chance is about 1 in 10**8.
UNSEEDED_TRIES = range(5)
REAL_SEEDS = range(100, 110)
EXCHANGEABLE_COVERAGE = 19 / 21  # P(new run inside min-max of 20 runs)


def _real_run(out: Path, schedule: str, extra: tuple[str, ...], seed: int) -> RunResult:
    """Run ``operantkit-py run`` on the virtual backend and summarize its OKL log."""
    status = main(
        ["run", "--schedule", schedule, *extra, "--seed", str(seed), "--output", str(out)]
    )
    assert status == 0
    log = read_log(out)
    end = max(r.timestamp for r in log.raw_records)
    times = [r.timestamp for r in log.raw_records if r.type == "reinforcer_start"]
    return result_from_reinforcer_times(end - log.meta.timestamp, times)


def _dry(schedule: str, extra: tuple[str, ...], *more: str):
    args = build_parser().parse_args(["run", "--dry-run", "--schedule", schedule, *extra, *more])
    return dry_run(args)


def _inside(value: float, values) -> bool:
    return min(values) <= value <= max(values)


@pytest.mark.integration
@pytest.mark.parametrize(("schedule", "extra"), CONDITIONS, ids=IDS)
def test_same_seed_dry_run_repetition_equals_real_run(tmp_path: Path, schedule, extra) -> None:
    for seed in (0, 7, 103):
        real = _real_run(tmp_path / f"{seed}.okl", schedule, extra, seed)
        pred = _dry(schedule, extra, "--seed", str(seed), "--dry-run-reps", "1")
        assert pred.durations == (pytest.approx(real.duration, abs=1e-9),)
        assert pred.reinforcers == (real.reinforcers,)
        if real.iri_median is not None:
            assert pred.iri_medians == (pytest.approx(real.iri_median, abs=1e-9),)


@pytest.mark.integration
def test_unseeded_schedule_differs_from_the_real_run_and_is_flagged(tmp_path: Path) -> None:
    # Without @algorithm(seed=...) the VI values are drawn afresh on every
    # run, so the same subject seed does not reproduce the real run. The dry
    # run says so in its table (schedule_varies).
    concurrent = [
        _dry(UNSEEDED_CONC, ("--exit-time", "600"), "--seed", str(s), "--dry-run-reps", "1")
        for s in UNSEEDED_TRIES
    ]
    assert any(summary.schedule_varies for summary in concurrent)
    # With --exit-reinforcers the session length depends on the VI values.
    # (With --exit-time it ends at the first response after the limit, which
    # the subject seed alone decides, so it can match by chance.)
    extra = ("--exit-reinforcers", "10")
    real = [_real_run(tmp_path / f"{s}.okl", "VI30s", extra, s) for s in UNSEEDED_TRIES]
    pred = [_dry("VI30s", extra, "--seed", str(s), "--dry-run-reps", "1") for s in UNSEEDED_TRIES]
    assert any(p.schedule_varies for p in pred)
    assert [p.durations for p in pred] != [(r.duration,) for r in real]
    # No range check here: the schedule values are not seeded, so the count
    # inside changes from one test run to the next (8 or 10 of 10 observed).


@pytest.mark.integration
@pytest.mark.parametrize(("schedule", "extra"), CONDITIONS, ids=IDS)
def test_real_runs_fall_inside_the_predicted_range(tmp_path: Path, schedule, extra) -> None:
    pred = _dry(schedule, extra)  # seeds 0-19
    real = [_real_run(tmp_path / f"{s}.okl", schedule, extra, s) for s in REAL_SEEDS]
    in_length = sum(_inside(r.duration, pred.durations) for r in real)
    in_reinforcers = sum(_inside(r.reinforcers, pred.reinforcers) for r in real)
    assert in_length >= 9, f"session length: {in_length}/10 inside"
    assert in_reinforcers >= 9, f"reinforcers: {in_reinforcers}/10 inside"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("schedule", "extra"),
    [CONDITIONS[0], CONDITIONS[1], CONDITIONS[4], CONDITIONS[6]],
    ids=[IDS[0], IDS[1], IDS[4], IDS[6]],
)
def test_predicted_range_covers_new_runs_at_the_exchangeable_rate(schedule, extra) -> None:
    # 40 groups: 20 predicting repetitions and 10 new runs each, disjoint seeds.
    # The new runs use the dry-run path, which the same-seed test ties to
    # the real run.
    hits = {"length": 0, "reinforcers": 0, "iri": 0}
    n_iri = 0
    groups = 40
    for g in range(groups):
        base = 1000 + 30 * g
        pred = _dry(schedule, extra, "--seed", str(base))
        new = _dry(schedule, extra, "--seed", str(base + 20), "--dry-run-reps", "10")
        hits["length"] += sum(_inside(d, pred.durations) for d in new.durations)
        hits["reinforcers"] += sum(_inside(n, pred.reinforcers) for n in new.reinforcers)
        hits["iri"] += sum(_inside(i, pred.iri_medians) for i in new.iri_medians)
        n_iri += len(new.iri_medians)
    total = 10 * groups
    rates = {
        "length": hits["length"] / total,
        "reinforcers": hits["reinforcers"] / total,
        "iri": hits["iri"] / n_iri,
    }
    # Session length and IRI are continuous, so the rate is 19/21 up to
    # sampling error (sd about 0.03 for 400 runs in 40 groups). Reinforcer
    # counts tie, so their coverage can only be higher.
    assert rates["length"] == pytest.approx(EXCHANGEABLE_COVERAGE, abs=0.06), rates
    assert rates["iri"] == pytest.approx(EXCHANGEABLE_COVERAGE, abs=0.06), rates
    assert rates["reinforcers"] >= EXCHANGEABLE_COVERAGE - 0.06, rates
    assert statistics.mean(rates.values()) >= 0.85, rates

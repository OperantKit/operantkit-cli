"""Summaries for ``operant run --dry-run``.

A dry run repeats the virtual session N times with the subject seeds
``seed``, ``seed + 1``, ... and reports what a session is expected to
look like before it is run: session length, reinforcers delivered, and
the inter-reinforcer interval. This module holds the summary and its
table; ``cli`` supplies the function that runs one session.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass

MODEL_NAME = "VirtualSubject"

# Step cap per repetition with --exit-reinforcers when --max-steps is not
# given. A virtual session takes at most two steps per response, so this
# allows at least 50,000 responses per repetition. It is a tenth of the cap
# of a real run because a dry run repeats the session: a schedule that never
# finishes (for example EXT) runs to the cap on every repetition.
DRY_RUN_REINFORCER_EXIT_MAX_STEPS = 100_000


@dataclass(frozen=True)
class RunResult:
    """One finished virtual session."""

    duration: float
    reinforcers: int
    iri_median: float | None  # None with fewer than two reinforcers


@dataclass(frozen=True)
class DryRunSummary:
    """The N repetitions of a dry run."""

    reps: int
    durations: tuple[float, ...]
    reinforcers: tuple[int, ...]
    iri_medians: tuple[float, ...]
    unfinished: int
    schedule_varies: bool
    rate_hz: float
    first_seed: int

    @property
    def finished(self) -> int:
        return len(self.durations)

    @property
    def median_duration(self) -> float:
        return statistics.median(self.durations)


def result_from_reinforcer_times(duration: float, times: Sequence[float]) -> RunResult:
    """Build a :class:`RunResult` from the onset times of the reinforcers."""
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    return RunResult(
        duration=duration,
        reinforcers=len(times),
        iri_median=statistics.median(gaps) if gaps else None,
    )


def simulate(
    run_once: Callable[[int], RunResult | None],
    *,
    reps: int,
    first_seed: int,
    rate_hz: float,
) -> DryRunSummary:
    """Run ``run_once(seed)`` for ``reps`` seeds and summarize.

    ``run_once`` returns ``None`` for a session that hit its step cap. The
    first finished session is run once more with the same seed: if the two
    differ, the schedule draws its own random values on every run (a VI /
    VR / VT without ``@algorithm(seed=...)``), and the summary says so.
    """
    if reps < 1:
        raise ValueError("--dry-run-reps must be >= 1")
    results: list[RunResult] = []
    unfinished = 0
    replay_seed: int | None = None
    for i in range(reps):
        result = run_once(first_seed + i)
        if result is None:
            unfinished += 1
            continue
        if replay_seed is None:
            replay_seed = first_seed + i
        results.append(result)
    varies = False
    if replay_seed is not None:
        varies = run_once(replay_seed) != results[0]
    return DryRunSummary(
        reps=reps,
        durations=tuple(r.duration for r in results),
        reinforcers=tuple(r.reinforcers for r in results),
        iri_medians=tuple(r.iri_median for r in results if r.iri_median is not None),
        unfinished=unfinished,
        schedule_varies=varies,
        rate_hz=rate_hz,
        first_seed=first_seed,
    )


def _row(label: str, values: Sequence[float], fmt: str) -> str:
    if not values:
        return f"{label:<32}{'-':>10}{'-':>10}{'-':>10}"
    cells = (statistics.median(values), min(values), max(values))
    return f"{label:<32}" + "".join(format(v, fmt).rjust(10) for v in cells)


def format_summary(summary: DryRunSummary) -> str:
    """Return the dry-run table as text (no trailing newline)."""
    lines = [
        f"{'':<32}{'median':>10}{'min':>10}{'max':>10}",
        _row("session length (s)", summary.durations, ".2f"),
        _row("reinforcers", summary.reinforcers, "g"),
        _row("inter-reinforcer interval (s)", summary.iri_medians, ".2f"),
    ]
    no_iri = summary.finished - len(summary.iri_medians)
    if no_iri:
        lines.append(
            f"inter-reinforcer interval: {no_iri} of {summary.finished} finished "
            "runs had fewer than 2 reinforcers and are left out"
        )
    if summary.unfinished:
        lines.append(
            f"did not finish: {summary.unfinished} of {summary.reps} runs "
            "reached the step cap (--max-steps)"
        )
    last_seed = summary.first_seed + summary.reps - 1
    lines.append(
        f"model: {MODEL_NAME} (Poisson responding at {summary.rate_hz:g} Hz per "
        "operandum, constant; no learning), "
        f"{summary.reps} runs, subject seeds {summary.first_seed}-{last_seed}"
    )
    if summary.schedule_varies:
        lines.append(
            "note: the schedule values differ on every run, so they also differ "
            "from a real run; seed them with @algorithm(seed=...)"
        )
    return "\n".join(lines)

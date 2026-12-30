"""Run matching-to-sample and Go/NoGo against a virtual subject.

``experiment_io.drive`` hands every response of a session to operandum
``main``, which no comparison of a matching trial is, and records nothing of
the trials. :func:`run_trials` goes from one event of the trial to the next
instead (a phase that ends, a response, the time limit), routes each choice to
its comparison, and writes the trials to the log.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from contingency.entities import Outcome
from contingency.entities import ResponseEvent as ScheduleResponse
from contingency.schedules.trial_based import GoNoGo, MatchingToSample
from experiment_core import (
    InMemorySink,
    ReinforcementCountExit,
    ResponseEvent,
    SessionEvent,
    SessionState,
    StateChangeEvent,
    TimeLimitExit,
)
from experiment_io.hw.backends.trial_subject import TrialSubject
from experiment_io.hw.backends.virtual import ManualClock
from session_recorder import CANONICAL_CODEBOOK
from session_recorder.format import Field
from session_runner import SessionConfig, SessionRunner

TrialSchedule = MatchingToSample | GoNoGo

# Types of the log that OKL v1 does not define; the header declares them.
TRIAL_CODEBOOK: dict[str, tuple[Field, ...]] = {
    **CANONICAL_CODEBOOK,
    "trial_start": (
        Field("trial", "int", False),  # from 1
        # What is correct: a comparison ("choice_1"), "go" or "nogo". Absent
        # in a respondent procedure, where nothing depends on a response.
        Field("correct", "str", True),
    ),
    "trial_end": (
        Field("trial", "int", False),
        Field("is_correct", "bool", True),
        Field("outcome", "str", True),  # as contingency-py names it
        Field("choice", "str", True),  # absent without a choice
    ),
}


class TrialSink(Protocol):
    """What the trials are written to; ``OklSink`` is one."""

    def emit(self, event: SessionEvent) -> None: ...
    def write_stimulus_on(self, *, timestamp: float, stimulus: str) -> None: ...
    def write_stimulus_off(self, *, timestamp: float, stimulus: str) -> None: ...
    def write_custom(self, *, timestamp: float, type: str, args: Mapping[str, Any]) -> None: ...


class MemoryTrialSink(InMemorySink):
    """Keeps the session events for ``--dry-run``; the trials are counted elsewhere."""

    def write_stimulus_on(self, *, timestamp: float, stimulus: str) -> None: ...
    def write_stimulus_off(self, *, timestamp: float, stimulus: str) -> None: ...
    def write_custom(self, *, timestamp: float, type: str, args: Mapping[str, Any]) -> None: ...


@dataclass(frozen=True)
class TrialCounts:
    """How many trials ended, and how many of them were correct."""

    trials: int
    correct: int


def is_trial_schedule(schedule: object) -> bool:
    return isinstance(schedule, (MatchingToSample, GoNoGo))


def contains_matching(tree: object) -> bool:
    """Return whether an AST in dict form has an MTS anywhere in it."""
    if isinstance(tree, Mapping):
        return tree.get("trial_type") == "MTS" or any(map(contains_matching, tree.values()))
    return isinstance(tree, list) and any(map(contains_matching, tree))


def phase_durations(spec: Mapping[str, Any]) -> dict[str, float]:
    """Return the length of each phase of the ``to_spec`` form of a schedule."""
    params = spec["params"]
    if spec["type"] == "GoNoGo":
        window = float(params["response_window"])
        return {"go": window, "nogo": window, "iti": float(params["iti"])}
    choice = math.inf if params.get("unlimited_choice") else float(params["choice_timeout"])
    return {
        "sample": float(params.get("sample_duration", 0.0)),
        "retention": float(params.get("retention_interval", 0.0)),
        "choice": choice,
        "iti": float(params["iti"]),
    }


def check_sample_is_off_in_delay(spec: Mapping[str, Any], delay: float) -> None:
    """Refuse a ``delay`` that the engine would run as time with the sample on.

    In the DSL it is the time from the offset of the sample to the comparisons,
    and the expression does not say how long the sample is on before that.
    """
    if delay > 0 and not spec["params"].get("retention_interval"):
        raise ValueError(
            "MTS with a delay cannot be run yet: the expression does not say when the sample "
            "goes off, and contingency-py would keep it on during the delay"
        )


def check_access_fits_iti(durations: Mapping[str, float], access: float) -> None:
    """Refuse a reinforcer that lasts into the next trial.

    The ITI runs from the end of the trial, so access is a part of it.
    """
    if access > durations["iti"]:
        raise ValueError(
            f"--reinforcer-duration ({access:g} s) is longer than the ITI "
            f"({durations['iti']:g} s), which starts at the end of the trial: the next trial "
            "would begin while the reinforcer is delivered. Give a longer ITI in the schedule "
            "or a shorter --reinforcer-duration"
        )


class _Observed:
    """The schedule as the session steps it: responses go to the chosen operandum."""

    def __init__(self, schedule: TrialSchedule) -> None:
        self._schedule = schedule
        self.operandum = "main"
        self.outcome: str | None = None  # of the trial that has just ended

    def step(self, now: float, event: ScheduleResponse | None = None) -> Outcome:
        if event is not None:
            event = ScheduleResponse(time=event.time, operandum=self.operandum)
        result = self._schedule.step(now, event)
        ended = result.meta.get("trial_outcome")
        if ended is not None:
            self.outcome = str(ended)
        return result

    def reset(self) -> None:
        self._schedule.reset()


class _SessionSink:
    """Puts the end of a trial between its response and its reinforcer.

    The session hands over the response and the reinforcer it produced
    together, so the end of the trial is written when the second one comes.
    """

    def __init__(self, sink: TrialSink) -> None:
        self._sink = sink
        self.choice: int | None = None
        self.end_trial = lambda: None

    def emit(self, event: SessionEvent) -> None:
        if isinstance(event, ResponseEvent):
            event = ResponseEvent(event.id, event.timestamp, self.choice, event.device_time)
        else:
            self.end_trial()
        self._sink.emit(event)


class _TrialRun:
    """One session. ``run`` is the loop; the rest is what happens at an event."""

    def __init__(
        self,
        schedule: TrialSchedule,
        durations: Mapping[str, float],
        subject: TrialSubject,
        clock: ManualClock,
        sink: TrialSink,
        config: SessionConfig,
    ) -> None:
        self._schedule = schedule
        self._durations = durations
        self._subject = subject
        self._clock = clock
        self._sink = sink
        self._observed = _Observed(schedule)
        self._session_sink = _SessionSink(sink)
        self._session_sink.end_trial = self._end_trial
        self._runner = SessionRunner(
            SessionConfig(
                name=config.name,
                schedule=self._observed,
                exit_condition=config.exit_condition,
                metadata=config.metadata,
            ),
            sink=self._session_sink,
            clock=clock,
        )
        limit = config.exit_condition
        self._limit = clock() + limit.limit if isinstance(limit, TimeLimitExit) else math.inf
        self._trial = -1
        self._phase = ""
        self._phase_end = math.inf
        self._response_at = math.inf
        self._shown: tuple[str, ...] = ()
        self._choice: int | None = None
        self._ended = 0
        self._correct = 0

    def run(
        self,
        *,
        reinforcer_duration: float,
        max_trials: int | None,
        max_duration: float | None,
        max_steps: int,
    ) -> TrialCounts:
        clock, runner = self._clock, self._runner
        start = clock()
        runner.start(start_time=start)
        self._tick()
        steps = 0
        while not runner.is_finished:
            if max_duration is not None and clock() - start >= max_duration:
                break
            if runner.is_reinforcing:
                clock.advance(reinforcer_duration)
                runner.end_reinforcement(clock())
                self._follow()
            elif max_trials is not None and self._ended >= max_trials:
                self._sink.emit(
                    StateChangeEvent(SessionState.RUNNING, SessionState.FINISHED, clock())
                )
                break
            elif steps >= max_steps:
                raise RuntimeError(f"the session did not finish within {max_steps} steps")
            else:
                self._next_event()
            steps += 1
        return TrialCounts(trials=self._ended, correct=self._correct)

    def _next_event(self) -> None:
        """Go to whichever comes first: a response, a phase's end, the time limit."""
        if self._response_at < min(self._phase_end, self._limit):
            self._clock.now = max(self._clock.now, self._response_at)
            self._respond()
            return
        self._clock.now = max(self._clock.now, min(self._phase_end, self._limit))
        before = (self._trial, self._phase)
        self._tick()
        if not self._runner.is_finished and (self._trial, self._phase) == before:
            self._pass_boundary(before)

    def _pass_boundary(self, before: tuple[int, str]) -> None:
        """End a phase that includes its last instant, such as the choice.

        The schedule ends it at the first time after the boundary, so the
        clock goes on by the smallest steps that make a difference.
        """
        step = math.ulp(self._clock.now)
        while (self._trial, self._phase) == before and not self._runner.is_finished:
            self._clock.now += step
            step *= 2
            self._tick()

    def _tick(self) -> None:
        self._runner.handle_tick(self._clock())
        self._follow()

    def _respond(self) -> None:
        self._response_at = math.inf
        self._session_sink.choice = self._choice
        self._observed.operandum = "main" if self._choice is None else f"choice_{self._choice}"
        self._runner.handle_response(self._clock())
        self._follow()

    def _follow(self) -> None:
        """Write what the last step did to the trial, and plan the next one."""
        self._end_trial()
        trial, phase = self._schedule.trial_index, self._schedule.phase
        if self._runner.is_finished or (trial, phase) == (self._trial, self._phase):
            return
        new_trial = trial != self._trial
        self._trial, self._phase = trial, phase
        self._phase_end = self._clock() + self._durations[phase]
        self._response_at = math.inf
        if new_trial:
            self._choice = None
            self._sink.write_custom(
                timestamp=self._clock(),
                type="trial_start",
                args={"trial": trial + 1, "correct": self._correct_answer()},
            )
        if phase == "sample":
            self._show("sample")
        elif phase == "retention":
            self._show()
        elif phase == "choice":
            # Without a sample period the sample comes on with the comparisons.
            self._show(*(("sample", "comparisons") if new_trial else ("comparisons",)))
            self._plan_choice()
        elif phase in ("go", "nogo"):
            self._show(phase)
            if self._subject.responds(go=phase == "go"):
                self._response_at = self._clock() + self._subject.latency(self._durations[phase])

    def _plan_choice(self) -> None:
        assert isinstance(self._schedule, MatchingToSample)
        correct = int(self._schedule.correct_operandum.removeprefix("choice_"))
        self._choice = self._subject.choose(self._schedule.n_comparisons, correct)
        self._response_at = self._clock() + self._subject.latency(self._durations["choice"])

    def _correct_answer(self) -> str:
        if isinstance(self._schedule, MatchingToSample):
            return self._schedule.correct_operandum
        return "go" if self._schedule.current_is_go else "nogo"

    def _end_trial(self) -> None:
        outcome = self._observed.outcome
        if outcome is None:
            return
        self._observed.outcome = None
        # The latency is always inside the choice, so a matching trial ends by a choice.
        choice = None if self._choice is None else f"choice_{self._choice}"
        # The engine calls a miss "incorrect" and a withheld response its own name.
        is_correct = outcome.startswith("correct")
        self._show()
        self._sink.write_custom(
            timestamp=self._clock(),
            type="trial_end",
            args={
                "trial": self._ended + 1,
                "is_correct": is_correct,
                "outcome": outcome,
                "choice": choice,
            },
        )
        self._ended += 1
        self._correct += is_correct

    def _show(self, *stimuli: str) -> None:
        """Take off what is not in ``stimuli`` and put on what is new."""
        now = self._clock()
        for stimulus in self._shown:
            if stimulus not in stimuli:
                self._sink.write_stimulus_off(timestamp=now, stimulus=stimulus)
        for stimulus in stimuli:
            if stimulus not in self._shown:
                self._sink.write_stimulus_on(timestamp=now, stimulus=stimulus)
        self._shown = stimuli


def run_trials(
    schedule: TrialSchedule,
    durations: Mapping[str, float],
    *,
    subject: TrialSubject,
    clock: ManualClock,
    sink: TrialSink,
    name: str,
    exit_condition: ReinforcementCountExit | TimeLimitExit | None,
    max_trials: int | None,
    reinforcer_duration: float,
    max_duration: float | None,
    max_steps: int,
) -> TrialCounts:
    """Run one session of ``schedule`` and write it to ``sink``.

    The session ends by ``exit_condition``, or when ``max_trials`` trials have
    ended and the reinforcer of the last one is over. Raises
    :class:`RuntimeError` when neither happens within ``max_steps`` events.
    """
    config = SessionConfig(name=name, schedule=schedule, exit_condition=exit_condition)
    return _TrialRun(schedule, durations, subject, clock, sink, config).run(
        reinforcer_duration=reinforcer_duration,
        max_trials=max_trials,
        max_duration=max_duration,
        max_steps=max_steps,
    )

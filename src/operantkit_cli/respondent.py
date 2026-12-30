"""Run the respondent (CS-US) procedures of contingency-dsl's Tier A.

``contingency.respondent.expand`` gives the trials of an expression with the
times it fixes. This module lays them out on the session clock with what the
expression leaves open (the ITI, and where it has none, the duration of the CS
and the onset of the US) and writes each presentation to the log. A value that
is missing is asked for by the name of its option; none is chosen here.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from contingency.errors import RespondentUnresolvedError
from contingency.respondent import TIER_A_TYPES, expand
from contingency_dsl.serializer import to_dict
from experiment_core import SessionState, StateChangeEvent

from .trials import TrialSink

# Options that only these procedures use, by their name in ``args``.
OPTIONS = {
    "trials": "--trials",
    "iti": "--iti",
    "cs_duration": "--cs-duration",
    "us_onset": "--us-onset",
    "cs": "--cs",
    "us": "--us",
}
# What ``expand`` calls the values it misses.
_MISSING = {"trials": "trials", "labels.cs": "cs", "labels.us": "us"}
# Their CS and no-CS periods have the same length, and the US falls inside.
_PERIODS = frozenset({"Contingency", "TrulyRandom"})


@dataclass(frozen=True)
class Presentation:
    """One stimulus, on the session clock."""

    stimulus: str
    on: float
    off: float


@dataclass(frozen=True)
class PlannedTrial:
    start: float
    end: float
    presentations: tuple[Presentation, ...]


@dataclass(frozen=True)
class RespondentSession:
    """The whole session, known before it starts: nothing depends on a response."""

    trials: tuple[PlannedTrial, ...]
    cs: tuple[str, ...]
    us: tuple[str, ...]

    @property
    def duration(self) -> float:
        return self.trials[-1].end if self.trials else 0.0

    @property
    def us_presentations(self) -> int:
        return sum(p.stimulus in self.us for t in self.trials for p in t.presentations)


def respondent_spec(program: Any) -> dict[str, Any] | None:
    """Return the Tier A node of ``program``, or ``None`` when it is not one."""
    tree = to_dict(program)
    spec = tree.get("schedule")
    if not isinstance(spec, dict) or spec.get("type") not in TIER_A_TYPES:
        return None
    if spec["type"] == "Compound" and "cs_list" not in spec:
        return None  # the operant Compound (Conc, Chain, ...) has the same name
    declared = [d["name"] for d in tree.get("param_decls", ())]
    if declared:
        raise ValueError(f"{', '.join(declared)} has no meaning in a respondent procedure")
    return spec


class _Values:
    """The options, which remembers those the procedure asked for."""

    def __init__(self, args: argparse.Namespace, element: str) -> None:
        self._args = args
        self._element = element
        self._used: set[str] = set()

    def get(self, name: str) -> Any:
        self._used.add(name)
        return getattr(self._args, name)

    def need(self, name: str) -> Any:
        value = self.get(name)
        if value is None:
            raise self.missing(OPTIONS[name])
        return value

    def missing(self, what: str) -> ValueError:
        return ValueError(f"{self._element} needs {what}: the expression does not give it")

    def refuse_unused(self) -> None:
        for name, flag in OPTIONS.items():
            if getattr(self._args, name) is not None and name not in self._used:
                raise ValueError(
                    f"{flag} has no effect on this {self._element}: the expression fixes it "
                    "or does not use it"
                )


def check_options(args: argparse.Namespace) -> None:
    """Refuse what a respondent procedure cannot run with."""
    if args.backend != "virtual":
        raise ValueError(
            "--backend serial cannot run a respondent procedure: the serial protocol has no "
            "command to present a stimulus"
        )
    for name in ("exit_reinforcers", "exit_time", "exit_trials", "max_duration"):
        if getattr(args, name) is not None:
            flag = "--" + name.replace("_", "-")
            raise ValueError(f"{flag} cannot end a respondent procedure: --trials and --iti do")
    if args.virtual_accuracy is not None:
        raise ValueError("--virtual-accuracy: no response is simulated in a respondent procedure")
    if args.trials is not None and args.trials < 1:
        raise ValueError("--trials must be >= 1")
    if args.iti is not None and not 0 <= args.iti < math.inf:
        raise ValueError("--iti must be >= 0 and finite")
    if args.cs_duration is not None and not 0 < args.cs_duration < math.inf:
        raise ValueError("--cs-duration must be > 0 and finite")
    if args.us_onset is not None and not 0 <= args.us_onset < math.inf:
        raise ValueError("--us-onset must be >= 0 and finite")
    if not 0 <= args.reinforcer_duration < math.inf:
        raise ValueError("--reinforcer-duration must be >= 0 and finite")


def refuse_options(args: argparse.Namespace) -> None:
    """Refuse the options of this module with an operant schedule."""
    for name, flag in OPTIONS.items():
        if getattr(args, name) is not None:
            raise ValueError(f"{flag} is for respondent procedures such as Pair.ForwardDelay")


def plan(spec: Mapping[str, Any], args: argparse.Namespace, seed: int) -> RespondentSession:
    """Lay out the session of ``spec``, or say which value is missing."""
    element = str(spec["type"])
    values = _Values(args, element)
    trials = _expand(spec, values, seed)
    clock = 0.0
    planned: list[PlannedTrial] = []
    for trial in trials:
        own_iti = trial["iti_s"]
        start = clock + (values.need("iti") if own_iti is None else own_iti)
        length, shown = _lay_out(trial, element, values)
        planned.append(
            PlannedTrial(
                start=start,
                end=start + length,
                presentations=tuple(
                    Presentation(p.stimulus, start + p.on, start + p.off) for p in shown
                ),
            )
        )
        clock = start + length
    values.refuse_unused()
    session = RespondentSession(
        trials=tuple(planned),
        cs=tuple(sorted({cs for t in trials for cs in t["cs"]})),
        us=tuple(sorted({t["us"] for t in trials if t["us"] is not None})),
    )
    both = set(session.cs) & set(session.us)
    if both:
        raise ValueError(f"the CS and the US have the same name: {', '.join(sorted(both))}")
    _check_separation(trials, session)
    return session


def _expand(spec: Mapping[str, Any], values: _Values, seed: int) -> list[dict[str, Any]]:
    options: dict[str, Any] = {"seed": seed}
    if "trials" not in spec:
        options["trials"] = values.need("trials")
    labels: dict[str, str] = {}
    if spec["type"] == "Contingency":
        labels["cs"] = values.need("cs")
    if spec["type"] == "Contingency" or (spec["type"] == "Differential" and "us" not in spec):
        labels["us"] = values.need("us")
    if labels:
        options["labels"] = labels
    try:
        return expand(spec, options)
    except RespondentUnresolvedError as exc:
        name = _MISSING.get(exc.missing)
        raise values.missing(OPTIONS[name] if name else exc.missing) from exc


def _lay_out(
    trial: Mapping[str, Any], element: str, values: _Values
) -> tuple[float, list[Presentation]]:
    """Return the length of one trial and its stimuli, from the trial's start."""
    time, gap = trial["time"], trial["time"]["gap"]
    cs, us = trial["order"] or trial["cs"], trial["us"]
    us_duration = values.get("reinforcer_duration")
    period = values.need("cs_duration") if element in _PERIODS else 0.0

    def cs_duration() -> float:
        if time["cs_on"] is not None and time["cs_off"] is not None:
            return float(time["cs_off"] - time["cs_on"])
        return float(values.need("cs_duration"))

    shown: list[Presentation] = []
    cs_off = 0.0
    if cs:
        on = time["cs_on"]
        if on is None:  # Pair.Backward: from the end of the US
            on = us_duration + gap["s"]
        for label in cs:
            cs_off = on + cs_duration()
            shown.append(Presentation(label, on, cs_off))
            if trial["order"]:
                on = cs_off + gap["s"]
    if us is not None:
        us_on = time["us_on"]
        if us_on is None and gap is not None and gap["from"] == "cs_off":
            us_on = cs_off + gap["s"]
        if us_on is None:
            us_on = values.need("us_onset")
            if element in _PERIODS and us_on + us_duration > period:
                raise ValueError(
                    f"the US (--us-onset {us_on:g}, {us_duration:g} s) does not fit in the "
                    f"{period:g}-s periods of {element} (--cs-duration)"
                )
        shown.append(Presentation(us, us_on, us_on + us_duration))
    elif element in _PERIODS or element == "Differential":
        values.get("us_onset")  # used by the trials that have a US
    return max([period, *(p.off for p in shown)]), shown


def _check_separation(trials: list[dict[str, Any]], session: RespondentSession) -> None:
    """Check ``min_separation``: every US that far from every CS, before or after."""
    cs = [p for t in session.trials for p in t.presentations if p.stimulus in session.cs]
    for trial, planned in zip(trials, session.trials, strict=True):
        gap = trial["time"]["gap"]
        if gap is None or gap["from"] != "any_cs":
            continue
        for us in planned.presentations:
            nearest = min((max(c.on - us.on, us.on - c.off) for c in cs), default=math.inf)
            if nearest < gap["s"]:
                raise ValueError(
                    f"a US comes {max(nearest, 0.0):g} s from a CS, less than min_separation "
                    f"({gap['s']:g} s); give a longer --iti"
                )


def write(session: RespondentSession, sink: TrialSink) -> None:
    """Write every presentation in the order of time."""
    sink.emit(StateChangeEvent(SessionState.IDLE, SessionState.RUNNING, 0.0))
    for number, trial in enumerate(session.trials, start=1):
        sink.write_custom(timestamp=trial.start, type="trial_start", args={"trial": number})
        # At the same time, what goes off comes before what comes on, except for
        # a stimulus of no duration, which must come on first.
        changes = sorted(
            [(p.on, 1, i, True, p.stimulus) for i, p in enumerate(trial.presentations)]
            + [
                (p.off, 0 if p.off > p.on else 2, i, False, p.stimulus)
                for i, p in enumerate(trial.presentations)
            ]
        )
        for time, _, _, on, stimulus in changes:
            if on:
                sink.write_stimulus_on(timestamp=time, stimulus=stimulus)
            else:
                sink.write_stimulus_off(timestamp=time, stimulus=stimulus)
        sink.write_custom(timestamp=trial.end, type="trial_end", args={"trial": number})
    sink.emit(StateChangeEvent(SessionState.RUNNING, SessionState.FINISHED, session.duration))

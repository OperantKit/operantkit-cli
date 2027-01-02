"""The sessions of several phases in experiment-core-rs, run with the Python packages.

No command runs several phases on one log, so this puts the public parts of
session-recorder, session-runner and experiment-io together. One subject and one
clock go through all phases; each phase is a new session between its
``phase_enter`` and ``phase_exit`` lines, with its stimuli on. ``habituation`` is
one session with phases without a schedule around it.
"""

from contingency.schedules import EXT, FR, VI, Concurrent
from experiment_core import ReinforcementCountExit, TimeLimitExit
from experiment_io import drive
from experiment_io.hw.backends.virtual import (
    ManualClock,
    MultiVirtualOperandum,
    MultiVirtualSubject,
    RecordingReinforcer,
    VirtualOperandum,
    VirtualSubject,
)
from session_recorder import OklSink
from session_runner import SessionConfig, SessionRunner


def conc(a, b, cod=0.0):
    return Concurrent({"c0": a, "c1": b}, cod=cod)


# NAME: (session name, responses per second, seed, operanda, phases); a phase is
# (label, context, stimuli, schedule, exit condition).
RUNS = {
    "phases": (
        "aba",
        1.0,
        2,
        1,
        [
            ("acquisition", "A", ["houselight"], VI(10.0, seed=7), ReinforcementCountExit(count=5)),
            ("extinction", "B", [], EXT(), TimeLimitExit(limit=60.0)),
            ("test", "A", ["houselight"], EXT(), TimeLimitExit(limit=30.0)),
        ],
    ),
    "phases_conc": (
        "conc_phases",
        0.5,
        4,
        2,
        [
            (
                "baseline",
                "A",
                ["houselight", "left key red"],
                conc(VI(10.0, seed=3), VI(20.0, seed=4), 2.0),
                ReinforcementCountExit(count=6),
            ),
            (
                "reversal",
                "A",
                ["houselight"],
                conc(VI(20.0, seed=5), VI(10.0, seed=6), 2.0),
                TimeLimitExit(limit=60.0),
            ),
            ("extinction", None, [], conc(EXT(), EXT()), TimeLimitExit(limit=20.0)),
        ],
    ),
}


def run(name, output):
    session_name, rate_hz, seed, count, phases = RUNS[name]
    clock = ManualClock()
    if count == 1:
        operanda = [VirtualOperandum(0, VirtualSubject(rate_hz=rate_hz, seed=seed), clock)]
    else:
        subject = MultiVirtualSubject([rate_hz] * count, [seed + i for i in range(count)])
        operanda = MultiVirtualOperandum(subject, clock).split()
    sink = OklSink(output)
    sink.write_header(
        session_name=session_name,
        clock_type="ManualClock",
        session_start=clock(),
        metadata={"decision": "host"},
    )
    for label, context, stimuli, schedule, exit_condition in phases:
        sink.write_phase_enter(
            timestamp=clock(), label=label, context=None if context is None else {"name": context}
        )
        for stimulus in stimuli:
            sink.write_stimulus_on(timestamp=clock(), stimulus=stimulus)
        config = SessionConfig(name=label, schedule=schedule, exit_condition=exit_condition)
        runner = SessionRunner(config, sink=sink, clock=clock)
        runner.start(start_time=clock())
        drive(
            runner,
            operanda=operanda,
            reinforcers=[RecordingReinforcer(i) for i in range(count)],
            clock=clock,
            reinforcer_duration=0.5,
            max_steps=100_000,
        )
        for stimulus in stimuli:
            sink.write_stimulus_off(timestamp=clock(), stimulus=stimulus)
        ended_by = "time" if isinstance(exit_condition, TimeLimitExit) else "reinforcers"
        sink.write_phase_exit(timestamp=clock(), label=label, ended_by=ended_by)


def habituation(output):
    """Responses at given times; the runner writes the phases."""
    sink = OklSink(output)
    sink.write_header(session_name="habituation", clock_type="ManualClock", session_start=0.0)
    schedule = conc(FR(2), FR(3))
    config = SessionConfig(schedule=schedule, exit_condition=ReinforcementCountExit(count=2))
    runner = SessionRunner(config, sink=sink)
    runner.begin_phase("habituation", 0.0, context={"name": "A", "location": "chamber 1"})
    runner.handle_response_on(1, 12.5, device_time=12.25)
    runner.handle_response_on(0, 30.0)
    runner.end_phase(60.0)
    runner.begin_phase("lever_exposure", 60.0)
    runner.handle_response(61.0)
    runner.end_phase(61.0, ended_by="responses")
    runner.start(70.0, phase="training", context={"name": "B"})
    runner.handle_tick(70.5)
    for operandum, time in [(0, 71.0), (1, 72.0), (0, 73.0)]:
        runner.handle_response_on(operandum, time)
    runner.handle_response_on(0, 73.5)
    runner.end_reinforcement(76.0)
    runner.handle_response_on(1, 77.0)
    runner.handle_response_on(1, 78.0)
    runner.end_reinforcement(81.0)
    runner.handle_response_on(0, 82.0)
    runner.begin_phase("post_session", 85.0)
    runner.handle_response_on(1, 90.0)
    runner.end_phase(100.0, ended_by="time")

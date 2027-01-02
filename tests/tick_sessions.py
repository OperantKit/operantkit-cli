"""The sessions with time ticks in experiment-core-rs, run with the Python packages.

``operantkit-py run`` sends no tick while a reinforcer is delivered, so this
drives a ``SessionRunner`` by hand. The log is written as the session goes. The
events that stay in memory have to be the same as those in the log.
"""

from pathlib import Path

from contingency.schedules import FR, FT, Concurrent, Tandem
from experiment_core import ReinforcementCountExit
from session_recorder import OklSink
from session_runner import SessionConfig, SessionRunner

# NAME: (schedule, reinforcers until the end, steps). A step is ("tick", time),
# ("end", time) for the end of a reinforcer, or ("response", time, operandum).
RUNS = {
    "ticks_fr": (
        lambda: FR(2),
        2,
        [
            ("response", 1.0, None),
            ("response", 2.0, None),
            ("tick", 2.5),
            ("tick", 2.9),
            ("end", 3.0),
            ("response", 4.0, None),
            ("response", 5.0, None),
            ("tick", 5.5),
            ("end", 6.0),
        ],
    ),
    "ticks_ft": (
        lambda: FT(5.0),
        1,
        [
            ("tick", 0.0),
            ("response", 3.0, None),
            ("tick", 5.0),
            ("tick", 5.5),
            ("tick", 5.9),
            ("end", 6.0),
        ],
    ),
    "ticks_conc": (
        lambda: Concurrent({"c0": FR(2), "c1": FR(1)}),
        2,
        [
            ("response", 1.0, 0),
            ("response", 2.0, 1),
            ("tick", 2.5),
            ("response", 2.6, 0),
            ("tick", 2.9),
            ("end", 3.0),
            ("response", 4.0, 0),
            ("tick", 4.5),
            ("end", 5.0),
        ],
    ),
    "ticks_conc_delayed": (
        lambda: Concurrent({"c0": Tandem([FR(1), FT(5.0)]), "c1": FR(5)}),
        2,
        [
            ("response", 1.0, 0),
            ("response", 3.0, 1),
            ("tick", 6.0),
            ("end", 7.0),
            ("response", 8.0, 0),
            ("tick", 13.0),
            ("end", 14.0),
        ],
    ),
    "ticks_conc_before_responses": (
        lambda: Concurrent({"c0": FR(5), "c1": FT(5.0)}),
        1,
        [("tick", 0.0), ("tick", 5.0), ("end", 6.0)],
    ),
}


def open_log(output, name):
    sink = OklSink(output)
    sink.write_header(session_name=name, clock_type="ManualClock", session_start=0.0)
    return sink


def run(name, output):
    make_schedule, count, steps = RUNS[name]
    config = SessionConfig(
        name=name, schedule=make_schedule(), exit_condition=ReinforcementCountExit(count=count)
    )
    runner = SessionRunner(config, sink=open_log(output, name))
    runner.start(start_time=0.0)
    for kind, time, *operandum in steps:
        if kind == "tick":
            runner.handle_tick(time)
        elif kind == "end":
            runner.end_reinforcement(time)
        elif operandum[0] is None:
            runner.handle_response(time)
        else:
            runner.handle_response_on(operandum[0], time)

    kept = Path(output).with_suffix(".kept")
    sink = open_log(kept, name)
    for event in runner.session.events:
        sink.emit(event)
    assert kept.read_bytes() == Path(output).read_bytes(), "events changed after they were logged"

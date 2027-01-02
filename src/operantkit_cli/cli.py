"""Command-line entry point for OperantKit sessions.

Runs an experiment declaratively: parse a contingency-dsl schedule
expression, build the runtime schedule, drive it via
``session_runner.SessionRunner`` through ``experiment_io.drive``, and
persist events through ``session_recorder.OklSink``.

Two backends supply the responses and receive the reinforcers:

- ``virtual`` (default): a seeded Poisson subject on a simulated clock.
- ``serial``: a device on a serial port speaking the experiment-io serial
  wire format, on the host's monotonic clock (requires pyserial).

Examples
--------
Run an FR(3) session against a virtual Poisson subject until 5
reinforcers have been delivered::

    operantkit-py run --schedule "FR3" --output fr3.okl \\
        --exit-reinforcers 5 --virtual-rate-hz 5.0

Run CRF against a device on a serial port until 20 reinforcers::

    operantkit-py run --backend serial --port /dev/cu.usbmodem1 \\
        --schedule "CRF" --output crf.okl --exit-reinforcers 20

``--reinforcer-port`` sends the reinforcer commands to another device, which
other sessions may be sending to at the same time.

Run matching-to-sample for 20 trials with a virtual subject that is correct on
80 % of them, and delay conditioning for 10 trials::

    operantkit-py run --schedule "MTS(comparisons=3, consequence=CRF, ITI=5-s)" \\
        --output mts.okl --exit-trials 20 --virtual-accuracy 0.8
    operantkit-py run --schedule "Pair.ForwardDelay(tone, food, isi=10-s, cs_duration=10-s)" \\
        --output delay.okl --trials 10 --iti 60

Run one session per box from a table of boxes and subjects::

    operantkit-py run-boxes boxes.toml
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import errno
import functools
import math
import secrets
import sys
import time
from collections.abc import Callable, Sequence

from contingency.bridge import draws_without_seed, from_dsl
from contingency.bridge.spec import to_spec
from contingency.errors import ScheduleConfigError
from contingency.schedules.concurrent import Concurrent
from contingency_dsl import DslError, parse
from contingency_dsl.annotations.apparatus.extension import ApparatusExtension
from contingency_dsl.annotations.measurement.extension import MeasurementExtension
from contingency_dsl.annotations.stimulus.extension import StimulusExtension
from contingency_dsl.annotations.subjects.extension import SubjectsExtension
from contingency_dsl.annotations.temporal.extension import TemporalExtension
from contingency_dsl.extensions import ExtensionRegistry
from contingency_dsl.serializer import to_dict
from experiment_core import (
    InMemorySink,
    ReinforcementCountExit,
    ReinforcerStartEvent,
    TimeLimitExit,
)
from experiment_io import DeviceDisconnected, drive, host_clock
from experiment_io.device import (
    DEVICE_CLOCK_TYPE,
    DeviceEvent,
    DeviceStatus,
    DeviceUnsupportedError,
    device_schedule_from_spec,
    drive_device,
)
from experiment_io.hw.backends.serial import (
    MultiSerialOperandum,
    SerialOperandum,
    SerialReinforcer,
)
from experiment_io.hw.backends.trial_subject import TrialSubject
from experiment_io.hw.backends.virtual import (
    ManualClock,
    MultiVirtualOperandum,
    MultiVirtualSubject,
    RecordingReinforcer,
    VirtualOperandum,
    VirtualSubject,
)
from session_recorder import APPARATUS_CODEBOOK, OklSink, installed_versions, provenance
from session_runner import SessionConfig, SessionRunner, tee

from . import boxes, crash, respondent
from .connection_log import ConnectionLog
from .device_log import DeviceLog
from .dry_run import (
    DRY_RUN_REINFORCER_EXIT_MAX_STEPS as _DRY_RUN_REINFORCER_EXIT_MAX_STEPS,
)
from .dry_run import (
    DryRunSummary,
    RunResult,
    format_respondent_summary,
    format_summary,
    result_from_reinforcer_times,
    simulate,
)
from .options import DEFAULT_ACCURACY, TableRunParser, add_run_arguments, build_parser
from .options import REINFORCER_EXIT_MAX_STEPS as _REINFORCER_EXIT_MAX_STEPS
from .reinforcer_port import DEFAULT_BAUD, ReinforcerPort
from .session_log import LogIncompleteError, session_log
from .trials import (
    TRIAL_CODEBOOK,
    MemoryTrialSink,
    TrialCounts,
    TrialSink,
    check_access_fits_iti,
    check_sample_is_off_in_delay,
    contains_matching,
    is_trial_schedule,
    phase_durations,
    run_trials,
)

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

# Step cap for the serial backend when --max-steps is not given. ``drive``
# counts every idle poll as a step, so on a real clock the step count grows
# with elapsed time (about 1,000 per second at the default poll interval)
# and says nothing about the session's length. The session is bounded by its
# exit condition and by --max-duration instead.
_SERIAL_MAX_STEPS = 2**62

# What pyserial's ``flock`` raises when another program holds the lock, and
# when the device or its file system has no locks.
_LOCK_HELD = frozenset({errno.EAGAIN, errno.EWOULDBLOCK})
_LOCK_UNSUPPORTED = frozenset(
    {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOLCK, errno.ENOSYS}
)

# Exit statuses of ``operantkit-py run`` (0 = finished, 1 = an unhandled error).
EXIT_FAILURE = 1
EXIT_USAGE = 2


_ANNOTATIONS = ExtensionRegistry.build(
    ApparatusExtension(),
    MeasurementExtension(),
    StimulusExtension(),
    SubjectsExtension(),
    TemporalExtension(),
)


def _build_schedule(source: str, seed: int | None = None):
    """Parse a DSL string and bridge it to a runtime schedule.

    Program-level annotations are accepted. ``@algorithm(seed=S)`` seeds
    the VI / VR / VT schedules so the session is reproducible; ``seed`` is
    for the values that the text gives no seed for.
    """
    ast = parse(source, extensions=_ANNOTATIONS)
    return from_dsl(ast, default_seed=seed)


def _draw_schedule_seed(source: str) -> int | None:
    """Return a new seed when ``source`` leaves values to chance, else ``None``.

    The log keeps it, so the values of the session can be drawn again.
    """
    if draws_without_seed(parse(source, extensions=_ANNOTATIONS)):
        return secrets.randbits(32)
    return None


def _origin(args: argparse.Namespace) -> dict:
    """Return the header metadata that says what made the log: seeds and versions."""
    packages = [crash.ROOT_PACKAGE, *(["pyserial"] if args.backend == "serial" else [])]
    return provenance(
        installed_versions(*packages),
        seed=args.seed if args.backend == "virtual" else None,
        schedule_seed=args.schedule_seed,
    )


def _build_exit(args: argparse.Namespace):
    """Return the exit condition; ``None`` with ``--exit-trials``, which the
    loop over the trials checks itself."""
    if args.exit_trials is not None:
        if args.exit_trials < 1:
            raise ValueError("--exit-trials must be >= 1")
        return None
    if args.exit_reinforcers is None and args.exit_time is None:
        raise ValueError(
            "one of --exit-reinforcers, --exit-time and --exit-trials "
            "(trial-based schedules) is required"
        )
    if args.exit_reinforcers is not None:
        if args.exit_reinforcers < 1:
            raise ValueError("--exit-reinforcers must be >= 1")
        return ReinforcementCountExit(count=args.exit_reinforcers)
    if not args.exit_time > 0:  # NaN is not
        raise ValueError("--exit-time must be > 0")
    return TimeLimitExit(limit=args.exit_time)


def _check_values(args: argparse.Namespace) -> None:
    """Reject numbers with which the session would fail once it runs."""
    if args.backend == "virtual":
        if not 0 < args.virtual_rate_hz < math.inf:
            raise ValueError("--virtual-rate-hz must be > 0 and finite")
        if args.exit_time == math.inf and args.max_steps is None:
            raise ValueError("--exit-time must be finite with the virtual subject")
    if not 0 <= args.reinforcer_duration < math.inf:
        raise ValueError("--reinforcer-duration must be >= 0 and finite")
    if args.max_steps is not None and args.max_steps < 1:
        raise ValueError("--max-steps must be >= 1")
    if not args.poll_interval >= 0:
        raise ValueError("--poll-interval must be >= 0")
    if args.max_duration is not None and not args.max_duration > 0:
        raise ValueError("--max-duration must be > 0")
    for flag, baud in (("--baud", args.baud), ("--reinforcer-baud", args.reinforcer_baud)):
        if baud is not None and baud < 1:
            raise ValueError(f"{flag} must be >= 1")


def _check_backend(args: argparse.Namespace) -> None:
    """Reject backend options that do not fit together or with the schedule."""
    if args.backend == "virtual":
        for flag, value in (
            ("--port", args.port),
            ("--baud", args.baud),
            ("--reinforcer-port", args.reinforcer_port),
            ("--reinforcer-baud", args.reinforcer_baud),
            ("--decision", args.decision),
            ("--share-port", args.share_port or None),
        ):
            if value is not None:
                raise ValueError(f"{flag} requires --backend serial")
        return
    if args.port is None:
        raise ValueError("--backend serial requires --port")
    if args.reinforcer_baud is not None and args.reinforcer_port is None:
        raise ValueError("--reinforcer-baud requires --reinforcer-port")
    if args.reinforcer_port == args.port and args.reinforcer_baud not in (
        None,
        args.baud or DEFAULT_BAUD,
    ):
        raise ValueError("--port and --reinforcer-port are the same port: give one baud rate")
    if args.decision == "device":
        if args.reinforcer_port is not None:
            raise ValueError(
                "--reinforcer-port cannot be used with --decision device: the device on "
                "--port delivers the reinforcers itself and this process sends no "
                "reinforcer command; run it with --decision host"
            )
        _device_schedule(args)  # refuses before the port is opened


def _device_schedule(args: argparse.Namespace) -> dict:
    """Return the ``load`` schedule for ``--decision device``, or refuse it."""
    if args.exit_reinforcers is None:
        raise ValueError(
            "--decision device requires --exit-reinforcers (the device stops "
            "itself after that many reinforcers); or run it with --decision host"
        )
    spec = to_spec(
        parse(args.schedule, extensions=_ANNOTATIONS), default_seed=args.schedule_seed
    )
    if not isinstance(spec, dict):
        raise DeviceUnsupportedError(
            f'schedule "{args.schedule}" cannot run on the device; '
            "run it on the host with --decision host"
        )
    return device_schedule_from_spec(spec, args.schedule)


def run_device(args: argparse.Namespace, port) -> int:
    """Execute ``run --decision device``: the device decides, this records.

    Session time is the device clock: the header says ``clock_type =
    "device"``, ``session_start`` is the ``ts`` of ``started`` and every
    line carries the device's time. The session goes on when the port fails
    or the device restarts or is stopped; ``DeviceLog`` writes that down.
    """
    with contextlib.ExitStack() as until_written:
        return _run_device(args, port, until_written)


def _run_device(args: argparse.Namespace, port, until_written: contextlib.ExitStack) -> int:
    schedule = _device_schedule(args)
    clock = _serial_clock()
    logs: list[DeviceLog] = []

    def on_start(session_start: float, firmware: str | None) -> None:
        # Not before the device has started: a refused schedule leaves no trace.
        okl = until_written.enter_context(session_log(args.output, background=True))
        okl.write_header(
            session_name=args.name,
            clock_type=DEVICE_CLOCK_TYPE,
            session_start=session_start,
            subject_id=args.subject,
            metadata={
                "dsl": args.schedule,
                "backend": "serial",
                "decision": "device",
                "device_firmware": str(firmware),
                "reinforcer_duration_s": args.reinforcer_duration,
                **_box_metadata(args),
                **_origin(args),
            },
            codebook=APPARATUS_CODEBOOK,
        )
        logs.append(DeviceLog(okl, session_start))

    def on_event(event: DeviceEvent) -> None:
        logs[0].on_event(event)

    def on_status(status: DeviceStatus) -> None:
        logs[0].on_status(status)

    try:
        outcome = drive_device(
            lambda: port,
            schedule,
            reinforcers=args.exit_reinforcers,
            reinforcer_duration=args.reinforcer_duration,
            clock=clock,
            on_start=on_start,
            on_event=on_event,
            on_status=on_status,
            max_duration=args.max_duration if args.max_duration is not None else math.inf,
            label=args.schedule,
            reopen=functools.partial(_open_port, args),
        )
    except DeviceDisconnected as exc:  # lost while loading or starting
        print(f"operantkit-py: error: {exc}", file=sys.stderr)
        print(
            "operantkit-py: no log was written; if the device received the start command, "
            "it may still be running the schedule on its own",
            file=sys.stderr,
        )
        return EXIT_USAGE
    for line in logs[0].summary(outcome, args.port, args.output):
        print(f"operantkit-py: {line}", file=sys.stderr)
    return 0


def _box_metadata(args: argparse.Namespace) -> dict:
    """Return the header metadata that says which box this is and how it is shared."""
    metadata: dict = {}
    if args.box is not None:
        metadata["box"] = args.box
    if args.share_port:
        metadata["shared_port"] = True
    return metadata


def _open_serial(port: str, baud: int, *, exclusive: bool = False):
    """Open ``port``, a device name or a pyserial URL, for non-blocking reads.

    ``exclusive`` asks for pyserial's advisory lock (POSIX) before the port
    is touched. A program that does not ask for the lock can still open it.
    """
    try:
        import serial
    except ImportError as exc:
        raise ValueError(
            "--backend serial requires pyserial; install it with "
            '`pip install pyserial` (or `pip install "operantkit-cli[serial]"`)'
        ) from exc
    return serial.serial_for_url(port, baud, timeout=0, exclusive=exclusive or None)


def _open_response_port(port: str, baud: int, *, share: bool):
    """Open the port the responses are read from, as its only reader.

    Two readers split the lines between them, so a port that another session
    reads is refused unless ``share``. Sessions that only write to it hold no
    lock and are not in the way. With ``share`` the lock is a shared one, so
    that a later session without the option is refused while any of them runs.
    """
    if share:
        opened = _open_serial(port, baud)
        _lock_shared(opened)
        return opened
    try:
        return _open_serial(port, baud, exclusive=True)
    except OSError as exc:
        if exc.errno in _LOCK_HELD:
            raise ValueError(
                f"another program is reading {port}; with two readers, each gets only "
                "part of the responses. Close the other one, or give --share-port to "
                "run anyway (the log will say so)"
            ) from exc
        if exc.errno not in _LOCK_UNSUPPORTED:
            raise
    return _open_serial(port, baud)


def _lock_shared(port) -> None:
    """Take a shared lock on ``port`` where that is possible.

    It is not when a session without ``--share-port`` holds the port, on
    Windows, and for connections that are not a file.
    """
    if fcntl is None:
        return
    with contextlib.suppress(OSError, ValueError, AttributeError):
        fcntl.flock(port.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)


def _open_ports(args: argparse.Namespace) -> tuple:
    """Open ``--port`` and, if it is another one, ``--reinforcer-port``.

    Returns ``(port, reinforcer_port)``; the second is ``None`` when the
    reinforcer commands go to ``--port``.
    """
    port = _open_port(args)
    if args.reinforcer_port in (None, args.port):
        return port, None
    try:
        return port, _open_reinforcer_port(args)
    except BaseException:
        port.close()
        raise


def _open_port(args: argparse.Namespace):
    """Open ``--port``, at the start and after a disconnect."""
    return _open_response_port(args.port, args.baud or DEFAULT_BAUD, share=args.share_port)


def _open_reinforcer_port(args: argparse.Namespace) -> ReinforcerPort:
    """Open ``--reinforcer-port``, at the start and after a disconnect."""
    baud = args.reinforcer_baud or args.baud or DEFAULT_BAUD
    return ReinforcerPort(_open_serial(args.reinforcer_port, baud), args.reinforcer_port)


def _close_ports(ports: Sequence, *, ignore_errors: bool) -> None:
    """Close every port, then raise the first ``OSError`` unless ignored."""
    errors = []
    for port in ports:
        if port is None:
            continue
        try:
            port.close()
        except OSError as exc:
            errors.append(exc)
    if errors and not ignore_errors:
        raise errors[0]


def _serial_clock() -> Callable[[], float]:
    """Return the session clock of the serial backend."""
    return host_clock()


def _build_virtual_operanda(schedule, args: argparse.Namespace, clock: ManualClock) -> list:
    """Build one virtual operandum per schedule component.

    A concurrent schedule gets one independent Poisson responder per
    component (seeds ``seed``, ``seed + 1``, ...), so every component is
    exposed to responding. Any other schedule gets a single operandum.
    """
    if isinstance(schedule, Concurrent):
        n = len(schedule.components)
        subject = MultiVirtualSubject(
            rates_hz=[args.virtual_rate_hz] * n,
            seeds=[args.seed + i for i in range(n)],
        )
        return MultiVirtualOperandum(subject, clock).split()
    subject = VirtualSubject(rate_hz=args.virtual_rate_hz, seed=args.seed)
    return [VirtualOperandum(0, subject, clock)]


def _check_trial_options(args: argparse.Namespace, schedule) -> None:
    """Refuse trial options without trials, and trials that cannot be run."""
    program = parse(args.schedule, extensions=_ANNOTATIONS)
    tree = to_dict(program)["schedule"]
    if not is_trial_schedule(schedule):
        if contains_matching(tree):
            raise ValueError(
                "MTS inside another schedule cannot be run: its choices would not reach the "
                "comparisons; run it on its own"
            )
        for flag, value in (
            ("--exit-trials", args.exit_trials),
            ("--virtual-accuracy", args.virtual_accuracy),
        ):
            if value is not None:
                raise ValueError(f"{flag} requires an MTS or GoNoGo schedule")
        return
    if args.backend != "virtual":
        raise ValueError(
            "--backend serial cannot run MTS or GoNoGo: the serial protocol has no command "
            "to present a stimulus"
        )
    if args.virtual_accuracy is not None and not 0 <= args.virtual_accuracy <= 1:
        raise ValueError("--virtual-accuracy must be from 0 to 1")
    spec = to_spec(program)
    check_sample_is_off_in_delay(spec, tree.get("delay") or 0.0)
    check_access_fits_iti(phase_durations(spec), args.reinforcer_duration)


def _trial_durations(args: argparse.Namespace) -> dict[str, float]:
    return phase_durations(to_spec(parse(args.schedule, extensions=_ANNOTATIONS)))


def _accuracy(args: argparse.Namespace) -> float:
    return DEFAULT_ACCURACY if args.virtual_accuracy is None else args.virtual_accuracy


def _run_trials(
    args: argparse.Namespace, schedule, exit_condition, clock: ManualClock, sink: TrialSink
) -> TrialCounts:
    """Run one session of an MTS or GoNoGo schedule and write it to ``sink``."""
    # One step is one event of a trial. The number of trials that a time limit
    # allows is not bounded when the phases can be short, so the cap is the same.
    cap = _DRY_RUN_REINFORCER_EXIT_MAX_STEPS if args.dry_run else _REINFORCER_EXIT_MAX_STEPS
    return run_trials(
        schedule,
        _trial_durations(args),
        subject=TrialSubject(
            accuracy=_accuracy(args), rate_hz=args.virtual_rate_hz, seed=args.seed
        ),
        clock=clock,
        sink=sink,
        name=args.name,
        exit_condition=exit_condition,
        max_trials=args.exit_trials,
        reinforcer_duration=args.reinforcer_duration,
        max_duration=args.max_duration,
        max_steps=args.max_steps if args.max_steps is not None else cap,
    )


def _write_trials(args: argparse.Namespace, schedule, exit_condition, sink: OklSink) -> int:
    """Execute ``run`` for an MTS or GoNoGo schedule."""
    clock = ManualClock()
    _write_virtual_header(
        args, sink, clock(), {"decision": "host", "virtual_accuracy": _accuracy(args)}
    )
    _run_trials(args, schedule, exit_condition, clock, sink)
    return 0


def _write_virtual_header(
    args: argparse.Namespace, sink: OklSink, start: float, metadata: dict
) -> None:
    sink.write_header(
        session_name=args.name,
        subject_id=args.subject,
        clock_type=ManualClock.__name__,
        session_start=start,
        metadata={"dsl": args.schedule, **metadata, **_box_metadata(args), **_origin(args)},
        codebook=TRIAL_CODEBOOK,
    )


def run_respondent(args: argparse.Namespace, session: respondent.RespondentSession) -> int:
    """Execute ``run`` for a respondent procedure: write the planned session."""
    metadata: dict = {"procedure": "respondent"}
    if session.cs:
        metadata["cs"] = ", ".join(session.cs)
    if session.us:
        metadata["us"] = ", ".join(session.us)
        metadata["us_duration_s"] = args.reinforcer_duration
    for key, value in (
        ("iti_s", args.iti),
        ("cs_duration_s", args.cs_duration),
        ("us_onset_s", args.us_onset),
    ):
        if value is not None:
            metadata[key] = value
    with session_log(args.output, background=False) as sink:
        _write_virtual_header(args, sink, 0.0, metadata)
        respondent.write(session, sink)
    return 0


def _build_serial_operanda(schedule, port, reopen: Callable[[], object]) -> list:
    """Build one operandum per schedule component, all read from ``port``.

    The device's ``op`` is the place of the component in the expression,
    from 0. Any other schedule gets the single operandum 0.
    """
    if isinstance(schedule, Concurrent):
        return MultiSerialOperandum(port, len(schedule.components), reopen=reopen).split()
    return [SerialOperandum(port, 0, reopen=reopen)]


def _max_steps(args: argparse.Namespace, n_operanda: int) -> int:
    """Return the step cap for ``drive``.

    Each virtual poll yields one response and each reinforcer delivery
    takes one further step, so a session runs at most two steps per
    response. With ``--exit-time`` the response count is Poisson with mean
    ``rate * operanda * time``; the cap allows ten standard deviations
    above that mean, so the time limit is what ends the session.
    """
    if args.max_steps is not None:
        return args.max_steps
    if args.backend == "serial":
        return _SERIAL_MAX_STEPS
    if args.exit_reinforcers is not None:
        if getattr(args, "dry_run", False):
            return _DRY_RUN_REINFORCER_EXIT_MAX_STEPS
        return _REINFORCER_EXIT_MAX_STEPS
    mean = max(args.virtual_rate_hz, 0.0) * n_operanda * args.exit_time
    return 2 * math.ceil(mean + 10 * math.sqrt(mean) + 100)


def run(args: argparse.Namespace, schedule, exit_condition, port=None, reinforcer_port=None) -> int:
    """Execute the ``run`` subcommand with already-validated inputs.

    ``port`` is the opened serial port with ``--backend serial``, and
    ``reinforcer_port`` the one for the reinforcer commands when it is not
    ``port``. When either fails, the session goes on to its exit condition
    while ``drive`` reopens the port, and the log says what was lost.

    With a port, another thread writes the log, so that the disk holds up
    neither the responses nor the reinforcer commands.
    """
    with session_log(args.output, background=port is not None) as sink:
        return _run(args, schedule, exit_condition, port, reinforcer_port, sink)


def _run(
    args: argparse.Namespace, schedule, exit_condition, port, reinforcer_port, sink: OklSink
) -> int:
    if is_trial_schedule(schedule):
        return _write_trials(args, schedule, exit_condition, sink)
    codebook = None
    ports: dict[str, str] = {}
    if port is None:
        clock: Callable[[], float] = ManualClock()
        operanda = _build_virtual_operanda(schedule, args, clock)
        reinforcers = [RecordingReinforcer(operandum_index=i) for i in range(len(operanda))]
        clock_type = type(clock).__name__
        metadata = {"dsl": args.schedule, "decision": "host"}
    else:
        clock = _serial_clock()
        reopen = functools.partial(_open_port, args)
        operanda = _build_serial_operanda(schedule, port, reopen)
        if reinforcer_port is None:
            ports = {"both": args.port}
            commands_to, reopen_commands = port, reopen
        else:
            ports = {"responses": args.port, "reinforcers": args.reinforcer_port}
            commands_to = reinforcer_port
            reopen_commands = functools.partial(_open_reinforcer_port, args)
        reinforcers = [
            SerialReinforcer(commands_to, i, reopen=reopen_commands) for i in range(len(operanda))
        ]
        clock_type = "perf_counter" if clock is time.perf_counter else "monotonic"
        metadata = {"dsl": args.schedule, "backend": "serial", "decision": "host"}
        if reinforcer_port is not None:
            metadata["reinforcer_port"] = args.reinforcer_port
        codebook = APPARATUS_CODEBOOK
        # Lines the device sent before the session belong to no session.
        reset = getattr(port, "reset_input_buffer", None)
        if callable(reset):
            reset()

    metadata = {**metadata, **_box_metadata(args), **_origin(args)}
    start = clock()
    sink.write_header(
        session_name=args.name,
        subject_id=args.subject,
        clock_type=clock_type,
        session_start=start,
        metadata=metadata,
        codebook=codebook,
    )
    runner = SessionRunner(
        SessionConfig(
            name=args.name,
            schedule=schedule,
            exit_condition=exit_condition,
            metadata=metadata,
        ),
        sink=tee(sink),
        clock=clock,
    )
    connections = ConnectionLog(sink, ports, lambda: runner.session.events)
    runner.start(start_time=start)
    try:
        drive(
            runner,
            operanda=operanda,
            reinforcers=reinforcers,
            clock=clock,
            reinforcer_duration=args.reinforcer_duration,
            max_duration=args.max_duration,
            max_steps=_max_steps(args, len(operanda)),
            poll_interval=args.poll_interval,
            on_response=connections.on_response,
            on_connection=connections.on_connection,
        )
    finally:
        for line in connections.summary(clock(), args.output):
            print(f"operantkit-py: {line}", file=sys.stderr)
    return 0


def _one_virtual_run(args: argparse.Namespace, seed: int) -> RunResult | None:
    """Run one virtual session in memory; ``None`` if it hit the step cap.

    The schedule is built afresh (it keeps state) and the subject gets
    ``seed``; everything else is the path of ``run`` with the virtual
    backend, with the events kept in memory instead of an OKL log.
    """
    schedule = _build_schedule(args.schedule)
    clock = ManualClock()
    seeded = argparse.Namespace(**{**vars(args), "seed": seed})
    if is_trial_schedule(schedule):
        return _one_trial_run(seeded, schedule, clock)
    operanda = _build_virtual_operanda(schedule, seeded, clock)
    sink = InMemorySink()
    runner = SessionRunner(
        SessionConfig(name=args.name, schedule=schedule, exit_condition=_build_exit(args)),
        sink=sink,
        clock=clock,
    )
    start = clock()
    runner.start(start_time=start)
    try:
        drive(
            runner,
            operanda=operanda,
            reinforcers=[RecordingReinforcer(operandum_index=i) for i in range(len(operanda))],
            clock=clock,
            reinforcer_duration=args.reinforcer_duration,
            max_duration=args.max_duration,
            max_steps=_max_steps(args, len(operanda)),
            poll_interval=args.poll_interval,
        )
    except RuntimeError as exc:
        if "did not finish" not in str(exc):
            raise
        return None
    times = [e.timestamp for e in sink.events if isinstance(e, ReinforcerStartEvent)]
    return result_from_reinforcer_times(clock() - start, times)


def _one_trial_run(args: argparse.Namespace, schedule, clock: ManualClock) -> RunResult | None:
    """The part of :func:`_one_virtual_run` for an MTS or GoNoGo schedule."""
    sink = MemoryTrialSink()
    try:
        counts = _run_trials(args, schedule, _build_exit(args), clock, sink)
    except RuntimeError as exc:
        if "did not finish" not in str(exc):
            raise
        return None
    times = [e.timestamp for e in sink.events if isinstance(e, ReinforcerStartEvent)]
    result = result_from_reinforcer_times(clock(), times)
    return dataclasses.replace(result, trials=counts.trials, correct_trials=counts.correct)


def dry_run(args: argparse.Namespace) -> DryRunSummary:
    """Run ``args.dry_run_reps`` virtual sessions and summarize them."""
    return simulate(
        lambda seed: _one_virtual_run(args, seed),
        reps=args.dry_run_reps,
        first_seed=args.seed,
        rate_hz=args.virtual_rate_hz,
        accuracy=_accuracy(args) if is_trial_schedule(_build_schedule(args.schedule)) else None,
    )


def _dry_run_respondent(args: argparse.Namespace, spec: dict) -> str:
    """Return the dry-run table of a respondent procedure."""
    seeds = range(args.seed, args.seed + args.dry_run_reps)
    sessions = [respondent.plan(spec, args, seed) for seed in seeds]
    return format_respondent_summary(
        durations=[s.duration for s in sessions],
        trials=[len(s.trials) for s in sessions],
        us_presentations=[s.us_presentations for s in sessions],
        first_seed=args.seed,
    )


def _respondent_spec(args: argparse.Namespace) -> dict | None:
    return respondent.respondent_spec(parse(args.schedule, extensions=_ANNOTATIONS))


def _check_dry_run(args: argparse.Namespace) -> None:
    if args.backend != "virtual":
        raise ValueError("--dry-run runs the virtual subject only; drop --backend serial")
    if args.dry_run_reps < 1:
        raise ValueError("--dry-run-reps must be >= 1")


def _check_run(args: argparse.Namespace) -> tuple:
    """Return the schedule and the exit condition of ``run``, or raise.

    Covers everything that can be known without opening a port. A respondent
    procedure gives its planned session and no exit condition.
    """
    args.schedule_seed = None
    spec = _respondent_spec(args)
    if spec is not None:
        respondent.check_options(args)
        if args.dry_run:
            _check_dry_run(args)
        return respondent.plan(spec, args, args.seed), None
    respondent.refuse_options(args)
    args.schedule_seed = _draw_schedule_seed(args.schedule)
    schedule = _build_schedule(args.schedule, args.schedule_seed)
    exit_condition = _build_exit(args)
    _check_values(args)
    if args.dry_run:
        _check_dry_run(args)
    _check_trial_options(args, schedule)
    _check_backend(args)
    return schedule, exit_condition


_INPUT_ERRORS = (DslError, ScheduleConfigError, ValueError, OSError)


def _why_refused(argv: Sequence[str]) -> str | None:
    """Return why ``operantkit-py`` would refuse ``argv`` (``run ...``), or ``None``."""
    parser = TableRunParser(prog="operantkit-py run", add_help=False, allow_abbrev=False)
    add_run_arguments(parser)
    try:
        _check_run(parser.parse_args(list(argv[1:])))
    except _INPUT_ERRORS as exc:
        return str(exc)
    return None


def _told_to_start() -> bool:
    """Tell ``run-boxes`` that this session is ready and wait for its word.

    The end of the input means that ``run-boxes`` gave up or is gone.
    """
    print(boxes.READY, flush=True)
    return sys.stdin.readline().strip() == boxes.START


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point used by the ``operantkit-py`` console script.

    Called without ``argv`` (the command line), an unhandled exception
    writes a diagnostic bundle; called with ``argv`` (from Python), it only
    propagates and ``sys.excepthook`` stays as it is.
    """
    if argv is None:
        crash.install()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run-boxes":
        return boxes.run_boxes(args.table, _why_refused)
    if args.command == "run":
        # Only invalid user input is reported as a one-line error; failures
        # inside the session run propagate.
        try:
            schedule, exit_condition = _check_run(args)
            port, reinforcer_port = _open_ports(args) if args.backend == "serial" else (None, None)
        except _INPUT_ERRORS as exc:
            print(f"{parser.prog}: error: {exc}", file=sys.stderr)
            return EXIT_USAGE
        if isinstance(schedule, respondent.RespondentSession):
            if args.dry_run:
                print(_dry_run_respondent(args, _respondent_spec(args)))
                return 0
            return run_respondent(args, schedule)
        if args.dry_run:  # the virtual backend only, so no port is open
            summary = dry_run(args)
            print(format_summary(summary))
            return 2 if summary.finished == 0 else 0
        crash.expect_outputs(args.output)
        status: int | None = None
        try:
            if args.wait_for_start and not _told_to_start():
                status = EXIT_USAGE
            elif args.decision == "device":
                try:
                    status = run_device(args, port)
                except DeviceUnsupportedError as exc:  # the device refused ``load``
                    print(f"{parser.prog}: error: {exc}", file=sys.stderr)
                    status = EXIT_USAGE
            else:
                status = run(args, schedule, exit_condition, port, reinforcer_port)
        except LogIncompleteError as exc:
            print(exc, file=sys.stderr)
            status = EXIT_FAILURE
        finally:
            # ``drive`` closes the ports when it returns; this covers a failure
            # before the loop starts (closing pyserial twice is harmless).
            _close_ports(
                (port, reinforcer_port),
                # The session is over, or its own failure is what to report.
                ignore_errors=status is not None,
            )
        return status
    parser.error(f"unknown command: {args.command!r}")
    return EXIT_USAGE  # unreachable; argparse exits in error()


if __name__ == "__main__":
    raise SystemExit(main())

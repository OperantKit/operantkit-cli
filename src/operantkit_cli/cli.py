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

    operant run --schedule "FR3" --output fr3.okl \\
        --exit-reinforcers 5 --virtual-rate-hz 5.0

Run CRF against a device on a serial port until 20 reinforcers::

    operant run --backend serial --port /dev/cu.usbmodem1 \\
        --schedule "CRF" --output crf.okl --exit-reinforcers 20

``--reinforcer-port`` sends the reinforcer commands to another device, which
other sessions may be sending to at the same time.

Run one session per box from a table of boxes and subjects::

    operant run-boxes boxes.toml
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import functools
import math
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from contingency.bridge import from_dsl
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
from experiment_core import (
    InMemorySink,
    ReinforcementCountExit,
    ReinforcerEndEvent,
    ReinforcerStartEvent,
    ResponseEvent,
    TimeLimitExit,
)
from experiment_io import DeviceDisconnected, drive
from experiment_io.device import (
    DEVICE_CLOCK_TYPE,
    DeviceEvent,
    DeviceUnsupportedError,
    device_schedule_from_spec,
    drive_device,
)
from experiment_io.hw.backends.serial import SerialOperandum, SerialReinforcer
from experiment_io.hw.backends.virtual import (
    ManualClock,
    MultiVirtualOperandum,
    MultiVirtualSubject,
    RecordingReinforcer,
    VirtualOperandum,
    VirtualSubject,
)
from session_recorder import APPARATUS_CODEBOOK, OklSink
from session_runner import SessionConfig, SessionRunner, tee

from . import boxes, crash
from .connection_log import ConnectionLog, cause
from .dry_run import (
    DRY_RUN_REINFORCER_EXIT_MAX_STEPS as _DRY_RUN_REINFORCER_EXIT_MAX_STEPS,
)
from .dry_run import (
    DryRunSummary,
    RunResult,
    format_summary,
    result_from_reinforcer_times,
    simulate,
)
from .options import REINFORCER_EXIT_MAX_STEPS as _REINFORCER_EXIT_MAX_STEPS
from .options import TableRunParser, add_run_arguments, build_parser
from .reinforcer_port import DEFAULT_BAUD, ReinforcerPort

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

# Exit statuses of ``operant run`` (0 = finished).
EXIT_FAILED = 1  # also that of an unhandled error
EXIT_USAGE = 2


_ANNOTATIONS = ExtensionRegistry.build(
    ApparatusExtension(),
    MeasurementExtension(),
    StimulusExtension(),
    SubjectsExtension(),
    TemporalExtension(),
)


def _build_schedule(source: str):
    """Parse a DSL string and bridge it to a runtime schedule.

    Program-level annotations are accepted. ``@algorithm(seed=S)`` seeds
    the VI / VR / VT schedules so the session is reproducible.
    """
    ast = parse(source, extensions=_ANNOTATIONS)
    return from_dsl(ast)


def _build_exit(args: argparse.Namespace):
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


def _check_backend(args: argparse.Namespace, schedule) -> None:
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
        return
    if isinstance(schedule, Concurrent):
        # One port carries every operandum, and each SerialOperandum drops
        # the lines of the other operanda, so components would lose responses.
        raise ValueError(
            "--backend serial does not support concurrent schedules yet; "
            "use a single-operandum schedule"
        )


def _device_schedule(args: argparse.Namespace) -> dict:
    """Return the ``load`` schedule for ``--decision device``, or refuse it."""
    if args.exit_reinforcers is None:
        raise ValueError(
            "--decision device requires --exit-reinforcers (the device stops "
            "itself after that many reinforcers); or run it with --decision host"
        )
    spec = to_spec(parse(args.schedule, extensions=_ANNOTATIONS))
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
    line carries the device's ``ts``. When the port fails, the log ends with
    ``apparatus_disconnected`` at the last device time that arrived.
    """
    schedule = _device_schedule(args)
    clock = _serial_clock()
    sink: list[OklSink] = []
    last_device_time = 0.0  # set by on_start, with the sink

    def on_start(session_start: float, firmware: str | None) -> None:
        nonlocal last_device_time
        last_device_time = session_start
        okl = OklSink(args.output)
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
            },
            codebook=APPARATUS_CODEBOOK,
        )
        sink.append(okl)

    def on_event(event: DeviceEvent) -> None:
        nonlocal last_device_time
        if not sink:
            return
        last_device_time = event.ts
        kinds = {
            "response": ResponseEvent,
            "reinforcer_start": ReinforcerStartEvent,
            "reinforcer_end": ReinforcerEndEvent,
        }
        sink[0].emit(kinds[event.kind](id=event.index, timestamp=event.ts, operandum=event.op))

    try:
        drive_device(
            lambda: port,
            schedule,
            reinforcers=args.exit_reinforcers,
            reinforcer_duration=args.reinforcer_duration,
            clock=clock,
            on_start=on_start,
            on_event=on_event,
            max_duration=args.max_duration if args.max_duration is not None else math.inf,
            label=args.schedule,
        )
    except DeviceDisconnected as exc:
        if not sink:  # lost while loading or starting
            _report_disconnect(exc, None)
            print(
                "operant: if the device received the start command, "
                "it may still be running the schedule on its own",
                file=sys.stderr,
            )
            return EXIT_USAGE
        sink[0].write_apparatus_disconnected(
            timestamp=last_device_time,
            operation=exc.operation,
            host_time=clock(),
            device_time=last_device_time,
            cause=cause(exc),
            connection="both",
        )
        _report_disconnect(exc, args.output)
        print(
            "operant: the device may still be running the schedule on its own; "
            "what it did after the disconnect is not in the log",
            file=sys.stderr,
        )
        return EXIT_FAILED
    return 0


def _report_disconnect(exc: DeviceDisconnected, log: Path | None) -> None:
    """Say on stderr that the device was lost and how far the log goes."""
    print(f"operant: error: {exc}", file=sys.stderr)
    if log is None:
        print("operant: no log was written", file=sys.stderr)
    else:
        print(f"operant: the log is valid up to the disconnect: {log}", file=sys.stderr)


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
    return time.monotonic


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


def run(
    args: argparse.Namespace, schedule, exit_condition, port=None, reinforcer_port=None
) -> int:
    """Execute the ``run`` subcommand with already-validated inputs.

    ``port`` is the opened serial port with ``--backend serial``, and
    ``reinforcer_port`` the one for the reinforcer commands when it is not
    ``port``. When either fails, the session goes on to its exit condition
    while ``drive`` reopens the port, and the log says what was lost.
    """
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
        operanda = [SerialOperandum(port, 0, reopen=reopen)]
        if reinforcer_port is None:
            ports = {"both": args.port}
            reinforcers = [SerialReinforcer(port, 0, reopen=reopen)]
        else:
            ports = {"responses": args.port, "reinforcers": args.reinforcer_port}
            reopen_reinforcer = functools.partial(_open_reinforcer_port, args)
            reinforcers = [SerialReinforcer(reinforcer_port, 0, reopen=reopen_reinforcer)]
        clock_type = "monotonic"
        metadata = {"dsl": args.schedule, "backend": "serial", "decision": "host"}
        if reinforcer_port is not None:
            metadata["reinforcer_port"] = args.reinforcer_port
        codebook = APPARATUS_CODEBOOK
        # Lines the device sent before the session belong to no session.
        reset = getattr(port, "reset_input_buffer", None)
        if callable(reset):
            reset()

    metadata = {**metadata, **_box_metadata(args)}
    start = clock()
    sink = OklSink(args.output)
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
            print(f"operant: {line}", file=sys.stderr)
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


def dry_run(args: argparse.Namespace) -> DryRunSummary:
    """Run ``args.dry_run_reps`` virtual sessions and summarize them."""
    return simulate(
        lambda seed: _one_virtual_run(args, seed),
        reps=args.dry_run_reps,
        first_seed=args.seed,
        rate_hz=args.virtual_rate_hz,
    )


def _check_dry_run(args: argparse.Namespace) -> None:
    if args.backend != "virtual":
        raise ValueError("--dry-run runs the virtual subject only; drop --backend serial")
    if args.dry_run_reps < 1:
        raise ValueError("--dry-run-reps must be >= 1")


def _check_run(args: argparse.Namespace) -> tuple:
    """Return the schedule and the exit condition of ``run``, or raise.

    Covers everything that can be known without opening a port.
    """
    schedule = _build_schedule(args.schedule)
    exit_condition = _build_exit(args)
    _check_values(args)
    if args.dry_run:
        _check_dry_run(args)
    _check_backend(args, schedule)
    return schedule, exit_condition


_INPUT_ERRORS = (DslError, ScheduleConfigError, ValueError, OSError)


def _why_refused(argv: Sequence[str]) -> str | None:
    """Return why ``operant`` would refuse ``argv`` (``run ...``), or ``None``."""
    parser = TableRunParser(prog="operant run", add_help=False, allow_abbrev=False)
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
    """Entry point used by the ``operant`` console script.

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
            port, reinforcer_port = (
                _open_ports(args) if args.backend == "serial" else (None, None)
            )
        except _INPUT_ERRORS as exc:
            print(f"{parser.prog}: error: {exc}", file=sys.stderr)
            return EXIT_USAGE
        if args.dry_run:  # the virtual backend only, so no port is open
            summary = dry_run(args)
            print(format_summary(summary))
            return 2 if summary.finished == 0 else 0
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
        finally:
            # ``drive`` closes the ports when it returns; this covers a failure
            # before the loop starts (closing pyserial twice is harmless).
            _close_ports(
                (port, reinforcer_port),
                # ``drive`` has reported it, or another failure was.
                ignore_errors=status is not None and (status != 0 or args.decision != "device"),
            )
        return status
    parser.error(f"unknown command: {args.command!r}")
    return EXIT_USAGE  # unreachable; argparse exits in error()


if __name__ == "__main__":
    raise SystemExit(main())

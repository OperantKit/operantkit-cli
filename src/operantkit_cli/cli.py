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
"""

from __future__ import annotations

import argparse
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
    DECISIONS,
    DEVICE_CLOCK_TYPE,
    DeviceEvent,
    DeviceUnsupportedError,
    device_schedule_from_spec,
    drive_device,
)
from experiment_io.hw import ResponseSample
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

from . import crash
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
from .reinforcer_port import ReinforcerPort

# Step cap used with --exit-reinforcers when --max-steps is not given. The
# number of responses needed per reinforcer depends on the schedule, so no
# bound follows from the exit condition; this stops a schedule that never
# delivers a reinforcer (for example EXT) from running forever.
_REINFORCER_EXIT_MAX_STEPS = 1_000_000

# Step cap for the serial backend when --max-steps is not given. ``drive``
# counts every idle poll as a step, so on a real clock the step count grows
# with elapsed time (about 1,000 per second at the default poll interval)
# and says nothing about the session's length. The session is bounded by its
# exit condition and by --max-duration instead.
_SERIAL_MAX_STEPS = 2**62

DEFAULT_BAUD = 115200

# Exit statuses of ``operant run`` (0 = finished, 1 = unhandled error).
EXIT_USAGE = 2
EXIT_DISCONNECTED = 3


class _RunParser(argparse.ArgumentParser):
    """Parser of ``run``: ``--output`` is required unless ``--dry-run``."""

    def parse_known_args(self, args=None, namespace=None):  # type: ignore[override]
        parsed, rest = super().parse_known_args(args, namespace)
        if getattr(parsed, "output", None) is None and not getattr(parsed, "dry_run", False):
            self.error("the following arguments are required: --output")
        return parsed, rest


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level argparse parser."""
    parser = argparse.ArgumentParser(
        prog="operant",
        description=(
            "Run an OperantKit session declaratively, driven by a "
            "contingency-dsl schedule expression, against a virtual subject "
            "or a device on a serial port."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_RunParser)

    run = sub.add_parser(
        "run",
        help="Run a session and write an OKL v1 log.",
    )
    run.add_argument(
        "--schedule",
        required=True,
        metavar="DSL",
        help='contingency-dsl source, e.g. "FR3" or "Conc(VI30s, VI60s)".',
    )
    run.add_argument(
        "--output",
        default=None,
        type=Path,
        metavar="PATH",
        help="OKL v1 output path (.txt; parents created on demand). "
        "Required unless --dry-run, which writes nothing.",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not run the session: run it N times (--dry-run-reps) against the "
        "virtual subject and print the expected session length, reinforcers, "
        "and inter-reinforcer interval. Touches no device and writes no file.",
    )
    run.add_argument(
        "--dry-run-reps",
        type=int,
        default=20,
        metavar="N",
        help="Repetitions of --dry-run (default 20), with subject seeds "
        "--seed, --seed + 1, ...",
    )
    run.add_argument(
        "--name",
        default="session",
        help="Session name written to the session_meta record.",
    )

    exit_group = run.add_mutually_exclusive_group(required=True)
    exit_group.add_argument(
        "--exit-reinforcers",
        type=int,
        metavar="N",
        help="Stop after N reinforcers have been delivered.",
    )
    exit_group.add_argument(
        "--exit-time",
        type=float,
        metavar="SECONDS",
        help="Stop after SECONDS of session time have elapsed.",
    )

    run.add_argument(
        "--backend",
        choices=("virtual", "serial"),
        default="virtual",
        help="Where responses come from: the virtual subject (default) or a "
        "device on a serial port (--port).",
    )
    run.add_argument(
        "--port",
        default=None,
        metavar="DEVICE",
        help="Serial port of the device, e.g. /dev/cu.usbmodem1 or COM3, or a "
        "pyserial URL such as socket://HOST:PORT (--backend serial only).",
    )
    run.add_argument(
        "--baud",
        type=int,
        default=None,
        help=f"Baud rate of the serial port (--backend serial only; default {DEFAULT_BAUD}).",
    )
    run.add_argument(
        "--reinforcer-port",
        default=None,
        metavar="DEVICE",
        help="Send the reinforcer commands to this port or pyserial URL instead of "
        "--port. It is only written to, so several sessions can share one feeder "
        "(--backend serial with --decision host only).",
    )
    run.add_argument(
        "--reinforcer-baud",
        type=int,
        default=None,
        help="Baud rate of --reinforcer-port (default: that of --port).",
    )
    run.add_argument(
        "--virtual-rate-hz",
        type=float,
        default=1.0,
        help="Poisson response rate of the virtual subject (Hz).",
    )
    run.add_argument(
        "--seed",
        type=int,
        default=0,
        help="RNG seed for the virtual subject only. Seed VI/VR/VT schedule values "
        "with the DSL annotation @algorithm(seed=...).",
    )
    run.add_argument(
        "--reinforcer-duration",
        type=float,
        default=0.5,
        help="Seconds the reinforcer is held active per delivery.",
    )
    run.add_argument(
        "--poll-interval",
        type=float,
        default=0.001,
        help="Wait per idle iteration (seconds): a virtual-clock advance, or a "
        "sleep with --backend serial.",
    )
    run.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="Cap on session-loop steps (one per response, reinforcer delivery, or idle poll). "
        "Default (virtual): derived from --exit-time, or "
        f"{_REINFORCER_EXIT_MAX_STEPS:,} with --exit-reinforcers. "
        "Default (serial): no cap; the exit condition and --max-duration end "
        "the session.",
    )
    run.add_argument(
        "--decision",
        choices=DECISIONS,
        default=None,
        help="Where the contingency is decided (serial only). host (default): "
        "this process; device: the device on --port, which needs a schedule "
        "it can decide and --exit-reinforcers.",
    )
    run.add_argument(
        "--max-duration",
        type=float,
        default=None,
        help="Optional wall-time ceiling (seconds).",
    )

    return parser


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
    if args.exit_time <= 0:
        raise ValueError("--exit-time must be > 0")
    return TimeLimitExit(limit=args.exit_time)


def _check_backend(args: argparse.Namespace, schedule) -> None:
    """Reject backend options that do not fit together or with the schedule."""
    if args.backend == "virtual":
        for flag, value in (
            ("--port", args.port),
            ("--baud", args.baud),
            ("--reinforcer-port", args.reinforcer_port),
            ("--reinforcer-baud", args.reinforcer_baud),
            ("--decision", args.decision),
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
            metadata={
                "dsl": args.schedule,
                "backend": "serial",
                "decision": "device",
                "device_firmware": str(firmware),
                "reinforcer_duration_s": args.reinforcer_duration,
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
            return EXIT_DISCONNECTED
        sink[0].write_apparatus_disconnected(
            timestamp=last_device_time,
            operation=exc.operation,
            host_time=clock(),
            device_time=last_device_time,
            cause=_cause(exc),
        )
        _report_disconnect(exc, args.output)
        print(
            "operant: the device may still be running the schedule on its own; "
            "what it did after the disconnect is not in the log",
            file=sys.stderr,
        )
        return EXIT_DISCONNECTED
    return 0


def _cause(exc: DeviceDisconnected) -> str:
    """Return the text of the error the port raised."""
    return str(exc if exc.__cause__ is None else exc.__cause__)


def _report_disconnect(exc: DeviceDisconnected, log: Path | None) -> None:
    """Say on stderr that the device was lost and how far the log goes."""
    print(f"operant: error: {exc}", file=sys.stderr)
    if log is None:
        print("operant: no log was written", file=sys.stderr)
    else:
        print(f"operant: the log is valid up to the disconnect: {log}", file=sys.stderr)


def _open_serial(port: str, baud: int):
    """Open ``port``, a device name or a pyserial URL, for non-blocking reads."""
    try:
        import serial
    except ImportError as exc:
        raise ValueError(
            "--backend serial requires pyserial; install it with "
            '`pip install pyserial` (or `pip install "operantkit-cli[serial]"`)'
        ) from exc
    return serial.serial_for_url(port, baud, timeout=0)


def _open_ports(args: argparse.Namespace) -> tuple:
    """Open ``--port`` and, if it is another one, ``--reinforcer-port``.

    Returns ``(port, reinforcer_port)``; the second is ``None`` when the
    reinforcer commands go to ``--port``.
    """
    baud = args.baud or DEFAULT_BAUD
    port = _open_serial(args.port, baud)
    if args.reinforcer_port in (None, args.port):
        return port, None
    try:
        opened = _open_serial(args.reinforcer_port, args.reinforcer_baud or baud)
    except BaseException:
        port.close()
        raise
    return port, ReinforcerPort(opened, args.reinforcer_port)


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
    ``port``. When either fails, the log ends with ``apparatus_disconnected``.
    """
    codebook = None
    if port is None:
        clock: Callable[[], float] = ManualClock()
        operanda = _build_virtual_operanda(schedule, args, clock)
        reinforcers = [RecordingReinforcer(operandum_index=i) for i in range(len(operanda))]
        clock_type = type(clock).__name__
        metadata = {"dsl": args.schedule, "decision": "host"}
    else:
        clock = _serial_clock()
        operanda = [SerialOperandum(port, 0)]
        reinforcers = [SerialReinforcer(port if reinforcer_port is None else reinforcer_port, 0)]
        clock_type = "monotonic"
        metadata = {"dsl": args.schedule, "backend": "serial", "decision": "host"}
        if reinforcer_port is not None:
            metadata["reinforcer_port"] = args.reinforcer_port
        codebook = APPARATUS_CODEBOOK
        # Lines the device sent before the session belong to no session.
        reset = getattr(port, "reset_input_buffer", None)
        if callable(reset):
            reset()

    start = clock()
    sink = OklSink(args.output)
    sink.write_header(
        session_name=args.name,
        clock_type=clock_type,
        session_start=start,
        metadata=metadata,
        codebook=codebook,
    )
    last_device_time: float | None = None

    def on_response(sample: ResponseSample, _now: float) -> None:
        nonlocal last_device_time
        last_device_time = sample.timestamp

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
            on_response=on_response,
        )
    except DeviceDisconnected as exc:
        now = clock()
        sink.write_apparatus_disconnected(
            timestamp=now,
            operation=exc.operation,
            host_time=now,
            device_time=last_device_time,
            cause=_cause(exc),
        )
        _report_disconnect(exc, args.output)
        if reinforcer_port is not None and exc.operation == "write":
            print(f"operant: reinforcer port: {args.reinforcer_port}", file=sys.stderr)
        return EXIT_DISCONNECTED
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
    if args.command == "run":
        # Only invalid user input is reported as a one-line error; failures
        # inside the session run propagate.
        try:
            schedule = _build_schedule(args.schedule)
            exit_condition = _build_exit(args)
            if args.dry_run:
                _check_dry_run(args)
            _check_backend(args, schedule)
            port, reinforcer_port = (
                _open_ports(args) if args.backend == "serial" else (None, None)
            )
        except (DslError, ScheduleConfigError, ValueError, OSError) as exc:
            print(f"{parser.prog}: error: {exc}", file=sys.stderr)
            return EXIT_USAGE
        if args.dry_run:  # the virtual backend only, so no port is open
            summary = dry_run(args)
            print(format_summary(summary))
            return 2 if summary.finished == 0 else 0
        status: int | None = None
        try:
            if args.decision == "device":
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
                ignore_errors=status == EXIT_DISCONNECTED,  # already reported
            )
        return status
    parser.error(f"unknown command: {args.command!r}")
    return EXIT_USAGE  # unreachable; argparse exits in error()


if __name__ == "__main__":
    raise SystemExit(main())

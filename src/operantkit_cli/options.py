"""The command line of ``operant``: its subcommands and their options."""

from __future__ import annotations

import argparse
from pathlib import Path

from experiment_io.device import DECISIONS

from .reinforcer_port import DEFAULT_BAUD

# Step cap used with --exit-reinforcers when --max-steps is not given. The
# number of responses needed per reinforcer depends on the schedule, so no
# bound follows from the exit condition; this stops a schedule that never
# delivers a reinforcer (for example EXT) from running forever.
REINFORCER_EXIT_MAX_STEPS = 1_000_000


class _RunParser(argparse.ArgumentParser):
    """Parser of ``run``: ``--output`` is required unless ``--dry-run``."""

    def parse_known_args(self, args=None, namespace=None):  # type: ignore[override]
        parsed, rest = super().parse_known_args(args, namespace)
        if getattr(parsed, "output", "") is None and not getattr(parsed, "dry_run", False):
            self.error("the following arguments are required: --output")
        return parsed, rest


class TableRunParser(_RunParser):
    """Parser of ``run`` that raises on a wrong option instead of exiting."""

    def error(self, message: str):  # type: ignore[override]
        raise ValueError(message)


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
    add_run_arguments(sub.add_parser("run", help="Run a session and write an OKL v1 log."))

    run_boxes = sub.add_parser(
        "run-boxes",
        help="Run one session per box, all at once, from a table of boxes and subjects.",
    )
    run_boxes.add_argument(
        "table",
        type=Path,
        metavar="TABLE",
        help="TOML file with one [[box]] per box (see the README).",
    )
    return parser


def add_run_arguments(run: argparse.ArgumentParser) -> None:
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
    run.add_argument(
        "--subject",
        default=None,
        metavar="ID",
        help="Subject written in the header (subject_id).",
    )
    run.add_argument(
        "--box",
        default=None,
        metavar="NAME",
        help="Name of the operant box, written in the header's metadata (box).",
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
        "--share-port",
        action="store_true",
        help="Run even if another program is reading --port; each then gets only "
        "part of the responses. The log says shared_port (--backend serial only).",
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
        f"{REINFORCER_EXIT_MAX_STEPS:,} with --exit-reinforcers. "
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
    # Used by ``run-boxes``: open the ports, print "ready", and start on "start".
    run.add_argument("--wait-for-start", action="store_true", help=argparse.SUPPRESS)

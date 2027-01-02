"""``operantkit-py run-boxes``: one ``operantkit-py run`` process per operant box.

The table is a TOML file with one ``[[box]]`` per box. Every session is its
own process, so a box that fails or is killed does not stop the others, and
the boxes go on if this command itself is killed. A box whose port fails goes
on as well; that it did, and when the port is back, is read from its log.

A box is started in two steps. Its process checks its options, opens its
ports and prints ``ready``; when every box is ready, each is told ``start``.
If one is not, the others are never told and end without writing a log.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, TextIO

from .port_watch import PortWatch
from .reinforcer_port import DEFAULT_BAUD
from .session_log import FAILING, RECOVERED

READY = "ready"
START = "start"

_POLL_S = 0.1
_POSIX = os.name == "posix"

# Keys of a box and the options of ``operantkit-py run`` they become.
_FLAGS = {
    "name": "--box",
    "subject": "--subject",
    "schedule": "--schedule",
    "output": "--output",
    "session_name": "--name",
    "backend": "--backend",
    "port": "--port",
    "baud": "--baud",
    "share_port": "--share-port",
    "reinforcer_port": "--reinforcer-port",
    "reinforcer_baud": "--reinforcer-baud",
    "decision": "--decision",
    "exit_reinforcers": "--exit-reinforcers",
    "exit_time": "--exit-time",
    "reinforcer_duration": "--reinforcer-duration",
    "max_duration": "--max-duration",
    "max_steps": "--max-steps",
    "poll_interval": "--poll-interval",
    "virtual_rate_hz": "--virtual-rate-hz",
    "seed": "--seed",
}
_KEYS = frozenset(_FLAGS) | {"schedule_file"}
_REQUIRED = ("name", "subject", "output")
# A box that gives one of these replaces the default for the other.
_ALTERNATIVES = (("schedule", "schedule_file"), ("exit_time", "exit_reinforcers"))

# Exit statuses, those of ``operantkit-py run`` where they mean the same.
_FINISHED, _FAILED, _REFUSED, _INTERRUPTED = 0, 1, 2, 130

_READ_AT_ONCE = 1 << 20  # bytes; a line longer than this is not one of ours


@dataclass(frozen=True)
class Box:
    """One row of the table, with the defaults filled in."""

    label: str  # how messages call it
    options: dict[str, Any]
    problems: tuple[str, ...] = ()

    @property
    def argv(self) -> list[str]:
        """Return the ``run`` command line of this box."""
        argv = ["run"]
        for key, value in self.options.items():
            if key == "share_port":
                argv += [_FLAGS[key]] if value else []
            else:
                argv.append(f"{_FLAGS[key]}={value}")
        return argv


@dataclass
class _Session:
    """A box and its process; ``stderr`` is a file, so it outlives this command."""

    box: Box
    process: subprocess.Popen
    stderr: IO[bytes] = field(repr=False)
    ports: PortWatch = field(repr=False)

    said: int = field(default=0, repr=False)  # bytes of ``stderr`` that were looked at

    def log_changes(self) -> list[tuple[str, str]]:
        """Return what the session has said about its log since the last call.

        Not on Windows, where reading the file would move the place at which
        the session writes to it.
        """
        if not hasattr(os, "pread"):
            return []
        new = os.pread(self.stderr.fileno(), _READ_AT_ONCE, self.said)
        whole = new[: new.rfind(b"\n") + 1]
        self.said += len(whole)
        found = []
        for line in whole.decode("utf-8", errors="replace").splitlines():
            if line.startswith(FAILING):
                found.append(("log-failing", line.removeprefix(FAILING)))
            elif line.startswith(RECOVERED):
                found.append(("log-recovered", f"log {self.box.options['output']}"))
        return found

    def messages(self) -> list[str]:
        self.stderr.seek(0)
        text = self.stderr.read().decode("utf-8", errors="replace")
        return [line for line in text.splitlines() if line.strip()]


# --- the table ---------------------------------------------------------------


def load_table(path: Path) -> list[Box]:
    """Read the table. Raises ``ValueError`` or ``OSError`` if it is not one.

    What is wrong with a single box is kept in ``Box.problems``. Relative
    paths are taken from the directory of the table.
    """
    try:
        with path.open("rb") as file:
            table = tomllib.load(file)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    unknown = sorted(set(table) - {"defaults", "box"})
    if unknown:
        raise ValueError(f"{path}: unknown key: {', '.join(unknown)}")
    defaults, rows = table.get("defaults", {}), table.get("box")
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"{path}: there is no [[box]] in the table")
    if not isinstance(defaults, dict):
        raise ValueError(f"{path}: [defaults] must be a table")
    problems = _wrong_keys(defaults)
    problems += [f"{key} belongs in each [[box]]" for key in _REQUIRED if key in defaults]
    if problems:
        raise ValueError(f"{path}: [defaults]: {'; '.join(problems)}")
    return [_box(i, row, defaults, path.parent) for i, row in enumerate(rows, 1)]


def _wrong_keys(row: dict[str, Any]) -> list[str]:
    problems = [f"unknown key: {key}" for key in row if key not in _KEYS]
    for key, value in row.items():
        if key == "share_port":
            if not isinstance(value, bool):
                problems.append("share_port must be true or false")
        elif isinstance(value, bool) or not isinstance(value, (str, int, float)):
            problems.append(f"{key} must be text or a number")
        elif key != "schedule" and any(ord(c) < 32 for c in str(value)):
            problems.append(f"{key} must not contain tabs, line breaks or control characters")
    return problems


def _box(number: int, row: dict[str, Any], defaults: dict[str, Any], base: Path) -> Box:
    name = row.get("name")
    label = f'box "{name}"' if isinstance(name, str) and name else f"box number {number}"
    problems = _wrong_keys(row)
    problems += [f"{key} is missing" for key in _REQUIRED if row.get(key) in (None, "")]
    if problems:
        return Box(label, {}, tuple(problems))

    replaced = {
        other
        for pair in _ALTERNATIVES
        for key, other in (pair, pair[::-1])
        if key in row and other not in row
    }
    options = {**{k: v for k, v in defaults.items() if k not in replaced}, **row}
    if "port" in options and "backend" not in options:
        options["backend"] = "serial"
    options["output"] = str(base / str(options["output"]))
    if "schedule_file" in options:
        if "schedule" in options:
            return Box(label, {}, ("give schedule or schedule_file, not both",))
        file = base / str(options.pop("schedule_file"))
        try:
            options["schedule"] = file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            return Box(label, {}, (f"schedule_file {file}: {exc}",))
    return Box(label, options)


# --- checks before any process starts ----------------------------------------


def find_problems(
    boxes: Sequence[Box], why_refused: Callable[[Sequence[str]], str | None]
) -> list[tuple[Box, str]]:
    """Return everything that is wrong with the boxes, in the table's order.

    ``why_refused`` says why ``operantkit-py`` would refuse a command line.
    """
    found: list[tuple[Box, str]] = []
    names: set[str] = set()
    outputs: dict[str, Box] = {}
    readers = _readers(boxes)
    for box in boxes:
        found += [(box, problem) for problem in box.problems]
        if box.problems:
            continue
        refused = why_refused(box.argv)
        if refused is not None:
            found.append((box, refused))

        name = str(box.options["name"])
        if name in names:
            found.append((box, "the name is used twice"))
        names.add(name)

        output = _file_key(box.options["output"])
        if output in outputs:
            found.append((box, f"the output is also that of {outputs[output].label}"))
        else:
            unusable = _why_no_log(Path(box.options["output"]))
            if unusable is not None:
                found.append((box, unusable))
        outputs.setdefault(output, box)
        others = [b.label for b in readers.get(_port_key(box), []) if b is not box]
        if others and not box.options.get("share_port"):
            found.append(
                (
                    box,
                    f"the responses of port {box.options['port']} are also read by "
                    f"{', '.join(others)}; each would get only part of them. To run it "
                    "anyway, set share_port = true in every box on that port (the logs "
                    "will say so)",
                )
            )
    found += _nested_outputs(outputs)
    found += _different_bauds(boxes)
    order = {id(box): i for i, box in enumerate(boxes)}
    return sorted(found, key=lambda item: order[id(item[0])])


def _nested_outputs(outputs: dict[str, Box]) -> list[tuple[Box, str]]:
    """Return the outputs that need another output to be a directory."""
    return [
        (box, f"the output is inside the output of {outputs[str(parent)].label}")
        for output, box in outputs.items()
        for parent in Path(output).parents
        if str(parent) in outputs
    ]


def _different_bauds(boxes: Sequence[Box]) -> list[tuple[Box, str]]:
    """Return the boxes that would change the rate of a port another box uses."""
    found: list[tuple[Box, str]] = []
    first: dict[str, tuple[Box, Any]] = {}
    for box in boxes:
        baud = box.options.get("baud", DEFAULT_BAUD)
        uses = (("port", baud), ("reinforcer_port", box.options.get("reinforcer_baud", baud)))
        for key, rate in uses:
            port = _port_key(box, key)
            if port is None or "://" in port:
                continue
            other, other_rate = first.setdefault(port, (box, rate))
            if other is not box and rate != other_rate:
                found.append(
                    (
                        box,
                        f"{key} {box.options[key]} runs at {rate} baud here and at "
                        f"{other_rate} in {other.label}: give one baud rate",
                    )
                )
    return found


def _readers(boxes: Sequence[Box]) -> dict[str | None, list[Box]]:
    """Return the boxes that read their responses from each port.

    ``reinforcer_port`` is left out: it is only written to and may be shared.
    """
    readers: dict[str | None, list[Box]] = {}
    for box in boxes:
        key = _port_key(box)
        if key is not None:
            readers.setdefault(key, []).append(box)
    return readers


def _port_key(box: Box, option: str = "port") -> str | None:
    port = box.options.get(option)
    if port is None:
        return None
    return str(port) if "://" in str(port) else _file_key(str(port))


def _file_key(path: str) -> str:
    """Return the same text for two spellings of one file."""
    real = os.path.normcase(os.path.realpath(path))
    if sys.platform == "darwin":
        return unicodedata.normalize("NFC", real).casefold()
    return real


def _why_no_log(output: Path) -> str | None:
    """Return why no new log can be written to ``output``, or ``None``."""
    try:
        if output.is_dir():
            return f"the output is a directory: {output}"
        if output.exists() and output.stat().st_size > 0:
            return f"the output exists already: {output}"
        parent = output.parent
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK):
            return f"the output cannot be written: {output}"
    except OSError as exc:
        return f"the output cannot be written: {exc}"
    return None


# --- processes ---------------------------------------------------------------


def command(argv: Sequence[str]) -> list[str]:
    """Return the command of a session that waits for ``start``."""
    return [sys.executable, "-P", "-m", "operantkit_cli", *argv, "--wait-for-start"]


def _open(box: Box) -> _Session:
    stderr = tempfile.TemporaryFile()  # noqa: SIM115  (closed with the session)
    process = subprocess.Popen(
        command(box.argv),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=stderr,
        # Away from the terminal's Ctrl-C and hang-up: a box gets one
        # interrupt, from ``_watch``, and goes on if the terminal closes.
        start_new_session=_POSIX,
    )
    options = box.options
    ports = PortWatch(Path(options["output"]), options.get("port"), options.get("reinforcer_port"))
    return _Session(box, process, stderr, ports)


def _give_up(sessions: Sequence[_Session]) -> None:
    """End sessions that have not been told to start."""
    for session in sessions:
        session.process.terminate()
    for session in sessions:
        session.process.wait()


def run_boxes(table: Path, why_refused: Callable[[Sequence[str]], str | None]) -> int:
    """Run every box of ``table`` and return the exit status of the command."""
    try:
        boxes = load_table(table)
    except (ValueError, OSError) as exc:
        print(f"operantkit-py: error: {exc}", file=sys.stderr)
        return _REFUSED

    problems = find_problems(boxes, why_refused)
    wrong = {id(box) for box, _ in problems}
    sessions: list[_Session] = []
    waiting: list[_Session] = []
    try:
        # The ports of the other boxes are tried even if one is wrong already,
        # so that one run of the command shows everything there is to repair.
        for box in boxes:
            if id(box) in wrong:
                continue
            try:
                sessions.append(_open(box))
            except OSError as exc:
                problems.append((box, f"its process did not start: {exc}"))
        waiting = list(sessions)
        while waiting:
            session = waiting[0]
            if session.process.stdout.readline().decode().strip() != READY:
                session.process.wait()
                problems += [(session.box, line) for line in _refusal(session)]
            waiting.pop(0)
        if problems:
            _give_up(sessions)
            for box, problem in problems:
                print(f"operantkit-py: error: {box.label}: {problem}", file=sys.stderr)
            print("operantkit-py: no box was started", file=sys.stderr)
            return _REFUSED
    except KeyboardInterrupt:
        _give_up(sessions)
        silent = ", ".join(s.box.label for s in waiting)
        print("operantkit-py: interrupted; no box was started", file=sys.stderr)
        if silent:
            print(f"operantkit-py: not ready yet: {silent}", file=sys.stderr)
        return _INTERRUPTED
    return _watch(sessions)


def _refusal(session: _Session) -> list[str]:
    lines = [line.removeprefix("operantkit-py: error: ") for line in session.messages()]
    return lines or [f"its process ended with status {session.process.returncode}"]


def _start(session: _Session) -> None:
    try:
        session.process.stdin.write(f"{START}\n".encode())
        session.process.stdin.close()
    except OSError:  # it has died; ``_watch`` reports it
        pass


def _watch(sessions: Sequence[_Session]) -> int:
    """Start the sessions, report what happens to them, and return the exit status."""
    left = list(sessions)
    to_start = list(sessions)
    to_report = list(sessions)
    ends: list[int] = []
    interrupted = False
    while left:
        try:
            while to_start:
                _start(to_start[0])
                to_start.pop(0)
            while to_report:  # only now, so that printing holds up no box
                session = to_report.pop(0)
                log = f"log {session.box.options['output']}"
                _report(session.box, "running", f"pid {session.process.pid}, {log}")
            ended = [s for s in left if s.process.poll() is not None]
            for session in left:  # after ``poll``, so that the log of an ended one is whole
                for state, detail in session.log_changes() + session.ports.changes():
                    _report(session.box, state, detail)
            for session in ended:
                ends.append(_report_end(session, interrupted))
                left.remove(session)
            time.sleep(_POLL_S)
        except KeyboardInterrupt:
            to_start.clear()
            for session in left:
                if interrupted:
                    session.process.kill()
                elif _POSIX:  # on Windows the console has told it already
                    session.process.send_signal(signal.SIGINT)
            interrupted = True
    if interrupted:
        return _INTERRUPTED
    return _FINISHED if all(end == _FINISHED for end in ends) else _FAILED


def _report_end(session: _Session, interrupted: bool) -> int:
    code = session.process.returncode
    log = f"log {session.box.options['output']}"
    if code == _FINISHED:
        _report(session.box, "finished", log)
        return code
    if interrupted:
        _report(session.box, "interrupted", log)
        return code  # its messages are only the traceback of the interrupt
    how = f"ended by signal {-code}" if code < 0 else f"exit status {code}"
    _report(session.box, "error", f"{how}, {log}")
    for line in session.messages():
        text = line.removeprefix("operantkit-py: ")
        _say(f"operantkit-py: box {session.box.options['name']}: {text}", sys.stderr)
    return code


def _report(box: Box, state: str, detail: str) -> None:
    fields = (time.strftime("%H:%M:%S"), box.options["name"], box.options["subject"], state, detail)
    _say("\t".join(map(str, fields)), sys.stdout)


def _say(line: str, stream: TextIO) -> None:
    """Print ``line``; a box must not be left alone because that fails."""
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        print(line.encode(encoding, "backslashreplace").decode(encoding), file=stream, flush=True)
    except OSError:  # nobody reads it any more (``| head``)
        nowhere = os.open(os.devnull, os.O_WRONLY)
        os.dup2(nowhere, stream.fileno())
        os.close(nowhere)

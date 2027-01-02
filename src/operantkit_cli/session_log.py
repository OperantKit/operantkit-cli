"""Open the OKL log of a session, and say on stderr when it cannot be written.

With a device, the thread that reads responses and sends the reinforcer
commands must not wait for the disk, so the log is written by another one
(``session_recorder.BackgroundOklSink``). A disk that takes no more lines
does not end the session either; the lines are kept until it does.
"""

from __future__ import annotations

import contextlib
import gc
import sys
from collections.abc import Iterator
from pathlib import Path

from session_recorder import BackgroundOklSink, OklSink

RETRY_INTERVAL_S = 1.0
GIVE_UP_AFTER_S = 5.0  # after the end of the session

# ``run-boxes`` looks for these at the start of what a session says.
FAILING = "operantkit-py: the log cannot be written: "
RECOVERED = "operantkit-py: the log is written again, with the lines that were kept"


class LogIncompleteError(Exception):
    """The session came to its end, but not all of it is in the log."""


@contextlib.contextmanager
def session_log(output: Path, *, background: bool) -> Iterator[OklSink]:
    """Give the sink that writes ``output``; at the end, all of it is written.

    With ``background``, raises :class:`LogIncompleteError` if it is not. When
    the session failed itself, that is what is raised and stderr says the rest.
    """
    if not background:
        yield OklSink(output)
        return
    # What an earlier session of this process left behind may hold a schedule,
    # which only the thread that made it can free: not the one started here.
    gc.collect()
    sink = BackgroundOklSink(
        output,
        on_failure=lambda exc: _say(
            f"{FAILING}{exc}; the session goes on, and its lines are kept in memory"
        ),
        on_recovery=lambda: _say(RECOVERED),
        retry_interval=RETRY_INTERVAL_S,
        give_up_after=GIVE_UP_AFTER_S,
    )
    try:
        yield sink
    except BaseException:
        try:
            sink.close()
        except OSError as exc:
            _say(_incomplete(exc))
        raise
    try:
        sink.close()
    except OSError as exc:
        raise LogIncompleteError(_incomplete(exc)) from exc


def _incomplete(exc: OSError) -> str:
    return f"operantkit-py: error: the log is not complete: {exc}"


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)

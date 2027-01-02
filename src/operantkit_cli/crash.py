"""Write one JSON diagnostic bundle when the command fails unexpectedly.

``install`` replaces ``sys.excepthook``. An unhandled exception is then
written to ``~/.operantkit/crash/<UTC time>-<pid>.json`` (or to the directory
in ``OPERANTKIT_CRASH_DIR``), and stderr gets its one-line summary and the
path of the bundle instead of the traceback. When no bundle can be written,
the traceback goes to stderr as usual.
"""

from __future__ import annotations

import json
import os
import platform
import re
import sys
import tempfile
import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from types import TracebackType
from typing import Any

try:
    import pwd
except ImportError:  # Windows
    pwd = None  # type: ignore[assignment]

BUNDLE_FORMAT = 1
CRASH_DIR_ENV = "OPERANTKIT_CRASH_DIR"

_ROOT_PACKAGE = "operantkit-cli"
# Related packages that the declared dependencies do not always reach.
_EXTRA_PACKAGES = ("operantkit", "operantkit-contingency-core", "operantkit-session-analyzer", "pyserial")
# Files that the running session writes; see ``expect_outputs``.
_outputs: tuple[Path, ...] = ()
_REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def install() -> None:
    """Make unhandled exceptions write a diagnostic bundle."""
    sys.excepthook = excepthook


def expect_outputs(*paths: Path) -> None:
    """Name the files that this session is about to write, for the bundle.

    A file that already has contents is left out: they are of an earlier
    session.
    """
    global _outputs
    _outputs = tuple(path for path in paths if not _size(path))


def _partial_outputs() -> list[dict[str, Any]]:
    """Return the path and the size, not the contents, of the files begun."""
    sizes = ((path, _size(path)) for path in _outputs)
    return [
        {"path": hide_home(str(path)), "size_bytes": size}
        for path, size in sizes
        if size is not None
    ]


def _size(path: Path) -> int | None:
    """Return the size of the file at ``path``, or ``None`` if there is none."""
    try:
        return path.stat().st_size if path.is_file() else None
    except OSError:
        return None


def excepthook(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: TracebackType | None,
) -> None:
    """Write a bundle for ``exc`` and report its path on stderr."""
    if _interrupted(exc):
        sys.__excepthook__(exc_type, exc, tb)
        return
    try:
        path = _save(_bundle(exc_type, exc, tb))
        summary = _summary(exc_type, exc)
    except Exception:  # the traceback must not be lost
        sys.__excepthook__(exc_type, exc, tb)
        return
    print(f"operantkit-py: internal error: {summary}", file=sys.stderr)
    print(f"operantkit-py: diagnostic bundle: {hide_home(str(path))}", file=sys.stderr)


def _interrupted(exc: BaseException) -> bool:
    """Return whether ``exc`` is a Ctrl-C or was raised while handling one.

    Other exceptions outside ``Exception`` are failures: a panic in a Rust
    extension is one.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, KeyboardInterrupt):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def hide_home(text: str) -> str:
    """Return ``text`` with the home directory written as ``~``."""
    return _home_hider()(text)


def _home_hider() -> Callable[[str], str]:
    """Return a function that writes the home directory as ``~``.

    The plain path, its ``repr`` form (doubled backslashes) and its form with
    forward slashes are covered. A longer name that starts with the home
    directory (``/home/ann2`` for ``/home/ann``) is kept; what comes before
    it is not checked, so that a path glued to other text is hidden too.
    """
    homes = _home_directories()
    paths = {form for p in homes for form in (p, p.replace("\\", "\\\\"), p.replace("\\", "/"))}
    if not paths:
        return lambda text: text
    longest_first = sorted(paths, key=len, reverse=True)
    pattern = re.compile(
        rf"(?:{'|'.join(map(re.escape, longest_first))})(?![A-Za-z0-9_-]|\.\w)",
        re.IGNORECASE if sys.platform in ("win32", "darwin") else 0,
    )
    return lambda text: pattern.sub("~", text)


def _home_directories() -> set[str]:
    """Return the home directory and, where it differs, the account's own."""
    homes: set[str] = set()
    try:
        homes.add(str(Path.home()))
    except RuntimeError:  # no home directory
        pass
    if pwd is not None:  # HOME may point elsewhere
        try:
            homes.add(pwd.getpwuid(os.getuid()).pw_dir)
        except KeyError:  # no such account
            pass
    homes |= {os.path.realpath(p) for p in homes if p}
    # A home at the file system root would match every absolute path.
    return {p for p in homes if p and Path(p) != Path(Path(p).anchor)}


def _type_name(exc_type: type[BaseException]) -> str:
    module = exc_type.__module__
    name = exc_type.__qualname__
    return name if module in ("builtins", "__main__") else f"{module}.{name}"


def _message(exc: BaseException) -> str:
    try:
        return str(exc)
    except Exception:
        return ""


def _summary(exc_type: type[BaseException], exc: BaseException) -> str:
    lines = _message(exc).splitlines()
    name = _type_name(exc_type)
    return hide_home(f"{name}: {lines[0]}") if lines and lines[0] else name


def _bundle(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: TracebackType | None,
) -> dict[str, Any]:
    hide = _home_hider()
    lines = "".join(traceback.format_exception(exc_type, exc, tb)).splitlines()
    return {
        "bundle_format": BUNDLE_FORMAT,
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "exception": {
            "type": _type_name(exc_type),
            "message": hide(_message(exc)),
            "traceback": [hide(line) for line in lines],
        },
        "python": {
            "version": sys.version,
            "implementation": platform.python_implementation(),
            "executable": hide(sys.executable or ""),
        },
        "platform": {
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "packages": _packages(),
        "argv": [hide(arg) for arg in sys.argv],
        "cwd": hide(_cwd()),
        "partial_outputs": _partial_outputs(),
    }


def _cwd() -> str:
    try:
        return os.getcwd()
    except OSError:  # removed while the command ran
        return ""


def _packages() -> dict[str, str | None]:
    """Return the versions of this package, its dependencies and related ones."""
    versions: dict[str, str | None] = {}
    pending = [_ROOT_PACKAGE, *_EXTRA_PACKAGES]
    while pending:
        name = re.sub(r"[-_.]+", "-", pending.pop()).lower()
        if name in versions:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
            continue
        versions[name] = dist.version
        if name not in _EXTRA_PACKAGES:
            pending.extend(_required_names(dist))
    return dict(sorted(versions.items()))


def _required_names(dist: metadata.Distribution) -> list[str]:
    """Return the names ``dist`` requires, without its optional extras."""
    matches = (
        _REQUIREMENT_NAME.match(requirement)
        for requirement in dist.requires or ()
        if "extra ==" not in requirement
    )
    return [match.group() for match in matches if match]


def _save(bundle: dict[str, Any]) -> Path:
    """Write ``bundle`` to the crash directory, or else the temporary one."""
    name = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{os.getpid()}.json"
    try:
        return _write(bundle, _crash_dir(), name)
    except (OSError, RuntimeError):
        return _write(bundle, Path(tempfile.gettempdir()) / "operantkit-crash", name)


def _crash_dir() -> Path:
    configured = os.environ.get(CRASH_DIR_ENV)
    if configured:
        return Path(configured).expanduser().absolute()
    return Path.home() / ".operantkit" / "crash"


def _write(bundle: dict[str, Any], directory: Path, name: str) -> Path:
    """Write ``bundle`` to a new file readable by its owner only."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        # Lone surrogates (undecodable bytes in a path) are escaped by json.
        with open(fd, "w", encoding="utf-8") as file:
            json.dump(bundle, file, indent=2)
            file.write("\n")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path

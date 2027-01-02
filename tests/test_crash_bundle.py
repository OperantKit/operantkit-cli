"""An unhandled exception leaves one JSON diagnostic bundle."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from operantkit_cli import crash

REQUIRED = {
    "bundle_format",
    "created_utc",
    "exception",
    "python",
    "platform",
    "packages",
    "argv",
    "cwd",
    "partial_outputs",
}


def _operant(
    tmp_path: Path, *extra: str, crash_dir: Path | None = None, **env: str
) -> subprocess.CompletedProcess[str]:
    """Run ``python -m operantkit_cli run`` in a child process."""
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "operantkit_cli",
            "run",
            "--schedule",
            "FR3",
            "--output",
            str(tmp_path / "log.okl"),
            "--exit-reinforcers",
            "5",
            *extra,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        cwd=tmp_path,
        env={
            **os.environ,
            "OPERANTKIT_CRASH_DIR": str(crash_dir or tmp_path / "crash"),
            **env,
        },
    )


@pytest.mark.integration
def test_unhandled_exception_writes_a_bundle_with_the_required_keys(tmp_path: Path) -> None:
    _operant(tmp_path, "--max-steps", "3")

    (path,) = (tmp_path / "crash").glob("*.json")
    bundle = json.loads(path.read_text(encoding="utf-8"))
    assert set(bundle) == REQUIRED
    assert bundle["bundle_format"] == 1
    assert bundle["exception"]["type"] == "RuntimeError"
    assert bundle["exception"]["message"] == "drive: did not finish within 3 steps"
    assert bundle["exception"]["traceback"][0] == "Traceback (most recent call last):"
    assert bundle["exception"]["traceback"][-1].startswith("RuntimeError: drive: did not")
    assert bundle["python"]["version"] == sys.version
    assert bundle["argv"][-2:] == ["--max-steps", "3"]
    # Present whether or not it is installed (null when it is not).
    assert {"operantkit-py", "operantkit-contingency-core", "operantkit-session-analyzer", "pyserial"} <= set(
        bundle["packages"]
    )
    assert bundle["packages"]["operantkit-cli"] is not None
    assert bundle["packages"]["operantkit-contingency-py"] is not None


def _partial_outputs(tmp_path: Path) -> object:
    (path,) = (tmp_path / "crash").glob("*.json")
    return json.loads(path.read_text(encoding="utf-8"))["partial_outputs"]


@pytest.mark.integration
def test_bundle_names_the_log_that_was_begun_and_its_size(tmp_path: Path) -> None:
    _operant(tmp_path, "--max-steps", "3")

    log = tmp_path / "log.okl"
    assert log.stat().st_size > 0
    assert _partial_outputs(tmp_path) == [
        {"path": crash.hide_home(str(log)), "size_bytes": log.stat().st_size}
    ]


@pytest.mark.integration
def test_bundle_has_no_partial_output_when_no_log_was_begun(tmp_path: Path) -> None:
    (tmp_path / "log.okl").mkdir()  # cannot be opened

    _operant(tmp_path)

    assert _partial_outputs(tmp_path) == []


@pytest.mark.integration
def test_a_log_from_before_the_session_is_not_a_partial_output(tmp_path: Path) -> None:
    (tmp_path / "log.okl").write_text("the log of an earlier session\n", encoding="utf-8")

    _operant(tmp_path)

    assert _partial_outputs(tmp_path) == []


@pytest.mark.integration
def test_unhandled_exception_exits_nonzero_and_names_the_bundle(tmp_path: Path) -> None:
    result = _operant(tmp_path, "--max-steps", "3")

    (path,) = (tmp_path / "crash").glob("*.json")
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        "operantkit-py: internal error: RuntimeError: drive: did not finish within 3 steps",
        f"operantkit-py: diagnostic bundle: {crash.hide_home(str(path))}",
    ]


@pytest.mark.integration
def test_input_error_writes_no_bundle(tmp_path: Path) -> None:
    result = _operant(tmp_path, "--backend", "serial")  # --port is missing

    assert result.returncode == 2
    assert not (tmp_path / "crash").exists()


@pytest.mark.integration
def test_home_directory_is_not_in_the_bundle(tmp_path: Path) -> None:
    (tmp_path / "log.okl").mkdir()  # cannot be opened: the message names the path
    result = _operant(tmp_path, HOME=str(tmp_path), USERPROFILE=str(tmp_path))

    (path,) = (tmp_path / "crash").glob("*.json")
    text = path.read_text(encoding="utf-8")
    bundle = json.loads(text)
    assert str(tmp_path) not in text
    assert bundle["argv"][5] == str(Path("~") / "log.okl")
    assert "log.okl" in bundle["exception"]["message"]
    assert bundle["cwd"] == "~"
    assert str(tmp_path) not in result.stderr


@pytest.mark.integration
@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_bundle_is_readable_by_its_owner_only(tmp_path: Path) -> None:
    _operant(tmp_path, "--max-steps", "3")

    (path,) = (tmp_path / "crash").glob("*.json")
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.integration
def test_unwritable_directory_falls_back_to_the_temporary_directory(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("")
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    result = _operant(
        tmp_path,
        "--max-steps",
        "3",
        crash_dir=blocker / "crash",
        TMPDIR=str(tmp),
        TEMP=str(tmp),
        TMP=str(tmp),
    )

    (path,) = (tmp / "operantkit-crash").glob("*.json")
    assert set(json.loads(path.read_text(encoding="utf-8"))) == REQUIRED
    assert "operantkit-py: diagnostic bundle: " in result.stderr


def _raised(exc: BaseException) -> tuple[type[BaseException], BaseException, object]:
    try:
        raise exc
    except BaseException as caught:
        return type(caught), caught, caught.__traceback__


@pytest.mark.unit
def test_traceback_is_printed_when_no_bundle_can_be_written(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def full_disk(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(crash, "_write", full_disk)
    crash.excepthook(*_raised(RuntimeError("boom")))

    err = capsys.readouterr().err
    assert "Traceback (most recent call last):" in err
    assert "RuntimeError: boom" in err


@pytest.mark.unit
def test_failed_write_leaves_no_partial_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_disk(*_args: object, **_kwargs: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(crash.json, "dump", full_disk)
    with pytest.raises(OSError, match="No space left"):
        crash._write({}, tmp_path, "x.json")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.unit
def test_keyboard_interrupt_writes_no_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPERANTKIT_CRASH_DIR", str(tmp_path / "crash"))
    crash.excepthook(*_raised(KeyboardInterrupt()))

    assert not (tmp_path / "crash").exists()
    assert "KeyboardInterrupt" in capsys.readouterr().err


@pytest.mark.unit
def test_failure_while_handling_ctrl_c_writes_no_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPERANTKIT_CRASH_DIR", str(tmp_path / "crash"))
    error = OSError("Device not configured")  # closing the port failed
    error.__context__ = KeyboardInterrupt()
    crash.excepthook(OSError, error, None)

    assert not (tmp_path / "crash").exists()
    assert "Device not configured" in capsys.readouterr().err


@pytest.mark.unit
def test_base_exception_such_as_a_rust_panic_writes_a_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class PanicException(BaseException):
        pass

    monkeypatch.setenv("OPERANTKIT_CRASH_DIR", str(tmp_path / "crash"))
    crash.excepthook(*_raised(PanicException("index out of bounds")))

    assert len(list((tmp_path / "crash").glob("*.json"))) == 1


@pytest.mark.unit
def test_tilde_in_the_configured_directory_is_expanded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("OPERANTKIT_CRASH_DIR", os.path.join("~", "crash"))
    assert crash._crash_dir() == tmp_path / "crash"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPERANTKIT_CRASH_DIR", "relative")
    assert crash._crash_dir() == Path.cwd() / "relative"


@pytest.mark.unit
def test_summary_is_one_line_and_survives_a_broken_str(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Broken(Exception):
        def __str__(self) -> str:
            raise ValueError("no text")

    monkeypatch.setenv("OPERANTKIT_CRASH_DIR", str(tmp_path / "crash"))
    crash.excepthook(*_raised(RuntimeError("first\nsecond")))
    crash.excepthook(*_raised(Broken()))

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 4
    assert lines[0] == "operantkit-py: internal error: RuntimeError: first"
    assert lines[2].endswith("Broken")


@pytest.mark.unit
def test_hide_home_keeps_longer_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = str(tmp_path / "ann")
    monkeypatch.setattr(crash.Path, "home", lambda: Path(home))
    assert crash.hide_home(f"in {home}, '{os.path.join(home, 'a')}'") == (
        f"in ~, '{os.path.join('~', 'a')}'"
    )
    assert crash.hide_home(home + "e") == home + "e"
    assert crash.hide_home(home + ".old") == home + ".old"
    assert crash.hide_home(f"cannot write to {home}.") == "cannot write to ~."
    assert crash.hide_home(home + "に書けない") == "~に書けない"


@pytest.mark.unit
def test_hide_home_covers_the_separators_of_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crash.Path, "home", lambda: r"C:\Users\ann")
    assert crash.hide_home(r"C:\Users\ann\x.okl") == r"~\x.okl"
    assert crash.hide_home(r"'C:\\Users\\ann\\x.okl'") == r"'~\\x.okl'"
    assert crash.hide_home("C:/Users/ann/x.okl") == "~/x.okl"


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "darwin", reason="case-insensitive file system")
def test_hide_home_ignores_case_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crash.Path, "home", lambda: Path("/Users/ann"))
    assert crash.hide_home("/users/ANN/x.okl") == "~/x.okl"


@pytest.mark.unit
@pytest.mark.skipif(os.name == "nt", reason="password database")
def test_hide_home_covers_the_account_home_when_home_is_set_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pwd

    monkeypatch.setenv("HOME", str(tmp_path))
    account = pwd.getpwuid(os.getuid()).pw_dir
    if account == "/":
        pytest.skip("the account home is the file system root")
    assert crash.hide_home(f"{account}/x.okl") == "~/x.okl"


@pytest.mark.unit
def test_calling_main_with_arguments_leaves_the_hook_alone(tmp_path: Path) -> None:
    from operantkit_cli.cli import main

    before = sys.excepthook
    main(["run", "--schedule", "FR", "--output", str(tmp_path / "x"), "--exit-time", "5"])
    assert sys.excepthook is before

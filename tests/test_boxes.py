"""``operantkit-py run-boxes``: one session per box, from a table of boxes and subjects."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from session_recorder import read_log

from operantkit_cli import boxes
from operantkit_cli.cli import main

from .test_reinforcer_port import (  # noqa: F401  (new_pty is a fixture)
    TIMEOUT_S,
    Pty,
    _starts,
    _wait_for,
    new_pty,
)

FOUR = """
[defaults]
schedule = "FR5"
exit_reinforcers = 3

[[box]]
name = "box1"
subject = "R01"
output = "logs/R01.okl"

[[box]]
name = "box2"
subject = "R02"
output = "logs/R02.okl"
schedule = "FI5s"

[[box]]
name = "box3"
subject = "R03"
output = "logs/R03.okl"
exit_time = 60

[[box]]
name = "box4"
subject = "R04"
output = "logs/R04.okl"
seed = 7
session_name = "training"
"""


def _table(tmp_path: Path, text: str) -> str:
    path = tmp_path / "boxes.toml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _serial_box(name: str, port: str, output: str, extra: str = "") -> str:
    return (
        f'[[box]]\nname = "{name}"\nsubject = "S-{name}"\nport = "{port}"\n'
        f'output = "{output}"\n{extra}\n'
    )


def _states(out: str) -> dict[str, list[str]]:
    states: dict[str, list[str]] = {}
    for line in out.splitlines():
        _, box, _, state, *_ = line.split("\t")
        states.setdefault(box, []).append(state)
    return states


# --- run: --box and --subject ----------------------------------------------


@pytest.mark.integration
def test_run_writes_the_box_and_the_subject(tmp_path: Path) -> None:
    argv = ["run", "--schedule", "CRF", "--exit-reinforcers", "1"]
    assert main([*argv, "--output", str(tmp_path / "a.okl"), "--box", "b1", "--subject", "R1"]) == 0
    meta = read_log(tmp_path / "a.okl").meta
    assert (meta.subject_id, meta.metadata["box"]) == ("R1", "b1")

    assert main([*argv, "--output", str(tmp_path / "b.okl")]) == 0
    meta = read_log(tmp_path / "b.okl").meta
    assert meta.subject_id is None and "box" not in meta.metadata


# --- the table ---------------------------------------------------------------


@pytest.mark.integration
def test_four_boxes_write_four_logs_as_the_table_says(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    assert main(["run-boxes", _table(tmp_path, FOUR)]) == 0
    metas = {i: read_log(tmp_path / f"logs/R0{i}.okl").meta for i in range(1, 5)}
    assert [m.subject_id for m in metas.values()] == ["R01", "R02", "R03", "R04"]
    assert [m.metadata["box"] for m in metas.values()] == ["box1", "box2", "box3", "box4"]
    assert [m.metadata["dsl"] for m in metas.values()] == ["FR5", "FI5s", "FR5", "FR5"]
    assert metas[4].session_name == "training"
    # box3 replaces the default exit condition with its own.
    assert _starts(tmp_path / "logs/R01.okl") == 3
    assert _starts(tmp_path / "logs/R03.okl") > 3
    out = capfd.readouterr().out
    assert _states(out) == {f"box{i}": ["running", "finished"] for i in range(1, 5)}
    assert "\tR02\t" in out


@pytest.mark.integration
def test_a_box_in_the_table_and_a_single_run_write_the_same_log(tmp_path: Path) -> None:
    assert main(["run-boxes", _table(tmp_path, FOUR)]) == 0
    single = tmp_path / "single.okl"
    argv = ["run", "--schedule", "FR5", "--exit-reinforcers", "3", "--seed", "7",
            "--name", "training", "--box", "box4", "--subject", "R04"]  # fmt: skip
    assert main([*argv, "--output", str(single)]) == 0
    assert single.read_bytes() == (tmp_path / "logs/R04.okl").read_bytes()


@pytest.mark.integration
def test_a_schedule_can_be_read_from_a_file(tmp_path: Path) -> None:
    dsl = '@algorithm("fleshler-hoffman", n=12, seed=42)\nVI5s'
    (tmp_path / "vi.dsl").write_text(dsl + "\n", encoding="utf-8")
    table = (
        '[[box]]\nname = "b"\nsubject = "s"\nschedule_file = "vi.dsl"\n'
        'output = "x.okl"\nexit_reinforcers = 2\n'
    )
    assert main(["run-boxes", _table(tmp_path, table)]) == 0
    assert read_log(tmp_path / "x.okl").meta.metadata["dsl"] == dsl


@pytest.mark.integration
def test_no_box_starts_if_any_is_wrong_and_every_wrong_one_is_named(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    text = (
        FOUR.replace('"FI5s"', '"NOPE("')
        .replace("exit_time = 60", "exit_time = -1")
        .replace("seed = 7", 'seed = "x"')
    )
    assert main(["run-boxes", _table(tmp_path, text)]) == 2
    out, err = capfd.readouterr()
    assert out == ""
    for name in ("box2", "box3", "box4"):
        assert f'box "{name}"' in err
    assert 'box "box1"' not in err
    assert "no box was started" in err
    assert not (tmp_path / "logs").exists()


@pytest.mark.integration
def test_a_port_that_does_not_open_stops_every_box(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """A wrong port and a wrong schedule are reported together."""
    pytest.importorskip("serial", reason="needs pyserial")
    missing = str(tmp_path / "no-such-port")
    text = FOUR.replace('"FI5s"', '"NOPE("') + _serial_box("box5", missing, "logs/R05.okl")
    assert main(["run-boxes", _table(tmp_path, text)]) == 2
    out, err = capfd.readouterr()
    assert out == ""
    assert 'box "box2"' in err and 'box "box5"' in err and missing in err
    assert not (tmp_path / "logs").exists()


SAME = '[defaults]\nschedule = "CRF"\nexit_reinforcers = 1\n'


@pytest.mark.integration
@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (FOUR.replace("R02.okl", "R01.okl"), 'output is also that of box "box1"'),
        (FOUR.replace("logs/R02.okl", "logs/../logs/R01.okl"), 'output is also that of box "box1"'),
        (FOUR.replace('"box2"', '"box1"'), "name is used twice"),
        (
            SAME + _serial_box("a", "/dev/x", "a.okl") + _serial_box("b", "/dev/x", "b.okl"),
            "share_port = true",
        ),
        (
            SAME
            + _serial_box("a", "/dev/x", "a.okl", "share_port = true")
            + _serial_box("b", "/dev/x", "b.okl"),
            "share_port = true",
        ),
        (FOUR.replace("seed = 7", "sede = 7"), "unknown key: sede"),
        (FOUR.replace('subject = "R02"\n', ""), "subject is missing"),
        (FOUR.replace("seed = 7", "seed = [7]"), "seed"),
        (FOUR.replace("seed = 7", "virtual_rate_hz = 0"), "--virtual-rate-hz"),
        (FOUR.replace("seed = 7", "reinforcer_duration = -1"), "--reinforcer-duration"),
        (FOUR.replace("seed = 7", 'schedule_file = "none.dsl"'), "none.dsl"),
        (FOUR.replace("seed = 7", 'port = "/dev/x"\nbackend = "virtual"'), "--port requires"),
        (FOUR.replace("[defaults]", '[defaults]\nsubject = "R"'), "[defaults]"),
        (FOUR.replace("seed = 7", "poll_interval = nan"), "--poll-interval"),
        (FOUR.replace("seed = 7", "max_duration = -5"), "--max-duration"),
        (FOUR.replace("seed = 7", "exit_time = inf"), "--exit-time"),
        (SAME + _serial_box("a", "/dev/x", "a.okl", "baud = 0"), "--baud"),
        (FOUR.replace("logs/R02.okl", "logs/R01.okl/x.okl"), "is inside the output of"),
        (FOUR.replace("logs/R01.okl", "logs/R02.okl/x.okl"), "is inside the output of"),
        (FOUR.replace("logs/R02.okl", "logs/\\u0000.okl"), 'box "box2"'),
        (
            SAME
            + _serial_box("a", "/dev/x", "a.okl")
            + _serial_box("b", "/dev/y", "b.okl", 'baud = 9600\nreinforcer_port = "/dev/x"'),
            "one baud rate",
        ),
        ("[[box]\n", "boxes.toml"),
        ('[defaults]\nschedule = "CRF"\n', "no [[box]]"),
        ("box = 3\n", "no [[box]]"),
        ("[boxes]\n" + FOUR, "unknown key: boxes"),
    ],
)
def test_a_wrong_table_is_refused(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], text: str, reason: str
) -> None:
    assert main(["run-boxes", _table(tmp_path, text)]) == 2
    out, err = capfd.readouterr()
    assert out == "" and reason in err
    assert "Traceback" not in err
    assert not list(tmp_path.glob("**/*.okl"))


@pytest.mark.integration
def test_a_table_that_does_not_exist_is_refused(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    assert main(["run-boxes", str(tmp_path / "none.toml")]) == 2
    assert "none.toml" in capfd.readouterr().err


@pytest.mark.integration
def test_a_log_that_exists_is_not_touched(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "logs").mkdir()
    old = tmp_path / "logs/R03.okl"
    old.write_text("yesterday\n", encoding="utf-8")
    assert main(["run-boxes", _table(tmp_path, FOUR)]) == 2
    assert 'box "box3"' in capfd.readouterr().err
    assert old.read_text(encoding="utf-8") == "yesterday\n"
    assert [p.name for p in (tmp_path / "logs").iterdir()] == ["R03.okl"]


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "darwin", reason="names are normalized on macOS")
def test_two_spellings_of_one_name_are_one_output(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    text = FOUR.replace("R01.okl", "\u304c.okl").replace("R02.okl", "\u304b\u3099.okl")
    assert main(["run-boxes", _table(tmp_path, text)]) == 2
    assert "output is also that of" in capfd.readouterr().err


@pytest.mark.integration
@pytest.mark.parametrize("closed", [True, False])
def test_every_box_runs_when_the_states_cannot_be_printed(tmp_path: Path, closed: bool) -> None:
    """A closed output (``| head``), or a name its encoding does not have."""
    table = _table(tmp_path, FOUR.replace('"R01"', '"\u30e9\u30c3\u30c8"'))
    run = subprocess.Popen(
        [sys.executable, "-m", "operantkit_cli", "run-boxes", table],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={
            **os.environ,
            "PYTHONIOENCODING": "ascii",
            "OPERANTKIT_CRASH_DIR": str(tmp_path / "crash"),
        },
    )
    if closed:
        run.stdout.close()
        err = run.stderr.read()
        run.stderr.close()
        run.wait(timeout=TIMEOUT_S)
    else:
        out, err = run.communicate(timeout=TIMEOUT_S)
        assert b"\\u30e9\\u30c3\\u30c8" in out
    assert run.returncode == 0, err
    for i in range(1, 5):
        last = read_log(tmp_path / f"logs/R0{i}.okl").raw_records[-1]
        assert last.args["to"] == "FINISHED"


# --- boxes on pseudo-terminals ----------------------------------------------


def _boxes(table: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "operantkit_cli", "run-boxes", table],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _press(runs: subprocess.Popen, levers: list[Pty]) -> None:
    deadline = time.monotonic() + TIMEOUT_S
    n = 0
    while runs.poll() is None:
        if time.monotonic() > deadline:
            runs.kill()
            pytest.fail("the boxes did not end")
        n += 1
        for lever in levers:
            if lever._open:
                lever.respond(n * 0.02)
        time.sleep(0.02)


SERIAL = (
    '[defaults]\nschedule = "CRF"\nexit_reinforcers = 10\n'
    "reinforcer_duration = 0.005\nmax_duration = 30\n"
)


@pytest.mark.integration
def test_boxes_share_a_feeder(tmp_path: Path, new_pty) -> None:  # noqa: F811
    levers = [new_pty(), new_pty()]
    feeder = new_pty()
    text = SERIAL + f'reinforcer_port = "{feeder.name}"\n'
    text += _serial_box("a", levers[0].name, "a.okl") + _serial_box("b", levers[1].name, "b.okl")
    run = _boxes(_table(tmp_path, text))
    _press(run, levers)
    out, err = run.communicate()
    assert run.returncode == 0, err
    assert _states(out) == {"a": ["running", "finished"], "b": ["running", "finished"]}
    time.sleep(0.1)
    assert len(feeder.lines) == 20


@pytest.mark.integration
def test_share_port_in_every_box_lets_them_run(tmp_path: Path, new_pty) -> None:  # noqa: F811
    lever = new_pty()
    share = "share_port = true\nexit_time = 1"
    text = SERIAL + _serial_box("a", lever.name, "a.okl", share)
    text += _serial_box("b", lever.name, "b.okl", share)
    run = _boxes(_table(tmp_path, text))
    _, err = run.communicate(timeout=TIMEOUT_S)
    assert run.returncode == 0, err
    for name in "ab":
        assert read_log(tmp_path / f"{name}.okl").meta.metadata["shared_port"] is True


@pytest.mark.integration
def test_a_box_whose_port_is_lost_goes_on_like_the_others(
    tmp_path: Path, new_pty  # noqa: F811
) -> None:
    levers = [new_pty(), new_pty()]
    text = SERIAL + _serial_box("a", levers[0].name, "a.okl")
    text += _serial_box("b", levers[1].name, "b.okl")
    run = _boxes(_table(tmp_path, text))
    _wait_for(lambda: (tmp_path / "a.okl").exists() and (tmp_path / "b.okl").exists())
    time.sleep(0.2)
    levers[0].close()
    _press(run, levers)
    out, err = run.communicate()
    assert run.returncode == 0, err
    assert _states(out) == {
        "a": ["running", "disconnected", "finished"],
        "b": ["running", "finished"],
    }
    kinds = [r.type for r in read_log(tmp_path / "a.okl").raw_records]
    assert kinds.count("apparatus_disconnected") == 1
    assert _starts(tmp_path / "b.okl") == 10


@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_box_that_is_killed_is_an_error(tmp_path: Path, new_pty) -> None:  # noqa: F811
    levers = [new_pty(), new_pty()]
    text = SERIAL + _serial_box("a", levers[0].name, "a.okl")
    text += _serial_box("b", levers[1].name, "b.okl")
    run = _boxes(_table(tmp_path, text))
    line = run.stdout.readline()
    pid = int(line.split("pid ")[1].split(",")[0])
    os.kill(pid, signal.SIGKILL)
    _press(run, levers)
    out = run.stdout.read()  # ``communicate`` drops what ``readline`` read ahead
    run.stderr.close()
    run.stdout.close()
    assert run.returncode == 1
    states = _states(line + out)
    assert states == {"a": ["running", "error"], "b": ["running", "finished"]}
    assert "signal 9" in out


@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_interrupting_the_command_ends_every_box(tmp_path: Path, new_pty) -> None:  # noqa: F811
    levers = [new_pty(), new_pty()]
    text = SERIAL + _serial_box("a", levers[0].name, "a.okl")
    text += _serial_box("b", levers[1].name, "b.okl")
    run = _boxes(_table(tmp_path, text))
    _wait_for(lambda: (tmp_path / "a.okl").exists() and (tmp_path / "b.okl").exists())
    time.sleep(0.2)
    run.send_signal(signal.SIGINT)
    out, err = run.communicate(timeout=TIMEOUT_S)
    assert run.returncode == 130
    assert _states(out) == {"a": ["running", "interrupted"], "b": ["running", "interrupted"]}
    assert "Traceback" not in err


@pytest.mark.integration
def test_a_box_does_not_start_when_the_starter_is_gone(tmp_path: Path) -> None:
    output = tmp_path / "x.okl"
    argv = boxes.command(
        ["run", "--schedule", "CRF", "--exit-reinforcers", "1", f"--output={output}"]
    )
    child = subprocess.run(argv, input=b"", capture_output=True, timeout=TIMEOUT_S)
    assert child.stdout.strip() == b"ready"
    assert child.returncode == 2
    assert not output.exists()

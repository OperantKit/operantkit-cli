"""Tests for ``operantkit-py run --dry-run``."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from operantkit_cli import cli
from operantkit_cli.cli import build_parser, dry_run, main


def _args(*extra: str):
    return build_parser().parse_args(["run", "--dry-run", *extra])


@pytest.mark.unit
def test_dry_run_does_not_require_output() -> None:
    args = _args("--schedule", "FR5", "--exit-reinforcers", "10")
    assert args.dry_run is True
    assert args.output is None
    assert args.dry_run_reps == 20


@pytest.mark.unit
def test_run_without_dry_run_still_requires_output() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "--schedule", "FR5", "--exit-reinforcers", "10"])


@pytest.mark.integration
def test_fr5_exit_10_always_delivers_10_reinforcers() -> None:
    summary = dry_run(_args("--schedule", "FR5", "--exit-reinforcers", "10"))
    assert summary.reps == 20
    assert summary.unfinished == 0
    assert summary.reinforcers == (10,) * 20
    assert len(summary.durations) == 20


@pytest.mark.integration
def test_session_length_scales_with_inverse_response_rate_without_access_time() -> None:
    # With no reinforcer access time the session is the time spent responding.
    # The same seeds draw the same exponential sequence, so doubling the rate
    # halves every inter-response time.
    common = ("--schedule", "FR5", "--exit-reinforcers", "10", "--reinforcer-duration", "0")
    slow = dry_run(_args(*common, "--virtual-rate-hz", "1"))
    fast = dry_run(_args(*common, "--virtual-rate-hz", "2"))
    assert slow.median_duration / fast.median_duration == pytest.approx(2.0, rel=1e-3)


@pytest.mark.integration
def test_session_length_minus_access_time_scales_with_inverse_rate() -> None:
    # The default access time (0.5 s x 10 reinforcers) is added to each session.
    common = ("--schedule", "FR5", "--exit-reinforcers", "10")
    slow = dry_run(_args(*common, "--virtual-rate-hz", "1"))
    fast = dry_run(_args(*common, "--virtual-rate-hz", "2"))
    access = 10 * 0.5
    ratio = (slow.median_duration - access) / (fast.median_duration - access)
    assert ratio == pytest.approx(2.0, rel=1e-3)


@pytest.mark.integration
def test_dry_run_prints_table_and_is_reproducible(capsys) -> None:
    argv = ["run", "--dry-run", "--schedule", "FR5", "--exit-reinforcers", "10"]
    assert main(argv) == 0
    first = capsys.readouterr().out
    assert main(argv) == 0
    second = capsys.readouterr().out
    assert first == second
    assert "session length (s)" in first
    assert "reinforcers" in first
    assert "inter-reinforcer interval (s)" in first
    assert "VirtualSubject" in first


@pytest.mark.integration
def test_seeded_vi_is_reproducible_and_unseeded_vi_is_flagged(capsys) -> None:
    seeded = '@algorithm("fleshler-hoffman", n=12, seed=1)\nVI30s'
    argv = [
        "run",
        "--dry-run",
        "--schedule",
        seeded,
        "--exit-reinforcers",
        "5",
        "--dry-run-reps",
        "3",
    ]
    assert main(argv) == 0
    first = capsys.readouterr().out
    assert main(argv) == 0
    assert capsys.readouterr().out == first
    assert "differ" not in first

    # One replay of an unseeded VI can match by chance; five subject seeds cannot.
    argv[3] = "VI30s"
    for seed in range(5):
        assert main([*argv, "--seed", str(seed)]) == 0
    assert "differ" in capsys.readouterr().out


@pytest.mark.integration
def test_dry_run_writes_no_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "never.okl"
    assert (
        main(
            [
                "run",
                "--dry-run",
                "--schedule",
                "FR5",
                "--exit-reinforcers",
                "3",
                "--dry-run-reps",
                "2",
                "--output",
                str(out),
            ]
        )
        == 0
    )
    assert main(["run", "--dry-run", "--schedule", "FR5", "--exit-time", "30"]) == 0
    assert os.listdir(tmp_path) == []


@pytest.mark.unit
def test_dry_run_with_serial_backend_is_refused_without_opening_port(monkeypatch, capsys) -> None:
    def fail(*_a, **_k):
        raise AssertionError("serial port opened")

    monkeypatch.setattr(cli, "_open_serial", fail)
    status = main(
        [
            "run",
            "--dry-run",
            "--backend",
            "serial",
            "--port",
            "/dev/null",
            "--schedule",
            "FR5",
            "--exit-reinforcers",
            "10",
        ]
    )
    assert status == 2
    assert "--dry-run" in capsys.readouterr().err


@pytest.mark.unit
def test_dry_run_reps_must_be_positive(capsys) -> None:
    status = main(
        ["run", "--dry-run", "--dry-run-reps", "0", "--schedule", "FR5", "--exit-reinforcers", "1"]
    )
    assert status == 2
    assert "--dry-run-reps" in capsys.readouterr().err


@pytest.mark.integration
def test_never_finishing_schedule_reports_unfinished_runs(capsys) -> None:
    status = main(
        [
            "run",
            "--dry-run",
            "--schedule",
            "EXT",
            "--exit-reinforcers",
            "10",
            "--dry-run-reps",
            "3",
            "--max-steps",
            "2000",
        ]
    )
    captured = capsys.readouterr()
    assert status == 2
    assert "Traceback" not in captured.err
    assert "did not finish: 3 of 3" in captured.out


@pytest.mark.integration
def test_dry_run_default_step_cap_is_smaller_than_the_real_run() -> None:
    args = _args("--schedule", "EXT", "--exit-reinforcers", "10", "--dry-run-reps", "1")
    summary = dry_run(args)
    assert summary.unfinished == 1
    assert cli._DRY_RUN_REINFORCER_EXIT_MAX_STEPS < cli._REINFORCER_EXIT_MAX_STEPS


@pytest.mark.integration
def test_concurrent_schedule_sums_components() -> None:
    summary = dry_run(
        _args("--schedule", "Conc(FR5, FR5)", "--exit-reinforcers", "6", "--dry-run-reps", "4")
    )
    assert summary.unfinished == 0
    assert summary.reinforcers == (6,) * 4


@pytest.mark.integration
def test_time_limited_dry_run_ends_at_the_limit() -> None:
    # The virtual clock jumps to the next response, so a session ends at the
    # first response (or access) after the limit, not exactly at it.
    summary = dry_run(_args("--schedule", "FR5", "--exit-time", "60", "--dry-run-reps", "5"))
    assert summary.unfinished == 0
    assert all(60.0 <= d < 75.0 for d in summary.durations)
    assert len(set(summary.reinforcers)) > 1

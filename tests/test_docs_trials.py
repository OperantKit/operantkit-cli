"""The commands in ``docs/*/trials.md`` run, and print what the page shows."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from operantkit_cli.cli import main

DOCS = Path(__file__).resolve().parent.parent / "docs"
_BASH = re.compile(r"```bash\n(.*?)```", re.DOTALL)


@pytest.mark.integration
@pytest.mark.parametrize("language", ["en", "ja"])
def test_commands_run_and_the_shown_log_is_real(
    language: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    text = (DOCS / language / "trials.md").read_text(encoding="utf-8")
    shown: list[str] = []
    for block in _BASH.findall(text):
        for line in block.replace("\\\n", " ").splitlines():
            if line.startswith("operantkit-py "):
                assert main(shlex.split(line)[1:]) == 0
            elif line.startswith("# "):
                shown.append(line.removeprefix("# "))
    log = (tmp_path / "delay.okl").read_text(encoding="utf-8").splitlines()
    assert shown == [line for line in log if not line.startswith("#")][: len(shown)]
    assert len(shown) == 7


@pytest.mark.unit
def test_both_languages_have_the_same_commands() -> None:
    en, ja = (
        _BASH.findall((DOCS / lang / "trials.md").read_text(encoding="utf-8"))
        for lang in ("en", "ja")
    )
    assert en == ja

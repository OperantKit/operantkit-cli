"""Run the examples in the READMEs and docs and check the output they document."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from operantkit_cli.cli import main

ROOT = Path(__file__).resolve().parent.parent
READMES = {"README.md": "## One event, one line", "README.ja.md": "## 1 行に 1 つ、出来事が残る"}
BOX_PAGES = ("docs/en/run-boxes.md", "docs/ja/run-boxes.md")
DRY_RUN_PAGES = ("docs/en/dry-run.md", "docs/ja/dry-run.md")
_BASH = re.compile(r"```bash\n(.*?)```", re.DOTALL)
_TOML = re.compile(r"```toml\n(.*?)```", re.DOTALL)


def _example(name: str) -> list[str]:
    section = (ROOT / name).read_text(encoding="utf-8").split(READMES[name], 1)[1]
    return _BASH.search(section).group(1).splitlines()


@pytest.mark.integration
@pytest.mark.parametrize("name", list(READMES))
def test_readme_example(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command, tail, *shown = _example(name)
    argv = shlex.split(command)
    log = argv[argv.index("--output") + 1]
    assert argv[0] == "operantkit-py"
    assert tail == f"tail -n {len(shown)} {log}"

    monkeypatch.chdir(tmp_path)
    assert main(argv[1:]) == 0

    lines = (tmp_path / log).read_text(encoding="utf-8").splitlines()
    assert lines[-len(shown) :] == [line.removeprefix("# ") for line in shown]


@pytest.mark.integration
@pytest.mark.parametrize("name", [*READMES, *DRY_RUN_PAGES])
def test_dry_run_example(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    blocks = _BASH.findall((ROOT / name).read_text(encoding="utf-8"))
    command, *shown = next(b for b in blocks if "--dry-run" in b).splitlines()
    monkeypatch.chdir(tmp_path)
    assert main(shlex.split(command)[1:]) == 0
    assert capsys.readouterr().out.splitlines() == [line.removeprefix("# ") for line in shown]


@pytest.mark.integration
@pytest.mark.parametrize("name", BOX_PAGES)
def test_table_of_boxes(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """The table runs as written, with the virtual subject in place of the ports."""
    text = (ROOT / name).read_text(encoding="utf-8")
    table = _TOML.search(text).group(1)
    table, ports = re.subn(r'^port = ".*"$', 'backend = "virtual"', table, flags=re.MULTILINE)
    assert ports == 2
    (tmp_path / "boxes.toml").write_text(table, encoding="utf-8")
    after = text.split(_TOML.search(text).group(0), 1)[1]
    command, *shown = _BASH.search(after).group(1).splitlines()

    monkeypatch.chdir(tmp_path)
    assert main(shlex.split(command)[1:]) == 0

    def lines(output: list[str]) -> list[list[str]]:
        """Drop the time and the process ID; the boxes may end in either order."""
        return sorted([re.sub(r"pid \d+", "pid N", f) for f in o.split("\t")[1:]] for o in output)

    assert lines(capfd.readouterr().out.splitlines()) == lines(shown)

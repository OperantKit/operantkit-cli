"""Run the examples in each README and check the output they document."""

from __future__ import annotations

import re
import shlex
from collections import Counter
from pathlib import Path

import pytest

from operantkit_cli.cli import main

ROOT = Path(__file__).resolve().parent.parent
READMES = {"README.md": "## Example", "README.ja.md": "## 例"}
_BASH = re.compile(r"```bash\n(.*?)```", re.DOTALL)
_TOML = re.compile(r"```toml\n(.*?)```", re.DOTALL)
_COUNT = re.compile(r"^#\s+(\d+) (\w+)$")


def _example(name: str) -> list[str]:
    text = (ROOT / name).read_text(encoding="utf-8")
    section = text.split(READMES[name], 1)[1]
    return _BASH.search(section).group(1).splitlines()


@pytest.mark.integration
@pytest.mark.parametrize("name", list(READMES))
def test_readme_example(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = _example(name)
    argv = shlex.split(lines[0])
    assert argv[0] == "operant"
    expected = {m.group(2): int(m.group(1)) for line in lines if (m := _COUNT.match(line))}
    expected_last = lines[-1].removeprefix("# ")

    monkeypatch.chdir(tmp_path)
    assert main(argv[1:]) == 0

    log = (tmp_path / "fi30.okl").read_text(encoding="utf-8").splitlines()
    body = [line for line in log if not line.startswith("#")]
    assert Counter(line.split("\t")[1] for line in body) == expected
    assert body[-1] == expected_last


@pytest.mark.integration
@pytest.mark.parametrize("name", list(READMES))
def test_readme_table_of_boxes(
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

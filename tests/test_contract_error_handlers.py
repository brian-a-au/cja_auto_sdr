"""scripts/check_handler_coverage.py, which CI runs on the coverage data of the unit tests."""

from __future__ import annotations

import pytest
from coverage import CoverageData
from scripts import check_handler_coverage


def test_every_line_of_the_list_is_a_handler_that_exists():
    """A renamed function would otherwise leave a line that allows nothing."""
    existing = {
        name
        for path in check_handler_coverage.SOURCE.rglob("*.py")
        for name, _lines in check_handler_coverage.handlers(path)
    }
    gone = check_handler_coverage.read_baseline() - existing
    assert not gone, f"Remove these lines from tests/uncovered_handlers.txt: {sorted(gone)}"


@pytest.mark.parametrize(("executed", "exit_code"), [([1, 2, 3, 4, 5, 6], 0), ([1, 2, 3], 1)])
def test_a_handler_that_no_test_runs_fails_the_check(executed, exit_code, tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    module = source / "module.py"
    module.write_text(
        "def f(g):\n    try:\n        g()\n    except OSError as error:\n        print(error)\n        raise\n",
        encoding="utf-8",
    )
    data = CoverageData(str(tmp_path / "data"))
    data.add_lines({str(module): executed})
    data.write()
    (tmp_path / "known.txt").write_text("", encoding="utf-8")
    monkeypatch.setattr(check_handler_coverage, "SOURCE", source)
    monkeypatch.setattr(check_handler_coverage, "BASELINE", tmp_path / "known.txt")
    assert check_handler_coverage.main(["--data-file", str(tmp_path / "data")]) == exit_code
    assert ("module.py::f except OSError #1" in capsys.readouterr().out) == bool(exit_code)

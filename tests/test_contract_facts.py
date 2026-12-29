"""Two answers to the same question carry the same facts.

The text error and the JSON error, a report with and without an empty section, the log file and the console, an
option with a good and with a bad value: each pair comes from different code, and one half fell behind before.
No test here holds an expected text. It compares the two halves.
"""

from __future__ import annotations

import json
import re
import sys
import time
from functools import partial
from unittest.mock import Mock, patch

import pytest

from cja_auto_sdr.cli.parser import parse_arguments
from tests.cli_lab import is_number
from tests.contract_harness import (
    DV_ID,
    DV_ID_2,
    MODES,
    CliResult,
    Workspace,
    healthy_org,
    mode_ids,
    run_cli,
)

IN_PROCESS = [mode for mode in MODES if not mode.subprocess_only]
ONLINE = [mode for mode in IN_PROCESS if mode.network]
JSON = ("--format", "json", "--output", "-")
INVENTORY = ("--include-segments", "--include-calculated")
SNAPSHOT_READERS = [
    mode
    for mode in IN_PROCESS
    if re.search(r"\{snapshot(_\w+)?\}", " ".join(mode.argv)) and mode.run_mode != "list_snapshots"
]


def _snapshot_of_the_other_view(workspace: Workspace) -> str:
    path = workspace.root / "inputs" / "other.json"
    if not path.exists():
        made = run_cli((DV_ID_2, "--snapshot", str(path), *INVENTORY, "--quiet"), workspace)
        assert path.exists(), made.describe()
    return str(path)


def _identifiers(text: str) -> set[str]:
    """The IDs of data views in a text. They tell the reader what the error is about."""
    return set(re.findall(r"\bdv_\w+", text))


@pytest.mark.parametrize("mode", IN_PROCESS, ids=mode_ids(IN_PROCESS))
def test_the_json_error_names_what_the_text_error_names(mode, tmp_path):
    """A program that reads the JSON error cannot ask back, so it needs every ID that a person sees."""
    workspace = Workspace.create(tmp_path)
    unknown = tuple("dv_no_such_view" if argument == DV_ID else argument for argument in mode.argv)
    cases = {"an unknown data view": unknown} if unknown != mode.argv else {}
    if mode in SNAPSHOT_READERS and "--prune-snapshots" not in mode.argv and "--compare-with-prev" not in mode.argv:
        # Only the last snapshot is of another data view, so the two sides do not fit.
        *first, last = mode.argv
        other = _snapshot_of_the_other_view(workspace)
        cases["snapshots of two data views"] = (*first, re.sub(r"\{\w+\}", lambda _: other, last), *INVENTORY)
    problems = []
    for name, argv in cases.items():
        text, machine = run_cli(argv, workspace), run_cli((*argv, *JSON), workspace)
        if text.exit_code == 0 or not machine.stderr.lstrip().startswith("{"):
            continue  # A mode with no JSON error at all is the subject of test_contract_faults.py.
        paragraphs = [part for part in text.stderr.split("\n\n") if re.search(r"\b(ERROR|FAILED)\b", part)]
        # A log record about another data view of the batch can stand in the same paragraph.
        shown = "\n".join(line for line in "\n".join(paragraphs).splitlines() if not re.search(r"\bINFO - ", line))
        lost = _identifiers(shown) - _identifiers(machine.stderr) - _identifiers(machine.stdout)
        if lost:
            problems.append(f"{name}: the JSON error leaves out {sorted(lost)}\n{machine.stderr}")
    assert not problems, "Add the IDs to the JSON error (additional_fields):\n" + "\n".join(problems)


TEXT_FORMATS = ("console", "markdown", "html", "csv")
SECTION_TITLE = re.compile(r"^[A-Z ]+ \(0 changes\)$")
"""The console prints this title for every kind that the user asked for. It is the answer, and not a row of zeros."""


def _choices(option: str) -> list[str]:
    parser = parse_arguments(return_parser=True)
    return next([*action.choices] for action in parser._actions if option in action.option_strings)


def test_an_empty_inventory_adds_nothing_to_a_diff(tmp_path):
    """Two snapshots without segments and calculated metrics: a row of zeros for them only takes space.

    The renderers are separate files, so one can show the row while the others leave it out.
    """
    workspace = Workspace.create(tmp_path)
    org = healthy_org()
    org.segments, org.calculated_metrics = [], []
    old, new = workspace.root / "old.json", workspace.root / "new.json"
    run_cli((DV_ID, "--snapshot", str(old), *INVENTORY), workspace, org=org)
    data = json.loads(old.read_text(encoding="utf-8"))
    data["metrics"][0]["description"] = "Changed"
    new.write_text(json.dumps(data), encoding="utf-8")

    kinds = {"--format " + name: ("--format", name) for name in _choices("--format") if name in TEXT_FORMATS}
    kinds |= {"--format-pr-comment": ("--format-pr-comment",), "--group-by-field": ("--group-by-field",)}
    problems = []
    for name, options in kinds.items():
        texts = []
        for number, inventory in enumerate(((), INVENTORY)):
            target = tmp_path / f"{name.strip('-')} {number}"
            command = ("--compare-snapshots", str(old), str(new), *options, "--output-dir", str(target), *inventory)
            texts.append(_text(run_cli(command, workspace)))
        added = [line for line in texts[1] if line not in texts[0] and not SECTION_TITLE.match(line.strip())]
        added = [line for line in added if re.search("segment|calculated", line, re.IGNORECASE)]
        if added:
            problems.append(f"{name}: {added[0].strip()[:160]}")
        assert texts[0], f"{name} shows nothing"
    assert not problems, "These renderers show an inventory with no item on either side:\n" + "\n".join(problems)


def _text(result: CliResult) -> list[str]:
    parts = [result.stdout]
    parts += [path.read_text(encoding="utf-8") for path in result.written.values() if path.suffix != ".log"]
    return "\n".join(parts).splitlines()


ONLY_WARNINGS_IN_LOG = {
    "dry_run": "The dry run is a report for the terminal. It always logs from WARNING up (cli/execution.py).",
}
"""Modes whose log file can be empty although the user asked for INFO -> the reason."""


@pytest.mark.parametrize("mode", ONLINE, ids=mode_ids(ONLINE))
def test_a_log_file_holds_the_records_that_the_console_shows(mode, tmp_path):
    """A run that announces or makes a log file writes its records into it, and shows them on the console too."""
    result = run_cli((*mode.argv, "--log-level", "INFO"), Workspace.create(tmp_path))
    console = result.stdout + result.stderr
    logs = {name: path.read_text(encoding="utf-8") for name, path in result.written.items() if path.suffix == ".log"}
    if "Log file:" in console:
        assert logs, f"The announced log file does not exist.\n{result.describe()}"
    for name, text in logs.items():
        if mode.name in ONLY_WARNINGS_IN_LOG:
            assert not text, f"Remove {mode.name} from ONLY_WARNINGS_IN_LOG"
            continue
        records = re.findall(r"^\d{4}-\d\d-\d\d [\d:,]+ - INFO - .*", text, re.MULTILINE)
        assert records, f"{name} holds no record. Attach the handlers to the root logger.\n{result.describe()}"
        assert set(records) & set(console.splitlines()), f"No record of {name} is on the console.\n{result.describe()}"


def _numeric_options() -> list[str]:
    parser = parse_arguments(return_parser=True)
    return sorted(
        action.option_strings[-1]
        for action in parser._actions
        if action.option_strings and action.nargs is None and is_number(action) and not action.choices
    )


def test_an_option_of_another_mode_is_named_before_its_value(tmp_path):
    """With an option of another mode the mode is the mistake. A message about the value sends the user in a circle:
    after the value is corrected, the option is still refused."""
    problems, refused = [], 0
    workspace = Workspace.create(tmp_path)
    for option in _numeric_options():
        good, *others = (run_cli((DV_ID, "--dry-run", option, value), workspace) for value in ("1", "0", "-1"))
        if good.exit_code == 1 and re.search(r"\b(only|requires?)\b", good.stderr):
            refused += 1
            for value, bad in zip(("0", "-1"), others, strict=True):
                # Exit code 2: argparse rejects the number before the code knows the mode.
                if bad.exit_code != 2 and good.stderr != bad.stderr:
                    problems.append(f"{option} 1: {good.stderr.strip()}\n  {option} {value}: {bad.stderr.strip()}")
    assert refused, "No numeric option belongs to one mode any more, so this test checks nothing."
    assert not problems, "Check the mode of an option before its value:\n" + "\n".join(problems)


def test_a_name_with_commas_and_quotes_keeps_the_csv_table_whole(tmp_path):
    """A data view that does not exist is in the table under the name that the user typed."""
    import csv
    import io

    name = 'No, "Such" View'
    problems = []
    for mode in ONLINE:
        if DV_ID not in mode.argv:
            continue
        argv = tuple(name if argument == DV_ID else argument for argument in mode.argv)
        result = run_cli((*argv, "--format", "csv", "--output", "-"), Workspace.create(tmp_path / mode.name))
        rows = list(csv.reader(io.StringIO(result.stdout)))
        if len({len(row) for row in rows if row}) > 1:
            problems.append(f"{mode.name}: {[len(row) for row in rows]} columns\n{result.stdout}")
    assert not problems, "Write the rows with csv.writer:\n" + "\n".join(problems)


def test_the_runtime_leaves_out_the_time_in_the_prompts(tmp_path, monkeypatch):
    """The clock jumps by 1000 seconds at each question of --interactive, as if the user went to a meeting."""
    real, asked = time.monotonic, []

    def answer(question=""):
        asked.append(question)
        return "1" if len(asked) == 1 else ""

    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(time, "monotonic", lambda: real() + 1000 * len(asked))
    terminal = Mock(isatty=Mock(return_value=True))
    replace_stdin = partial(patch.object, sys, "stdin", terminal)
    result = run_cli(("--interactive",), Workspace.create(tmp_path), patches=[replace_stdin])
    assert asked, result.describe()
    shown = re.search(r"Total runtime: ([\d.]+)s", result.stdout + result.stderr)
    assert shown, result.describe()
    assert float(shown[1]) < 1000

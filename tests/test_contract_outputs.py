"""Every mode in every format must write output that is valid and holds no leaked missing value.

The tests run the real CLI (see ``contract_harness.py``) with a normal, a hostile and an
empty organization, and judge each file and stream with ``contract_oracles.py``. The modes
come from ``MODES`` and the formats from the parser, so a new one is covered with no edit.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest

from cja_auto_sdr.core.constants import EXTENSION_TO_FORMAT
from tests.contract_harness import (
    DV_ID,
    DV_ID_2,
    HOSTILE_TEXTS,
    MODES,
    CliResult,
    FakeOrg,
    Mode,
    Workspace,
    component,
    data_view,
    empty_org,
    healthy_org,
    hostile_org,
    mode_ids,
    run_cli,
)
from tests.contract_notion import MAX_TEXT, NOTION_ENV, FakeNotion
from tests.contract_oracles import (
    ANSI_CODE,
    CUT_MARKS,
    Document,
    crash_problems,
    file_name_problems,
    is_log,
    output_formats,
    read_document,
    read_text,
    single_formats,
    stream_document,
    text_problems,
    written_documents,
)

IN_PROCESS = [mode for mode in MODES if not mode.subprocess_only]
DATA_MODES = [mode for mode in IN_PROCESS if mode.network or any("{" in argument for argument in mode.argv)]

COMPOUND = "x<i>=|\\|\"',`&lt;[a](b)\n\u540d"
"""One name with most of the characters that have a meaning in one of the formats."""

TEXT_ONLY = {
    ("dry_run", "json"): "The dry run is a check for people. It has no machine format.",
    ("dry_run", "csv"): "The dry run is a check for people. It has no machine format.",
    ("inventory_summary", "csv"): "The CLI warns that the inventory summary is console or JSON only.",
    ("validate_config", "json"): "The check prints progress lines for people.",
    ("validate_config", "csv"): "The check prints progress lines for people.",
    ("profile_test", "csv"): "Profile commands know the formats console and JSON only.",
    ("notion_prune_orphans", "json"): "The command logs what it does and has no result data.",
}
"""Pairs of mode and format that print text for people although the format is a machine format."""

NOTHING_TO_REPORT = "The run stops with a message, because the data view has no metrics and no dimensions."
REFUSES_EMPTY = dict.fromkeys(("sdr", "quality_report", "batch"), NOTHING_TO_REPORT)
"""Modes that exit 1 when the data views hold no component -> the reason."""

PLACEHOLDERS = re.compile(r"(?<![\w/])(N/A|Unknown|unknown)(?![\w/])")
KNOWN_PLACEHOLDERS = {
    (
        "batch",
        r"^N/A$|No data quality issues detected",
    ): "The row that says that there is no quality issue has no item.",
    ("list_metrics", r"^N/A$"): "The API sends no owner for a metric, and the list shows N/A for it.",
    ("list_dimensions", r"^N/A$"): "The API sends no owner for a dimension, and the list shows N/A for it.",
}
"""Mode and pattern of a cell that may say "unknown" for a data view with complete data -> the reason."""


def _hostile() -> FakeOrg:
    """The hostile organization, with hostile names on the two data views that the modes read.

    The word "nan" is a legal name. It is left out here, because the search for leaked
    values cannot tell it from a leak. ``test_the_word_nan_is_a_name`` covers it.
    """
    org = hostile_org()
    for rows in (org.data_views, org.calculated_metrics, org.segments, *org.metrics.values(), *org.dimensions.values()):
        rows[:] = [row for row in rows if "nan_word" not in row["id"]]
    first, second = org.data_views[0], org.data_views[1]
    first.update(name=COMPOUND, description=COMPOUND, owner={"name": COMPOUND})
    second.update(name=None, description=None, owner={"name": None})
    return org


def _run(mode: Mode, output_format: str, workspace: Workspace, org: FakeOrg) -> tuple[CliResult, list[Document]]:
    """Run one mode in one format and return every document that a user gets."""
    argv = [*mode.argv]
    if "--format" not in argv:
        argv += ["--format", output_format]
    argv += ["--output-dir", f"{output_format}_{len(list(workspace.root.iterdir()))}"]
    if mode.run_mode == "sdr" and "--batch" in argv:
        argv[1:3] = [row["id"] for row in org.data_views if "name" in row]  # Without a name key it is an API error.
    notion = FakeNotion()
    step_summary = workspace.root / "step_summary.md"
    step_summary.unlink(missing_ok=True)
    # Color is on, so that a color code that gets into a file is seen.
    env = {**NOTION_ENV, "GITHUB_STEP_SUMMARY": str(step_summary), "NO_COLOR": "", "FORCE_COLOR": "1"}
    result = run_cli(argv, workspace, org=org, env=env, patches=[notion.patcher])
    documents = written_documents(result)
    documents.append(Document("the Notion page", notion.cells(), [f"was refused: {text}" for text in notion.refused]))
    if (stream := stream_document(result, output_format)) and result.exit_code in (0, 2):
        documents.append(stream)
    else:
        documents.append(read_text("standard output", ANSI_CODE.sub("", result.stdout)))
    return result, documents


def _problems(
    mode: Mode, output_format: str, result: CliResult, documents: list[Document], unused: set
) -> Iterator[str]:
    yield from crash_problems(result)
    for item in documents:
        document = item
        if document.name == "standard output" and document.problems and (mode.name, output_format) in TEXT_ONLY:
            unused.discard((mode.name, output_format))
            document = read_text(document.name, ANSI_CODE.sub("", result.stdout))
        for problem in [*document.problems, *text_problems(document)]:
            yield f"{document.name} {problem}"


def _changed_names(documents: list[Document]) -> Iterator[str]:
    """HTML that shows an item with a hostile name must show each character of the name to the reader."""
    for document in documents:
        if not document.name.endswith(".html"):
            continue
        text = " ".join(" ".join(document.cells).split())
        for key, name in {"html": HOSTILE_TEXTS["html"], "csv": HOSTILE_TEXTS["csv"]}.items():
            if f"hostile_{key}" in text and name not in text:
                yield f"{document.name} does not show the name {name!r}. Use html.escape() on it, one time."


def _shape(result: CliResult) -> tuple:
    """What a run wrote, without times. Formats with the same shape take the same way through the code."""
    text = re.sub(r"\d[\d:.T+-]*", "0", result.stdout)
    return text, tuple(sorted(Path(name).suffix for name in result.written if not is_log(name)))


@pytest.mark.parametrize("mode", DATA_MODES, ids=mode_ids(DATA_MODES))
def test_output_is_valid_for_every_format_and_organization(mode, tmp_path):
    """No format may break, and no missing value may show as text, whatever the names in the data are.

    All three organizations must be accepted in the same formats. A name with a pipe
    character or without a value is legal in CJA, so it must not make a command fail.
    """
    workspace = Workspace.create(tmp_path)
    problems, shapes = [], []
    unused = {key for key in (*KNOWN_PLACEHOLDERS, *TEXT_ONLY) if key[0] == mode.name}
    unused |= {mode.name} & set(REFUSES_EMPTY)

    def known(cell: str) -> bool:
        used = {key for key in KNOWN_PLACEHOLDERS if key[0] == mode.name and re.search(key[1], cell)}
        unused.difference_update(used)
        return bool(used)

    distinct = single_formats()
    for output_format in output_formats():
        result, documents = _run(mode, output_format, workspace, healthy_org())
        found = list(_problems(mode, output_format, result, documents, unused))
        found += [
            f"{document.name} says {match[0]!r} for complete data: {cell[:120]!r}"
            for document in documents
            for cell in document.cells
            if (match := PLACEHOLDERS.search(cell)) and not known(cell)
        ]
        organizations = {"hostile": _hostile(), "empty": empty_org()}
        if output_format not in distinct or (_shape(result) in shapes):
            organizations = {}  # A shorthand, or a format that this mode treats like an earlier one.
        shapes.append(_shape(result))
        for name, org in organizations.items():
            other, documents = _run(mode, output_format, workspace, org)
            found += [
                f"({name} organization) {text}" for text in _problems(mode, output_format, other, documents, unused)
            ]
            if name == "hostile":
                found += [f"(hostile organization) {text}" for text in _changed_names(documents)]
            if name == "hostile" and (result.exit_code == 1) != (other.exit_code == 1):
                found.append(f"exit {other.exit_code} with the hostile organization: {other.stderr[-500:]}")
            if name == "empty" and result.exit_code != 1 and other.exit_code == 1:
                if mode.name in REFUSES_EMPTY:
                    unused.discard(mode.name)
                else:
                    found.append(f"exit 1 with the empty organization: {other.stderr[-500:]}")
            # The text form of the org report prints its errors on stdout.
            if other.exit_code == 1 and not other.stderr.strip() and "ERROR" not in other.stdout:
                found.append(f"({name} organization) exit 1 without a message")
        problems += [f"[{output_format}] {problem}" for problem in dict.fromkeys(found)]
    assert not unused, (
        f"Nothing needs these entries of KNOWN_PLACEHOLDERS, TEXT_ONLY or REFUSES_EMPTY. Remove them: {unused}"
    )
    assert not problems, (
        f"{len(problems)} problems in the output of {mode.name!r}. Escape or blank the value in the writer, "
        "with the shared helper of that format:\n" + "\n".join(problems[:25])
    )


FILE_FORMATS = {name: suffix for suffix, name in reversed(EXTENSION_TO_FORMAT.items())}


def _tops(result: CliResult) -> list[str]:
    """The files and folders that the run put directly into its output folder."""
    return sorted({"/".join(name.split("/")[:2]) for name in result.written if name.startswith("out")})


@pytest.mark.parametrize("command", [("--batch",), ("--include-segments", "--inventory-summary")], ids=lambda c: c[-1])
def test_data_views_with_equal_names_do_not_overwrite_each_other(command, tmp_path):
    """CJA allows two data views with one name, and long names. Each one needs its own output file."""
    workspace = Workspace.create(tmp_path)
    ids = ["dv_twin_a", "dv_twin_b", "dv_twin_c"]
    org = healthy_org()
    for dv_id in ids:
        org.data_views.append(data_view(dv_id, "\u540d" * 300))
        org.metrics[dv_id], org.dimensions[dv_id] = org.metrics[DV_ID], org.dimensions[DV_ID]
    for output_format in FILE_FORMATS:
        options = (*command, "--format", output_format, "--output-dir")
        one = run_cli((*ids[:1], *options, f"out/one_{output_format}"), workspace, org=org)
        every = run_cli((*ids, *options, f"out/all_{output_format}"), workspace, org=org)
        files = [name for name in one.written if not is_log(name)]
        assert one.exit_code == 0 == every.exit_code, f"A long name breaks the run.\n{one.describe()}"
        expected = len(files) * len(ids)
        written = [name for name in every.written if not is_log(name)]
        assert len(written) == expected, (
            f"{len(ids)} data views with equal names must give {expected} files. Put the data view ID into the "
            f"file name.\n{every.describe()}"
        )
        assert not [problem for name in written for problem in file_name_problems(Path(name).name)], written


LAYOUTS = {"diff": ((), ("--side-by-side",), ("--group-by-field",))}
"""Run mode -> the options that give the text of the mode another layout."""


@pytest.mark.parametrize("mode", IN_PROCESS, ids=mode_ids(IN_PROCESS))
def test_a_report_in_a_file_has_no_terminal_codes(mode, tmp_path):
    """The screen gets color codes and a file gets plain text, for each command that can write its text to a file."""
    workspace = Workspace.create(tmp_path)
    problems = []
    env = {**NOTION_ENV, "NO_COLOR": "", "FORCE_COLOR": "1"}
    for option, layout, output_format in itertools.product(
        ("--output", "--diff-output"), LAYOUTS.get(mode.run_mode, ((),)), (None, "console", "markdown")
    ):
        if output_format and "--format" in mode.argv:
            continue
        command = [*mode.argv, option, "report.txt", *layout]
        command += ["--format", output_format] if output_format else []
        result = run_cli(command, workspace, org=healthy_org(), env=env, patches=[FakeNotion().patcher])
        assert "unrecognized arguments" not in result.stderr, f"The CLI has no {option} now. Use the new name here."
        for name, path in result.written.items():
            content = path.read_bytes()
            if not content.startswith(b"PK") and ANSI_CODE.search(content.decode("utf-8", "replace")):  # Not in a zip
                problems.append(f"{' '.join(command)} writes them to {name}")
    assert not problems, "Remove the color codes before the text goes into a file:\n" + "\n".join(problems)


def _component_ids(result: CliResult, output_format: str) -> list[list[str]]:
    """The IDs in each cell of the column "Component IDs" of the quality issues, and the note at the end of a cell."""
    name = next(
        name for name in result.written if name.endswith({"excel": ".xlsx", "csv": "data_quality.csv"}[output_format])
    )
    options = {"sheet_name": "Data Quality", "header": None} if output_format == "excel" else {"header": None}
    read = pd.read_excel if output_format == "excel" else pd.read_csv
    rows = read(result.written[name], **options).fillna("").astype(str).to_numpy().tolist()
    header = next(index for index, row in enumerate(rows) if "Component IDs" in row)
    column = rows[header].index("Component IDs")
    return [row[column].split(", ") for row in rows[header + 1 :] if row[column]]


def test_a_long_quality_issue_shows_that_it_is_cut_and_keeps_its_short_facts(tmp_path):
    """An issue can list more components than a cell or a Notion block can hold."""
    org = _hostile()
    workspace = Workspace.create(tmp_path)
    known = {str(row["id"]) for table in (org.metrics, org.dimensions) for row in table[DV_ID]}
    results = {}
    for name in ("json", "excel", "csv"):
        results[name] = run_cli((DV_ID, "--format", name, "--output-dir", name), workspace, org=org)
        assert results[name].exit_code == 0, results[name].describe()
    report = json.loads(
        next(
            iter(results["json"].written[name] for name in results["json"].written if name.endswith(".json"))
        ).read_text("utf-8")
    )
    issues = report["data_quality"]
    assert max(len(", ".join(issue["Component IDs"])) for issue in issues) > 32_767, "No issue is too long for Excel."

    for name in ("excel", "csv"):
        for pieces, issue in zip(
            _component_ids(results[name], name), [i for i in issues if i["Component IDs"]], strict=True
        ):
            left_out = re.search(r"\+(\d+) more", pieces[-1])
            shown = pieces[:-1] if left_out else pieces
            assert known.issuperset(shown), f"{name} cuts in the middle of an ID: {pieces[-1][-80:]!r}"
            total = len(shown) + (int(left_out[1]) if left_out else 0)
            assert total == len(issue["Component IDs"]), f"{name} names {total} of {len(issue['Component IDs'])} IDs."

    notion = FakeNotion()
    argv = (DV_ID, "--format", "notion")
    result = run_cli(argv, workspace, org=org, env=NOTION_ENV, patches=[notion.patcher])
    assert result.exit_code == 0, result.describe()
    cells = notion.cells()
    for issue in issues:
        facts = [
            f"{key}: {value}"
            for key, value in issue.items()
            if value not in (None, "", 0, [])
            and len(str(value)) < 200
            and key not in ("Severity", "Item Name", "Details", "Component IDs")
        ]
        blocks = [
            cell for cell in cells if cell.startswith(f"[{issue['Severity']}]") and f"Issue: {issue['Issue']}" in cell
        ]
        assert any(all(fact in block for fact in facts) for block in blocks), (
            f"No Notion block has all of {facts}. Write the short facts first and the long lists last."
        )
    whole = [cell for cell in cells if len(cell) >= MAX_TEXT and not cell.endswith(CUT_MARKS)]
    assert not whole, f"Notion cuts these without a sign: {[cell[-80:] for cell in whole]}"


FOREIGN_FILE = "notes_of_the_user.txt"

RERUNS = {
    "sdr": (DV_ID, "--include-all-inventory", "--output-dir", "{folder}"),
    "org_report": ("--org-report", "--include-names", "--include-metadata", "--output", "{file}"),
    "diff": ("--diff", DV_ID, DV_ID_2, "--diff-output", "{file}"),
}


NAME_WITH_SIGNS = "Shop: A/B & 100%"
"""A file name cannot hold this name, so a report that shows the name of the file shows a wrong name."""


def _rich_org() -> FakeOrg:
    """Enough data for every optional file: a data view that fails, a duplicate, and names that break the rules."""
    org = healthy_org()
    org.data_views[0]["name"] = NAME_WITH_SIGNS
    org.metrics[DV_ID] += [component("metrics", "old_orders_test", None), component("metrics", "twin", "Orders")]
    org.data_views += [data_view("dv_broken", "Broken"), data_view("dv_copy", "Copy")]
    org.metrics["dv_copy"], org.dimensions["dv_copy"] = org.metrics[DV_ID], org.dimensions[DV_ID]
    return org


def _without_times(text: str) -> str:
    """*text* without times, durations and checksums."""
    return re.sub(r"\d{4}-\d\d-\d\d[T ][\d:.+Z-]+( [A-Z]{2,4})?|\b\d+\.\d+s?\b|\b[0-9a-f]{64}\b", "#", text)


def _poor_org(data_views: int) -> FakeOrg:
    """Data views with almost nothing. Reports about them need fewer files and rows."""
    org = healthy_org()
    org.data_views[0]["name"] = NAME_WITH_SIGNS
    org.data_views = org.data_views[:data_views]
    for table in (org.metrics, org.dimensions):
        for dv_id in table:
            table[dv_id] = [row for row in table[dv_id] if "fieldDefinition" not in row][:1]
    org.calculated_metrics, org.segments = [], []
    return org


@pytest.mark.parametrize("name", RERUNS)
def test_second_run_leaves_nothing_of_the_first(name, tmp_path):
    """The same command in the same place shows the new state only, and the run summary describes the real files."""
    workspace = Workspace.create(tmp_path)
    for output_format in ("all", *FILE_FORMATS):
        suffix = FILE_FORMATS.get(output_format, ".json")

        def run(place: str, org: FakeOrg) -> tuple[CliResult, dict[str, str]]:
            argv = [
                argument.replace("{folder}", place).replace("{file}", f"{place}/report{suffix}")
                for argument in RERUNS[name]
            ]
            summary = workspace.root / "run_summary.json"
            argv += ["--format", output_format, "--run-summary-json", str(summary)]
            result = run_cli(argv, workspace, org=org, env={"NO_COLOR": "", "FORCE_COLOR": "1"})
            assert result.exit_code in (0, 2), result.describe()
            root = workspace.root / place
            files = {path for path in root.rglob("*") if path.is_file() and path.name != FOREIGN_FILE}
            documents = {str(path.relative_to(root)): read_document(path) for path in files}
            problems = [
                f"{key} {text}" for key, item in documents.items() for text in [*item.problems, *text_problems(item)]
            ]
            assert not problems, f"{result.command} wrote broken files:\n" + "\n".join(problems)
            for row in json.loads(summary.read_text(encoding="utf-8"))["results"]:
                paths = [workspace.root / path for path in row["output_files"]]
                named = {file for path in paths for file in (path.rglob("*") if path.is_dir() else [path])}
                assert {file for file in named if file.name != FOREIGN_FILE} == files, (
                    f"{result.command}: output_files in the run summary must name every file of the run.\n{row}"
                )
                assert row["output_file"] in row["output_files"], row
                if name == "sdr":
                    assert row["data_view_name"] == NAME_WITH_SIGNS, f"The run summary shows another name: {row}"
                size = sum(file.stat().st_size for file in files)
                assert row["file_size_bytes"] == size, f"{result.command} reports {row['file_size_bytes']}, not {size}"
            return result, {key: _without_times(document.text) for key, document in documents.items()}

        run(f"out/{output_format}_twice", _rich_org())
        folders = [path for path in (workspace.root / f"out/{output_format}_twice").rglob("*") if path.is_dir()]
        for folder in folders:
            (folder / FOREIGN_FILE).write_text("A file of the user.", encoding="utf-8")
        poor = _poor_org(data_views=2 if name == "diff" else 1)
        again, second = run(f"out/{output_format}_twice", poor)
        _, fresh = run(f"out/{output_format}_fresh", poor)
        for folder in folders:
            assert (folder / FOREIGN_FILE).exists(), f"{again.command} removed a file that this tool did not write."
        assert set(second) == set(fresh), (
            f"{again.command} left {sorted(set(second) - set(fresh))} of an earlier run in the folder. "
            "Remove the files that this tool wrote before and does not write now."
        )
        for key, text in second.items():
            assert text == fresh[key], f"{again.command}: {key} differs from the same run in a new folder"

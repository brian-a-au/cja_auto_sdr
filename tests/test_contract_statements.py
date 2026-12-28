"""What a run says about its own result must be true: its counts, labels, file names and advice.

Each test compares a sentence, a summary or a label with the full data behind it, or with
the same statement of another run. The numbers of items are larger than any list that is
cut for the reader, so a count of a cut list is seen.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pandas as pd
import pytest
from pandas.io.formats.excel import ExcelFormatter

from cja_auto_sdr.org.writers import excel as excel_writer
from tests.contract_harness import (
    DV_ID,
    DV_ID_2,
    MODES,
    CliResult,
    FakeOrg,
    Workspace,
    component,
    data_view,
    healthy_org,
    mode_ids,
    run_cli,
)
from tests.contract_notion import NOTION_ENV, FakeNotion
from tests.contract_oracles import is_log, output_formats, printed_text, read_document
from tests.contract_run_oracles import zero_problems
from tests.test_contract_parity import ORG_RENDERERS, _render

SUMMARY = "run.json"
NEW_SUMMARY = ("--run-summary-json", SUMMARY)


def _summary(result: CliResult) -> dict[str, Any]:
    path = next((path for name, path in result.written.items() if Path(name).name == SUMMARY), None)
    assert path, result.describe()
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Files and counts of the run summary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("output_format", [name for name in output_formats() if name not in ("console", "notion")])
def test_a_run_names_the_files_that_it_wrote_and_counts_its_items(output_format, tmp_path):
    """The run summary and the console name each file, and nothing that is not there."""
    org = healthy_org()
    workspace = Workspace.create(tmp_path)
    argv = ("--batch", DV_ID, DV_ID_2, "--include-all-inventory", "--format", output_format, "--output-dir", "out")
    result = run_cli((*argv, *NEW_SUMMARY), workspace, org=org)
    written = {path for name, path in result.written.items() if not is_log(name) and path.name != SUMMARY}
    named: set[Path] = set()
    for entry in _summary(result)["results"]:
        files = [workspace.root / name for name in entry["output_files"]]
        assert entry["output_file"] in entry["output_files"], "output_file is one of the files."
        inside = [path for file in files for path in (file.rglob("*") if file.is_dir() else [file]) if path.is_file()]
        assert len(inside) == len(set(inside)), f"A file is named two times: {files}"
        assert entry["file_size_bytes"] == sum(path.stat().st_size for path in inside if path.exists())
        named.update(inside)
        dv_id = entry["data_view_id"]
        expected = {
            "metrics_count": len(org.metrics[dv_id]),
            "dimensions_count": len(org.dimensions[dv_id]),
            "segments_count": sum(row["dataId"] == dv_id for row in org.segments),
            "calculated_metrics_count": sum(row["dataId"] == dv_id for row in org.calculated_metrics),
            "derived_fields_count": sum(row["sourceFieldType"] == "derived" for row in org.dimensions[dv_id]),
        }
        assert {key: entry[key] for key in expected} == expected
    assert named == written, (
        f"The run summary names other files than the run wrote with --format {output_format}. Return the path from the "
        f"writer. Not named: {sorted(written - named)}. Not written: {sorted(named - written)}"
    )
    single = run_cli((DV_ID, "--format", output_format, "--output-dir", "single"), Workspace.create(tmp_path / "s"))
    printed = re.findall(r"^ +(?:Output: |- )(\S.*)$", single.stdout, re.MULTILINE)
    missing = [name for name in printed if not (tmp_path / "s" / "work" / name).exists()]
    assert printed and not missing, f"The console names files that do not exist: {missing}\n{single.describe()}"


# ---------------------------------------------------------------------------
# Parts that are not known
# ---------------------------------------------------------------------------

PARTS = {
    "metrics": "metrics",
    "dimensions": "dimensions",
    "calculatedmetrics": "calculated metrics",
    "segments": "segments",
}
"""Last part of an endpoint -> the word for its items."""


def _statements(result: CliResult, notion: FakeNotion) -> dict[str, str]:
    """Each output as text in which a name and its value are on one line, so that a count can be found."""
    texts = {"console": printed_text(result.stdout)}
    for name, path in result.written.items():
        if is_log(name) or path.name == SUMMARY:
            continue
        document = read_document(path)
        if isinstance(document.data, dict) and path.suffix == ".xlsx":
            rows = [row for sheet in document.data.values() for row in sheet]
            texts[name] = "\n".join(": ".join(str(cell) for cell in row if cell is not None) for row in rows)
        elif path.suffix in (".json", ".md"):
            texts[name] = path.read_text(encoding="utf-8")
        elif path.suffix == ".csv":
            texts[name] = "\n".join(": ".join(row) for row in document.data)
        else:
            texts[name] = "\n".join(document.cells)
    rows = [page["properties"] for page in notion.pages.values() if "Data View ID" in page.get("properties", {})]
    texts["the Notion registry row"] = "\n".join(
        f"{name}: {value['number']}" for row in rows for name, value in row.items() if "number" in value
    )
    return texts


def _known(name: str) -> str:
    return re.sub(r"\d{8}_\d{6}", "TIME", name)


@pytest.mark.parametrize("endpoint", PARTS)
def test_a_part_that_failed_or_was_left_out_is_never_zero(endpoint, tmp_path):
    """The console, each file and the Notion row say that a part is missing. None of them says 0."""
    kind = PARTS[endpoint]
    base = (DV_ID, "--include-all-inventory", "--allow-partial", "--notion-create-database", *NEW_SUMMARY)
    failing = healthy_org().fail(rf"/{endpoint}$", status=500, body={"message": "the service said no"})
    problems = []
    for output_format in ("all", "notion"):
        outcomes = []
        for name, org in (("healthy", healthy_org()), ("failing", failing)):
            notion = FakeNotion()
            workspace = Workspace.create(tmp_path / f"{output_format}_{name}")
            result = run_cli(
                (*base, "--format", output_format), workspace, org=org, env=NOTION_ENV, patches=[notion.patcher]
            )
            outcomes.append((result, {_known(key): text for key, text in _statements(result, notion).items()}))
        (healthy, before), (broken, after) = outcomes
        for name, text in after.items():
            # Each output is judged as if it were the stream of a run of its own.
            found = zero_problems(replace(broken, stdout=text), replace(healthy, stdout=before.get(name, "")), kind)
            problems += [f"{name}: {problem}" for problem in found]
        entry = _summary(broken)["results"][0]
        stated = json.dumps(
            [entry["partial_reasons"], [k for k, v in entry["inventory_statuses"].items() if v != "completed"]]
        )
        if endpoint.removesuffix("metrics") not in stated:
            problems.append(f"run summary: neither partial_reasons nor inventory_statuses names the {kind}")
        silent = [
            name
            for name, text in after.items()
            if name.endswith(("SDR.json", ".md", ".xlsx", ".html", "metadata.csv"))
            and not re.search(r"(?i)partial output|inventory status\W+failed", text)
        ]
        problems += [f"{name}: does not say that a part of the data is missing" for name in silent]
    assert not problems, (
        "A reader takes 0 for a fact. Carry the status of each part from the fetch to the writer, and show "
        "'unavailable' for a part that failed.\n" + "\n".join(problems)
    )


NOTION_RUNS: dict[str, tuple[tuple[str, ...], str | None, set[str]]] = {
    "plain": ((), None, {"Metrics", "Dimensions"}),
    "inventories": (("--include-all-inventory",), None, {"Metrics", "Dimensions", "Segments", "Calculated Metrics"}),
    "metrics only": (("--metrics-only",), None, {"Metrics"}),
    "dimensions only": (("--dimensions-only",), None, {"Dimensions"}),
    "inventory only": (("--include-segments", "--inventory-only"), None, {"Segments"}),
    "segments fail": (("--include-all-inventory",), "segments", {"Metrics", "Dimensions", "Calculated Metrics"}),
}
"""Name of a run -> (options, the endpoint that fails, the sections whose number the run knows)."""


@pytest.mark.parametrize("empty", [False, True], ids=["with segments", "without segments"])
@pytest.mark.parametrize("name", NOTION_RUNS)
def test_the_notion_row_holds_only_numbers_that_the_run_knows(name, empty, tmp_path):
    """A number that the run did not measure stays out of the row, so that an older one is not lost."""
    options, broken, measured = NOTION_RUNS[name]
    org = healthy_org()
    if empty:
        org.segments, org.calculated_metrics = [], []
    counts = {
        "Metrics": len(org.metrics[DV_ID]),
        "Dimensions": len(org.dimensions[DV_ID]),
        "Segments": sum(row["dataId"] == DV_ID for row in org.segments),
        "Calculated Metrics": sum(row["dataId"] == DV_ID for row in org.calculated_metrics),
    }
    org = org.fail(rf"/{broken}$", status=500, body={"message": "no"}) if broken else org
    notion = FakeNotion()
    argv = (DV_ID, "--format", "notion", "--notion-create-database", *options)
    result = run_cli(argv, Workspace.create(tmp_path), org=org, env=NOTION_ENV, patches=[notion.patcher])
    rows = [page["properties"] for page in notion.pages.values() if "Data View ID" in page["properties"]]
    assert len(rows) == 1, result.describe()
    shown = {section: rows[0].get(f"{section} Count", {}).get("number") for section in counts}
    expected = {section: count if section in measured else None for section, count in counts.items()}
    assert shown == expected, (
        f"The run {name!r} knows the numbers of {sorted(measured)}. Read them from the Coverage sheet, where a part "
        "that was not fetched has no number, and not from the length of a table."
    )


# ---------------------------------------------------------------------------
# Counts in sentences
# ---------------------------------------------------------------------------

MANY = 13
"""More data views than any list of an advisory or of a report shows. The lists end after 10, 5 or 3."""


def _large_org(extra: int) -> FakeOrg:
    """*MANY* data views that all have the same problems. *extra* adds components, so that all of them drift."""
    org = FakeOrg()
    shared = [component("metrics", f"shared_{number}", f"Shared {number}") for number in range(8)]
    for number in range(MANY):
        dv_id = f"dv_many_{number:02d}"
        org.data_views.append(
            data_view(dv_id, f"Many {number:02d}", description="", modifiedDate="2020-01-01T00:00:00Z")
        )
        own = [component("metrics", f"only_{number}_{part}", "Only") for part in range(extra)]
        org.metrics[dv_id] = [*shared, *own]
        org.dimensions[dv_id] = [component("dimensions", "page", "Page")]
    return org


def test_every_sentence_counts_the_full_data(tmp_path):
    """A sentence like "13 data view(s)" counts all of them, also when the list next to it is cut."""
    workspace = Workspace.create(tmp_path)
    argv = (
        "--org-report",
        "--include-metadata",
        "--flag-stale",
        "--trending-window",
        "3",
        "--overlap-threshold",
        "0.5",
    )
    for extra in range(2):
        result = run_cli((*argv, "--format", "all", "--output-dir", str(extra)), workspace, org=_large_org(extra))
    allowed = {"data view": MANY, "data view pair": MANY * (MANY - 1) // 2}
    sentence = re.compile(r"\b([\d,]+) (data view(?: pair)?)(?:s|\(s\))", re.IGNORECASE)
    texts = {"console": result.stdout} | {
        name: read_document(path).text for name, path in result.written.items() if not is_log(name)
    }
    report = json.loads(next(path for name, path in result.written.items() if name.endswith(".json")).read_text())
    kinds = {finding["type"] for finding in report["advisories"]["findings"]}
    assert {"drift_activity", "high_overlap", "metadata_hygiene"} <= kinds, f"The sample gives only {kinds}."
    wrong = [
        f"{name}: {match.group()!r}, the data has {allowed[match[2].lower()]}"
        for name, text in texts.items()
        for match in sentence.finditer(text)
        if int(match[1].replace(",", "")) != allowed[match[2].lower()]
    ]
    assert not wrong, "Count the full data and not the list that is cut for the reader.\n" + "\n".join(wrong[:20])


PERCENT_CUT = re.compile(
    r"(?:(\d+(?:\.\d+)?)%\+|>= ?(\d+(?:\.\d+)?)%|threshold of (\d+(?:\.\d+)?)%|(\d+(?:\.\d+)?)% or more)"
)


def test_a_percent_label_never_overstates_the_cut(rich_org_report_result, tmp_path, capsys):
    """A component below the printed percent is not in the group, and one at the printed percent is."""
    from cja_auto_sdr.core.advisory_builders import build_org_report_advisories

    chance = random.Random(78)
    problems = []
    thresholds = [0.26, 0.29, 0.57, 0.566, 0.996, *(round(chance.uniform(0.27, 0.9), 3) for _ in range(5))]
    for number, threshold in enumerate(thresholds):
        parameters = replace(
            rich_org_report_result.parameters,
            core_threshold=threshold,
            core_min_count=None,
            overlap_threshold=threshold,
        )
        result = replace(rich_org_report_result, parameters=parameters)
        messages = [finding.message for finding in build_org_report_advisories(result).findings]
        texts = {"advisories": "\n".join(messages)}
        for name in ("console", "html", "markdown"):
            folder = tmp_path / f"{name}{number}"
            folder.mkdir()
            texts[name] = _render(ORG_RENDERERS[name], result, folder, config=parameters) + capsys.readouterr().out
        for name, text in texts.items():
            matches = PERCENT_CUT.finditer(text.replace("&gt;", ">"))
            cuts = [float(next(filter(None, match.groups()))) for match in matches]
            wrong = [cut for cut in cuts if cut > round(threshold * 100, 9) and cut != 25]
            bands = [int(upper) for upper in re.findall(r"25-(\d+)%", text)]
            wrong += [upper for upper in bands if not 25 < upper < threshold * 100 + 1e-9]
            if wrong or not (cuts or name == "advisories"):
                problems.append(f"{name} says {wrong} for the threshold {threshold}")
    assert not problems, "Use threshold_percent() for a cut, which rounds down.\n" + "\n".join(problems)


# ---------------------------------------------------------------------------
# Statements about the two sides of a diff
# ---------------------------------------------------------------------------

DIFF_MODES = [mode for mode in MODES if mode.run_mode in ("diff", "diff_snapshot", "compare_snapshots")]


def _diff_json(argv: tuple[str, ...], workspace: Workspace, org: FakeOrg) -> dict[str, Any]:
    result = run_cli((*argv, "--format", "json", "--output-dir", "diff", "--quiet"), workspace, org=org)
    path = next(path for name, path in result.written.items() if name.endswith(".json"))
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("mode", DIFF_MODES, ids=mode_ids(DIFF_MODES))
def test_a_side_of_a_diff_keeps_its_label_when_the_diff_is_reversed(mode, tmp_path):
    org = healthy_org()
    org.data_views[0]["name"] = "The live side"
    workspace = Workspace.create(tmp_path)
    if mode.run_mode == "compare_snapshots":  # The label of a snapshot is its name and its date.
        stored = json.loads(workspace.make_snapshot_2().read_text(encoding="utf-8"))
        workspace.make_snapshot_2().write_text(json.dumps(stored | {"data_view_name": "Second"}), encoding="utf-8")
    normal = _diff_json(mode.argv, workspace, org)
    reverse = _diff_json((*mode.argv, "--reverse-diff"), workspace, org)
    sides = [
        [(data["metadata"][f"{side}_label"], data[side]["name"]) for side in ("source", "target")]
        for data in (normal, reverse)
    ]
    assert sides[0][0] != sides[0][1], "The sample needs two sides that differ."
    if mode.run_mode == "diff":  # The labels are the two words "Source" and "Target". They name the place.
        sides = [[name for _, name in pair] for pair in sides]
    assert sides[1] == sides[0][::-1], (
        "--reverse-diff swaps the two sides. Swap the default labels with them, so that each side keeps its own."
        f"\nnormal: {sides[0]}\nreversed: {sides[1]}"
    )


@pytest.mark.parametrize("kind", ["added", "removed", "modified", "unchanged"])
def test_a_filtered_diff_makes_no_new_claim(kind, tmp_path):
    """``--show-only`` hides items. A finding that only the filtered run has is made of what is hidden."""
    workspace = Workspace.create(tmp_path)
    for argv in (("{snapshot_2}", "{snapshot}"), ("{snapshot}", "{snapshot_2}")):
        findings = []
        for options in ((), ("--show-only", kind)):
            data = _diff_json(("--compare-snapshots", *argv, *options), workspace, healthy_org())
            findings.append({finding["type"] for finding in data["advisories"]["findings"]})
        assert findings[1] <= findings[0], (
            f"With --show-only {kind} the diff claims {findings[1] - findings[0]}, and the full diff does not. "
            "Build a finding about all changes only when nothing is hidden."
        )


# ---------------------------------------------------------------------------
# Discovery filters
# ---------------------------------------------------------------------------

LISTS = [mode for mode in MODES if mode.name.startswith("list_") and mode.run_mode == "discovery"]


def _leaves(value: Any) -> list[tuple[str, Any]]:
    """Each key with its value, at any depth."""
    if isinstance(value, dict):
        return [
            pair
            for key, item in value.items()
            for pair in ([(key, item)] if not isinstance(item, (dict, list)) else [(key, None), *_leaves(item)])
        ]
    if isinstance(value, list):
        return [pair for item in value for pair in _leaves(item)]
    return []


@pytest.mark.parametrize("mode", LISTS, ids=mode_ids(LISTS))
def test_a_filter_sees_the_values_and_not_the_keys(mode, tmp_path):
    """``^`` and ``$`` match one value, and the name of a JSON key matches nothing."""
    org = healthy_org()
    org.connections.append({**org.connections[0], "id": "dg_other", "name": "Other", "dataSets": []})
    workspace = Workspace.create(tmp_path)

    def rows(*options: str) -> list[dict[str, Any]]:
        result = run_cli((*mode.argv, "--format", "json", "--output", "-", *options), workspace, org=org)
        assert result.exit_code == 0, result.describe()
        return next(value for value in json.loads(result.stdout).values() if isinstance(value, list))

    everything = rows()
    pairs = _leaves(everything)
    values = " ".join(str(value) for _, value in pairs).casefold()
    keys = sorted({key for key, _ in pairs if key.casefold() not in values})
    assert keys, "The sample needs a key that is in no value."
    kept = rows("--exclude", "|".join(map(re.escape, keys)))
    assert kept == everything, f"--exclude with the names of keys drops rows. Match the values only. Keys: {keys}"
    one_of_each = {key: value for key, value in pairs if key in ("id", "name") and value}
    for key, value in one_of_each.items():
        found = rows("--filter", f"^{re.escape(value)}$")
        assert found and all(value in json.dumps(row, ensure_ascii=False) for row in found), (
            f"--filter '^{value}$' does not find the row with this value in {key}. Match each value on its own."
        )


# ---------------------------------------------------------------------------
# The number of rows in a sheet
# ---------------------------------------------------------------------------


def test_a_table_that_is_longer_than_a_sheet_ends_with_a_note(tmp_path):
    """A table of pairs grows with the square of the data views. pandas refuses it, and the whole report is lost.

    The limit is the number of components here, so that only a table that grows faster can reach it.
    """
    org = _large_org(6)
    components = {row["id"] for table in (org.metrics, org.dimensions) for rows in table.values() for row in rows}
    limit = len(components)
    patches = [
        lambda: patch.object(ExcelFormatter, "max_rows", limit + 1),  # The first row is the header.
        lambda: patch.object(excel_writer, "_MAX_SHEET_DATA_ROWS", limit),
    ]
    argv = ("--org-report", "--include-drift", "--overlap-threshold", "0.1", "--format", "excel", "--output-dir", "out")
    result = run_cli(argv, Workspace.create(tmp_path), org=org, patches=patches)
    assert result.exit_code == 0, (
        "A sheet has more rows than Excel allows. Cut the table at the limit and write how many rows are left out.\n"
        + result.describe()
    )
    book = next(path for name, path in result.written.items() if name.endswith(".xlsx"))
    pairs = pd.read_excel(book, sheet_name="Drift Details")
    assert len(pairs) == limit, "The sample has too few pairs, so this test checks nothing."
    assert "more rows" in str(pairs.iloc[-1, 0]), "The table is cut, and its last row does not say so."

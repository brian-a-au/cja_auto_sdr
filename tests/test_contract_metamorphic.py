"""Two runs that must agree are compared with each other, so no test needs a list of right answers.

The same data gives the same output, whatever the hash seed, the order of the API rows and
the state of a cache are. A filter leaves nothing of what it filters. The two sides of a
diff can change places. A value that a snapshot stores is a value that a diff can see.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.diff.models import ChangeType, DataViewSnapshot, DiffResult
from tests.contract_harness import (
    DV_ID,
    DV_ID_2,
    FakeOrg,
    Workspace,
    component,
    data_view,
    healthy_org,
    run_cli,
    subprocess_environment,
)
from tests.contract_notion import NOTION_ENV, FakeNotion
from tests.contract_oracles import MARKER, Markers, is_log, read_document, read_text, single_formats
from tests.test_contract_outputs import _without_times

QUIET = logging.getLogger("contract_metamorphic")
QUIET.addHandler(logging.NullHandler())
QUIET.propagate = False


def _wide_org() -> FakeOrg:
    """Many equal scores, shared components and quality issues, so that each unordered loop has a tie to break."""
    org = healthy_org()
    for number in range(4):
        dv_id = f"dv_tie_{number}"
        org.data_views.append(data_view(dv_id, f"Tie {number}"))
        org.metrics[dv_id] = [component("metrics", f"tie_{index}", f"Tie {index % 5}") for index in range(12)]
        org.dimensions[dv_id] = [component("variables", f"old_{index}", None) for index in range(12)]
    org.metrics[DV_ID] = [*org.metrics[DV_ID], *org.metrics["dv_tie_0"]]
    org.dimensions[DV_ID] = [*org.dimensions[DV_ID], *org.dimensions["dv_tie_0"]]
    return org


REPORTS = {
    "sdr": (DV_ID, "--include-all-inventory", "--output-dir", "{folder}"),
    "org": (
        *("--org-report", "--include-names", "--include-metadata", "--include-drift", "--audit-naming"),
        *("--flag-stale", "--owner-summary", "--duplicate-threshold", "1", "--output-dir", "{folder}"),
    ),
    "diff": ("--diff", DV_ID, DV_ID_2, "--output-dir", "{folder}"),
}


def _clean(text: str) -> list[str]:
    """The lines of *text* without times, also those in file names and in the lines of the log."""
    return re.sub(r"_\d{8}_\d{6}|#,\d{3} -", "#", _without_times(text)).split("\n")


def _report(name: str, folder: str, workspace: Workspace, org: FakeOrg, *extra: str) -> dict[str, list[str]]:
    """Run a report in all its formats. Return the lines of each output without times."""
    argv = [argument.replace("{folder}", folder) for argument in REPORTS[name]]
    result = run_cli([*argv, "--format", "all", *extra], workspace, org=org)
    assert result.exit_code in (0, 2), result.describe()
    documents = {
        path.name if path.suffix != ".csv" else f"{path.stem}.csv": read_document(path)
        for key, path in result.written.items()
        if key.startswith(folder) and not is_log(key)
    }
    documents["standard output"] = read_text("standard output", result.stdout)
    return {
        _clean(name)[0]: _clean(document.text.replace(str(workspace.root), "").replace(folder, ""))
        for name, document in documents.items()
    }


def write_reports(folder: str) -> None:
    """The part of the hash seed test that runs in a new process."""
    workspace = Workspace.create(Path(folder))
    reports = {name: _report(name, f"out/{name}", workspace, _wide_org()) for name in REPORTS}
    (Path(folder) / "reports.json").write_text(json.dumps(reports), encoding="utf-8")


def _first_difference(one: list[str], two: list[str]) -> str:
    pairs = zip(one, two, strict=False)
    return next((f"{a[:200]!r} and {b[:200]!r}" for a, b in pairs if a != b), f"{len(one)} and {len(two)} lines")


def test_the_hash_seed_changes_nothing(tmp_path):
    """Python gives a set a new order in each process. A report that loops over a set changes from run to run."""
    processes = []
    for seed in ("1", "2"):
        folder = tmp_path / seed
        environment = subprocess_environment(Workspace.create(folder / "setup"), healthy_org())
        code = f"from tests.test_contract_metamorphic import write_reports; write_reports({str(folder)!r})"
        environment["PYTHONHASHSEED"] = seed
        processes.append(subprocess.Popen([sys.executable, "-c", code], env=environment, stderr=subprocess.PIPE))
    for process in processes:
        _, errors = process.communicate(timeout=240)
        assert process.returncode == 0, errors.decode()[-3000:]
    first, second = (json.loads((tmp_path / seed / "reports.json").read_text(encoding="utf-8")) for seed in ("1", "2"))
    problems = []
    for name in REPORTS:
        assert set(first[name]) == set(second[name])
        problems += [
            f"{name}, {output}: {_first_difference(lines, second[name][output])}"
            for output, lines in first[name].items()
            if lines != second[name][output]
        ]
    assert not problems, "Sort the set before the loop. Two runs with the same data differ in\n" + "\n".join(problems)


@pytest.mark.parametrize("name", REPORTS)
def test_the_order_of_the_api_rows_changes_no_value(name, tmp_path):
    """The API gives no order. Rows may move in a report, but no value may appear, disappear or change."""
    org = _wide_org()
    turned = copy.deepcopy(org)
    for rows in (turned.data_views, turned.calculated_metrics, turned.segments):
        rows.reverse()
    for table in (turned.metrics, turned.dimensions):
        for rows in table.values():
            rows.reverse()
    workspace = Workspace.create(tmp_path)
    one, two = _report(name, "out/one", workspace, org), _report(name, "out/two", workspace, turned)
    assert set(one) == set(two)
    problems = []
    for output, lines in one.items():
        left, right = (
            Counter(" ".join(sorted(re.split(r"[\s,;]+", line))) for line in side) for side in (lines, two[output])
        )
        if left != right:
            problems.append(f"{output}: {list((left - right).items())[:4]} and {list((right - left).items())[:4]}")
    assert not problems, "The order of the API rows changes these values:\n" + "\n".join(problems)


# ---------------------------------------------------------------------------
# Caches
# ---------------------------------------------------------------------------


def _org_switches() -> list[str]:
    """Every option of the org report that is only on or off, from the parser."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True)
    group = next(group for group in parser._action_groups if group.title == "Org-Wide Analysis")
    modes = {"--org-report"}
    return [
        action.option_strings[-1]
        for action in group._group_actions
        if action.nargs == 0 and not modes & {*action.option_strings} and "snapshots" not in action.option_strings[-1]
    ]


def test_an_org_report_from_the_cache_equals_a_fresh_one(tmp_path):
    """The cache holds the data of a plain run. A later run with other options must not miss what they need."""
    workspace = Workspace.create(tmp_path)
    org = _wide_org()
    problems = []
    switches = [name for name in _org_switches() if "cache" not in name]
    assert len(switches) > 10, switches
    for switch in switches:
        # The cache is filled without the option, and then used with it.
        run_cli(("--org-report", "--use-cache", "--refresh-cache", "--org-stats"), workspace, org=org)
        outputs = []
        for cache in ((), ("--use-cache",)):
            result = run_cli(("--org-report", "--format", "json", "--output", "-", switch, *cache), workspace, org=org)
            outputs.append(_without_times(result.stdout).replace('"use_cache": true', '"use_cache": false').split("\n"))
        if outputs[0] != outputs[1]:
            problems.append(f"{switch}: {_first_difference(*outputs)}")
    assert not problems, (
        "With --use-cache the report differs from a fresh one. Put what the option needs into the cache entry, or "
        "read the data again when the entry does not have it.\n" + "\n".join(problems)
    )


def test_a_quality_check_from_the_cache_equals_a_fresh_one(tmp_path):
    """The result of a check may be used again only for the same data and the same data view."""
    workspace = Workspace.create(tmp_path)
    org = _wide_org()
    ids = [row["id"] for row in org.data_views]
    issues = []
    for number, cache in enumerate(((), ("--enable-cache",), ("--enable-cache", "--shared-cache"))):
        report = workspace.root / f"issues_{number}.json"
        argv = ("--batch", *ids, "--quality-report", "json", "--output", str(report), "--workers", "1")
        result = run_cli((*argv, *cache), workspace, org=org)
        assert report.exists(), result.describe()
        issues.append(_without_times(report.read_text(encoding="utf-8")))
    assert issues[0] == issues[1] == issues[2], "The validation cache gives another result than a fresh check."


# ---------------------------------------------------------------------------
# Two ways to the same Notion page
# ---------------------------------------------------------------------------


def test_a_notion_page_from_a_json_file_equals_a_direct_one(tmp_path):
    """``--push-to-notion`` builds the page from the JSON output, so each part of the page must be read from there.

    The run has no inventories: their tables have the columns of the JSON output in a pushed page.
    """
    workspace = Workspace.create(tmp_path)
    org = healthy_org()
    pages = []
    run_cli((DV_ID, "--format", "json", "--output", "sdr.json"), workspace, org=org)
    for argv in ((DV_ID, "--format", "notion"), ("--push-to-notion", "sdr.json")):
        notion = FakeNotion()
        folder = f"out_{len(pages)}"
        result = run_cli((*argv, "--output-dir", folder), workspace, org=org, env=NOTION_ENV, patches=[notion.patcher])
        assert result.exit_code == 0, result.describe()
        pages.append(Counter(line for cell in notion.cells() for line in _clean(cell)))
    direct, pushed = pages
    assert direct == pushed, (
        "The page from the JSON file differs from the page of a direct run. Read the missing part in "
        f"_push_to_notion_from_json.\nOnly direct: {direct - pushed}\nOnly from JSON: {pushed - direct}"
    )


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

FILTERED = {
    "sdr": (DV_ID, "--output-dir", "out", "--format", "all"),
    "quality_report": (DV_ID, "--quality-report", "json", "--output", "-"),
    "batch": ("--batch", DV_ID, DV_ID_2, "--output-dir", "out", "--format", "all"),
    "diff": ("--diff", DV_ID, DV_ID_2, "--output-dir", "out", "--format", "all"),
}


READS_BOTH_FAMILIES = {"diff": "Both sides are full snapshots, and a snapshot needs all components."}
"""Commands that fail when the hidden family cannot be read -> the reason."""


@pytest.mark.parametrize(("option", "hidden"), [("--metrics-only", "dimensions"), ("--dimensions-only", "metrics")])
@pytest.mark.parametrize("name", FILTERED)
def test_a_filter_leaves_nothing_of_the_other_family(name, option, hidden, tmp_path):
    """The hidden family shows in no file, message or verdict, also when it is damaged or cannot be read."""
    markers = Markers()
    org = healthy_org()
    table = getattr(org, hidden)
    for dv_id, rows in table.items():
        # A missing description is a quality issue, so the verdict would change too.
        table[dv_id] = [row | {"name": markers.text(row["name"], dv_id), "description": None} for row in rows]
    broken = healthy_org().fail(rf"/{hidden}$", status=500)
    workspace = Workspace.create(tmp_path)
    for case, data in (("complete", org), ("failing", broken)):
        result = run_cli((*FILTERED[name], option), workspace, org=data)
        same = result.exit_code == run_cli((*FILTERED[name], option), workspace).exit_code
        if case == "failing" and name in READS_BOTH_FAMILIES:
            assert not same, f"{name!r} does not read the {hidden} now. Remove it from READS_BOTH_FAMILIES."
            continue
        assert same, (
            f"{option} hides the {hidden}, but their state ({case}) changes the exit code.\n{result.describe()}"
        )
        texts = {key: read_document(path).text for key, path in result.written.items()}
        texts |= {"standard output": result.stdout, "standard error": result.stderr}
        leaks = [key for key, text in texts.items() if set(MARKER.findall(text)) & set(markers.places)]
        assert not leaks, f"{result.command}: the hidden {hidden} show in {leaks}. Filter the rows before any check."


# ---------------------------------------------------------------------------
# Diffs
# ---------------------------------------------------------------------------


def test_reverse_diff_equals_swapped_inputs(tmp_path):
    workspace = Workspace.create(tmp_path)

    def comparison(text: str) -> str:
        """The console output from the report on. The lines before it name the inputs in the order of the command."""
        return _without_times(text).partition("Loading target snapshot")[2]

    texts = []
    for argv in (("{snapshot}", "{snapshot_2}", "--reverse-diff"), ("{snapshot_2}", "{snapshot}")):
        for output_format in single_formats():
            result = run_cli(
                ("--compare-snapshots", *argv, "--format", output_format, "--output-dir", "out"), workspace
            )
            documents = [read_document(path).text for key, path in sorted(result.written.items()) if not is_log(key)]
            texts.append([output_format, *map(_without_times, documents), comparison(result.stdout)])
    half = len(texts) // 2
    for reverse, swapped in zip(texts[:half], texts[half:], strict=True):
        assert reverse == swapped, f"--reverse-diff is not the diff with swapped inputs in the format {reverse[0]}."


SNAPSHOT_LISTS = ("metrics", "dimensions", "calculated_metrics_inventory", "segments_inventory")

UNSEEN_KEYS = {
    r"(metrics|dimensions)\.(sourceFieldId|tags)": "docs/DIFF_COMPARISON.md says that no diff mode compares them.",
    r"(metrics|dimensions)\.(sourceField(Name|Type)|schemaType|dataSetType|tableName)": "They follow the schema path.",
    r"(metrics|dimensions)\.required": "A setting of the data collection, not of the report.",
    r".*\.favorite": "It belongs to one user.",
    r".*_inventory\.(owner_id|created|modified|data_view_id|site_title)": "Who and when. The owner name is compared.",
    r".*_inventory\.(shares|shared_to_count)": "Who can see the item does not change what it computes.",
    r".*_inventory\.\w+_(internal|count)": "These follow from the definition, which is compared.",
    r"calculated_metrics_inventory\.dimension_references": "These follow from the definition, which is compared.",
    r"calculated_metrics_inventory\.(polarity|metric_type|precision)": "Not compared yet. This is an open question.",
    r"segments_inventory\.container_type": "It follows from the definition, which is compared.",
}
"""Pattern of a list of a snapshot and a key whose change no diff shows -> the reason."""


def _changed(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return not value
    if isinstance(value, (int, float)):
        return value + 7
    if isinstance(value, str) and value.startswith("{"):
        return json.dumps(json.loads(value) | {"changed": 1})  # A definition is stored as JSON text.
    if isinstance(value, str):
        return f"{value} changed"
    return [*value, "changed"] if isinstance(value, list) else {**value, "changed": 1}


def _compare(source: dict[str, Any], target: dict[str, Any]) -> DiffResult:
    comparator = DataViewComparator(QUIET, use_extended_fields=True, include_calc_metrics=True, include_segments=True)
    return comparator.compare(DataViewSnapshot.from_dict(source), DataViewSnapshot.from_dict(target))


def test_a_diff_sees_every_value_that_a_snapshot_stores(tmp_path):
    """A stored value that no diff compares gives the answer "no changes" for a real change."""
    stored = json.loads(Workspace.create(tmp_path).make_snapshot().read_text(encoding="utf-8"))
    unseen: dict[str, Any] = {}
    seen = set()
    for name in SNAPSHOT_LISTS:
        assert stored[name], f"The sample snapshot needs items in {name}."
        for index, item in enumerate(stored[name]):
            for key in item:
                target = copy.deepcopy(stored)
                target[name][index][key] = _changed(item[key])
                result = _compare(stored, target)
                lists = [value for field, value in vars(result).items() if field.endswith("_diffs") and value]
                if any(diff.change_type is not ChangeType.UNCHANGED for diffs in lists for diff in diffs):
                    seen.add(f"{name}.{key}")
                else:
                    unseen[f"{name}.{key}"] = item[key]
    hidden = {key: value for key, value in unseen.items() if key not in seen}
    missing = {key: value for key, value in hidden.items() if not any(re.fullmatch(rule, key) for rule in UNSEEN_KEYS)}
    assert not missing, (
        "A snapshot stores these values, but a diff with --extended-fields does not see when they change. Add the field to the "
        f"compare fields, or to UNSEEN_KEYS with the reason:\n{missing}"
    )
    unused = [rule for rule in UNSEEN_KEYS if not any(re.fullmatch(rule, key) for key in hidden)]
    assert not unused, f"The diff sees these now, or no snapshot has them. Remove them from UNSEEN_KEYS: {unused}"


# ---------------------------------------------------------------------------
# Order of the sections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "flags", [("--include-segments", "--include-calculated"), ("--include-calculated", "--include-segments")]
)
def test_the_inventories_have_the_same_order_in_every_format(flags, tmp_path):
    """The order of the options is the order of the sections. The keys of a JSON object have no order."""
    workspace = Workspace.create(tmp_path)
    org = healthy_org()
    names = {"--include-segments": org.segments[0]["name"], "--include-calculated": org.calculated_metrics[0]["name"]}
    orders = {}
    for output_format in ("html", "markdown", "excel"):
        result = run_cli((DV_ID, *flags, "--format", output_format, "--output-dir", output_format), workspace, org=org)
        text = "\n".join(read_document(path).text for key, path in result.written.items() if not is_log(key))
        orders[output_format] = tuple(sorted(flags, key=lambda flag: text.index(names[flag])))
    assert set(orders.values()) == {flags}, f"The sections of the inventories have another order: {orders}"

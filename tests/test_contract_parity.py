"""What one format of a report shows, every other format of it must show too, whole and unchanged.

The tests replace each value of the data by a unique marker, render it in all formats, and
compare the markers that arrive. No test names the fields that it checks, so a new field
that is added to only one renderer fails here. A field that a format leaves out on purpose
has an entry in an exception table, with the reason. An entry that no gap needs fails.
"""

from __future__ import annotations

import inspect
import logging
import os
from dataclasses import fields, replace
from pathlib import Path
from typing import Any

import pytest

import cja_auto_sdr.output.diff as diff_output
from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.diff.models import ChangeType, DataViewSnapshot, DiffResult
from cja_auto_sdr.org import writers as org_output
from cja_auto_sdr.org.models import OrgReportResult
from cja_auto_sdr.output.run_summary import build_diff_step_summary, build_org_step_summary
from tests.contract_harness import DV_ID, DV_ID_2, FakeOrg, Workspace, healthy_org, run_cli
from tests.contract_notion import NOTION_ENV, FakeNotion
from tests.contract_oracles import (
    Markers,
    cut_problems,
    read_document,
    read_text,
    single_formats,
    stream_document,
    unexplained,
    written_documents,
)

LOGGER = logging.getLogger("contract_parity")
TAIL = " <i>&|\\|\"'`=,;&amp;[a](b) end"
"""Follows each marker in a text. An escape that is missing or doubled changes it."""

ADVICE = (
    "Show the value in this output too. When it does not belong there, add an entry with the reason to the "
    "exception table. When nothing needs an entry any more, remove it."
)


def _check(markers: Markers, texts: dict[str, str], exceptions: dict[tuple[str, str], str], **options: bool) -> None:
    assert len(texts) > 1, texts.keys()
    gaps, unused = unexplained(markers.missing(texts, **options), exceptions)
    assert not gaps, f"{len(gaps)} values reach only some of the outputs. {ADVICE}\n" + "\n".join(gaps[:40])
    assert not unused, f"These exceptions match no gap. {ADVICE}\n{unused}"


FULL = "console|csv|excel|html|markdown"
SHORT = "grouped_by_field|pr_comment|step_summary"


def _written_text(output: Any) -> str:
    """What a renderer returned: the text itself, or the path of a file or a folder."""
    path = Path(str(output))
    if not os.path.exists(path):  # Before Python 3.14, Path.exists() raises for a text that is too long for a name.
        return str(output)
    files = [file for file in sorted(path.rglob("*")) if file.is_file()] if path.is_dir() else [path]
    texts = []
    for document in map(read_document, files):
        cells = (
            [str(cell) for sheet in document.data.values() for row in sheet for cell in row]
            if path.suffix == ".xlsx"
            else []
        )
        texts += cells or [file.read_text(encoding="utf-8") for file in files if file.name == document.name]
    return "\n".join(texts)


def _render(function: Any, value: Any, folder: Path, **options: Any) -> str:
    """Call a renderer with the arguments that it knows."""
    known = inspect.signature(function).parameters
    given = {"base_filename": "report", "output_dir": str(folder), "logger": LOGGER, "output_path": None, **options}
    return _written_text(function(value, **{key: item for key, item in given.items() if key in known}))


# ---------------------------------------------------------------------------
# Diff reports
# ---------------------------------------------------------------------------

DIFF_RENDERERS = {
    name.removeprefix("write_diff_").removesuffix("_output"): getattr(diff_output, name)
    for name in diff_output.__all__
    if name.startswith("write_diff_") and name != "write_diff_output"
} | {"step_summary": build_diff_step_summary}

DIFF_EXCEPTIONS = {
    (f"{FULL}|{SHORT}", r".*\.(source_data|target_data|inventory_type)\b.*"): "JSON keeps the whole rows for programs.",
    (
        f"{FULL}|{SHORT}",
        r"metadata_diff\.(source|target)_(owner|description)",
    ): "Shown when it changed, as a changed field.",
    ("console|csv|excel|grouped_by_field|step_summary", "tool_version"): "Not in these outputs yet.",
    ("csv|step_summary", "(source|target)_label"): "The columns and lines are named source and target.",
    (
        "console|grouped_by_field|markdown|pr_comment|step_summary",
        r"coverage\..*",
    ): "Coverage is for files that programs read.",
    (SHORT, r"metadata_diff\.(source|target)_(id|name)"): "A short output names the two sides by label or by name.",
    (SHORT, r"summary\.\w+_(count|unchanged)"): "A short output counts what changed.",
    ("pr_comment|step_summary", "generated_at"): "GitHub shows the time of a comment and of a run.",
    ("step_summary", r".*_diffs\[.*"): "The step summary has counts and no single items.",
    ("grouped_by_field", r"(metric|dimension)_diffs\[.*\]\.name"): "The view is grouped by field and names IDs.",
    ("grouped_by_field|pr_comment", r".*_diffs\[modified\]\.changed_fields\..*"): "Details are for the full reports.",
}


def _snapshot(side: str) -> DataViewSnapshot:
    """Two such snapshots differ in one added, one removed and one modified item of each kind."""

    def rows(kind: str) -> list[dict[str, Any]]:
        ids = {"calculated": ("metric_id", "metric_name"), "segment": ("segment_id", "segment_name")}
        id_key, name_key = ids.get(kind, ("id", "name"))
        return [
            {
                id_key: f"{kind}/{short}",
                name_key: f"{kind} {short}",
                "type": side if short == "both" else "int",
                "schemaPath": side if short == "both" else "path",
                "description": side if short == "both" else "text",
                "definition_json": "{}",
            }
            for short in (side, "both", "same")
        ]

    return DataViewSnapshot(
        data_view_id=f"dv_{side}",
        data_view_name=f"View {side}",
        owner=f"Owner {side}",
        description=f"Description {side}",
        metrics=rows("metric"),
        dimensions=rows("dimension"),
        calculated_metrics_inventory=rows("calculated"),
        segments_inventory=rows("segment"),
    )


def _diff(**options: Any) -> DiffResult:
    comparator = DataViewComparator(LOGGER, include_calc_metrics=True, include_segments=True, **options)
    return comparator.compare(_snapshot("old"), _snapshot("new"), "Before", "After")


LONG_TAIL = " with a long tail" * 1200
"""Two such texts do not fit into one Excel cell."""

DIFF_CASES: dict[str, tuple[dict[str, bool], str, str]] = {
    "default": ({}, "", "After"),
    "changes_only": ({"changes_only": True}, "", "After"),
    "side_by_side": ({"side_by_side": True}, "", "After"),
    "long_texts": ({"changes_only": True}, LONG_TAIL, "After"),
    "equal_labels": ({}, "", "Before"),
}
"""Name -> (options of the renderers, what follows each marker, label of the target)."""


@pytest.mark.parametrize("case", DIFF_CASES)
def test_every_diff_renderer_shows_every_field(case, tmp_path):
    """A field of ``DiffResult`` that one renderer shows is in all of them, for each kind of change."""
    options, tail, target_label = DIFF_CASES[case]
    markers = Markers(tail, shared=lambda text: text == "Before")
    sample = replace(_diff(), target_label=target_label)
    empty = [item.name for item in fields(DiffResult) if not getattr(sample, item.name)]
    assert not empty, f"Give the sample a value for {empty}, so that the test covers it."
    # Coverage holds the names of fields and options, so its values are never long.
    marked = markers.mark(sample, keep=lambda place, _value: bool(tail) and place.startswith("coverage."))
    texts = {
        name: _render(function, marked, tmp_path, use_color=False, limit=0, **options)
        for name, function in DIFF_RENDERERS.items()
    }
    damaged = [f"{name}: {text[-80:]}" for name, text in texts.items() for text in cut_problems(text, tail) if tail]
    assert not damaged, "End a text that is cut with '...'.\n" + "\n".join(damaged[:20])
    exceptions = {key: why for key, why in DIFF_EXCEPTIONS.items() if not (tail and key[1].startswith("coverage"))}
    if "changes_only" not in options:
        exceptions["console|html|markdown|grouped_by_field|pr_comment", r".*_diffs\[unchanged\].*"] = (
            "A reader needs the changes."
        )
    _check(markers, texts, exceptions)


DIFF_LISTS = [item.name for item in fields(DiffResult) if item.name.endswith("_diffs")]


@pytest.mark.parametrize("name", DIFF_LISTS)
def test_every_list_of_changes_obeys_show_only(name):
    """``--show-only`` filters each kind of item, also one that is new in ``DiffResult``."""
    assert {diff.change_type for diff in getattr(_diff(), name)} == set(ChangeType), (
        "The sample needs one item of each kind."
    )
    for kind in ChangeType:
        shown = {diff.change_type for diff in getattr(_diff(show_only=[kind.value]), name)}
        assert shown == {kind}, f"--show-only {kind.value} leaves {shown} in {name}. Filter the list in the comparator."


def _one_kind(name: str, *, changed: bool) -> tuple[DiffResult, int]:
    """A diff in which only the items of the list *name* can change. An inventory that is not needed is left out."""
    empty = _diff()
    lists = {"metric_diffs": "metrics", "dimension_diffs": "dimensions"}
    lists |= {item: f"{item.removesuffix('_diffs')}_inventory" for item in DIFF_LISTS if item not in lists}
    lists["calc_metrics_diffs"] = "calculated_metrics_inventory"
    source, target = _snapshot("old"), _snapshot("old")
    for item, attribute in lists.items():
        assert getattr(empty, item) and getattr(source, attribute), f"Name the snapshot list of {item} here."
        if item == name and changed:
            setattr(target, attribute, getattr(_snapshot("new"), attribute))
        elif item != name and attribute.endswith("_inventory"):
            setattr(source, attribute, None)
            setattr(target, attribute, None)
    options = {"include_calc_metrics": name == "calc_metrics_diffs", "include_segments": name == "segments_diffs"}
    result = DataViewComparator(LOGGER, **options).compare(source, target, "Before", "After")
    return result, sum(diff.change_type is not ChangeType.UNCHANGED for diff in getattr(result, name))


@pytest.mark.parametrize("name", DIFF_LISTS)
def test_a_change_in_one_list_is_a_change_of_the_whole_diff(name):
    """The exit code and the headline read the total, so a kind of item that the total leaves out is never seen."""
    result, changes = _one_kind(name, changed=True)
    assert changes == 3, "The sample has one added, one removed and one modified item."
    assert (result.summary.total_changes, result.summary.has_changes) == (changes, True), (
        f"DiffSummary.total_changes does not count {name}. Add this kind to each total in diff/models.py."
    )


@pytest.mark.parametrize("name", [item for item in DIFF_LISTS if item not in ("metric_diffs", "dimension_diffs")])
def test_an_inventory_shows_also_when_it_is_the_only_one(name, tmp_path):
    """A block for the inventories that asks for one kind only hides the other kind."""
    label = name.removesuffix("_diffs").replace("calc_", "calculated_").replace("_", " ")

    def shown(result: DiffResult) -> set[str]:
        """Each line with the name of the inventory, without the width of the columns."""
        return {
            f"{renderer}: {' '.join(line.split()).rstrip(',')}"
            for renderer, function in DIFF_RENDERERS.items()
            for line in _render(function, result, tmp_path, use_color=False, limit=0).splitlines()
            if [name for name in ("calculated metrics", "segments") if name in line.casefold().replace("_", " ")]
            == [label]
        }

    same = _snapshot("old")
    options = {"include_calc_metrics": True, "include_segments": True}
    together = shown(DataViewComparator(LOGGER, **options).compare(same, same, "Before", "After"))
    alone = shown(_one_kind(name, changed=False)[0])
    assert together, f"No renderer shows {label!r}."
    assert not together - alone, f"Shown only together with another inventory: {sorted(together - alone)}"


# ---------------------------------------------------------------------------
# Org reports
# ---------------------------------------------------------------------------

ORG_RENDERERS = {
    name.removeprefix("write_org_report_"): getattr(org_output, name)
    for name in org_output.__all__
    if name.startswith("write_org_report_") and "comparison" not in name
} | {"step_summary": build_org_step_summary}

ORG_EXCEPTIONS = {
    ("notion|stats_only|step_summary", ".*"): "These are summaries of the report.",
    (
        FULL,
        r"(data_view_summaries\[\]\.owner_id|component_index\[\]\.component_type|stale_components\[\]\.component_id)",
    ): ("An ID or a type for programs."),
    ("csv|excel|html|markdown", r"(naming_audit|owner_summary|governance_violations|stale_components)\b.*"): (
        "These optional checks are in the console and JSON reports only. The guide shows them there."
    ),
    (
        "console",
        r"(owner_summary\.by_owner|naming_audit\.total_components).*",
    ): "The table has the sorted owners and the styles.",
    ("console|csv|html|markdown", r"data_view_summaries\[\]\.(owner|(standard|derived)_\w+_count)"): (
        "Metadata and component types are columns of Excel and JSON."
    ),
    ("csv|html|markdown", r"clusters\[\].*"): "Clusters are in the console, Excel and JSON reports.",
    ("console|excel|html|markdown", r"component_index\[\]\.data_views\[\]"): "These show the number of data views.",
    (
        "console|excel|html|markdown",
        r"(distribution\.(common|limited|isolated)|data_view_summaries\[\]\.dimension_ids).*",
    ): ("The lists of the smaller groups are long, so these show counts."),
    ("console", r"(distribution\.core_|clusters\[\]\.data_view_ids).*"): "The console shows names in place of IDs.",
    (
        "console|html|markdown",
        r"similarity_pairs\[\]\.(dv\d_id|union_count|only_in_.*)",
    ): "The table names the two views.",
    (
        "csv",
        r"similarity_pairs\[\]\.only_in_dv\d_names\[\]",
    ): "The file has the IDs, and the names in the components file.",
    ("console", r"recommendations\[\]\.data_view_\d"): "The console shows the names of the data views.",
    (
        "console|markdown",
        r"data_view_summaries\[\]\.error",
    ): "They show that the data view failed, without the message.",
}

_ORG_MAPS = frozenset(
    {
        "component_index",
        "owner_summary.by_owner",
        "similarity_pairs[].only_in_dv1_names",
        "similarity_pairs[].only_in_dv2_names",
    }
)


def test_every_org_report_renderer_shows_every_field(rich_org_report_result, tmp_path, capsys, monkeypatch):
    """A field of ``OrgReportResult`` that one renderer shows is in all of them."""
    scope = dict.fromkeys(
        ("successful_data_views", "selected_data_views", "failed_data_views", "total_available_data_views"), 3
    ) | {"is_sampled": True}
    check = {"type": "duplicates", "status": "failed", "threshold": 1, "actual": 2, "denominator": 3}
    check |= {"denominator_type": "pairs", "reason": "too many", "scope": scope}
    result = replace(rich_org_report_result, governance_checks=[check], thresholds_exceeded=True)
    empty = [item.name for item in fields(OrgReportResult) if not getattr(result, item.name)]
    assert not empty, f"Give the sample a value for {empty}, so that the test covers it."
    markers = Markers(
        " with a long tail that no table column can show in full, so that it is cut" * 2,
        shared=lambda text: text in result.component_index,
    )
    markers.maps = _ORG_MAPS

    def keep(place: str, value: Any) -> bool:
        return place.startswith(("parameters", "timestamp")) or place.endswith(
            (".severity", ".created", ".modified", ".status")
        )

    marked = markers.mark(result, keep=keep)
    for key, value in NOTION_ENV.items():
        monkeypatch.setenv(key, value)
    texts = {}
    for name, function in ORG_RENDERERS.items():
        notion = FakeNotion()
        folder = tmp_path / name
        folder.mkdir()
        with notion.patcher():
            texts[name] = _render(function, marked, folder, config=marked.parameters, notion_create_database=True)
        texts[name] += capsys.readouterr().out + "\n".join(notion.cells())
    damaged = [f"{name}: {text}" for name, text in texts.items() for text in cut_problems(text, markers.tail)]
    assert not damaged, "\n".join(damaged[:20])
    _check(markers, texts, ORG_EXCEPTIONS, every_item=False)


# ---------------------------------------------------------------------------
# Commands that show the data of the API
# ---------------------------------------------------------------------------

_TEXT_KEYS = frozenset(
    {"name", "title", "description", "label", "str", "#rule_name", "map-to", "schemaPath", "tableName", "segmentList[]"}
)

_TABLE = "console|excel|html|markdown"
COMMANDS: dict[tuple[str, ...], dict[tuple[str, str], str]] = {
    (DV_ID, "--include-all-inventory"): {
        (
            "notion",
            r"data_views\[\]\.(description|owner\.name|segmentList\[\])",
        ): "The page has no data view details section.",
    },
    ("--list-dataviews",): {},
    ("--list-connections",): {},
    ("--list-datasets",): {},
    ("--describe-dataview", DV_ID): {},
    ("--list-metrics", DV_ID): {
        ("csv", r"data_views\[\]\.name"): "The CSV file is one flat table of the metrics.",
    },
    ("--list-dimensions", DV_ID): {
        ("csv", r"data_views\[\]\.name"): "The CSV file is one flat table of the dimensions.",
    },
    ("--list-segments", DV_ID): {
        ("csv", r"data_views\[\]\.name"): "The CSV file is one flat table of the segments.",
    },
    ("--list-calculated-metrics", DV_ID): {
        ("csv", r"data_views\[\]\.name"): "The CSV file is one flat table of the calculated metrics.",
        (_TABLE, r"calculated_metrics\[\]\.tags\[\]\.name"): "The console table has no room for tags.",
    },
    ("--stats", DV_ID, DV_ID_2): {
        (_TABLE, r"data_views\[\]\.(description|owner\.name)"): "The console table shows the counts only.",
        ("csv", r"data_views\[\]\.description"): "The CSV table has the owner and the counts, not the long text.",
    },
}
"""A command that shows data of the API -> the fields that one of its formats leaves out, and why."""


def _marked_org(markers: Markers) -> FakeOrg:
    """The normal organization with a marker in each text. IDs and names of functions stay."""

    def keep(place: str, value: Any) -> bool:
        return not isinstance(value, (dict, list)) and place.rsplit(".", 1)[-1] not in _TEXT_KEYS

    org = healthy_org()
    for row in org.data_views:  # A field with a list becomes more than one row in the table of the data view.
        row["segmentList"] = ["First of a list", "Second of a list"]
    for name in ("data_views", "calculated_metrics", "segments", "connections"):
        setattr(org, name, markers.mark(getattr(org, name), name, keep))
    for name in ("metrics", "dimensions"):
        setattr(org, name, {key: markers.mark(rows, name, keep) for key, rows in getattr(org, name).items()})
    return org


@pytest.mark.parametrize("command", COMMANDS, ids=lambda command: next(a for a in command if a != DV_ID))
def test_every_format_shows_the_same_data(command, tmp_path):
    """A name or description that one format shows is in all formats, with all its characters."""
    markers = Markers(TAIL)
    org = _marked_org(markers)
    workspace = Workspace.create(tmp_path)
    texts, damaged = {}, []
    for output_format in single_formats():
        notion = FakeNotion()
        argv = [*command, "--format", output_format, "--output-dir", output_format]
        result = run_cli(argv, workspace, org=org, env=NOTION_ENV, patches=[notion.patcher])
        if result.exit_code == 1:
            continue  # The command does not have this format.
        cells = [cell for document in written_documents(result) for cell in document.cells] + notion.cells()
        if not cells:
            cells = (stream_document(result, output_format) or read_text("standard output", result.stdout)).cells
        texts[output_format] = "\n".join(cells)
        damaged += [f"{output_format}: {text}" for text in cut_problems(texts[output_format], TAIL)]
    assert not damaged, (
        f"{len(damaged)} texts are changed or cut. Escape them with the helper of the format. When a text is "
        "too long, end it with '...'.\n" + "\n".join(damaged[:20])
    )
    _check(markers, texts, COMMANDS[command])

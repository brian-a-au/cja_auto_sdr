"""Two runs that must agree are compared with each other, so no test needs a list of right answers.

The same data gives the same output, whatever the hash seed, the order of the API rows and
the state of a cache are. A filter leaves nothing of what it filters. The two sides of a
diff can change places. A value that a snapshot stores is a value that a diff can see.
"""

from __future__ import annotations

import concurrent.futures
import copy
import importlib
import json
import logging
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import patch

import pytest

import cja_auto_sdr
from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.diff.models import ChangeType, DataViewSnapshot, DiffResult
from cja_auto_sdr.org import analyzer
from tests.contract_harness import (
    DV_ID,
    DV_ID_2,
    MODES,
    FakeOrg,
    Workspace,
    component,
    data_view,
    healthy_org,
    hostile_org,
    run_cli,
    subprocess_environment,
    with_slashes,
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


def _report(
    name: str, folder: str, workspace: Workspace, org: FakeOrg, *extra: str, patches: Any = ()
) -> dict[str, list[str]]:
    """Run a report in all its formats. Return the lines of each output without times."""
    argv = [argument.replace("{folder}", folder) for argument in REPORTS[name]]
    result = run_cli([*argv, "--format", "all", *extra], workspace, org=org, patches=patches)
    assert result.exit_code in (0, 2), result.describe()
    documents = {
        path.name if path.suffix != ".csv" else f"{path.stem}.csv": read_document(path)
        for key, path in result.written.items()
        if key.startswith(folder) and not is_log(key)
    }
    documents["standard output"] = read_text("standard output", result.stdout)
    reports = {
        _clean(name)[0]: _clean(with_slashes(document.text).replace(workspace.root.as_posix(), "").replace(folder, ""))
        for name, document in documents.items()
    }
    # Threads write to the log in any order.
    reports["standard output"].sort()
    return reports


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
# The ways in which a value can be missing
# ---------------------------------------------------------------------------

MISSING = {"null": None, "absent": ..., "empty": "", "spaces": "  "}


class _Ordered(concurrent.futures.ThreadPoolExecutor):
    """Runs the tasks one by one when someone waits for them, from the first or from the last."""

    turn: ClassVar[int] = 0

    waiting: ClassVar[list[tuple[concurrent.futures.Future, Callable[[], Any]]]] = []

    def submit(self, function: Callable[..., Any], /, *args: Any, **options: Any) -> concurrent.futures.Future:
        future: concurrent.futures.Future = concurrent.futures.Future()
        self.waiting.append((future, lambda: function(*args, **options)))
        return future

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.run()

    @classmethod
    def run(cls) -> None:
        while cls.waiting:
            future, task = cls.waiting.pop(cls.turn)
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(task())
                except Exception as error:
                    future.set_exception(error)

    @classmethod
    def as_completed(cls, futures: Iterable[concurrent.futures.Future], timeout: float | None = None) -> list[Any]:
        cls.run()
        return list(futures)[:: 1 if cls.turn == 0 else -1]

    @classmethod
    def wait(cls, futures: Iterable[concurrent.futures.Future], *_args: Any, **_options: Any) -> Any:
        cls.run()
        return concurrent.futures._base.DoneAndNotDoneFutures(set(futures), set())


def _ordered_threads(turn: int) -> list[Any]:
    """Patches that put _Ordered into each module that uses threads. *turn* 0 starts with the first task, -1 with the last."""
    source = Path(cja_auto_sdr.__file__).parent
    uses_threads = re.compile(r"^from concurrent.futures import ", re.MULTILINE)
    names = [
        path.relative_to(source).with_suffix("").as_posix().replace("/", ".")
        for path in source.rglob("*.py")
        if uses_threads.search(path.read_text(encoding="utf-8"))
    ]
    modules = [concurrent.futures, *(importlib.import_module(f"cja_auto_sdr.{name}") for name in names)]
    new = {"ThreadPoolExecutor": _Ordered, "as_completed": _Ordered.as_completed, "wait": _Ordered.wait}
    old = {name: getattr(concurrent.futures, name) for name in new}
    places = [(module, name) for module in modules for name in new if vars(module).get(name) is old[name]]
    assert len(places) > len(new), "No module uses threads, so this test changes nothing."
    order = [lambda: patch.object(_Ordered, "turn", turn)]
    return order + [lambda place=place: patch.object(*place, new[place[1]]) for place in places]


@pytest.mark.parametrize("name", REPORTS)
def test_the_order_in_which_threads_end_changes_nothing(name, tmp_path):
    workspace = Workspace.create(tmp_path)
    org = _wide_org()
    for rows in (org.metrics[DV_ID], org.dimensions[DV_ID]):  # The same issues for both types give ties in the sort.
        rows[:] = [row | {"description": None} for row in rows]
    normal = _report(name, "out/first", workspace, org, patches=_ordered_threads(0))
    other = _report(name, "out/last", workspace, org, patches=_ordered_threads(-1))
    problems = [
        f"{output}: {_first_difference(lines, other[output])}"
        for output, lines in normal.items()
        if lines != other[output]
    ]
    assert not problems, (
        "The report depends on the thread that ends first. Sort the results by a key that is never equal for two "
        "rows.\n" + "\n".join(problems)
    )


@pytest.mark.parametrize("name", REPORTS)
def test_equal_ways_to_miss_a_description_give_equal_reports(name, tmp_path):
    """An absent key says the same as a null, and spaces say the same as an empty text."""
    workspace = Workspace.create(tmp_path)
    reports = {}
    for kind, value in MISSING.items():
        org = _wide_org()
        rows = [row for table in (org.metrics, org.dimensions) for dv_id in table for row in table[dv_id][::2]]
        for row in (*rows, *org.calculated_metrics[::2], *org.segments[::2], *org.data_views[::2]):
            row["description"] = value
            if value is ...:
                del row["description"]
        # The columns can have another order when the first row has no such key, so only the values count.
        # The table of the data view has one row for each key of the API, so the word "description" can be absent.
        reports[kind] = {
            output: Counter(word for line in lines for word in line.split() if word != "description")
            for output, lines in _report(name, f"out/{kind}", workspace, org).items()
        }
    problems = [
        f"{one} and {other}, {output}: {words - reports[other][output]} and {reports[other][output] - words}"
        for one, other in (("null", "absent"), ("empty", "spaces"))
        for output, words in reports[one].items()
        if words != reports[other][output]
    ]
    assert not problems, "Normalize a missing description before you use it. These outputs differ:\n" + "\n".join(
        problems
    )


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


NAME_PATTERNS = {name: value for name, value in vars(analyzer).items() if isinstance(value, re.Pattern)}


@pytest.mark.parametrize("name", NAME_PATTERNS)
def test_a_name_pattern_reads_an_id_like_its_short_name(name):
    """The API writes an ID as "metrics/test_orders". A pattern that knows only "test_orders" finds nothing."""
    words = ("test", "old_orders", "orders_v2", "20240101", "orders_2024_01_01", "copy-orders", "tmp orders", "orders")
    texts = [text for word in words for text in (word, word.upper(), f"my_{word}", f"{word}_x")]
    found = {text for text in texts if NAME_PATTERNS[name].search(text)}
    wrong = [
        text
        for text in texts
        for kind in ("metrics", "variables")
        if (text in found) != bool(NAME_PATTERNS[name].search(f"{kind}/{text}"))
    ]
    assert found, f"No sample matches {name}. Add a name that does."
    assert not wrong, f"{name} gives another answer for the same name with a prefix, for example metrics/{wrong[0]}."


def test_a_view_that_fails_changes_no_share_of_the_others(tmp_path):
    """A share is a part of the views that were read. A view that failed says nothing about descriptions or owners."""

    def findings(broken: int) -> set[str]:
        org = healthy_org()
        template = org.data_views[0]
        org.data_views[:] = []
        for number in range(6):
            dv_id = f"dv_share_{number}"
            org.data_views.append({**template, "id": dv_id, "name": dv_id, "description": "" if number < 2 else "Text"})
            org.metrics[dv_id] = [component("metrics", f"{number}_{index}", "One") for index in range(3)]
            org.dimensions[dv_id] = [component("variables", f"{number}_{index}", "One") for index in range(3)]
        for number in range(broken):
            dv_id = f"dv_broken_{number}"
            org.data_views.append({**template, "id": dv_id, "name": dv_id})
        org = org.fail(r"/dv_broken_\d+/(metrics|dimensions)", status=404, body={"message": "no"}) if broken else org
        argv = ("--org-report", "--include-metadata", "--format", "json", "--output", "-", "--skip-similarity")
        result = run_cli(argv, Workspace.create(tmp_path / str(broken)), org=org)
        report = json.loads(result.stdout)
        assert len(report["recommendations"]) >= 1, result.describe()
        return {item["type"] for item in report["recommendations"]}

    missing = findings(0) - findings(8)
    assert not missing, (
        f"These findings go away when other data views fail: {missing}. Divide by the number of the data views that "
        "were read, and not by all of them."
    )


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
# The name and the ID of a data view
# ---------------------------------------------------------------------------


def test_the_name_of_a_data_view_works_like_its_id(tmp_path):
    """Every mode that takes an ID also takes the name, also when other data views have no usable name."""
    org = hostile_org()
    names = {row["id"]: row["name"] for row in org.data_views[:2]}
    problems = []
    for mode in MODES:
        if mode.subprocess_only or not set(names) & set(mode.argv):
            continue
        outcomes = []
        for index, argv in enumerate((mode.argv, tuple(names.get(argument, argument) for argument in mode.argv))):
            result = run_cli(argv, Workspace.create(tmp_path / f"{mode.name}_{index}"), org=org)
            files = sorted(_clean(name)[0] for name in result.written if not is_log(name))
            outcomes.append(f"exit {result.exit_code}, wrote {files}")
        if outcomes[0] != outcomes[1]:
            problems.append(
                f"{mode.name}: {outcomes[0]} with the ID, {outcomes[1]} with the name. {result.stderr[-300:]}"
            )
    assert not problems, "Resolve the name before the mode starts:\n" + "\n".join(problems)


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
        documents = {key: read_document(path) for key, path in result.written.items()}
        damaged = [f"{key} {problem}" for key, document in documents.items() for problem in document.problems]
        assert not damaged, f"{result.command}: {damaged}"
        texts = {key: document.text for key, document in documents.items()}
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
        report = _without_times(text).partition("Loading target snapshot")[2]
        return re.sub(r"(?m)^Diff output written to: .*", "", report)  # The file is named after the inputs.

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
    r"calculated_metrics_inventory\.formula_summary": "It follows from the definition, which is compared.",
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


ORDERED_LISTS = {"fieldDefinition": "The functions of a derived field run in this order."}
"""A list of a stored item whose order has a meaning -> the reason."""


def test_a_diff_ignores_the_order_of_a_list(tmp_path):
    """The API and the parsers give references and tags in any order. Another order is not a change."""
    stored = json.loads(Workspace.create(tmp_path).make_snapshot().read_text(encoding="utf-8"))
    turned = copy.deepcopy(stored)
    seen = set()
    for name in SNAPSHOT_LISTS:
        for one, other in zip(stored[name], turned[name], strict=True):
            for key, value in one.items():
                if isinstance(value, list):
                    seen.add(f"{name}.{key}")
                    one[key], other[key] = [*value, "one", "two"], ["two", "one", *value[::-1]]
    result = _compare(stored, turned)
    changes = {
        field
        for name, diffs in vars(result).items()
        if name.endswith("_diffs")
        for diff in diffs or ()
        for field in diff.changed_fields
    }
    assert seen, "The sample snapshot has no list."
    assert changes == set(ORDERED_LISTS), (
        "Add a list to ORDER_INSENSITIVE_LIST_FIELDS of the comparator, or to ORDERED_LISTS with the reason. "
        f"The diff sees another order in {sorted(changes)}."
    )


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


def test_a_newer_summary_of_the_same_definition_is_not_a_change(tmp_path):
    """The tool writes better summaries from time to time. An old snapshot must not show each metric as changed."""
    stored = json.loads(Workspace.create(tmp_path).make_snapshot().read_text(encoding="utf-8"))
    target = copy.deepcopy(stored)
    for item in target["calculated_metrics_inventory"]:
        item["formula_summary"] = "another text"

    result = _compare(stored, target)

    assert all(diff.change_type is ChangeType.UNCHANGED for diff in result.calc_metrics_diffs)


def test_a_snapshot_names_the_version_with_inventories(tmp_path):
    workspace = Workspace.create(tmp_path)
    versions = {}
    for name, options in (("plain", ()), ("with", ("--include-segments",))):
        run = run_cli([DV_ID, "--snapshot", f"{name}.json", *options], workspace)
        assert run.exit_code == 0, run.describe()
        stored = json.loads((workspace.root / f"{name}.json").read_text(encoding="utf-8"))
        versions[name] = stored["snapshot_version"]

    assert versions == {"plain": "1.0", "with": "2.0"}


@pytest.mark.parametrize(
    ("output_format", "warns"),
    [("markdown", True), ("reports", True), ("data", False), ("json", False), ("console", False)],
)
def test_an_org_report_names_the_sections_that_its_format_leaves_out(tmp_path, output_format, warns):
    run = run_cli(
        ["--org-report", "--audit-naming", "--format", output_format, "--output-dir", "out"], Workspace.create(tmp_path)
    )

    assert run.exit_code == 0, run.describe()
    assert ("--audit-naming are not in the" in run.stderr) is warns, run.describe()


@pytest.mark.parametrize("option", ["--filter", "--exclude"])
@pytest.mark.parametrize("pattern", ["(", ".*.*.*x"], ids=["invalid", "slow"])
def test_an_org_report_does_not_ignore_a_bad_pattern(tmp_path, option, pattern):
    """The report covered all data views and exited 0, so a check in CI passed on the wrong data."""
    run = run_cli(["--org-report", option, pattern], Workspace.create(tmp_path))

    assert run.exit_code == 1, run.describe()
    assert f"Invalid {option} regex '{pattern}'" in run.stderr
    assert not run.requests

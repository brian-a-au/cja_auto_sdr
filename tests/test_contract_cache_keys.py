"""A cache never changes a result: with a cache and without one, the same input gives the same output.

A cache bug is an input that changes the result and does not change the key (a renamed column,
another profile, a flag of the run before). The tests change one input at a time and compare
the cached result with a fresh one. ``CACHES`` names the test of each cache in ``src``, so a
new cache needs a test or a reason.
"""

from __future__ import annotations

import ast
import inspect
import json
import logging
import os
import pickle
import random
import re
import shutil
from collections import OrderedDict
from contextlib import suppress
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pandas as pd
import pytest

import cja_auto_sdr
from cja_auto_sdr import generator
from cja_auto_sdr.api import cache as validation_caches
from cja_auto_sdr.api.quality import DataQualityChecker
from cja_auto_sdr.core.json_io import load_json_cached
from cja_auto_sdr.org.cache import OrgReportLock
from cja_auto_sdr.output import notion_registry
from tests.contract_harness import CREDENTIALS, DV_ID, FakeOrg, Workspace, healthy_org, run_cli
from tests.state_harness import Interleaver

SOURCE = Path(cja_auto_sdr.__file__).parent
LOGGER = logging.getLogger("contract.caches")

CACHES = {
    "api/cache.py:ValidationCache": "test_validation_result_is_the_same_with_and_without_a_cache",
    "api/cache.py:SharedValidationCache": "test_validation_result_is_the_same_with_and_without_a_cache",
    "core/json_io.py:_load_json_cached_by_stat": "test_a_replaced_json_file_is_read_again",
    "generator.py:DataViewCache": "test_each_part_of_the_credential_changes_the_listing_key",
    "org/cache.py:OrgReportCache": "test_org_report_is_the_same_with_a_warm_cache",
    "output/sdr/__init__.py:ExcelFormatCache": "no result: format objects of one workbook, keyed by all their properties",
    "core/config.py:CacheConfig": "no cache: the settings of one",
    "__main__.py:_fast_path_option_spec": "no input: the options of the parser",
    "generator.py:_option_flags": "no input: the options of the parser",
    "generator.py:_known_long_options": "no input: the options of the parser",
    "cli/agent_output.py:_known_long_options": "no input: the options of the parser",
    "pipeline/single.py:_process_single_dataview_signature": "no input: a function signature",
    "core/logging.py:_cached_startup_dependency_versions": "no input: the installed versions",
}
"""Each cache in ``src`` -> the test that changes its inputs, or the reason why it needs none."""


def caches_in_source() -> set[str]:
    """Return the classes whose name holds "Cache" and the functions with a cache decorator."""
    found = set()
    for path in SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                is_cache = "Cache" in node.name
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names = " ".join(ast.unparse(item) for item in node.decorator_list)
                is_cache = re.search(r"\b(lru_cache|cache|cached_property)\b", names) is not None
            else:
                continue
            if is_cache:
                found.add(f"{path.relative_to(SOURCE).as_posix()}:{node.name}")
    return found


def test_every_cache_has_a_test():
    found = caches_in_source()
    assert not found - set(CACHES), (
        f"No test changes the inputs of these caches: {sorted(found - set(CACHES))}. Add a test that changes each input "
        "in turn and compares the cached result with a fresh one, and name it in CACHES in tests/test_contract_cache_keys.py."
    )
    assert not set(CACHES) - found, f"CACHES names caches that are gone: {sorted(set(CACHES) - found)}"
    unknown = {name for name in CACHES.values() if name.startswith("test_")} - set(globals())
    assert not unknown, f"CACHES names tests that do not exist: {sorted(unknown)}"


# ---------------------------------------------------------------------------
# Validation cache
# ---------------------------------------------------------------------------

VALIDATION_CACHES = {
    name: cls
    for name, cls in inspect.getmembers(validation_caches, inspect.isclass)
    if cls.__module__ == validation_caches.__name__ and hasattr(cls, "get") and hasattr(cls, "put")
}


@pytest.fixture(params=VALIDATION_CACHES)
def cache_class(request):
    """Makes caches and ends their manager processes after the test."""
    made = []

    def make(**settings: int) -> Any:
        cache = VALIDATION_CACHES[request.param](logger=LOGGER, **settings)
        made.append(cache)
        return cache

    yield make
    for cache in made:
        getattr(cache, "shutdown", lambda: None)()


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "id": ["metrics/a", "metrics/b", "metrics/b", None],
            "name": ["A", "Twin", "Twin", "D"],
            "type": ["int", None, "string", "int"],
            "title": ["A", "", "B", "D"],
            "description": ["first", None, "third", "fourth"],
            "precision": [0, 1, 2, 3],
        }
    )


VALIDATION_INPUT = (_frame(), "Metrics", ["id", "name", "type"], ["id", "name", "title"])


def _validation_inputs() -> dict[str, tuple]:
    """The base input, and copies in which one thing differs."""
    frame, kind, required, critical = VALIDATION_INPUT
    changed: dict[str, tuple] = {"base": VALIDATION_INPUT}
    for column in frame.columns:
        changed[f"column {column} renamed"] = (frame.rename(columns={column: f"{column}_2"}), kind, required, critical)
        changed[f"column {column} removed"] = (frame.drop(columns=column), kind, required, critical)
        for row in range(len(frame)):
            other = frame.copy()
            other[column] = other[column].astype(object)
            other.loc[row, column] = "changed"
            changed[f"{column} of row {row} changed"] = (other, kind, required, critical)
    changed["two column names swapped"] = (
        frame.rename(columns={"title": "description", "description": "title"}), kind, required, critical,
    )  # fmt: skip
    changed["rows in another order"] = (frame.iloc[::-1].reset_index(drop=True), kind, required, critical)
    changed["rows in another order, old index"] = (frame.iloc[::-1], kind, required, critical)
    changed["one row less"] = (frame.iloc[:-1], kind, required, critical)
    changed["no rows"] = (frame.iloc[:0], kind, required, critical)
    changed["numbers as text"] = (frame.astype({"precision": str}), kind, required, critical)
    changed["another item type"] = (frame, "Dimensions", required, critical)
    changed["one required field more"] = (frame, kind, [*required, "context"], critical)
    changed["required fields in another order"] = (frame, kind, [*required[::-1], "x", "y"], critical)
    changed["required fields in a third order"] = (frame, kind, ["y", "x", *required], critical)
    changed["one critical field less"] = (frame, kind, required, critical[:-1])
    changed["critical fields in another order"] = (frame, kind, required, critical[::-1])
    changed["field moved between the lists"] = (frame, kind, [*required, "title"], critical[:-1])
    return changed


def _validate(arguments: tuple, cache: Any = None) -> list[dict]:
    checker = DataQualityChecker(LOGGER, validation_cache=cache)
    checker.check_all_quality_issues_optimized(*arguments)
    return checker.issues


def test_validation_result_is_the_same_with_and_without_a_cache(cache_class):
    """All inputs share one cache. Each one must get its own result, on the first and on the second lookup."""
    cache = cache_class(max_size=500)
    inputs = _validation_inputs()
    wrong = []
    for turn in ("first", "second"):
        for name, arguments in inputs.items():
            if _validate(arguments, cache) != _validate(arguments):
                wrong.append(f"{name} ({turn} lookup)")
    assert not wrong, f"The cache gives the result of another input for: {wrong}. Add the input to the cache key."
    assert cache.get_statistics()["hits"] >= len(inputs), "The second round did not come from the cache."


def test_a_cached_result_cannot_be_changed_from_outside(cache_class):
    cache = cache_class()
    _validate(VALIDATION_INPUT, cache)
    for issue in _validate(VALIDATION_INPUT, cache):
        issue.clear()
    assert _validate(VALIDATION_INPUT, cache) == _validate(VALIDATION_INPUT)


class SwitchingLock:
    """A lock that gives the turn to a random thread before it is taken."""

    def __init__(self, interleaver: Interleaver):
        self.interleaver = interleaver

    def __enter__(self) -> None:
        if self.interleaver.is_member():
            self.interleaver.switch()

    def __exit__(self, *_error: object) -> None:
        return None


def test_validations_that_run_together_keep_their_own_results():
    """Metrics and dimensions are checked in two threads that share the list of issues and the cache."""
    metrics = VALIDATION_INPUT
    dimensions = (metrics[0].iloc[::-1].assign(name="Same"), "Dimensions", *metrics[2:])
    for seed in range(20):
        cache, interleaver = validation_caches.ValidationCache(logger=LOGGER), Interleaver(seed)
        checker = DataQualityChecker(LOGGER, validation_cache=cache)
        checker._issues_lock = SwitchingLock(interleaver)
        check = checker.check_all_quality_issues_optimized
        interleaver.run({"metrics": lambda: check(*metrics), "dimensions": lambda: check(*dimensions)})
        assert not interleaver.errors
        for arguments in (metrics, dimensions):
            assert _validate(arguments, cache) == _validate(arguments), (
                f"seed {seed}: the cache holds issues of the other thread for {arguments[1]}. "
                "Collect the issues of one call in a local list."
            )


def test_a_worker_process_gets_the_same_shared_cache():
    """The shared cache goes to each worker as a pickle. A field that cannot be pickled stops the batch."""
    cache = validation_caches.SharedValidationCache(logger=LOGGER)
    try:
        in_worker = pickle.loads(pickle.dumps(cache))  # noqa: S301 - made in this line
        expected = _validate(VALIDATION_INPUT, in_worker)
        assert _validate(VALIDATION_INPUT, cache) == expected
        assert cache.get_statistics()["hits"] == 1, "The entry of the worker is not in the cache of the parent."
    finally:
        cache.shutdown()


@pytest.mark.parametrize("seed", range(3))
def test_the_cache_drops_the_entry_that_was_not_used_for_the_longest_time(cache_class, seed, monkeypatch):
    """Random reads, writes and waits give the same entries as a simple model of the documented rule."""
    size, ttl = 3, 50
    now = {"value": 1000.0}
    for clock in ("_local_cache_clock", "_shared_cache_clock"):
        monkeypatch.setattr(validation_caches, clock, lambda: now["value"], raising=False)
    monkeypatch.setattr(validation_caches.time, "time", lambda: now["value"])
    cache = cache_class(max_size=size, ttl_seconds=ttl)
    model: OrderedDict[str, tuple[int, float]] = OrderedDict()
    pick = random.Random(seed)
    steps = []
    for step in range(60):
        key = pick.choice("abcde")
        action = pick.choice(("get", "put", "put", "wait"))
        now["value"] += 60 if action == "wait" and pick.random() < 0.2 else 1
        steps.append((action, key))
        if action == "put":
            cache.put(None, "", [], [], [{"step": step}], cache_key=key)
            if key not in model:
                if len(model) >= size:
                    for old in [name for name, (_, written) in model.items() if now["value"] - written > ttl]:
                        del model[old]
                while len(model) >= size:
                    model.popitem(last=False)
            model[key] = (step, now["value"])
            model.move_to_end(key)
        elif action == "get":
            with patch.object(cache, "_generate_cache_key", lambda *_: key):
                found, _ = cache.get(None, "", [], [])
            expected = None
            if key in model:
                value, written = model[key]
                if now["value"] - written > ttl:
                    del model[key]
                else:
                    expected = value
                    model.move_to_end(key)
            assert (found[0]["step"] if found else None) == expected, f"seed {seed}, steps {steps}"


# ---------------------------------------------------------------------------
# Parsed JSON files
# ---------------------------------------------------------------------------


def test_a_replaced_json_file_is_read_again(tmp_path):
    """Size and time of a file say little: a copy or a git checkout can keep both."""
    path, other = tmp_path / "a.json", tmp_path / "b.json"

    def replace(content: str) -> None:
        old = path.stat()
        other.write_text(content, encoding="utf-8")
        os.utime(other, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(other, path)

    def rewrite(content: str) -> None:
        old = path.stat()
        path.write_text(content, encoding="utf-8")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns + 1_000))

    path.write_text('{"a": 1}', encoding="utf-8")
    assert load_json_cached(path) == {"a": 1}
    for change, content in (
        (replace, '{"a": 2}'),
        (rewrite, '{"a": 3}'),
        (rewrite, '{"a": 44}'),
        (replace, '{"a": 5}'),
    ):
        change(content)
        assert load_json_cached(path) == json.loads(content), f"{change.__name__}() with {content} was not noticed"


# ---------------------------------------------------------------------------
# Data view listing of one process
# ---------------------------------------------------------------------------


def test_each_part_of_the_credential_changes_the_listing_key(tmp_path):
    """Two profiles can use one config path. Their listings must not mix."""
    base: dict[str, Any] = {
        "config_file": str(tmp_path / "config.json"),
        "credential_source": "environment",
        "credentials": dict(CREDENTIALS),
        "profile": None,
    }
    parameters = set(inspect.signature(generator._build_data_view_cache_key).parameters)
    assert parameters == set(base), "Add the new parameter to this test, so that its change is checked too."
    keys = {"nothing": generator._build_data_view_cache_key(**base)}
    for name in ("config_file", "credential_source", "profile"):
        keys[name] = generator._build_data_view_cache_key(**(base | {name: "other"}))
    for name in CREDENTIALS:
        changed = base["credentials"] | {name: "other"}
        keys[f"credentials.{name}"] = generator._build_data_view_cache_key(**(base | {"credentials": changed}))
    shared = [name for name in keys if list(keys.values()).count(keys[name]) > 1]
    assert not shared, f"These inputs do not change the key: {shared}"
    assert CREDENTIALS["secret"] not in "".join(keys.values()), "The key holds the secret as text."


def test_a_name_is_looked_up_with_the_credential_of_the_run(tmp_path):
    """Two runs in one process, with one folder and two credentials, each find the data view of their own org."""
    workspace = Workspace.create(tmp_path)
    (workspace.root / "config.json").unlink()
    for dv_id, client in (("dv_of_one", "a" * 32), ("dv_of_two", "b" * 32)):
        org = healthy_org()
        org.data_views[0]["id"] = dv_id
        org.metrics[dv_id], org.dimensions[dv_id] = org.metrics.pop(DV_ID), org.dimensions.pop(DV_ID)
        env = {name.upper(): value for name, value in (CREDENTIALS | {"client_id": client}).items()}
        result = run_cli(("--list-metrics", "Contract One", "--format", "json"), workspace, org=org, env=env)
        assert any(dv_id in path for _, path in result.requests), result.describe()


# ---------------------------------------------------------------------------
# Notion rows
# ---------------------------------------------------------------------------


def test_a_row_id_belongs_to_one_database(tmp_path):
    """The registry is a cache of Notion IDs. A row of one database does not exist in another one."""
    path = notion_registry.get_registry_path(tmp_path)
    notion_registry.store_database_row_id(path, DV_ID, "row-1", data_source_id="one")
    lookup = notion_registry.lookup_database_row_id
    assert lookup(path, DV_ID, data_source_id="one") == "row-1"
    assert lookup(path, DV_ID, data_source_id="two") is None
    assert lookup(path, "dv_other", data_source_id="one") is None


# ---------------------------------------------------------------------------
# Org report cache
# ---------------------------------------------------------------------------

ORG_REPORT = ("--org-report", "--format", "json", "--output", "-", "--quiet")


def _org_switches() -> list[str]:
    """Every on/off option of the org report, from the parser."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True, enable_autocomplete=False)
    group = next(group for group in parser._action_groups if group.title == "Org-Wide Analysis")
    names = []
    for action in group._group_actions:
        if type(action).__name__ != "_StoreTrueAction":
            continue
        option = action.option_strings[-1]
        arguments = parse_arguments([*ORG_REPORT, option], enable_autocomplete=False)
        if option != "--org-report" and generator._infer_run_mode_enum(arguments).value == "org_report":
            names.append(option)
    return names


ORG_SWITCHES = _org_switches()
CACHE_SWITCHES = [option for option in ORG_SWITCHES if "cache" in option]
MANY = [option for option in ORG_SWITCHES if option.startswith("--include-")]


def _comparable(text: str) -> Any:
    """The report without the values that differ between any two runs."""

    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: strip(item)
                for key, item in value.items()
                if not re.search(r"generated|duration|timestamp|snapshot_id|content_hash|seconds", key)
            }
        return [strip(item) for item in value] if isinstance(value, list) else value

    return strip(json.loads(text))


def _org_run(workspace: Workspace, options: list[str], org: FakeOrg) -> tuple[int, Any]:
    result = run_cli((*ORG_REPORT, *options), workspace, org=org)
    with suppress(ValueError):
        return result.exit_code, _comparable(result.stdout)
    return result.exit_code, result.describe()


def _cache_file(workspace: Workspace) -> Path:
    return workspace.home / ".cja_auto_sdr" / "cache" / "org_report_cache.json"


class OrgRuns:
    """Runs with a warm cache and with none, in one workspace. The cold results are kept."""

    def __init__(self, tmp_path: Path):
        self.workspace = Workspace.create(tmp_path)
        self.saved = tmp_path / "saved_cache.json"

    def cold(self, options: list[str], org: FakeOrg) -> tuple[int, Any]:
        shutil.rmtree(self.workspace.home / ".cja_auto_sdr", ignore_errors=True)
        return _org_run(self.workspace, options, org)

    def fill(self, options: list[str], org: FakeOrg) -> None:
        self.cold(["--use-cache", *options], org)
        assert _cache_file(self.workspace).exists()
        shutil.copy(_cache_file(self.workspace), self.saved)

    def warm(self, options: list[str], org: FakeOrg) -> tuple[int, Any]:
        self.restore()
        return _org_run(self.workspace, ["--use-cache", *options], org)

    def restore(self) -> None:
        _cache_file(self.workspace).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.saved, _cache_file(self.workspace))


def test_org_report_is_the_same_with_a_warm_cache(tmp_path):
    """Fill the cache with a run without options and with one that fetches everything. Then try each option."""
    runs, org = OrgRuns(tmp_path), healthy_org()
    assert MANY, "No option of the org report starts with --include- any more. Choose the ones that fetch more."
    expected = {option: runs.cold([option], org) for option in ORG_SWITCHES if option not in CACHE_SWITCHES}
    expected["no option"] = runs.cold([], org)
    wrong = []
    for first in ([], MANY):
        runs.fill(first, org)
        for option, cold in expected.items():
            if runs.warm([option] if option.startswith("--") else [], org) != cold:
                wrong.append(f"{option} after a run with {first or 'no option'}")
    assert not wrong, (
        f"The org cache changes the report for: {wrong}. An entry must hold all that the options of this run need, "
        "and the report must not show what only the earlier run asked for."
    )


@pytest.mark.parametrize("endpoint", [r"/metrics$", r"/dimensions$", r"/dataviews/[^/]+$"])
@pytest.mark.parametrize(
    "answer", [{"status": 500, "body": {"errorCode": "x", "message": "x"}}, {"raise": "ConnectionError"}]
)
def test_a_failed_request_is_not_kept(endpoint, answer, tmp_path):
    """After an API error the next run must ask again, and not show the gap from the cache."""
    runs, org = OrgRuns(tmp_path), healthy_org()
    org.not_in_listing = ["owner"]  # then the report asks for each data view
    options = ["--include-metadata", "--include-names"]
    cold = runs.cold(options, org)
    failed = runs.cold(["--use-cache", *options], org.fail(endpoint, **answer))
    assert failed != cold, f"The report does not ask for {endpoint} any more, so this test checks nothing."
    warm = _org_run(runs.workspace, ["--use-cache", *options], org)
    assert warm == cold, f"The answer to a failed request for {endpoint} came from the cache in the next run."


@pytest.mark.parametrize("field", ["name", "modifiedDate"])
@pytest.mark.parametrize("options", [[], ["--validate-cache"]], ids=["by age", "validated"])
def test_a_changed_listing_shows_in_the_next_report(field, options, tmp_path):
    """The listing is fetched in every run, so its values come from this run and not from the cache."""
    runs, org = OrgRuns(tmp_path), healthy_org()
    changed = org.clone()
    changed.data_views[0][field] = {"name": "New name", "modifiedDate": "2026-04-04T10:00:00Z"}[field]
    if field == "modifiedDate" and options:
        changed.metrics[DV_ID].pop()
    runs.fill(options, org)
    assert runs.warm(options, changed) == runs.cold(options, changed)


@pytest.mark.parametrize("option", [option for option in CACHE_SWITCHES if re.search("refresh|clear", option)])
def test_a_cleared_cache_is_not_used(option, tmp_path):
    """The option works with and without --use-cache."""
    runs, org = OrgRuns(tmp_path), healthy_org()
    changed = org.clone()
    changed.metrics[DV_ID].pop()
    runs.fill([], org)
    assert runs.warm([option], changed) == runs.cold([], changed)
    runs.restore()
    _org_run(runs.workspace, [option], org)
    content = json.loads(_cache_file(runs.workspace).read_text(encoding="utf-8"))
    assert DV_ID not in content, f"{option} without --use-cache left the old entries in the cache."


@pytest.mark.parametrize("options", [[], ["--validate-cache"]], ids=["by age", "validated"])
@pytest.mark.parametrize("fetched", [[], MANY], ids=["plain", "everything"])
def test_an_unchanged_data_view_is_not_fetched_again(options, fetched, tmp_path):
    """The report is right without this too, only slow. So count the requests."""
    runs, org = OrgRuns(tmp_path), healthy_org()
    runs.fill([*options, *fetched], org)
    runs.restore()
    second = run_cli((*ORG_REPORT, "--use-cache", *options, *fetched), runs.workspace, org=org)
    again = [path for _method, path in second.requests if re.search(r"/(metrics|dimensions)$", path)]
    assert second.exit_code == 0, second.describe()
    assert not again, f"The cache was filled by the same command, but the second run asked again for {again}."


def test_a_cache_that_cannot_be_written_does_not_stop_the_report(tmp_path):
    """A file is in the place of each folder that the report fills. The lock is the exception: it must work."""
    runs, org = OrgRuns(tmp_path), healthy_org()
    options = ["--use-cache"]
    cold = runs.cold(options, org)
    state = runs.workspace.home / ".cja_auto_sdr"
    folders = [path.name for path in state.iterdir() if path.is_dir() and path.name != "locks"]
    assert folders, "The report keeps no state any more, so this test checks nothing."
    for name in folders:
        shutil.rmtree(state)
        state.mkdir()
        (state / name).write_text("a file")
        assert _org_run(runs.workspace, options, org) == cold, f"The report needs the folder {name}."


def test_a_refused_run_changes_nothing(tmp_path):
    """While another run holds the org lock, a second one stops, with any option, and leaves every file as it was."""
    runs, org = OrgRuns(tmp_path), healthy_org()
    runs.fill([], org)
    home = runs.workspace.home / ".cja_auto_sdr"

    def state() -> dict[str, tuple[int, int]]:
        return {
            str(path): (path.stat().st_mtime_ns, path.stat().st_ino)
            for path in home.rglob("*")
            if path.is_file() and "locks" not in path.parts
        }

    before = state()
    assert before
    with OrgReportLock(CREDENTIALS["org_id"], lock_dir=home / "locks") as lock:
        assert lock.acquired
        for option in ORG_SWITCHES:
            result = run_cli((*ORG_REPORT, "--use-cache", option), runs.workspace, org=org)
            assert result.exit_code != 0, f"{option} ran while another run held the lock.\n" + result.describe()
            assert state() == before, f"The refused run with {option} changed the cache or the snapshots."
            assert not result.written, f"The refused run with {option} wrote {sorted(result.written)}"

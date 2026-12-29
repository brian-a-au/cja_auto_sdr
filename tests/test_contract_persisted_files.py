"""Every file that the tool writes and reads again survives damage, two writers and a stopped process.

``STORES`` holds one entry for each kind of file. ``test_every_json_reader_belongs_to_a_store``
finds the functions in ``src`` that parse JSON, so a new reader needs an entry (or a reason in
``NOT_A_STORE``). The same questions are then asked of each store:

* Any key removed, null or of a wrong type, and any cut or binary file: the reader raises an
  exception that it declares, or it skips the file. A traceback is a bug.
* Reading is pure: the same file gives the same result later, and reading changes no file.
* A write that stops at any file call leaves the old file or the new file, never a part of one.
"""

from __future__ import annotations

import ast
import json
import logging
import os
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import cja_auto_sdr
from cja_auto_sdr import generator
from cja_auto_sdr.api.quality_policy import load_quality_policy
from cja_auto_sdr.core import credentials, json_io, profiles
from cja_auto_sdr.core.config_validation import validate_config_file
from cja_auto_sdr.core.exceptions import ProfileConfigError
from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.diff.models import DataViewSnapshot
from cja_auto_sdr.diff.snapshot import SnapshotManager
from cja_auto_sdr.org.cache import OrgReportCache
from cja_auto_sdr.org.models import DataViewSummary
from cja_auto_sdr.org.trending import build_trending, discover_snapshots
from cja_auto_sdr.output import notion_registry
from tests.contract_harness import CREDENTIALS, DV_ID, Workspace, component, run_cli
from tests.state_harness import Killed, OsCalls, damaged_files, damaged_payloads, kill_at

SOURCE = Path(cja_auto_sdr.__file__).parent
LOGGER = logging.getLogger("contract.persisted")


@dataclass(frozen=True)
class Store:
    """One kind of file: how the tool writes it, how the tool reads it, and what the reader may raise."""

    name: str
    write: Callable[[Path, Any], Path]
    """Write a valid file below a folder with the tool's own writer, and return its path."""
    read: Callable[[Path], Any]
    """Read the file in every way that the tool reads it, and use the values as the tool does."""
    raises: tuple[type[BaseException], ...] = ()
    """The exceptions that the callers of the reader turn into an error message. Empty: it skips a bad file."""
    readers: tuple[str, ...] = ()
    """The functions of ``src`` that parse this file, as ``module.py:function``."""
    depth: int = 3
    """How many levels of the file are damaged. The history reader looks at the rows of an org snapshot (3)."""


# ---------------------------------------------------------------------------
# The stores
# ---------------------------------------------------------------------------


def a_snapshot() -> DataViewSnapshot:
    return DataViewSnapshot(
        created_at="2026-02-03T10:00:00+00:00",
        data_view_id=DV_ID,
        data_view_name="Contract One",
        owner="Owner One",
        description="",
        metrics=[component("metrics", "orders", "Orders", description=float("nan"))],
        dimensions=[component("dimensions", "page", "Page", tags=None)],
        calculated_metrics_inventory=[],
        segments_inventory=[{"segment_id": "s1", "segment_name": "S", "definition_json": "{}"}],
    )


def write_snapshot(folder: Path, _report: Any) -> Path:
    return Path(SnapshotManager(LOGGER).save_snapshot(a_snapshot(), str(folder / "snapshot.json")))


def read_snapshot(path: Path) -> Any:
    snapshot = SnapshotManager(LOGGER).load_snapshot(str(path))
    result = DataViewComparator(LOGGER, include_calc_metrics=True, include_segments=True).compare(
        snapshot, SnapshotManager(LOGGER).load_snapshot(str(path)), "a", "b"
    )
    return snapshot.to_dict(), snapshot.get_inventory_summary(), result.summary.has_changes


def read_snapshot_folder(path: Path) -> Any:
    manager = SnapshotManager(LOGGER)
    listed = manager.list_snapshots(str(path.parent))
    latest = manager.get_most_recent_snapshot(str(path.parent), DV_ID)
    manager.apply_retention_policy(str(path.parent), DV_ID, keep_last=1)
    manager.apply_date_retention_policy(str(path.parent), "*", keep_since_days=36500)
    return listed, latest


def write_org_snapshot(folder: Path, report: Any) -> Path:
    return OrgReportCache(cache_dir=folder).save_org_report_snapshot(generator.build_org_report_json_data(report))


def read_org_history(path: Path) -> Any:
    root = next(parent for parent in path.parents if parent.name == "org_report_snapshots").parent
    cache = OrgReportCache(cache_dir=root, logger=LOGGER)
    listed = cache.list_org_report_snapshots()
    cache.prune_org_report_snapshots(keep_last=1, keep_since_days=36500)
    window = discover_snapshots(root, window_size=5)
    return listed, repr(build_trending(window) if len(window) > 1 else window)


def read_one_org_snapshot(path: Path) -> Any:
    return OrgReportCache(cache_dir=path.parent, logger=LOGGER).inspect_org_report_snapshot(path)


def a_summary(dv_id: str = DV_ID) -> DataViewSummary:
    return DataViewSummary(
        data_view_id=dv_id,
        data_view_name="Contract One",
        metric_ids={"metrics/orders"},
        dimension_ids={"dimensions/page"},
        metric_count=1,
        dimension_count=1,
        metric_names={"metrics/orders": "Orders"},
        dimension_names={"dimensions/page": "Page"},
        owner="Owner One",
        modified="2026-03-02T10:00:00Z",
        has_description=True,
    )


def write_org_cache(folder: Path, _report: Any) -> Path:
    cache = OrgReportCache(cache_dir=folder)
    cache.put(a_summary(), include_names=True, include_metadata=True, include_component_types=True)
    return cache.cache_file


def read_org_cache(path: Path) -> Any:
    cache = OrgReportCache(cache_dir=path.parent, logger=LOGGER)
    summary = cache.get(DV_ID, max_age_hours=10**6, required_flags={"include_names": True})
    if summary is not None:
        assert summary.total_components >= 0
        assert sorted([*summary.metric_ids, *summary.dimension_ids]) is not None
    return summary, cache.has_valid_entry(DV_ID), cache.get_cached_modified(DV_ID), cache.get_stats()["entries"]


def write_registry(folder: Path, _report: Any) -> Path:
    path = notion_registry.get_registry_path(folder)
    notion_registry.store_page_id(path, DV_ID, "page-1")
    notion_registry.store_database_row_id(path, DV_ID, "row-1", data_source_id="source-1")
    notion_registry.add_orphaned_page_id(path, DV_ID, "page-0")
    return path


def read_registry(path: Path) -> Any:
    from cja_auto_sdr.output.writers.notion import prune_notion_orphans

    prune_notion_orphans(str(path.parent), LOGGER, dry_run=True)
    found = (
        notion_registry.lookup_page_id(path, DV_ID),
        notion_registry.lookup_database_row_id(path, DV_ID),
        notion_registry.lookup_database_row_id(path, DV_ID, data_source_id="source-1"),
        *notion_registry.lookup_orphaned_page_ids(path, DV_ID),
    )
    assert all(value is None or isinstance(value, str) for value in found), f"an ID that is no text: {found}"
    return found


def write_credentials(folder: Path, _report: Any) -> Path:
    path = folder / "orgs" / "contract" / "config.json"
    json_io.write_json_atomic(path, CREDENTIALS, indent=2, file_mode=0o600)
    return path


def read_profile(path: Path) -> Any:
    with patch.dict(os.environ, {"CJA_HOME": str(path.parents[2])}):
        name = path.parent.name
        profiles.list_profiles("json")
        profiles.list_profiles("table")
        quiet = profiles.read_profile_credentials_quietly(name)
        loaded = profiles.load_profile_credentials(name, LOGGER)
        profiles.show_profile(name)
    assert quiet == loaded, "Two readers of the profile disagree."
    return loaded


def read_config_file(path: Path) -> Any:
    found = credentials.lookup_credential(config_file=path, config_file_given=True, logger=LOGGER)
    validate_config_file(path, LOGGER)
    generator.show_config_status(str(path), output_json=True)
    generator.show_config_status(str(path))
    credentials.JsonFileCredentialLoader(path).load(LOGGER)
    if found.ok:
        assert found.credential == credentials.read_config_credentials_quietly(path)
    return found.ok, found.credential, [problem["code"] for problem in found.problems]


def write_policy(folder: Path, _report: Any) -> Path:
    path = folder / "policy.json"
    policy = {"quality_policy": {"fail_on_quality": "HIGH", "quality_report": "json", "max_issues": 5}}
    path.write_text(json.dumps(policy), encoding="utf-8")
    return path


def write_sdr_json(folder: Path, _report: Any) -> Path:
    workspace = Workspace.create(folder)
    return workspace.make_sdr_json()


def read_sdr_json(path: Path) -> Any:
    received = {}
    with patch("cja_auto_sdr.output.writers.notion.write_notion_output", lambda **kwargs: received.update(kwargs)):
        generator._push_to_notion_from_json(str(path))
    return {name: frame.shape for name, frame in received["data_dict"].items()}


STORES = (
    Store("snapshot", write_snapshot, read_snapshot, (ValueError, OSError), ("diff/snapshot.py:load_snapshot",)),
    Store("snapshot folder", write_snapshot, read_snapshot_folder, (), ("diff/snapshot.py:list_snapshots",), depth=2),
    Store(
        "org snapshot history",
        write_org_snapshot,
        read_org_history,
        (),
        ("org/trending.py:_load_snapshot_from_file", "org/cache.py:_load_org_report_snapshot_metadata"),
    ),
    Store("one org snapshot", write_org_snapshot, read_one_org_snapshot, (ValueError, OSError), depth=2),
    Store(
        "org baseline", write_org_snapshot, None, (ValueError, OSError), ("generator.py:compare_org_reports",), depth=2
    ),
    Store("org cache", write_org_cache, read_org_cache, (), ("org/cache.py:_read_disk_entries",)),
    Store("Notion registry", write_registry, read_registry, (), ("output/notion_registry.py:_parse_registry",)),
    Store(
        "profile",
        write_credentials,
        read_profile,
        (ProfileConfigError,),
        (
            "core/profiles.py:load_profile_config_json",
            "core/profiles.py:_read_profile_org_id",
            "core/credentials.py:credential_file_problem",
        ),
    ),
    Store(
        "config file",
        write_credentials,
        read_config_file,
        (),
        (
            "core/credentials.py:_load_impl",
            "core/credentials.py:_read_json_file",
            "core/credentials.py:read_config_credentials_quietly",
            "core/config_validation.py:validate_config_file",
            "cli/commands/config.py:_read_config_status_file",
        ),
    ),
    Store(
        "profile import source",
        write_credentials,
        lambda path: (profiles.load_profile_import_source(path), profiles.load_profile_import_source(path.parent)),
        (ValueError, OSError),
        ("core/profiles.py:load_profile_import_source",),
    ),
    Store(
        "quality policy",
        write_policy,
        load_quality_policy,
        (ValueError, OSError),
        ("api/quality_policy.py:load_quality_policy",),
    ),
    Store(
        "SDR JSON", write_sdr_json, read_sdr_json, (SystemExit,), ("generator.py:_push_to_notion_from_json",), depth=2
    ),
)

NOT_A_STORE = {
    "core/json_io.py:load_json": "the shared parse step; its callers are listed as readers",
    "core/json_io.py:parse_json": "the shared parse step; its callers are listed as readers",
    "core/json_io.py:_load_json_cached_by_stat": "the shared parse step; its callers are listed as readers",
    "core/locks/backends.py:_read_info_path": "tests/test_contract_locks.py damages the lock files",
    "output/csv_staging.py:csv_bundle_size": "reads the manifest that the same run wrote a moment before",
}
"""Functions that parse JSON and that read no stored file, with the reason."""

IDS = [store.name for store in STORES]


@pytest.fixture
def stores(rich_org_report_result):
    """Give the baseline store its reader, which needs the report of the current run."""

    def read_baseline(path: Path) -> Any:
        return repr(generator.compare_org_reports(rich_org_report_result, str(path)))

    def prepare(store: Store, folder: Path) -> tuple[Path, Callable[[Path], Any]]:
        folder.mkdir(parents=True, exist_ok=True)
        return store.write(folder, rich_org_report_result), store.read or read_baseline

    return prepare


def json_readers() -> set[str]:
    """Return ``module.py:function`` for each function in ``src`` that parses the JSON text of a file."""
    found = set()
    for path in SOURCE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            calls = {ast.unparse(node.func) for node in ast.walk(function) if isinstance(node, ast.Call)}
            opens = any(name.split(".")[-1] in {"open", "read_text", "read_bytes"} for name in calls)
            arguments = {argument.arg for argument in function.args.args}
            parses = calls & {"json.load", "load_json", "load_json_cached"} or (
                calls & {"json.loads", "parse_json"} and (opens or "text" in arguments)
            )
            if parses:
                found.add(f"{path.relative_to(SOURCE).as_posix()}:{function.name}")
    return found


def test_every_json_reader_belongs_to_a_store():
    known = {reader for store in STORES for reader in store.readers} | set(NOT_A_STORE)
    found = json_readers()
    assert not found - known, (
        f"These functions parse a stored file and no test damages that file: {sorted(found - known)}. "
        "Add a Store to STORES in tests/test_contract_persisted_files.py, or a reason to NOT_A_STORE."
    )
    assert not known - found, (
        f"STORES or NOT_A_STORE names functions that parse no JSON any more: {sorted(known - found)}"
    )


# ---------------------------------------------------------------------------
# The questions
# ---------------------------------------------------------------------------


def files_below(folder: Path) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}


@pytest.mark.parametrize("store", STORES, ids=IDS)
def test_a_damaged_file_is_an_error_message_and_not_a_traceback(store, stores, tmp_path, capsys):
    path, read = stores(store, tmp_path / "store")
    text = path.read_text(encoding="utf-8")
    contents = [
        (name, json.dumps(payload).encode()) for name, payload in damaged_payloads(json.loads(text), depth=store.depth)
    ]
    problems: dict[str, str] = {}
    for name, content in [*contents, *damaged_files(text)]:
        path.write_bytes(content)
        json_io.load_json_cached.cache_clear()
        try:
            read(path)
        except store.raises:
            pass  # the documented error for a damaged file
        except (Exception, SystemExit) as error:
            problems.setdefault(f"{type(error).__name__}: {str(error)[:90]}", name)
        capsys.readouterr()
    assert not problems, (
        f"The reader of the {store.name} file raises exceptions that no caller expects. Check the shape of the "
        "value before use, or add the type to the except clause of the reader.\n"
        + "\n".join(f"{name}: {error}" for error, name in problems.items())
    )


SILENT_READERS = {
    "Notion registry": "a run that looks an ID up also stores one, and the store moves the file aside with a warning",
}
"""Stores whose reader leaves a damaged file out without a word, with the reason."""


def _is_json(content: bytes) -> bool:
    try:
        json.loads(content.decode("utf-8"))
    except ValueError:
        return False
    return True


@pytest.mark.parametrize("store", STORES, ids=IDS)
def test_a_damaged_file_is_named(store, stores, tmp_path, capsys, caplog):
    """A file that the tool cannot read and leaves out without a word looks as if it was never there."""
    path, read = stores(store, tmp_path / "store")
    raw = path.read_bytes()
    healthy = None
    with suppress(store.raises):
        healthy = read(path)
    silent = []
    # Content that is JSON of another shape can be a file of another program.
    damaged = {name: content for name, content in damaged_files(raw.decode("utf-8")) if not _is_json(content)}
    for name, content in damaged.items():
        path.write_bytes(content)
        json_io.load_json_cached.cache_clear()
        capsys.readouterr()
        caplog.clear()
        try:
            result = read(path)
        except store.raises:
            continue
        printed = capsys.readouterr()
        warned = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
        if result != healthy and not any(path.name in text for text in (printed.out, printed.err, *warned)):
            silent.append(name)
    if store.name in SILENT_READERS:
        assert silent, f"The reader of {store.name} names a damaged file now. Remove it from SILENT_READERS."
        return
    assert not silent, (
        f"The reader of the {store.name} file gives no error and no warning that names it: {silent}. "
        "Log a warning with the path before you leave the file out."
    )


@pytest.mark.parametrize("store", STORES, ids=IDS)
def test_reading_is_pure(store, stores, tmp_path, capsys):
    """A field that is missing in the file must not be filled with the time of the reading."""
    folder = tmp_path / "store"
    path, read = stores(store, folder)
    payload = json.loads(path.read_text(encoding="utf-8"))
    for key in [None, *payload]:
        changed = {name: value for name, value in payload.items() if name != key}
        path.write_text(json.dumps(changed), encoding="utf-8")
        with suppress(OSError):
            os.utime(path, (1_770_000_000,) * 2)
        before = files_below(folder)
        results = []
        for _ in range(2):
            json_io.load_json_cached.cache_clear()
            try:
                results.append(read(path))
            except store.raises as error:
                results.append(str(error))
        capsys.readouterr()
        assert results[0] == results[1], f"{store.name} without {key!r}: two readings of one file differ."
        assert files_below(folder) == before, f"{store.name} without {key!r}: reading changed a file."


SELF_WRITTEN = [store for store in STORES if store.name not in ("quality policy", "SDR JSON", "org baseline")]


@pytest.mark.parametrize("store", SELF_WRITTEN, ids=[store.name for store in SELF_WRITTEN])
def test_a_write_that_stops_leaves_a_whole_file(store, stores, tmp_path, monkeypatch, capsys):
    """The process ends at each file call of the second write. The old or the new file must be there, whole."""
    monkeypatch.setattr(os, "fsync", lambda _fd: None)
    for position in range(500):
        folder = tmp_path / str(position)
        path, read = stores(store, folder)
        calls = OsCalls(folder, kill_at(position))
        with calls.installed():
            try:
                again = stores(store, folder)[0]
                complete = True
            except Killed:
                again, complete = path, False
        calls.close_all()
        for left in (path, again):
            content = left.read_text(encoding="utf-8")
            assert isinstance(json.loads(content), dict), f"file call {position} left a cut {store.name} file"
        json_io.load_json_cached.cache_clear()
        read(path)
        capsys.readouterr()
        if complete:
            return
    pytest.fail("the write never came to its end")


# ---------------------------------------------------------------------------
# Round trips
# ---------------------------------------------------------------------------


def test_a_saved_snapshot_equals_the_live_one(tmp_path):
    """NaN, null and empty lists of the live data must not become a change after a save and a load."""
    manager = SnapshotManager(LOGGER)
    live = a_snapshot()
    path = manager.save_snapshot(live, str(tmp_path / "s.json"))
    loaded = manager.load_snapshot(path)
    result = DataViewComparator(LOGGER, include_calc_metrics=True, include_segments=True).compare(live, loaded)
    assert not result.summary.has_changes, result.summary
    assert loaded.get_inventory_summary() == live.get_inventory_summary()
    text = Path(path).read_text(encoding="utf-8")
    assert Path(manager.save_snapshot(loaded, path)).read_text(encoding="utf-8") == text


def test_a_saved_run_shows_no_change_against_itself(tmp_path):
    """The same through the CLI: save a snapshot, then compare the unchanged data view with it."""
    workspace = Workspace.create(tmp_path)
    saved = run_cli((DV_ID, "--snapshot", "one.json", "--include-segments", "--include-calculated"), workspace)
    assert saved.exit_code == 0, saved.describe()
    result = run_cli(
        (
            DV_ID,
            "--diff-snapshot",
            "one.json",
            "--include-segments",
            "--include-calculated",
            "--include-metadata-changes",
        ),
        workspace,
    )
    assert result.exit_code == 0, "An unchanged data view shows changes.\n" + result.describe()


def test_org_cache_returns_what_was_stored(tmp_path):
    cache = OrgReportCache(cache_dir=tmp_path)
    cache.put(a_summary(), include_names=True, include_metadata=True, include_component_types=True)
    assert OrgReportCache(cache_dir=tmp_path).get(DV_ID) == a_summary()


# ---------------------------------------------------------------------------
# Two writers, and a damaged file before a write
# ---------------------------------------------------------------------------


def test_two_runs_that_share_the_org_cache_keep_both_entries(tmp_path):
    """The cache file is shared by all orgs. A run must not write its old copy over the entries of another."""
    first, second = OrgReportCache(cache_dir=tmp_path), OrgReportCache(cache_dir=tmp_path)
    first.put(a_summary("dv_a"))
    second.put(a_summary("dv_b"))
    first.put(a_summary("dv_c"))
    after = OrgReportCache(cache_dir=tmp_path)
    assert [after.has_valid_entry(dv_id) for dv_id in ("dv_a", "dv_b", "dv_c")] == [True] * 3
    second.invalidate("dv_b")
    assert OrgReportCache(cache_dir=tmp_path).has_valid_entry("dv_c")


def test_notion_registry_changes_only_under_its_lock(tmp_path):
    """Every public function of the registry that takes its path reads the file under the registry lock."""
    import inspect

    path = write_registry(tmp_path, None)
    values = {"data_view_id": DV_ID, "page_id": "p", "database_row_id": "r", "page_ids": ["page-0"]}
    real_lock, held = notion_registry._exclusive_registry_lock, []
    checked = []

    def lock(registry_path):
        context = real_lock(registry_path)

        class Watch:
            def __enter__(self):
                context.__enter__()
                held.append(1)

            def __exit__(self, *error):
                held.pop()
                return context.__exit__(*error)

        return Watch()

    def parse(text, _real=notion_registry._parse_registry):
        checked.append(bool(held))
        return _real(text)

    with (
        patch.object(notion_registry, "_exclusive_registry_lock", lock),
        patch.object(notion_registry, "_parse_registry", parse),
    ):
        for name, function in inspect.getmembers(notion_registry, inspect.isfunction):
            parameters = inspect.signature(function).parameters
            if (
                name.startswith("_")
                or function.__module__ != notion_registry.__name__
                or "registry_path" not in parameters
            ):
                continue
            checked.clear()
            function(path, *[values[p] for p, d in parameters.items() if p in values and d.default is d.empty])
            assert checked, f"{name}() did not read the registry"
            assert all(checked), f"{name}() reads the registry without its lock, so it can see a half finished change."


@pytest.mark.parametrize("damage", [name for name, _ in damaged_files("{}")])
def test_a_damaged_registry_is_never_overwritten(damage, tmp_path):
    """The IDs in a damaged registry exist nowhere else. A store must keep the old content in a file."""
    path = write_registry(tmp_path, None)
    content = dict(damaged_files(path.read_text(encoding="utf-8")))[damage]
    path.write_bytes(content)
    for function, arguments in (
        (notion_registry.store_page_id, ("dv_new", "page-9")),
        (notion_registry.add_orphaned_page_id, ("dv_new", "page-8")),
        (notion_registry.remove_orphaned_page_ids, ("dv_new", ["page-8"])),
    ):
        function(path, *arguments)
    assert notion_registry.lookup_page_id(path, "dv_new") == "page-9"
    lost = content not in files_below(tmp_path).values() and content != b"{}"  # an empty registry holds no IDs
    assert not lost, "The damaged registry was overwritten, and its page IDs are lost."


# ---------------------------------------------------------------------------
# Dates in stored files
# ---------------------------------------------------------------------------

SAME_ORDER = (
    "2026-01-01T00:30:00+02:00",
    "2025-12-31T23:00:00+00:00",
    "2026-01-01T01:00:00Z",
    "2025-12-31T23:30:00-05:00",
    "2026-07-01T12:00:00+09:00",
)
"""Dates in the order of time. Their texts are in another order."""


def test_snapshots_are_sorted_by_time_and_not_by_text(tmp_path):
    manager = SnapshotManager(LOGGER)
    for number, moment in enumerate(SAME_ORDER):
        snapshot = a_snapshot()
        snapshot.created_at = moment
        manager.save_snapshot(snapshot, str(tmp_path / f"{9 - number}.json"))
    listed = [row["created_at"] for row in manager.list_snapshots(str(tmp_path))]
    assert listed == list(reversed(SAME_ORDER))
    manager.apply_retention_policy(str(tmp_path), DV_ID, keep_last=2)
    assert [row["created_at"] for row in manager.list_snapshots(str(tmp_path))] == listed[:2]


@pytest.mark.parametrize(
    "name", ["Europe/Berlin", "", ":", "/", "/etc", "/etc/hosts", "../x", "No/Zone", "\u00fc", "UTC+3"]
)
def test_a_date_without_offset_is_read_with_any_time_zone_setting(name, tmp_path, monkeypatch):
    """TZ comes from the user. A value that is no zone name must not stop the reading of old snapshots."""
    monkeypatch.setenv("TZ", name)
    manager = SnapshotManager(LOGGER)
    parsed = manager._parse_snapshot_created_at("2026-07-01T12:00:00")
    assert abs(parsed - datetime(2026, 7, 1, 12, tzinfo=UTC)) < timedelta(hours=15)
    if name == "Europe/Berlin":
        winter = manager._parse_snapshot_created_at("2026-01-01T12:00:00")
        assert (parsed.hour, winter.hour) == (10, 11), "Summer time is not taken from the date itself."

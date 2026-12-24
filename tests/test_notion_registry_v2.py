"""Registry v2 (dict entry) migration + round-trip tests."""

from __future__ import annotations

import json
from pathlib import Path

from cja_auto_sdr.output.notion_registry import (
    add_orphaned_page_id,
    get_registry_path,
    load_registry,
    lookup_database_row_id,
    lookup_orphaned_page_ids,
    lookup_page_id,
    remove_orphaned_page_ids,
    store_database_row_id,
    store_page_id,
)


def test_loads_v1_string_entries_as_v2_dict(tmp_path: Path) -> None:
    """A legacy {dv_id: page_id} file is read as {dv_id: {"page_id": ...}}."""
    path = get_registry_path(tmp_path)
    path.write_text(json.dumps({"dv1": "page-abc"}), encoding="utf-8")

    reg = load_registry(path)

    assert reg == {"dv1": {"page_id": "page-abc", "database_row_id": None, "orphaned_page_ids": []}}


def test_lookup_page_id_works_on_legacy_format(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    path.write_text(json.dumps({"dv1": "page-abc"}), encoding="utf-8")

    assert lookup_page_id(path, "dv1") == "page-abc"
    assert lookup_database_row_id(path, "dv1") is None


def test_store_page_id_writes_v2_dict_entry(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)

    store_page_id(path, "dv1", "page-xyz")

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw == {"dv1": {"page_id": "page-xyz", "database_row_id": None, "orphaned_page_ids": []}}


def test_store_database_row_id_preserves_page_id(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    store_page_id(path, "dv1", "page-xyz")

    store_database_row_id(path, "dv1", "row-123")

    assert lookup_page_id(path, "dv1") == "page-xyz"
    assert lookup_database_row_id(path, "dv1") == "row-123"


def test_store_page_id_preserves_existing_database_row_id(tmp_path: Path) -> None:
    """Refreshing the page must not blow away the linked DB row."""
    path = get_registry_path(tmp_path)
    store_page_id(path, "dv1", "page-old")
    store_database_row_id(path, "dv1", "row-123")

    store_page_id(path, "dv1", "page-new")

    assert lookup_page_id(path, "dv1") == "page-new"
    assert lookup_database_row_id(path, "dv1") == "row-123"


def test_missing_dv_returns_none(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    assert lookup_page_id(path, "nope") is None
    assert lookup_database_row_id(path, "nope") is None


def test_corrupt_file_treated_as_empty(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    path.write_bytes(b"\xff\xfe\xfd")
    assert load_registry(path) == {}


def test_load_normalizes_missing_orphans_to_empty_list(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    path.write_text(json.dumps({"dv1": {"page_id": "p1", "database_row_id": "r1"}}), encoding="utf-8")
    assert load_registry(path)["dv1"]["orphaned_page_ids"] == []


def test_add_orphaned_page_id_appends_and_dedups(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    store_page_id(path, "dv1", "p-new")
    add_orphaned_page_id(path, "dv1", "p-old")
    add_orphaned_page_id(path, "dv1", "p-old")  # dedup
    add_orphaned_page_id(path, "dv1", "p-older")
    assert lookup_orphaned_page_ids(path, "dv1") == ["p-old", "p-older"]
    assert lookup_page_id(path, "dv1") == "p-new"  # current page untouched


def test_remove_orphaned_page_ids_drops_pruned(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    add_orphaned_page_id(path, "dv1", "p-old")
    add_orphaned_page_id(path, "dv1", "p-older")
    remove_orphaned_page_ids(path, "dv1", ["p-old"])
    assert lookup_orphaned_page_ids(path, "dv1") == ["p-older"]


def test_lookup_orphans_missing_dv_returns_empty(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    assert lookup_orphaned_page_ids(path, "nope") == []


def test_lookup_takes_registry_lock(tmp_path: Path, monkeypatch) -> None:
    from contextlib import contextmanager

    from cja_auto_sdr.output import notion_registry

    reg = tmp_path / ".notion_page_registry.json"
    reg.write_text(json.dumps({"dv_1": {"page_id": "p", "database_row_id": "r", "orphaned_page_ids": ["o"]}}))
    entered: list[Path] = []

    @contextmanager
    def recording_lock(path):
        entered.append(path)
        yield

    monkeypatch.setattr(notion_registry, "_exclusive_registry_lock", recording_lock)
    assert notion_registry.lookup_page_id(reg, "dv_1") == "p"
    assert len(entered) == 1
    assert notion_registry.lookup_database_row_id(reg, "dv_1") == "r"
    assert len(entered) == 2
    assert notion_registry.lookup_orphaned_page_ids(reg, "dv_1") == ["o"]
    assert len(entered) == 3


def test_lookup_missing_registry_creates_nothing(tmp_path: Path) -> None:
    from cja_auto_sdr.output import notion_registry

    folder = tmp_path / "does_not_exist"
    reg = folder / ".notion_page_registry.json"
    assert notion_registry.lookup_page_id(reg, "dv_1") is None
    assert notion_registry.lookup_database_row_id(reg, "dv_1") is None
    assert notion_registry.lookup_orphaned_page_ids(reg, "dv_1") == []
    assert not folder.exists()
    assert not notion_registry._lock_path_for(reg).exists()


def test_row_id_is_stored_with_its_data_source(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    store_page_id(path, "dv1", "page-xyz")

    store_database_row_id(path, "dv1", "row-123", data_source_id="ds-A")

    assert lookup_database_row_id(path, "dv1", data_source_id="ds-A") == "row-123"
    assert lookup_database_row_id(path, "dv1", data_source_id="ds-B") is None
    assert lookup_database_row_id(path, "dv1") == "row-123"
    # The record survives later writes to the same entry.
    add_orphaned_page_id(path, "dv1", "page-old")
    assert lookup_database_row_id(path, "dv1", data_source_id="ds-A") == "row-123"


def test_row_id_without_a_data_source_does_not_match_one(tmp_path: Path) -> None:
    """A file from an older release has no data source, so the caller must look the row up."""
    path = get_registry_path(tmp_path)
    entry = {"page_id": "page-abc", "database_row_id": "row-old", "orphaned_page_ids": []}
    path.write_text(json.dumps({"dv1": entry}), encoding="utf-8")

    assert load_registry(path) == {"dv1": entry}
    assert lookup_page_id(path, "dv1") == "page-abc"
    assert lookup_database_row_id(path, "dv1") == "row-old"
    assert lookup_database_row_id(path, "dv1", data_source_id="ds-A") is None


def test_row_id_stored_without_a_data_source_drops_the_old_one(tmp_path: Path) -> None:
    path = get_registry_path(tmp_path)
    store_database_row_id(path, "dv1", "row-1", data_source_id="ds-A")

    store_database_row_id(path, "dv1", "row-2")

    assert lookup_database_row_id(path, "dv1", data_source_id="ds-A") is None

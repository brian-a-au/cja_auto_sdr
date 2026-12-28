"""Local page ID registry for Notion integration (v2 schema).

Maps data view IDs to ``{page_id, database_row_id}`` records so re-runs can
update both the detail page and its matching row in the SDR Registry database.

Registry file: ``.notion_pages.json`` in the output directory.

Forward compatibility: v1 entries of the form ``{"<dv_id>": "<page_id>"}`` are
read transparently and rewritten into the v2 ``{"page_id": ..., "database_row_id": ...}``
dict on the next ``store_*`` call. v3.7.0 callers that only set ``page_id``
continue to work unchanged.

A row ID is only valid in the database that holds the row, so an entry also records
the ``data_source_id`` of that database. The key is absent in files of older releases.

Concurrent batch workers calling ``store_page_id`` or ``store_database_row_id``
against the same registry file are serialized via an exclusive cross-process
lock on a sidecar ``.notion_pages.json.lock`` file.
"""

from __future__ import annotations

import json
import logging
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NotRequired, TypedDict

from cja_auto_sdr.core.json_io import write_json_atomic, write_json_atomic_compatible

REGISTRY_FILENAME = ".notion_pages.json"
_LOCK_SUFFIX = ".lock"
_CORRUPT_SUFFIX = ".corrupt"

logger = logging.getLogger(__name__)


class RegistryEntry(TypedDict):
    page_id: str | None
    database_row_id: str | None
    orphaned_page_ids: list[str]
    data_source_id: NotRequired[str]  # the database that holds database_row_id


def _default_entry() -> RegistryEntry:
    return {"page_id": None, "database_row_id": None, "orphaned_page_ids": []}


def get_registry_path(output_dir: str | Path) -> Path:
    return Path(output_dir) / REGISTRY_FILENAME


def _lock_path_for(registry_path: Path) -> Path:
    return registry_path.with_name(registry_path.name + _LOCK_SUFFIX)


@contextmanager
def _exclusive_registry_lock(registry_path: Path) -> Iterator[None]:
    """Serialize concurrent read-modify-write on the registry.

    Uses ``fcntl.flock`` on POSIX and ``msvcrt.locking`` on Windows against a
    sidecar lock file, so process-pool workers on either platform cannot
    clobber each other's updates. The package is declared OS-independent, so
    both paths must provide real cross-process locking.
    """
    lock_path = _lock_path_for(registry_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # cja-rule: allow CJA002 the lock file, which has no content
    fd = lock_path.open("a+", encoding="utf-8")
    try:
        try:
            import fcntl  # POSIX

            # unused-ignore: mypy reports these names only when it checks for Windows.
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX)  # type: ignore[attr-defined, unused-ignore]
            try:
                yield
            finally:
                fcntl.flock(fd.fileno(), fcntl.LOCK_UN)  # type: ignore[attr-defined, unused-ignore]
            return
        except ImportError:  # noqa: S110 - Windows has no fcntl and uses msvcrt below
            # fcntl exists only on POSIX. On Windows, use msvcrt below.
            pass

        import msvcrt  # Windows
        import time

        # unused-ignore: mypy reports the msvcrt names only when it checks for another system than Windows.
        fd.seek(0)
        while True:
            try:
                msvcrt.locking(fd.fileno(), msvcrt.LK_LOCK, 1)  # type: ignore[attr-defined, unused-ignore]
                break
            except OSError:
                time.sleep(0.05)
        try:
            yield
        finally:
            fd.seek(0)
            msvcrt.locking(fd.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined, unused-ignore]
    finally:
        fd.close()


def _text_or_none(value: object) -> str | None:
    """Return an ID that is text. Any other value is damage, and Notion would reject it."""
    return value if isinstance(value, str) and value else None


def _coerce_entry(raw: object) -> RegistryEntry:
    """Read v1 string entries OR dict entries; always return a current RegistryEntry."""
    if isinstance(raw, str):
        return {"page_id": raw, "database_row_id": None, "orphaned_page_ids": []}
    if isinstance(raw, dict):
        orphans = raw.get("orphaned_page_ids")
        entry: RegistryEntry = {
            "page_id": _text_or_none(raw.get("page_id")),
            "database_row_id": _text_or_none(raw.get("database_row_id")),
            "orphaned_page_ids": [p for p in orphans if isinstance(p, str)] if isinstance(orphans, list) else [],
        }
        if data_source_id := _text_or_none(raw.get("data_source_id")):
            entry["data_source_id"] = data_source_id
        return entry
    return _default_entry()


def _parse_registry(text: str) -> dict[str, RegistryEntry]:
    """Parse registry text. Raises ValueError when it is not a JSON object."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object, found {type(data).__name__}")
    return {str(k): _coerce_entry(v) for k, v in data.items()}


def load_registry(path: Path) -> dict[str, RegistryEntry]:
    """Read the registry for a lookup. A file that cannot be read counts as empty.

    Do not save this result back: use ``_load_registry_for_store`` for that.
    """
    if not os.path.exists(path):
        return {}
    try:
        return _parse_registry(path.read_text(encoding="utf-8"))
    # cja-rule: allow CJA033 the docstring says that the result is only for a lookup
    except (OSError, ValueError):  # ValueError covers invalid JSON and invalid UTF-8
        return {}


def _load_registry_for_store(path: Path) -> dict[str, RegistryEntry]:
    """Read the registry before it is changed and saved. Call it under the lock.

    A damaged file is moved aside first, so that the save cannot destroy the IDs in
    it. An ``OSError`` says nothing about the content, so it goes to the caller.
    """
    try:
        return _parse_registry(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        backup = _move_damaged_registry_aside(path)
        logger.warning(
            "The Notion page registry %s is damaged (%s). It was moved to %s and a new registry was started. "
            "The page and row IDs in the old file are not used until you repair it and put it back.",
            path,
            exc,
            backup,
        )
        return {}


def _move_damaged_registry_aside(path: Path) -> Path:
    """Rename a damaged registry to a free ``.corrupt`` name and return that name."""
    # Rename the real file, so that a symlink keeps pointing to the place of the registry.
    source = path.resolve() if os.path.islink(path) else path
    base = source.with_name(source.name + _CORRUPT_SUFFIX)
    backup = base
    number = 0
    while os.path.lexists(backup):
        number += 1
        backup = base.with_name(f"{base.name}.{number}")
    os.rename(source, backup)  # noqa: TID251 - moves a damaged file aside, writes nothing
    return backup


def save_registry(path: Path, registry: dict[str, RegistryEntry]) -> None:
    """Write the registry. A run that stops here leaves the old or the new file, and no cut one."""
    target = Path(os.path.realpath(path))
    if os.path.isfile(target):
        mode = stat.S_IMODE(os.stat(target).st_mode)
        write_json_atomic(target, registry, indent=2, ensure_ascii=False, file_mode=mode, trailing_newline=False)
        return
    write_json_atomic_compatible(
        path,
        registry,
        indent=2,
        ensure_ascii=False,
        trailing_newline=False,
    )


def _load_registry_locked(registry_path: Path) -> dict[str, RegistryEntry]:
    """Read the registry under its lock so a concurrent writer cannot be observed mid-update.

    A missing registry file returns ``{}`` without taking the lock, so a pure
    lookup never creates the output folder or the sidecar lock file.
    """
    if not os.path.exists(registry_path):
        return {}
    with _exclusive_registry_lock(registry_path):
        return load_registry(registry_path)


def lookup_page_id(registry_path: Path, data_view_id: str) -> str | None:
    entry = _load_registry_locked(registry_path).get(data_view_id)
    return entry.get("page_id") if entry is not None else None


def lookup_database_row_id(
    registry_path: Path,
    data_view_id: str,
    *,
    data_source_id: str | None = None,
) -> str | None:
    """Return the stored row ID of this data view.

    With *data_source_id*, a row ID that was stored for another data source, or
    without one, is not returned: the row may belong to a different database.
    """
    entry = _load_registry_locked(registry_path).get(data_view_id)
    if entry is None:
        return None
    if data_source_id is not None and entry.get("data_source_id") != data_source_id:
        return None
    return entry.get("database_row_id")


def _store_fields(registry_path: Path, data_view_id: str, **fields: str | None) -> None:
    with _exclusive_registry_lock(registry_path):
        registry = _load_registry_for_store(registry_path)
        entry: RegistryEntry = registry.get(data_view_id, _default_entry())
        entry.update(fields)  # type: ignore[typeddict-item]
        if entry.get("data_source_id") is None:
            entry.pop("data_source_id", None)
        registry[data_view_id] = entry
        save_registry(registry_path, registry)


def store_page_id(registry_path: Path, data_view_id: str, page_id: str) -> None:
    """Atomically update the registry's page_id for this data view."""
    _store_fields(registry_path, data_view_id, page_id=page_id)


def store_database_row_id(
    registry_path: Path,
    data_view_id: str,
    database_row_id: str,
    *,
    data_source_id: str | None = None,
) -> None:
    """Atomically update the registry's database_row_id, and the data source that holds the row."""
    _store_fields(registry_path, data_view_id, database_row_id=database_row_id, data_source_id=data_source_id)


def lookup_orphaned_page_ids(registry_path: Path, data_view_id: str) -> list[str]:
    """Return the recorded orphan (superseded) page ids for this data view."""
    entry = _load_registry_locked(registry_path).get(data_view_id)
    return list(entry.get("orphaned_page_ids") or []) if entry is not None else []


def add_orphaned_page_id(registry_path: Path, data_view_id: str, page_id: str) -> None:
    """Record a superseded detail page id so --notion-prune-orphans can archive it."""
    with _exclusive_registry_lock(registry_path):
        registry = _load_registry_for_store(registry_path)
        entry: RegistryEntry = registry.get(data_view_id, _default_entry())
        orphans = list(entry.get("orphaned_page_ids") or [])
        if page_id not in orphans:
            orphans.append(page_id)
        entry["orphaned_page_ids"] = orphans
        registry[data_view_id] = entry
        save_registry(registry_path, registry)


def remove_orphaned_page_ids(registry_path: Path, data_view_id: str, page_ids: list[str]) -> None:
    """Drop the given orphan page ids from a data view's record (after pruning)."""
    to_remove = set(page_ids)
    with _exclusive_registry_lock(registry_path):
        registry = load_registry(registry_path)
        entry = registry.get(data_view_id)
        if entry is None:
            return
        entry["orphaned_page_ids"] = [p for p in (entry.get("orphaned_page_ids") or []) if p not in to_remove]
        registry[data_view_id] = entry
        save_registry(registry_path, registry)

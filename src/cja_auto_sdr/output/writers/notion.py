"""Notion output writer: block builder + Notion API layer.

Credentials (env vars required, not stored in config.json):
  NOTION_TOKEN            — Notion internal integration token
  NOTION_PARENT_PAGE_ID   — Parent page under which SDR child pages are created

Install the optional dep: uv pip install 'cja-auto-sdr[notion]'

The pages this writer publishes are auto-regenerated on every run. Manual edits
made inside Notion will be overwritten on the next sync — the page is cleared
and rewritten in place. Use --notion-force-new to break that link and produce
a fresh page (the old one is left untouched, becoming an orphan).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, overload

import pandas as pd

from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.core.json_io import dumps_json
from cja_auto_sdr.core.pools import cancel_on_error
from cja_auto_sdr.core.text import cut_text
from cja_auto_sdr.core.version import __version__
from cja_auto_sdr.output.notion_registry import (
    add_orphaned_page_id,
    get_registry_path,
    lookup_page_id,
    store_page_id,
)

if TYPE_CHECKING:
    from notion_client import Client

    from cja_auto_sdr.core.logging import AnyLogger
    from cja_auto_sdr.output.notion_database import SchemaRepairResult
    from cja_auto_sdr.output.sdr.coverage import SdrCoverage

__all__ = [
    "NotionAPIError",
    "NotionConfigurationError",
    "NotionDependencyError",
    "repair_notion_database",
    "write_notion_output",
]

_SECTION_ORDER = [
    "Data Quality",
    "Metrics",
    "Dimensions",
    "Segments",
    "Calculated Metrics",
    "Derived Fields",
]
_SECTION_ICONS = {
    "Coverage": "🧭",
    "Metrics": "📐",
    "Dimensions": "📏",
    "Segments": "🔖",
    "Calculated Metrics": "🧮",
    "Derived Fields": "🔬",
}
_DQ_HEADING_ICON = "🛡️"
# Keys cover the CJA quality engine vocabulary (core.constants.QUALITY_SEVERITY_ORDER:
# CRITICAL/HIGH/MEDIUM/LOW/INFO) plus the generic ERROR/WARN logging vocabulary for
# safety. Unmapped severities fall back to the info icon in _dq_callout_blocks.
_DQ_SEVERITY_ICONS = {
    "CRITICAL": "🔴",
    "HIGH": "🔴",
    "ERROR": "🔴",
    "MEDIUM": "⚠️",
    "WARN": "⚠️",
    "WARNING": "⚠️",
    "LOW": "ℹ️",
    "INFO": "ℹ️",
}

# Quality columns that can hold a long list. They come last in the callout, so that the
# text limit of a Notion block cuts them and not the short facts about the issue.
_DQ_LONG_COLUMNS = ("Item Name", "Details", "Component IDs")

# Longest text that Notion accepts in one rich text object.
_MAX_TEXT_CHARS = 2000

# Notion's API caps the ``children`` array of a single block (including a
# ``table`` block's row children) at 100 entries per request. Reserve one slot
# for the header row and cap data rows at 99 so each emitted table fits in a
# single append call. Sections larger than this are split into multiple
# sibling tables under the same heading.
_MAX_TABLE_DATA_ROWS = 99

# Notion refuses a request with more than 1,000 blocks in total, where each table row is a
# block, and a request of more than 500 KB. The byte limit here leaves room for the envelope.
_MAX_REQUEST_BLOCKS = 1000
_MAX_REQUEST_BYTES = 450_000

# Concurrent block-deletes on update. Notion's API does not support bulk
# delete, so an N-block page costs N round-trips. Keep the pool small to stay
# well clear of Notion's per-integration rate limit (~3 rps default).
_DELETE_WORKER_COUNT = 4

# 429 retry budget. Notion returns 429 with a ``Retry-After`` header in
# seconds; we honour it when present, otherwise fall back to exponential
# backoff. Total wall time worst-case: ~1+2+4 = 7s on top of any Retry-After.
_RATE_LIMIT_MAX_ATTEMPTS = 3
_RATE_LIMIT_BASE_DELAY_SECONDS = 1.0


# ---------------------------------------------------------------------------
# Exceptions (raised from this module; CLI dispatch converts to exit codes)
# ---------------------------------------------------------------------------


class NotionConfigurationError(Exception):
    """Required Notion configuration (env vars) is missing or invalid."""


class NotionDependencyError(Exception):
    """The ``notion-client`` optional extra is not installed."""


class NotionAPIError(Exception):
    """A Notion API call failed in a way the user can act on (auth, perms, rate-limit)."""


# ---------------------------------------------------------------------------
# Block builder helpers (pure functions, no API calls)
# ---------------------------------------------------------------------------


def _rich_text(content: object) -> list[dict[str, Any]]:
    """Return one Notion rich text object. Text over the Notion limit is cut with a mark."""
    return [{"type": "text", "text": {"content": cut_text(str(content), _MAX_TEXT_CHARS)}}]


def _heading2_block(content: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "heading_2",
        "heading_2": {"rich_text": _rich_text(content)},
    }


def _divider_block() -> dict[str, Any]:
    return {"object": "block", "type": "divider", "divider": {}}


def _paragraph_block(content: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": _rich_text(content)},
    }


def _callout_block(content: str, emoji: str = "📋", color: str = "default") -> dict[str, Any]:
    return {
        "object": "block",
        "type": "callout",
        "callout": {
            "rich_text": _rich_text(cut_text(content, _MAX_TEXT_CHARS, "…")),
            "icon": {"type": "emoji", "emoji": emoji},
            "color": color,
        },
    }


def _table_row_block(cells: list[str]) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "table_row",
        "table_row": {
            "cells": [_rich_text(cell) for cell in cells],
        },
    }


def _table_block(df: pd.DataFrame) -> dict[str, Any] | None:
    cols = list(df.columns)
    # Notion rejects table blocks with table_width == 0. A DataFrame with no
    # columns has nothing to render — return None and let the caller skip it.
    if not cols:
        return None
    rows = [_table_row_block(cols)]
    for _, row in df.iterrows():  # type: ignore[deprecated]  # itertuples would print whole numbers in another way
        values = [row[c] for c in cols]
        rows.append(_table_row_block(["" if _is_missing(value) else str(value) for value in values]))
    return {
        "object": "block",
        "type": "table",
        "table": {
            "table_width": len(cols),
            "has_column_header": True,
            "has_row_header": False,
            "children": rows,
        },
    }


def _is_missing(val: object) -> bool:
    """True for scalar NA values; non-scalar cells (lists, dicts) are never missing."""
    return pd.api.types.is_scalar(val) and bool(pd.isna(val))


def _has_value(val: object) -> bool:
    if not pd.api.types.is_scalar(val):
        return bool(val)
    return bool(val) and not _is_missing(val)


def _section_blocks(section_name: str, df: pd.DataFrame | None) -> list[dict[str, Any]]:
    if df is None or df.empty or not list(df.columns):
        return []
    icon = _SECTION_ICONS.get(section_name, "📄")
    blocks: list[dict[str, Any]] = [_heading2_block(f"{icon} {section_name}")]
    # Split sections larger than the per-table cap into sibling tables under
    # the same heading so each table stays within Notion's 100-children limit.
    for start in range(0, len(df), _MAX_TABLE_DATA_ROWS):
        chunk = df.iloc[start : start + _MAX_TABLE_DATA_ROWS]
        table = _table_block(chunk)
        if table is not None:
            blocks.append(table)
    # If every chunk degenerated (shouldn't happen given the column guard
    # above), drop the orphan heading so we don't render a bare section title.
    if len(blocks) == 1:  # pragma: no cover - unreachable: the column guard above ensures every chunk renders a table
        return []
    return blocks


def _dq_callout_blocks(dq_df: pd.DataFrame) -> list[dict[str, Any]]:
    if dq_df is None or dq_df.empty:
        return []
    blocks = []
    columns = sorted(dq_df.columns, key=lambda col: col in _DQ_LONG_COLUMNS)
    for _, row in dq_df.iterrows():  # type: ignore[deprecated]  # the column names are not valid tuple names
        severity = str(row.get("Severity", "INFO")).upper()
        emoji = _DQ_SEVERITY_ICONS.get(severity, "ℹ️")
        parts = [f"[{severity}]"]
        for col in columns:
            if col != "Severity":
                val = row.get(col, "")
                if _has_value(val):
                    parts.append(f"{col}: {val}")
        blocks.append(_callout_block(" | ".join(parts), emoji=emoji))
    return blocks


def _metadata_callout_block(metadata_dict: dict[str, Any]) -> dict[str, Any]:
    priority_keys = [
        "Data View Name",
        "Data View ID",
        "Generated Date & timestamp and timezone",
    ]
    priority_set = set(priority_keys)
    lines = [f"{key}: {metadata_dict[key]}" for key in priority_keys if key in metadata_dict]
    lines.extend(f"{key}: {val}" for key, val in metadata_dict.items() if key not in priority_set)
    return _callout_block("\n".join(lines), emoji="📋")


def build_sdr_blocks(
    data_dict: dict[str, pd.DataFrame],
    metadata_dict: dict[str, Any],
) -> list[dict[str, Any]]:
    from cja_auto_sdr.output.sdr import to_display_frame

    data_dict = {name: (to_display_frame(df) if df is not None else df) for name, df in data_dict.items()}
    blocks: list[dict[str, Any]] = [_metadata_callout_block(metadata_dict), _divider_block()]
    blocks.extend(_section_blocks("Coverage", data_dict.get("Coverage")))

    dq_df = data_dict.get("Data Quality")
    if dq_df is not None and not dq_df.empty:
        blocks.append(_heading2_block(f"{_DQ_HEADING_ICON} Data Quality"))
        blocks.extend(_dq_callout_blocks(dq_df))

    for section_name in _SECTION_ORDER:
        if section_name == "Data Quality":
            continue
        df = data_dict.get(section_name)
        blocks.extend(_section_blocks(section_name, df))

    blocks.extend(
        [
            _divider_block(),
            _paragraph_block(f"Generated by cja_auto_sdr v{__version__}"),
        ],
    )
    return blocks


# ---------------------------------------------------------------------------
# Credential resolution + optional-dep loader
# ---------------------------------------------------------------------------


@overload
def resolve_notion_credentials(*, require_parent: Literal[True] = ...) -> tuple[str, str]: ...
@overload
def resolve_notion_credentials(*, require_parent: bool) -> tuple[str, str | None]: ...
def resolve_notion_credentials(*, require_parent: bool = True) -> tuple[str, str | None]:
    """Return (NOTION_TOKEN, NOTION_PARENT_PAGE_ID) from the environment, else from ``.env``.

    Always raises NotionConfigurationError if NOTION_TOKEN is missing.
    NOTION_PARENT_PAGE_ID is required only when ``require_parent`` is True — i.e.
    when a detail page or a new database will be created under it. Upserting rows
    into an already-configured database does not need a parent page, so callers
    that only do that pass ``require_parent=False``.
    """
    from cja_auto_sdr.core.credential_notices import notion_setting

    # .env in the working folder is read with each call and never put into the environment.
    token = notion_setting("NOTION_TOKEN")
    parent_page_id = notion_setting("NOTION_PARENT_PAGE_ID")

    if not token:
        raise NotionConfigurationError(
            "NOTION_TOKEN is not set. Set it as an environment variable or add it to a .env file.",
        )

    if require_parent and not parent_page_id:
        raise NotionConfigurationError(
            "NOTION_PARENT_PAGE_ID is not set. Set it as an environment variable or add it to a .env file.",
        )

    return token, parent_page_id


def _require_notion_client() -> type[Client]:
    """Return notion_client.Client class.

    Raises NotionDependencyError if the optional extra is not installed.
    """
    try:
        from notion_client import Client

        return Client
    except ImportError as exc:
        raise NotionDependencyError(
            "Notion output requires the notion extra.\nInstall it with: uv pip install 'cja-auto-sdr[notion]'",
        ) from exc


def _build_client(client_cls: type[Client], token: str) -> Client:
    """Construct a Notion client with an explicit API version pin.

    ``log_level`` is raised to ERROR so the SDK's per-request-fail WARNING
    logging (e.g. a 404 for a bad database id) does not duplicate the friendly,
    actionable message we surface ourselves.
    """
    return client_cls(auth=token, notion_version="2025-09-03", log_level=logging.ERROR)


# ---------------------------------------------------------------------------
# Notion API operations
# ---------------------------------------------------------------------------


def _extract_api_error_code(err: Exception) -> str | None:
    """Return the Notion API error ``code`` attribute when present."""
    code = getattr(err, "code", None)
    if isinstance(code, str):
        return code
    # APIResponseError stringifies its code via str(.code) in some SDK versions.
    if code is not None:
        return str(code)
    return None


def _extract_retry_after_seconds(err: Exception) -> float | None:
    """Return the Retry-After value (in seconds) for a 429 if the SDK exposes it."""
    headers = getattr(err, "headers", None) or {}
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


_NO_ANSWER_ERROR_NAMES = frozenset({"RequestTimeoutError", "TransportError"})
"""Names of the base classes for "no answer came": the time limit of notion_client, and httpx connection errors."""
_NOTION_API_ERROR_NAMES = frozenset({"APIResponseError", "HTTPResponseError"}) | _NO_ANSWER_ERROR_NAMES


def _has_base_named(err: Exception, names: frozenset[str]) -> bool:
    """Compare class names, so notion_client does not have to be importable when this module loads."""
    return any(c.__name__ in names for c in type(err).__mro__)


def _is_notion_api_error(err: Exception) -> bool:
    """Whether a call to Notion failed: an error answer, or no answer at all."""
    return _has_base_named(err, _NOTION_API_ERROR_NAMES)


def _friendly_notion_error_message(err: Exception) -> str:
    """Map a Notion API error to a friendly, actionable message."""
    if _has_base_named(err, _NO_ANSWER_ERROR_NAMES):
        return f"The Notion API did not answer: {error_text(err)}. Check the network connection and try again."
    code = _extract_api_error_code(err)
    if code in {"unauthorized", "restricted_resource"}:
        return (
            "Notion API rejected the request: the integration token is missing, invalid, "
            "or does not have access to NOTION_PARENT_PAGE_ID. Verify NOTION_TOKEN and "
            "confirm the parent page is shared with the integration."
        )
    if code == "object_not_found":
        return (
            "Notion API could not find the target page or database. Verify the ID and "
            "that it is shared with the integration. For a detail page, re-run with "
            "--notion-force-new; for a database, check --notion-database-id / "
            "NOTION_DATABASE_ID."
        )
    if code == "rate_limited":
        return "Notion API rate limit exceeded after retries. Try again later or reduce concurrency."
    if code == "validation_error":
        return f"Notion API rejected the payload: {error_text(err)}"
    return f"Notion API call failed ({code or 'unknown error'}): {error_text(err)}"


def _call_with_rate_limit_retry(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401  # returns what the wrapped function returns
    """Invoke a Notion SDK call, retrying with backoff on 429 rate-limit errors.

    Non-rate-limit API errors are re-raised immediately for the caller to map
    to a friendly message; this helper only owns the 429 retry policy.
    """
    delay = _RATE_LIMIT_BASE_DELAY_SECONDS
    last_exc: Exception | None = None
    for attempt in range(1, _RATE_LIMIT_MAX_ATTEMPTS + 1):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            if not _is_notion_api_error(exc) or _extract_api_error_code(exc) != "rate_limited":
                raise
            last_exc = exc
            if attempt == _RATE_LIMIT_MAX_ATTEMPTS:
                break
            retry_after = _extract_retry_after_seconds(exc)
            time.sleep(retry_after if retry_after is not None else delay)
            delay *= 2
    # All retries exhausted. Re-raise the last 429 so the caller maps it to
    # a friendly message via _friendly_notion_error_message.
    assert last_exc is not None
    raise last_exc


def _list_all_child_block_ids(client: Client, page_id: str) -> list[str]:
    """Return every direct child block ID of ``page_id`` across all pages.

    Collect first, delete second: cursors returned by Notion are content-based,
    so iterating list-then-delete-in-loop produces undefined behaviour once
    the page changes mid-iteration.
    """
    block_ids: list[str] = []
    cursor: str | None = None
    while True:
        kwargs: dict[str, Any] = {"block_id": page_id}
        if cursor:
            kwargs["start_cursor"] = cursor
        response = _call_with_rate_limit_retry(client.blocks.children.list, **kwargs)
        for block in response.get("results", []):
            block_id = block.get("id")
            if block_id:
                block_ids.append(block_id)
        if not response.get("has_more"):
            break
        cursor = response.get("next_cursor")
        if cursor is None:
            break
    return block_ids


def _clear_page_blocks(client: Client, page_id: str) -> None:
    """Delete all child blocks from a Notion page (no bulk-clear API exists).

    Listing and deletion are split into two phases so the pagination cursor
    cannot drift, and the per-block DELETE calls are issued from a small
    thread pool to keep update time tolerable for large pages.
    """
    block_ids = _list_all_child_block_ids(client, page_id)
    if not block_ids:
        return

    def _delete_one(block_id: str) -> None:
        _call_with_rate_limit_retry(client.blocks.delete, block_id=block_id)

    if len(block_ids) == 1:
        _delete_one(block_ids[0])
        return

    with cancel_on_error(ThreadPoolExecutor(max_workers=_DELETE_WORKER_COUNT)) as pool:
        futures = [pool.submit(_delete_one, bid) for bid in block_ids]
        for fut in as_completed(futures):
            # Re-raise the first delete failure; remaining futures complete
            # naturally as the pool unwinds.
            fut.result()


def _block_batches(blocks: list[dict[str, Any]], batch_size: int) -> Iterator[list[dict[str, Any]]]:
    """Split *blocks* so that each batch stays under the limits of one Notion request.

    A table counts with all its rows. A block that is over a limit alone gets its own batch.
    """
    batch: list[dict[str, Any]] = []
    count = size = 0
    for block in blocks:
        block_count = 1 + len(block.get(block["type"], {}).get("children", ()))
        block_size = len(dumps_json(block, ensure_ascii=False).encode("utf-8"))
        if batch and (
            len(batch) >= batch_size
            or count + block_count > _MAX_REQUEST_BLOCKS
            or size + block_size > _MAX_REQUEST_BYTES
        ):
            yield batch
            batch, count, size = [], 0, 0
        batch.append(block)
        count += block_count
        size += block_size
    if batch:
        yield batch


def _append_blocks(
    client: Client,
    page_id: str,
    blocks: list[dict[str, Any]],
    batch_size: int = 100,
) -> None:
    """Append blocks to a Notion page in batches (API limits: blocks per call, blocks in total, bytes)."""
    for batch in _block_batches(blocks, batch_size):
        _call_with_rate_limit_retry(client.blocks.children.append, block_id=page_id, children=batch)


def create_or_update_page(
    client: Client,
    parent_page_id: str,
    page_title: str,
    data_view_id: str,
    blocks: list[dict[str, Any]],
    registry_path: Path,
    *,
    force_new: bool = False,
) -> str:
    """Create a new Notion page or update the existing one for this data view.

    Returns the Notion page ID. On CREATE, the new page ID is written to the
    registry right after ``pages.create`` and before any blocks are appended,
    so a mid-flight append failure leaves a recorded (partially filled) page.
    The next run takes the UPDATE path, clears that page and refills it,
    instead of creating a duplicate. On UPDATE the page ID does not change,
    so the registry is not rewritten.
    """
    existing_page_id = lookup_page_id(registry_path, data_view_id)

    if existing_page_id and not force_new:
        _clear_page_blocks(client, existing_page_id)
        _append_blocks(client, existing_page_id, blocks)
        return existing_page_id

    page = _call_with_rate_limit_retry(
        client.pages.create,
        parent={"page_id": parent_page_id},
        properties={"title": _rich_text(page_title)},
    )
    page_id = str(page["id"])
    # Record the page before uploading content so a partial upload is retried
    # in place on the next run rather than leaving an untracked duplicate.
    store_page_id(registry_path, data_view_id, page_id)
    if force_new and existing_page_id and existing_page_id != page_id:
        add_orphaned_page_id(registry_path, data_view_id, existing_page_id)
    _append_blocks(client, page_id, blocks)
    return page_id


# ---------------------------------------------------------------------------
# Writer entry point (matches writer protocol)
# ---------------------------------------------------------------------------


def write_notion_output(
    data_dict: dict[str, pd.DataFrame],
    metadata_dict: dict[str, Any],
    base_filename: str,
    output_dir: str | Path,
    logger: AnyLogger,
    *,
    force_new: bool = False,
    database_id: str | None = None,
    create_database: bool = False,
    coverage: SdrCoverage | None = None,
) -> str:
    """Publish SDR data to a Notion page (and optionally a DB row).

    Returns a ``notion://pages/<page_id>`` identifier (not a file path).
    ``base_filename`` is accepted for writer-protocol parity with file-emitting
    writers and is used as a fallback when ``metadata_dict`` lacks
    ``Data View ID`` or ``Data View Name``.

    When ``database_id`` is provided (or ``create_database`` is True and the
    env var ``NOTION_DATABASE_ID`` is unset), also upserts a row in the SDR
    Registry database keyed by ``Data View ID``. ``coverage`` tells which counts of
    that row the run measured. Without it the ``Coverage`` sheet in ``data_dict`` is
    used, if there is one.

    Raises NotionConfigurationError / NotionDependencyError / NotionAPIError —
    callers (CLI dispatcher) are responsible for converting these to exit codes.
    """
    logger.info("✓ Publishing to Notion...")

    client_cls = _require_notion_client()
    token, parent_page_id = resolve_notion_credentials()

    data_view_id = str(metadata_dict.get("Data View ID", base_filename))
    dv_name = str(metadata_dict.get("Data View Name", base_filename))
    page_title = f"{dv_name} — SDR"

    blocks = build_sdr_blocks(data_dict, metadata_dict)
    registry_path = get_registry_path(output_dir)

    client = _build_client(client_cls, token)
    try:
        page_id = create_or_update_page(
            client,
            parent_page_id,
            page_title,
            data_view_id,
            blocks,
            registry_path,
            force_new=force_new,
        )

        if database_id is not None or create_database:
            from cja_auto_sdr.output.notion_database import (
                build_row_properties,
                ensure_database,
                find_existing_row_id,
                upsert_database_row,
            )
            from cja_auto_sdr.output.notion_registry import (
                lookup_database_row_id,
                store_database_row_id,
            )

            try:
                db_id, ds_id = ensure_database(
                    client,
                    parent_page_id=parent_page_id,
                    database_id=database_id,
                    create_if_missing=create_database,
                )
            except ValueError as exc:
                raise NotionConfigurationError(str(exc)) from exc
            if database_id is None and create_database:
                # Surface the bootstrapped database ID so it can be captured/automated.
                logger.info("✓ Created Notion SDR Registry database: %s", db_id)
                logger.info(
                    "  Reuse it with --notion-database-id %s (or set NOTION_DATABASE_ID).",
                    db_id,
                )
            # Prefer the local registry, but fall back to querying the database by
            # Data View ID so a missing/stale registry (fresh checkout, different
            # --output-dir) does not create a duplicate row for the same data view.
            # A row ID stored for another database is not used.
            existing_row_id = lookup_database_row_id(registry_path, data_view_id, data_source_id=ds_id)
            if existing_row_id is None:
                existing_row_id = find_existing_row_id(
                    client,
                    data_source_id=ds_id,
                    data_view_id=data_view_id,
                )
            properties = build_row_properties(
                data_dict,
                metadata_dict,
                page_id,
                tool_version=__version__,
                coverage=data_dict.get("Coverage") if coverage is None else coverage.to_frame(),
                for_update=existing_row_id is not None,
            )
            row_id = upsert_database_row(
                client,
                data_source_id=ds_id,
                existing_row_id=existing_row_id,
                properties=properties,
            )
            store_database_row_id(registry_path, data_view_id, row_id, data_source_id=ds_id)
            logger.info("✓ Notion DB row upserted: %s", row_id)
    except Exception as exc:
        if _is_notion_api_error(exc):
            raise NotionAPIError(_friendly_notion_error_message(exc)) from exc
        raise

    logger.info("✓ Notion page published: notion://pages/%s", page_id)
    return f"notion://pages/{page_id}"


def _archive_page(client: Client, page_id: str) -> None:
    """Archive (trash) a Notion page. Reversible from Notion's trash."""
    _call_with_rate_limit_retry(client.pages.update, page_id=page_id, archived=True)


def prune_notion_orphans(
    output_dir: str | Path,
    logger: AnyLogger,
    *,
    dry_run: bool = False,
) -> tuple[int, int]:
    """Archive detail pages recorded as orphans (superseded by --notion-force-new).

    Reads the registry under ``output_dir``, archives each recorded orphan, and
    removes it from the registry. Returns ``(archived, already_gone)``. Needs only
    NOTION_TOKEN. Raises NotionConfigurationError / NotionDependencyError /
    NotionAPIError, which the CLI maps to exit 1.
    """
    from cja_auto_sdr.output.notion_registry import (
        get_registry_path,
        load_registry,
        remove_orphaned_page_ids,
    )

    registry_path = get_registry_path(output_dir)
    orphans = [
        (dv_id, page_id)
        for dv_id, entry in load_registry(registry_path).items()
        for page_id in (entry.get("orphaned_page_ids") or [])
    ]
    if not orphans:
        logger.info("No orphan Notion pages to prune.")
        return (0, 0)

    if dry_run:
        for dv_id, page_id in orphans:
            logger.info("[dry-run] would archive orphan page %s (data view %s)", page_id, dv_id)
        logger.info("[dry-run] %d orphan page(s) would be archived.", len(orphans))
        return (0, 0)

    token, _ = resolve_notion_credentials(require_parent=False)
    client = _build_client(_require_notion_client(), token)

    archived = 0
    already_gone = 0
    for dv_id, page_id in orphans:
        try:
            _archive_page(client, page_id)
            archived += 1
            logger.info("✓ Archived orphan page %s (data view %s)", page_id, dv_id)
        except Exception as exc:
            if _is_notion_api_error(exc) and _extract_api_error_code(exc) == "object_not_found":
                already_gone += 1
                logger.info("Orphan page %s already gone (data view %s); clearing.", page_id, dv_id)
            elif _is_notion_api_error(exc):
                raise NotionAPIError(_friendly_notion_error_message(exc)) from exc
            else:
                raise
        remove_orphaned_page_ids(registry_path, dv_id, [page_id])

    suffix = f" ({already_gone} already gone)" if already_gone else ""
    logger.info("✓ Pruned %d orphan page(s)%s.", archived, suffix)
    return (archived, already_gone)


def repair_notion_database(
    database_id: str | None,
    logger: AnyLogger,
    *,
    dry_run: bool = False,
) -> SchemaRepairResult:
    """Reconcile an existing registry database with the canonical schema.

    The database id may be passed explicitly or resolved from NOTION_DATABASE_ID
    (environment or ``.env``). Needs only NOTION_TOKEN. Returns the
    SchemaRepairResult. Raises NotionConfigurationError / NotionDependencyError /
    NotionAPIError (the CLI maps these to exit 1).
    """
    from cja_auto_sdr.core.credential_notices import notion_setting
    from cja_auto_sdr.output.notion_database import repair_database_schema

    # The database id is resolved before the token check so the missing-database-id
    # error wins when neither is set. A NOTION_DATABASE_ID in .env is read too.
    database_id = database_id or notion_setting("NOTION_DATABASE_ID")
    if not database_id:
        raise NotionConfigurationError(
            "--notion-repair-database requires a database id. Pass --notion-database-id <id> or set "
            "NOTION_DATABASE_ID (or use --notion-create-database to bootstrap a new registry).",
        )

    token, _ = resolve_notion_credentials(require_parent=False)
    client = _build_client(_require_notion_client(), token)
    try:
        result = repair_database_schema(client, database_id=database_id, dry_run=dry_run)
    except ValueError as exc:
        raise NotionConfigurationError(str(exc)) from exc
    except Exception as exc:
        if _is_notion_api_error(exc):
            raise NotionAPIError(_friendly_notion_error_message(exc)) from exc
        raise

    for name, expected, actual in result.conflicts:
        if actual == "missing":
            logger.warning(
                "Property %r is absent — the database's title column has a different name. "
                "Rename it to %r in Notion (repair cannot rename properties).",
                name,
                name,
            )
        else:
            logger.warning(
                "Property %r: expected %s, found %s — left unchanged (resolve manually).",
                name,
                expected,
                actual,
            )
    if not result.to_add:
        if result.conflicts:
            logger.info(
                "No properties to add, but %d schema conflict(s) above need manual resolution.",
                len(result.conflicts),
            )
        else:
            logger.info("Registry database schema is up to date.")
    elif dry_run:
        for name in result.to_add:
            logger.info("[dry-run] would add property: %s", name)
        logger.info("[dry-run] %d propert(ies) would be added.", len(result.to_add))
    else:
        for name in result.to_add:
            logger.info("✓ Added property: %s", name)
        logger.info("✓ Repaired registry database: added %d propert(ies).", len(result.to_add))
    return result

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import importlib.metadata
import io
import json
import logging
import math
import os
import platform
import shlex
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from collections import Counter
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from functools import lru_cache, partial
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    NoReturn,
    Protocol,
    TextIO,
    TypeAlias,
    TypeVar,
    overload,
    runtime_checkable,
)

import cjapy
import pandas as pd
from requests.exceptions import RequestException
from tqdm import tqdm
from xlsxwriter.exceptions import XlsxWriterException

from cja_auto_sdr.api.fetch import classify_component_payload as _classify_component_payload
from cja_auto_sdr.api.fetch import fetch_component_payload as _fetch_validated_component_payload
from cja_auto_sdr.api.quality_policy import (
    QUALITY_POLICY_ALLOWED_KEYS,
    QUALITY_REPORT_PREFERRED_COLUMNS,
    _build_quality_report_dataframe,
    _canonical_quality_policy_key,
    _parse_non_negative_policy_int,
    apply_quality_policy_defaults,
    count_quality_issues_by_severity,
    has_quality_issues_at_or_above,
    load_quality_policy,
    normalize_quality_severity,
    write_quality_report_output,
)

# Dotenv loading is intentionally performed during runtime paths (CLI parsing and
# API configuration), not at import time, to avoid import-time filesystem I/O.
# ==================== IMPORTS FROM MODULAR SUBPACKAGES ====================
# These imports are from the new modular structure introduced in v3.2.0
# They are re-exported here for backwards compatibility
from cja_auto_sdr.api.resilience import (
    RETRYABLE_EXCEPTIONS,
    CircuitBreaker,
    ErrorMessageHelper,
    make_api_call_with_retry,
    retry_with_backoff,
)
from cja_auto_sdr.cli.mode_scoped_options import org_report_mode_scoped_option_specs
from cja_auto_sdr.cli.option_resolution import is_option_specified
from cja_auto_sdr.cli.option_resolution import resolve_long_option_token as _resolve_long_option_token
from cja_auto_sdr.cli.standalone_policy import (
    StandalonePrevalidationPolicy,
    standalone_prevalidation_policy,
)
from cja_auto_sdr.core import profiles as _profiles
from cja_auto_sdr.core.api_types import api_text
from cja_auto_sdr.core.colors import (
    ConsoleColors,
    _format_error_msg,
    format_file_size,
    open_file_in_default_app,
)
from cja_auto_sdr.core.config import (
    APITuningConfig,
    CacheConfig,
    CircuitBreakerConfig,
    CircuitState,
    LogConfig,
    RetryConfig,
    SDRConfig,
    WorkerConfig,
)
from cja_auto_sdr.core.constants import (
    AUTO_WORKERS_SENTINEL,
    BANNER_WIDTH,
    CONFIG_SCHEMA,
    CREDENTIAL_FIELDS,
    DEFAULT_API_FETCH_WORKERS,
    DEFAULT_AUTO_PRUNE_KEEP_LAST,
    DEFAULT_AUTO_PRUNE_KEEP_SINCE,
    DEFAULT_BATCH_WORKERS,
    DEFAULT_CACHE,
    DEFAULT_CACHE_SIZE,
    DEFAULT_CACHE_TTL,
    DEFAULT_LOG,
    DEFAULT_RETRY,
    DEFAULT_RETRY_CONFIG,
    DEFAULT_VALIDATION_WORKERS,
    DEFAULT_WORKERS,
    ENV_VAR_MAPPING,
    EXTENSION_TO_FORMAT,
    FORMAT_ALIASES,
    JWT_DEPRECATED_FIELDS,
    LOG_FILE_BACKUP_COUNT,
    LOG_FILE_MAX_BYTES,
    MAX_BATCH_WORKERS,
    QUALITY_SEVERITY_ORDER,
    QUALITY_SEVERITY_RANK,
    RETRYABLE_STATUS_CODES,
    TQDM_BAR_FORMAT,
    VALIDATION_SCHEMA,
    _get_credential_fields,
    auto_detect_workers,
    infer_format_from_path,
    should_generate_format,
)
from cja_auto_sdr.core.discovery_exceptions import (
    coerce_http_status_code as _coerce_http_status_code_core,
)
from cja_auto_sdr.core.discovery_exceptions import (
    extract_http_status_codes as _extract_http_status_codes_core,
)
from cja_auto_sdr.core.discovery_exceptions import (
    is_dataview_lookup_not_found_error as _is_inaccessible_dataview_lookup_error_core,
)
from cja_auto_sdr.core.discovery_exceptions import is_service_failure_payload, payload_error_text
from cja_auto_sdr.core.discovery_exceptions import (
    iter_error_chain_nodes as _iter_error_chain_nodes_core,
)
from cja_auto_sdr.core.discovery_payloads import (
    TOLERATED_LEGACY_LOOKUP_REASONS as _TOLERATED_LEGACY_LOOKUP_REASONS,
)
from cja_auto_sdr.core.discovery_payloads import (
    PayloadKind as _PayloadKind,
)
from cja_auto_sdr.core.discovery_payloads import (
    assess_dataview_lookup_payload as _assess_dataview_lookup_payload,
)
from cja_auto_sdr.core.error_output import (
    errors_as_json,
    print_document,
    report_error,
    scoped_error_output,
    set_errors_as_json,
    set_name_files,
)
from cja_auto_sdr.core.exceptions import (
    APIError,
    CircuitBreakerOpen,
    CJASDRError,
    ConcurrentOrgReportError,
    ConfigurationError,
    CredentialSourceError,
    LockOwnershipLostError,
    OutputError,
    ProfileConfigError,
    ProfileError,
    ProfileNotFoundError,
    RetryableHTTPError,
    ValidationError,
    api_connection_error_summary,
    api_connection_hint,
)
from cja_auto_sdr.core.frames import frame_records
from cja_auto_sdr.core.json_io import (
    dumps_json,
    load_json,
    name_the_target,
    parse_json,
    write_text_atomic_compatible,
)
from cja_auto_sdr.core.locks.manager import normalize_lock_stale_threshold_seconds
from cja_auto_sdr.core.pools import cancel_on_error
from cja_auto_sdr.core.text import cut_text
from cja_auto_sdr.core.version import __version__
from cja_auto_sdr.org.analyzer import OrgComponentAnalyzer, name_pattern_problem
from cja_auto_sdr.org.cache import DEFAULT_ORG_REPORT_SNAPSHOT_KEEP_LAST, OrgReportCache

# ==================== LEGACY DEFINITIONS REMOVED ====================
# The following sections have been moved to cja_auto_sdr.core:
# - Version (__version__) -> core/version.py
# - Exceptions (CJASDRError, etc.) -> core/exceptions.py
# - Config dataclasses (RetryConfig, etc.) -> core/config.py
# - Constants (FORMAT_ALIASES, etc.) -> core/constants.py
# - Colors (ConsoleColors, etc.) -> core/colors.py
#
# The following sections have been moved to cja_auto_sdr.api:
# - ErrorMessageHelper -> api/resilience.py
# - CircuitBreaker -> api/resilience.py
# - RETRYABLE_EXCEPTIONS -> api/resilience.py
# - retry_with_backoff -> api/resilience.py
# - make_api_call_with_retry -> api/resilience.py
#
# They are imported above for backwards compatibility.
# ==================== ORG-WIDE ANALYSIS IMPORTS ====================
# These were moved to cja_auto_sdr.org in v3.2.0
# They are re-exported here for backwards compatibility
from cja_auto_sdr.org.models import (
    ComponentDistribution,
    ComponentInfo,
    DataViewCluster,
    DataViewSummary,
    OrgReportComparison,
    OrgReportComparisonInput,
    OrgReportConfig,
    OrgReportLockRuntimeState,
    OrgReportResult,
    OrgReportTrending,
    SimilarityPair,
    build_org_report_comparison,
)

# ==================== LEGACY ORG-WIDE DEFINITIONS (REMOVED) ====================
# The following classes have been moved to cja_auto_sdr.org:
# - OrgReportConfig -> org/models.py
# - ComponentInfo -> org/models.py
# - DataViewSummary -> org/models.py
# - SimilarityPair -> org/models.py
# - DataViewCluster -> org/models.py
# - ComponentDistribution -> org/models.py
# - OrgReportResult -> org/models.py
# - OrgReportComparison -> org/models.py
# - OrgReportCache -> org/cache.py
# - OrgComponentAnalyzer -> org/analyzer.py
from cja_auto_sdr.org.writers import (
    _flatten_recommendation_for_tabular,
    _format_recommendation_context_entries,
    _normalize_org_report_output_format,
    _normalize_recommendation_for_json,
    _normalize_recommendation_severity,
    _render_distribution_bar,
    _validate_org_report_output_request,
)
from cja_auto_sdr.org.writers.compat import (
    CONSOLE_STATS_ONLY_OVERRIDE_MAPPING as _ORG_CONSOLE_STATS_ONLY_OVERRIDE_MAPPING,
)
from cja_auto_sdr.org.writers.compat import (
    CONSOLE_WRITER_OVERRIDE_MAPPING as _ORG_CONSOLE_WRITER_OVERRIDE_MAPPING,
)
from cja_auto_sdr.org.writers.compat import CSV_WRITER_OVERRIDE_MAPPING as _ORG_CSV_WRITER_OVERRIDE_MAPPING
from cja_auto_sdr.org.writers.compat import EMPTY_OVERRIDE_MAPPING as _ORG_EMPTY_OVERRIDE_MAPPING
from cja_auto_sdr.org.writers.compat import EXCEL_WRITER_OVERRIDE_MAPPING as _ORG_EXCEL_WRITER_OVERRIDE_MAPPING
from cja_auto_sdr.org.writers.compat import HTML_WRITER_OVERRIDE_MAPPING as _ORG_HTML_WRITER_OVERRIDE_MAPPING
from cja_auto_sdr.org.writers.compat import JSON_BUILDER_OVERRIDE_MAPPING as _ORG_JSON_BUILDER_OVERRIDE_MAPPING
from cja_auto_sdr.org.writers.compat import JSON_WRITER_OVERRIDE_MAPPING as _ORG_JSON_WRITER_OVERRIDE_MAPPING
from cja_auto_sdr.org.writers.compat import (
    MARKDOWN_WRITER_OVERRIDE_MAPPING as _ORG_MARKDOWN_WRITER_OVERRIDE_MAPPING,
)
from cja_auto_sdr.org.writers.compat import NOTION_WRITER_OVERRIDE_MAPPING as _ORG_NOTION_WRITER_OVERRIDE_MAPPING
from cja_auto_sdr.org.writers.compat import make_compat_wrapper as _make_org_writer_compat_wrapper
from cja_auto_sdr.org.writers.console import (
    write_org_report_comparison_console as _write_org_report_comparison_console_impl,
)
from cja_auto_sdr.org.writers.console import write_org_report_console as _write_org_report_console_impl
from cja_auto_sdr.org.writers.console import write_org_report_stats_only as _write_org_report_stats_only_impl
from cja_auto_sdr.org.writers.csv import write_org_report_csv as _write_org_report_csv_impl
from cja_auto_sdr.org.writers.excel import write_org_report_excel as _write_org_report_excel_impl
from cja_auto_sdr.org.writers.html import write_org_report_html as _write_org_report_html_impl
from cja_auto_sdr.org.writers.json import build_org_report_json_data as _build_org_report_json_data_impl
from cja_auto_sdr.org.writers.json import write_org_report_json as _write_org_report_json_impl
from cja_auto_sdr.org.writers.markdown import write_org_report_markdown as _write_org_report_markdown_impl
from cja_auto_sdr.org.writers.notion import write_org_report_notion as _write_org_report_notion_impl

PARALLEL_INVENTORY_MIN_TASKS = 2

# Operation status of optional SDR inventories. "completed" means the inventory
# operation finished (its result may legitimately be empty); it does not claim every
# upstream record parsed. "failed" means collection failed and the result is unknown.
INVENTORY_STATUS_COMPLETED = "completed"
INVENTORY_STATUS_FAILED = "failed"
INVENTORY_STATUS_NOT_REQUESTED = "not_requested"
_INVENTORY_STATUS_KEYS = ("derived", "calculated", "segments")
_INVENTORY_STATUS_METADATA_LABELS = {
    "derived": "Derived Fields Inventory Status",
    "calculated": "Calculated Metrics Inventory Status",
    "segments": "Segments Inventory Status",
}
_INVENTORY_UNAVAILABLE_LABELS = {
    "derived": "Derived field",
    "calculated": "Calculated metrics",
    "segments": "Segments",
}


def _inventory_unavailable_frame(key: str, data_view_id: str) -> pd.DataFrame:
    """Placeholder for an inventory whose collection failed (unknown, not empty)."""
    return pd.DataFrame(
        {
            "Status": [f"{_INVENTORY_UNAVAILABLE_LABELS[key]} inventory unavailable"],
            "Data View ID": [data_view_id],
            "Note": ["Inventory collection failed; see logs. This is not an empty result."],
        },
    )


# ==================== OUTPUT WRITER PROTOCOL ====================


@runtime_checkable
class OutputWriter(Protocol):
    """Protocol defining the interface for output format writers.

    All output writers should implement this interface to ensure
    consistent behavior and enable easy addition of new formats.

    Example implementation:
        class CSVWriter:
            def write(
                self,
                metrics_df: pd.DataFrame,
                dimensions_df: pd.DataFrame,
                dataview_info: dict,
                output_path: Path,
                quality_results: list[dict[str, Any]] | None = None
            ) -> str:
                # Write CSV files and return output path
                ...
    """

    def write(
        self,
        metrics_df: pd.DataFrame,
        dimensions_df: pd.DataFrame,
        dataview_info: dict[str, Any],
        output_path: Path,
        quality_results: list[dict[str, Any]] | None = None,
    ) -> str:
        """Write output in the implemented format.

        Args:
            metrics_df: DataFrame containing metrics data
            dimensions_df: DataFrame containing dimensions data
            dataview_info: Dictionary with data view metadata
            output_path: Base path for output files
            quality_results: Optional list of data quality issues

        Returns:
            Path to the created output file(s)

        Raises:
            OutputError: If writing fails
        """


# Type alias for validation issues
ValidationIssue = dict[str, Any]
DATA_QUALITY_COLUMNS: tuple[str, ...] = (
    "Severity",
    "Category",
    "Type",
    "Item Name",
    "Issue",
    "Details",
    "Rule ID",
    "Component IDs",
    "Occurrences",
    "Unaddressable IDs",
)

# Stable failure identity values used in ProcessingResult and run summaries.
FAILURE_CODE_CJA_INIT_FAILED = "CJA_INIT_FAILED"
FAILURE_CODE_DATAVIEW_LOOKUP_INVALID = "DATAVIEW_LOOKUP_INVALID"
FAILURE_CODE_COMPONENT_FETCH_FAILED = "COMPONENT_FETCH_FAILED"
FAILURE_CODE_REQUIRED_COMPONENTS_EMPTY = "REQUIRED_COMPONENTS_EMPTY"
FAILURE_CODE_DQ_VALIDATION_RUNTIME_FAILED = "DQ_VALIDATION_RUNTIME_FAILED"
FAILURE_CODE_OUTPUT_PERMISSION_DENIED = "OUTPUT_PERMISSION_DENIED"
FAILURE_CODE_OUTPUT_WRITE_FAILED = "OUTPUT_WRITE_FAILED"
FAILURE_CODE_BATCH_WORKER_EXCEPTION = "BATCH_WORKER_EXCEPTION"
FAILURE_CODE_UNEXPECTED_RUNTIME_ERROR = "UNEXPECTED_RUNTIME_ERROR"
FAILURE_CODE_UNCLASSIFIED_FAILURE = "UNCLASSIFIED_FAILURE"
FAILURE_CODE_REGISTRY: tuple[str, ...] = (
    FAILURE_CODE_CJA_INIT_FAILED,
    FAILURE_CODE_DATAVIEW_LOOKUP_INVALID,
    FAILURE_CODE_COMPONENT_FETCH_FAILED,
    FAILURE_CODE_REQUIRED_COMPONENTS_EMPTY,
    FAILURE_CODE_DQ_VALIDATION_RUNTIME_FAILED,
    FAILURE_CODE_OUTPUT_PERMISSION_DENIED,
    FAILURE_CODE_OUTPUT_WRITE_FAILED,
    FAILURE_CODE_BATCH_WORKER_EXCEPTION,
    FAILURE_CODE_UNEXPECTED_RUNTIME_ERROR,
    FAILURE_CODE_UNCLASSIFIED_FAILURE,
)

RUN_SUMMARY_SCHEMA_VERSION = "1.1"

# Note: Constants, error formatting, and ConsoleColors have been moved to
# cja_auto_sdr.core and are imported above.
# Note: ErrorMessageHelper, CircuitBreaker, retry_with_backoff, and
# make_api_call_with_retry have been moved to cja_auto_sdr.api.resilience

# ==================== PLACEHOLDER FOR DELETED API RESILIENCE CODE ====================
# The following large section (ErrorMessageHelper, RetryableHTTPError, RETRYABLE_EXCEPTIONS,
# CircuitBreaker, retry_with_backoff, make_api_call_with_retry) has been moved to
# cja_auto_sdr.api.resilience and imported above.
# ==================== DATA STRUCTURES ====================


from cja_auto_sdr.pipeline.models import BatchConfig, ProcessingConfig, ProcessingResult, WorkerArgs


@dataclass(frozen=True)
class ProcessingExecutionPolicy:
    """Derived execution policy for fetch/validation fail-closed behavior."""

    requested_formats: frozenset[str]
    inventory_only_omits_standard_sections: bool
    emits_embedded_metadata: bool
    required_component_endpoints: frozenset[str]
    validation_required_for_output: bool
    run_data_quality_validation: bool


@dataclass(frozen=True)
class DataQualityValidationResult:
    """Structured data-quality validation outcome for single-data-view processing."""

    data_quality_df: pd.DataFrame
    dq_issues: list[ValidationIssue] = field(default_factory=list)
    severity_counts: dict[str, int] = field(default_factory=dict)
    status: str = "completed"
    status_detail: str = ""
    failed: bool = False
    error_message: str = ""


@dataclass(frozen=True)
class DiffConfig:
    """Configuration bundle for live data view diff comparisons."""

    source_id: str
    target_id: str
    config_file: str = "config.json"
    output_format: str = "console"
    output_dir: str = "."
    changes_only: bool = False
    summary_only: bool = False
    ignore_fields: list[str] | None = None
    labels: tuple[str, str] | None = None
    quiet: bool = False
    show_only: list[str] | None = None
    metrics_only: bool = False
    dimensions_only: bool = False
    extended_fields: bool = False
    include_metadata: bool = False
    side_by_side: bool = False
    no_color: bool = False
    quiet_diff: bool = False
    reverse_diff: bool = False
    warn_threshold: float | None = None
    group_by_field: bool = False
    group_by_field_limit: int = 10
    diff_output: str | None = None
    format_pr_comment: bool = False
    auto_snapshot: bool = False
    auto_prune: bool = False
    snapshot_dir: str = "./snapshots"
    keep_last: int = 0
    keep_since: str | None = None
    keep_last_specified: bool = False
    keep_since_specified: bool = False
    profile: str | None = None


@dataclass(frozen=True)
class DiffSnapshotConfig:
    """Configuration bundle for snapshot-vs-live diff comparisons."""

    data_view_id: str
    snapshot_file: str
    config_file: str = "config.json"
    output_format: str = "console"
    output_dir: str = "."
    changes_only: bool = False
    summary_only: bool = False
    ignore_fields: list[str] | None = None
    labels: tuple[str, str] | None = None
    quiet: bool = False
    show_only: list[str] | None = None
    metrics_only: bool = False
    dimensions_only: bool = False
    extended_fields: bool = False
    include_metadata: bool = False
    side_by_side: bool = False
    no_color: bool = False
    quiet_diff: bool = False
    reverse_diff: bool = False
    warn_threshold: float | None = None
    group_by_field: bool = False
    group_by_field_limit: int = 10
    diff_output: str | None = None
    format_pr_comment: bool = False
    auto_snapshot: bool = False
    auto_prune: bool = False
    snapshot_dir: str = "./snapshots"
    keep_last: int = 0
    keep_since: str | None = None
    keep_last_specified: bool = False
    keep_since_specified: bool = False
    profile: str | None = None
    include_calc_metrics: bool = False
    include_segments: bool = False


class RunMode(Enum):
    """CLI run modes used by dispatch and run summary classification."""

    EXIT_CODES = "exit_codes"
    EXPLAIN_EXIT_CODE = "explain_exit_code"
    COMPLETION = "completion"
    SAMPLE_CONFIG = "sample_config"
    PROFILE_MANAGEMENT = "profile_management"
    GIT_INIT = "git_init"
    DISCOVERY = "discovery"
    CONFIG_STATUS = "config_status"
    VALIDATE_CONFIG = "validate_config"
    STATS = "stats"
    ORG_REPORT_SNAPSHOTS = "org_report_snapshots"
    ORG_REPORT = "org_report"
    LIST_SNAPSHOTS = "list_snapshots"
    PRUNE_SNAPSHOTS = "prune_snapshots"
    COMPARE_SNAPSHOTS = "compare_snapshots"
    DIFF = "diff"
    SNAPSHOT = "snapshot"
    DIFF_SNAPSHOT = "diff_snapshot"
    DRY_RUN = "dry_run"
    INVENTORY_SUMMARY = "inventory_summary"
    NOTION_PRINT_SCHEMA = "notion_print_schema"
    NOTION_REPAIR_DATABASE = "notion_repair_database"
    NOTION_PRUNE_ORPHANS = "notion_prune_orphans"
    WATCH = "watch"
    PUSH_TO_NOTION = "push_to_notion"
    SDR = "sdr"


def _coerce_run_mode(mode: object) -> RunMode | None:
    """Convert a raw run mode value to RunMode when possible."""
    if isinstance(mode, RunMode):
        return mode
    if isinstance(mode, str):
        with contextlib.suppress(ValueError):
            return RunMode(mode)
    return None


def _exit_error(msg: str, error_type: str | None = None) -> NoReturn:
    """Report the error on stderr and exit with code 1.

    Without ``error_type`` the message is about the command line itself. It stays plain text,
    like the usage errors of argparse.
    """
    if error_type is None:
        print(ConsoleColors.error(f"ERROR: {msg}"), file=sys.stderr)
    else:
        report_error(msg, error_type=error_type)
    sys.exit(1)


def _validate_json_typed_format(args: argparse.Namespace, *, output_format: str | None = None) -> None:
    from cja_auto_sdr.cli.execution import validate_json_typed_format as _impl

    _impl(args, output_format=output_format)


def _push_to_notion_from_json(
    json_file: str,
    output_dir: str | None = None,
    force_new: bool = False,
    database_id: str | None = None,
    create_database: bool = False,
) -> str:
    """Read an SDR JSON artifact and publish it to Notion.

    Returns the notion://pages/<id> identifier on success. Exits code 1 on
    file-not-found, JSON parse errors, missing Notion config/dep, or Notion
    API failures (auth, rate-limit, etc.) with a friendly message.
    """
    from cja_auto_sdr.output.sdr.coverage import COVERAGE_SHEET_NAME, coverage_frame_from_json
    from cja_auto_sdr.output.writers.notion import (
        NotionAPIError,
        NotionConfigurationError,
        NotionDependencyError,
        write_notion_output,
    )

    json_path = Path(json_file)
    if not os.path.exists(json_path):
        _exit_error(f"--push-to-notion: file not found: {json_file}", "input_error")

    try:
        payload = parse_json(json_path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        _exit_error(f"--push-to-notion: {json_file} is not a UTF-8 text file: {exc}", "input_error")
    except ValueError as exc:
        _exit_error(f"--push-to-notion: invalid JSON in {json_file}: {exc}", "input_error")
    except OSError as exc:
        _exit_error(f"--push-to-notion: failed to read {json_file}: {exc}", "input_error")

    if not isinstance(payload, dict):
        _exit_error(
            f"--push-to-notion: {json_file} must contain a JSON object (got {type(payload).__name__})",
            "input_error",
        )

    def _section(container: dict[str, Any], key: str) -> dict[str, Any]:
        value = container.get(key)
        return value if isinstance(value, dict) else {}

    def _rows(value: object, path: str) -> list[dict[str, Any]]:
        # Each table must be a list of JSON objects; anything else would reach
        # pd.DataFrame and fail with a traceback.
        if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
            _exit_error(
                f"--push-to-notion: '{path}' in {json_file} must be a list of objects (got {type(value).__name__})",
                "input_error",
            )
        return value

    metadata_dict = _section(payload, "metadata")
    tables = (
        ("Metrics", payload.get("metrics"), "metrics"),
        ("Dimensions", payload.get("dimensions"), "dimensions"),
        ("Data Quality", payload.get("data_quality"), "data_quality"),
        ("Derived Fields", _section(payload, "derived_fields").get("fields"), "derived_fields.fields"),
        ("Calculated Metrics", _section(payload, "calculated_metrics").get("metrics"), "calculated_metrics.metrics"),
        ("Segments", _section(payload, "segments").get("segments"), "segments.segments"),
    )
    data_dict: dict[str, pd.DataFrame] = {}
    for sheet_name, value, path in tables:
        if value:
            data_dict[sheet_name] = pd.DataFrame(_rows(value, path))
    coverage_frame = coverage_frame_from_json(payload.get("coverage"))
    if coverage_frame is not None:
        data_dict[COVERAGE_SHEET_NAME] = coverage_frame

    effective_output_dir = output_dir or str(json_path.parent)
    base_filename = json_path.stem

    try:
        return write_notion_output(
            data_dict=data_dict,
            metadata_dict=metadata_dict,
            base_filename=base_filename,
            output_dir=effective_output_dir,
            logger=logging.getLogger(__name__),
            force_new=force_new,
            database_id=database_id,
            create_database=create_database,
        )
    except (NotionConfigurationError, NotionDependencyError, NotionAPIError) as exc:
        _exit_error(str(exc), "publish_error")
    except OSError as exc:
        # The page registry in the output folder could not be read or saved.
        _exit_error(f"--push-to-notion: {exc}", "output_error")


def _normalize_output_format(raw_format: object) -> str | None:
    """Normalize CLI output format values defensively."""
    if raw_format is None:
        return None

    normalized = str(raw_format).strip().lower()
    return normalized or None


def _effective_workers_for_format(
    args: argparse.Namespace,
    requested_workers: int,
    *,
    workers_auto: bool,
) -> tuple[int, bool]:
    """Cap the worker count to 1 for ``--format notion``.

    Notion registry and database writes are serialized, so a Notion run must use
    a single worker. Explicit ``--workers > 1`` with ``--format notion`` is
    rejected earlier in validation; this additionally caps the *auto-resolved*
    batch worker count (which would otherwise scale with the data-view count and
    contradict the single-worker guarantee). Returns ``(workers, workers_auto)``
    unchanged for any other format.
    """
    if _normalize_output_format(getattr(args, "format", None)) == "notion":
        return 1, False
    return requested_workers, workers_auto


def _resolve_command_output_format(
    raw_format: object,
    *,
    supported_formats: Mapping[str, str],
    fallback_format: str,
    warning_scope: str,
    logger: AnyLogger | None = None,
    output_to_stdout: bool = False,
    stdout_fallback_format: str | None = None,
    stdout_allowed_formats: Collection[str] | None = None,
) -> str:
    """Resolve requested output format to a supported command format.

    Args:
        raw_format: User-provided format token from CLI args.
        supported_formats: Mapping of accepted aliases to canonical format names.
        fallback_format: Canonical fallback format when input is missing/unsupported.
        warning_scope: Human-readable command scope for warning messages.
        logger: Optional logger for warning emissions.
        output_to_stdout: Whether command output is being piped to stdout.
        stdout_fallback_format: Fallback format override for stdout paths.
        stdout_allowed_formats: Canonical formats allowed for stdout output.
    """
    active_logger = logger or logging.getLogger(__name__)
    allowed_stdout_formats = tuple(dict.fromkeys(stdout_allowed_formats or ()))

    effective_fallback = fallback_format
    if output_to_stdout and stdout_fallback_format is not None:
        effective_fallback = stdout_fallback_format
    if output_to_stdout and allowed_stdout_formats and effective_fallback not in allowed_stdout_formats:
        effective_fallback = allowed_stdout_formats[0]

    normalized_format = _normalize_output_format(raw_format)
    if normalized_format is None:
        return effective_fallback

    # "table" is the internal name of the console output. --format does not accept it.
    supported_list = ", ".join(
        sorted(
            name
            for name, canonical in supported_formats.items()
            if (name != "table" or "console" not in supported_formats)
            and not (output_to_stdout and allowed_stdout_formats and canonical not in allowed_stdout_formats)
        )
    )
    resolved_format = supported_formats.get(normalized_format)
    if resolved_format is None:
        active_logger.warning(
            "--format %s is not supported for %s (supported: %s); using %s",
            raw_format,
            warning_scope,
            supported_list,
            effective_fallback,
        )
        return effective_fallback

    if output_to_stdout and allowed_stdout_formats and resolved_format not in allowed_stdout_formats:
        active_logger.warning(
            "--format %s is not supported for %s with --output stdout (supported: %s); using %s",
            raw_format,
            warning_scope,
            supported_list,
            effective_fallback,
        )
        return effective_fallback

    return resolved_format


def _resolve_table_output_format(raw_format: str | None, *, command: str, output_to_stdout: bool) -> str:
    """Return ``table``, ``json`` or ``csv`` for a command that prints a table, and warn about any other format."""
    return _resolve_command_output_format(
        raw_format,
        supported_formats={"json": "json", "csv": "csv", "console": "table", "table": "table"},
        fallback_format="table",
        warning_scope=command,
        output_to_stdout=output_to_stdout,
        stdout_fallback_format="json",
        stdout_allowed_formats=("json", "csv"),
    )


def _print_error_list_to_stderr(
    header: str, details: list[Any], *, fallback_detail: str = "Unknown validation error"
) -> None:
    """Emit an error header and detail lines to stderr using one consistent stream."""
    print(ConsoleColors.error(header), file=sys.stderr)

    emitted_detail = False
    for detail in details:
        detail_text = str(detail).strip()
        if not detail_text:
            continue
        print(ConsoleColors.error(f"  - {detail_text}"), file=sys.stderr)
        emitted_detail = True

    if not emitted_detail:
        print(ConsoleColors.error(f"  - {fallback_detail}"), file=sys.stderr)


def _cli_option_specified(option_name: str, argv: list[str] | None = None) -> bool:
    """Return True if an option was explicitly provided via long-form token.

    Accepts canonical forms (`--flag`, `--flag=value`) and argparse-compatible
    long-option abbreviations (`--fla`, `--fla=value`) for the same option.
    """
    return is_option_specified(option_name, sys.argv[1:] if argv is None else argv, _known_long_options())


def _config_file_flag_given() -> bool:
    """Return True when --config-file or its second name --config was given."""
    return _cli_option_specified("--config-file") or _cli_option_specified("--config")


def _profile_flag_given(args: argparse.Namespace | None = None) -> bool:
    """Return True when --profile or -p was given, as opposed to CJA_PROFILE alone.

    The parser records this in ``profile_given``, so every spelling that argparse
    accepts counts, e.g. ``-qp prod``. The command line is read only for arguments
    that did not come from the parser.
    """
    given = getattr(args, "profile_given", None)
    if isinstance(given, bool):
        return given
    if any(token.startswith("-p") and not token.startswith("--") for token in sys.argv[1:]):
        return True
    return _cli_option_specified("--profile")


def _build_parser() -> argparse.ArgumentParser:
    """Return the parser from its own module.

    The callers keep what they read from it for the life of the process. ``parse_arguments`` of this
    module can be replaced, and then the replacement would stay in their caches.
    """
    from cja_auto_sdr.cli import parser as cli_parser

    return cli_parser.parse_arguments(return_parser=True, enable_autocomplete=False)


@lru_cache(maxsize=1)
def _option_flags() -> dict[str, str]:
    """Return parser dest -> the name that messages use for it, in the order of the parser."""
    parser = _build_parser()
    return {
        action.dest: action.option_strings[0] if action.option_strings else "a data view argument"
        for action in parser._actions
    }


@lru_cache(maxsize=1)
def _known_long_options() -> frozenset[str]:
    """Return canonical long-option strings from the configured parser."""
    parser = _build_parser()
    # CPython argparse internals: `_actions` is the parser's canonical option
    # registry and keeps this aligned with argparse abbreviation semantics.
    return frozenset(
        option for action in parser._actions for option in action.option_strings if option.startswith("--")
    )


def _cli_option_value(option_name: str, argv: list[str] | None = None) -> str | None:
    """Return the last valid value for --option VALUE or --option=VALUE from argv.

    This helper is intentionally conservative: for `--option VALUE` forms it
    ignores candidates that look like another long/short option (except `-`,
    which is a valid stdout token for some flags).
    """
    tokens = argv if argv is not None else sys.argv[1:]
    resolved_value: str | None = None
    known_long_options = _known_long_options() if option_name.startswith("--") else frozenset()

    for index, token in enumerate(tokens):
        canonical_option: str | None = None
        inline_value: str | None = None

        if token == option_name:
            canonical_option = option_name
        elif token.startswith(f"{option_name}="):
            canonical_option = option_name
            inline_value = token.split("=", 1)[1]
        elif option_name.startswith("--"):
            resolved_option = _resolve_long_option_token(token, known_long_options).canonical_option
            if resolved_option == option_name:
                canonical_option = option_name
                if "=" in token:
                    inline_value = token.split("=", 1)[1]

        if canonical_option != option_name:
            continue

        if inline_value is not None:
            if inline_value:
                resolved_value = inline_value
            continue

        if index + 1 >= len(tokens):
            continue

        candidate = tokens[index + 1]
        if candidate != "-" and candidate.startswith("-"):
            # Looks like another flag, so treat this occurrence as invalid.
            continue
        resolved_value = candidate

    return resolved_value


# QUALITY_REPORT_PREFERRED_COLUMNS -> api/quality_policy.py (re-imported above)
# QUALITY_POLICY_ALLOWED_KEYS -> api/quality_policy.py (re-imported above)

# Recoverable API/runtime failures that should surface as user-facing command
# errors (not uncaught tracebacks). Keep this centralized to avoid accidental
# exception narrowing drift across CLI command handlers.
RECOVERABLE_API_EXCEPTIONS: tuple[type[Exception], ...] = (
    APIError,
    RetryableHTTPError,
    OSError,
    AttributeError,
    KeyError,
    TypeError,
    ValueError,
)
RECOVERABLE_CONFIG_API_EXCEPTIONS: tuple[type[Exception], ...] = (
    ConfigurationError,
    *RECOVERABLE_API_EXCEPTIONS,
)
RECOVERABLE_BATCH_WORKER_EXCEPTIONS: tuple[type[Exception], ...] = (
    BrokenProcessPool,
    CJASDRError,
    *RECOVERABLE_API_EXCEPTIONS,
)
RECOVERABLE_ORG_REPORT_EXCEPTIONS: tuple[type[Exception], ...] = (
    CJASDRError,
    *RECOVERABLE_CONFIG_API_EXCEPTIONS,
)
# Final guard for CLI command handlers. Some runtime/auth/bootstrap failures
# from third-party dependencies (notably cjapy) still surface as plain
# `Exception`; command boundaries should return controlled failures, not
# tracebacks.
#
# Prefer the tiered pattern used in handle_compare_snapshots_command()
# (FileNotFoundError -> ValueError -> CJASDRError|OSError -> Exception)
# for new command handlers to preserve differentiated user messaging.
RECOVERABLE_COMMAND_HANDLER_EXCEPTIONS: tuple[type[Exception], ...] = (
    CJASDRError,
    *RECOVERABLE_CONFIG_API_EXCEPTIONS,
    Exception,
)
# Recoverable failures during optional inventory collection. These code paths
# are best-effort and must never fail the primary SDR/inventory-summary flow.
# Keep this broad by design to protect command robustness against unexpected
# third-party or builder regressions while still allowing BaseException
# subclasses (e.g., KeyboardInterrupt/SystemExit) to propagate.
RECOVERABLE_OPTIONAL_INVENTORY_EXCEPTIONS: tuple[type[Exception], ...] = (Exception,)
RECOVERABLE_INVENTORY_SUMMARY_EXCEPTIONS: tuple[type[Exception], ...] = RECOVERABLE_OPTIONAL_INVENTORY_EXCEPTIONS
# Optional git snapshot re-fetch runs after successful SDR generation and must
# not terminate the command. Keep broad to preserve graceful degradation.
RECOVERABLE_GIT_SNAPSHOT_REFETCH_EXCEPTIONS: tuple[type[Exception], ...] = (Exception,)
# Data quality validation runs at a fail-closed boundary for SDR generation.
# Catch broad Exception here to return a controlled failed ProcessingResult.
VALIDATION_CATCH_BOUNDARY_EXCEPTIONS: tuple[type[Exception], ...] = (Exception,)
# Backwards-compatible alias for external imports that referenced the old name.
RECOVERABLE_VALIDATION_EXCEPTIONS: tuple[type[Exception], ...] = VALIDATION_CATCH_BOUNDARY_EXCEPTIONS
# Per-item stats collection must be fully resilient: one broken DV must never
# abort the stats command. Intentionally broad.
RECOVERABLE_STATS_ROW_EXCEPTIONS: tuple[type[Exception], ...] = (Exception,)


def _print_api_hint(
    exc: Exception,
    *,
    indent: str = "  ",
    file: TextIO | None = None,
    enabled: bool = True,
    context: str | None = None,
) -> None:
    """Print an actionable hint for *exc* if one is available."""
    if not enabled:
        return
    hint = api_connection_hint(exc, context=context)
    if hint:
        _file = file or sys.stderr
        print(file=_file)
        for line in hint.splitlines():
            print(ConsoleColors.warning(f"{indent}{line}"), file=_file)


def _log_optional_inventory_failure(
    logger: AnyLogger,
    *,
    inventory_label: str,
    error: Exception,
    summary_mode: bool,
) -> None:
    """Log non-fatal optional inventory failures consistently."""
    if summary_mode:
        logger.warning(f"Failed to build {inventory_label}: {error_text(error)}")
    else:
        logger.error(_format_error_msg(f"during {inventory_label}", error=error))
        logger.info(f"Continuing with SDR generation despite {inventory_label} errors")
    logger.debug(f"Optional inventory failure details: {error!r}")


def _log_validation_failure(logger: AnyLogger, *, error: Exception) -> None:
    """Log fatal validation failures consistently."""
    logger.error(_format_error_msg("during data quality validation", error=error))
    logger.info("Aborting SDR generation because data quality validation did not complete")
    logger.debug(f"Validation failure details: {error!r}")


def _empty_data_quality_dataframe() -> pd.DataFrame:
    """Return an empty, schema-consistent data-quality dataframe."""
    return pd.DataFrame(columns=list(DATA_QUALITY_COLUMNS))


def _collect_data_quality_results(
    *,
    dq_checker: DataQualityChecker,
    max_issues: int,
) -> tuple[pd.DataFrame, list[ValidationIssue], dict[str, int]]:
    """Collect data-quality dataframe payloads with defensive shape/type checks."""
    data_quality_df = dq_checker.get_issues_dataframe(max_issues=max_issues)
    if not isinstance(data_quality_df, pd.DataFrame):
        raise TypeError(
            f"Data quality checker returned non-DataFrame payload ({type(data_quality_df).__name__})",
        )

    dq_issues = frame_records(data_quality_df) if dq_checker.issues else []
    severity_counts = count_quality_issues_by_severity(dq_issues)
    return data_quality_df, dq_issues, severity_counts


def _run_data_quality_validation(
    *,
    logger: AnyLogger,
    perf_tracker: PerformanceTracker,
    metrics: pd.DataFrame,
    dimensions: pd.DataFrame,
    quiet: bool,
    production_mode: bool,
    shared_cache: SharedValidationCache | None,
    enable_cache: bool,
    cache_size: int,
    cache_ttl: int,
    clear_cache: bool,
    max_issues: int,
    skip_validation: bool,
    execution_policy: ProcessingExecutionPolicy,
    metrics_only: bool = False,
    dimensions_only: bool = False,
) -> DataQualityValidationResult:
    """Execute validation and issue extraction with fail-closed semantics."""
    if not execution_policy.run_data_quality_validation:
        if skip_validation:
            status_detail = "Skipped (--skip-validation)"
        else:
            status_detail = "Skipped (data quality validation is not part of the requested output contract)"
        logger.info("=" * BANNER_WIDTH)
        if skip_validation:
            logger.info("Skipping data quality validation (--skip-validation)")
        else:
            logger.info(
                "Skipping data quality validation (not emitted for inventory-only %s output)",
                ", ".join(sorted(execution_policy.requested_formats)),
            )
        logger.info("=" * BANNER_WIDTH)
        return DataQualityValidationResult(
            data_quality_df=_empty_data_quality_dataframe(),
            status="skipped",
            status_detail=status_detail,
        )

    logger.info("=" * BANNER_WIDTH)
    logger.info("Starting data quality validation (optimized)")
    logger.info("=" * BANNER_WIDTH)

    perf_tracker.start("Data Quality Validation")
    try:
        # Create validation cache if enabled.
        # Use shared cache if provided (from batch processing), otherwise create local cache.
        validation_cache: ValidationCache | SharedValidationCache | None = None
        if shared_cache is not None:
            validation_cache = shared_cache
            logger.info("Using shared validation cache from batch processor")
        elif enable_cache:
            validation_cache = ValidationCache(max_size=cache_size, ttl_seconds=cache_ttl, logger=logger)
            if clear_cache:
                validation_cache.clear()
                logger.info(f"Validation cache cleared and enabled (max_size={cache_size}, ttl={cache_ttl}s)")
            else:
                logger.info(f"Validation cache enabled (max_size={cache_size}, ttl={cache_ttl}s)")

        dq_checker = DataQualityChecker(
            logger,
            validation_cache=validation_cache,
            quiet=quiet,
            log_high_severity_issues=not production_mode,
        )

        # Run parallel data quality checks (10-15% faster than sequential).
        logger.info("Running parallel data quality checks...")
        dq_checker.check_all_parallel(
            metrics_df=metrics,
            dimensions_df=dimensions,
            metrics_required_fields=VALIDATION_SCHEMA["required_metric_fields"],
            dimensions_required_fields=VALIDATION_SCHEMA["required_dimension_fields"],
            critical_fields=VALIDATION_SCHEMA["critical_fields"],
            include_metrics=not dimensions_only,
            include_dimensions=not metrics_only,
        )
        dq_checker.log_summary()

        # Log cache statistics if cache was used.
        if validation_cache is not None:
            perf_tracker.add_cache_statistics(validation_cache)

        data_quality_df, dq_issues, severity_counts = _collect_data_quality_results(
            dq_checker=dq_checker,
            max_issues=max_issues,
        )
        return DataQualityValidationResult(
            data_quality_df=data_quality_df,
            dq_issues=dq_issues,
            severity_counts=severity_counts,
            status="completed",
            status_detail="Completed",
        )
    except VALIDATION_CATCH_BOUNDARY_EXCEPTIONS as e:
        _log_validation_failure(logger, error=e)
        return DataQualityValidationResult(
            data_quality_df=_empty_data_quality_dataframe(),
            status="failed",
            status_detail=f"Failed ({error_text(e)})",
            failed=True,
            error_message=error_text(e),
        )
    finally:
        perf_tracker.end("Data Quality Validation")


def _resolve_requested_output_formats(output_format: str) -> frozenset[str]:
    """Resolve output aliases into concrete format names."""
    if output_format == "all":
        return frozenset({"excel", "csv", "json", "html", "markdown"})
    if output_format in FORMAT_ALIASES:
        return frozenset(str(fmt) for fmt in FORMAT_ALIASES[output_format])
    return frozenset({output_format})


STANDARD_COMPONENT_ENDPOINTS: frozenset[str] = frozenset({"metrics", "dimensions"})
EMBEDDED_METADATA_FORMATS: frozenset[str] = frozenset({"json", "html", "markdown", "notion"})


def _should_emit_standard_sdr_sections(*, inventory_only: bool) -> bool:
    """Return whether this run emits standard SDR sections (metadata/quality/components)."""
    # Inventory-only mode always excludes standard SDR sections from output payloads.
    return not inventory_only


def _resolve_standard_component_requirements(*, metrics_only: bool, dimensions_only: bool) -> frozenset[str]:
    """Resolve required standard component endpoints for non-inventory-only SDR runs."""
    if metrics_only and dimensions_only:
        return STANDARD_COMPONENT_ENDPOINTS

    required_component_endpoints: set[str] = set()
    if not dimensions_only:
        required_component_endpoints.add("metrics")
    if not metrics_only:
        required_component_endpoints.add("dimensions")
    return frozenset(required_component_endpoints)


def _resolve_required_component_endpoints(
    *,
    inventory_only: bool,
    include_derived_inventory: bool,
    metrics_only: bool,
    dimensions_only: bool,
    quality_report_only: bool,
) -> frozenset[str]:
    """Resolve component endpoints that must fail-closed for this run."""
    if quality_report_only:
        # The report covers only the requested family, so only that family is required.
        return _resolve_standard_component_requirements(
            metrics_only=metrics_only,
            dimensions_only=dimensions_only,
        )
    if include_derived_inventory:
        # Derived inventory always depends on both component payloads.
        return STANDARD_COMPONENT_ENDPOINTS
    if not _should_emit_standard_sdr_sections(inventory_only=inventory_only):
        return frozenset()
    return _resolve_standard_component_requirements(
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
    )


def _build_processing_execution_policy(
    *,
    output_format: str,
    inventory_only: bool,
    include_derived_inventory: bool,
    metrics_only: bool,
    dimensions_only: bool,
    quality_report_only: bool,
    skip_validation: bool,
) -> ProcessingExecutionPolicy:
    """Determine which fetch/validation failures must be fail-closed for this run."""
    requested_formats = _resolve_requested_output_formats(output_format)
    emits_standard_sdr_sections = _should_emit_standard_sdr_sections(inventory_only=inventory_only)
    inventory_only_omits_standard_sections = not emits_standard_sdr_sections
    emits_embedded_metadata = bool(requested_formats & EMBEDDED_METADATA_FORMATS)

    required_component_endpoints = _resolve_required_component_endpoints(
        inventory_only=inventory_only,
        include_derived_inventory=include_derived_inventory,
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
        quality_report_only=quality_report_only,
    )

    validation_required_for_output = quality_report_only or emits_standard_sdr_sections
    run_data_quality_validation = validation_required_for_output and not skip_validation

    return ProcessingExecutionPolicy(
        requested_formats=requested_formats,
        inventory_only_omits_standard_sections=inventory_only_omits_standard_sections,
        emits_embedded_metadata=emits_embedded_metadata,
        required_component_endpoints=required_component_endpoints,
        validation_required_for_output=validation_required_for_output,
        run_data_quality_validation=run_data_quality_validation,
    )


def _resolve_empty_required_component_endpoints(
    *,
    required_component_endpoints: Collection[str],
    metrics: pd.DataFrame,
    dimensions: pd.DataFrame,
    fetch_statuses: Mapping[str, Any],
) -> list[str]:
    """Return required component endpoints whose fetched payloads are empty."""
    component_frames = {
        "metrics": metrics,
        "dimensions": dimensions,
    }
    empty_required_components: list[str] = []
    for endpoint in sorted(required_component_endpoints):
        status = fetch_statuses.get(endpoint)
        if str(getattr(status, "status", "")).lower() == "failed":
            continue
        frame = component_frames.get(endpoint)
        if isinstance(frame, pd.DataFrame) and frame.empty:
            empty_required_components.append(endpoint)
    return empty_required_components


def _resolve_component_metadata_values(
    *,
    endpoint: str,
    dataframe: pd.DataFrame,
    breakdown: list[str],
    fetch_statuses: Mapping[str, Any],
) -> tuple[int | str, str]:
    """Build truthful metadata values for a component count and breakdown."""
    status = fetch_statuses.get(endpoint)
    endpoint_status = str(getattr(status, "status", "")).lower()
    failure_detail = str(getattr(status, "error_message", "")) or str(getattr(status, "reason", ""))
    if endpoint_status == "failed":
        unavailable_detail = f"Unavailable ({endpoint} fetch failed"
        if failure_detail:
            unavailable_detail += f": {failure_detail}"
        unavailable_detail += ")"
        return unavailable_detail, unavailable_detail

    component_label = endpoint.replace("_", " ")
    empty_message = f"No {component_label} found"
    return len(dataframe), "\n".join(breakdown) if breakdown else empty_message


def _resolve_validation_metadata_values(
    *,
    validation_status: str,
    validation_status_detail: str,
    dq_issues: Collection[Mapping[str, Any]],
    severity_counts: Mapping[str, int],
) -> tuple[str, int | str, str]:
    """Build truthful metadata values for validation status and issue summary."""
    if validation_status == "completed":
        dq_summary = [f"{sev}: {count}" for sev, count in severity_counts.items()]
        return "Completed", len(dq_issues), "\n".join(dq_summary) if dq_summary else "No issues"
    if validation_status == "failed":
        return "Failed", "Unavailable", validation_status_detail or "Validation failed"
    return "Skipped", "Not run", validation_status_detail or "Validation skipped"


def _build_sdr_metadata_dataframe(
    *,
    data_view_id: str,
    lookup_data: DataViewPayload | None,
    metrics: pd.DataFrame,
    dimensions: pd.DataFrame,
    fetch_statuses: Mapping[str, Any],
    validation_status: str,
    validation_status_detail: str,
    dq_issues: Collection[Mapping[str, Any]],
    severity_counts: Mapping[str, int],
    partial_reasons: Iterable[str] | None,
    segments_inventory_obj: SegmentsInventory | None,
    calculated_inventory_obj: CalculatedMetricsInventory | None,
    derived_inventory_obj: DerivedFieldInventory | None,
    inventory_statuses: Mapping[str, str] | None = None,
    quality_gate_rows: Iterable[tuple[str, str]] = (),
) -> pd.DataFrame:
    """Build the metadata DataFrame for SDR artifacts.

    ``quality_gate_rows`` (from the run coverage) adds the ``--fail-on-quality``
    verdict and threshold after the data quality summary when a gate was requested.
    """
    metric_types = metrics["type"].value_counts().to_dict() if not metrics.empty and "type" in metrics.columns else {}
    metric_summary = [f"{type_}: {count}" for type_, count in metric_types.items()]

    dimension_types = (
        dimensions["type"].value_counts().to_dict() if not dimensions.empty and "type" in dimensions.columns else {}
    )
    dimension_summary = [f"{type_}: {count}" for type_, count in dimension_types.items()]

    current_time = datetime.now(UTC).astimezone()
    formatted_timestamp = current_time.strftime("%Y-%m-%d %H:%M:%S %Z")

    metrics_count_value, metrics_breakdown_value = _resolve_component_metadata_values(
        endpoint="metrics",
        dataframe=metrics,
        breakdown=metric_summary,
        fetch_statuses=fetch_statuses,
    )
    dimensions_count_value, dimensions_breakdown_value = _resolve_component_metadata_values(
        endpoint="dimensions",
        dataframe=dimensions,
        breakdown=dimension_summary,
        fetch_statuses=fetch_statuses,
    )
    validation_status_value, dq_issues_value, dq_summary_value = _resolve_validation_metadata_values(
        validation_status=validation_status,
        validation_status_detail=validation_status_detail,
        dq_issues=dq_issues,
        severity_counts=severity_counts,
    )

    metadata_properties = [
        "Generated Date & timestamp and timezone",
        "Data View ID",
        "Data View Name",
        "Tool Version",
        "Total Metrics",
        "Metrics Breakdown",
        "Total Dimensions",
        "Dimensions Breakdown",
        "Data Quality Validation Status",
        "Data Quality Issues",
        "Data Quality Summary",
    ]
    # No float and no None: a raw name from the API can be NaN or null.
    metadata_values: list[str | int] = [
        formatted_timestamp,
        data_view_id,
        _display_data_view_name(lookup_data.get("name") if isinstance(lookup_data, Mapping) else None),
        __version__,
        metrics_count_value,
        metrics_breakdown_value,
        dimensions_count_value,
        dimensions_breakdown_value,
        validation_status_value,
        dq_issues_value,
        dq_summary_value,
    ]
    for gate_property, gate_value in quality_gate_rows:
        metadata_properties.append(gate_property)
        metadata_values.append(gate_value)

    normalized_partial_output, normalized_partial_reasons = _normalize_partial_state(False, partial_reasons)
    if normalized_partial_output:
        metadata_properties.extend(["Partial Output", "Partial Reasons"])
        metadata_values.extend(["Yes", ", ".join(normalized_partial_reasons)])

    if segments_inventory_obj or calculated_inventory_obj or derived_inventory_obj:
        metadata_properties.append("--- Inventory Statistics ---")
        metadata_values.append("")

    if segments_inventory_obj:
        seg_summary = segments_inventory_obj.get_summary()
        seg_count = seg_summary.get("total_segments", 0)
        seg_complexity = seg_summary.get("complexity", {})
        seg_high = seg_complexity.get("high_complexity_count", 0)
        seg_elevated = seg_complexity.get("elevated_complexity_count", 0)
        seg_avg = seg_complexity.get("average", 0)
        seg_max = seg_complexity.get("max", 0)
        metadata_properties.extend(
            [
                "Segments Count",
                "Segments Complexity (Avg / Max)",
                "Segments High Complexity (≥75)",
                "Segments Elevated Complexity (50-74)",
            ],
        )
        metadata_values.extend([seg_count, f"{seg_avg:.1f} / {seg_max:.1f}", seg_high, seg_elevated])

    if calculated_inventory_obj:
        calc_summary = calculated_inventory_obj.get_summary()
        calc_count = calc_summary.get("total_calculated_metrics", 0)
        calc_complexity = calc_summary.get("complexity", {})
        calc_high = calc_complexity.get("high_complexity_count", 0)
        calc_elevated = calc_complexity.get("elevated_complexity_count", 0)
        calc_avg = calc_complexity.get("average", 0)
        calc_max = calc_complexity.get("max", 0)
        metadata_properties.extend(
            [
                "Calculated Metrics Count",
                "Calculated Metrics Complexity (Avg / Max)",
                "Calculated Metrics High Complexity (≥75)",
                "Calculated Metrics Elevated Complexity (50-74)",
            ],
        )
        metadata_values.extend([calc_count, f"{calc_avg:.1f} / {calc_max:.1f}", calc_high, calc_elevated])

    if derived_inventory_obj:
        derived_summary = derived_inventory_obj.get_summary()
        derived_count = derived_summary.get("total_derived_fields", 0)
        derived_metrics = derived_summary.get("metrics_count", 0)
        derived_dimensions = derived_summary.get("dimensions_count", 0)
        derived_complexity = derived_summary.get("complexity", {})
        derived_high = derived_complexity.get("high_complexity_count", 0)
        derived_elevated = derived_complexity.get("elevated_complexity_count", 0)
        derived_avg = derived_complexity.get("average", 0)
        derived_max = derived_complexity.get("max", 0)
        metadata_properties.extend(
            [
                "Derived Fields Count",
                "Derived Fields Breakdown",
                "Derived Fields Complexity (Avg / Max)",
                "Derived Fields High Complexity (≥75)",
                "Derived Fields Elevated Complexity (50-74)",
            ],
        )
        metadata_values.extend(
            [
                derived_count,
                f"Metrics: {derived_metrics}, Dimensions: {derived_dimensions}",
                f"{derived_avg:.1f} / {derived_max:.1f}",
                derived_high,
                derived_elevated,
            ],
        )

    for key in _INVENTORY_STATUS_KEYS:
        status = (inventory_statuses or {}).get(key, INVENTORY_STATUS_NOT_REQUESTED)
        if status != INVENTORY_STATUS_NOT_REQUESTED:
            metadata_properties.append(_INVENTORY_STATUS_METADATA_LABELS[key])
            metadata_values.append(status)

    return pd.DataFrame({"Property": metadata_properties, "Value": metadata_values})


def _display_data_view_name(raw: object) -> str:
    """Return a printable data view name: "Unknown" for None, NaN, or blank values."""
    if raw is None:
        return "Unknown"
    try:
        if pd.isna(raw):
            return "Unknown"
    except (TypeError, ValueError):  # noqa: S110 - no single answer means not missing
        # pd.isna cannot give a single yes or no for this value, so it is not treated as missing.
        pass
    try:
        text = str(raw)
    except Exception:  # noqa: BLE001 - an unprintable name is displayed as Unknown
        return "Unknown"
    return text if text.strip() else "Unknown"


def _metadata_dataframe_to_dict(metadata_df: pd.DataFrame) -> dict[str, Any]:
    """Convert metadata DataFrame into embedded metadata dict form."""
    if metadata_df.empty:
        return {}
    values = metadata_df.set_index(metadata_df.columns[0])[metadata_df.columns[1]].to_dict()
    return {str(name): value for name, value in values.items()}


T = TypeVar("T")


def _run_optional_inventory_step(
    *,
    logger: AnyLogger,
    inventory_label: str,
    summary_mode: bool,
    build_inventory: Callable[[], T],
    recoverable_exceptions: tuple[type[Exception], ...] = RECOVERABLE_OPTIONAL_INVENTORY_EXCEPTIONS,
    on_import_error: Callable[[ImportError], None] | None = None,
) -> T | None:
    """Run best-effort optional inventory logic without aborting the primary command flow."""
    try:
        return build_inventory()
    except ImportError as e:
        if on_import_error is not None:
            on_import_error(e)
        else:
            _log_optional_inventory_failure(
                logger,
                inventory_label=inventory_label,
                error=e,
                summary_mode=summary_mode,
            )
        logger.debug(f"Optional inventory import failure details: {e!r}")
    except recoverable_exceptions as e:
        _log_optional_inventory_failure(
            logger,
            inventory_label=inventory_label,
            error=e,
            summary_mode=summary_mode,
        )
    return None


def _refetch_git_snapshot_for_commit(
    *,
    snapshot: DataViewSnapshot,
    data_view_id: str,
    config_file: str,
    profile: str | None,
    include_calculated_metrics: bool,
    include_segments_inventory: bool,
) -> DataViewSnapshot | None:
    """Snapshot re-fetch used by the optional --git-commit flow.

    Returns the re-fetched snapshot, or the original snapshot when only optional
    inventory enrichment failed. Returns ``None`` when the snapshot had no
    component data and the re-fetch failed: saving that empty snapshot would
    record every component as removed, so callers must not save or commit it.
    """
    needs_fetch = not snapshot.metrics and not snapshot.dimensions
    needs_inventory = include_calculated_metrics or include_segments_inventory
    if not (needs_fetch or needs_inventory):
        return snapshot

    fetch_reason = "inventory" if needs_inventory and not needs_fetch else "data"
    print(f"Fetching {fetch_reason} for Git snapshot...")
    try:
        temp_logger = logging.getLogger("git_snapshot")
        temp_logger.setLevel(logging.WARNING)
        cja = initialize_cja(config_file, temp_logger, profile=profile)
        if cja:
            snapshot_mgr = SnapshotManager(temp_logger)
            return snapshot_mgr.create_snapshot(
                cja,
                data_view_id,
                quiet=True,
                include_calculated_metrics=include_calculated_metrics,
                include_segments=include_segments_inventory,
            )
        print(ConsoleColors.warning("  Could not fetch snapshot data: CJA client initialization failed"))
    except RECOVERABLE_GIT_SNAPSHOT_REFETCH_EXCEPTIONS as e:
        print(ConsoleColors.warning(f"  Could not fetch snapshot data: {error_text(e)}"))
        _print_api_hint(e, file=sys.stdout)
    if needs_fetch:
        return None
    return snapshot


# Quality policy helpers -> api/quality_policy.py (re-imported above):
# _canonical_quality_policy_key, _parse_non_negative_policy_int,
# _parse_boolean_policy_flag, load_quality_policy, apply_quality_policy_defaults,
# normalize_quality_severity, count_quality_issues_by_severity,
# has_quality_issues_at_or_above


# aggregate_quality_issues -> output/run_summary.py (re-imported below for patch compatibility)
from cja_auto_sdr.output.run_summary import aggregate_quality_issues


def resolve_auto_prune_retention(
    keep_last: int,
    keep_since: str | None,
    auto_prune: bool,
    keep_last_specified: bool = False,
    keep_since_specified: bool = False,
) -> tuple[int, str | None]:
    """Resolve effective retention settings for auto-prune defaults.

    Defaults are applied only when both retention flags were omitted.
    Explicit values (including --keep-last 0) are preserved.
    """
    effective_keep_last = keep_last
    effective_keep_since = keep_since

    if auto_prune and not keep_last_specified and not keep_since_specified:
        if effective_keep_last <= 0:
            effective_keep_last = DEFAULT_AUTO_PRUNE_KEEP_LAST
        if not effective_keep_since:
            effective_keep_since = DEFAULT_AUTO_PRUNE_KEEP_SINCE

    return effective_keep_last, effective_keep_since


# _build_quality_report_dataframe, write_quality_report_output -> api/quality_policy.py (re-imported above)


def _normalize_exit_code(code: object) -> int:
    """Normalize SystemExit.code or arbitrary values to an integer exit code."""
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    return 1


def _infer_run_status(exit_code: int, run_state: Mapping[str, Any]) -> str:
    """Classify run summary status based on known policy paths, not raw exit code alone."""
    if exit_code == 0:
        return "success"

    details = run_state.get("details") or {}
    mode = _coerce_run_mode(run_state.get("mode"))
    operation_success = details.get("operation_success")

    # SDR quality gate
    if bool(run_state.get("quality_gate_failed", False)) and exit_code == 2:
        return "policy_exit"

    # Org governance threshold gate
    if (
        mode == RunMode.ORG_REPORT
        and exit_code == 2
        and bool(details.get("thresholds_exceeded"))
        and bool(details.get("fail_on_threshold"))
    ):
        return "policy_exit"

    # Diff family policy exits (changes found or warn-threshold exit 3)
    if (
        mode in {RunMode.DIFF, RunMode.DIFF_SNAPSHOT, RunMode.COMPARE_SNAPSHOTS}
        and operation_success is True
        and exit_code in (2, 3)
    ):
        return "policy_exit"

    return "error"


def _run_mode_checks(args: argparse.Namespace) -> tuple[tuple[RunMode, bool], ...]:
    """Build run-mode checks once so inference and validation share precedence."""
    completion_shell = _completion_shell_from_args(args)
    return (
        (RunMode.EXPLAIN_EXIT_CODE, getattr(args, "explain_exit_code", None) is not None),
        (RunMode.EXIT_CODES, getattr(args, "exit_codes", False)),
        (RunMode.COMPLETION, completion_shell is not None),
        (RunMode.SAMPLE_CONFIG, getattr(args, "sample_config", False)),
        (RunMode.NOTION_PRINT_SCHEMA, getattr(args, "notion_print_database_schema", False)),
        (
            RunMode.PROFILE_MANAGEMENT,
            bool(
                getattr(args, "profile_list", False)
                or getattr(args, "profile_add", None)
                or getattr(args, "profile_test", None)
                or getattr(args, "profile_import", None)
                or getattr(args, "profile_show", None)
                or getattr(args, "profile_overwrite", False),
            ),
        ),
        (RunMode.GIT_INIT, getattr(args, "git_init", False)),
        (
            RunMode.DISCOVERY,
            bool(
                getattr(args, "list_dataviews", False)
                or getattr(args, "list_connections", False)
                or getattr(args, "list_datasets", False)
                or getattr(args, "describe_dataview", None)
                or getattr(args, "list_metrics", None)
                or getattr(args, "list_dimensions", None)
                or getattr(args, "list_segments", None)
                or getattr(args, "list_calculated_metrics", None)
            ),
        ),
        (
            RunMode.CONFIG_STATUS,
            bool(
                getattr(args, "show_config", False)
                or getattr(args, "config_status", False)
                or getattr(args, "config_json", False)
            ),
        ),
        (RunMode.VALIDATE_CONFIG, getattr(args, "validate_config", False)),
        (RunMode.STATS, getattr(args, "stats", False)),
        (
            RunMode.ORG_REPORT_SNAPSHOTS,
            bool(
                getattr(args, "list_org_report_snapshots", False)
                or getattr(args, "inspect_org_report_snapshot", None)
                or getattr(args, "prune_org_report_snapshots", False)
            ),
        ),
        (RunMode.ORG_REPORT, getattr(args, "org_report", False)),
        (RunMode.LIST_SNAPSHOTS, getattr(args, "list_snapshots", False)),
        (RunMode.PRUNE_SNAPSHOTS, getattr(args, "prune_snapshots", False)),
        (RunMode.COMPARE_SNAPSHOTS, bool(getattr(args, "compare_snapshots", None))),
        (RunMode.DIFF, getattr(args, "diff", False)),
        (RunMode.SNAPSHOT, bool(getattr(args, "snapshot", None))),
        (
            RunMode.DIFF_SNAPSHOT,
            bool(getattr(args, "compare_with_prev", False) or getattr(args, "diff_snapshot", None)),
        ),
        (RunMode.NOTION_REPAIR_DATABASE, getattr(args, "notion_repair_database", False)),
        (RunMode.NOTION_PRUNE_ORPHANS, getattr(args, "notion_prune_orphans", False)),
        (RunMode.DRY_RUN, getattr(args, "dry_run", False)),
        (RunMode.INVENTORY_SUMMARY, getattr(args, "inventory_summary", False)),
        (RunMode.PUSH_TO_NOTION, getattr(args, "push_to_notion", None) is not None),
        (RunMode.WATCH, getattr(args, "watch_data_views", None) is not None),
    )


def _infer_run_mode_enum(args: argparse.Namespace) -> RunMode:
    """Infer run mode using the same precedence as command dispatch in _main_impl."""
    for mode, is_active in _run_mode_checks(args):
        if is_active:
            return mode
    return RunMode.SDR


def _active_run_modes(args: argparse.Namespace) -> list[RunMode]:
    """Return all active primary run modes for defensive conflict validation."""
    return [mode for mode, is_active in _run_mode_checks(args) if is_active]


def _validate_mode_scoped_option(
    *,
    option_name: str,
    inferred_mode: RunMode,
    required_mode: RunMode,
    is_configured: bool,
    mode_error: str | None = None,
    value_errors: Iterable[str | None] = (),
) -> None:
    """Fail closed when an explicitly configured option is used outside its command mode."""
    if not is_configured:
        return

    # Check mode scope first — more actionable for wrong-mode usage
    if inferred_mode != required_mode:
        required_label = f"--{required_mode.value.replace('_', '-')}"
        _exit_error(mode_error or f"{option_name} is only valid with {required_label}")

    for error in value_errors:
        if error:
            _exit_error(error)


def _org_report_snapshot_retention_flags_specified(argv: list[str] | None = None) -> tuple[bool, bool]:
    """Return whether org-report snapshot retention flags were explicitly provided."""
    return (
        _cli_option_specified("--org-report-keep-last", argv=argv),
        _cli_option_specified("--org-report-keep-since", argv=argv),
    )


def _validate_org_report_mode_scoped_cli_args(
    args: argparse.Namespace,
    *,
    inferred_mode: RunMode,
) -> None:
    """Validate org-report-only CLI flags on the current parsed argv."""
    for option_spec in org_report_mode_scoped_option_specs():
        _validate_mode_scoped_option(
            option_name=option_spec.option_name,
            inferred_mode=inferred_mode,
            required_mode=RunMode.ORG_REPORT,
            is_configured=option_spec.is_configured(args, option_specified=_cli_option_specified),
            mode_error=option_spec.mode_error,
            value_errors=option_spec.resolve_value_errors(args),
        )


def _validate_org_report_snapshot_cli_args(
    args: argparse.Namespace,
    *,
    active_modes: Collection[RunMode],
) -> None:
    """Fail closed for mixed or unsupported org-report snapshot maintenance invocations."""
    snapshot_actions = (
        ("--list-org-report-snapshots", bool(getattr(args, "list_org_report_snapshots", False))),
        ("--inspect-org-report-snapshot", bool(getattr(args, "inspect_org_report_snapshot", None))),
        ("--prune-org-report-snapshots", bool(getattr(args, "prune_org_report_snapshots", False))),
    )
    active_actions = [label for label, is_active in snapshot_actions if is_active]
    if not active_actions:
        return

    if len(active_actions) > 1:
        _exit_error(
            "Use only one of --list-org-report-snapshots, --inspect-org-report-snapshot, or --prune-org-report-snapshots",
        )

    conflicting_modes = sorted(
        {mode for mode in active_modes if mode != RunMode.ORG_REPORT_SNAPSHOTS}, key=lambda m: m.value
    )
    if conflicting_modes:
        if conflicting_modes == [RunMode.ORG_REPORT]:
            _exit_error("Org-report snapshot maintenance commands cannot be combined with --org-report")
        conflict_labels = ", ".join(mode.value for mode in conflicting_modes)
        _exit_error(
            "Org-report snapshot maintenance commands cannot be combined with other command modes "
            f"({active_actions[0]} with {conflict_labels})",
        )

    if getattr(args, "data_views", []):
        _exit_error("Org-report snapshot maintenance commands do not accept positional data view arguments")

    if getattr(args, "inspect_org_report_snapshot", None) and getattr(args, "org_report_snapshot_org", None):
        _exit_error(
            "--org-report-snapshot-org can only be used with --list-org-report-snapshots or --prune-org-report-snapshots",
        )

    keep_last_specified, keep_since_specified = _org_report_snapshot_retention_flags_specified()
    effective_keep_last = getattr(args, "org_report_keep_last", 0)
    if keep_last_specified and effective_keep_last < 0:
        _exit_error("--org-report-keep-last cannot be negative")

    if not getattr(args, "prune_org_report_snapshots", False) and (keep_last_specified or keep_since_specified):
        _exit_error(
            "--org-report-keep-last and --org-report-keep-since are only supported with --prune-org-report-snapshots",
        )


def _validate_explain_exit_code_cli_args(
    args: argparse.Namespace,
    *,
    active_modes: Collection[RunMode],
) -> None:
    """Fail closed for invalid --explain-exit-code combinations."""
    if getattr(args, "explain_exit_code", None) is None:
        return

    if getattr(args, "data_views", []):
        _exit_error("--explain-exit-code does not accept positional data view arguments")

    conflicting_modes = sorted(
        {mode for mode in active_modes if mode != RunMode.EXPLAIN_EXIT_CODE},
        key=lambda m: m.value,
    )
    if conflicting_modes:
        conflict_labels = ", ".join(mode.value for mode in conflicting_modes)
        _exit_error(
            f"--explain-exit-code cannot be combined with other command modes ({conflict_labels})",
        )


def _completion_shell_from_args(args: argparse.Namespace) -> str | None:
    """Return normalized completion shell from parsed args, if present."""
    raw_completion = getattr(args, "completion", None)
    if not isinstance(raw_completion, str):
        return None
    normalized = raw_completion.strip().lower()
    return normalized or None


def _handle_completion_prevalidation(
    completion_shell: str,
    run_state: dict[str, Any] | None = None,
) -> NoReturn:
    """Handle completion mode before unrelated global validation paths."""
    from cja_auto_sdr.__main__ import _handle_completion

    try:
        _handle_completion(completion_shell, sys.argv[0] if sys.argv else None)
    except SystemExit as exc:
        if run_state is not None:
            run_state["details"] = {"operation_success": _normalize_exit_code(exc.code) == 0}
        raise


def _handle_explain_exit_code_prevalidation(
    args: argparse.Namespace,
    run_state: dict[str, Any] | None = None,
) -> NoReturn:
    """Handle exit-code explanation before unrelated shared validation runs."""
    explain_code = getattr(args, "explain_exit_code", None)
    if explain_code is None:
        _exit_error("Internal error: explain-exit-code mode inferred without a code value")

    from cja_auto_sdr.core.exit_codes import explain_exit_code

    if run_state is not None:
        run_state["details"] = {"explained_code": explain_code}
    explain_exit_code(explain_code)
    sys.exit(0)


def _handle_exit_codes_prevalidation() -> NoReturn:
    """Handle exit-code reference output before unrelated shared validation runs."""
    from cja_auto_sdr.core.exit_codes import print_exit_codes

    print_exit_codes(banner_width=BANNER_WIDTH)
    sys.exit(0)


def _handle_sample_config_prevalidation(
    run_state: dict[str, Any] | None = None,
    args: argparse.Namespace | None = None,
) -> NoReturn:
    """Handle sample-config generation after standalone semantic validation."""
    _warn_output_ignored(
        getattr(args, "output", None),
        scope="with --sample-config",
        hint="the sample is written to config.sample.json",
    )
    success = generate_sample_config()
    if run_state is not None:
        run_state["details"] = {"operation_success": success}
    sys.exit(0 if success else 1)


def _standalone_prevalidation_policy(inferred_mode: RunMode) -> StandalonePrevalidationPolicy | None:
    """Return standalone semantic-validation policy for the inferred mode."""
    return standalone_prevalidation_policy(inferred_mode.value)


def _resolve_semantic_validation_args(
    args: argparse.Namespace,
    *,
    inferred_mode: RunMode,
) -> argparse.Namespace:
    """Return the effective args namespace for standalone prevalidation logic.

    Completion, explain-exit-code, and exit-codes intentionally ignore the
    full informational-mode tolerance set. Sample-config uses only the
    wrapper-carried execution subset so wrappers can pass shared execution
    flags without suppressing fail-closed validation for SDR-only policy
    options such as --allow-partial, --fail-on-quality, or --quality-report.

    This effective view is shared by standalone semantic validation and the
    initial run-summary metadata sync so structured telemetry reflects the same
    ignored-flag policy as the prevalidation path.
    """
    policy = _standalone_prevalidation_policy(inferred_mode)
    if policy is None or not policy.ignored_semantic_dests:
        return args

    sanitized_args = argparse.Namespace(**vars(args))
    for dest in sorted(policy.ignored_semantic_dests):
        current_value = getattr(sanitized_args, dest, None)
        setattr(sanitized_args, dest, False if isinstance(current_value, bool) else None)
    return sanitized_args


def _load_quality_policy_if_configured(
    args: argparse.Namespace,
    *,
    inferred_mode: RunMode,
    run_state: dict[str, Any] | None = None,
) -> None:
    """Load and apply quality-policy context for the current CLI mode."""
    quality_policy_path = getattr(args, "quality_policy", None)
    if not quality_policy_path:
        return

    if run_state is not None:
        run_state["quality_policy"] = {
            "path": str(Path(quality_policy_path).expanduser()),
            "applied": {},
        }

    try:
        quality_policy = load_quality_policy(quality_policy_path)
    except (OSError, json.JSONDecodeError, ValueError) as e:
        _exit_error(f"Failed to load --quality-policy '{quality_policy_path}': {e}")

    applied_quality_policy: dict[str, Any] = {}
    if inferred_mode == RunMode.SDR:
        applied_quality_policy = apply_quality_policy_defaults(args, quality_policy)
        _sync_run_summary_cli_metadata(run_state, args, inferred_mode=inferred_mode)

    if run_state is not None and isinstance(run_state.get("quality_policy"), dict):
        run_state["quality_policy"]["applied"] = applied_quality_policy


def _run_standalone_prevalidation_guardrails(
    args: argparse.Namespace,
    *,
    inferred_mode: RunMode,
) -> None:
    """Run late-bound checks that must still fail closed before standalone exits."""
    policy = _standalone_prevalidation_policy(inferred_mode)
    if policy is None:
        return

    if policy.validate_org_report_mode_scoped_options:
        _validate_org_report_mode_scoped_cli_args(args, inferred_mode=inferred_mode)


_PREVALIDATION_DISPATCH_MODES = frozenset(
    {RunMode.COMPLETION, RunMode.EXPLAIN_EXIT_CODE, RunMode.EXIT_CODES, RunMode.SAMPLE_CONFIG}
)
"""Modes that ``_dispatch_prevalidation_mode`` runs itself."""


def _command_uses(args: argparse.Namespace, inferred_mode: RunMode, dest: str) -> bool:
    """Return True when the command of this run uses the option *dest*."""
    from cja_auto_sdr.cli.option_scope import OPTION_COMMANDS, active_command

    return active_command(args, inferred_mode.value) in OPTION_COMMANDS[dest]


def _warn_ineffective_options(args: argparse.Namespace, inferred_mode: RunMode) -> None:
    """Name every option on the command line that this command does not use.

    This is the last step before a command runs. ``cli/option_scope.py`` holds the table.
    """
    from cja_auto_sdr.cli.option_scope import active_command, describe_ineffective_options

    given = getattr(args, "options_given", None)
    if not isinstance(given, frozenset):
        return
    policy = _standalone_prevalidation_policy(inferred_mode)
    tolerated: frozenset[str] = frozenset()
    if policy is not None:
        # Wrappers may add these to every call, see cli/standalone_policy.py.
        informational = inferred_mode in _PREVALIDATION_DISPATCH_MODES - {RunMode.SAMPLE_CONFIG}
        tolerated = policy.tolerated_fast_path_dests() if informational else policy.ignored_semantic_dests
    for sentence in describe_ineffective_options(
        args,
        given=given,
        command=active_command(args, inferred_mode.value),
        flags=_option_flags(),
        tolerated=tolerated,
    ):
        _print_setting_warning(args, sentence, warning_type="ineffective_option")


def _print_setting_warning(args: argparse.Namespace, sentence: str, *, warning_type: str) -> None:
    """Print a warning about an option or a variable on stderr, as JSON in the machine-readable modes."""
    if _stderr_errors_as_json(args):
        print(dumps_json({"warning": sentence, "warning_type": warning_type}), file=sys.stderr)
    else:
        print(ConsoleColors.warning(f"Warning: {sentence}."), file=sys.stderr)


_RETRY_VARIABLES: tuple[tuple[str, str, str, type[int] | type[float]], ...] = (
    ("--max-retries", "max_retries", "MAX_RETRIES", int),
    ("--retry-base-delay", "retry_base_delay", "RETRY_BASE_DELAY", float),
    ("--retry-max-delay", "retry_max_delay", "RETRY_MAX_DELAY", float),
)
"""Option, its dest, the variable that sets its default, and the type of the number."""


def _warn_invalid_retry_variables(args: argparse.Namespace) -> None:
    """Name each retry variable that is not a number. The parser uses the normal default instead of it."""
    for option, _dest, variable, cast in _RETRY_VARIABLES:
        value = os.environ.get(variable, "")
        if (
            value.strip()
            and not _cli_option_specified(option)
            and math.isnan(_safe_env_number(variable, math.nan, cast))
        ):
            _print_setting_warning(
                args,
                f"The environment variable {variable}={value} is not a valid number, so the default is used",
                warning_type="invalid_environment_variable",
            )


def _dispatch_prevalidation_mode(
    args: argparse.Namespace,
    inferred_mode: RunMode,
    run_state: dict[str, Any] | None = None,
) -> None:
    """Dispatch standalone early-exit modes after semantic validation passes."""
    if _standalone_prevalidation_policy(inferred_mode) is None:
        return

    if inferred_mode in _PREVALIDATION_DISPATCH_MODES:
        _warn_ineffective_options(args, inferred_mode)

    if inferred_mode == RunMode.COMPLETION:
        completion_shell = _completion_shell_from_args(args)
        if completion_shell is None:
            _exit_error("Internal error: completion mode inferred without a completion shell value")
        _handle_completion_prevalidation(completion_shell, run_state=run_state)

    elif inferred_mode == RunMode.EXPLAIN_EXIT_CODE:
        _handle_explain_exit_code_prevalidation(args, run_state=run_state)

    elif inferred_mode == RunMode.EXIT_CODES:
        _handle_exit_codes_prevalidation()

    elif inferred_mode == RunMode.SAMPLE_CONFIG:
        _handle_sample_config_prevalidation(run_state=run_state, args=args)


# Flags that --push-to-notion must reject explicitly. _run_mode_checks
# dispatches by precedence (snapshot maintenance, org-report, diff, etc.
# all fire before PUSH_TO_NOTION), so without these rejections a typo like
# `--push-to-notion file.json --list-snapshots` would silently run the
# other mode and ignore the publish request. Table-driven so adding a new
# mode flag forces an explicit decision here.
#
# Each entry: (args dest, user-facing label, optional override message).
# A flag is "present" when getattr(args, dest, None) is truthy.
_PUSH_TO_NOTION_INCOMPATIBLE_FLAGS: tuple[tuple[str, str, str | None], ...] = (
    ("org_report", "--org-report", None),
    ("diff", "--diff", None),
    ("snapshot", "--snapshot", None),
    ("diff_snapshot", "--diff-snapshot", None),
    ("compare_snapshots", "--compare-snapshots", None),
    ("list_snapshots", "--list-snapshots", None),
    ("prune_snapshots", "--prune-snapshots", None),
    ("list_org_report_snapshots", "--list-org-report-snapshots", None),
    ("inspect_org_report_snapshot", "--inspect-org-report-snapshot", None),
    ("prune_org_report_snapshots", "--prune-org-report-snapshots", None),
    ("batch", "--batch", None),
    ("watch_data_views", "--watch", None),
    ("inventory_summary", "--inventory-summary", None),
    ("dry_run", "--dry-run", None),
    ("profile_list", "--profile-list", None),
    ("profile_add", "--profile-add", None),
    ("profile_import", "--profile-import", None),
    ("profile_show", "--profile-show", None),
    ("profile_test", "--profile-test", None),
    ("sample_config", "--sample-config", None),
    ("show_config", "--show-config", None),
    ("config_status", "--config-status", None),
    ("config_json", "--config-json", None),
    ("validate_config", "--validate-config", None),
    ("git_init", "--git-init", None),
    ("list_dataviews", "--list-dataviews", None),
    ("list_connections", "--list-connections", None),
    ("list_datasets", "--list-datasets", None),
    ("list_metrics", "--list-metrics", None),
    ("list_dimensions", "--list-dimensions", None),
    ("list_segments", "--list-segments", None),
    ("list_calculated_metrics", "--list-calculated-metrics", None),
    ("describe_dataview", "--describe-dataview", None),
    ("stats", "--stats", None),
    ("notion_print_database_schema", "--notion-print-database-schema", None),
    (
        "data_views",
        "positional data view arguments",
        (
            "--push-to-notion is incompatible with positional data view arguments "
            "(it publishes a saved JSON artifact, not a fresh generation)"
        ),
    ),
)


def _validate_semantic_flag_relationships(
    args: argparse.Namespace,
    *,
    inferred_mode: RunMode,
) -> None:
    """Validate semantic flag relationships on the current effective args.

    This validator is intentionally pure and idempotent so it can run on
    parsed execution args and again after quality policy defaults mutate SDR
    execution args.
    """
    non_sdr_mode = inferred_mode != RunMode.SDR
    if getattr(args, "allow_partial", False) and non_sdr_mode:
        _exit_error("--allow-partial is only supported in SDR generation mode")
    if getattr(args, "fail_on_quality", None) and non_sdr_mode:
        _exit_error("--fail-on-quality is only supported in SDR generation mode")
    if (
        getattr(args, "auto_prune", False)
        and not getattr(args, "auto_snapshot", False)
        and not getattr(args, "prune_snapshots", False)
    ):
        _exit_error("--auto-prune requires --auto-snapshot or --prune-snapshots")
    if (
        getattr(args, "dry_run", False)
        and inferred_mode in (RunMode.DIFF, RunMode.DIFF_SNAPSHOT)
        and getattr(args, "auto_snapshot", False)
        and (getattr(args, "auto_prune", False) or getattr(args, "keep_last", 0) or getattr(args, "keep_since", None))
    ):
        _exit_error(
            "--dry-run cannot be combined with a diff that deletes old snapshots "
            "(--auto-snapshot with --auto-prune, --keep-last or --keep-since). "
            "Use --prune-snapshots --dry-run to list the files that would be deleted"
        )
    if getattr(args, "fail_on_quality", None) and args.skip_validation:
        _exit_error("--fail-on-quality cannot be used with --skip-validation")
    if (
        getattr(args, "fail_on_quality", None)
        and getattr(args, "inventory_only", False)
        # --quality-report runs the validation itself.
        and not getattr(args, "quality_report", None)
    ):
        _exit_error("--fail-on-quality cannot be used with --inventory-only, because no validation runs")
    if getattr(args, "quality_report", None) and args.skip_validation:
        _exit_error("--quality-report cannot be used with --skip-validation")
    if getattr(args, "quality_report", None) and non_sdr_mode:
        _exit_error("--quality-report is only supported in SDR generation mode")
    if (
        _normalize_output_format(getattr(args, "format", None)) == "notion"
        and non_sdr_mode
        and inferred_mode not in (RunMode.PUSH_TO_NOTION, RunMode.ORG_REPORT)
        # Watch mode is also non-SDR, but it has a more specific rejection below;
        # let it fall through so the user sees the watch-specific message.
        and getattr(args, "watch_data_views", None) is None
    ):
        _exit_error(
            "--format notion is only supported in SDR generation or org-report mode "
            "(use --push-to-notion <json_file> to publish a saved artifact instead)",
        )
    if (
        _normalize_output_format(getattr(args, "format", None)) == "ossie"
        and non_sdr_mode
        # Watch mode rejects every --format with its own message below.
        and getattr(args, "watch_data_views", None) is None
    ):
        _exit_error("--format ossie is only supported in SDR generation mode")
    if _normalize_output_format(getattr(args, "format", None)) == "notion":
        try:
            _workers = int(getattr(args, "workers", 1) or 1)
        except (TypeError, ValueError):
            _workers = 1
        if _workers > 1:
            _exit_error(
                "--workers > 1 is not supported with --format notion"
                " — concurrent writes to .notion_pages.json would race",
            )
    # --notion-create-database is a no-op when a database ID is already configured
    # (ensure_database validates the existing DB rather than creating one), so only
    # the create-without-an-ID case would make a separate database per data view.
    _notion_database_configured = bool(
        getattr(args, "notion_database_id", None) or _notion_setting("NOTION_DATABASE_ID"),
    )
    if (
        _normalize_output_format(getattr(args, "format", None)) == "notion"
        and getattr(args, "notion_create_database", False)
        and not _notion_database_configured
        # Batch is explicit (--batch) OR implicit (more than one data view); both
        # would create a separate database per data view.
        and (getattr(args, "batch", False) or len(getattr(args, "data_views", None) or []) > 1)
    ):
        _exit_error(
            "--notion-create-database cannot be combined with batch processing (--batch or "
            "multiple data views) — each data view would create a separate database. "
            "Bootstrap the registry once (run a single data view with --notion-create-database), "
            "then pass --notion-database-id <id> for the batch.",
        )
    if getattr(args, "notion_repair_database", False):
        if inferred_mode != RunMode.NOTION_REPAIR_DATABASE:
            _exit_error(
                "--notion-repair-database is a standalone maintenance command and cannot be "
                "combined with other commands",
            )
        for dest, label in (
            ("data_views", "positional data view arguments"),
            ("push_to_notion", "--push-to-notion"),
            ("org_report", "--org-report"),
            ("diff", "--diff"),
            ("batch", "--batch"),
            ("watch_data_views", "--watch"),
            ("inventory_summary", "--inventory-summary"),
            ("notion_prune_orphans", "--notion-prune-orphans"),
            ("notion_create_database", "--notion-create-database"),
        ):
            if getattr(args, dest, None):
                _exit_error(f"--notion-repair-database cannot be combined with {label}")
    if getattr(args, "notion_prune_orphans", False):
        # Modes that outrank NOTION_PRUNE_ORPHANS in _run_mode_checks (discovery,
        # snapshot maintenance, org-report, diff, config, stats, ...) would win the
        # dispatch and silently drop the prune request. Fail closed: if any other
        # mode was inferred, reject. --dry-run is a prune sub-flag and keeps prune
        # as the inferred mode, so it is not affected.
        if inferred_mode != RunMode.NOTION_PRUNE_ORPHANS:
            _exit_error(
                "--notion-prune-orphans is a standalone maintenance command and cannot be combined with other commands",
            )
        # Lower-precedence flags do not change the inferred mode but are still incompatible.
        for dest, label in (
            ("data_views", "positional data view arguments"),
            ("push_to_notion", "--push-to-notion"),
            ("org_report", "--org-report"),
            ("diff", "--diff"),
            ("batch", "--batch"),
            ("watch_data_views", "--watch"),
            ("inventory_summary", "--inventory-summary"),
        ):
            if getattr(args, dest, None):
                _exit_error(f"--notion-prune-orphans cannot be combined with {label}")
    # Reject --push-to-notion alongside flags that would otherwise win the
    # mode dispatch and silently drop the publish request. Table at module
    # scope: _PUSH_TO_NOTION_INCOMPATIBLE_FLAGS.
    if getattr(args, "push_to_notion", None) is not None:
        for dest, label, override in _PUSH_TO_NOTION_INCOMPATIBLE_FLAGS:
            if getattr(args, dest, None):
                _exit_error(override or f"--push-to-notion is incompatible with {label}")
    if getattr(args, "allow_partial", False) and getattr(args, "quality_report", None):
        _exit_error("--allow-partial cannot be used with --quality-report")
    if getattr(args, "allow_partial", False) and getattr(args, "fail_on_quality", None):
        _exit_error("--allow-partial cannot be used with --fail-on-quality")
    if getattr(args, "list_snapshots", False) and getattr(args, "prune_snapshots", False):
        _exit_error("Use either --list-snapshots or --prune-snapshots, not both")
    if getattr(args, "profile_overwrite", False) and not getattr(args, "profile_import", None):
        _exit_error("--profile-overwrite requires --profile-import")
    if getattr(args, "org_report", False) and isinstance(getattr(args, "org_limit", None), int) and args.org_limit < 1:
        _exit_error("--limit must be at least 1 with --org-report")
    if getattr(args, "agent_mode", False) and getattr(args, "interactive", False):
        _exit_error("--agent-mode cannot be used with --interactive")
    # Watch mode rejections.
    watch_active = getattr(args, "watch_data_views", None) is not None
    if getattr(args, "watch_interval", None) is not None and not watch_active:
        _exit_error("--interval requires --watch")
    if getattr(args, "watch_threshold", 1) != 1 and not watch_active:
        _exit_error("--watch-threshold requires --watch")
    if watch_active and getattr(args, "watch_interval", None) is None:
        _exit_error("--watch requires --interval")
    if watch_active:
        if _normalize_output_format(getattr(args, "format", None)) == "notion":
            _exit_error("--watch is not supported with --format notion")
        if (
            getattr(args, "agent_mode", False)
            and not _cli_option_specified("--format")
            and not _cli_option_specified("--output")
        ):
            # The agent-mode preset fills in format/output; blame the flag the user typed.
            _exit_error("--watch is incompatible with --agent-mode")
        if getattr(args, "format", None) is not None:
            _exit_error("--watch is incompatible with --format")
        if getattr(args, "output", None) is not None:
            _exit_error("--watch is incompatible with --output")
        if getattr(args, "run_summary_json", None) in ("-", "stdout"):
            _exit_error("--watch is incompatible with --run-summary-json stdout")
        if getattr(args, "org_report", False):
            _exit_error("--watch is incompatible with --org-report")
        if getattr(args, "diff", False):
            _exit_error("--watch is incompatible with --diff")
        if getattr(args, "quality_policy", None) is not None:
            _exit_error("--watch is incompatible with --quality-policy")
        if getattr(args, "fail_on_quality", None) is not None:
            _exit_error("--watch is incompatible with --fail-on-quality")
        if getattr(args, "batch", False):
            _exit_error("--watch is incompatible with --batch")
        if getattr(args, "list_dataviews", False):
            _exit_error("--watch is incompatible with --list-dataviews")
        if getattr(args, "list_connections", False):
            _exit_error("--watch is incompatible with --list-connections")
        if getattr(args, "list_datasets", False):
            _exit_error("--watch is incompatible with --list-datasets")
        # Snapshot/inventory/diff family — each has its own dispatcher that would
        # otherwise run before watch dispatch and silently take precedence.
        if getattr(args, "snapshot", None) is not None:
            _exit_error("--watch is incompatible with --snapshot")
        if getattr(args, "list_snapshots", False):
            _exit_error("--watch is incompatible with --list-snapshots")
        if getattr(args, "prune_snapshots", False):
            _exit_error("--watch is incompatible with --prune-snapshots")
        if getattr(args, "diff_snapshot", None) is not None:
            _exit_error("--watch is incompatible with --diff-snapshot")
        if getattr(args, "compare_with_prev", False):
            _exit_error("--watch is incompatible with --compare-with-prev")
        if getattr(args, "compare_snapshots", None) is not None:
            _exit_error("--watch is incompatible with --compare-snapshots")
        if getattr(args, "diff_labels", None) is not None:
            _exit_error("--watch is incompatible with --diff-labels")
        if getattr(args, "inventory_summary", False):
            _exit_error("--watch is incompatible with --inventory-summary")
        if getattr(args, "include_all_inventory", False):
            _exit_error("--watch is incompatible with --include-all-inventory")
        if getattr(args, "git_init", False):
            _exit_error("--watch is incompatible with --git-init")
        if getattr(args, "git_commit", False):
            _exit_error("--watch is incompatible with --git-commit")
        if getattr(args, "profile_list", False):
            _exit_error("--watch is incompatible with --profile-list")
        if getattr(args, "profile_import", None) is not None:
            _exit_error("--watch is incompatible with --profile-import")
        if getattr(args, "profile_add", None) is not None:
            _exit_error("--watch is incompatible with --profile-add")
        if getattr(args, "profile_test", None) is not None:
            _exit_error("--watch is incompatible with --profile-test")
        if getattr(args, "profile_show", None) is not None:
            _exit_error("--watch is incompatible with --profile-show")
        if getattr(args, "git_push", False):
            _exit_error("--watch is incompatible with --git-push")
        if getattr(args, "stats", False):
            _exit_error("--watch is incompatible with --stats")
        if getattr(args, "describe_dataview", None) is not None:
            _exit_error("--watch is incompatible with --describe-dataview")
        if getattr(args, "list_metrics", None) is not None:
            _exit_error("--watch is incompatible with --list-metrics")
        if getattr(args, "list_dimensions", None) is not None:
            _exit_error("--watch is incompatible with --list-dimensions")
        if getattr(args, "list_segments", None) is not None:
            _exit_error("--watch is incompatible with --list-segments")
        if getattr(args, "list_calculated_metrics", None) is not None:
            _exit_error("--watch is incompatible with --list-calculated-metrics")
        if getattr(args, "trending_window", None) is not None:
            _exit_error("--watch is incompatible with --trending-window")
        # One-shot modes that would otherwise be silently replaced by a live polling loop.
        for dest, flag in (
            ("dry_run", "--dry-run"),
            ("show_config", "--show-config"),
            ("config_status", "--config-status"),
            ("config_json", "--config-json"),
            ("validate_config", "--validate-config"),
            ("interactive", "--interactive"),
        ):
            if getattr(args, dest, False):
                _exit_error(f"--watch is incompatible with {flag}")
        # Positional data view IDs are ignored once --watch is set — reject them
        # explicitly rather than silently watching the wrong set. Example footgun:
        # `cja_auto_sdr dv_old --watch dv_new --interval 1h` would otherwise watch
        # only dv_new while dv_old looks like it was requested.
        if getattr(args, "data_views", None):
            _exit_error(
                "--watch is incompatible with positional data view arguments. "
                "Pass all data views as --watch arguments instead."
            )
        # Data view ID shape — watch loops only over data view IDs (`dv_*`), not names
        # or other identifiers. Per-cycle name resolution would be wasteful, so reject
        # non-ID inputs upfront with the same is_data_view_id() check the rest of the
        # CLI uses.
        for dv_id in args.watch_data_views:
            if not is_data_view_id(dv_id):
                _exit_error(f"--watch values must be data view IDs (e.g. dv_abc123), not names. Got: {dv_id!r}")

        # Dedupe watch_data_views (Issue 4): repeated IDs would produce a
        # confusing baseline-then-empty-change pattern in cycle 1. Warn and
        # continue with the deduped list. This is the one place in
        # _validate_semantic_flag_relationships that MUTATES args rather than
        # only validating — intentional because the alternative (a separate
        # normalization pass in _main_impl) adds more surface area than it saves.
        counts = Counter(args.watch_data_views)
        duplicates = sorted(dv for dv, n in counts.items() if n > 1)
        if duplicates:
            print(
                ConsoleColors.warning(f"WARNING: --watch deduplicated repeat ID(s): {', '.join(duplicates)}"),
                file=sys.stderr,
            )
            # Preserve original ordering while deduping.
            seen: set[str] = set()
            deduped: list[str] = []
            for dv in args.watch_data_views:
                if dv not in seen:
                    seen.add(dv)
                    deduped.append(dv)
            args.watch_data_views = deduped
    _reject_second_command(args, inferred_mode=inferred_mode)


def _reject_second_command(args: argparse.Namespace, *, inferred_mode: RunMode) -> None:
    """Reject a command that must run alone together with any other command.

    The checks above have a better text for the usual pairs. This one covers every pair,
    so a new command cannot take the place of a publish or of a watch loop in silence.
    """
    from cja_auto_sdr.cli.option_scope import SINGLE_PURPOSE_COMMANDS, active_command, single_purpose_conflict

    given = getattr(args, "options_given", None)
    if not isinstance(given, frozenset):
        return
    conflict = single_purpose_conflict(given, active_command(args, inferred_mode.value))
    if conflict is not None:
        single, other = conflict
        flags = _option_flags()
        _exit_error(
            f"{flags[single]} cannot be combined with {flags[other]}: "
            f"{SINGLE_PURPOSE_COMMANDS[single]}, and only one command runs at a time"
        )


def _sync_run_summary_cli_metadata(
    run_state: dict[str, Any] | None,
    args: argparse.Namespace,
    *,
    inferred_mode: RunMode | None = None,
) -> None:
    """Synchronize run-summary metadata derived directly from parsed CLI args.

    Keep this centralized so early exits (validation/policy) still emit
    consistent telemetry values such as allow_partial.
    """
    if run_state is None:
        return

    if inferred_mode is not None:
        run_state["mode"] = inferred_mode.value
    run_state["profile"] = getattr(args, "profile", None)
    run_state["config_file"] = getattr(args, "config_file", None)
    run_state["output_format"] = getattr(args, "format", None)
    run_state["output_dir"] = getattr(args, "output_dir", ".")
    run_state["data_view_inputs"] = list(getattr(args, "data_views", []))
    run_state["run_summary_output"] = getattr(args, "run_summary_json", run_state.get("run_summary_output"))
    run_state["allow_partial"] = bool(getattr(args, "allow_partial", False))


def _normalize_partial_reason_values(partial_reasons: Iterable[str] | None) -> list[str]:
    """Return stable, de-duplicated partial reasons."""
    normalized: list[str] = []
    if partial_reasons is None:
        return normalized
    for raw_reason in partial_reasons:
        reason = str(raw_reason).strip()
        if reason and reason not in normalized:
            normalized.append(reason)
    return normalized


def _normalize_output_artifact_values(output_files: Iterable[str] | None) -> list[str]:
    """Return stable, de-duplicated emitted artifact paths."""
    normalized: list[str] = []
    if output_files is None:
        return normalized
    for raw_path in output_files:
        path = str(raw_path).strip()
        if path and path not in normalized:
            normalized.append(path)
    return normalized


def _normalize_output_artifact_state(
    output_file: str | None,
    output_files: Iterable[str] | None,
) -> tuple[str, list[str]]:
    """Normalize primary output file and emitted artifact list together."""
    normalized_output_files = _normalize_output_artifact_values(output_files)
    primary_output = str(output_file or "").strip()
    if primary_output:
        if primary_output in normalized_output_files:
            normalized_output_files = [
                primary_output,
                *[path for path in normalized_output_files if path != primary_output],
            ]
        else:
            normalized_output_files.insert(0, primary_output)
    elif normalized_output_files:
        primary_output = normalized_output_files[0]
    return primary_output, normalized_output_files


def _normalize_partial_state(
    partial_output: bool | None,
    partial_reasons: Iterable[str] | None,
) -> tuple[bool, list[str]]:
    """Normalize partial-run state once for all producers and serializers."""
    normalized_partial_reasons = _normalize_partial_reason_values(partial_reasons)
    normalized_partial_output = bool(partial_output) or bool(normalized_partial_reasons)
    return normalized_partial_output, normalized_partial_reasons


def _build_processing_result(
    *,
    data_view_id: str,
    data_view_name: str,
    success: bool,
    duration: float,
    partial_reasons: Iterable[str] | None = None,
    partial_output: bool | None = None,
    **kwargs: Any,
) -> ProcessingResult:
    """Construct ProcessingResult objects and defer partial-state normalization to ``ProcessingResult``."""
    return ProcessingResult(
        data_view_id=data_view_id,
        data_view_name=data_view_name,
        success=success,
        duration=duration,
        partial_output=bool(partial_output),
        partial_reasons=list(partial_reasons) if partial_reasons is not None else [],
        **kwargs,
    )


def _infer_run_mode(args: argparse.Namespace) -> str:
    """Compatibility wrapper that returns the run mode as a string value."""
    return _infer_run_mode_enum(args).value


def _fallback_failure_code_from_message(error_message: str) -> str:
    """Infer a stable failure code from legacy free-text messages."""
    normalized = error_message.lower()
    if "component fetch failed" in normalized:
        return FAILURE_CODE_COMPONENT_FETCH_FAILED
    if "data quality validation failed" in normalized:
        return FAILURE_CODE_DQ_VALIDATION_RUNTIME_FAILED
    if "data view validation failed" in normalized:
        return FAILURE_CODE_DATAVIEW_LOOKUP_INVALID
    if "no metrics or dimensions found" in normalized:
        return FAILURE_CODE_REQUIRED_COMPONENTS_EMPTY
    if "initialization failed" in normalized:
        return FAILURE_CODE_CJA_INIT_FAILED
    if "permission denied" in normalized:
        return FAILURE_CODE_OUTPUT_PERMISSION_DENIED
    return FAILURE_CODE_UNCLASSIFIED_FAILURE


def _normalize_failure_identity(result: ProcessingResult) -> tuple[str, str]:
    """Return stable failure code/reason for run-summary serialization."""
    if result.success:
        return "", ""

    code = result.failure_code.strip()
    reason = result.failure_reason.strip()
    if not code:
        code = _fallback_failure_code_from_message(result.error_message)
    if not reason:
        reason = code.lower()
    return code, reason


def _build_failure_rollups(serialized_results: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Aggregate failed-result counts by stable code and reason."""
    by_code: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    for result in serialized_results:
        if bool(result.get("success")):
            continue
        code = str(result.get("failure_code") or FAILURE_CODE_UNCLASSIFIED_FAILURE)
        reason = str(result.get("failure_reason") or code.lower())
        by_code[code] = by_code.get(code, 0) + 1
        by_reason[reason] = by_reason.get(reason, 0) + 1
    return {
        "by_code": dict(sorted(by_code.items())),
        "by_reason": dict(sorted(by_reason.items())),
    }


def _result_output_paths(result: object) -> list[str]:
    """Extract normalized emitted artifact paths from a result-like object."""
    if isinstance(result, dict):
        output_file = result.get("output_file")
        output_files = result.get("output_files")
    else:
        output_file = getattr(result, "output_file", "")
        output_files = getattr(result, "output_files", None)
    _primary_output, normalized_output_files = _normalize_output_artifact_state(output_file, output_files)
    return normalized_output_files


def _processing_result_to_summary(result: ProcessingResult) -> dict[str, Any]:
    """Serialize ProcessingResult into run summary shape."""
    failure_code, failure_reason = _normalize_failure_identity(result)
    return {
        "data_view_id": result.data_view_id,
        "data_view_name": result.data_view_name,
        "success": result.success,
        "duration_seconds": round(result.duration, 3),
        "metrics_count": result.metrics_count,
        "dimensions_count": result.dimensions_count,
        "dq_issues_count": result.dq_issues_count,
        "dq_severity_counts": result.dq_severity_counts,
        "output_file": result.output_file,
        "output_files": result.emitted_output_files,
        "error_message": result.error_message,
        "failure_code": failure_code,
        "failure_reason": failure_reason,
        "partial_output": result.partial_output,
        "partial_reasons": result.partial_reasons,
        "inventory_statuses": dict(result.inventory_statuses),
        "file_size_bytes": result.file_size_bytes,
        "segments_count": result.segments_count,
        "segments_high_complexity": result.segments_high_complexity,
        "calculated_metrics_count": result.calculated_metrics_count,
        "calculated_metrics_high_complexity": result.calculated_metrics_high_complexity,
        "derived_fields_count": result.derived_fields_count,
        "derived_fields_high_complexity": result.derived_fields_high_complexity,
    }


def _collect_environment_info() -> dict[str, Any]:
    """Collect runtime environment info for the run summary payload.

    Reuses :func:`core.logging._collect_dependency_versions` as the single
    source of truth for dependency names and version lookup, remapping the
    ``"?"`` fallback to ``"unknown"`` for the JSON contract.
    """
    vi = sys.version_info
    python_version = f"{vi.major}.{vi.minor}.{vi.micro}"

    deps = {pkg: (v if v != "?" else "unknown") for pkg, v in _collect_dependency_versions().items()}

    return {
        "python_version": python_version,
        "platform": sys.platform,
        "platform_version": platform.platform(),
        "dependencies": deps,
    }


def _merge_run_details(run_state: dict[str, Any] | None, /, **kwargs: Any) -> None:
    """Additively merge keys into ``run_state["details"]`` without overwriting existing entries.

    This is used to enrich the run summary ``details`` payload with new optional
    keys (e.g. ``execution_settings``, ``lock``) while preserving mode-specific
    fields that were already set (``operation_success``, ``thresholds_exceeded``,
    etc.).  Passing ``run_state=None`` is a safe no-op so callers don't need to
    guard against the optional ``run_state``.
    """
    if run_state is None:
        return
    details = run_state.setdefault("details", {})
    for key, value in kwargs.items():
        if key not in details:
            details[key] = value


def _normalize_optional_detail_text(value: object) -> str | None:
    """Normalize optional diagnostic text fields to non-empty strings."""
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _replace_runtime_detail_value(
    runtime_details: dict[str, Any],
    *,
    key: str,
    value: object,
) -> None:
    """Set or clear a runtime detail key so reused sinks cannot retain stale state."""
    if value is None:
        runtime_details.pop(key, None)
        return
    runtime_details[key] = value


_ORG_REPORT_LOCK_RUNTIME_DETAIL_KEYS = (
    "lock_acquired",
    "lock_contention",
    "lock_stale_threshold_seconds",
    "lock_backend",
    "lock_ownership_lost",
    "lock_holder_pid",
    "lock_holder_owner",
    "lock_started_at",
)


def _clear_org_report_lock_runtime_details(runtime_details: dict[str, Any] | None) -> None:
    """Remove prior lock telemetry so reused sinks reflect only the current run."""
    if runtime_details is None:
        return
    for key in _ORG_REPORT_LOCK_RUNTIME_DETAIL_KEYS:
        runtime_details.pop(key, None)


def _record_org_report_lock_runtime_details(
    runtime_details: dict[str, Any] | None,
    *,
    acquired: bool,
    contention: bool,
    stale_threshold_seconds: int,
    backend: str | None = None,
    ownership_lost: bool = False,
    holder_pid: int | None = None,
    holder_owner: str | None = None,
    started_at: str | None = None,
) -> None:
    """Populate the flat org-report lock runtime sink in one place."""
    if runtime_details is None:
        return

    normalized_stale_threshold_seconds = normalize_lock_stale_threshold_seconds(stale_threshold_seconds)
    runtime_details["lock_acquired"] = acquired
    runtime_details["lock_contention"] = contention
    runtime_details["lock_stale_threshold_seconds"] = normalized_stale_threshold_seconds

    backend_name = _normalize_optional_detail_text(backend)
    _replace_runtime_detail_value(runtime_details, key="lock_backend", value=backend_name)
    _replace_runtime_detail_value(
        runtime_details,
        key="lock_ownership_lost",
        value=True if ownership_lost else None,
    )
    _replace_runtime_detail_value(runtime_details, key="lock_holder_pid", value=holder_pid)

    holder_owner_text = _normalize_optional_detail_text(holder_owner)
    _replace_runtime_detail_value(runtime_details, key="lock_holder_owner", value=holder_owner_text)

    started_at_text = _normalize_optional_detail_text(started_at)
    _replace_runtime_detail_value(runtime_details, key="lock_started_at", value=started_at_text)


def _copy_org_report_lock_runtime_details_from_state(
    runtime_details: dict[str, Any] | None,
    *,
    lock_state: OrgReportLockRuntimeState | None,
    default_stale_threshold_seconds: int,
) -> bool:
    """Copy analyzer-owned lock state into the flat runtime-details sink."""
    if runtime_details is None or lock_state is None or not lock_state.observed:
        return False

    stale_threshold_seconds = lock_state.stale_threshold_seconds
    if not isinstance(stale_threshold_seconds, int):
        stale_threshold_seconds = default_stale_threshold_seconds

    _record_org_report_lock_runtime_details(
        runtime_details,
        acquired=lock_state.acquired,
        contention=lock_state.contention,
        stale_threshold_seconds=stale_threshold_seconds,
        backend=lock_state.backend,
        ownership_lost=lock_state.ownership_lost,
        holder_pid=lock_state.holder_pid,
        holder_owner=lock_state.holder_owner,
        started_at=lock_state.started_at,
    )
    return True


def _build_org_report_lock_run_summary_block(lock_details: Mapping[str, Any]) -> dict[str, Any]:
    """Reshape flat org-report lock runtime details into the public run-summary contract."""
    lock_block: dict[str, Any] = {}

    if "lock_acquired" in lock_details:
        lock_block["acquired"] = lock_details["lock_acquired"]
    if "lock_stale_threshold_seconds" in lock_details:
        lock_block["stale_threshold_seconds"] = normalize_lock_stale_threshold_seconds(
            lock_details["lock_stale_threshold_seconds"]
        )
    if "lock_contention" in lock_details:
        lock_block["contention_observed"] = lock_details["lock_contention"]
    if "lock_ownership_lost" in lock_details:
        lock_block["lost_during_run"] = lock_details["lock_ownership_lost"]
    elif "lock_acquired" in lock_details:
        lock_block["lost_during_run"] = False

    backend_name = _normalize_optional_detail_text(lock_details.get("lock_backend"))
    if backend_name is not None:
        lock_block["backend"] = backend_name

    if lock_details.get("lock_ownership_lost"):
        lock_block["loss_reason"] = "ownership_lost_during_execution"

    return lock_block


def _merge_org_report_run_summary_details(
    run_state: dict[str, Any] | None,
    *,
    success: bool,
    thresholds_exceeded: bool,
    fail_on_threshold: bool,
    lock_details: Mapping[str, Any],
    org_config: OrgReportConfig,
    advisory_rollup: dict[str, Any] | None = None,
) -> None:
    """Merge org-report run-summary details with one shared formatter."""
    if run_state is None:
        return

    run_state["details"] = {
        "operation_success": success,
        "thresholds_exceeded": thresholds_exceeded,
        "fail_on_threshold": fail_on_threshold,
    }

    lock_block = _build_org_report_lock_run_summary_block(lock_details)
    if lock_block:
        _merge_run_details(run_state, lock=lock_block)

    _merge_run_details(
        run_state,
        execution_settings={
            "org_lock_stale_threshold_seconds": normalize_lock_stale_threshold_seconds(
                org_config.lock_stale_threshold_seconds
            )
        },
    )

    if "governance_checks" in lock_details:
        _merge_run_details(run_state, governance_checks=lock_details["governance_checks"])

    if advisory_rollup is not None:
        _merge_run_details(run_state, advisories=advisory_rollup)


def _build_run_summary_payload(
    *,
    run_state: Mapping[str, Any],
    exit_code: int,
    summary_start: str,
    summary_start_perf: float,
) -> dict[str, Any]:
    """Build the machine-readable run summary payload."""
    serialized_results = [_processing_result_to_summary(r) for r in run_state.get("processed_results", [])]
    success_count = sum(1 for r in serialized_results if r.get("success"))
    failure_count = len(serialized_results) - success_count
    return {
        "summary_version": RUN_SUMMARY_SCHEMA_VERSION,
        "tool_version": __version__,
        "environment": _collect_environment_info(),
        "started_at": summary_start,
        "ended_at": datetime.now(UTC).isoformat(),
        "duration_seconds": round(time.perf_counter() - summary_start_perf, 3),
        "exit_code": exit_code,
        "status": _infer_run_status(exit_code, run_state),
        "mode": run_state.get("mode", "unknown"),
        "profile": run_state.get("profile"),
        "config_file": run_state.get("config_file"),
        "output_format": run_state.get("output_format"),
        "allow_partial": bool(run_state.get("allow_partial", False)),
        "command": {"argv": list(sys.argv), "cwd": str(Path.cwd())},
        "inputs": {
            "data_view_inputs": run_state.get("data_view_inputs", []),
            "resolved_data_views": run_state.get("resolved_data_views", []),
            "unresolved_data_view_inputs": list(run_state.get("unresolved_data_view_inputs", [])),
        },
        "results": serialized_results,
        "result_counts": {
            "total": len(serialized_results),
            "successful": success_count,
            "failed": failure_count,
            "quality_issues": int(run_state.get("quality_issues_count", 0) or 0),
        },
        "failure_rollups": _build_failure_rollups(serialized_results),
        "quality_gate_failed": bool(run_state.get("quality_gate_failed", False)),
        "quality_policy": run_state.get("quality_policy"),
        "details": run_state.get("details", {}),
    }


# ==================== DIFF COMPARISON ====================

from cja_auto_sdr.api.cache import SharedValidationCache, ValidationCache

# ==================== API WORKER TUNER (moved to api/tuning.py) ====================
from cja_auto_sdr.api.tuning import APIWorkerTuner

# ==================== LOGGING SETUP ====================
# ==================== LOGGING (moved to core/logging.py) ====================
from cja_auto_sdr.core.logging import (
    _CORE_DEPENDENCIES,
    JSONFormatter,
    _collect_dependency_versions,
    flush_logging_handlers,
    redact_text,
    setup_logging,
    with_log_context,
)

# ==================== PERFORMANCE TRACKING (moved to core/perf.py) ====================
from cja_auto_sdr.core.perf import PerformanceTracker
from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.diff.git import (
    generate_git_commit_message,
    git_commit_snapshot,
    git_get_user_info,
    git_init_snapshot_repo,
    git_repository_state,
    is_git_repository,
    save_git_friendly_snapshot,
)
from cja_auto_sdr.diff.models import (
    ChangeType,
    ComponentDiff,
    DataViewSnapshot,
    DiffResult,
    DiffSummary,
    InventoryItemDiff,
    MetadataDiff,
)
from cja_auto_sdr.diff.snapshot import SnapshotManager, parse_positive_retention_period, parse_retention_period
from cja_auto_sdr.output.markdown_escape import escape_markdown_table_cell

# write_run_summary_output, append_github_step_summary,
# build_diff_step_summary, build_org_step_summary -> output/run_summary.py
# (re-imported here for patch compatibility)
from cja_auto_sdr.output.run_summary import (
    append_github_step_summary,
    build_diff_step_summary,
    build_org_step_summary,
    render_quality_step_summary,
    write_run_summary_output,
)


def build_quality_step_summary(results: list[ProcessingResult]) -> str:
    """Build markdown summary table for quality issues.

    This wrapper intentionally resolves ``aggregate_quality_issues`` from
    ``generator.py`` so generator-level monkeypatches keep affecting both
    quality-summary call paths after the run-summary extraction.
    """
    return render_quality_step_summary(results, aggregate_quality_issues(results))


# ==================== PROFILE MANAGEMENT ====================


def get_cja_home() -> Path:
    return _profiles.get_cja_home()


def get_profiles_dir() -> Path:
    return _profiles.get_profiles_dir()


def get_profile_path(profile_name: str) -> Path:
    return _profiles.get_profile_path(profile_name)


def validate_profile_name(name: str) -> tuple[bool, str | None]:
    return _profiles.validate_profile_name(name)


def load_profile_config_json(profile_path: Path) -> dict[str, str] | None:
    return _profiles.load_profile_config_json(profile_path)


def load_profile_dotenv(profile_path: Path) -> dict[str, str] | None:
    return _profiles.load_profile_dotenv(profile_path)


def load_profile_credentials(profile_name: str, logger: AnyLogger) -> dict[str, str]:
    return _profiles.load_profile_credentials(profile_name, logger)


def resolve_active_profile(cli_profile: str | None = None) -> str | None:
    return _profiles.resolve_active_profile(cli_profile)


def _read_profile_org_id(profile_path: Path) -> str | None:
    return _profiles._read_profile_org_id(profile_path)


def list_profiles(output_format: str = "table") -> bool:
    return _profiles.list_profiles(output_format=output_format)


def add_profile_interactive(profile_name: str) -> bool:
    return _profiles.add_profile_interactive(profile_name)


def _normalize_import_credentials(raw_credentials: dict[str, Any]) -> dict[str, str]:
    return _profiles._normalize_import_credentials(raw_credentials)


def _parse_env_credentials_content(content: str) -> dict[str, str]:
    return _profiles._parse_env_credentials_content(content)


def load_profile_import_source(source_file: str | Path) -> dict[str, str]:
    return _profiles.load_profile_import_source(source_file)


def import_profile_non_interactive(profile_name: str, source_file: str | Path, overwrite: bool = False) -> bool:
    return _profiles.import_profile_non_interactive(profile_name, source_file, overwrite=overwrite)


def mask_sensitive_value(value: str, show_chars: int = 4) -> str:
    return _profiles.mask_sensitive_value(value, show_chars=show_chars)


def show_profile(profile_name: str) -> bool:
    return _profiles.show_profile(profile_name)


def test_profile(profile_name: str, output_format: str = "table") -> bool:  # noqa: PT028
    return _profiles.test_profile(profile_name, output_format=output_format)


# ==================== CONFIG VALIDATION (moved to core/config_validation.py) ====================
# ==================== CJA CLIENT (moved to api/client.py) ====================
from cja_auto_sdr.api.client import (
    _build_cjapy_config_kwargs,
    _config_from_env,
    _describe_unexpected_probe_payload,
    _normalize_dataview_listing_payload_or_raise,
    configure_cjapy,
    initialize_cja,
)
from cja_auto_sdr.api.dataview_listing import list_data_views
from cja_auto_sdr.core.config_validation import (
    ConfigValidator,
    validate_config_file,
    validate_credentials,
)

# ==================== CREDENTIAL LOADING (moved to core/credentials.py) ====================
from cja_auto_sdr.core.credentials import (
    CredentialLoader,
    CredentialResolver,
    DotenvCredentialLoader,
    EnvironmentCredentialLoader,
    JsonFileCredentialLoader,
    filter_credentials,
    load_credentials_from_env,
    normalize_credential_value,
    validate_env_credentials,
)

# ==================== DATA VIEW VALIDATION ====================


def validate_data_view(cja: cjapy.CJA, data_view_id: str, logger: AnyLogger) -> bool:
    """Validate that the data view exists and is accessible.

    Args:
        cja: Initialized CJA instance
        data_view_id: Data view ID to validate
        logger: Logger instance

    Returns:
        True if data view is valid and accessible, False otherwise
    """
    try:
        logger.info("=" * BANNER_WIDTH)
        logger.info("VALIDATING DATA VIEW")
        logger.info("=" * BANNER_WIDTH)
        logger.info(f"Data View ID: {data_view_id}")

        # Basic format validation
        if not data_view_id or not isinstance(data_view_id, str):
            logger.error("Invalid data view ID format")
            logger.error("Data view ID must be a non-empty string")
            return False

        if not data_view_id.startswith("dv_"):
            logger.warning(f"Data view ID '{data_view_id}' does not follow standard format (dv_...)")
            logger.warning("This may still be valid, but unusual")

        # Attempt to fetch data view info
        logger.info("Fetching data view information from API...")
        try:
            raw_dv_info = _fetch_dataview_lookup_payload(cja, data_view_id)
        except DiscoveryNotFoundError:
            raw_dv_info = None
        # cja-rule: allow CJA017 the error is logged and the validation fails
        except AttributeError as e:
            logger.error("API method 'getDataView' not available")
            logger.error("Possible causes:")
            logger.error("  1. Outdated cjapy version - try: pip install --upgrade cjapy")
            logger.error("  2. CJA connection not properly initialized")
            logger.error("  3. Authentication failed silently")
            logger.debug(f"AttributeError details: {error_text(e)}")
            return False
        except (APIError, ConfigurationError, OSError) as api_error:
            logger.error(f"API call failed: {api_error!s}")
            logger.error("Possible reasons:")
            logger.error("  1. Data view does not exist")
            logger.error("  2. You don't have permission to access this data view")
            logger.error("  3. Network connectivity issues")
            logger.error("  4. API authentication has expired")
            return False

        # Validate response
        dv_info, lookup_failure_reason, lookup_raw_type = _coerce_valid_dataview_lookup_payload(
            raw_dv_info,
            data_view_id=data_view_id,
        )
        if dv_info is None:
            logger.error("Data view lookup returned invalid payload (%s)", lookup_failure_reason)
            logger.debug(
                "Rejected data view lookup payload: data_view_id=%s raw_type=%s",
                data_view_id,
                lookup_raw_type,
            )

        if not dv_info:
            # Try to list available data views to provide context
            available_count = None
            try:
                available_dvs = list_data_views(cja)
                normalized_dvs = (
                    []
                    if available_dvs is None
                    else _normalize_dataview_listing_payload_or_raise(
                        available_dvs,
                        operation="getDataViews (lookup context)",
                    )
                )
                available_count = len(normalized_dvs)

                if available_count > 0:
                    logger.info(f"You have access to {available_count} data view(s):")
                    for i, dv in enumerate(normalized_dvs[:10]):  # Show first 10
                        dv_id = api_text(dv.get("id"), "unknown")
                        dv_name = _display_data_view_name(dv.get("name"))
                        logger.info(f"  {i + 1}. {dv_name} (ID: {dv_id})")
                    if available_count > 10:
                        logger.info(f"  ... and {available_count - 10} more")
                    logger.info("")
            except (APIError, AttributeError, KeyError, TypeError, ValueError) as list_error:
                logger.debug(f"Could not list available data views: {error_text(list_error)}")

            # Show enhanced error message
            error_msg = ErrorMessageHelper.get_data_view_error_message(data_view_id, available_count=available_count)
            logger.error("\n" + error_msg)
            return False

        # Extract and validate data view details
        try:
            if not isinstance(dv_info, dict):
                raise TypeError(f"Expected data view payload to be dict, got {type(dv_info).__name__}")

            dv_name = _display_data_view_name(dv_info.get("name"))
            dv_description = dv_info.get("description")
            if not isinstance(dv_description, str):
                dv_description = str(dv_description) if dv_description is not None else "No description"

            # cja-rule: allow CJA005 a null owner is reported as a malformed answer
            owner_info: object = dv_info.get("owner", {})
            if not isinstance(owner_info, dict):
                raise TypeError(f"Expected data view owner payload to be dict, got {type(owner_info).__name__}")
            dv_owner = owner_info.get("name") or "Unknown"

            has_components = "components" in dv_info
            components: object = dv_info.get("components", {})
            if not isinstance(components, dict):
                raise TypeError(f"Expected components payload to be dict, got {type(components).__name__}")
        except (AttributeError, KeyError, TypeError, ValueError) as payload_error:
            logger.error("Malformed data view payload returned by API")
            logger.debug(f"Payload validation error: {error_text(payload_error)}")
            return False

        logger.info("✓ Data view validated successfully!")
        logger.info(f"  Name: {dv_name}")
        logger.info(f"  ID: {data_view_id}")
        logger.info(f"  Owner: {dv_owner}")
        if dv_description and dv_description != "No description":
            logger.info(f"  Description: {cut_text(dv_description, 100)}")

        # Additional validation checks
        warnings = []

        if has_components and not components.get("dimensions") and not components.get("metrics"):
            warnings.append("Data view appears to have no components defined")

        if warnings:
            logger.warning("Data view validation warnings:")
            for warning in warnings:
                logger.warning(f"  - {warning}")

        return True

    except (KeyboardInterrupt, SystemExit):
        raise
    except RECOVERABLE_CONFIG_API_EXCEPTIONS as e:  # cjapy API/bootstrap calls
        logger.error("=" * BANNER_WIDTH)
        logger.error("DATA VIEW VALIDATION ERROR")
        logger.error("=" * BANNER_WIDTH)
        logger.error(f"Unexpected error during validation: {error_text(e)}")
        logger.exception("Full error details:")
        logger.error("")
        logger.error("Please verify:")
        logger.error("  1. The data view ID is correct")
        logger.error("  2. You have access to this data view")
        logger.error("  3. Your API credentials are valid")
        return False


# ==================== OPTIMIZED API DATA FETCHING (moved to api/fetch.py) ====================
from cja_auto_sdr.api.fetch import EndpointFetchStatus, ParallelAPIFetcher

# ==================== DATA QUALITY VALIDATION (moved to api/quality.py) ====================
from cja_auto_sdr.api.quality import DataQualityChecker

# The following functions were moved to cja_auto_sdr.output.sdr:
# - ExcelFormatCache (class)
# - apply_excel_formatting
# - write_excel_output
# - write_csv_output
# - write_json_output
# - write_html_output
# - write_markdown_output
# ==================== DIFF COMPARISON OUTPUT WRITERS ====================
# The following functions were moved to cja_auto_sdr.output.diff:
# - ANSIColors (class) -> output.diff.common
# - write_diff_console_output -> output.diff.console
# - _get_change_symbol, _get_colored_symbol -> output.diff.common
# - _format_diff_value, _get_change_detail -> output.diff.common
# - _get_inventory_change_detail -> output.diff.common
# - _format_side_by_side -> output.diff.console
# - write_diff_grouped_by_field_output -> output.diff.grouped
# - write_diff_pr_comment_output -> output.diff.pr_comment
# - detect_breaking_changes -> output.diff.common
# - write_diff_markdown_output -> output.diff.markdown
# - _format_markdown_side_by_side -> output.diff.markdown
from cja_auto_sdr.output.diff import (
    ANSIColors,
    _format_diff_value,
    _format_markdown_side_by_side,
    _format_side_by_side,
    _get_change_detail,
    _get_change_symbol,
    _get_colored_symbol,
    _get_inventory_change_detail,
    detect_breaking_changes,
    write_diff_console_output,
    write_diff_csv_output,
    write_diff_excel_output,
    write_diff_grouped_by_field_output,
    write_diff_html_output,
    write_diff_json_output,
    write_diff_markdown_output,
    write_diff_output,
    write_diff_pr_comment_output,
)
from cja_auto_sdr.output.excel_staging import staged_excel_writer

# ==================== INVENTORY SUMMARY MODE ====================
# display_inventory_summary -> output.inventory.summary
# (imported here so existing patches on cja_auto_sdr.generator.display_inventory_summary keep working)
from cja_auto_sdr.output.inventory import display_inventory_summary

# ==================== SDR OUTPUT WRITERS (moved to output/sdr/__init__.py) ====================
from cja_auto_sdr.output.sdr import (
    ExcelFormatCache,
    apply_excel_formatting,
    build_json_payload,
    build_typed_json_payload,
    empty_section_placeholder,
    serialize_typed_json,
    write_csv_output,
    write_excel_output,
    write_html_output,
    write_json_output,
    write_markdown_output,
    write_typed_json_output,
)
from cja_auto_sdr.output.sdr.coverage import coverage_section_labels

# ==================== DIFF FILE WRITERS (moved to output/diff/) ====================
# - write_diff_json_output -> output.diff.json
# - write_diff_html_output -> output.diff.html
# - write_diff_excel_output -> output.diff.excel
# - write_diff_csv_output -> output.diff.csv
# - write_diff_output -> output.diff.__init__
# (imported above from cja_auto_sdr.output.diff)


def process_inventory_summary(
    data_view_id: str,
    config_file: str = "config.json",
    output_dir: str | Path = ".",
    log_level: str = "INFO",
    log_format: str = "text",
    output_format: str = "console",
    quiet: bool = False,
    profile: str | None = None,
    include_derived: bool = False,
    include_calculated: bool = False,
    include_segments: bool = False,
    inventory_order: list[str] | None = None,
    output_file: str | None = None,
    log_to_stderr: bool = False,
    used_file_names: set[str] | None = None,
) -> dict[str, Any]:
    """
    Process inventory summary mode - fetch inventory data and display statistics.

    Args:
        data_view_id: The data view ID to process
        config_file: Path to CJA config file
        output_dir: Directory for JSON output
        log_level: Logging level
        log_format: Log output format - "text" (default) or "json"
        output_format: Output format - "console" or "json"
        quiet: Suppress console output
        profile: Config profile name
        include_derived: Include derived fields inventory
        include_calculated: Include calculated metrics inventory
        include_segments: Include segments inventory
        inventory_order: Order of inventory types as specified in CLI
        output_file: Exact JSON output path, or "-"/"stdout" to print the JSON
        log_to_stderr: Send log records to stderr (set under --agent-mode)
        used_file_names: Record of the files that this run has written, see display_inventory_summary()

    Returns:
        Dictionary with summary statistics
    """
    # Keep stdout clean when the JSON summary streams there.
    base_logger = setup_logging(
        data_view_id,
        batch_mode=False,
        log_level=log_level,
        log_format=log_format,
        stream=sys.stderr if (log_to_stderr or output_file in ("-", "stdout")) else None,
    )
    logger = with_log_context(base_logger, run_mode="inventory_summary", data_view_id=data_view_id)

    # Initialize CJA
    cja = initialize_cja(config_file, logger, profile=profile, verify_connection=False)
    if cja is None:
        report_error("Failed to initialize CJA connection", error_type="connectivity_error")
        return {"error": "CJA initialization failed"}

    # Get data view info - classify the response shape before consuming.
    try:
        # cja-rule: allow CJA001 cjapy repeats 429 and 5xx, and the code below reads the error answer
        raw_lookup = cja.getDataView(data_view_id)
    except RECOVERABLE_CONFIG_API_EXCEPTIONS as e:
        report_error(f"Failed to fetch data view: {error_text(e)}", error_type="connectivity_error", cause=e)
        _print_api_hint(e, context="data_view_lookup", enabled=not errors_as_json())
        return {"error": redact_text(error_text(e))}
    except Exception as e:  # Residual non-API failures (e.g. cjapy internals)
        if isinstance(e, SystemError):
            raise
        report_error(
            f"Failed to fetch data view (unexpected): {error_text(e)}", error_type="connectivity_error", cause=e
        )
        _print_api_hint(e, context="data_view_lookup", enabled=not errors_as_json())
        logger.debug("Unexpected error fetching data view", exc_info=True)
        return {"error": redact_text(error_text(e))}

    lookup_assessment = _assess_dataview_lookup_payload(raw_lookup, expected_data_view_id=data_view_id)
    tolerated_legacy_lookup = (
        isinstance(raw_lookup, dict)
        and lookup_assessment.kind is _PayloadKind.ERROR
        and lookup_assessment.reason in _TOLERATED_LEGACY_LOOKUP_REASONS
    )
    # Preserves pre-v3.5.14 tolerance of non-dict getDataView returns from legacy cjapy paths.
    tolerated_legacy_non_mapping = raw_lookup is not None and not isinstance(raw_lookup, dict)
    if not lookup_assessment.is_valid and not tolerated_legacy_lookup and not tolerated_legacy_non_mapping:
        detail = ""
        if isinstance(raw_lookup, dict):
            detail = redact_text(
                str(raw_lookup.get("message") or raw_lookup.get("error") or raw_lookup.get("statusCode") or "")
            )
        error_message = (
            f"Data view lookup returned {lookup_assessment.kind.value} payload "
            f"({lookup_assessment.reason}): {detail}".rstrip(": ")
        )
        lookup_error = RuntimeError(error_message)
        report_error(error_message, error_type="data_view_lookup_error", cause=lookup_error)
        _print_api_hint(lookup_error, context="data_view_lookup", enabled=not errors_as_json())
        return {"error": error_message}

    lookup_data = lookup_assessment.payload or (raw_lookup if isinstance(raw_lookup, dict) else {})
    dv_name = _display_data_view_name(lookup_data.get("name", data_view_id))

    if not quiet:
        print(ConsoleColors.info(f"Fetching inventory data for: {dv_name}"))

    derived_inventory = None
    calculated_inventory = None
    segments_inventory = None

    # Fetch derived fields inventory
    if include_derived:

        def _build_derived_inventory_summary() -> DerivedFieldInventory:
            from concurrent.futures import wait

            from cja_auto_sdr.api.fetch import start_background_call
            from cja_auto_sdr.inventory.derived_fields import DerivedFieldInventoryBuilder

            # Dimensions are prefetched on a daemon thread while metrics load. On an ordinary failure we join
            # it so no thread outlives this call; on Ctrl+C we re-raise at once so the interrupt is not delayed.
            dimensions_future = start_background_call(
                _fetch_validated_component_payload, cja, "dimensions", data_view_id, inclType=True, full=True
            )
            try:
                raw_metrics = _fetch_validated_component_payload(cja, "metrics", data_view_id, inclType=True, full=True)
                metrics_outcome = _classify_component_payload(raw_metrics)
                if metrics_outcome.status == "failed":
                    raise RuntimeError(
                        f"metrics fetch returned error payload "
                        f"({metrics_outcome.reason}): {metrics_outcome.error_message}"
                    )
            except Exception:
                wait([dimensions_future])
                raise

            raw_dimensions = dimensions_future.result()
            dimensions_outcome = _classify_component_payload(raw_dimensions)
            if dimensions_outcome.status == "failed":
                raise RuntimeError(
                    f"dimensions fetch returned error payload "
                    f"({dimensions_outcome.reason}): {dimensions_outcome.error_message}"
                )

            builder = DerivedFieldInventoryBuilder(logger=logger)
            derived = builder.build(metrics_outcome.frame, dimensions_outcome.frame, data_view_id, dv_name)
            if not quiet:
                print(ConsoleColors.dim(f"  Derived fields: {derived.total_derived_fields}"))
            return derived

        derived_inventory = _run_optional_inventory_step(
            logger=logger,
            inventory_label="derived fields inventory",
            summary_mode=True,
            build_inventory=_build_derived_inventory_summary,
            recoverable_exceptions=RECOVERABLE_INVENTORY_SUMMARY_EXCEPTIONS,
        )

    # Fetch calculated metrics inventory
    if include_calculated:

        def _build_calculated_inventory_summary() -> CalculatedMetricsInventory:
            from cja_auto_sdr.inventory.calculated_metrics import CalculatedMetricsInventoryBuilder

            builder = CalculatedMetricsInventoryBuilder(logger=logger)
            calculated = builder.build(cja, data_view_id, dv_name)
            if not quiet:
                print(ConsoleColors.dim(f"  Calculated metrics: {calculated.total_calculated_metrics}"))
            return calculated

        calculated_inventory = _run_optional_inventory_step(
            logger=logger,
            inventory_label="calculated metrics inventory",
            summary_mode=True,
            build_inventory=_build_calculated_inventory_summary,
            recoverable_exceptions=RECOVERABLE_INVENTORY_SUMMARY_EXCEPTIONS,
        )

    # Fetch segments inventory
    if include_segments:

        def _build_segments_inventory_summary() -> SegmentsInventory:
            from cja_auto_sdr.inventory.segments import SegmentsInventoryBuilder

            builder = SegmentsInventoryBuilder(logger=logger)
            segments = builder.build(cja, data_view_id, dv_name)
            if not quiet:
                print(ConsoleColors.dim(f"  Segments: {segments.total_segments}"))
            return segments

        segments_inventory = _run_optional_inventory_step(
            logger=logger,
            inventory_label="segments inventory",
            summary_mode=True,
            build_inventory=_build_segments_inventory_summary,
            recoverable_exceptions=RECOVERABLE_INVENTORY_SUMMARY_EXCEPTIONS,
        )

    # A requested inventory that is None could not be read. The numbers of the others are still shown.
    inventory_statuses = {
        name: INVENTORY_STATUS_FAILED if inventory is None else INVENTORY_STATUS_COMPLETED
        for name, requested, inventory in (
            ("derived_fields", include_derived, derived_inventory),
            ("calculated_metrics", include_calculated, calculated_inventory),
            ("segments", include_segments, segments_inventory),
        )
        if requested
    }

    # Display summary
    return display_inventory_summary(
        data_view_id=data_view_id,
        data_view_name=dv_name,
        derived_inventory=derived_inventory,
        calculated_inventory=calculated_inventory,
        segments_inventory=segments_inventory,
        output_format=output_format,
        output_dir=output_dir,
        quiet=quiet,
        inventory_order=inventory_order,
        output_file=output_file,
        inventory_statuses=inventory_statuses,
        used_file_names=used_file_names,
    )


# ==================== REFACTORED SINGLE DATAVIEW PROCESSING ====================


def process_single_dataview(
    data_view_id: str,
    config_file: str = "config.json",
    output_dir: str | Path = ".",
    log_level: str = "INFO",
    log_format: str = "text",
    output_format: str = "excel",
    enable_cache: bool = False,
    cache_size: int = 1000,
    cache_ttl: int = 3600,
    quiet: bool = False,
    skip_validation: bool = False,
    max_issues: int = 0,
    clear_cache: bool = False,
    show_timings: bool = False,
    metrics_only: bool = False,
    dimensions_only: bool = False,
    profile: str | None = None,
    shared_cache: SharedValidationCache | None = None,
    api_tuning_config: APITuningConfig | None = None,
    circuit_breaker_config: CircuitBreakerConfig | None = None,
    include_derived_inventory: bool = False,
    include_calculated_metrics: bool = False,
    include_segments_inventory: bool = False,
    inventory_only: bool = False,
    inventory_order: list[str] | None = None,
    quality_report_only: bool = False,
    allow_partial: bool = False,
    production_mode: bool = False,
    batch_id: str | None = None,
    notion_force_new: bool = False,
    notion_database_id: str | None = None,
    notion_create_database: bool = False,
    output_file: str | None = None,
    processing_config: ProcessingConfig | None = None,
    json_typed: bool = False,
    fail_on_quality: str | None = None,
    log_to_stderr: bool = False,
) -> ProcessingResult:
    """
    Process a single data view and generate SDR in specified format(s)

    Args:
        data_view_id: The data view ID to process (must start with 'dv_')
        config_file: Path to CJA config file (default: 'config.json')
        output_dir: Directory to save output files (default: current directory)
        log_level: Logging level - one of DEBUG, INFO, WARNING, ERROR, CRITICAL (default: INFO)
        log_format: Log output format - "text" (default) or "json" for structured logging
        output_format: Output format - one of excel, csv, json, html, markdown, all (default: excel)
        enable_cache: Enable validation result caching (default: False)
        cache_size: Maximum cached validation results, >= 1 (default: 1000)
        cache_ttl: Cache time-to-live in seconds, >= 1 (default: 3600)
        quiet: Suppress non-error output (default: False)
        skip_validation: Skip data quality validation for faster processing (default: False)
        max_issues: Limit data quality issues to top N by severity, >= 0; 0 = all (default: 0)
        clear_cache: Clear validation cache before processing (default: False)
        show_timings: Display performance timing breakdown after processing (default: False)
        include_derived_inventory: Include derived field inventory in output (default: False)
        include_calculated_metrics: Include calculated metrics inventory in output (default: False)
        include_segments_inventory: Include segments inventory in output (default: False)
        inventory_only: Output only inventory sheets, skip standard SDR content (default: False)
        inventory_order: Order of inventory sheets as they appear in CLI (default: ['derived', 'calculated', 'segments'])
        quality_report_only: Validate and return quality issues without generating SDR files (default: False)
        allow_partial: Opt-in exploratory mode to continue on selected fail-closed boundaries (default: False)
        production_mode: Reduce per-issue warning log volume for production runs (default: False)
        batch_id: Optional batch correlation ID for structured logging context (default: None)
        json_typed: Write versioned typed JSON (native values) for the json format (default: False)
        fail_on_quality: --fail-on-quality threshold, reported as the SDR's quality gate verdict (default: None)

    Returns:
        ProcessingResult with processing details including success status, metrics/dimensions count,
        output file path, and any error messages
    """
    if processing_config is None:
        processing_config = ProcessingConfig(
            config_file=config_file,
            output_dir=output_dir,
            output_file=output_file,
            log_level=log_level,
            log_format=log_format,
            output_format=output_format,
            enable_cache=enable_cache,
            cache_size=cache_size,
            cache_ttl=cache_ttl,
            quiet=quiet,
            skip_validation=skip_validation,
            max_issues=max_issues,
            clear_cache=clear_cache,
            show_timings=show_timings,
            metrics_only=metrics_only,
            dimensions_only=dimensions_only,
            profile=profile,
            shared_cache=shared_cache,
            api_tuning_config=api_tuning_config,
            circuit_breaker_config=circuit_breaker_config,
            include_derived_inventory=include_derived_inventory,
            include_calculated_metrics=include_calculated_metrics,
            include_segments_inventory=include_segments_inventory,
            inventory_only=inventory_only,
            inventory_order=inventory_order,
            quality_report_only=quality_report_only,
            allow_partial=allow_partial,
            production_mode=production_mode,
            batch_id=batch_id,
            notion_force_new=notion_force_new,
            notion_database_id=notion_database_id,
            notion_create_database=notion_create_database,
            json_typed=json_typed,
            fail_on_quality=fail_on_quality,
            log_to_stderr=log_to_stderr,
        )

    config_file = processing_config.config_file
    output_dir = processing_config.output_dir
    output_file = processing_config.output_file
    log_level = processing_config.log_level
    log_format = processing_config.log_format
    output_format = processing_config.output_format
    enable_cache = processing_config.enable_cache
    cache_size = processing_config.cache_size
    cache_ttl = processing_config.cache_ttl
    quiet = processing_config.quiet
    skip_validation = processing_config.skip_validation
    max_issues = processing_config.max_issues
    clear_cache = processing_config.clear_cache
    show_timings = processing_config.show_timings
    metrics_only = processing_config.metrics_only
    dimensions_only = processing_config.dimensions_only
    profile = processing_config.profile
    shared_cache = processing_config.shared_cache
    api_tuning_config = processing_config.api_tuning_config
    circuit_breaker_config = processing_config.circuit_breaker_config
    include_derived_inventory = processing_config.include_derived_inventory
    include_calculated_metrics = processing_config.include_calculated_metrics
    include_segments_inventory = processing_config.include_segments_inventory
    inventory_only = processing_config.inventory_only
    inventory_order = processing_config.inventory_order
    quality_report_only = processing_config.quality_report_only
    allow_partial = processing_config.allow_partial
    production_mode = processing_config.production_mode
    notion_force_new = processing_config.notion_force_new
    notion_database_id = processing_config.notion_database_id
    notion_create_database = processing_config.notion_create_database
    json_typed = processing_config.json_typed
    fail_on_quality = processing_config.fail_on_quality
    batch_id = processing_config.batch_id

    start_time = time.perf_counter()

    # When streaming the SDR JSON to stdout (--output stdout --format json),
    # keep stdout clean by routing console logs to stderr. --agent-mode also
    # routes logs to stderr (log_to_stderr) when the SDR is written to a file.
    stdout_json_output = output_file in ("-", "stdout") and output_format == "json"

    # Setup logging for this data view
    base_logger = setup_logging(
        data_view_id,
        batch_mode=False,
        log_level=log_level,
        log_format=log_format,
        stream=sys.stderr if (stdout_json_output or processing_config.log_to_stderr) else None,
    )
    run_mode = "batch_worker" if batch_id else "single"
    logger = with_log_context(base_logger, run_mode=run_mode, data_view_id=data_view_id, batch_id=batch_id)
    perf_tracker = PerformanceTracker(logger)
    execution_policy = _build_processing_execution_policy(
        output_format=output_format,
        inventory_only=inventory_only,
        include_derived_inventory=include_derived_inventory,
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
        quality_report_only=quality_report_only,
        skip_validation=skip_validation,
    )
    allow_partial_for_sdr = allow_partial and not quality_report_only
    partial_reasons: list[str] = []

    output_files: list[str] = []

    def _finalize_result(
        *,
        data_view_name: str,
        success: bool,
        duration: float | None = None,
        partial_reasons_override: Iterable[str] | None = None,
        **kwargs: Any,
    ) -> ProcessingResult:
        """Build terminal results with the current partial-run context attached.

        A failed result also names the files that were finished before the failure.
        """
        kwargs.setdefault("output_files", list(output_files))
        return _build_processing_result(
            data_view_id=data_view_id,
            data_view_name=data_view_name,
            success=success,
            duration=time.perf_counter() - start_time if duration is None else duration,
            partial_reasons=partial_reasons if partial_reasons_override is None else partial_reasons_override,
            **kwargs,
        )

    logger.debug(
        "Execution policy: formats=%s, embedded_metadata=%s, required_components=%s, validation_required=%s, run_validation=%s",
        sorted(execution_policy.requested_formats),
        execution_policy.emits_embedded_metadata,
        sorted(execution_policy.required_component_endpoints),
        execution_policy.validation_required_for_output,
        execution_policy.run_data_quality_validation,
    )

    try:
        # Initialize CJA
        cja = initialize_cja(config_file, logger, profile=profile, verify_connection=False)
        if cja is None:
            return _finalize_result(
                data_view_name="Unknown",
                success=False,
                error_message="CJA initialization failed",
                failure_code=FAILURE_CODE_CJA_INIT_FAILED,
                failure_reason="cja_initialization_failed",
            )

        logger.info("✓ CJA connection established successfully")

        # Fetch data with parallel optimization
        logger.info("=" * BANNER_WIDTH)
        logger.info("Starting optimized data fetch operations")
        logger.info("=" * BANNER_WIDTH)

        # Create circuit breaker if config provided
        circuit_breaker = None
        if circuit_breaker_config is not None:
            circuit_breaker = CircuitBreaker(config=circuit_breaker_config, logger=logger)
            logger.info(f"Circuit breaker enabled (failure_threshold={circuit_breaker_config.failure_threshold})")

        fetcher = ParallelAPIFetcher(
            cja,
            logger,
            perf_tracker,
            max_workers=DEFAULT_API_FETCH_WORKERS,
            quiet=quiet,
            tuning_config=api_tuning_config,
            circuit_breaker=circuit_breaker,
        )
        if api_tuning_config is not None:
            logger.info(
                f"API auto-tuning enabled (min={api_tuning_config.min_workers}, max={api_tuning_config.max_workers})",
            )

        metrics, dimensions, raw_lookup_data = fetcher.fetch_all_data(data_view_id)

        # Validate fetched data view lookup metadata (defensive gate before processing).
        lookup_data, lookup_failure_reason, lookup_raw_type = _coerce_valid_dataview_lookup_payload(
            raw_lookup_data,
            data_view_id=data_view_id,
        )
        if lookup_data is None:
            logger.error(
                "Data view validation failed — invalid lookup payload (%s)",
                lookup_failure_reason,
            )
            logger.debug(
                "Lookup payload rejected: raw_type=%s",
                lookup_raw_type,
            )
            return _finalize_result(
                data_view_name="Unknown",
                success=False,
                error_message=redact_text(f"Data view validation failed: {payload_error_text(raw_lookup_data)}"),
                failure_code=FAILURE_CODE_DATAVIEW_LOOKUP_INVALID,
                failure_reason=f"lookup_payload_invalid:{lookup_failure_reason}",
            )
        logger.info("✓ Data view validated and fetched successfully")

        # Log tuner statistics if tuning was enabled
        tuner_stats = fetcher.get_tuner_statistics()
        if isinstance(tuner_stats, dict):
            logger.info(
                f"API tuner stats: {tuner_stats['scale_ups']} scale-ups, "
                f"{tuner_stats['scale_downs']} scale-downs, "
                f"avg response: {tuner_stats['average_response_ms']:.0f}ms",
            )

        fetch_statuses: dict[str, EndpointFetchStatus] = {}
        get_fetch_statuses = getattr(fetcher, "get_fetch_statuses", None)
        if callable(get_fetch_statuses):
            raw_fetch_statuses = get_fetch_statuses()
            if isinstance(raw_fetch_statuses, dict):
                fetch_statuses = raw_fetch_statuses

        required_component_endpoints = execution_policy.required_component_endpoints
        component_failures: list[str] = []
        nonblocking_component_failures: list[str] = []
        for endpoint in ("metrics", "dimensions"):
            status = fetch_statuses.get(endpoint)
            endpoint_status = getattr(status, "status", None)
            endpoint_reason = str(getattr(status, "reason", ""))
            endpoint_error = str(getattr(status, "error_message", ""))

            if endpoint_status == "failed":
                detail = endpoint_error or endpoint_reason or "unknown API failure"
                failure_message = f"{endpoint}: {detail}"
                if endpoint in required_component_endpoints:
                    component_failures.append(failure_message)
                else:
                    nonblocking_component_failures.append(failure_message)

        if nonblocking_component_failures:
            logger.warning(
                "Non-blocking component fetch failures for unrequested sections: %s",
                "; ".join(nonblocking_component_failures),
            )

        if component_failures:
            dv_name = _display_data_view_name(lookup_data.get("name") if isinstance(lookup_data, dict) else None)
            if allow_partial_for_sdr:
                logger.warning(
                    "Component fetch failed for required sections, but continuing due to --allow-partial (exploratory mode).",
                )
                for failure in component_failures:
                    logger.warning(f"  - {failure}")
                failed_endpoints = sorted({part.split(":", 1)[0].strip() for part in component_failures if part})
                component_partial_reason = f"required_endpoints_failed:{','.join(failed_endpoints)}"
                if component_partial_reason not in partial_reasons:
                    partial_reasons.append(component_partial_reason)
            else:
                logger.critical("Component fetch failed. Refusing to generate a partial SDR.")
                for failure in component_failures:
                    logger.critical(f"  - {failure}")
                logger.info("=" * BANNER_WIDTH)
                logger.info("EXECUTION FAILED")
                logger.info("=" * BANNER_WIDTH)
                logger.info("Data View: %s (%s)", dv_name, data_view_id)
                logger.info("Error: Component fetch failed")
                logger.info("Duration: %.2fs", time.perf_counter() - start_time)
                logger.info("=" * BANNER_WIDTH)
                flush_logging_handlers(logger)
                failed_endpoints = sorted({part.split(":", 1)[0].strip() for part in component_failures if part})
                return _finalize_result(
                    data_view_name=dv_name,
                    success=False,
                    metrics_count=len(metrics),
                    dimensions_count=len(dimensions),
                    error_message=f"Component fetch failed: {'; '.join(component_failures)}",
                    failure_code=FAILURE_CODE_COMPONENT_FETCH_FAILED,
                    failure_reason=f"required_endpoints_failed:{','.join(failed_endpoints)}",
                )

        empty_required_component_endpoints = _resolve_empty_required_component_endpoints(
            required_component_endpoints=required_component_endpoints,
            metrics=metrics,
            dimensions=dimensions,
            fetch_statuses=fetch_statuses,
        )
        if empty_required_component_endpoints:
            dv_name = _display_data_view_name(lookup_data.get("name") if isinstance(lookup_data, dict) else None)
            empty_required_components = ", ".join(empty_required_component_endpoints)
            missing_all_standard_components = (
                set(empty_required_component_endpoints) == STANDARD_COMPONENT_ENDPOINTS
                and required_component_endpoints == STANDARD_COMPONENT_ENDPOINTS
            )
            standard_sdr_allows_sparse_components = (
                required_component_endpoints == STANDARD_COMPONENT_ENDPOINTS
                and not quality_report_only
                and not include_derived_inventory
                and not inventory_only
                and not metrics_only
                and not dimensions_only
            )
            if standard_sdr_allows_sparse_components and not missing_all_standard_components:
                logger.warning(
                    "Standard SDR component payload was empty for one section; continuing with available data: %s",
                    empty_required_components,
                )
            elif allow_partial_for_sdr:
                logger.warning(
                    "Required component payloads were empty, but continuing due to --allow-partial (exploratory mode): %s",
                    empty_required_components,
                )
                partial_reason = f"required_endpoints_empty:{','.join(empty_required_component_endpoints)}"
                if missing_all_standard_components:
                    partial_reason = "required_components_empty"
                if partial_reason not in partial_reasons:
                    partial_reasons.append(partial_reason)
            else:
                if missing_all_standard_components:
                    logger.critical("No metrics or dimensions fetched. Cannot generate SDR.")
                    logger.critical("Possible causes:")
                    logger.critical("  1. Data view has no metrics or dimensions configured")
                    logger.critical("  2. Your API credentials lack permission to read components")
                    logger.critical("  3. The data view is newly created and not yet populated")
                    logger.critical("  4. API rate limiting or temporary service issue")
                    logger.critical("")
                    logger.critical("Troubleshooting steps:")
                    logger.critical("  - Verify the data view has components in the CJA UI")
                    logger.critical("  - Check your OAuth scopes include component read permissions")
                    logger.critical("  - Try running with --list-dataviews to verify access")
                else:
                    logger.critical(
                        "Required component payloads were empty for requested output sections: %s",
                        empty_required_components,
                    )
                logger.info("=" * BANNER_WIDTH)
                logger.info("EXECUTION FAILED")
                logger.info("=" * BANNER_WIDTH)
                logger.info("Data View: %s (%s)", dv_name, data_view_id)
                if missing_all_standard_components:
                    logger.info("Error: No metrics or dimensions found")
                else:
                    logger.info("Error: Required component payloads were empty: %s", empty_required_components)
                logger.info("Duration: %.2fs", time.perf_counter() - start_time)
                logger.info("=" * BANNER_WIDTH)
                # Flush handlers to ensure log is written
                flush_logging_handlers(logger)
                failure_reason = f"required_endpoints_empty:{','.join(empty_required_component_endpoints)}"
                error_message = f"Required component payloads were empty: {empty_required_components}"
                if missing_all_standard_components:
                    failure_reason = "required_components_empty"
                    error_message = "No metrics or dimensions found - data view may be empty or inaccessible"
                return _finalize_result(
                    data_view_name=dv_name,
                    success=False,
                    error_message=error_message,
                    failure_code=FAILURE_CODE_REQUIRED_COMPONENTS_EMPTY,
                    failure_reason=failure_reason,
                )

        logger.info("Data fetch operations completed successfully")

        validation_result = _run_data_quality_validation(
            logger=logger,
            perf_tracker=perf_tracker,
            metrics=metrics,
            dimensions=dimensions,
            quiet=quiet,
            production_mode=production_mode,
            shared_cache=shared_cache,
            enable_cache=enable_cache,
            cache_size=cache_size,
            cache_ttl=cache_ttl,
            clear_cache=clear_cache,
            max_issues=max_issues,
            skip_validation=skip_validation,
            execution_policy=execution_policy,
            metrics_only=metrics_only,
            dimensions_only=dimensions_only,
        )
        data_quality_df = validation_result.data_quality_df
        dq_issues = validation_result.dq_issues
        severity_counts = validation_result.severity_counts
        validation_status = validation_result.status
        validation_status_detail = validation_result.status_detail
        validation_failed = validation_result.failed
        validation_error_message = validation_result.error_message

        if validation_failed and execution_policy.validation_required_for_output:
            dv_name = _display_data_view_name(lookup_data.get("name") if isinstance(lookup_data, dict) else None)
            if allow_partial_for_sdr:
                logger.warning(
                    "Data quality validation failed at runtime, but continuing due to --allow-partial (exploratory mode).",
                )
                logger.warning("Validation error: %s", validation_error_message or "unknown")
                data_quality_df = _empty_data_quality_dataframe()
                dq_issues = []
                severity_counts = {}
                if "data_quality_validation_runtime_failed" not in partial_reasons:
                    partial_reasons.append("data_quality_validation_runtime_failed")
            else:
                logger.info("=" * BANNER_WIDTH)
                logger.info("EXECUTION FAILED")
                logger.info("=" * BANNER_WIDTH)
                logger.info("Data View: %s (%s)", dv_name, data_view_id)
                logger.info("Error: Data quality validation failed")
                logger.info("Duration: %.2fs", time.perf_counter() - start_time)
                logger.info("=" * BANNER_WIDTH)
                flush_logging_handlers(logger)
                return _finalize_result(
                    data_view_name=dv_name,
                    success=False,
                    metrics_count=len(metrics),
                    dimensions_count=len(dimensions),
                    dq_issues_count=len(dq_issues),
                    dq_issues=dq_issues,
                    dq_severity_counts=severity_counts,
                    error_message=f"Data quality validation failed: {validation_error_message}",
                    failure_code=FAILURE_CODE_DQ_VALIDATION_RUNTIME_FAILED,
                    failure_reason="data_quality_validation_runtime_failed",
                )

        if quality_report_only:
            dv_name = _display_data_view_name(lookup_data.get("name") if isinstance(lookup_data, dict) else None)
            return _finalize_result(
                data_view_name=dv_name,
                success=True,
                metrics_count=len(metrics),
                dimensions_count=len(dimensions),
                dq_issues_count=len(dq_issues),
                dq_issues=dq_issues,
                dq_severity_counts=severity_counts,
                error_message="",
            )

        # Optional inventory builds (parallelized when 2+ are enabled)
        derived_inventory_df = pd.DataFrame()
        derived_inventory_obj = None  # Store inventory object for JSON output
        calculated_metrics_df = pd.DataFrame()
        calculated_inventory_obj = None  # Store inventory object for JSON output
        segments_inventory_df = pd.DataFrame()
        segments_inventory_obj = None  # Store inventory object for JSON output
        # Requested inventories only; set from the coordinator thread in _assign_inventory_result.
        inventory_statuses: dict[str, str] = dict.fromkeys(_INVENTORY_STATUS_KEYS, INVENTORY_STATUS_NOT_REQUESTED)

        # Collect enabled inventory tasks — closures defined conditionally.
        # The shared logger is intentional; stdlib logging is thread-safe, but
        # emitted lines may interleave when inventories run concurrently.
        _inventory_tasks: list[tuple[str, Callable[..., Any], Callable[..., Any], str]] = []
        # Inventory builders for calculated metrics and segments both call API
        # methods on the same `cja` instance. Serialize those calls in case the
        # client/session object is not safe for concurrent method execution.
        cja_inventory_lock = threading.Lock()

        if include_derived_inventory:
            logger.info("=" * BANNER_WIDTH)
            logger.info("Building derived field inventory")
            logger.info("=" * BANNER_WIDTH)

            def _build_derived_inventory() -> tuple[Any, pd.DataFrame]:
                from cja_auto_sdr.inventory.derived_fields import DerivedFieldInventoryBuilder

                builder = DerivedFieldInventoryBuilder(logger=logger)
                dv_name = _display_data_view_name(
                    lookup_data.get("name", data_view_id) if isinstance(lookup_data, dict) else data_view_id
                )
                derived_inventory = builder.build(metrics, dimensions, data_view_id, dv_name)

                derived_df = derived_inventory.get_dataframe()

                inv_summary = derived_inventory.get_summary()
                logger.info(
                    f"Derived field inventory: {inv_summary.get('total_derived_fields', 0)} fields "
                    f"({inv_summary.get('metrics_count', 0)} metrics, {inv_summary.get('dimensions_count', 0)} dimensions)",
                )
                return derived_inventory, derived_df

            def _handle_derived_import_error(error: ImportError) -> None:
                logger.warning(f"Could not import derived field inventory: {error}")
                logger.info("Skipping derived field inventory - module not available")

            _inventory_tasks.append(
                ("derived", _build_derived_inventory, _handle_derived_import_error, "derived field inventory")
            )

        if include_calculated_metrics:
            logger.info("=" * BANNER_WIDTH)
            logger.info("Building calculated metrics inventory")
            logger.info("=" * BANNER_WIDTH)

            def _build_calculated_inventory() -> tuple[Any, pd.DataFrame]:
                from cja_auto_sdr.inventory.calculated_metrics import CalculatedMetricsInventoryBuilder

                builder = CalculatedMetricsInventoryBuilder(logger=logger)
                dv_name = _display_data_view_name(
                    lookup_data.get("name", data_view_id) if isinstance(lookup_data, dict) else data_view_id
                )
                with cja_inventory_lock:
                    calculated_inventory = builder.build(cja, data_view_id, dv_name)

                calculated_df = calculated_inventory.get_dataframe()

                calc_summary = calculated_inventory.get_summary()
                logger.info(f"Calculated metrics inventory: {calc_summary.get('total_calculated_metrics', 0)} metrics")
                return calculated_inventory, calculated_df

            def _handle_calculated_import_error(error: ImportError) -> None:
                logger.warning(f"Could not import calculated metrics inventory: {error}")
                logger.info("Skipping calculated metrics inventory - module not available")

            _inventory_tasks.append(
                (
                    "calculated",
                    _build_calculated_inventory,
                    _handle_calculated_import_error,
                    "calculated metrics inventory",
                )
            )

        if include_segments_inventory:
            logger.info("=" * BANNER_WIDTH)
            logger.info("Building segments inventory")
            logger.info("=" * BANNER_WIDTH)

            def _build_segments_inventory() -> tuple[Any, pd.DataFrame]:
                from cja_auto_sdr.inventory.segments import SegmentsInventoryBuilder

                builder = SegmentsInventoryBuilder(logger=logger)
                dv_name = _display_data_view_name(
                    lookup_data.get("name", data_view_id) if isinstance(lookup_data, dict) else data_view_id
                )
                with cja_inventory_lock:
                    segments_inventory = builder.build(cja, data_view_id, dv_name)

                segments_df = segments_inventory.get_dataframe()

                seg_summary = segments_inventory.get_summary()
                logger.info(f"Segments inventory: {seg_summary.get('total_segments', 0)} segments")
                return segments_inventory, segments_df

            def _handle_segments_import_error(error: ImportError) -> None:
                logger.warning(f"Could not import segments inventory: {error}")
                logger.info("Skipping segments inventory - module not available")

            _inventory_tasks.append(
                ("segments", _build_segments_inventory, _handle_segments_import_error, "segments inventory")
            )

        def _assign_inventory_result(key: str, payload: tuple[Any, pd.DataFrame] | None) -> None:
            """Assign inventory result to the correct outer variables.

            This mutates outer state from the coordinator thread only.
            Worker threads only build payloads.
            """
            nonlocal derived_inventory_obj, derived_inventory_df
            nonlocal calculated_inventory_obj, calculated_metrics_df
            nonlocal segments_inventory_obj, segments_inventory_df
            if payload is None:
                inventory_statuses[key] = INVENTORY_STATUS_FAILED
                return
            if key == "derived" and payload[1].empty and component_failures:
                # The rows that could hold a derived field were not read, so the number of them is not known.
                logger.warning("Derived fields are unavailable, because metrics or dimensions could not be read.")
                inventory_statuses[key] = INVENTORY_STATUS_FAILED
                return
            inventory_statuses[key] = INVENTORY_STATUS_COMPLETED
            if key == "derived":
                derived_inventory_obj, derived_inventory_df = payload
            elif key == "calculated":
                calculated_inventory_obj, calculated_metrics_df = payload
            elif key == "segments":
                segments_inventory_obj, segments_inventory_df = payload

        if len(_inventory_tasks) >= PARALLEL_INVENTORY_MIN_TASKS:
            from concurrent.futures import ThreadPoolExecutor, as_completed

            with cancel_on_error(ThreadPoolExecutor(max_workers=len(_inventory_tasks))) as executor:
                futures = {}
                for key, build_fn, err_fn, label in _inventory_tasks:
                    future = executor.submit(
                        _run_optional_inventory_step,
                        logger=logger,
                        inventory_label=label,
                        summary_mode=False,
                        build_inventory=build_fn,
                        on_import_error=err_fn,
                    )
                    futures[future] = key
                # Keep assignment on the main thread in completion order.
                for future in as_completed(futures):
                    key = futures[future]
                    _assign_inventory_result(key, future.result())
        else:
            # Single inventory or none — run sequentially (no thread overhead)
            for key, build_fn, err_fn, label in _inventory_tasks:
                payload = _run_optional_inventory_step(
                    logger=logger,
                    inventory_label=label,
                    summary_mode=False,
                    build_inventory=build_fn,
                    on_import_error=err_fn,
                )
                _assign_inventory_result(key, payload)

        # Per-family coverage and quality status, rendered by every SDR format.
        from cja_auto_sdr.output.sdr.coverage import COVERAGE_SHEET_NAME, build_sdr_coverage

        sdr_coverage = build_sdr_coverage(
            metrics_count=len(metrics),
            dimensions_count=len(dimensions),
            metrics_only=metrics_only,
            dimensions_only=dimensions_only,
            inventory_only=execution_policy.inventory_only_omits_standard_sections,
            fetch_statuses=fetch_statuses,
            inventory_statuses=inventory_statuses,
            inventory_counts={
                "derived": len(derived_inventory_df),
                "calculated": len(calculated_metrics_df),
                "segments": len(segments_inventory_df),
            },
            validation_status=validation_status,
            validation_status_detail=validation_status_detail,
            dq_issues=dq_issues,
            fail_on_quality=fail_on_quality,
        )
        # --metrics-only / --dimensions-only leave the other family out of every format.
        include_metrics_section = "metrics" in sdr_coverage.collected_components
        include_dimensions_section = "dimensions" in sdr_coverage.collected_components

        # Data processing
        logger.info("=" * BANNER_WIDTH)
        logger.info("Processing data for Excel export")
        logger.info("=" * BANNER_WIDTH)

        try:
            # Process lookup data into DataFrame
            logger.info("Processing data view lookup information...")
            lookup_data_copy = {k: [v] if not isinstance(v, (list, tuple)) else v for k, v in lookup_data.items()}
            max_length = max(len(v) for v in lookup_data_copy.values()) if lookup_data_copy else 1
            lookup_data_copy = {k: [*v, *[None] * (max_length - len(v))] for k, v in lookup_data_copy.items()}
            lookup_df = pd.DataFrame(lookup_data_copy)
            logger.info(f"Processed lookup data with {len(lookup_df)} rows")
        except (KeyError, TypeError, ValueError) as e:
            logger.error(_format_error_msg("processing lookup data", error=e))
            lookup_df = pd.DataFrame({"Error": ["Failed to process data view information"]})

        try:
            # Enhanced metadata creation
            logger.info("Creating metadata summary...")
            metadata_df = _build_sdr_metadata_dataframe(
                data_view_id=data_view_id,
                lookup_data=lookup_data,
                metrics=metrics,
                dimensions=dimensions,
                fetch_statuses=fetch_statuses,
                validation_status=validation_status,
                validation_status_detail=validation_status_detail,
                dq_issues=dq_issues,
                severity_counts=severity_counts,
                partial_reasons=partial_reasons,
                segments_inventory_obj=segments_inventory_obj,
                calculated_inventory_obj=calculated_inventory_obj,
                derived_inventory_obj=derived_inventory_obj,
                inventory_statuses=inventory_statuses,
                quality_gate_rows=sdr_coverage.quality.metadata_rows(),
            )
            logger.info("Metadata created successfully")
        except (KeyError, TypeError, ValueError) as e:
            logger.error(_format_error_msg("creating metadata", error=e))
            metadata_df = pd.DataFrame({"Property": ["Error"], "Value": ["Failed to create metadata"]})

        # json.dumps(value, indent=2) builds this same encoder on every call; the
        # formatter runs once per cell, so build it once.
        encode_json_cell = json.JSONEncoder(indent=2).encode

        # Function to format JSON cells
        def format_json_cell(value: object) -> object:
            """Format JSON objects for Excel display"""
            try:
                if isinstance(value, (dict, list)):
                    return encode_json_cell(value)
                return value
            except (TypeError, ValueError) as e:
                logger.warning(f"Error formatting JSON cell: {error_text(e)}")
                return str(value)

        # --json-typed reads metrics/dimensions before display formatting below.
        # format_json_cell replaces cells with new strings and never mutates the
        # nested objects, so a frame copy is enough to keep the native values.
        # --format ossie reads the same native frames for the Ossie model.
        native_frames: dict[str, pd.DataFrame] = {}
        if json_typed or output_format == "ossie":
            native_frames = {"Metrics": metrics.copy(), "Dimensions": dimensions.copy()}

        try:
            # Apply JSON formatting to all dataframes
            logger.info("Applying JSON formatting to dataframes...")

            # Only object-dtype columns can hold dict/list cells; skipping the
            # rest avoids a per-cell Python call over purely numeric columns.
            for col in lookup_df.columns:
                if lookup_df[col].dtype == object:
                    lookup_df[col] = lookup_df[col].map(format_json_cell)

            if not metrics.empty:
                for col in metrics.columns:
                    if metrics[col].dtype == object:
                        metrics[col] = metrics[col].map(format_json_cell)

            if not dimensions.empty:
                for col in dimensions.columns:
                    if dimensions[col].dtype == object:
                        dimensions[col] = dimensions[col].map(format_json_cell)

            logger.info("JSON formatting applied successfully")
        except (KeyError, TypeError, ValueError) as e:
            logger.error(_format_error_msg("applying JSON formatting", error=e))

        # Create Excel file name
        # Results and summaries show the display name; the file name is built from the raw value
        # exactly as before (a non-string name gets the id-only form).
        # cja-rule: allow CJA005 the file name depends on the raw value, and the next line makes the display name
        raw_dv_name = lookup_data.get("name", "Unknown") if isinstance(lookup_data, dict) else "Unknown"
        dv_name = _display_data_view_name(raw_dv_name)
        if isinstance(raw_dv_name, str):
            safe_name = "".join(c for c in raw_dv_name if c.isalnum() or c in (" ", "-", "_")).rstrip()
            # Keep the whole file name under common 255-byte limits (the real name stays in the document).
            # Cap by UTF-8 bytes, not characters, so multi-byte names fit too.
            safe_name = safe_name[:100]
            while len(safe_name.encode("utf-8")) > 100:
                safe_name = safe_name[:-1]
            safe_name = safe_name.rstrip()
            excel_file_name = f"CJA_DataView_{safe_name}_{data_view_id}_SDR.xlsx"
        else:
            excel_file_name = f"CJA_DataView_{data_view_id}_SDR.xlsx"
        output_path = Path(output_dir) / excel_file_name
        logger.info(f"Excel file will be saved as: {output_path}")

        # Prepare data for output generation
        logger.info("=" * BANNER_WIDTH)
        logger.info(f"Generating output in format: {output_format}")
        logger.info("=" * BANNER_WIDTH)

        # Prepare data dictionary for all formats
        # Keep standard section emission aligned with execution-policy decisions.
        emits_standard_sdr_sections = not execution_policy.inventory_only_omits_standard_sections
        if not emits_standard_sdr_sections:
            data_dict = {}
        else:
            data_dict = {
                "Metadata": metadata_df,
                COVERAGE_SHEET_NAME: sdr_coverage.to_frame(),
                "Data Quality": data_quality_df,
                "DataView Details": lookup_df,
            }
            if include_metrics_section:
                data_dict["Metrics"] = metrics
            if include_dimensions_section:
                data_dict["Dimensions"] = dimensions

        # Add inventory sections in CLI order (same order as the Excel sheets); a type missing from the
        # CLI order keeps its default position after the ordered ones.
        default_inventory_order = ["derived", "calculated", "segments"]
        data_dict_inventory_order = list(inventory_order or default_inventory_order)
        data_dict_inventory_order += [t for t in default_inventory_order if t not in data_dict_inventory_order]
        inventory_sections = {
            "derived": (
                "Derived Fields",
                derived_inventory_df,
                include_derived_inventory,
                "No derived fields found for this data view",
                "This data view has no derived fields configured",
            ),
            "calculated": (
                "Calculated Metrics",
                calculated_metrics_df,
                include_calculated_metrics,
                "No calculated metrics found for this data view",
                "This data view has no associated calculated metrics",
            ),
            "segments": (
                "Segments",
                segments_inventory_df,
                include_segments_inventory,
                "No segments found for this data view",
                "This data view has no associated segments",
            ),
        }
        for inv_type in data_dict_inventory_order:
            if inv_type not in inventory_sections:
                continue
            section_name, section_df, section_enabled, empty_status, empty_note = inventory_sections[inv_type]
            # Add the inventory if available, or a placeholder if the flag was used
            if not section_df.empty:
                data_dict[section_name] = section_df
            elif inventory_statuses[inv_type] == INVENTORY_STATUS_FAILED:
                data_dict[section_name] = _inventory_unavailable_frame(inv_type, data_view_id)
            elif section_enabled:
                data_dict[section_name] = pd.DataFrame(
                    {
                        "Status": [empty_status],
                        "Data View ID": [data_view_id],
                        "Note": [empty_note],
                    },
                )

        # Prepare metadata dictionary for JSON/HTML
        metadata_dict = {}
        if execution_policy.emits_embedded_metadata and not metadata_df.empty:
            metadata_dict = _metadata_dataframe_to_dict(metadata_df)

        # Base filename without extension
        base_filename = output_path.stem

        # Determine which formats to generate
        if output_format == "all":
            formats_to_generate = ["excel", "csv", "json", "html", "markdown"]
        elif output_format in FORMAT_ALIASES:
            formats_to_generate = FORMAT_ALIASES[output_format]
        else:
            formats_to_generate = [output_format]

        # Honor an explicit --output target for single data view SDR output.
        # --output writes a single file, so it only applies to a single-file
        # format. Multi-file (csv, all/aliases) and external (notion) outputs
        # keep auto-naming under output_dir.
        redirect_output_path: str | None = None
        redirect_makedirs: str | None = None
        _single_fmt = formats_to_generate[0] if len(formats_to_generate) == 1 else None
        if output_file:
            if output_file in ("-", "stdout"):
                # stdout_json_output (computed above) is the single source of truth
                # for both JSON streaming and routing logs to stderr. Warn when
                # stdout was requested for a format that cannot stream.
                if not stdout_json_output:
                    # Emit guidance to stderr so it is visible even when stdout is
                    # piped (console logging is suppressed for non-tty stdout).
                    print(
                        f"Warning: --output stdout is only supported with --format json; "
                        f"writing files under {output_dir} instead.",
                        file=sys.stderr,
                    )
            elif _single_fmt in ("excel", "json", "html", "markdown"):
                # Write the single-file format to the exact path the user gave. The
                # parent directory is created inside the output try below so a
                # permission/path failure is classified like other output failures.
                _target = Path(output_file)
                redirect_makedirs = str(_target.parent) or "."
                if _single_fmt == "excel":
                    output_path = _target
                else:
                    redirect_output_path = str(_target)
            elif _single_fmt == "notion":
                print(
                    "Warning: --output does not apply to --format notion; it publishes directly to a Notion page.",
                    file=sys.stderr,
                )
            else:
                print(
                    f"Warning: --output is not supported with --format {output_format} "
                    f"(it produces multiple files); writing under {output_dir} instead. "
                    f"Use --output-dir.",
                    file=sys.stderr,
                )

        try:
            if redirect_makedirs is not None:
                os.makedirs(redirect_makedirs, exist_ok=True)
            for fmt in formats_to_generate:
                if fmt == "excel":
                    logger.info("Generating Excel file...")
                    with staged_excel_writer(output_path) as writer:
                        # Create format cache once for the entire workbook
                        # This improves performance by 15-25% by reusing format objects
                        format_cache = ExcelFormatCache(writer.book)

                        # Write sheets in order: Metadata, Coverage, Data Quality, DataView, then components
                        sheets_to_write = []

                        # Skip standard sheets when output policy omits them.
                        if emits_standard_sdr_sections:
                            sheets_to_write.extend(
                                [
                                    (metadata_df, "Metadata"),
                                    (data_dict[COVERAGE_SHEET_NAME], COVERAGE_SHEET_NAME),
                                    (data_quality_df, "Data Quality"),
                                ],
                            )
                            sheets_to_write.append((lookup_df, "DataView"))
                            # Add component sheets based on filters
                            if include_metrics_section:
                                sheets_to_write.append((metrics, "Metrics"))
                            if include_dimensions_section:
                                sheets_to_write.append((dimensions, "Dimensions"))

                        # Add inventory sheets at the end, ordered by CLI argument order
                        inv_order = inventory_order or ["derived", "calculated", "segments"]
                        inventory_sheets = {
                            "derived": (derived_inventory_df, "Derived Fields", include_derived_inventory),
                            "calculated": (calculated_metrics_df, "Calculated Metrics", include_calculated_metrics),
                            "segments": (segments_inventory_df, "Segments", include_segments_inventory),
                        }
                        for inv_type in inv_order:
                            if inv_type in inventory_sheets:
                                df, name, flag_enabled = inventory_sheets[inv_type]
                                if not df.empty:
                                    sheets_to_write.append((df, name))
                                elif inventory_statuses[inv_type] == INVENTORY_STATUS_FAILED:
                                    sheets_to_write.append((_inventory_unavailable_frame(inv_type, data_view_id), name))
                                elif flag_enabled:
                                    # Add placeholder when flag was used but no data found
                                    placeholder_df = pd.DataFrame(
                                        {
                                            "Status": [f"No {name.lower()} found for this data view"],
                                            "Data View ID": [data_view_id],
                                            "Note": [
                                                "This data view has no associated " + name.lower(),
                                            ],
                                        },
                                    )
                                    sheets_to_write.append((placeholder_df, name))

                        section_labels = coverage_section_labels(data_dict)
                        for sheet_data, sheet_name in sheets_to_write:
                            if sheet_data.empty:
                                logger.warning(f"Sheet {sheet_name} is empty, creating placeholder")
                                placeholder_df = empty_section_placeholder(sheet_name, section_labels)
                                apply_excel_formatting(writer, placeholder_df, sheet_name, logger, format_cache)
                            else:
                                apply_excel_formatting(writer, sheet_data, sheet_name, logger, format_cache)

                    logger.info(f"✓ Excel file created: {output_path}")
                    output_files.append(str(output_path))

                elif fmt == "csv":
                    csv_output = write_csv_output(data_dict, base_filename, output_dir, logger)
                    output_files.append(csv_output)

                elif fmt == "json":
                    inventory_objects = {
                        "derived": derived_inventory_obj,
                        "calculated": calculated_inventory_obj,
                        "segments": segments_inventory_obj,
                    }
                    if json_typed:
                        # One typed payload serves both stdout and file output.
                        typed_payload = build_typed_json_payload(
                            data_dict=data_dict,
                            native_frames=native_frames,
                            data_view=lookup_data if isinstance(lookup_data, dict) else {},
                            metadata_dict=metadata_dict,
                            inventory_objects=inventory_objects,
                            coverage=sdr_coverage,
                        )
                        if stdout_json_output:
                            print_document(serialize_typed_json(typed_payload))
                            output_files.append("<stdout>")
                        else:
                            output_files.append(
                                write_typed_json_output(
                                    typed_payload,
                                    base_filename,
                                    output_dir,
                                    logger,
                                    output_path=redirect_output_path,
                                )
                            )
                    elif stdout_json_output:
                        # Stream the SDR JSON to stdout for piping (no file written).
                        payload = build_json_payload(data_dict, metadata_dict, inventory_objects, coverage=sdr_coverage)
                        print_document(dumps_json(payload, indent=2, ensure_ascii=False))
                        output_files.append("<stdout>")
                    else:
                        json_output = write_json_output(
                            data_dict,
                            metadata_dict,
                            base_filename,
                            output_dir,
                            logger,
                            inventory_objects,
                            output_path=redirect_output_path,
                            coverage=sdr_coverage,
                        )
                        output_files.append(json_output)

                elif fmt == "html":
                    html_output = write_html_output(
                        data_dict, metadata_dict, base_filename, output_dir, logger, output_path=redirect_output_path
                    )
                    output_files.append(html_output)

                elif fmt == "markdown":
                    markdown_output = write_markdown_output(
                        data_dict, metadata_dict, base_filename, output_dir, logger, output_path=redirect_output_path
                    )
                    output_files.append(markdown_output)

                elif fmt == "ossie":
                    from cja_auto_sdr.output.ossie import write_ossie_output

                    output_files.extend(
                        write_ossie_output(
                            data_view_id=data_view_id,
                            data_view=lookup_data if isinstance(lookup_data, dict) else {},
                            # A family the run leaves out has no sheet in data_dict.
                            metrics=native_frames.get("Metrics") if "Metrics" in data_dict else None,
                            dimensions=native_frames.get("Dimensions") if "Dimensions" in data_dict else None,
                            base_filename=base_filename,
                            output_dir=output_dir,
                            logger=logger,
                            inventory_objects={
                                "derived": derived_inventory_obj,
                                "calculated": calculated_inventory_obj,
                                "segments": segments_inventory_obj,
                            },
                            inventory_statuses=inventory_statuses,
                        )
                    )

                elif fmt == "notion":
                    from cja_auto_sdr.output.writers.notion import (
                        NotionAPIError,
                        NotionConfigurationError,
                        NotionDependencyError,
                        write_notion_output,
                    )

                    try:
                        notion_output = write_notion_output(
                            data_dict,
                            metadata_dict,
                            base_filename,
                            output_dir,
                            logger,
                            force_new=notion_force_new,
                            database_id=notion_database_id,
                            create_database=notion_create_database,
                            coverage=sdr_coverage,
                        )
                    except (NotionConfigurationError, NotionDependencyError, NotionAPIError) as exc:
                        # Must return a failed ProcessingResult here rather than calling
                        # _exit_error: this code runs inside batch workers, and SystemExit
                        # from a worker kills the pool worker instead of letting
                        # --continue-on-error mark this data view failed and proceed.
                        logger.critical("Notion output failed: %s", exc)
                        # All three are user-facing with actionable messages, so the
                        # default output shows only the friendly message. The API-error
                        # traceback is kept at debug level for troubleshooting.
                        if isinstance(exc, NotionAPIError):
                            logger.debug("Full exception details:", exc_info=True)
                        logger.info("=" * BANNER_WIDTH)
                        logger.info("EXECUTION FAILED")
                        logger.info("=" * BANNER_WIDTH)
                        logger.info("Data View: %s (%s)", dv_name, data_view_id)
                        logger.info("Error: %s", exc)
                        logger.info("Duration: %.2fs", time.perf_counter() - start_time)
                        logger.info("=" * BANNER_WIDTH)
                        flush_logging_handlers(logger)
                        return _finalize_result(
                            data_view_name=dv_name,
                            success=False,
                            error_message=str(exc),
                            failure_code=FAILURE_CODE_OUTPUT_WRITE_FAILED,
                            failure_reason=f"output_write_failed:{type(exc).__name__}",
                        )
                    output_files.append(notion_output)

            if len(output_files) > 1:
                logger.info(f"✓ SDR generation complete! {len(output_files)} files created")
                for file_path in output_files:
                    logger.info(f"  • {file_path}")
            else:
                logger.info(f"✓ SDR generation complete! File saved as: {output_files[0]}")

            primary_output_file, normalized_output_files = _normalize_output_artifact_state("", output_files)

            # Final summary
            logger.info("=" * BANNER_WIDTH)
            logger.info("EXECUTION SUMMARY")
            logger.info("=" * BANNER_WIDTH)
            logger.info(f"Data View: {dv_name} ({data_view_id})")
            unread = {name for name, status in fetch_statuses.items() if getattr(status, "status", None) == "failed"}
            logger.info(f"Metrics: {'N/A' if 'metrics' in unread else len(metrics)}")
            logger.info(f"Dimensions: {'N/A' if 'dimensions' in unread else len(dimensions)}")
            logger.info(f"Data Quality Validation: {validation_status.title()}")
            if validation_status == "completed":
                logger.info(f"Data Quality Issues: {len(dq_issues)}")
            else:
                logger.info(f"Data Quality Issues: {validation_status_detail}")

            if validation_status == "completed" and dq_issues:
                logger.info("Data Quality Issues by Severity:")
                for severity, count in severity_counts.items():
                    logger.info(f"  {severity}: {count}")

            if len(normalized_output_files) > 1:
                logger.info("Output files:")
                for file_path in normalized_output_files:
                    logger.info(f"  • {file_path}")
            else:
                logger.info(f"Output file: {primary_output_file}")
            logger.info("=" * BANNER_WIDTH)

            logger.info("Script execution completed successfully")

            perf_summary = perf_tracker.get_summary()
            if show_timings:
                # Printed on request, so log at DEBUG to keep an INFO console from showing it twice.
                logger.debug(perf_summary)
                # Keep stdout clean when it carries the streamed JSON payload, or when the
                # logs go to stderr because the caller reads stdout.
                timings_to_stderr = stdout_json_output or processing_config.log_to_stderr
                print(perf_summary, file=sys.stderr if timings_to_stderr else sys.stdout)
            else:
                logger.info(perf_summary)

            duration = time.perf_counter() - start_time

            from cja_auto_sdr.output.csv_staging import csv_bundle_size

            # Calculate total file size
            total_size = 0
            for file_path in output_files:
                try:
                    if os.path.isdir(file_path):
                        # A CSV folder can still hold files of an earlier run, so count this bundle only.
                        total_size += csv_bundle_size(file_path)
                    else:
                        total_size += os.path.getsize(file_path)
                except (OSError, ValueError, KeyError):  # noqa: S110 - the size is only shown to the user
                    # A file whose size cannot be read is left out of the total. The
                    # total size is only shown to the user and must not fail the run.
                    pass

            # Collect inventory statistics for result
            segments_count = 0
            segments_high_complexity = 0
            calculated_metrics_count = 0
            calculated_metrics_high_complexity = 0
            derived_fields_count = 0
            derived_fields_high_complexity = 0

            if segments_inventory_obj:
                seg_summary = segments_inventory_obj.get_summary()
                segments_count = seg_summary.get("total_segments", 0)
                segments_high_complexity = seg_summary.get("complexity", {}).get("high_complexity_count", 0)

            if calculated_inventory_obj:
                calc_summary = calculated_inventory_obj.get_summary()
                calculated_metrics_count = calc_summary.get("total_calculated_metrics", 0)
                calculated_metrics_high_complexity = calc_summary.get("complexity", {}).get("high_complexity_count", 0)

            if derived_inventory_obj:
                derived_summary = derived_inventory_obj.get_summary()
                derived_fields_count = derived_summary.get("total_derived_fields", 0)
                derived_fields_high_complexity = derived_summary.get("complexity", {}).get("high_complexity_count", 0)

            return _finalize_result(
                data_view_name=dv_name,
                success=True,
                duration=duration,
                metrics_count=len(metrics),
                dimensions_count=len(dimensions),
                dq_issues_count=len(dq_issues),
                dq_issues=dq_issues,
                dq_severity_counts=severity_counts,
                output_file=primary_output_file,
                output_files=normalized_output_files,
                file_size_bytes=total_size,
                segments_count=segments_count,
                segments_high_complexity=segments_high_complexity,
                calculated_metrics_count=calculated_metrics_count,
                calculated_metrics_high_complexity=calculated_metrics_high_complexity,
                derived_fields_count=derived_fields_count,
                derived_fields_high_complexity=derived_fields_high_complexity,
                inventory_statuses={
                    key: status
                    for key, status in inventory_statuses.items()
                    if status != INVENTORY_STATUS_NOT_REQUESTED
                },
                unread_components=sorted(unread),
            )

        except PermissionError as e:
            # output_path is the default Excel name; the exception names the file that actually failed.
            logger.critical(
                "Permission denied writing to %s. File may be open in another program.",
                e.filename or output_path,
            )
            logger.critical("Please close the file and try again.")
            logger.info("=" * BANNER_WIDTH)
            logger.info("EXECUTION FAILED")
            logger.info("=" * BANNER_WIDTH)
            logger.info("Data View: %s (%s)", dv_name, data_view_id)
            logger.info("Error: Permission denied")
            logger.info("Duration: %.2fs", time.perf_counter() - start_time)
            logger.info("=" * BANNER_WIDTH)
            flush_logging_handlers(logger)
            return _finalize_result(
                data_view_name=dv_name,
                success=False,
                error_message=f"Permission denied: {e!s}",
                failure_code=FAILURE_CODE_OUTPUT_PERMISSION_DENIED,
                failure_reason="output_permission_denied",
            )
        except (OutputError, XlsxWriterException, OSError, KeyError, TypeError, ValueError) as e:
            logger.critical("Failed to generate output file: %s", error_text(e))
            logger.exception("Full exception details:")
            logger.info("=" * BANNER_WIDTH)
            logger.info("EXECUTION FAILED")
            logger.info("=" * BANNER_WIDTH)
            logger.info("Data View: %s (%s)", dv_name, data_view_id)
            logger.info("Error: %s", error_text(e))
            logger.info("Duration: %.2fs", time.perf_counter() - start_time)
            logger.info("=" * BANNER_WIDTH)
            flush_logging_handlers(logger)
            return _finalize_result(
                data_view_name=dv_name,
                success=False,
                error_message=error_text(e),
                failure_code=FAILURE_CODE_OUTPUT_WRITE_FAILED,
                failure_reason=f"output_write_failed:{type(e).__name__}",
            )

    except Exception as e:  # Intentional: top-level processing boundary for API + runtime errors
        logger.critical("Unexpected error processing data view %s: %s", data_view_id, error_text(e))
        logger.exception("Full exception details:")
        logger.info("=" * BANNER_WIDTH)
        logger.info("EXECUTION FAILED")
        logger.info("=" * BANNER_WIDTH)
        logger.info("Data View ID: %s", data_view_id)
        logger.info("Error: %s", error_text(e))
        logger.info("Duration: %.2fs", time.perf_counter() - start_time)
        logger.info("=" * BANNER_WIDTH)
        flush_logging_handlers(logger)
        return _finalize_result(
            data_view_name="Unknown",
            success=False,
            error_message=error_text(e),
            failure_code=FAILURE_CODE_UNEXPECTED_RUNTIME_ERROR,
            failure_reason=f"unexpected_runtime_error:{type(e).__name__}",
        )


# ==================== WORKER FUNCTION FOR MULTIPROCESSING ====================


def process_single_dataview_worker(args: WorkerArgs) -> ProcessingResult:
    """Worker function for multiprocessing."""
    from cja_auto_sdr.pipeline.workers import process_single_dataview_worker as _impl

    return _impl(args)


# ==================== BATCH PROCESSOR CLASS ====================


from cja_auto_sdr.pipeline.batch import BatchProcessor

# ==================== DRY-RUN MODE ====================


def run_dry_run(
    data_views: list[str],
    config_file: str,
    logger: AnyLogger,
    profile: str | None = None,
    unresolved_names: list[str] | None = None,
) -> bool:
    """
    Validate configuration and connectivity without generating reports.

    Performs the following checks:
    1. Credential validation (profile, environment variables, or config file)
    2. CJA API connection test
    3. Data view accessibility verification

    Args:
        data_views: List of data view IDs to validate
        config_file: Path to configuration file
        logger: Logger instance
        profile: Optional profile name to use for credentials
        unresolved_names: Data view names that matched nothing; counted as invalid

    Returns:
        True if all validations pass, False otherwise
    """
    print()
    print("=" * BANNER_WIDTH)
    print("DRY-RUN MODE - Validating configuration and connectivity")
    print("=" * BANNER_WIDTH)
    print()

    all_passed = True

    def _dry_run_error_text(error: Exception) -> str:
        """Return a stable non-empty error string for user-facing dry-run output."""
        text = redact_text(error_text(error).strip())
        return text or error.__class__.__name__

    def _fail_dry_run_api_connection(error: Exception) -> bool:
        """Print a consistent step-[2/3] API probe failure and stop the dry-run."""
        summary = api_connection_error_summary(error) or _dry_run_error_text(error)
        print(f"  ✗ API connection failed: {summary}")
        _print_api_hint(error, file=sys.stdout)
        print()
        print("=" * BANNER_WIDTH)
        print("DRY-RUN FAILED - Cannot connect to CJA API")
        print("=" * BANNER_WIDTH)
        return False

    def _print_dry_run_data_view_error(error: Exception, *, context: str | None = None) -> None:
        """Print a consistent per-data-view validation error and optional remediation hint."""
        summary = api_connection_error_summary(error, context=context) or _dry_run_error_text(error)
        print(f"  ✗ {dv_id}: Error - {summary}")
        _print_api_hint(error, file=sys.stdout, context=context)

    # Step 1: Validate credentials
    print("[1/3] Validating credentials...")
    try:
        _, resolved_source = CredentialResolver(logger).resolve(
            profile=resolve_active_profile(profile),
            config_file=config_file,
        )
        if resolved_source.startswith("profile:"):
            display_source = f"Profile: {resolved_source.split(':', 1)[1]}"
        elif resolved_source == "environment":
            display_source = "Environment variables"
        elif resolved_source == "dotenv":
            display_source = f".env file: {os.path.abspath('.env')}"
        elif resolved_source.startswith("config:"):
            display_source = f"Config file: {os.path.abspath(config_file)}"
        else:
            display_source = resolved_source
        print(f"  ✓ Credentials valid ({display_source})")
    except CredentialSourceError as e:
        if e.reason == "Profile directory not found":
            print(f"  ✗ Profile '{resolve_active_profile(profile)}' not found")
        else:
            print(f"  ✗ {e.message}")
            if e.reason:
                print(f"    {e.reason}")
        all_passed = False

    if not all_passed:
        print()
        print("=" * BANNER_WIDTH)
        print("DRY-RUN FAILED - Fix configuration issues before proceeding")
        print("=" * BANNER_WIDTH)
        return False

    # Step 2: Test CJA connection
    print()
    print("[2/3] Testing CJA API connection...")
    try:
        success, source, _ = configure_cjapy(profile=profile, config_file=config_file, logger=logger)
        if not success:
            print(f"  ✗ Credential configuration failed: {source}")
            print()
            print("=" * BANNER_WIDTH)
            print("DRY-RUN FAILED - Cannot configure credentials")
            print("=" * BANNER_WIDTH)
            return False
        cja = cjapy.CJA()

        # Test API with getDataViews call (with retry for transient errors)
        available_dvs = make_api_call_with_retry(
            partial(list_data_views, cja),
            logger=logger,
            operation_name="getDataViews (dry-run)",
        )
        if isinstance(available_dvs, (list, tuple, pd.DataFrame)):
            dv_count = len(available_dvs)
            print("  ✓ API connection successful")
            print(f"  ✓ Found {dv_count} accessible data view(s)")
        elif available_dvs is None:
            print("  ⚠ API connection returned None - may be unstable")
        else:
            detail = _describe_unexpected_probe_payload(available_dvs)
            print(f"  ⚠ API connection returned unexpected payload ({detail})")
    except (KeyboardInterrupt, SystemExit):
        print()
        print(ConsoleColors.warning("Dry-run cancelled."))
        raise
    except RECOVERABLE_CONFIG_API_EXCEPTIONS as e:
        return _fail_dry_run_api_connection(e)
    except Exception as e:  # Residual non-API failures (e.g. cjapy internals)
        if isinstance(e, SystemError):
            raise
        logger.debug("Unexpected dry-run API connection failure", exc_info=True)
        return _fail_dry_run_api_connection(e)

    # Step 3: Validate each data view
    print()
    print(f"[3/3] Validating {len(data_views)} data view(s)...")

    valid_count = 0
    invalid_count = 0
    total_metrics = 0
    total_dimensions = 0
    uncounted: list[str] = []
    dv_details = []

    for dv_id in data_views:
        # Try to get data view info (with retry for transient errors)
        try:
            raw_dv_info = make_api_call_with_retry(
                partial(cja.getDataView, dv_id),
                logger=logger,
                operation_name=f"getDataView({dv_id})",
            )
            dv_info, lookup_failure_reason, lookup_raw_type = _coerce_valid_dataview_lookup_payload(
                raw_dv_info,
                data_view_id=dv_id,
            )
        except (KeyboardInterrupt, SystemExit):
            print()
            print(ConsoleColors.warning("Validation cancelled."))
            raise
        except RECOVERABLE_CONFIG_API_EXCEPTIONS as e:
            _print_dry_run_data_view_error(e, context="data_view_lookup")
            invalid_count += 1
            all_passed = False
            continue
        except Exception as e:  # Residual non-API failures (e.g. cjapy internals)
            if isinstance(e, SystemError):
                raise
            logger.debug(f"Unexpected dry-run validation error for {dv_id}: {error_text(e)}", exc_info=True)
            _print_dry_run_data_view_error(e, context="data_view_lookup")
            invalid_count += 1
            all_passed = False
            continue

        if dv_info is None:
            if is_service_failure_payload(raw_dv_info):
                print(f"  ✗ {dv_id}: Could not be read: {payload_error_text(raw_dv_info)}")
            else:
                print(f"  ✗ {dv_id}: Not found or no access")
            print(f"      Lookup validation failed: {lookup_failure_reason}")
            logger.debug(
                "Dry-run rejected lookup payload for %s: reason=%s raw_type=%s",
                dv_id,
                lookup_failure_reason,
                lookup_raw_type,
            )
            invalid_count += 1
            all_passed = False
            continue

        dv_name = _display_data_view_name(dv_info.get("name"))

        try:
            # Fetch component counts for predictions.
            metrics_count = _count_component_items_for_fetch_spec_with_retry(
                cja,
                dv_id,
                _METRICS_COMPONENT_FETCH_SPEC,
                logger=logger,
                fallback_value="N/A",
            )
            dimensions_count = _count_component_items_for_fetch_spec_with_retry(
                cja,
                dv_id,
                _DIMENSIONS_COMPONENT_FETCH_SPEC,
                logger=logger,
                fallback_value="N/A",
            )
        except RECOVERABLE_CONFIG_API_EXCEPTIONS as e:
            _print_dry_run_data_view_error(e)
            invalid_count += 1
            all_passed = False
            continue
        except Exception as e:  # Residual non-API failures (e.g. cjapy internals)
            if isinstance(e, SystemError):
                raise
            logger.debug(f"Unexpected dry-run component validation error for {dv_id}: {error_text(e)}", exc_info=True)
            _print_dry_run_data_view_error(e)
            invalid_count += 1
            all_passed = False
            continue

        if isinstance(metrics_count, int):
            total_metrics += metrics_count
        if isinstance(dimensions_count, int):
            total_dimensions += dimensions_count
        if not (isinstance(metrics_count, int) and isinstance(dimensions_count, int)):
            uncounted.append(dv_id)
        dv_details.append(
            {"id": dv_id, "name": dv_name, "metrics": metrics_count, "dimensions": dimensions_count},
        )

        print(f"  ✓ {dv_id}: {dv_name}")
        print(f"      Components: {metrics_count} metrics, {dimensions_count} dimensions")
        valid_count += 1

    for unresolved_name in unresolved_names or []:
        print(f"  ✗ {unresolved_name}: data view name not found")
        invalid_count += 1
        all_passed = False

    # Calculate time estimates
    # Rough estimate: ~0.01s per component with validation, ~0.005s without, plus per-view API overhead
    total_components = total_metrics + total_dimensions
    est_time_with_validation = total_components * 0.01 + len(data_views) * 2  # API overhead per view
    est_time_skip_validation = total_components * 0.005 + len(data_views) * 1.5

    # Summary
    print()
    print("=" * BANNER_WIDTH)
    print("DRY-RUN SUMMARY")
    print("=" * BANNER_WIDTH)
    print("  Configuration: ✓ Valid")
    print("  API Connection: ✓ Connected")
    print(f"  Data Views: {valid_count} valid, {invalid_count} invalid")
    print()

    if uncounted:
        print(
            ConsoleColors.warning(
                f"  ⚠ Components of {', '.join(uncounted)} could not be read, and a report run needs them."
            )
        )
        print()

    if valid_count > 0:
        print("  Predictions:")
        if uncounted:
            print("    Total components: unknown, because some could not be read")
        else:
            print(f"    Total components: {total_metrics} metrics + {total_dimensions} dimensions = {total_components}")
        print(f"    Est. time (with validation): ~{est_time_with_validation:.0f}s")
        print(f"    Est. time (--skip-validation): ~{est_time_skip_validation:.0f}s")
        print()

    if all_passed:
        if uncounted:
            print("⚠ The data views are accessible, but some components could not be read")
        else:
            print("✓ All validations passed - ready to generate reports")
        print()
        print("Run without --dry-run to generate SDR reports:")
        print(f"  cja_auto_sdr {' '.join(data_views)}")
    else:
        print("✗ Some validations failed - please fix issues before proceeding")

    print("=" * BANNER_WIDTH)

    return all_passed


# ==================== COMMAND-LINE INTERFACE ====================
# Canonical implementation lives in ``cli.parser``; re-exported here for
# backwards compatibility with code that imports from ``generator``.

from cja_auto_sdr.cli.parser import (
    _bounded_float,
    _safe_env_number,
    parse_arguments,
)

# ==================== DATA VIEW NAME RESOLUTION ====================


def is_data_view_id(identifier: str) -> bool:
    """
    Check if a string is a data view ID (starts with 'dv_')

    Args:
        identifier: String to check

    Returns:
        True if identifier is a data view ID, False if it's a name
    """
    return identifier.startswith("dv_")


def levenshtein_distance(s1: str, s2: str) -> int:
    """
    Calculate the Levenshtein (edit) distance between two strings.

    This is used to find similar data view names when exact match fails.

    Args:
        s1: First string
        s2: Second string

    Returns:
        The minimum number of single-character edits needed to transform s1 into s2
    """
    if len(s1) < len(s2):
        return levenshtein_distance(s2, s1)

    if not s2:
        return len(s1)

    previous_row = list(range(len(s2) + 1))
    for i, c1 in enumerate(s1):
        current_row = [i + 1]
        for j, c2 in enumerate(s2):
            # j+1 instead of j since previous_row and current_row are one character longer
            insertions = previous_row[j + 1] + 1
            deletions = current_row[j] + 1
            substitutions = previous_row[j] + (c1 != c2)
            current_row.append(min(insertions, deletions, substitutions))
        previous_row = current_row

    return previous_row[-1]


def find_similar_names(
    target: str,
    available_names: list[str],
    max_suggestions: int = 3,
    max_distance: int | None = None,
) -> list[tuple[str, int]]:
    """
    Find names similar to the target using Levenshtein distance.

    Args:
        target: The name to find matches for
        available_names: List of available names to search
        max_suggestions: Maximum number of suggestions to return
        max_distance: Maximum edit distance to consider (default: half of target length + 2)

    Returns:
        List of (name, distance) tuples, sorted by distance (closest first)
    """
    if max_distance is None:
        max_distance = len(target) // 2 + 2

    # Calculate distances
    suggestions = []
    target_lower = target.lower()

    for name in available_names:
        # Check exact case-insensitive match first
        if name.lower() == target_lower:
            suggestions.append((name, 0))
            continue

        # Calculate distance
        distance = levenshtein_distance(target_lower, name.lower())
        if distance <= max_distance:
            suggestions.append((name, distance))

    # Sort by distance and return top matches
    suggestions.sort(key=lambda x: (x[1], x[0]))
    return suggestions[:max_suggestions]


# ==================== DATA VIEW CACHE ====================


class DataViewCache:
    """
    Thread-safe cache for data view listings to avoid repeated API calls.

    The cache has a configurable TTL and is automatically invalidated after
    the TTL expires. This is useful when performing multiple diff operations
    in the same session.
    """

    _instance: DataViewCache | None = None
    _lock = threading.Lock()
    _initialized: bool

    def __new__(cls) -> DataViewCache:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    instance = super().__new__(cls)
                    instance._initialized = False
                    cls._instance = instance
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._cache: dict[str, tuple[list[DataViewPayload], float]] = {}
        self._ttl_seconds = 300  # 5 minute default TTL
        self._initialized = True

    def get(self, cache_key: str) -> list[DataViewPayload] | None:
        """
        Get cached data views for a context key.

        Args:
            cache_key: Cache key representing the credential/config context

        Returns:
            List of data view dicts if cached and not expired, None otherwise
        """
        with self._lock:
            if cache_key in self._cache:
                data, timestamp = self._cache[cache_key]
                if time.monotonic() - timestamp < self._ttl_seconds:
                    return data
                # Expired - remove from cache
                del self._cache[cache_key]
            return None

    def set(self, cache_key: str, data: list[DataViewPayload]) -> None:
        """
        Cache data views for a context key.

        Args:
            cache_key: Cache key representing the credential/config context
            data: List of data view dicts to cache
        """
        with self._lock:
            self._cache[cache_key] = (data, time.monotonic())

    def clear(self) -> None:
        """Clear all cached data."""
        with self._lock:
            self._cache.clear()

    def set_ttl(self, seconds: int) -> None:
        """Set the cache TTL in seconds."""
        with self._lock:
            self._ttl_seconds = seconds


# Global cache instance
_data_view_cache = DataViewCache()


def _build_data_view_cache_key(
    config_file: str,
    credential_source: str,
    credentials: dict[str, str] | None = None,
    profile: str | None = None,
) -> str:
    """Build a stable cache key for data-view listings.

    Includes credential context so multiple profiles/credential sources using
    the same config path do not share stale cache entries.
    """
    expanded_config_path = Path(config_file).expanduser()
    try:
        config_path = str(expanded_config_path.resolve())
    except OSError:
        config_path = str(expanded_config_path)

    normalized_credentials: dict[str, str] = {}
    if credentials:
        normalized_credentials = {
            key: str(value).strip() for key, value in credentials.items() if value is not None and str(value).strip()
        }
    credentials_fingerprint = hashlib.sha256(
        dumps_json(normalized_credentials, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8"),
    ).hexdigest()

    return "|".join(
        [
            config_path,
            str(profile or ""),
            str(credential_source or ""),
            credentials_fingerprint,
        ],
    )


def get_cached_data_views(cja: cjapy.CJA, cache_key: str, logger: AnyLogger) -> list[DataViewPayload]:
    """
    Get data views with caching support.

    Args:
        cja: CJA API instance
        cache_key: Cache key for the current credential/config context
        logger: Logger instance

    Returns:
        List of data view dicts
    """
    # Check cache first
    cached = _data_view_cache.get(cache_key)
    if cached is not None:
        logger.debug(f"Using cached data views ({len(cached)} entries)")
        return cached

    # Fetch from API
    logger.debug("Fetching data views from API (cache miss)")
    available_dvs = list_data_views(cja)

    if available_dvs is None:
        return []
    normalized_dvs = _normalize_dataview_listing_payload_or_raise(
        available_dvs,
        operation="getDataViews (cache fill)",
    )

    # Cache the result
    _data_view_cache.set(cache_key, normalized_dvs)
    logger.debug(f"Cached {len(normalized_dvs)} data views")

    return normalized_dvs


def prompt_for_selection(options: list[tuple[str, str]], prompt_text: str) -> str | None:
    from cja_auto_sdr.cli.interactive import prompt_for_selection as _impl

    return _impl(options, prompt_text)


@dataclass(frozen=True)
class NameResolutionDiagnostics:
    """Diagnostic metadata captured during data view name resolution."""

    error_type: str | None = None
    error_message: str | None = None
    resolved_name_by_id: dict[str, str] = field(default_factory=dict)


NameResolutionResult: TypeAlias = tuple[list[str], dict[str, list[str]]]
NameResolutionResultWithDiagnostics: TypeAlias = tuple[list[str], dict[str, list[str]], NameResolutionDiagnostics]


def _build_name_resolution_result(
    resolved_ids: list[str],
    name_to_ids_map: dict[str, list[str]],
    diagnostics: NameResolutionDiagnostics,
    *,
    include_diagnostics: bool,
) -> NameResolutionResult | NameResolutionResultWithDiagnostics:
    from cja_auto_sdr.cli.commands.stats import _build_name_resolution_result as _impl

    return _impl(
        resolved_ids=resolved_ids,
        name_to_ids_map=name_to_ids_map,
        diagnostics=diagnostics,
        include_diagnostics=include_diagnostics,
    )


def _coerce_name_resolution_result(
    result: NameResolutionResult | NameResolutionResultWithDiagnostics,
) -> NameResolutionResultWithDiagnostics:
    from cja_auto_sdr.cli.commands.stats import _coerce_name_resolution_result as _impl

    return _impl(result)


def _build_inspection_name_resolution_logger() -> logging.Logger:
    from cja_auto_sdr.cli.commands.stats import _build_inspection_name_resolution_logger as _impl

    return _impl()


@overload
def resolve_data_view_names(
    identifiers: list[str],
    config_file: str = ...,
    logger: AnyLogger | None = ...,
    suggest_similar: bool = ...,
    profile: str | None = ...,
    match_mode: str = ...,
    include_diagnostics: Literal[False] = ...,
    emit_api_hints: bool = ...,
) -> NameResolutionResult: ...
@overload
def resolve_data_view_names(
    identifiers: list[str],
    config_file: str = ...,
    logger: AnyLogger | None = ...,
    suggest_similar: bool = ...,
    profile: str | None = ...,
    match_mode: str = ...,
    *,
    include_diagnostics: Literal[True],
    emit_api_hints: bool = ...,
) -> NameResolutionResultWithDiagnostics: ...
@overload
def resolve_data_view_names(
    identifiers: list[str],
    config_file: str = ...,
    logger: AnyLogger | None = ...,
    suggest_similar: bool = ...,
    profile: str | None = ...,
    match_mode: str = ...,
    include_diagnostics: bool = ...,
    emit_api_hints: bool = ...,
) -> NameResolutionResult | NameResolutionResultWithDiagnostics: ...
def resolve_data_view_names(
    identifiers: list[str],
    config_file: str = "config.json",
    logger: AnyLogger | None = None,
    suggest_similar: bool = True,
    profile: str | None = None,
    match_mode: str = "exact",
    include_diagnostics: bool = False,
    emit_api_hints: bool = True,
) -> NameResolutionResult | NameResolutionResultWithDiagnostics:
    from cja_auto_sdr.cli.commands.stats import resolve_data_view_names as _impl

    return _impl(
        identifiers=identifiers,
        config_file=config_file,
        logger=logger,
        suggest_similar=suggest_similar,
        profile=profile,
        match_mode=match_mode,
        include_diagnostics=include_diagnostics,
        emit_api_hints=emit_api_hints,
    )


# ==================== LIST HELPERS ====================


def _preflight_output_file(output_file: str | None, is_stdout: bool) -> None:
    """Exit with an error if ``output_file`` cannot be written (call before destructive work)."""
    if is_stdout or not output_file:
        return
    if os.path.isdir(output_file):
        _exit_error(f"Cannot write output to '{output_file}': path is a directory", "output_error")
    if not os.path.exists(output_file):
        accessible, _, reason, folder = _check_output_dir_access(Path(output_file).parent)
        if not accessible:
            problem = {
                "not_directory": "the parent path is not a directory",
                "parent_not_directory": f"{folder} is not a directory",
                "parent_not_writable": f"{folder} is not writable",
            }.get(reason, "the folder is not writable")
            _exit_error(f"Cannot write output to '{output_file}': {problem}", "output_error")


def _warn_output_ignored(output_file: str | None, *, scope: str, hint: str) -> None:
    """Warn on stderr when ``--output FILE`` is given to a mode that never writes it."""
    if not output_file or output_file in ("-", "stdout"):
        return
    print(
        ConsoleColors.warning(f"Warning: --output is ignored {scope}; {hint}."),
        file=sys.stderr,
    )


def _emit_output_or_exit(data: str, output_file: str | None, is_stdout: bool) -> None:
    """Call ``_emit_output`` and turn an ``OSError`` into a clean error exit."""
    try:
        _emit_output(data, output_file, is_stdout)
    except OSError as e:
        _exit_error(f"Failed to write output to '{output_file}': {e}", "output_error")


def _print_to_stdout(text: str) -> None:
    """Print *text*, and exit 1 with no message when the reader has closed the pipe."""
    print_document(text)


def _emit_output(data: str, output_file: str | None, is_stdout: bool) -> None:
    """Emit output data to a file, stdout pipe, or the console.

    When output_file is None (no --output flag), falls through to print().
    When writing to a TTY and the output exceeds the terminal height,
    the text is piped through the system pager (``$PAGER``, defaulting
    to ``less -R``).
    """
    if output_file and not is_stdout:
        write_text_atomic_compatible(output_file, data)
    else:
        text = data.rstrip("\n")
        # Use a pager when output is longer than the terminal and stdout
        # is an interactive TTY (not a pipe / redirect).
        if not is_stdout and sys.stdout.isatty():
            line_count = text.count("\n") + 1
            try:
                term_height = os.get_terminal_size().lines
            except OSError:
                term_height = 0
            if term_height and line_count > term_height:
                pager_raw = os.environ.get("PAGER", "less")
                try:
                    pager_cmd = shlex.split(pager_raw)
                except ValueError:
                    pager_cmd = []
                if not pager_cmd:
                    pager_cmd = ["less"]

                pager_exec = pager_cmd[0]
                if shutil.which(pager_exec):
                    launch_cmd = [*pager_cmd]
                    if os.path.basename(pager_exec) == "less" and "-R" not in launch_cmd[1:]:
                        launch_cmd.append("-R")
                    try:
                        proc = subprocess.Popen(
                            launch_cmd,
                            stdin=subprocess.PIPE,
                        )
                        # No timeout: the reader decides when to quit, and a killed pager
                        # leaves the terminal without echo.
                        proc.communicate(text.encode("utf-8"))
                        return
                    except OSError:  # noqa: S110 - without a pager the text is printed below
                        pass
                    # pager unavailable — fall through to plain print
        _print_to_stdout(text)


# ==================== SHARED OUTPUT FORMATTERS ====================


def _format_as_json(payload: dict[str, Any], *, contract_label: str = "Output") -> str:
    """Format a result dict as indented JSON with strict contract checks."""
    try:
        return dumps_json(payload, indent=2, reject_non_finite=True)
    except ValueError as exc:
        raise OutputContractError(
            f"{contract_label} contains non-JSON-compliant values",
        ) from exc


def _format_as_csv(columns: list[str], rows: Sequence[Mapping[str, object]]) -> str:
    """Format discovery rows as CSV with the given column headers."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([row.get(col, "") for col in columns])
    return buf.getvalue()


def _format_as_table(
    header_line: str,
    items: Sequence[Mapping[str, object]],
    columns: list[str],
    col_labels: list[str] | None = None,
) -> str:
    """Format discovery items as an aligned text table.

    Args:
        header_line: Summary line (e.g. "Found 5 accessible data view(s):").
        items: List of dicts, one per row.
        columns: Dict keys to include, in order.
        col_labels: Display labels for each column (defaults to title-cased keys).

    Returns:
        Formatted table string with leading/trailing blank lines.
    """
    labels = col_labels or [c.replace("_", " ").title() for c in columns]
    widths = [
        max(len(lbl), max((len(str(item.get(col, ""))) for item in items), default=0)) + 2
        for col, lbl in zip(columns, labels, strict=True)
    ]
    # Constrain total width to terminal so the last column wraps instead of overflowing
    term_width = shutil.get_terminal_size().columns
    if sum(widths) > term_width and len(widths) > 1:
        other_width = sum(widths[:-1])
        if other_width < term_width:
            widths[-1] = max(term_width - other_width, len(labels[-1]) + 2, 20)
    lines: list[str] = ["", header_line, ""]
    lines.append("".join(f"{lbl:<{w}}" for lbl, w in zip(labels, widths, strict=True)))
    lines.append("-" * min(sum(widths), term_width))
    for item in items:
        cells = [str(item.get(col, "")) for col in columns]
        last_text_w = widths[-1] - 2
        if len(cells[-1]) > last_text_w > 0:
            wrapped = textwrap.wrap(cells[-1], width=last_text_w) or [""]
            prefix = "".join(f"{cells[i]:<{widths[i]}}" for i in range(len(columns) - 1))
            lines.append(prefix + wrapped[0])
            indent = " " * sum(widths[:-1])
            lines.extend(indent + cont for cont in wrapped[1:])
        else:
            lines.append("".join(f"{item.get(col, '')!s:<{w}}" for col, w in zip(columns, widths, strict=True)))
    lines.append("")
    return "\n".join(lines)


# Discovery internals — canonical implementation in cli/commands/discovery.py
from cja_auto_sdr.cli.commands.discovery import (
    _CALCULATED_METRICS_COMPONENT_FETCH_SPEC,
    _DIMENSIONS_COMPONENT_FETCH_SPEC,
    _METRICS_COMPONENT_FETCH_SPEC,
    _SEGMENTS_COMPONENT_FETCH_SPEC,
    RECOVERABLE_OPTIONAL_COMPONENT_COUNT_EXCEPTIONS,
    DiscoveryArgumentError,
    DiscoveryNotFoundError,
    DiscoveryOutputContractError,
    OutputContractError,
    _apply_discovery_filters_and_sort,
    _approved_display,
    _build_calculated_metric_display_row,
    _build_segment_display_row,
    _coerce_valid_dataview_lookup_payload,
    _ComponentFetchSpec,
    _count_component_items_for_fetch_spec,
    _count_component_items_for_fetch_spec_with_retry,
    _emit_discovery_error,
    _emit_json_output,
    _extract_connections_list,
    _extract_dataset_info,
    _extract_owner_name,
    _fetch_calculated_metrics_list,
    _fetch_component_payload,
    _fetch_connections,
    _fetch_datasets,
    _fetch_dataview_lookup_payload,
    _fetch_dataviews,
    _fetch_describe_dataview,
    _fetch_metrics_list,
    _is_machine_readable_output,
    _is_missing_sort_value,
    _normalize_component_records_or_raise,
    _normalize_optional_component_int,
    _normalize_optional_text,
    _require_accessible_dataview,
    _resolve_dataview_name,
    _resolve_discovery_output_format,
    _tags_display,
    _to_numeric_sort_value,
    _to_searchable_text,
)
from cja_auto_sdr.core.exceptions import error_text

if TYPE_CHECKING:
    from cja_auto_sdr.cli.commands.stats import StatsRow
    from cja_auto_sdr.core.api_types import DataViewPayload
    from cja_auto_sdr.core.json_io import JsonValue
    from cja_auto_sdr.core.logging import AnyLogger
    from cja_auto_sdr.inventory.calculated_metrics import CalculatedMetricsInventory
    from cja_auto_sdr.inventory.derived_fields import DerivedFieldInventory
    from cja_auto_sdr.inventory.segments import SegmentsInventory
    from cja_auto_sdr.org.snapshot_utils import ExclusionReason, RecordedExclusionReason, SimilarityExclusionReason


def _run_list_command(
    banner_text: str,
    command_name: str,
    fetch_and_format: Callable[..., Any],
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    validate_inputs: Callable[[], None] | None = None,
    quiet: bool = False,
) -> bool:
    """Shared boilerplate for list-* discovery commands."""
    from cja_auto_sdr.cli.commands.list import _run_list_command as _impl

    return _impl(
        banner_text=banner_text,
        command_name=command_name,
        fetch_and_format=fetch_and_format,
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        validate_inputs=validate_inputs,
    )


# ==================== LIST DATA VIEWS ====================


def list_dataviews(
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    filter_pattern: str | None = None,
    exclude_pattern: str | None = None,
    limit: int | None = None,
    sort_expression: str | None = None,
    quiet: bool = False,
) -> bool:
    """List all accessible data views and exit."""
    from cja_auto_sdr.cli.commands.list import list_dataviews as _impl

    return _impl(
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        filter_pattern=filter_pattern,
        exclude_pattern=exclude_pattern,
        limit=limit,
        sort_expression=sort_expression,
    )


# ==================== DESCRIBE DATA VIEW ====================


def _normalize_single_dataview_payload(raw_dv: object) -> dict[str, Any] | None:
    """Normalize getDataView payloads to one dict row when possible."""
    if raw_dv is None:
        return None
    if isinstance(raw_dv, pd.DataFrame):
        if raw_dv.empty:
            return None
        records = frame_records(raw_dv)
        if not records:
            return None
        first_record = records[0]
        return first_record if isinstance(first_record, dict) else None
    return raw_dv if isinstance(raw_dv, dict) else None


def _coerce_http_status_code(value: object) -> int | None:
    """Compatibility wrapper for centralized HTTP status-code coercion."""
    return _coerce_http_status_code_core(value)


def _iter_error_chain_nodes(error: Exception) -> list[Any]:
    """Compatibility wrapper for centralized nested exception traversal."""
    return _iter_error_chain_nodes_core(error)


def _extract_http_status_codes(error: Exception) -> set[int]:
    """Compatibility wrapper for centralized HTTP status extraction."""
    return _extract_http_status_codes_core(error)


def _is_inaccessible_dataview_lookup_error(error: Exception) -> bool:
    """Compatibility wrapper for centralized dataview lookup classification."""
    return _is_inaccessible_dataview_lookup_error_core(error)


def describe_dataview(
    data_view_id: str,
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    quiet: bool = False,
) -> bool:
    """Describe a single data view with component counts and exit."""
    from cja_auto_sdr.cli.commands.list import describe_dataview as _impl

    return _impl(
        data_view_id=data_view_id,
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
    )


# ==================== LIST METRICS ====================


def list_metrics(
    data_view_id: str,
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    data_view_name: str | None = None,
    filter_pattern: str | None = None,
    exclude_pattern: str | None = None,
    limit: int | None = None,
    sort_expression: str | None = None,
    quiet: bool = False,
) -> bool:
    """List all metrics for a given data view."""
    from cja_auto_sdr.cli.commands.list import list_metrics as _impl

    return _impl(
        data_view_id=data_view_id,
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        data_view_name=data_view_name,
        filter_pattern=filter_pattern,
        exclude_pattern=exclude_pattern,
        limit=limit,
        sort_expression=sort_expression,
    )


# ==================== LIST DIMENSIONS ====================


def list_dimensions(
    data_view_id: str,
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    data_view_name: str | None = None,
    filter_pattern: str | None = None,
    exclude_pattern: str | None = None,
    limit: int | None = None,
    sort_expression: str | None = None,
    quiet: bool = False,
) -> bool:
    """List all dimensions for a given data view."""
    from cja_auto_sdr.cli.commands.list import list_dimensions as _impl

    return _impl(
        data_view_id=data_view_id,
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        data_view_name=data_view_name,
        filter_pattern=filter_pattern,
        exclude_pattern=exclude_pattern,
        limit=limit,
        sort_expression=sort_expression,
    )


# ==================== LIST SEGMENTS ====================


def list_segments(
    data_view_id: str,
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    data_view_name: str | None = None,
    filter_pattern: str | None = None,
    exclude_pattern: str | None = None,
    limit: int | None = None,
    sort_expression: str | None = None,
    quiet: bool = False,
) -> bool:
    """List all segments (filters) for a given data view."""
    from cja_auto_sdr.cli.commands.list import list_segments as _impl

    return _impl(
        data_view_id=data_view_id,
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        data_view_name=data_view_name,
        filter_pattern=filter_pattern,
        exclude_pattern=exclude_pattern,
        limit=limit,
        sort_expression=sort_expression,
    )


# ==================== LIST CALCULATED METRICS ====================


def list_calculated_metrics(
    data_view_id: str,
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    data_view_name: str | None = None,
    filter_pattern: str | None = None,
    exclude_pattern: str | None = None,
    limit: int | None = None,
    sort_expression: str | None = None,
    quiet: bool = False,
) -> bool:
    """List all calculated metrics for a given data view."""
    from cja_auto_sdr.cli.commands.list import list_calculated_metrics as _impl

    return _impl(
        data_view_id=data_view_id,
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        data_view_name=data_view_name,
        filter_pattern=filter_pattern,
        exclude_pattern=exclude_pattern,
        limit=limit,
        sort_expression=sort_expression,
    )


# ==================== LIST CONNECTIONS ====================


def list_connections(
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    filter_pattern: str | None = None,
    exclude_pattern: str | None = None,
    limit: int | None = None,
    sort_expression: str | None = None,
    quiet: bool = False,
) -> bool:
    """List all accessible connections with their datasets and exit."""
    from cja_auto_sdr.cli.commands.list import list_connections as _impl

    return _impl(
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        filter_pattern=filter_pattern,
        exclude_pattern=exclude_pattern,
        limit=limit,
        sort_expression=sort_expression,
    )


# ==================== LIST DATASETS ====================


def list_datasets(
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    profile: str | None = None,
    filter_pattern: str | None = None,
    exclude_pattern: str | None = None,
    limit: int | None = None,
    sort_expression: str | None = None,
    quiet: bool = False,
) -> bool:
    """List all data views with their backing connections and underlying datasets."""
    from cja_auto_sdr.cli.commands.list import list_datasets as _impl

    return _impl(
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        profile=profile,
        quiet=quiet,
        filter_pattern=filter_pattern,
        exclude_pattern=exclude_pattern,
        limit=limit,
        sort_expression=sort_expression,
    )


# ==================== INTERACTIVE DATA VIEW SELECTION ====================


def interactive_select_dataviews(config_file: str = "config.json", profile: str | None = None) -> list[str]:
    from cja_auto_sdr.cli.interactive import interactive_select_dataviews as _impl

    return _impl(config_file=config_file, profile=profile)


# ==================== INTERACTIVE MODE ====================


@dataclass
# cja-rule: allow CJA022 core/config.py keeps an older public class with other fields
class WizardConfig:
    """Configuration collected from interactive mode"""

    data_view_ids: list[str]
    output_format: str = "excel"
    output_dir: str | None = None
    include_segments: bool = False
    include_calculated: bool = False
    include_derived: bool = False
    inventory_only: bool = False


def interactive_wizard(config_file: str = "config.json", profile: str | None = None) -> WizardConfig | None:
    from cja_auto_sdr.cli.interactive import interactive_wizard as _impl

    return _impl(config_file=config_file, profile=profile)


# ==================== SAMPLE CONFIG GENERATOR ====================


def generate_sample_config(output_path: str = "config.sample.json") -> bool:
    from cja_auto_sdr.cli.commands.config import generate_sample_config as _impl

    return _impl(output_path=output_path)


# ==================== CONFIG STATUS ====================


def _read_config_status_file(config_file: str, logger: AnyLogger) -> tuple[dict[str, Any] | None, str | None]:
    from cja_auto_sdr.cli.commands.config import _read_config_status_file as _impl

    return _impl(config_file=config_file, logger=logger)


def show_config(
    config_file: str = "config.json",
    *,
    profile_flag: str | None = None,
    config_file_given: bool = False,
    output_json: bool = False,
    debug_lines: bool = False,
) -> bool:
    from cja_auto_sdr.cli.commands.show_config import show_config as _impl

    return _impl(
        config_file,
        profile_flag=profile_flag,
        config_file_given=config_file_given,
        output_json=output_json,
        debug_lines=debug_lines,
    )


def show_config_status(config_file: str = "config.json", profile: str | None = None, output_json: bool = False) -> bool:
    from cja_auto_sdr.cli.commands.config import show_config_status as _impl

    return _impl(config_file=config_file, profile=profile, output_json=output_json)


# ==================== VALIDATE CONFIG ====================


def _resolve_output_dir_path(output_dir: str | Path) -> Path:
    from cja_auto_sdr.cli.commands.config import _resolve_output_dir_path as _impl

    return _impl(output_dir)


def _check_output_dir_access(output_dir: str | Path) -> tuple[bool, Path, str, Path | None]:
    from cja_auto_sdr.cli.commands.config import _check_output_dir_access as _impl

    return _impl(output_dir)


def validate_config_only(
    config_file: str = "config.json",
    profile: str | None = None,
    output_dir: str = ".",
) -> bool:
    from cja_auto_sdr.cli.commands.config import validate_config_only as _impl

    return _impl(config_file=config_file, profile=profile, output_dir=output_dir)


# ==================== STATS COMMAND ====================


def _stats_error_row(data_view_id: str, error: Exception) -> StatsRow:
    from cja_auto_sdr.cli.commands.stats import _stats_error_row as _impl

    return _impl(data_view_id, error)


def _require_numeric_component_count_for_stats(
    cja: cjapy.CJA,
    data_view_id: str,
    *,
    fetch_spec: _ComponentFetchSpec,
    component_label: str,
) -> int:
    from cja_auto_sdr.cli.commands.stats import _require_numeric_component_count_for_stats as _impl

    return _impl(cja, data_view_id, fetch_spec=fetch_spec, component_label=component_label)


def _collect_stats_row(cja: cjapy.CJA, data_view_id: str) -> StatsRow:
    from cja_auto_sdr.cli.commands.stats import _collect_stats_row as _impl

    return _impl(cja, data_view_id)


def _collect_stats_row_with_fallback(cja: cjapy.CJA, data_view_id: str, logger: AnyLogger) -> StatsRow:
    from cja_auto_sdr.cli.commands.stats import _collect_stats_row_with_fallback as _impl

    return _impl(cja, data_view_id, logger)


def show_stats(
    data_views: list[str],
    config_file: str = "config.json",
    output_format: str = "table",
    output_file: str | None = None,
    quiet: bool = False,
    profile: str | None = None,
    unresolved_names: list[str] | None = None,
) -> bool:
    from cja_auto_sdr.cli.commands.stats import show_stats as _impl

    extra: dict[str, Any] = {"unresolved_names": unresolved_names} if unresolved_names else {}
    return _impl(
        data_views=data_views,
        config_file=config_file,
        output_format=output_format,
        output_file=output_file,
        quiet=quiet,
        profile=profile,
        **extra,
    )


def compare_org_reports(current: OrgReportResult, previous_path: str) -> OrgReportComparison:
    """Compare current org-report to a previous report for trending analysis (Feature 4).

    Args:
        current: Current OrgReportResult
        previous_path: Path to previous org-report JSON file

    Returns:
        OrgReportComparison with delta information
    """
    # Load previous report
    with open(previous_path, encoding="utf-8") as f:
        prev_data = load_json(f)

    # A legacy baseline without an org ID still compares; a known other org does not.
    prev_org = prev_data.get("org_id") if isinstance(prev_data, dict) else None
    known_orgs = all(isinstance(org, str) and org and org != "unknown" for org in (prev_org, current.org_id))
    if known_orgs and prev_org != current.org_id:
        raise ValueError(
            f"Previous report {previous_path} is from org {prev_org}, but the current report is from org {current.org_id}"
        )

    from cja_auto_sdr.org.snapshot_utils import (
        org_report_snapshot_comparison_input,
    )

    try:
        previous_snapshot = org_report_snapshot_comparison_input(
            prev_data,
            require_history_eligible=False,
            require_comparison_eligible=True,
        )
    except ValueError as exc:
        raise ValueError(f"Previous report {previous_path} is not eligible for comparison: {exc}") from exc

    try:
        current_snapshot = org_report_snapshot_comparison_input(
            build_org_report_json_data(current),
            require_history_eligible=False,
            require_comparison_eligible=True,
        )
    except ValueError as exc:
        raise ValueError(f"Current org-report is not eligible for comparison: {exc}") from exc

    comparison = build_org_report_comparison(
        previous=previous_snapshot,
        current=current_snapshot,
    )
    comparison.warnings.extend(_org_baseline_threshold_warnings(current, prev_data))
    comparison.warnings.extend(_org_baseline_scope_warnings(current, prev_data))
    return comparison


def _org_baseline_threshold_warnings(current: OrgReportResult, prev_data: JsonValue) -> list[str]:
    """Describe thresholds that differ between the baseline JSON and the current run."""
    prev_params = prev_data.get("parameters") if isinstance(prev_data, dict) else None
    if not isinstance(prev_params, dict):
        return []
    warnings: list[str] = []
    for key in ("core_threshold", "core_min_count", "overlap_threshold"):
        if key not in prev_params:
            continue
        before = prev_params[key]
        after = getattr(current.parameters, key, None)
        if isinstance(before, (int, float)) and isinstance(after, (int, float)) and not isinstance(before, bool):
            differs = abs(before - after) > 1e-9
        else:
            differs = before != after
        if differs:
            warnings.append(
                f"Baseline used {key}={before} but this run uses {key}={after}; "
                "core and similarity deltas may not be comparable."
            )
    return warnings


def _org_baseline_scope_warnings(current: OrgReportResult, prev_data: JsonValue) -> list[str]:
    """Describe data view selections that differ between the baseline JSON and the current run."""
    if not isinstance(prev_data, dict):
        return []
    prev_params = prev_data.get("parameters")
    if not isinstance(prev_params, dict):
        return []
    prev_summary = prev_data.get("summary")
    prev_summary = prev_summary if isinstance(prev_summary, dict) else {}
    # A limit at or above the number of available data views did not change the scope.
    prev_total, prev_available = (prev_summary.get(key) for key in ("data_views_total", "total_available_data_views"))
    prev_limit_cut = not (
        isinstance(prev_total, int) and isinstance(prev_available, int) and prev_total >= prev_available
    )
    limit_cut = (bool(prev_params.get("limit")) and prev_limit_cut) or (
        bool(current.parameters.limit) and current.total_data_views < current.total_available_data_views
    )
    warnings: list[str] = []
    for key in ("filter_pattern", "exclude_pattern", "limit"):
        if key not in prev_params or (key == "limit" and not limit_cut):
            continue
        before = prev_params[key] or None
        after = getattr(current.parameters, key, None) or None
        if before != after:
            warnings.append(
                f"Baseline used {key}={before} but this run uses {key}={after}; "
                "data views and components can be listed as added or removed only because the scope differs."
            )
    return warnings


def _org_report_trending_threshold_note(trending: OrgReportTrending) -> str | None:
    """Return a warning when the snapshots of the trending window used different thresholds."""
    differing: list[str] = []
    for key in ("core", "overlap"):
        labels = dict.fromkeys(
            snapshot.threshold_labels[key] for snapshot in trending.snapshots if key in snapshot.threshold_labels
        )
        if len(labels) > 1:
            differing.extend(labels)
    if not differing:
        return None
    return (
        f"Warning: The snapshots in the trending window used different thresholds ({', '.join(differing)}). "
        "Core counts, high-similarity pairs and drift scores can change although no data view changed."
    )


def _org_report_history_exclusion_note(
    history_exclusion_reason: ExclusionReason | RecordedExclusionReason,
    *,
    trending_available: bool,
) -> str:
    """Return a user-facing note for low-fidelity current org-report runs."""
    if history_exclusion_reason == "sampled":
        base_note = "Note: Sampled org reports are excluded from persistent trending history."
    elif history_exclusion_reason == "filtered_scope":
        base_note = (
            "Note: Org reports scoped with --filter, --exclude, or --limit are excluded from persistent "
            "trending history."
        )
    elif history_exclusion_reason == "incomplete_data_views":
        base_note = (
            "Note: Org reports with failed or incomplete data views are excluded from persistent trending history."
        )
    elif history_exclusion_reason in ("invalid_snapshot_payload", "legacy_missing_fidelity_markers"):
        base_note = "Note: This org report has no usable quality markers, so it is excluded from trending history."
    else:
        # mypy reports this line when a new reason has no branch above, because the similarity text would be wrong.
        _similarity: SimilarityExclusionReason | RecordedExclusionReason = history_exclusion_reason
        base_note = "Note: Org reports without full similarity analysis are excluded from persistent trending history."
    if trending_available:
        return f"{base_note} Using eligible cached snapshots only."
    return f"{base_note} Fewer than 2 eligible cached snapshots found — trending skipped."


def _requested_org_report_baseline_path(org_config: OrgReportConfig) -> Path | None:
    """Return the explicitly requested org-report baseline, if any.

    ``--compare-org-report`` serves two roles in the v3.4.0 org-report flow:
    it is both the comparison baseline and an explicit history anchor that should
    be folded into the trending window when trending is enabled. Centralizing the
    path resolution here keeps both features wired to the same source of truth.
    """
    if not org_config.compare_org_report:
        return None
    return Path(org_config.compare_org_report)


def _org_report_trending_preserved_snapshot_paths(
    *,
    snapshot_cache_dir: Path,
    org_id: str,
    trending_window: int,
    saved_snapshot_path: str | Path,
    explicit_history_file: str | Path | None,
    trending: OrgReportTrending | None,
) -> list[str]:
    """Return normalized snapshot paths that must survive auto-prune."""
    from cja_auto_sdr.org.snapshot_utils import snapshot_path_text
    from cja_auto_sdr.org.trending import discover_snapshots

    eligible_window = (
        trending.snapshots
        if trending is not None
        else discover_snapshots(
            cache_dir=snapshot_cache_dir,
            window_size=trending_window,
            explicit_file=explicit_history_file,
            org_id=org_id,
        )
    )

    preserved_paths: list[str] = []
    seen_paths: set[str] = set()
    for raw_path in (
        saved_snapshot_path,
        explicit_history_file,
        *(snapshot.source_path for snapshot in eligible_window),
    ):
        normalized_path = snapshot_path_text(raw_path)
        if not normalized_path or normalized_path in seen_paths:
            continue
        seen_paths.add(normalized_path)
        preserved_paths.append(normalized_path)

    return preserved_paths


def _build_org_report_trending_window(
    *,
    result: OrgReportResult,
    trending_window: int,
    cache: OrgReportCache | None,
    explicit_history_file: str | Path | None,
    logger: AnyLogger,
    quiet: bool,
    status_print: Callable[..., None],
) -> OrgReportTrending | None:
    """Build a trending window while treating current-run eligibility and persistence separately."""
    from cja_auto_sdr.org.snapshot_utils import org_report_snapshot_history_assessment
    from cja_auto_sdr.org.trending import _extract_snapshot_from_json, build_trending
    from cja_auto_sdr.org.writers import build_org_report_json_data as _build_json_for_snapshot

    snapshot_cache = cache if cache is not None else OrgReportCache(logger=logger)
    snapshot_cache_dir = snapshot_cache.get_org_report_snapshot_root_dir()
    current_json = _build_json_for_snapshot(result)
    history_assessment = org_report_snapshot_history_assessment(current_json)
    history_exclusion_reason = history_assessment.exclusion_reason

    current_snapshot = None
    saved_snapshot_path: str | Path | None = None
    try:
        saved_snapshot_path = snapshot_cache.save_org_report_snapshot(current_json, org_id=result.org_id)
    except (OSError, ValueError) as exc:
        if not quiet:
            status_print(ConsoleColors.warning(f"Warning: Could not persist org-report snapshot history: {exc}"))

    if history_exclusion_reason is None:
        current_snapshot = _extract_snapshot_from_json(current_json)
        if current_snapshot is None and not quiet:
            status_print(
                ConsoleColors.warning(
                    "Warning: Current org-report could not be normalized for persistent trending history; "
                    "using eligible cached snapshots only.",
                ),
            )

    trending = build_trending(
        cache_dir=snapshot_cache_dir,
        window_size=trending_window,
        current_snapshot=current_snapshot,
        explicit_file=explicit_history_file,
        org_id=result.org_id,
    )

    if not quiet:
        if history_exclusion_reason is not None:
            status_print(
                ConsoleColors.warning(
                    _org_report_history_exclusion_note(
                        history_exclusion_reason,
                        trending_available=trending is not None,
                    ),
                ),
            )
        elif trending is None:
            status_print(
                ConsoleColors.warning(
                    "Note: Fewer than 2 org-report snapshots found in persistent cache — trending skipped."
                ),
            )
        threshold_note = _org_report_trending_threshold_note(trending) if trending is not None else None
        if threshold_note is not None:
            status_print(ConsoleColors.warning(threshold_note))

    if saved_snapshot_path is not None:
        preserved_snapshot_paths = _org_report_trending_preserved_snapshot_paths(
            snapshot_cache_dir=snapshot_cache_dir,
            org_id=result.org_id,
            trending_window=trending_window,
            saved_snapshot_path=saved_snapshot_path,
            explicit_history_file=explicit_history_file,
            trending=trending,
        )
        try:
            snapshot_cache.prune_org_report_snapshots(
                org_id=result.org_id,
                keep_last=max(DEFAULT_ORG_REPORT_SNAPSHOT_KEEP_LAST, trending_window),
                preserved_snapshot_paths=preserved_snapshot_paths,
            )
        except OSError as exc:
            if not quiet:
                status_print(ConsoleColors.warning(f"Warning: Could not prune org-report snapshot history: {exc}"))

    return trending


# ==================== ORG REPORT WRITERS (EXTRACTED) ====================
# The following functions have been moved to cja_auto_sdr.org.writers:
# - _render_distribution_bar
# - write_org_report_console
# - write_org_report_stats_only
# - write_org_report_comparison_console
# - _normalize_recommendation_severity
# - _format_recommendation_context_entries
# - _normalize_recommendation_for_json
# - _flatten_recommendation_for_tabular
# - build_org_report_json_data
# - write_org_report_json
# - write_org_report_excel
# - write_org_report_markdown
# - write_org_report_html
# - write_org_report_csv
# - write_org_report_notion
# - _normalize_org_report_output_format
# - _validate_org_report_output_request

_ORG_WRITER_CONSOLE_MODULE = "cja_auto_sdr.org.writers.console"
_ORG_WRITER_CSV_MODULE = "cja_auto_sdr.org.writers.csv"
_ORG_WRITER_EXCEL_MODULE = "cja_auto_sdr.org.writers.excel"
_ORG_WRITER_HTML_MODULE = "cja_auto_sdr.org.writers.html"
_ORG_WRITER_JSON_MODULE = "cja_auto_sdr.org.writers.json"
_ORG_WRITER_MARKDOWN_MODULE = "cja_auto_sdr.org.writers.markdown"
_ORG_WRITER_NOTION_MODULE = "cja_auto_sdr.org.writers.notion"

write_org_report_console = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_console_impl,
    target_module_name=_ORG_WRITER_CONSOLE_MODULE,
    override_mapping=_ORG_CONSOLE_WRITER_OVERRIDE_MAPPING,
)
write_org_report_stats_only = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_stats_only_impl,
    target_module_name=_ORG_WRITER_CONSOLE_MODULE,
    override_mapping=_ORG_CONSOLE_STATS_ONLY_OVERRIDE_MAPPING,
)
write_org_report_comparison_console = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_comparison_console_impl,
    target_module_name=_ORG_WRITER_CONSOLE_MODULE,
    override_mapping=_ORG_EMPTY_OVERRIDE_MAPPING,
)
build_org_report_json_data = _make_org_writer_compat_wrapper(
    __name__,
    _build_org_report_json_data_impl,
    target_module_name=_ORG_WRITER_JSON_MODULE,
    override_mapping=_ORG_JSON_BUILDER_OVERRIDE_MAPPING,
)
write_org_report_json = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_json_impl,
    target_module_name=_ORG_WRITER_JSON_MODULE,
    override_mapping=_ORG_JSON_WRITER_OVERRIDE_MAPPING,
)
write_org_report_excel = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_excel_impl,
    target_module_name=_ORG_WRITER_EXCEL_MODULE,
    override_mapping=_ORG_EXCEL_WRITER_OVERRIDE_MAPPING,
)
write_org_report_markdown = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_markdown_impl,
    target_module_name=_ORG_WRITER_MARKDOWN_MODULE,
    override_mapping=_ORG_MARKDOWN_WRITER_OVERRIDE_MAPPING,
)
write_org_report_html = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_html_impl,
    target_module_name=_ORG_WRITER_HTML_MODULE,
    override_mapping=_ORG_HTML_WRITER_OVERRIDE_MAPPING,
)
write_org_report_csv = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_csv_impl,
    target_module_name=_ORG_WRITER_CSV_MODULE,
    override_mapping=_ORG_CSV_WRITER_OVERRIDE_MAPPING,
)
write_org_report_notion = _make_org_writer_compat_wrapper(
    __name__,
    _write_org_report_notion_impl,
    target_module_name=_ORG_WRITER_NOTION_MODULE,
    override_mapping=_ORG_NOTION_WRITER_OVERRIDE_MAPPING,
)


def _populate_org_report_advisory_rollup(
    runtime_details: dict[str, Any] | None,
    result: OrgReportResult,
    trending: OrgReportTrending | None,
) -> None:
    """Compute advisory rollup from org-report result and store in runtime_details.

    This is a best-effort helper: a failure is only a warning, so that
    advisory computation never breaks the org-report flow.
    """
    if runtime_details is None:
        return
    try:
        from cja_auto_sdr.core.advisory_builders import build_advisory_rollup, build_org_report_advisories

        advisory_summary = build_org_report_advisories(result, trending=trending)
        runtime_details["advisory_rollup"] = build_advisory_rollup(advisory_summary)
    except Exception as e:  # noqa: BLE001 - advisories are an extra, so the report goes on without them
        logging.getLogger("org_report").warning(
            "Advisory rollup computation failed: %s. The run summary has no advisories.", error_text(e)
        )


def _org_report_failure_type(error: Exception, *, signed_in: bool) -> str:
    """Return the ``error_type`` of an exception that ended an org report."""
    if not signed_in or isinstance(error, (ConnectionError, TimeoutError, RequestException)):
        return "connectivity_error"
    return "output_error" if isinstance(error, OSError) else "org_report_error"


def _warn_org_sections_left_out(args: argparse.Namespace, output_format: str) -> None:
    """Say so when the user asks for a section that no chosen format of the org report shows."""
    if _resolve_requested_output_formats(output_format) & {"console", "json"}:
        return
    options = {
        "org_audit_naming": "--audit-naming",
        "org_flag_stale": "--flag-stale",
        "org_owner_summary": "--owner-summary",
    }
    asked = [option for dest, option in options.items() if getattr(args, dest, False)]
    if asked:
        _print_setting_warning(
            args,
            f"the results of {', '.join(asked)} are not in the {output_format} report; "
            "use --format console or --format json to see them",
            warning_type="ineffective_option",
        )


def run_org_report(
    config_file: str,
    output_format: str,
    output_path: str | None,
    output_dir: str,
    org_config: OrgReportConfig,
    profile: str | None = None,
    quiet: bool = False,
    trending_window: int | None = None,
    runtime_details: dict[str, Any] | None = None,
    notion_database_id: str | None = None,
    notion_create_database: bool = False,
    notion_continue_on_error: bool = False,
) -> tuple[bool, bool]:
    """Run org-wide component analysis and generate report.

    Args:
        config_file: Path to CJA configuration file
        output_format: Output format (console, json, excel, markdown, html, csv, notion, all)
        output_path: Optional specific output file path
        output_dir: Output directory for generated files
        org_config: OrgReportConfig with analysis parameters
        profile: Optional profile name for credentials
        quiet: Suppress progress output
        trending_window: If set, compute trending across last N cached snapshots
        runtime_details: Optional mutable dict to receive additive lock execution details
        notion_database_id: Optional Notion database ID for catalog rows
        notion_create_database: If True, create the Notion database when none exists
        notion_continue_on_error: If True, a failed data view is logged and skipped
            during --org-report --format notion instead of aborting the catalog run

    Returns:
        Tuple of (success, thresholds_exceeded) - thresholds_exceeded triggers exit code 2
    """
    # Setup logging
    logger = logging.getLogger("org_report")
    logger.setLevel(logging.INFO if not quiet else logging.WARNING)

    output_format = _normalize_org_report_output_format(output_format)
    output_to_stdout = output_path in ("-", "stdout")
    status_to_stderr = output_to_stdout and output_format == "json"
    render_console_payload_to_stdout = output_to_stdout and output_format == "console"
    console_writer_quiet = quiet and not render_console_payload_to_stdout
    status_stream = sys.stderr if status_to_stderr else sys.stdout

    def _status_print(*args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("file", status_stream)
        print(*args, **kwargs)

    def _fail(message: str, error_type: str, cause: Exception | None = None) -> None:
        report_error(message, error_type=error_type, cause=cause, file=status_stream)

    def _reject_request(text: str) -> None:
        if not errors_as_json():
            print(text)
            return
        message = ConsoleColors.ANSI_ESCAPE.sub("", text).removeprefix("ERROR: ")
        report_error(message, error_type="invalid_arguments")

    _clear_org_report_lock_runtime_details(runtime_details)
    if not _validate_org_report_output_request(output_format, output_to_stdout, _reject_request):
        return False, False

    analyzer: OrgComponentAnalyzer | None = None

    if not quiet:
        _status_print()
        _status_print("=" * 110)
        _status_print("ORG-WIDE COMPONENT ANALYSIS")
        _status_print("=" * 110)
        if profile:
            _status_print(f"\nUsing profile: {profile}")
        _status_print()

    try:
        # Configure CJA connection
        success, source, credentials = configure_cjapy(profile, config_file)
        if not success:
            _fail(source, "configuration_error")
            return False, False

        # Extract org_id from credentials
        org_id = credentials.get("org_id", "unknown") if credentials else "unknown"

        cja = cjapy.CJA()

        # Create cache if caching enabled. --refresh-cache alone needs it too, to clear it;
        # the analyzer reads and writes entries only with use_cache.
        cache = None
        if org_config.use_cache or org_config.clear_cache:
            cache = OrgReportCache()
            if org_config.use_cache and not quiet:
                stats = cache.get_stats()
                if stats["entries"] > 0:
                    _status_print(f"Cache: {stats['entries']} entries available")

        # Run analysis
        analyzer = OrgComponentAnalyzer(cja, org_config, logger, org_id=org_id, cache=cache)
        result = analyzer.run_analysis()
        if runtime_details is not None:
            runtime_details["governance_checks"] = result.governance_checks
        governance_evaluation_failed = org_config.fail_on_threshold and any(
            check["status"] == "not_evaluated" for check in result.governance_checks
        )
        _copy_org_report_lock_runtime_details_from_state(
            runtime_details,
            lock_state=analyzer.lock_runtime_state,
            default_stale_threshold_seconds=org_config.lock_stale_threshold_seconds,
        )
        requested_baseline_path = _requested_org_report_baseline_path(org_config)

        listing_error = getattr(analyzer, "listing_error", None)
        if isinstance(listing_error, Exception):
            # The list of data views is unknown, so "nothing matches" would be a wrong answer.
            _fail(f"Failed to list data views: {error_text(listing_error)}", "connectivity_error", cause=listing_error)
            _print_api_hint(listing_error, file=status_stream, enabled=not errors_as_json())
            return False, False

        if result.total_data_views == 0:
            if errors_as_json():
                _fail("No data views found matching criteria", "not_found")
            else:
                _status_print(ConsoleColors.warning("No data views found matching criteria"))
            return False, False

        # The report is still written, because it holds the error of each data view.
        every_fetch_failed = result.successful_data_views == 0
        if every_fetch_failed:
            _fail(f"None of the {result.total_data_views} data views could be fetched", "connectivity_error")

        # Handle org-report comparison (Feature 4). A requested comparison that
        # cannot run still writes the report, then fails the run (exit 1).
        comparison = None
        comparison_failed = False
        if requested_baseline_path is not None:
            try:
                if not quiet:
                    _status_print(f"\nComparing to previous report: {requested_baseline_path}")
                comparison = compare_org_reports(result, str(requested_baseline_path))
                with contextlib.redirect_stdout(status_stream):
                    write_org_report_comparison_console(comparison, console_writer_quiet)
            except FileNotFoundError:
                comparison_failed = True
                _fail(f"Previous report not found: {requested_baseline_path}", "input_error")
            except json.JSONDecodeError:
                comparison_failed = True
                _fail(f"Invalid JSON in previous report: {requested_baseline_path}", "input_error")
            except ValueError as exc:
                comparison_failed = True
                _fail(str(exc), "input_error")
            except RECOVERABLE_API_EXCEPTIONS as e:
                comparison_failed = True
                _fail(f"Could not compare reports: {error_text(e)}", "input_error")

        # Trending analysis (v3.4.0)
        trending = None
        if trending_window is not None:
            try:
                trending = _build_org_report_trending_window(
                    result=result,
                    trending_window=trending_window,
                    cache=cache,
                    explicit_history_file=requested_baseline_path,
                    logger=logger,
                    quiet=quiet,
                    status_print=_status_print,
                )
            except OSError as e:
                if not quiet:
                    _status_print(ConsoleColors.warning(f"Warning: Could not load org-report snapshot history: {e}"))

        # Generate output based on format
        output_path_obj = Path(output_path) if output_path and not output_to_stdout else None

        # Handle org-stats mode (Feature 2) - minimal output
        if org_config.org_stats_only:
            requested_formats = _resolve_requested_output_formats(output_format)
            stats_json_requested = "json" in requested_formats
            ignored_formats = sorted(requested_formats - {"console", "json"})
            if ignored_formats:
                # Shown even under --quiet: the requested artifact will not exist.
                if stats_json_requested:
                    ignored_text = f"--format {output_format} ignored: {', '.join(ignored_formats)}."
                else:
                    ignored_text = f"--format {output_format} was ignored."
                print(
                    ConsoleColors.warning(f"Warning: --org-stats only writes console or JSON output; {ignored_text}"),
                    file=sys.stderr,
                )
            with contextlib.redirect_stdout(status_stream):
                write_org_report_stats_only(result, quiet=console_writer_quiet, trending=trending)
            # Still output JSON if requested for CI integration (directly or via an alias)
            if stats_json_requested:
                if output_to_stdout:
                    print_document(
                        dumps_json(build_org_report_json_data(result, trending=trending), indent=2, ensure_ascii=False)
                    )
                else:
                    file_path = write_org_report_json(result, output_path_obj, output_dir, logger, trending=trending)
                    if not quiet:
                        _status_print(f"JSON saved to: {file_path}")
            append_github_step_summary(build_org_step_summary(result), logger)
            _populate_org_report_advisory_rollup(runtime_details, result, trending)
            return not (
                governance_evaluation_failed or comparison_failed or every_fetch_failed
            ), result.thresholds_exceeded

        # Handle format aliases (reports, data, ci)
        if output_format in FORMAT_ALIASES:
            formats_to_generate = FORMAT_ALIASES[output_format]
            generated_files = []
            alias_base = output_path_obj.with_suffix("") if output_path_obj else None
            for fmt in formats_to_generate:
                if fmt == "json":
                    path = write_org_report_json(result, alias_base, output_dir, logger, trending=trending)
                    generated_files.append(f"JSON: {path}")
                elif fmt == "excel":
                    path = write_org_report_excel(result, alias_base, output_dir, logger, trending=trending)
                    generated_files.append(f"Excel: {path}")
                elif fmt == "markdown":
                    path = write_org_report_markdown(result, alias_base, output_dir, logger, trending=trending)
                    generated_files.append(f"Markdown: {path}")
                elif fmt == "csv":
                    path = write_org_report_csv(result, alias_base, output_dir, logger, trending=trending)
                    generated_files.append(f"CSV: {path}")
                elif fmt == "html":
                    path = write_org_report_html(result, alias_base, output_dir, logger, trending=trending)
                    generated_files.append(f"HTML: {path}")
            if not quiet:
                _status_print(f"\n{ConsoleColors.success('✓')} Reports saved ({output_format} alias):")
                for f in generated_files:
                    _status_print(f"  - {f}")
        elif output_format == "console" or (output_format is None and output_path is None):
            write_org_report_console(result, org_config, console_writer_quiet, trending=trending)
        elif output_format == "json":
            if output_to_stdout:
                print_document(
                    dumps_json(build_org_report_json_data(result, trending=trending), indent=2, ensure_ascii=False)
                )
            else:
                file_path = write_org_report_json(result, output_path_obj, output_dir, logger, trending=trending)
                if not quiet:
                    _status_print(f"\n{ConsoleColors.success('✓')} JSON report saved to: {file_path}")
        elif output_format == "excel":
            file_path = write_org_report_excel(result, output_path_obj, output_dir, logger, trending=trending)
            if not quiet:
                _status_print(f"\n{ConsoleColors.success('✓')} Excel report saved to: {file_path}")
        elif output_format == "markdown":
            file_path = write_org_report_markdown(result, output_path_obj, output_dir, logger, trending=trending)
            if not quiet:
                _status_print(f"\n{ConsoleColors.success('✓')} Markdown report saved to: {file_path}")
        elif output_format == "html":
            file_path = write_org_report_html(result, output_path_obj, output_dir, logger, trending=trending)
            if not quiet:
                _status_print(f"\n{ConsoleColors.success('✓')} HTML report saved to: {file_path}")
        elif output_format == "csv":
            if output_to_stdout:
                _fail(
                    "CSV output for org-report writes multiple files and cannot be sent to stdout. Use --output-dir or a file path.",
                    "invalid_arguments",
                )
                return False, False
            csv_dir = write_org_report_csv(result, output_path_obj, output_dir, logger, trending=trending)
            if not quiet:
                _status_print(f"\n{ConsoleColors.success('✓')} CSV reports saved to: {csv_dir}")
        elif output_format == "notion":
            from cja_auto_sdr.output.writers.notion import (
                NotionAPIError,
                NotionConfigurationError,
                NotionDependencyError,
            )

            try:
                cataloged = write_org_report_notion(
                    result,
                    output_dir,
                    logger,
                    notion_database_id=notion_database_id,
                    notion_create_database=notion_create_database,
                    continue_on_error=notion_continue_on_error,
                )
            except (NotionConfigurationError, NotionDependencyError, NotionAPIError) as exc:
                _fail(str(exc), "notion_error")
                return False, False
            else:
                if not quiet:
                    _status_print(
                        f"\n{ConsoleColors.success('✓')} Cataloged {len(cataloged)} data view(s) to Notion registry"
                    )
        elif output_format == "all":
            # Generate all formats
            write_org_report_console(result, org_config, quiet, trending=trending)
            all_base = output_path_obj.with_suffix("") if output_path_obj else None
            json_path = write_org_report_json(result, all_base, output_dir, logger, trending=trending)
            excel_path = write_org_report_excel(result, all_base, output_dir, logger, trending=trending)
            md_path = write_org_report_markdown(result, all_base, output_dir, logger, trending=trending)
            html_path = write_org_report_html(result, all_base, output_dir, logger, trending=trending)
            csv_dir = write_org_report_csv(result, all_base, output_dir, logger, trending=trending)
            if not quiet:
                _status_print(f"\n{ConsoleColors.success('✓')} Reports saved:")
                _status_print(f"  - JSON: {json_path}")
                _status_print(f"  - Excel: {excel_path}")
                _status_print(f"  - Markdown: {md_path}")
                _status_print(f"  - HTML: {html_path}")
                _status_print(f"  - CSV: {csv_dir}")
        else:
            # Defensive fallback. This should be unreachable due to early validation.
            _fail(f"Unsupported format '{output_format}'", "invalid_arguments")
            return False, False

        if not quiet:
            _status_print()
            _status_print("=" * 110)
            _status_print(f"Analysis completed in {result.duration:.2f}s")
            # Show governance violation summary if thresholds exceeded
            if result.thresholds_exceeded and org_config.fail_on_threshold:
                _status_print(
                    ConsoleColors.warning(
                        f"GOVERNANCE THRESHOLDS EXCEEDED - {len(result.governance_violations or [])} violation(s)",
                    ),
                )
            _status_print("=" * 110)

        append_github_step_summary(build_org_step_summary(result), logger)
        _populate_org_report_advisory_rollup(runtime_details, result, trending)
        return not (governance_evaluation_failed or comparison_failed or every_fetch_failed), result.thresholds_exceeded

    except ConcurrentOrgReportError as e:
        _fail(f"Org report failed: {e!s}", "lock_error")
        logger.debug("Org report error", exc_info=True)
        copied_from_state = _copy_org_report_lock_runtime_details_from_state(
            runtime_details,
            lock_state=analyzer.lock_runtime_state if analyzer is not None else None,
            default_stale_threshold_seconds=org_config.lock_stale_threshold_seconds,
        )
        if not copied_from_state:
            _record_org_report_lock_runtime_details(
                runtime_details,
                acquired=False,
                contention=True,
                stale_threshold_seconds=org_config.lock_stale_threshold_seconds,
                backend=e.lock_backend,
                holder_pid=e.lock_holder_pid,
                holder_owner=e.lock_holder_owner,
                started_at=e.started_at,
            )
        return False, False

    except LockOwnershipLostError:
        _fail("Org report failed: lock ownership lost during execution", "lock_error")
        logger.debug("Org report error: lock ownership lost", exc_info=True)
        copied_from_state = _copy_org_report_lock_runtime_details_from_state(
            runtime_details,
            lock_state=analyzer.lock_runtime_state if analyzer is not None else None,
            default_stale_threshold_seconds=org_config.lock_stale_threshold_seconds,
        )
        if not copied_from_state:
            _record_org_report_lock_runtime_details(
                runtime_details,
                acquired=True,
                contention=False,
                stale_threshold_seconds=org_config.lock_stale_threshold_seconds,
                backend=getattr(analyzer, "last_lock_backend", None) if analyzer is not None else None,
                ownership_lost=True,
            )
        return False, False

    except FileNotFoundError:
        _fail(f"Configuration file '{config_file}' not found", "configuration_error")
        return False, False

    except (KeyboardInterrupt, SystemExit):
        if not quiet:
            _status_print()
            _status_print(ConsoleColors.warning("Operation cancelled."))
        raise

    except RECOVERABLE_COMMAND_HANDLER_EXCEPTIONS as e:
        failure_type = _org_report_failure_type(e, signed_in=analyzer is not None)
        if isinstance(e, OSError) and failure_type == "output_error":
            name_the_target(e, output_path or output_dir)
        _fail(f"Org report failed: {error_text(e)}", failure_type, cause=e)
        _print_api_hint(e, file=status_stream, enabled=not errors_as_json())
        # The "org_report" logger has no handler, so a traceback here would go to the terminal.
        if isinstance(e, RECOVERABLE_ORG_REPORT_EXCEPTIONS):
            logger.debug("Org report error", exc_info=True)
        else:
            logger.debug("Unexpected org report error", exc_info=True)
        _copy_org_report_lock_runtime_details_from_state(
            runtime_details,
            lock_state=analyzer.lock_runtime_state if analyzer is not None else None,
            default_stale_threshold_seconds=org_config.lock_stale_threshold_seconds,
        )
        return False, False


# ==================== DIFF AND SNAPSHOT COMMAND HANDLERS ====================


def handle_snapshot_command(
    data_view_id: str,
    snapshot_file: str,
    config_file: str = "config.json",
    quiet: bool = False,
    profile: str | None = None,
    include_calculated_metrics: bool = False,
    include_segments: bool = False,
) -> bool:
    from cja_auto_sdr.diff.commands import handle_snapshot_command as _impl

    return _impl(
        data_view_id=data_view_id,
        snapshot_file=snapshot_file,
        config_file=config_file,
        quiet=quiet,
        profile=profile,
        include_calculated_metrics=include_calculated_metrics,
        include_segments=include_segments,
    )


def handle_diff_command(
    source_id: str,
    target_id: str,
    config_file: str = "config.json",
    output_format: str = "console",
    output_dir: str = ".",
    changes_only: bool = False,
    summary_only: bool = False,
    ignore_fields: list[str] | None = None,
    labels: tuple[str, str] | None = None,
    quiet: bool = False,
    show_only: list[str] | None = None,
    metrics_only: bool = False,
    dimensions_only: bool = False,
    extended_fields: bool = False,
    include_metadata: bool = False,
    side_by_side: bool = False,
    no_color: bool = False,
    quiet_diff: bool = False,
    reverse_diff: bool = False,
    warn_threshold: float | None = None,
    group_by_field: bool = False,
    group_by_field_limit: int = 10,
    diff_output: str | None = None,
    format_pr_comment: bool = False,
    auto_snapshot: bool = False,
    auto_prune: bool = False,
    snapshot_dir: str = "./snapshots",
    keep_last: int = 0,
    keep_since: str | None = None,
    keep_last_specified: bool = False,
    keep_since_specified: bool = False,
    profile: str | None = None,
    diff_config: DiffConfig | None = None,
    output_to_stdout: bool = False,
    runtime_details: dict[str, Any] | None = None,
) -> tuple[bool, bool, int | None]:
    from cja_auto_sdr.diff.commands import handle_diff_command as _impl

    return _impl(
        source_id=source_id,
        target_id=target_id,
        config_file=config_file,
        output_format=output_format,
        output_dir=output_dir,
        changes_only=changes_only,
        summary_only=summary_only,
        ignore_fields=ignore_fields,
        labels=labels,
        quiet=quiet,
        show_only=show_only,
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
        extended_fields=extended_fields,
        include_metadata=include_metadata,
        side_by_side=side_by_side,
        no_color=no_color,
        quiet_diff=quiet_diff,
        reverse_diff=reverse_diff,
        warn_threshold=warn_threshold,
        group_by_field=group_by_field,
        group_by_field_limit=group_by_field_limit,
        diff_output=diff_output,
        format_pr_comment=format_pr_comment,
        auto_snapshot=auto_snapshot,
        auto_prune=auto_prune,
        snapshot_dir=snapshot_dir,
        keep_last=keep_last,
        keep_since=keep_since,
        keep_last_specified=keep_last_specified,
        keep_since_specified=keep_since_specified,
        profile=profile,
        diff_config=diff_config,
        output_to_stdout=output_to_stdout,
        runtime_details=runtime_details,
    )


def handle_diff_snapshot_command(
    data_view_id: str,
    snapshot_file: str,
    config_file: str = "config.json",
    output_format: str = "console",
    output_dir: str = ".",
    changes_only: bool = False,
    summary_only: bool = False,
    ignore_fields: list[str] | None = None,
    labels: tuple[str, str] | None = None,
    quiet: bool = False,
    show_only: list[str] | None = None,
    metrics_only: bool = False,
    dimensions_only: bool = False,
    extended_fields: bool = False,
    include_metadata: bool = False,
    side_by_side: bool = False,
    no_color: bool = False,
    quiet_diff: bool = False,
    reverse_diff: bool = False,
    warn_threshold: float | None = None,
    group_by_field: bool = False,
    group_by_field_limit: int = 10,
    diff_output: str | None = None,
    format_pr_comment: bool = False,
    auto_snapshot: bool = False,
    auto_prune: bool = False,
    snapshot_dir: str = "./snapshots",
    keep_last: int = 0,
    keep_since: str | None = None,
    keep_last_specified: bool = False,
    keep_since_specified: bool = False,
    profile: str | None = None,
    include_calc_metrics: bool = False,
    include_segments: bool = False,
    diff_snapshot_config: DiffSnapshotConfig | None = None,
    output_to_stdout: bool = False,
    runtime_details: dict[str, Any] | None = None,
) -> tuple[bool, bool, int | None]:
    from cja_auto_sdr.diff.commands import handle_diff_snapshot_command as _impl

    return _impl(
        data_view_id=data_view_id,
        snapshot_file=snapshot_file,
        config_file=config_file,
        output_format=output_format,
        output_dir=output_dir,
        changes_only=changes_only,
        summary_only=summary_only,
        ignore_fields=ignore_fields,
        labels=labels,
        quiet=quiet,
        show_only=show_only,
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
        extended_fields=extended_fields,
        include_metadata=include_metadata,
        side_by_side=side_by_side,
        no_color=no_color,
        quiet_diff=quiet_diff,
        reverse_diff=reverse_diff,
        warn_threshold=warn_threshold,
        group_by_field=group_by_field,
        group_by_field_limit=group_by_field_limit,
        diff_output=diff_output,
        format_pr_comment=format_pr_comment,
        auto_snapshot=auto_snapshot,
        auto_prune=auto_prune,
        snapshot_dir=snapshot_dir,
        keep_last=keep_last,
        keep_since=keep_since,
        keep_last_specified=keep_last_specified,
        keep_since_specified=keep_since_specified,
        profile=profile,
        include_calc_metrics=include_calc_metrics,
        include_segments=include_segments,
        diff_snapshot_config=diff_snapshot_config,
        output_to_stdout=output_to_stdout,
        runtime_details=runtime_details,
    )


def handle_compare_snapshots_command(
    source_file: str,
    target_file: str,
    output_format: str = "console",
    output_dir: str = ".",
    changes_only: bool = False,
    summary_only: bool = False,
    ignore_fields: list[str] | None = None,
    labels: tuple[str, str] | None = None,
    quiet: bool = False,
    show_only: list[str] | None = None,
    metrics_only: bool = False,
    dimensions_only: bool = False,
    extended_fields: bool = False,
    include_metadata: bool = False,
    side_by_side: bool = False,
    no_color: bool = False,
    quiet_diff: bool = False,
    reverse_diff: bool = False,
    warn_threshold: float | None = None,
    group_by_field: bool = False,
    group_by_field_limit: int = 10,
    diff_output: str | None = None,
    format_pr_comment: bool = False,
    include_calc_metrics: bool = False,
    include_segments: bool = False,
    output_to_stdout: bool = False,
    runtime_details: dict[str, Any] | None = None,
) -> tuple[bool, bool, int | None]:
    from cja_auto_sdr.diff.commands import handle_compare_snapshots_command as _impl

    return _impl(
        source_file=source_file,
        target_file=target_file,
        output_format=output_format,
        output_dir=output_dir,
        changes_only=changes_only,
        summary_only=summary_only,
        ignore_fields=ignore_fields,
        labels=labels,
        quiet=quiet,
        show_only=show_only,
        metrics_only=metrics_only,
        dimensions_only=dimensions_only,
        extended_fields=extended_fields,
        include_metadata=include_metadata,
        side_by_side=side_by_side,
        no_color=no_color,
        quiet_diff=quiet_diff,
        reverse_diff=reverse_diff,
        warn_threshold=warn_threshold,
        group_by_field=group_by_field,
        group_by_field_limit=group_by_field_limit,
        diff_output=diff_output,
        format_pr_comment=format_pr_comment,
        include_calc_metrics=include_calc_metrics,
        include_segments=include_segments,
        output_to_stdout=output_to_stdout,
        runtime_details=runtime_details,
    )


def _dispatch_snapshot_cli_modes(
    args: argparse.Namespace,
    *,
    data_view_inputs: list[str],
    output_to_stdout: bool,
    ignore_fields: list[str] | None,
    labels: tuple[str, str] | None,
    show_only: list[str] | None,
    keep_last_specified: bool,
    keep_since_specified: bool,
    run_state: dict[str, Any] | None = None,
) -> list[str]:
    from cja_auto_sdr.diff.cli import dispatch_snapshot_cli_modes as _impl

    return _impl(
        args,
        data_view_inputs=data_view_inputs,
        output_to_stdout=output_to_stdout,
        ignore_fields=ignore_fields,
        labels=labels,
        show_only=show_only,
        keep_last_specified=keep_last_specified,
        keep_since_specified=keep_since_specified,
        run_state=run_state,
    )


def _dispatch_cross_data_view_diff_cli_mode(
    args: argparse.Namespace,
    *,
    data_view_inputs: list[str],
    ignore_fields: list[str] | None,
    labels: tuple[str, str] | None,
    show_only: list[str] | None,
    keep_last_specified: bool,
    keep_since_specified: bool,
    run_state: dict[str, Any] | None = None,
) -> None:
    from cja_auto_sdr.diff.cli import dispatch_cross_data_view_diff_cli_mode as _impl

    _impl(
        args,
        data_view_inputs=data_view_inputs,
        ignore_fields=ignore_fields,
        labels=labels,
        show_only=show_only,
        keep_last_specified=keep_last_specified,
        keep_since_specified=keep_since_specified,
        run_state=run_state,
    )


def _execute_sdr_processing_modes(
    args: argparse.Namespace,
    *,
    data_views: list[str],
    effective_log_level: str,
    sdr_format: str,
    processing_start_time: float,
    workers_auto: bool,
    quality_report_only: bool,
    inventory_order: list[str],
    api_tuning_config: APITuningConfig | None,
    circuit_breaker_config: CircuitBreakerConfig | None,
    workers_requested_value: str | int | None = None,
    api_auto_tune_requested: bool = False,
    circuit_breaker_enabled: bool = False,
) -> dict[str, Any]:
    from cja_auto_sdr.cli.execution import execute_sdr_processing_modes as _impl

    return _impl(
        args,
        data_views=data_views,
        effective_log_level=effective_log_level,
        sdr_format=sdr_format,
        processing_start_time=processing_start_time,
        workers_auto=workers_auto,
        quality_report_only=quality_report_only,
        inventory_order=inventory_order,
        api_tuning_config=api_tuning_config,
        circuit_breaker_config=circuit_breaker_config,
        workers_requested_value=workers_requested_value,
        api_auto_tune_requested=api_auto_tune_requested,
        circuit_breaker_enabled=circuit_breaker_enabled,
    )


def _prepare_sdr_execution_context(
    args: argparse.Namespace,
    *,
    data_views: list[str],
    show_processing_count: bool = False,
    run_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from cja_auto_sdr.cli.execution import prepare_sdr_execution_context as _impl

    return _impl(
        args,
        data_views=data_views,
        show_processing_count=show_processing_count,
        run_state=run_state,
    )


# ==================== MAIN FUNCTION ====================


def _stderr_errors_as_json(args: argparse.Namespace) -> bool:
    """Return True when stderr errors must be JSON envelopes.

    That is agent mode, ``--log-format json``, or machine-readable output (``--format json``/``csv``
    or ``--output -``/``stdout``, the discovery convention in ``_is_machine_readable_output``).
    """
    return bool(
        getattr(args, "agent_mode", False)
        or getattr(args, "log_format", None) == "json"
        or _is_machine_readable_output(getattr(args, "format", None), getattr(args, "output", None))
    )


@contextlib.contextmanager
def _name_resolution_logger(args: argparse.Namespace, level: int = logging.WARNING) -> Iterator[logging.Logger]:
    """Yield a ``name_resolution`` logger whose records follow the resolved ``--log-format``."""
    resolution_logger = logging.getLogger("name_resolution")
    previous_level = resolution_logger.level
    previous_propagate = resolution_logger.propagate
    handler = logging.StreamHandler()
    handler.setFormatter(
        JSONFormatter()
        if getattr(args, "log_format", None) == "json"
        else logging.Formatter("%(levelname)s - %(message)s"),
    )
    resolution_logger.setLevel(level)
    resolution_logger.addHandler(handler)
    resolution_logger.propagate = False
    try:
        yield resolution_logger
    finally:
        resolution_logger.removeHandler(handler)
        resolution_logger.setLevel(previous_level)
        resolution_logger.propagate = previous_propagate


def _report_unresolved_data_view_inputs(args: argparse.Namespace, unresolved: list[str]) -> None:
    """Report data view names that matched nothing after the resolved views ran."""
    names = ", ".join(f"'{name}'" for name in unresolved)
    _emit_discovery_error(
        f"Could not resolve data view name(s): {names}. Run 'cja_auto_sdr --list-dataviews' to see available names and IDs.",
        is_machine_readable=_stderr_errors_as_json(args),
        error_type="not_found",
        additional_fields={"unresolved_data_view_inputs": list(unresolved)},
        human_to_stderr=True,
    )


def _describe_dataview_ignored_options(args: argparse.Namespace) -> list[str]:
    """Return discovery filtering options that have no effect on --describe-dataview."""
    ignored: list[str] = []
    if getattr(args, "org_filter", None) is not None:
        ignored.append("--filter")
    if getattr(args, "org_exclude", None) is not None:
        ignored.append("--exclude")
    if getattr(args, "discovery_sort", None) is not None:
        ignored.append("--sort")
    if getattr(args, "org_limit", None) is not None:
        ignored.append("--limit")
    return ignored


def _warn_sdr_mode_ignored_filter_limit(args: argparse.Namespace) -> None:
    """Warn when --filter/--limit are given to SDR generation, where they select nothing."""
    if getattr(args, "org_filter", None) is None and getattr(args, "org_limit", None) is None:
        return
    print(
        ConsoleColors.warning(
            "Warning: --filter/--limit have no effect in SDR mode; they apply to --org-report and discovery commands."
        ),
        file=sys.stderr,
    )


def _warn_sdr_mode_ignored_auto_snapshot(args: argparse.Namespace) -> None:
    """Warn when --auto-snapshot is given to SDR generation, which saves no snapshot."""
    if not getattr(args, "auto_snapshot", False):
        return
    print(
        ConsoleColors.warning(
            "Warning: --auto-snapshot has no effect in SDR mode; it applies to --diff, --diff-snapshot and "
            "--compare-with-prev. Use --snapshot FILE to save a snapshot."
        ),
        file=sys.stderr,
    )


_MODES_WITHOUT_POSITIONAL_DATA_VIEWS = frozenset(
    {
        RunMode.COMPARE_SNAPSHOTS,
        RunMode.CONFIG_STATUS,
        RunMode.DISCOVERY,
        RunMode.GIT_INIT,
        RunMode.NOTION_PRINT_SCHEMA,
        RunMode.ORG_REPORT,
        RunMode.PROFILE_MANAGEMENT,
        RunMode.SAMPLE_CONFIG,
        RunMode.VALIDATE_CONFIG,
    }
)


def _warn_data_views_ignored(args: argparse.Namespace, inferred_mode: RunMode) -> None:
    """Warn about data view arguments of a mode that does not read them, e.g. ``--list-metrics ID ANOTHER_ID``."""
    ignored = getattr(args, "data_views", None)
    if not ignored or inferred_mode not in _MODES_WITHOUT_POSITIONAL_DATA_VIEWS:
        return
    names = ", ".join(str(item) for item in ignored)
    print(ConsoleColors.warning(f"Warning: this command ignores these data view arguments: {names}"), file=sys.stderr)


def _git_commit_ignored_scope(args: argparse.Namespace, inferred_mode: RunMode) -> str | None:
    """Return the mode, as text for a warning, when it never runs the --git-commit step."""
    if inferred_mode == RunMode.SDR:
        return "with --quality-report" if getattr(args, "quality_report", None) else None
    if inferred_mode == RunMode.DIFF_SNAPSHOT:
        return "with --compare-with-prev" if getattr(args, "compare_with_prev", False) else "with --diff-snapshot"
    if inferred_mode in (RunMode.DIFF, RunMode.COMPARE_SNAPSHOTS, RunMode.SNAPSHOT, RunMode.INVENTORY_SUMMARY):
        return f"with --{inferred_mode.value.replace('_', '-')}"
    return None


def _warn_git_commit_ignored(args: argparse.Namespace, *, scope: str | None) -> None:
    """Warn when --git-commit or --git-push is given to a mode that never commits."""
    flags = [
        flag
        for flag, dest in (("--git-commit", "git_commit"), ("--git-push", "git_push"))
        if getattr(args, dest, False)
    ]
    if scope is None or not flags:
        return
    verb = "has" if len(flags) == 1 else "have"
    print(
        ConsoleColors.warning(
            f"Warning: {' and '.join(flags)} {verb} no effect {scope}; nothing is committed to Git. "
            "To commit a snapshot, generate the SDR to a file."
        ),
        file=sys.stderr,
    )


def _warn_describe_dataview_ignored_options(args: argparse.Namespace, *, is_machine_readable: bool = False) -> None:
    """Warn when describe_dataview is invoked with ignored discovery options."""
    ignored_options = _describe_dataview_ignored_options(args)
    if not ignored_options:
        return
    verb = "is" if len(ignored_options) == 1 else "are"
    option_label = "option" if len(ignored_options) == 1 else "options"
    if is_machine_readable:
        # stderr holds only JSON in the machine-readable modes.
        message = f"{', '.join(ignored_options)} {option_label} {verb} without effect in this command"
        print(dumps_json({"warning": message, "warning_type": "ineffective_option"}), file=sys.stderr)
        return
    print(
        ConsoleColors.warning(
            f"Warning: {', '.join(ignored_options)} {option_label} {verb} ignored with --describe-dataview."
        ),
        file=sys.stderr,
    )


def _build_org_report_snapshot_listing_rows(snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize persisted org-report snapshot rows for listing output."""
    return [
        {
            "org_id": snapshot.get("org_id", ""),
            "generated_at": snapshot.get("generated_at", ""),
            "data_views_total": snapshot.get("data_views_total", 0),
            "total_unique_components": snapshot.get("total_unique_components", 0),
            "core_count": snapshot.get("core_count", 0),
            "isolated_count": snapshot.get("isolated_count", 0),
            "high_similarity_pairs": snapshot.get("high_similarity_pairs", 0),
            "history_eligible": (
                snapshot.get("history_eligible", "") if snapshot.get("history_eligible") is not None else ""
            ),
            "history_exclusion_reason": snapshot.get("history_exclusion_reason") or "",
            "filepath": str(snapshot.get("filepath") or snapshot.get("filename") or ""),
        }
        for snapshot in snapshots
    ]


def _resolve_org_report_snapshot_prune_retention(args: argparse.Namespace) -> tuple[int, int | None, str | None]:
    """Resolve validated retention settings for --prune-org-report-snapshots."""
    effective_keep_last = getattr(args, "org_report_keep_last", 0)
    effective_keep_since = getattr(args, "org_report_keep_since", None)
    keep_last_specified, keep_since_specified = _org_report_snapshot_retention_flags_specified()

    if keep_last_specified and effective_keep_last < 0:
        _exit_error("--org-report-keep-last cannot be negative")
    if not keep_last_specified and not keep_since_specified:
        _exit_error(
            "--prune-org-report-snapshots requires --org-report-keep-last and/or --org-report-keep-since",
        )

    keep_since_days = None
    if keep_since_specified:
        keep_since_days = parse_retention_period(effective_keep_since or "")
        # Zero days means every snapshot. A negative period has no meaning.
        if keep_since_days is None or keep_since_days < 0:
            _exit_error(f"Invalid --org-report-keep-since value: {effective_keep_since}")

    return effective_keep_last, keep_since_days, effective_keep_since


def _handle_org_report_snapshot_cli(
    args: argparse.Namespace,
    *,
    output_to_stdout: bool,
    run_state: dict[str, Any] | None = None,
) -> NoReturn:
    """Handle listing, inspection, and pruning for persisted org-report snapshots."""
    snapshot_cache = OrgReportCache()
    org_id = getattr(args, "org_report_snapshot_org", None)
    output_file = getattr(args, "output", None)
    _preflight_output_file(output_file, output_to_stdout)

    if getattr(args, "list_org_report_snapshots", False):
        snapshots = snapshot_cache.list_org_report_snapshots(org_id=org_id)
        output_format = _resolve_table_output_format(
            args.format, command="--list-org-report-snapshots", output_to_stdout=output_to_stdout
        )

        if output_format == "json":
            try:
                _emit_json_output(
                    {
                        "snapshot_root": str(snapshot_cache.get_org_report_snapshot_root_dir()),
                        "org_id": org_id,
                        "count": len(snapshots),
                        "snapshots": snapshots,
                    },
                    output_file=output_file,
                    is_stdout=output_to_stdout,
                    contract_label="Org-report snapshot listing output",
                )
            except OSError as e:
                _exit_error(f"Failed to write output to '{output_file}': {e}", "output_error")
        elif output_format == "csv":
            rows = _build_org_report_snapshot_listing_rows(snapshots)
            _emit_output_or_exit(
                _format_as_csv(
                    [
                        "org_id",
                        "generated_at",
                        "data_views_total",
                        "total_unique_components",
                        "core_count",
                        "isolated_count",
                        "high_similarity_pairs",
                        "history_eligible",
                        "history_exclusion_reason",
                        "filepath",
                    ],
                    rows,
                ),
                output_file,
                output_to_stdout,
            )
        else:
            if snapshots:
                table_rows = _build_org_report_snapshot_listing_rows(snapshots)
                header = f"Found {len(table_rows)} org-report snapshot(s)"
                if org_id:
                    header += f" for {org_id}"
                header += f" in {snapshot_cache.get_org_report_snapshot_root_dir()}:"
                table_text = _format_as_table(
                    header,
                    table_rows,
                    columns=["org_id", "generated_at", "data_views_total", "total_unique_components", "filepath"],
                    col_labels=["Org ID", "Generated", "Data Views", "Components", "Snapshot Path"],
                )
            else:
                table_text = (
                    f"\nNo org-report snapshots found in {snapshot_cache.get_org_report_snapshot_root_dir()}.\n"
                )
            _emit_output_or_exit(table_text, output_file, output_to_stdout)

        if run_state is not None:
            run_state["output_format"] = output_format
            run_state["details"] = {"operation_success": True, "snapshot_count": len(snapshots), "org_id": org_id}
        sys.exit(0)

    snapshot_path = getattr(args, "inspect_org_report_snapshot", None)
    if snapshot_path:
        try:
            snapshot = snapshot_cache.inspect_org_report_snapshot(snapshot_path)
        except (OSError, ValueError) as exc:
            _exit_error(str(exc))

        output_format = _resolve_table_output_format(
            args.format, command="--inspect-org-report-snapshot", output_to_stdout=output_to_stdout
        )

        if output_format == "json":
            try:
                _emit_json_output(
                    {"snapshot": snapshot},
                    output_file=output_file,
                    is_stdout=output_to_stdout,
                    contract_label="Org-report snapshot inspection output",
                )
            except OSError as e:
                _exit_error(f"Failed to write output to '{output_file}': {e}", "output_error")
        elif output_format == "csv":
            _emit_output_or_exit(
                _format_as_csv(
                    [
                        "org_id",
                        "generated_at",
                        "data_views_total",
                        "total_unique_components",
                        "core_count",
                        "isolated_count",
                        "high_similarity_pairs",
                        "history_eligible",
                        "history_exclusion_reason",
                        "filepath",
                    ],
                    [snapshot],
                ),
                output_file,
                output_to_stdout,
            )
        else:
            lines = [
                "",
                "Org-Report Snapshot",
                "=" * 80,
                f"Org ID:               {snapshot.get('org_id', '')}",
                f"Generated:            {snapshot.get('generated_at', '')}",
                f"Data views:           {snapshot.get('data_views_total', 0)}",
                f"Unique components:    {snapshot.get('total_unique_components', 0)}",
                f"Core components:      {snapshot.get('core_count', 0)}",
                f"Isolated components:  {snapshot.get('isolated_count', 0)}",
                f"High-similarity pairs:{snapshot.get('high_similarity_pairs', 0)}",
                f"History eligible:     {snapshot.get('history_eligible', '')}",
                f"History exclusion:    {snapshot.get('history_exclusion_reason') or ''}",
                f"File:                 {snapshot.get('filepath', '')}",
            ]
            preview_names = snapshot.get("data_view_names_preview", [])
            if preview_names:
                lines.extend(["", "Data view preview:"])
                lines.extend([f"  - {name}" for name in preview_names])
                if snapshot.get("data_view_names_truncated"):
                    lines.append(f"  ... ({snapshot.get('data_view_names_total', len(preview_names))} total)")
            lines.append("")
            _emit_output_or_exit("\n".join(lines), output_file, output_to_stdout)

        if run_state is not None:
            run_state["output_format"] = output_format
            run_state["details"] = {
                "operation_success": True,
                "snapshot_file": snapshot.get("filepath", snapshot_path),
                "org_id": snapshot.get("org_id"),
            }
        sys.exit(0)

    effective_keep_last, keep_since_days, effective_keep_since = _resolve_org_report_snapshot_prune_retention(args)

    deleted_paths = snapshot_cache.prune_org_report_snapshots(
        org_id=org_id,
        keep_last=effective_keep_last,
        keep_since_days=keep_since_days,
    )

    output_format = _resolve_table_output_format(
        args.format, command="--prune-org-report-snapshots", output_to_stdout=output_to_stdout
    )

    if output_format == "json":
        try:
            _emit_json_output(
                {
                    "snapshot_root": str(snapshot_cache.get_org_report_snapshot_root_dir()),
                    "org_id": org_id,
                    "deleted_count": len(deleted_paths),
                    "deleted_files": deleted_paths,
                    "retention": {"keep_last": effective_keep_last, "keep_since": effective_keep_since},
                },
                output_file=output_file,
                is_stdout=output_to_stdout,
                contract_label="Org-report snapshot prune output",
            )
        except OSError as e:
            _exit_error(f"Failed to write output to '{output_file}': {e}", "output_error")
    elif output_format == "csv":
        _emit_output_or_exit(
            _format_as_csv(["filepath"], [{"filepath": path} for path in deleted_paths]), output_file, output_to_stdout
        )
    else:
        lines = [
            "",
            f"Org-report snapshot prune complete for {snapshot_cache.get_org_report_snapshot_root_dir()}",
            f"Deleted files: {len(deleted_paths)}",
            f"Retention keep_last: {effective_keep_last}",
            f"Retention keep_since: {effective_keep_since or '-'}",
        ]
        if org_id:
            lines.append(f"Target org: {org_id}")
        if deleted_paths:
            lines.extend(["", "Deleted files:"])
            lines.extend([f"  - {Path(path).name}" for path in deleted_paths])
        lines.append("")
        _emit_output_or_exit("\n".join(lines), output_file, output_to_stdout)

    if run_state is not None:
        run_state["output_format"] = output_format
        run_state["details"] = {
            "operation_success": True,
            "deleted_count": len(deleted_paths),
            "retention": {"keep_last": effective_keep_last, "keep_since": effective_keep_since},
            "org_id": org_id,
        }
    sys.exit(0)


def _resolve_org_report_output_path(args: argparse.Namespace, *, output_format: str) -> str | None:
    """Resolve the effective org-report output path for the current CLI invocation.

    Delegates to the shared agent-output contract resolver with the org-report
    command-family stdout capability set.
    """
    from cja_auto_sdr.cli.agent_output import ORG_REPORT_STDOUT_FORMATS, resolve_agent_output_path

    normalized_format = _normalize_org_report_output_format(output_format)
    return resolve_agent_output_path(args, output_format=normalized_format, stdout_formats=ORG_REPORT_STDOUT_FORMATS)


def _resolve_org_report_quiet(args: argparse.Namespace, *, output_path: str | None) -> bool:
    """Resolve the effective org-report quiet flag after output-path coercion.

    Delegates to the shared agent-output contract resolver.
    """
    from cja_auto_sdr.cli.agent_output import resolve_agent_quiet

    return resolve_agent_quiet(args, output_path=output_path)


def _dispatch_post_validation_report_modes(
    args: argparse.Namespace,
    *,
    output_to_stdout: bool,
    run_state: dict[str, Any] | None = None,
) -> list[str]:
    """Handle config/status, interactive, stats, and org-report branches."""
    if getattr(args, "show_config", False):
        output_json = bool(getattr(args, "config_json", False)) or (
            _resolve_command_output_format(
                getattr(args, "format", None),
                supported_formats={"json": "json", "console": "table", "table": "table"},
                fallback_format="table",
                warning_scope="--show-config",
            )
            == "json"
        )
        _warn_output_ignored(
            getattr(args, "output", None),
            scope="with --show-config",
            hint="redirect stdout to save the report",
        )
        success = show_config(
            args.config_file,
            profile_flag=getattr(args, "profile", None) if _profile_flag_given(args) else None,
            config_file_given=_config_file_flag_given(),
            output_json=output_json,
            debug_lines=str(getattr(args, "log_level", None) or "").upper() == "DEBUG",
        )
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    if getattr(args, "config_status", False) or getattr(args, "config_json", False):
        output_json = getattr(args, "config_json", False)
        _warn_output_ignored(
            getattr(args, "output", None),
            scope="with --config-json" if output_json else "with --config-status",
            hint=(
                "redirect stdout to save the status"
                if output_json
                else "use --config-json and redirect stdout to save the status"
            ),
        )
        success = show_config_status(
            args.config_file,
            profile=resolve_active_profile(getattr(args, "profile", None)),
            output_json=output_json,
        )
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    if args.validate_config:
        _warn_output_ignored(
            getattr(args, "output", None),
            scope="with --validate-config",
            hint="the validation report goes to stdout; redirect it to save it",
        )
        success = validate_config_only(
            args.config_file,
            profile=resolve_active_profile(getattr(args, "profile", None)),
            output_dir=getattr(args, "output_dir", "."),
        )
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    data_view_inputs: list[str] = args.data_views
    if run_state is not None:
        run_state["data_view_inputs"] = list(data_view_inputs)

    if getattr(args, "interactive", False):
        if data_view_inputs:
            print(ConsoleColors.warning("Note: --interactive mode ignores positional data view arguments"))

        wizard_config = interactive_wizard(args.config_file, profile=getattr(args, "profile", None))
        if wizard_config is None:
            print("Cancelled. Exiting.")
            sys.exit(0)

        data_view_inputs = wizard_config.data_view_ids
        args.format = wizard_config.output_format
        args.include_segments_inventory = wizard_config.include_segments
        args.include_calculated_metrics = wizard_config.include_calculated
        args.include_derived_inventory = wizard_config.include_derived
        args.inventory_only = wizard_config.inventory_only
        if run_state is not None:
            run_state["data_view_inputs"] = list(data_view_inputs)

        print()
        print("=" * BANNER_WIDTH)
        print("GENERATING SDR...")
        print("=" * BANNER_WIDTH)
        print()

    if getattr(args, "stats", False):
        if not data_view_inputs:
            print(ConsoleColors.error("ERROR: --stats requires at least one data view ID or name"), file=sys.stderr)
            sys.exit(1)

        stats_machine_readable = _is_machine_readable_output(args.format, getattr(args, "output", None))
        if stats_machine_readable:
            # Keep stderr machine-safe: mute resolution logs and report failures as a JSON envelope.
            resolution_result = resolve_data_view_names(
                data_view_inputs,
                args.config_file,
                _build_inspection_name_resolution_logger(),
                profile=getattr(args, "profile", None),
                match_mode=getattr(args, "name_match", "exact"),
                include_diagnostics=True,
                emit_api_hints=False,
            )
            resolved_ids, stats_name_map, stats_resolution_diagnostics = _coerce_name_resolution_result(
                resolution_result
            )
            if not resolved_ids:
                _emit_discovery_error(
                    stats_resolution_diagnostics.error_message
                    or f"Could not resolve data view(s): {', '.join(data_view_inputs)}",
                    is_machine_readable=True,
                    error_type=stats_resolution_diagnostics.error_type or "not_found",
                    human_to_stderr=True,
                )
                sys.exit(1)
        else:
            with _name_resolution_logger(args) as temp_logger:
                resolution_result = resolve_data_view_names(
                    data_view_inputs,
                    args.config_file,
                    temp_logger,
                    profile=getattr(args, "profile", None),
                    match_mode=getattr(args, "name_match", "exact"),
                    include_diagnostics=True,
                )
            resolved_ids, stats_name_map, stats_resolution_diagnostics = _coerce_name_resolution_result(
                resolution_result
            )

            if not resolved_ids:
                _emit_discovery_error(
                    stats_resolution_diagnostics.error_message or "No valid data views found",
                    is_machine_readable=_stderr_errors_as_json(args),
                    error_type=stats_resolution_diagnostics.error_type or "not_found",
                    human_to_stderr=True,
                )
                sys.exit(1)
        repeated = sorted(dv_id for dv_id, count in Counter(resolved_ids).items() if count > 1)
        if repeated:
            _print_setting_warning(
                args,
                f"--stats counts each data view once. Given more than once: {', '.join(repeated)}",
                warning_type="repeated_data_view",
            )
            resolved_ids = list(dict.fromkeys(resolved_ids))
        # A name that matched nothing must not vanish silently: report it as a failed row.
        stats_unresolved_names = [
            item for item in dict.fromkeys(data_view_inputs) if not is_data_view_id(item) and item not in stats_name_map
        ]
        if run_state is not None:
            run_state["resolved_data_views"] = list(resolved_ids)

        stats_format = _resolve_table_output_format(args.format, command="--stats", output_to_stdout=output_to_stdout)

        success = show_stats(
            resolved_ids,
            config_file=args.config_file,
            output_format=stats_format,
            output_file=getattr(args, "output", None),
            quiet=args.quiet,
            profile=getattr(args, "profile", None),
            **({"unresolved_names": stats_unresolved_names} if stats_unresolved_names else {}),
        )
        if run_state is not None:
            run_state["output_format"] = stats_format
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    if getattr(args, "org_report", False):
        output_format = args.format or "console"
        stats_only = getattr(args, "org_stats_only", False)
        if output_format == "console" or (
            stats_only and "json" not in _resolve_requested_output_formats(output_format)
        ):
            _warn_output_ignored(
                getattr(args, "output", None),
                scope=f"with {'--org-stats' if stats_only else '--org-report'} --format {output_format}",
                hint=f"use --format json{'' if stats_only else ', excel, csv, html or markdown'} to write a file",
            )
        if not stats_only:
            _warn_org_sections_left_out(args, output_format)
        for option, pattern in (("--filter", args.org_filter), ("--exclude", args.org_exclude)):
            # The analyzer leaves a bad pattern out. The report would then cover all data views.
            if pattern and (problem := name_pattern_problem(pattern)):
                _exit_error(f"Invalid {option} regex '{pattern}': {problem}")
        resolved_output_path = _resolve_org_report_output_path(args, output_format=output_format)
        org_report_quiet = _resolve_org_report_quiet(args, output_path=resolved_output_path)

        org_config = OrgReportConfig(
            filter_pattern=getattr(args, "org_filter", None),
            exclude_pattern=getattr(args, "org_exclude", None),
            limit=getattr(args, "org_limit", None),
            core_threshold=getattr(args, "core_threshold", 0.5),
            core_min_count=getattr(args, "core_min_count", None),
            overlap_threshold=getattr(args, "overlap_threshold", 0.8),
            summary_only=getattr(args, "org_summary", False) or getattr(args, "summary", False),
            verbose=getattr(args, "org_verbose", False),
            include_names=getattr(args, "org_include_names", False),
            skip_similarity=getattr(args, "skip_similarity", False),
            similarity_max_dvs=getattr(args, "org_similarity_max_dvs", 250),
            force_similarity=getattr(args, "org_force_similarity", False),
            include_component_types=not getattr(args, "no_component_types", False),
            include_metadata=getattr(args, "org_include_metadata", False),
            include_drift=getattr(args, "org_include_drift", False),
            sample_size=getattr(args, "org_sample_size", None),
            sample_seed=getattr(args, "org_sample_seed", None),
            sample_stratified=getattr(args, "org_sample_stratified", False),
            use_cache=getattr(args, "org_use_cache", False),
            cache_max_age_hours=getattr(args, "org_cache_max_age", 24),
            clear_cache=getattr(args, "org_clear_cache", False),
            validate_cache=getattr(args, "org_validate_cache", False),
            memory_warning_threshold_mb=getattr(args, "org_memory_warning", 100),
            memory_limit_mb=getattr(args, "org_memory_limit", None),
            enable_clustering=getattr(args, "org_cluster", False),
            cluster_method=getattr(args, "org_cluster_method", "average"),
            quiet=org_report_quiet,
            cja_per_thread=not getattr(args, "org_shared_client", False),
            duplicate_threshold=getattr(args, "org_duplicate_threshold", None),
            isolated_threshold=getattr(args, "org_isolated_threshold", None),
            fail_on_threshold=getattr(args, "org_fail_on_threshold", False),
            org_stats_only=getattr(args, "org_stats_only", False),
            audit_naming=getattr(args, "org_audit_naming", False),
            compare_org_report=getattr(args, "org_compare_report", None),
            include_owner_summary=getattr(args, "org_owner_summary", False),
            flag_stale=getattr(args, "org_flag_stale", False),
            lock_stale_threshold_seconds=getattr(args, "org_lock_stale_threshold", 3600),
        )

        trending_window = getattr(args, "trending_window", None)

        lock_details: dict[str, Any] = {}
        notion_database_id = getattr(args, "notion_database_id", None) or _notion_setting("NOTION_DATABASE_ID")
        notion_create_database = getattr(args, "notion_create_database", False)
        success, thresholds_exceeded = run_org_report(
            config_file=args.config_file,
            output_format=output_format,
            output_path=resolved_output_path,
            output_dir=args.output_dir,
            org_config=org_config,
            profile=getattr(args, "profile", None),
            quiet=org_report_quiet,
            trending_window=trending_window,
            runtime_details=lock_details,
            notion_database_id=notion_database_id,
            notion_create_database=notion_create_database,
            notion_continue_on_error=getattr(args, "continue_on_error", False),
        )
        advisory_rollup = lock_details.pop("advisory_rollup", None)
        if run_state is not None:
            run_state["output_format"] = output_format
            _merge_org_report_run_summary_details(
                run_state,
                success=success,
                thresholds_exceeded=thresholds_exceeded,
                fail_on_threshold=org_config.fail_on_threshold,
                lock_details=lock_details,
                org_config=org_config,
                advisory_rollup=advisory_rollup,
            )

        if success:
            if thresholds_exceeded and org_config.fail_on_threshold:
                sys.exit(2)
            sys.exit(0)
        if org_config.fail_on_threshold:
            unavailable_checks = [
                check for check in lock_details.get("governance_checks", []) if check["status"] == "not_evaluated"
            ]
            if unavailable_checks:
                reasons = ", ".join(f"{check['type']} ({check['reason']})" for check in unavailable_checks)
                _emit_discovery_error(
                    f"Requested governance checks could not be evaluated: {reasons}",
                    is_machine_readable=True,
                    error_type="governance_evaluation_error",
                    human_to_stderr=True,
                )
        sys.exit(1)

    return data_view_inputs


def _notion_setting(name: str) -> str | None:
    """Return a Notion setting from the environment, else from ``.env`` in the working folder."""
    from cja_auto_sdr.core.credential_notices import notion_setting

    return notion_setting(name)


def _retry_values_from_environment(args: argparse.Namespace) -> str:
    """Return the retry variables that set a value of this run, as the end of an error text.

    Each option takes its default from a variable, so the user may have given no flag at all.
    """
    found = [
        f"{variable}={os.environ[variable]}"
        for option, dest, variable, cast in _RETRY_VARIABLES
        if _safe_env_number(variable, math.nan, cast) == getattr(args, dest) and not _cli_option_specified(option)
    ]
    return f" From the environment: {', '.join(found)}" if found else ""


@scoped_error_output
def _main_impl(run_state: dict[str, Any] | None = None) -> None:
    """Main CLI implementation."""

    # Parse arguments (will show error and help if no data views provided)
    args = parse_arguments()
    # Credential notices and warnings follow the log format: JSON log records with
    # --log-format json (which --agent-mode sets), plain lines on stderr otherwise.
    from cja_auto_sdr.core.credential_notices import set_json_log_lines, set_lookup_flags

    set_errors_as_json(_stderr_errors_as_json(args))
    # setup_logging() reads the format without regard to case, e.g. LOG_FORMAT=JSON.
    set_json_log_lines(str(getattr(args, "log_format", None) or "").lower() == "json")
    # The lookup order depends on these: --profile or --config-file comes first.
    set_lookup_flags(profile_from_flag=_profile_flag_given(args), config_file_given=_config_file_flag_given())
    # --notion-database-title is a convenience for NOTION_DATABASE_TITLE: surface it
    # in the environment so every create path (single SDR, org-report, push-to-notion)
    # resolves the new database's title uniformly without threading it through the
    # pipeline config. The flag wins over the environment and over a .env value.
    _notion_database_title = getattr(args, "notion_database_title", None)
    if isinstance(_notion_database_title, str) and _notion_database_title:
        os.environ["NOTION_DATABASE_TITLE"] = _notion_database_title
    inferred_mode = _infer_run_mode_enum(args)
    active_modes = _active_run_modes(args)
    prevalidation_effective_args = _resolve_semantic_validation_args(args, inferred_mode=inferred_mode)
    _sync_run_summary_cli_metadata(run_state, prevalidation_effective_args, inferred_mode=inferred_mode)
    _validate_org_report_snapshot_cli_args(args, active_modes=active_modes)
    _validate_explain_exit_code_cli_args(args, active_modes=active_modes)
    _validate_semantic_flag_relationships(prevalidation_effective_args, inferred_mode=inferred_mode)
    _run_standalone_prevalidation_guardrails(args, inferred_mode=inferred_mode)
    # Early-exit standalone modes still dispatch before deeper normalization
    # and runtime validation, but only after semantic validation runs against
    # the correct standalone policy view of the parsed argv.
    _warn_data_views_ignored(args, inferred_mode)
    _dispatch_prevalidation_mode(args, inferred_mode, run_state=run_state)

    run_summary_to_stdout = getattr(args, "run_summary_json", None) in ("-", "stdout")
    quality_policy_path = getattr(args, "quality_policy", None)
    _load_quality_policy_if_configured(args, inferred_mode=inferred_mode, run_state=run_state)
    if quality_policy_path:
        # Policy defaults mutate args late, so semantic validation must run
        # again against the effective execution args before deeper processing.
        _validate_semantic_flag_relationships(args, inferred_mode=inferred_mode)

    # Configure global color policy for all ConsoleColors call sites.
    ConsoleColors.configure(no_color=getattr(args, "no_color", False))

    # Parse and validate --workers argument
    workers_requested_value: str | int = args.workers  # preserve original CLI input
    workers_auto = False
    if args.workers.lower() == "auto":
        workers_auto = True
        workers_requested_value = "auto"
        # Will be set later based on data view count
        args.workers = DEFAULT_BATCH_WORKERS  # Temporary default
    else:
        try:
            args.workers = int(args.workers)
            workers_requested_value = args.workers
        except ValueError:
            _exit_error(f"--workers must be 'auto' or an integer, got '{args.workers}'")

    # Validate numeric parameter bounds
    if not workers_auto and args.workers < 1:
        _exit_error("--workers must be at least 1")
    if not workers_auto and args.workers > MAX_BATCH_WORKERS:
        _exit_error(f"--workers cannot exceed {MAX_BATCH_WORKERS}")
    # --format notion serializes registry/database writes: force a single worker
    # (this also caps the auto-resolved batch worker count, which would otherwise
    # scale with the data-view count).
    args.workers, workers_auto = _effective_workers_for_format(
        args,
        args.workers,
        workers_auto=workers_auto,
    )
    if args.cache_size < 1:
        _exit_error("--cache-size must be at least 1")
    if args.cache_ttl < 1:
        _exit_error("--cache-ttl must be at least 1 second")
    if args.max_issues < 0:
        _exit_error("--max-issues cannot be negative")
    if args.max_retries < 0:
        _exit_error(f"--max-retries cannot be negative.{_retry_values_from_environment(args)}")
    if args.retry_base_delay < 0:
        _exit_error(f"--retry-base-delay cannot be negative.{_retry_values_from_environment(args)}")
    if args.retry_max_delay < args.retry_base_delay:
        _exit_error(
            "--retry-max-delay must be >= --retry-base-delay "
            f"({args.retry_max_delay} is less than {args.retry_base_delay}).{_retry_values_from_environment(args)}"
        )

    # Track whether retention flags were explicitly provided so auto-prune
    # defaults don't override intentional values like --keep-last 0.
    keep_last_specified = _cli_option_specified("--keep-last")
    keep_since_specified = _cli_option_specified("--keep-since")

    _validate_org_report_mode_scoped_cli_args(args, inferred_mode=inferred_mode)

    _warn_invalid_retry_variables(args)
    # Propagate retry config via env vars so both the current process
    # (read by _effective_retry_config in resilience.py) and child
    # processes (ProcessPoolExecutor workers) pick up CLI overrides.
    os.environ["MAX_RETRIES"] = str(args.max_retries)
    os.environ["RETRY_BASE_DELAY"] = str(args.retry_base_delay)
    os.environ["RETRY_MAX_DELAY"] = str(args.retry_max_delay)

    # Handle --output for stdout - implies quiet mode
    output_to_stdout = getattr(args, "output", None) in ("-", "stdout")
    if run_summary_to_stdout and output_to_stdout:
        _exit_error("--run-summary-json stdout cannot be combined with --output stdout")
    if output_to_stdout or run_summary_to_stdout:
        args.quiet = True
    set_name_files(output_to_stdout and not getattr(args, "quiet_explicit", False))

    # Auto-detect format from output file extension if --format not explicitly set
    output_path = getattr(args, "output", None)
    if output_path and not args.format and _command_uses(args, inferred_mode, "output"):
        inferred_format = infer_format_from_path(output_path)
        if inferred_format:
            args.format = inferred_format
            if not args.quiet and inferred_mode == RunMode.SDR:
                print(f"Auto-detected format '{inferred_format}' from output file extension")
    _sync_run_summary_cli_metadata(run_state, args)
    # The interactive wizard chooses the format later; prepare_sdr_execution_context
    # repeats this check after the wizard runs.
    if inferred_mode == RunMode.SDR and not getattr(args, "interactive", False):
        _validate_json_typed_format(args)

    _warn_ineffective_options(args, inferred_mode)

    if inferred_mode == RunMode.ORG_REPORT_SNAPSHOTS:
        _handle_org_report_snapshot_cli(args, output_to_stdout=output_to_stdout, run_state=run_state)

    if inferred_mode == RunMode.NOTION_PRINT_SCHEMA:
        from cja_auto_sdr.output.notion_database import describe_database_schema

        print(describe_database_schema(), end="")
        sys.exit(0)

    if inferred_mode == RunMode.NOTION_REPAIR_DATABASE:
        from cja_auto_sdr.output.writers.notion import (
            NotionAPIError,
            NotionConfigurationError,
            NotionDependencyError,
            repair_notion_database,
        )

        # Same console-logger setup as the prune dispatch: this path runs before
        # setup_logging, so configure INFO output or the report would be suppressed.
        repair_logger = logging.getLogger("notion_repair_database")
        repair_logger.setLevel(logging.INFO)
        if not repair_logger.handlers:
            _repair_handler = logging.StreamHandler(sys.stdout)
            _repair_handler.setFormatter(logging.Formatter("%(message)s"))
            repair_logger.addHandler(_repair_handler)
            repair_logger.propagate = False

        # repair_notion_database resolves the database id from the --notion-database-id
        # flag or NOTION_DATABASE_ID (environment, then .env), so a .env-only
        # NOTION_DATABASE_ID works. It raises NotionConfigurationError if none is set.
        try:
            repair_notion_database(
                getattr(args, "notion_database_id", None),
                repair_logger,
                dry_run=getattr(args, "dry_run", False),
            )
        except (NotionConfigurationError, NotionDependencyError, NotionAPIError) as exc:
            _exit_error(str(exc))
        sys.exit(0)

    if inferred_mode == RunMode.NOTION_PRUNE_ORPHANS:
        from cja_auto_sdr.output.writers.notion import (
            NotionAPIError,
            NotionConfigurationError,
            NotionDependencyError,
            prune_notion_orphans,
        )

        # This standalone path runs before setup_logging, and prune_notion_orphans
        # emits its preview and results via logger.info. Configure a console logger
        # at INFO here, otherwise the default WARNING threshold would suppress every
        # line and the command would print nothing.
        prune_logger = logging.getLogger("notion_prune_orphans")
        prune_logger.setLevel(logging.INFO)
        if not prune_logger.handlers:
            _prune_handler = logging.StreamHandler(sys.stdout)
            _prune_handler.setFormatter(logging.Formatter("%(message)s"))
            prune_logger.addHandler(_prune_handler)
            prune_logger.propagate = False

        try:
            prune_notion_orphans(
                args.output_dir,
                prune_logger,
                dry_run=getattr(args, "dry_run", False),
            )
        except (NotionConfigurationError, NotionDependencyError, NotionAPIError) as exc:
            _exit_error(str(exc))
        sys.exit(0)

    if inferred_mode == RunMode.PUSH_TO_NOTION:
        json_file: str = args.push_to_notion  # set, because the mode is inferred from it
        force_new = getattr(args, "notion_force_new", False)
        output_dir = getattr(args, "output_dir", None)
        notion_database_id = getattr(args, "notion_database_id", None) or _notion_setting("NOTION_DATABASE_ID")
        notion_create_database = getattr(args, "notion_create_database", False)
        result = _push_to_notion_from_json(
            json_file,
            output_dir=output_dir,
            force_new=force_new,
            database_id=notion_database_id,
            create_database=notion_create_database,
        )
        print(result)
        sys.exit(0)

    # Handle --watch mode (continuous monitoring loop). Dispatched before color theme
    # setup and the other CLI subcommand handlers so that --watch takes precedence over
    # profile/git/snapshot dispatchers; semantic prevalidation rules
    # (in _validate_semantic_flag_relationships) catch nonsensical flag combinations
    # before we reach this point.
    if getattr(args, "watch_data_views", None) is not None:
        from cja_auto_sdr.cli.commands.watch import run_watch

        sys.exit(run_watch(args))

    # Set color theme for diff output (accessible accessibility)
    color_theme = getattr(args, "color_theme", "default")
    if color_theme and color_theme != "default":
        ConsoleColors.set_theme(color_theme)

    # ==================== PROFILE MANAGEMENT COMMANDS ====================

    # Handle --profile-list mode (no data view required)
    if getattr(args, "profile_list", False):
        list_format = _resolve_command_output_format(
            args.format,
            supported_formats={"json": "json", "console": "table", "table": "table"},
            fallback_format="table",
            warning_scope="--profile-list",
        )
        _warn_output_ignored(
            getattr(args, "output", None),
            scope="with --profile-list",
            hint="redirect stdout to save the list",
        )
        success = list_profiles(output_format=list_format)
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    # Handle --profile-import mode (no data view required)
    if getattr(args, "profile_import", None):
        profile_name, source_file = args.profile_import
        profile_name = profile_name.strip()
        success = import_profile_non_interactive(
            profile_name,
            source_file,
            overwrite=getattr(args, "profile_overwrite", False),
        )
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    # Handle --profile-add mode (no data view required)
    if getattr(args, "profile_add", None):
        success = add_profile_interactive(args.profile_add.strip())
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    # Handle --profile-test mode (no data view required)
    if getattr(args, "profile_test", None):
        test_format = _resolve_command_output_format(
            args.format,
            supported_formats={"json": "json", "console": "table", "table": "table"},
            fallback_format="table",
            warning_scope="--profile-test",
        )
        _warn_output_ignored(
            getattr(args, "output", None),
            scope="with --profile-test",
            hint="redirect stdout to save the result",
        )
        success = test_profile(args.profile_test.strip(), output_format=test_format)
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    # Handle --profile-show mode (no data view required)
    if getattr(args, "profile_show", None):
        success = show_profile(args.profile_show.strip())
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    # Handle --git-init mode (no data view required)
    if getattr(args, "git_init", False):
        git_dir = Path(getattr(args, "git_dir", "./sdr-snapshots"))
        print(f"Initializing Git repository at: {git_dir}")
        success, message = git_init_snapshot_repo(git_dir)
        if success:
            print(ConsoleColors.success(f"SUCCESS: {message}"))
            print(f"  Directory: {git_dir.absolute()}")
            print()
            print("Next steps:")
            print("  1. Run SDR generation with --git-commit to save and commit snapshots")
            print(f"  2. Add a remote: cd {git_dir} && git remote add origin <url>")
            print("  3. Use --git-push to push commits to remote")
        else:
            # cja-rule: allow CJA021 the whole result of this command is on stdout
            print(ConsoleColors.error(f"FAILED: {message}"))
        if run_state is not None:
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    # Validate Git argument combinations
    if getattr(args, "git_push", False) and not getattr(args, "git_commit", False):
        print(ConsoleColors.error("ERROR: --git-push requires --git-commit"), file=sys.stderr)
        sys.exit(1)

    # Validate: --include-derived is not supported with --git-commit
    # Derived fields are for SDR generation only - they're computed from metrics/dimensions
    if getattr(args, "git_commit", False) and getattr(args, "include_derived_inventory", False):
        print(ConsoleColors.error("ERROR: --include-derived cannot be used with --git-commit"), file=sys.stderr)
        print("Derived fields inventory is only available in SDR generation mode.", file=sys.stderr)
        print("Derived field changes are captured in the standard Metrics/Dimensions diff.", file=sys.stderr)
        sys.exit(1)

    # Handle discovery commands (no data view required)
    _discovery_commands = {
        "list_dataviews": list_dataviews,
        "list_connections": list_connections,
        "list_datasets": list_datasets,
    }
    for attr, func in _discovery_commands.items():
        if getattr(args, attr, False):
            list_format = _resolve_discovery_output_format(args.format, output_to_stdout=output_to_stdout)
            success = func(
                args.config_file,
                output_format=list_format,
                output_file=getattr(args, "output", None),
                profile=getattr(args, "profile", None),
                filter_pattern=getattr(args, "org_filter", None),
                exclude_pattern=getattr(args, "org_exclude", None),
                limit=getattr(args, "org_limit", None),
                sort_expression=getattr(args, "discovery_sort", None),
                quiet=getattr(args, "quiet", False),
            )
            if run_state is not None:
                run_state["output_format"] = list_format
                run_state["details"] = {"operation_success": success, "discovery_command": attr}
            sys.exit(0 if success else 1)

    # ID-bearing discovery commands (inspection commands that take a data view ID or name)
    _discovery_commands_id: dict[str, Callable[..., bool]] = {
        "describe_dataview": describe_dataview,
        "list_metrics": list_metrics,
        "list_dimensions": list_dimensions,
        "list_segments": list_segments,
        "list_calculated_metrics": list_calculated_metrics,
    }
    for attr, func in _discovery_commands_id.items():
        resource_id_or_name = getattr(args, attr, None)
        if resource_id_or_name:
            list_format = _resolve_discovery_output_format(args.format, output_to_stdout=output_to_stdout)
            is_machine_readable_discovery = _is_machine_readable_output(list_format, getattr(args, "output", None))
            if attr == "describe_dataview":
                _warn_describe_dataview_ignored_options(args, is_machine_readable=is_machine_readable_discovery)
            resolved_resource_name: str | None = None
            # Resolve name → ID if needed (IDs pass through without API call)
            if is_data_view_id(resource_id_or_name):
                resource_id = resource_id_or_name
            else:
                temp_logger = _build_inspection_name_resolution_logger()
                resolution_result = resolve_data_view_names(
                    [resource_id_or_name],
                    args.config_file,
                    temp_logger,
                    profile=getattr(args, "profile", None),
                    match_mode=getattr(args, "name_match", "exact"),
                    include_diagnostics=True,
                    emit_api_hints=not is_machine_readable_discovery,
                )
                resolved_ids, _, resolution_diagnostics = _coerce_name_resolution_result(resolution_result)
                resolved_name_by_id = resolution_diagnostics.resolved_name_by_id
                if not resolved_ids:
                    resolution_error_type = resolution_diagnostics.error_type or "not_found"
                    if resolution_error_type == "not_found":
                        resolution_message = (
                            f"Could not resolve data view: '{resource_id_or_name}'. "
                            "Run 'cja_auto_sdr --list-dataviews' to see available names and IDs."
                        )
                    else:
                        resolution_message = (
                            resolution_diagnostics.error_message
                            or f"Failed to resolve data view: '{resource_id_or_name}'."
                        )
                    _emit_discovery_error(
                        resolution_message,
                        is_machine_readable=is_machine_readable_discovery,
                        error_type=resolution_error_type,
                        human_to_stderr=True,
                    )
                    sys.exit(1)
                if len(resolved_ids) > 1:
                    if is_machine_readable_discovery:
                        _emit_discovery_error(
                            (
                                f"Name '{resource_id_or_name}' is ambiguous and matches "
                                f"{len(resolved_ids)} data views. Specify an exact data view ID."
                            ),
                            is_machine_readable=True,
                            error_type="ambiguous_name",
                            additional_fields={
                                "data_view_name": resource_id_or_name,
                                "matches": resolved_ids,
                            },
                            human_to_stderr=True,
                        )
                        sys.exit(1)
                    options = [(dv_id, f"{resource_id_or_name} ({dv_id})") for dv_id in resolved_ids]
                    selected = prompt_for_selection(
                        options,
                        f"Name '{resource_id_or_name}' matches {len(resolved_ids)} data views. Please select one:",
                    )
                    if selected:
                        resource_id = selected
                        resolved_resource_name = resolved_name_by_id.get(resource_id)
                    else:
                        print(
                            ConsoleColors.error(
                                f"ERROR: Name '{resource_id_or_name}' is ambiguous — matches {len(resolved_ids)} data views:",
                            ),
                            file=sys.stderr,
                        )
                        for dv_id in resolved_ids:
                            print(f"  • {dv_id}", file=sys.stderr)
                        print("\nPlease specify the exact data view ID instead of the name.", file=sys.stderr)
                        sys.exit(1)
                else:
                    resource_id = resolved_ids[0]
                    resolved_resource_name = resolved_name_by_id.get(resource_id)

            if attr == "describe_dataview":
                success = func(
                    resource_id,
                    config_file=args.config_file,
                    output_format=list_format,
                    output_file=getattr(args, "output", None),
                    profile=getattr(args, "profile", None),
                    quiet=getattr(args, "quiet", False),
                )
            else:
                list_kwargs: dict[str, Any] = {
                    "config_file": args.config_file,
                    "output_format": list_format,
                    "output_file": getattr(args, "output", None),
                    "profile": getattr(args, "profile", None),
                    "filter_pattern": getattr(args, "org_filter", None),
                    "exclude_pattern": getattr(args, "org_exclude", None),
                    "limit": getattr(args, "org_limit", None),
                    "sort_expression": getattr(args, "discovery_sort", None),
                    "quiet": getattr(args, "quiet", False),
                }
                if resolved_resource_name is not None:
                    list_kwargs["data_view_name"] = resolved_resource_name
                success = func(resource_id, **list_kwargs)
            if run_state is not None:
                run_state["output_format"] = list_format
                run_state["details"] = {"operation_success": success, "discovery_command": attr}
            sys.exit(0 if success else 1)

    data_view_inputs = _dispatch_post_validation_report_modes(
        args,
        output_to_stdout=output_to_stdout,
        run_state=run_state,
    )

    # Parse ignore_fields if provided
    ignore_fields = None
    if hasattr(args, "ignore_fields") and args.ignore_fields:
        ignore_fields = [f.strip() for f in args.ignore_fields.split(",")]

    # Parse show_only filter if provided
    show_only = None
    if hasattr(args, "show_only") and args.show_only:
        show_only = [t.strip().lower() for t in args.show_only.split(",")]
        valid_types = {"added", "removed", "modified", "unchanged"}
        invalid = set(show_only) - valid_types
        if invalid:
            print(ConsoleColors.error(f"ERROR: Invalid --show-only types: {invalid}"), file=sys.stderr)
            print(f"Valid types: {', '.join(sorted(valid_types))}", file=sys.stderr)
            sys.exit(1)

    # Parse labels if provided
    labels = None
    if hasattr(args, "diff_labels") and args.diff_labels:
        labels = tuple(args.diff_labels)

    # Expand --include-all-inventory before any mode-specific dispatch so
    # snapshot/diff handlers receive the resolved inventory flags.
    if getattr(args, "include_all_inventory", False):
        # Always enable segments and calculated metrics.
        args.include_segments_inventory = True
        args.include_calculated_metrics = True

        # Derived inventory is SDR-only; snapshot and snapshot-diff modes
        # should not include it.
        snapshot_like_mode = (
            getattr(args, "snapshot", None)
            or (getattr(args, "git_commit", False) and inferred_mode == RunMode.SDR)
            or getattr(args, "diff_snapshot", None)
            or getattr(args, "compare_snapshots", None)
            or getattr(args, "compare_with_prev", False)
        )
        if not snapshot_like_mode:
            args.include_derived_inventory = True

        applies = inferred_mode == RunMode.DRY_RUN or _command_uses(args, inferred_mode, "include_all_inventory")
        if not args.quiet and applies:
            enabled = ["--include-segments", "--include-calculated"]
            if not snapshot_like_mode:
                enabled.append("--include-derived")
            print(ConsoleColors.info(f"--include-all-inventory enabled: {', '.join(enabled)}"))

    _warn_git_commit_ignored(args, scope=_git_commit_ignored_scope(args, inferred_mode))

    data_view_inputs = _dispatch_snapshot_cli_modes(
        args,
        data_view_inputs=data_view_inputs,
        output_to_stdout=output_to_stdout,
        ignore_fields=ignore_fields,
        labels=labels,
        show_only=show_only,
        keep_last_specified=keep_last_specified,
        keep_since_specified=keep_since_specified,
        run_state=run_state,
    )

    # Handle --diff mode (compare two data views)
    if hasattr(args, "diff") and args.diff:
        _dispatch_cross_data_view_diff_cli_mode(
            args,
            data_view_inputs=data_view_inputs,
            ignore_fields=ignore_fields,
            labels=labels,
            show_only=show_only,
            keep_last_specified=keep_last_specified,
            keep_since_specified=keep_since_specified,
            run_state=run_state,
        )

    # Validate that at least one data view is provided
    if not data_view_inputs:
        print(ConsoleColors.error("ERROR: At least one data view ID or name is required"), file=sys.stderr)
        print("Usage: cja_auto_sdr DATA_VIEW_ID_OR_NAME [DATA_VIEW_ID_OR_NAME ...]", file=sys.stderr)
        print("       Use --help for more information", file=sys.stderr)
        sys.exit(1)

    _warn_sdr_mode_ignored_filter_limit(args)
    _warn_sdr_mode_ignored_auto_snapshot(args)

    # Resolve data view names to IDs
    # Create a temporary logger for name resolution
    temp_logger = logging.getLogger("name_resolution")
    temp_logger.setLevel(logging.INFO if not args.quiet else logging.ERROR)
    handler = logging.StreamHandler()
    handler.setFormatter(
        JSONFormatter() if args.log_format == "json" else logging.Formatter("%(levelname)s - %(message)s"),
    )
    temp_logger.addHandler(handler)
    temp_logger.propagate = False

    # Show what we're resolving
    names_provided = [dv for dv in data_view_inputs if not is_data_view_id(dv)]

    # Keep stdout clean when it will carry a streamed JSON payload.
    _stdout_output = str(getattr(args, "output", None)) in ("-", "stdout")

    if names_provided and not args.quiet and not _stdout_output:
        print()
        print(ConsoleColors.info(f"Resolving {len(names_provided)} data view name(s)..."))

    resolution_result = resolve_data_view_names(
        data_view_inputs,
        args.config_file,
        temp_logger,
        profile=getattr(args, "profile", None),
        match_mode=getattr(args, "name_match", "exact"),
        include_diagnostics=True,
    )
    data_views, name_to_ids_map, resolution_diagnostics = _coerce_name_resolution_result(resolution_result)
    unresolved_inputs = [name for name in names_provided if name not in name_to_ids_map]
    if run_state is not None:
        run_state["unresolved_data_view_inputs"] = list(unresolved_inputs)

    # Remove the temporary handler
    temp_logger.removeHandler(handler)

    resolution_config_error = resolution_diagnostics.error_type == "configuration_error"
    if resolution_config_error and getattr(args, "dry_run", False):
        # Let the dry run report the credential/config failure itself (step 1).
        data_views = list(data_view_inputs)
        unresolved_inputs = []
        if run_state is not None:
            run_state["unresolved_data_view_inputs"] = []

    # Check if resolution failed
    if not data_views and resolution_config_error:
        _emit_discovery_error(
            resolution_diagnostics.error_message or "Failed to configure credentials",
            is_machine_readable=_stderr_errors_as_json(args),
            error_type="configuration_error",
            human_to_stderr=True,
        )
        sys.exit(1)

    if not data_views and resolution_diagnostics.error_type == "connectivity_error" and _stderr_errors_as_json(args):
        # The lookup itself failed, so nothing is known about the names.
        _emit_discovery_error(
            resolution_diagnostics.error_message or "Failed to resolve data view names",
            is_machine_readable=True,
            error_type="connectivity_error",
        )
        sys.exit(1)

    if not data_views and _stderr_errors_as_json(args):
        _report_unresolved_data_view_inputs(args, unresolved_inputs or list(data_view_inputs))
        sys.exit(1)

    if not data_views:
        print(file=sys.stderr)
        print(ConsoleColors.error("ERROR: No valid data views found"), file=sys.stderr)
        print(file=sys.stderr)
        print("Possible issues:", file=sys.stderr)
        print("  - Data view ID(s) or name(s) not found or you don't have access", file=sys.stderr)
        print("  - Data view name is not an EXACT match (names are case-sensitive)", file=sys.stderr)
        print("  - Configuration issue preventing data view lookup", file=sys.stderr)
        print(file=sys.stderr)
        print("Tips for using Data View Names:", file=sys.stderr)
        print("  • Names must match EXACTLY: 'Production Analytics' ≠ 'production analytics'", file=sys.stderr)
        print('  • Use quotes around names: cja_auto_sdr "Production Analytics"', file=sys.stderr)
        print("  • IDs start with 'dv_': cja_auto_sdr dv_12345", file=sys.stderr)
        print(file=sys.stderr)
        print("Try running: cja_auto_sdr --list-dataviews", file=sys.stderr)
        print("  to see all accessible data view IDs and names", file=sys.stderr)
        sys.exit(1)

    # Show resolution summary if names were used
    if name_to_ids_map and not args.quiet and not _stdout_output:
        print()
        print(ConsoleColors.success("Data view name resolution:"))
        for name, ids in name_to_ids_map.items():
            if len(ids) == 1:
                print(f"  ✓ '{name}' → {ids[0]}")
            else:
                print(f"  ✓ '{name}' → {len(ids)} matching data views:")
                for dv_id in ids:
                    print(f"      - {dv_id}")
        print()

    # Check for duplicate data view IDs and deduplicate
    original_count = len(data_views)
    seen = set()
    duplicates = []
    unique_data_views = []
    for dv in data_views:
        if dv in seen:
            duplicates.append(dv)
        else:
            seen.add(dv)
            unique_data_views.append(dv)

    if duplicates and not args.quiet:
        print(ConsoleColors.warning(f"Duplicate data view IDs removed: {set(duplicates)}"))
        print(f"  Processing {len(unique_data_views)} unique data view(s) instead of {original_count}")
        print()

    data_views = unique_data_views
    if run_state is not None:
        run_state["resolved_data_views"] = list(data_views)

    execution_context = _prepare_sdr_execution_context(
        args,
        data_views=data_views,
        show_processing_count=bool(names_provided),
        run_state=run_state,
    )
    effective_log_level = execution_context["effective_log_level"]
    quality_report_format = execution_context["quality_report_format"]
    quality_report_only = execution_context["quality_report_only"]
    sdr_format = execution_context["sdr_format"]
    processing_start_time = execution_context["processing_start_time"]
    api_tuning_config = execution_context["api_tuning_config"]
    circuit_breaker_config = execution_context["circuit_breaker_config"]
    inventory_order = execution_context["inventory_order"]

    execution_result = _execute_sdr_processing_modes(
        args,
        data_views=data_views,
        effective_log_level=effective_log_level,
        sdr_format=sdr_format,
        processing_start_time=processing_start_time,
        workers_auto=workers_auto,
        quality_report_only=quality_report_only,
        inventory_order=inventory_order,
        api_tuning_config=api_tuning_config,
        circuit_breaker_config=circuit_breaker_config,
        workers_requested_value=workers_requested_value,
        api_auto_tune_requested=execution_context["api_auto_tune_requested"],
        circuit_breaker_enabled=execution_context["circuit_breaker_enabled"],
    )
    successful_results: list[ProcessingResult] = list(execution_result["successful_results"])
    quality_report_results: list[ProcessingResult] = list(execution_result["quality_report_results"])
    processed_results: list[ProcessingResult] = list(execution_result["processed_results"])
    overall_failure = bool(execution_result["overall_failure"])
    processing_failures_detected = bool(execution_result["processing_failures_detected"])
    _merge_run_details(run_state, execution_settings=execution_result["execution_settings"])
    if unresolved_inputs:
        _report_unresolved_data_view_inputs(args, unresolved_inputs)
        overall_failure = True

    all_quality_issues = aggregate_quality_issues(successful_results)
    if run_state is not None:
        run_state["processed_results"] = [*processed_results]
        run_state["quality_issues_count"] = len(all_quality_issues)

    if quality_report_only:
        summary_results = quality_report_results
    else:
        summary_results = processed_results
    if summary_results:
        append_github_step_summary(build_quality_step_summary(summary_results))

    if quality_report_only:
        try:
            report_target = write_quality_report_output(
                all_quality_issues,
                report_format=quality_report_format,
                output=getattr(args, "output", None),
                output_dir=args.output_dir,
            )
            if not args.quiet:
                if report_target == "stdout":
                    print(ConsoleColors.success("Quality report written to stdout"))
                else:
                    print(ConsoleColors.success(f"Quality report written to: {report_target}"))
        except (OSError, OutputError, KeyError, TypeError, ValueError) as e:
            report_error(f"Failed to write quality report: {error_text(e)}", error_type="output_error")
            overall_failure = True

    fail_on_quality = getattr(args, "fail_on_quality", None)
    quality_gate_failed = False
    if fail_on_quality and has_quality_issues_at_or_above(all_quality_issues, fail_on_quality):
        quality_gate_failed = True
        threshold_rank = QUALITY_SEVERITY_RANK[fail_on_quality]
        failing_counts = count_quality_issues_by_severity(
            [
                issue
                for issue in all_quality_issues
                if QUALITY_SEVERITY_RANK.get(str(issue.get("Severity", "")).upper(), 99) <= threshold_rank
            ],
        )
        if not args.quiet:
            print(
                ConsoleColors.error(f"QUALITY GATE FAILED: Found issues at or above {fail_on_quality} severity."),
                file=sys.stderr,
            )
            for severity in QUALITY_SEVERITY_ORDER:
                count = failing_counts.get(severity, 0)
                if count > 0:
                    print(f"  {severity}: {count}", file=sys.stderr)

    if run_state is not None:
        run_state["quality_gate_failed"] = quality_gate_failed

    if quality_gate_failed:
        # Exit code 1 has precedence when processing failed.
        if processing_failures_detected or overall_failure:
            sys.exit(1)
        sys.exit(2)

    if overall_failure:
        sys.exit(1)


def main() -> None:
    """Main entry point with optional run summary emission."""
    # A notice or a warning is shown once per run. Start with an empty record, so that a
    # record inherited from another run of the tool cannot hide a line of this run.
    from cja_auto_sdr.core.credential_notices import forget_shown_messages

    forget_shown_messages()

    summary_start = datetime.now(UTC).isoformat()
    summary_start_perf = time.perf_counter()
    run_state: dict[str, Any] = {
        "mode": "unknown",
        "data_view_inputs": [],
        "resolved_data_views": [],
        "processed_results": [],
        "quality_issues_count": 0,
        "quality_gate_failed": False,
        "details": {},
        "run_summary_output": _cli_option_value("--run-summary-json"),
        "profile": None,
        "config_file": None,
        "output_format": None,
        "quality_policy": None,
        "allow_partial": _cli_option_specified("--allow-partial"),
    }
    exit_code = 0

    redirect_stdout_for_run_summary = run_state.get("run_summary_output") in ("-", "stdout")
    run_context = (
        contextlib.redirect_stdout(sys.stderr) if redirect_stdout_for_run_summary else contextlib.nullcontext()
    )

    try:
        with run_context:
            _main_impl(run_state=run_state)
    except KeyboardInterrupt:
        exit_code = 130
        raise
    except SystemExit as exc:
        exit_code = _normalize_exit_code(exc.code)
        raise
    except Exception:  # Intentional: last-resort handler in main()
        exit_code = 1
        raise
    finally:
        run_summary_output = run_state.get("run_summary_output")
        if run_summary_output:
            summary_payload = _build_run_summary_payload(
                run_state=run_state,
                exit_code=exit_code,
                summary_start=summary_start,
                summary_start_perf=summary_start_perf,
            )
            output_dir = run_state.get("output_dir") or "."
            try:
                write_run_summary_output(summary_payload, run_summary_output, output_dir=output_dir)
            except Exception as e:  # Intentional: finally-block guard; must not mask original exception
                print(
                    ConsoleColors.warning(
                        f"Warning: Failed to write run summary to '{run_summary_output}': {error_text(e)}"
                    ),
                    file=sys.stderr,
                )
                if exit_code == 0:
                    raise SystemExit(1) from e


# __all__ lists every public name that this module defines or imports from
# this package, so that "from cja_auto_sdr.generator import *" gives the same
# names as before this list existed. It also lists private names that older
# code and tests still import or patch from here, so that linters and code
# scanning treat those imports as re-exports and not as unused imports.
__all__ = [
    "AUTO_WORKERS_SENTINEL",
    "BANNER_WIDTH",
    "CONFIG_SCHEMA",
    "CREDENTIAL_FIELDS",
    "DATA_QUALITY_COLUMNS",
    "DEFAULT_API_FETCH_WORKERS",
    "DEFAULT_AUTO_PRUNE_KEEP_LAST",
    "DEFAULT_AUTO_PRUNE_KEEP_SINCE",
    "DEFAULT_BATCH_WORKERS",
    "DEFAULT_CACHE",
    "DEFAULT_CACHE_SIZE",
    "DEFAULT_CACHE_TTL",
    "DEFAULT_LOG",
    "DEFAULT_ORG_REPORT_SNAPSHOT_KEEP_LAST",
    "DEFAULT_RETRY",
    "DEFAULT_RETRY_CONFIG",
    "DEFAULT_VALIDATION_WORKERS",
    "DEFAULT_WORKERS",
    "EMBEDDED_METADATA_FORMATS",
    "ENV_VAR_MAPPING",
    "EXTENSION_TO_FORMAT",
    "FAILURE_CODE_BATCH_WORKER_EXCEPTION",
    "FAILURE_CODE_CJA_INIT_FAILED",
    "FAILURE_CODE_COMPONENT_FETCH_FAILED",
    "FAILURE_CODE_DATAVIEW_LOOKUP_INVALID",
    "FAILURE_CODE_DQ_VALIDATION_RUNTIME_FAILED",
    "FAILURE_CODE_OUTPUT_PERMISSION_DENIED",
    "FAILURE_CODE_OUTPUT_WRITE_FAILED",
    "FAILURE_CODE_REGISTRY",
    "FAILURE_CODE_REQUIRED_COMPONENTS_EMPTY",
    "FAILURE_CODE_UNCLASSIFIED_FAILURE",
    "FAILURE_CODE_UNEXPECTED_RUNTIME_ERROR",
    "FORMAT_ALIASES",
    "INVENTORY_STATUS_COMPLETED",
    "INVENTORY_STATUS_FAILED",
    "INVENTORY_STATUS_NOT_REQUESTED",
    "JWT_DEPRECATED_FIELDS",
    "LOG_FILE_BACKUP_COUNT",
    "LOG_FILE_MAX_BYTES",
    "MAX_BATCH_WORKERS",
    "PARALLEL_INVENTORY_MIN_TASKS",
    "QUALITY_POLICY_ALLOWED_KEYS",
    "QUALITY_REPORT_PREFERRED_COLUMNS",
    "QUALITY_SEVERITY_ORDER",
    "QUALITY_SEVERITY_RANK",
    "RECOVERABLE_API_EXCEPTIONS",
    "RECOVERABLE_BATCH_WORKER_EXCEPTIONS",
    "RECOVERABLE_COMMAND_HANDLER_EXCEPTIONS",
    "RECOVERABLE_CONFIG_API_EXCEPTIONS",
    "RECOVERABLE_GIT_SNAPSHOT_REFETCH_EXCEPTIONS",
    "RECOVERABLE_INVENTORY_SUMMARY_EXCEPTIONS",
    "RECOVERABLE_OPTIONAL_COMPONENT_COUNT_EXCEPTIONS",
    "RECOVERABLE_OPTIONAL_INVENTORY_EXCEPTIONS",
    "RECOVERABLE_ORG_REPORT_EXCEPTIONS",
    "RECOVERABLE_STATS_ROW_EXCEPTIONS",
    "RECOVERABLE_VALIDATION_EXCEPTIONS",
    "RETRYABLE_EXCEPTIONS",
    "RETRYABLE_STATUS_CODES",
    "RUN_SUMMARY_SCHEMA_VERSION",
    "STANDARD_COMPONENT_ENDPOINTS",
    "TQDM_BAR_FORMAT",
    "VALIDATION_CATCH_BOUNDARY_EXCEPTIONS",
    "VALIDATION_SCHEMA",
    "_CALCULATED_METRICS_COMPONENT_FETCH_SPEC",
    "_CORE_DEPENDENCIES",
    "_SEGMENTS_COMPONENT_FETCH_SPEC",
    "ANSIColors",
    "APIError",
    "APITuningConfig",
    "APIWorkerTuner",
    "BatchConfig",
    "BatchProcessor",
    "CJASDRError",
    "CacheConfig",
    "ChangeType",
    "CircuitBreaker",
    "CircuitBreakerConfig",
    "CircuitBreakerOpen",
    "CircuitState",
    "ComponentDiff",
    "ComponentDistribution",
    "ComponentInfo",
    "ConcurrentOrgReportError",
    "ConfigValidator",
    "ConfigurationError",
    "ConsoleColors",
    "CredentialLoader",
    "CredentialResolver",
    "CredentialSourceError",
    "DataQualityChecker",
    "DataQualityValidationResult",
    "DataViewCache",
    "DataViewCluster",
    "DataViewComparator",
    "DataViewSnapshot",
    "DataViewSummary",
    "DiffConfig",
    "DiffResult",
    "DiffSnapshotConfig",
    "DiffSummary",
    "DiscoveryArgumentError",
    "DiscoveryNotFoundError",
    "DiscoveryOutputContractError",
    "DotenvCredentialLoader",
    "EndpointFetchStatus",
    "EnvironmentCredentialLoader",
    "ErrorMessageHelper",
    "ExcelFormatCache",
    "InventoryItemDiff",
    "JSONFormatter",
    "JsonFileCredentialLoader",
    "LockOwnershipLostError",
    "LogConfig",
    "MetadataDiff",
    "NameResolutionDiagnostics",
    "NameResolutionResult",
    "NameResolutionResultWithDiagnostics",
    "OrgComponentAnalyzer",
    "OrgReportCache",
    "OrgReportComparison",
    "OrgReportComparisonInput",
    "OrgReportConfig",
    "OrgReportLockRuntimeState",
    "OrgReportResult",
    "OrgReportTrending",
    "OutputContractError",
    "OutputError",
    "OutputWriter",
    "ParallelAPIFetcher",
    "PerformanceTracker",
    "ProcessingConfig",
    "ProcessingExecutionPolicy",
    "ProcessingResult",
    "ProfileConfigError",
    "ProfileError",
    "ProfileNotFoundError",
    "RetryConfig",
    "RetryableHTTPError",
    "RunMode",
    "SDRConfig",
    "SharedValidationCache",
    "SimilarityPair",
    "SnapshotManager",
    "StandalonePrevalidationPolicy",
    "T",
    "ValidationCache",
    "ValidationError",
    "ValidationIssue",
    "WizardConfig",
    "WorkerArgs",
    "WorkerConfig",
    "_apply_discovery_filters_and_sort",
    "_approved_display",
    "_bounded_float",
    "_build_calculated_metric_display_row",
    "_build_cjapy_config_kwargs",
    "_build_quality_report_dataframe",
    "_build_segment_display_row",
    "_canonical_quality_policy_key",
    "_config_from_env",
    "_count_component_items_for_fetch_spec",
    "_extract_connections_list",
    "_extract_dataset_info",
    "_extract_owner_name",
    "_fetch_calculated_metrics_list",
    "_fetch_component_payload",
    "_fetch_connections",
    "_fetch_datasets",
    "_fetch_dataviews",
    "_fetch_describe_dataview",
    "_fetch_metrics_list",
    "_flatten_recommendation_for_tabular",
    "_format_diff_value",
    "_format_markdown_side_by_side",
    "_format_recommendation_context_entries",
    "_format_side_by_side",
    "_get_change_detail",
    "_get_change_symbol",
    "_get_colored_symbol",
    "_get_credential_fields",
    "_get_inventory_change_detail",
    "_is_missing_sort_value",
    "_normalize_component_records_or_raise",
    "_normalize_optional_component_int",
    "_normalize_optional_text",
    "_normalize_recommendation_for_json",
    "_normalize_recommendation_severity",
    "_parse_non_negative_policy_int",
    "_render_distribution_bar",
    "_require_accessible_dataview",
    "_resolve_dataview_name",
    "_safe_env_number",
    "_tags_display",
    "_to_numeric_sort_value",
    "_to_searchable_text",
    "add_profile_interactive",
    "aggregate_quality_issues",
    "api_connection_error_summary",
    "api_connection_hint",
    "append_github_step_summary",
    "apply_excel_formatting",
    "apply_quality_policy_defaults",
    "auto_detect_workers",
    "build_diff_step_summary",
    "build_json_payload",
    "build_org_report_comparison",
    "build_org_report_json_data",
    "build_org_step_summary",
    "build_quality_step_summary",
    "build_typed_json_payload",
    "compare_org_reports",
    "configure_cjapy",
    "count_quality_issues_by_severity",
    "coverage_section_labels",
    "describe_dataview",
    "detect_breaking_changes",
    "display_inventory_summary",
    "empty_section_placeholder",
    "escape_markdown_table_cell",
    "filter_credentials",
    "find_similar_names",
    "flush_logging_handlers",
    "format_file_size",
    "generate_git_commit_message",
    "generate_sample_config",
    "get_cached_data_views",
    "get_cja_home",
    "get_profile_path",
    "get_profiles_dir",
    "git_commit_snapshot",
    "git_get_user_info",
    "git_init_snapshot_repo",
    "git_repository_state",
    "handle_compare_snapshots_command",
    "handle_diff_command",
    "handle_diff_snapshot_command",
    "handle_snapshot_command",
    "has_quality_issues_at_or_above",
    "import_profile_non_interactive",
    "infer_format_from_path",
    "initialize_cja",
    "interactive_select_dataviews",
    "interactive_wizard",
    "is_data_view_id",
    "is_git_repository",
    "levenshtein_distance",
    "list_calculated_metrics",
    "list_connections",
    "list_data_views",
    "list_datasets",
    "list_dataviews",
    "list_dimensions",
    "list_metrics",
    "list_profiles",
    "list_segments",
    "load_credentials_from_env",
    "load_profile_config_json",
    "load_profile_credentials",
    "load_profile_dotenv",
    "load_profile_import_source",
    "load_quality_policy",
    "main",
    "make_api_call_with_retry",
    "mask_sensitive_value",
    "normalize_credential_value",
    "normalize_lock_stale_threshold_seconds",
    "normalize_quality_severity",
    "open_file_in_default_app",
    "org_report_mode_scoped_option_specs",
    "parse_arguments",
    "parse_positive_retention_period",
    "parse_retention_period",
    "process_inventory_summary",
    "process_single_dataview",
    "process_single_dataview_worker",
    "prompt_for_selection",
    "resolve_active_profile",
    "resolve_auto_prune_retention",
    "resolve_data_view_names",
    "retry_with_backoff",
    "run_dry_run",
    "run_org_report",
    "save_git_friendly_snapshot",
    "serialize_typed_json",
    "setup_logging",
    "should_generate_format",
    "show_config",
    "show_config_status",
    "show_profile",
    "show_stats",
    "staged_excel_writer",
    "standalone_prevalidation_policy",
    "test_profile",
    "tqdm",
    "validate_config_file",
    "validate_config_only",
    "validate_credentials",
    "validate_data_view",
    "validate_env_credentials",
    "validate_profile_name",
    "with_log_context",
    "write_csv_output",
    "write_diff_console_output",
    "write_diff_csv_output",
    "write_diff_excel_output",
    "write_diff_grouped_by_field_output",
    "write_diff_html_output",
    "write_diff_json_output",
    "write_diff_markdown_output",
    "write_diff_output",
    "write_diff_pr_comment_output",
    "write_excel_output",
    "write_html_output",
    "write_json_output",
    "write_markdown_output",
    "write_org_report_comparison_console",
    "write_org_report_console",
    "write_org_report_csv",
    "write_org_report_excel",
    "write_org_report_html",
    "write_org_report_json",
    "write_org_report_markdown",
    "write_org_report_notion",
    "write_org_report_stats_only",
    "write_quality_report_output",
    "write_run_summary_output",
    "write_typed_json_output",
]


if __name__ == "__main__":
    main()

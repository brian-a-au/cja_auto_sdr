"""CLI argument parsing for CJA Auto SDR.

Contains the ``parse_arguments`` function and its helpers.  Extracted from
``generator.py`` so that the CLI definition lives in the ``cli`` subpackage
while the rest of the generator focuses on data processing.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Literal, overload

from cja_auto_sdr.cli.option_resolution import explicit_long_option_dests, resolve_long_option_token
from cja_auto_sdr.core.constants import (
    DEFAULT_AUTO_PRUNE_KEEP_LAST,
    DEFAULT_AUTO_PRUNE_KEEP_SINCE,
    DEFAULT_CACHE_SIZE,
    DEFAULT_CACHE_TTL,
    DEFAULT_RETRY_CONFIG,
    MAX_BATCH_WORKERS,
    QUALITY_SEVERITY_ORDER,
)
from cja_auto_sdr.core.version import __version__

_AGENT_MODE_DEFAULTS: dict[str, str] = {
    "format": "json",
    "output": "-",
    "log_format": "json",
}


def _configured_long_options(parser: argparse.ArgumentParser) -> frozenset[str]:
    """Extract all configured long-option strings from an ArgumentParser."""
    options: set[str] = set()
    for action in parser._actions:
        for opt in action.option_strings:
            if opt.startswith("--"):
                options.add(opt)
    return frozenset(options)


class _CliArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that runs earlier actions before rejecting an ambiguous long-option prefix.

    Python 3.11 argparse rejects an ambiguous prefix such as ``--v`` before running any
    action, so ``--version --v`` fails there but prints the version on newer versions.
    Parsing the tokens before the first ambiguous prefix gives the newer behavior on every
    supported version: an earlier ``--help`` or ``--version`` exits, and otherwise the
    full parse reports the ambiguity as usual.
    """

    def parse_known_args(  # type: ignore[override]  # the overloads for a custom namespace are not used
        self, args: Iterable[str] | None = None, namespace: argparse.Namespace | None = None
    ) -> tuple[argparse.Namespace, list[str]]:
        arg_list = sys.argv[1:] if args is None else list(args)
        ambiguous_index = self._first_ambiguous_long_option_index(arg_list)
        if ambiguous_index is not None:
            super().parse_known_args(arg_list[:ambiguous_index])
        parsed, extras = super().parse_known_args(arg_list, namespace)
        # Checked here, because the fast path in __main__ also parses with this class.
        self._check_worker_bounds(parsed)
        return parsed, extras

    def _check_worker_bounds(self, parsed: argparse.Namespace) -> None:
        minimum = getattr(parsed, "api_min_workers", None)
        maximum = getattr(parsed, "api_max_workers", None)
        if minimum is not None and maximum is not None and minimum > maximum:
            self.error(f"--api-min-workers ({minimum}) must not be above --api-max-workers ({maximum})")

    def _first_ambiguous_long_option_index(self, arg_list: list[str]) -> int | None:
        known_long_options = _configured_long_options(self)
        for index, arg in enumerate(arg_list):
            if arg == "--":
                return None
            if resolve_long_option_token(arg, known_long_options).is_ambiguous:
                return index
        return None


class _ProfileFlagAction(argparse.Action):
    """Store the profile name and record that the option was given on the command line.

    The default of --profile is the CJA_PROFILE variable, so the value alone does
    not say where the name came from. ``profile_given`` does.
    """

    def __call__(
        self,
        _parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        _option_string: str | None = None,
    ) -> None:
        setattr(namespace, self.dest, values)
        namespace.profile_given = True


def _given_dests(parser: _CliArgumentParser, argv: list[str] | None) -> frozenset[str]:
    """Return the dests of all options and arguments that are on the command line.

    argparse itself decides, so an alias, an abbreviation, ``--option=value`` and a group
    of short options all count. It fills in a default only for a missing attribute, so an
    attribute that still holds the marker was not given.
    """
    marker = object()
    probe = argparse.Namespace(**{action.dest: marker for action in parser._actions})
    # The plain argparse method: the checks of this parser compare values, and they already ran.
    argparse.ArgumentParser.parse_known_args(parser, argv, probe)
    # A positional argument with nargs="*" is always set, also to an empty list.
    return frozenset(dest for dest, value in vars(probe).items() if value is not marker and value != [])


def _apply_agent_mode_defaults(
    args: argparse.Namespace,
    argv: list[str] | None,
    *,
    known_long_options: frozenset[str],
) -> None:
    """Apply --agent-mode preset defaults for options not explicitly provided."""
    if not getattr(args, "agent_mode", False):
        return

    explicit_dests = explicit_long_option_dests(
        argv,
        tracked_options={"--format", "--output", "--log-format"},
        known_long_options=known_long_options,
    )
    for dest, default_value in _AGENT_MODE_DEFAULTS.items():
        if dest not in explicit_dests:
            setattr(args, dest, default_value)


# Attempt to load argcomplete for shell tab-completion (optional dependency)
_ARGCOMPLETE_AVAILABLE = False
try:
    import argcomplete

    _ARGCOMPLETE_AVAILABLE = True  # pragma: no cover
except ImportError:  # noqa: S110 - argcomplete is optional
    pass  # argcomplete not installed


def _bounded_float(min_val: float, max_val: float) -> Callable[[str], float]:
    """Argparse type factory for a float bounded to [min_val, max_val]."""

    def _type(value: str) -> float:
        f = float(value)
        # NaN fails every comparison, so test it explicitly.
        if math.isnan(f) or f < min_val or f > max_val:
            raise argparse.ArgumentTypeError(f"must be between {min_val} and {max_val}, got {f}")
        return f

    _type.__name__ = f"float[{min_val}-{max_val}]"
    return _type


def _finite_float(value: str) -> float:
    """Argparse type for a float that is neither NaN nor infinite."""
    f = float(value)
    if not math.isfinite(f):
        raise argparse.ArgumentTypeError(f"must be a finite number, got {f}")
    return f


_finite_float.__name__ = "float"


def _min_float(min_val: float) -> Callable[[str], float]:
    """Argparse type factory for a finite float of at least min_val."""

    def _type(value: str) -> float:
        f = _finite_float(value)
        if f < min_val:
            raise argparse.ArgumentTypeError(f"must be at least {min_val}, got {f}")
        return f

    _type.__name__ = f"float>={min_val}"
    return _type


_LARGEST_INT = 2**31 - 1
"""No option needs more, and larger numbers overflow in timedelta and in C code."""


def _min_int(min_val: int) -> Callable[[str], int]:
    """Argparse type factory for an integer of at least min_val and at most ``_LARGEST_INT``."""

    def _type(value: str) -> int:
        n = int(value)
        if n < min_val:
            raise argparse.ArgumentTypeError(f"must be at least {min_val}, got {n}")
        if n > _LARGEST_INT:
            raise argparse.ArgumentTypeError(f"must be at most {_LARGEST_INT}, got {n}")
        return n

    _type.__name__ = f"int>={min_val}"
    return _type


def _int_checked_by(check: str) -> Callable[[str], int]:
    """Argparse type factory for an integer whose range a later check knows.

    *check* names that check, for the reader. Use it only where the later check has an
    exit code or a text that users know. A new option takes ``_min_int()``.
    """

    def _type(value: str) -> int:
        n = int(value)
        if abs(n) > _LARGEST_INT:
            raise argparse.ArgumentTypeError(f"must be at most {_LARGEST_INT}, got {n}")
        return n

    _type.__name__ = "int"
    _type.__doc__ = f"An integer. Its range is checked by {check}."
    return _type


def _safe_env_number(env_var: str, default: int | float, cast: Callable[[str], int | float]) -> int | float:
    """Read a numeric env var and fall back to default when invalid."""
    raw = os.environ.get(env_var)
    if raw is None:
        return default
    try:
        return cast(raw)
    except (TypeError, ValueError):
        return default


def build_parser() -> _CliArgumentParser:
    """Return a new parser with every option, and with the defaults that the environment sets."""
    # The defaults of options such as --output-dir, --log-level, --max-retries and
    # --profile come from the environment. The .env file is not loaded into the
    # environment (rule L3.1 of the credentials standard), so it does not set them.

    # Python 3.14's argparse reports "python -m cja_auto_sdr" for module runs;
    # older versions print "__main__.py". Resolve it ourselves, as the fast path does.
    from cja_auto_sdr.__main__ import _resolve_program_name

    parser = _CliArgumentParser(
        prog=_resolve_program_name(sys.argv[0]),
        description="CJA SDR Generator - Generate Solution Design Reference for CJA Data Views",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Single data view
  cja_auto_sdr dv_12345

  # Multiple data views (automatically triggers parallel processing)
  cja_auto_sdr dv_12345 dv_67890 dv_abcde

  # Batch processing with explicit flag (same as above)
  cja_auto_sdr --batch dv_12345 dv_67890 dv_abcde

  # Auto-detect optimal workers (default)
  cja_auto_sdr --batch dv_12345 dv_67890 --workers auto

  # Or specify explicit worker count
  cja_auto_sdr --batch dv_12345 dv_67890 --workers 2

  # Custom output directory
  cja_auto_sdr dv_12345 --output-dir ./reports

  # Continue on errors
  cja_auto_sdr --batch dv_* --continue-on-error

  # With custom log level
  cja_auto_sdr --batch dv_* --log-level WARNING

  # JSON structured logging (for Splunk, ELK, CloudWatch)
  cja_auto_sdr dv_12345 --log-format json

  # Export as CSV files
  cja_auto_sdr dv_12345 --format csv

  # Export as JSON
  cja_auto_sdr dv_12345 --format json

  # Export as HTML
  cja_auto_sdr dv_12345 --format html

  # Export as Markdown (GitHub/Confluence)
  cja_auto_sdr dv_12345 --format markdown

  # Export in all formats
  cja_auto_sdr dv_12345 --format all

  # Dry-run to validate config and connectivity
  cja_auto_sdr dv_12345 --dry-run

  # Quiet mode (errors only)
  cja_auto_sdr dv_12345 --quiet

  # List all accessible data views
  cja_auto_sdr --list-dataviews

  # Skip data quality validation (faster processing)
  cja_auto_sdr dv_12345 --skip-validation

  # Generate sample configuration file
  cja_auto_sdr --sample-config

  # Limit data quality issues to top 10 by severity
  cja_auto_sdr dv_12345 --max-issues 10

  # Apply reusable quality policy defaults from file
  cja_auto_sdr dv_12345 --quality-policy ./quality_policy.json

  # Validate only (alias for --dry-run)
  cja_auto_sdr dv_12345 --validate-only

  # --- Data View Comparison (Diff) ---

  # Compare two live data views
  cja_auto_sdr --diff dv_prod_12345 dv_staging_67890
  cja_auto_sdr --diff "Production Analytics" "Staging Analytics"

  # Save a snapshot for later comparison
  cja_auto_sdr dv_12345 --snapshot ./snapshots/baseline.json

  # Compare current state against a saved snapshot
  cja_auto_sdr dv_12345 --diff-snapshot ./snapshots/baseline.json

  # Diff output options
  cja_auto_sdr --diff dv_A dv_B --format html --output-dir ./reports
  cja_auto_sdr --diff dv_A dv_B --format all
  cja_auto_sdr --diff dv_A dv_B --changes-only
  cja_auto_sdr --diff dv_A dv_B --summary

  # Advanced diff options
  cja_auto_sdr --diff dv_A dv_B --ignore-fields description,title
  cja_auto_sdr --diff dv_A dv_B --diff-labels Production Staging

  # Auto-snapshot: automatically save snapshots during diff for audit trail
  cja_auto_sdr --diff dv_A dv_B --auto-snapshot
  cja_auto_sdr --diff dv_A dv_B --auto-snapshot --snapshot-dir ./history
  cja_auto_sdr --diff dv_A dv_B --auto-snapshot --keep-last 10

  # --- Quick UX Features ---

  # Quick stats without full report
  cja_auto_sdr dv_12345 --stats
  cja_auto_sdr dv_1 dv_2 dv_3 --stats

  # Stats in JSON format for scripting
  cja_auto_sdr dv_12345 --stats --format json
  cja_auto_sdr dv_12345 --stats --format json --output -    # JSON to stdout

  # Open file after generation
  cja_auto_sdr dv_12345 --open

  # List data views in JSON format (for scripting/piping)
  cja_auto_sdr --list-dataviews --format json
  cja_auto_sdr --list-dataviews --format json --output -    # JSON to stdout

  # List connections with dataset details when available
  cja_auto_sdr --list-connections
  cja_auto_sdr --list-connections --format json
  cja_auto_sdr --list-connections --format csv --output connections.csv

  # List data views with backing connection and dataset information when available
  cja_auto_sdr --list-datasets
  cja_auto_sdr --list-datasets --format json
  cja_auto_sdr --list-datasets --format csv --output datasets.csv

  # --- Profile Management ---

  # List all available profiles
  cja_auto_sdr --profile-list

  # Use a named profile
  cja_auto_sdr --profile client-a --list-dataviews
  cja_auto_sdr -p client-a "My Data View" --format excel

  # Create a new profile interactively
  cja_auto_sdr --profile-add client-c

  # Test profile credentials
  cja_auto_sdr --profile-test client-a

  # Show profile configuration (secrets masked)
  cja_auto_sdr --profile-show client-a

  # Import profile non-interactively from JSON/.env file
  cja_auto_sdr --profile-import client-d ./client-d.env
  cja_auto_sdr --profile-import client-d ./client-d.json --profile-overwrite

  # Use profile via environment variable
  export CJA_PROFILE=client-a
  cja_auto_sdr --list-dataviews

Note:
  At least one data view ID or name is required for SDR, stats, and diff comparison modes.
  Use 'cja_auto_sdr --help' to see all options.

Exit Codes:
  0 - Success (diff: no differences found)
  1 - Error occurred
  2 - Policy threshold exceeded or invalid command-line usage (diff changes, quality gate, or governance threshold)
  3 - Diff warning threshold exceeded (--warn-threshold)

Requirements:
  Python 3.11 or higher required. Verify with: python3 --version
        """,
    )

    parser.add_argument(
        "--version",
        "-V",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Show program version and exit",
    )

    parser.add_argument(
        "--exit-codes", action="store_true", help="Display a table of all exit codes and their meaning, then exit"
    )

    parser.add_argument(
        "--explain-exit-code",
        type=_int_checked_by("explain_exit_code(), which has a text for every number"),
        metavar="CODE",
        dest="explain_exit_code",
        help="Explain a single exit code and exit (e.g. --explain-exit-code 2)",
    )

    parser.add_argument(
        "--completion",
        choices=["bash", "zsh", "fish"],
        metavar="SHELL",
        help="Print shell completion activation script for SHELL (bash, zsh, fish) and exit",
    )

    parser.add_argument(
        "data_views",
        nargs="*",
        metavar="DATA_VIEW_ID_OR_NAME",
        help="Data view IDs (e.g., dv_12345) or exact names (use quotes for names with spaces). "
        "If a name matches multiple data views, all will be processed. "
        "At least one required unless using --version, --list-dataviews, etc.",
    )

    parser.add_argument(
        "--batch",
        action="store_true",
        help="Enable batch processing mode: process multiple data views in parallel",
    )

    parser.add_argument(
        "--workers",
        type=str,
        default="auto",
        help=f"Number of parallel workers for batch mode (1-{MAX_BATCH_WORKERS}). "
        f'Use "auto" (default) for detection based on CPU cores and data view count',
    )

    parser.add_argument(
        "--output-dir",
        type=str,
        default=os.environ.get("OUTPUT_DIR", "."),
        help="Output directory for generated files (default: current directory, or OUTPUT_DIR env var)",
    )

    parser.add_argument(
        "--config-file",
        "--config",
        dest="config_file",
        type=str,
        default="config.json",
        help="Path to CJA configuration file (default: config.json). --config is a second name for this option. "
        "A file given here is used before CJA_PROFILE and the environment variables, and it cannot be given "
        "together with --profile",
    )

    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Continue processing remaining data views if one fails (still exits 1 if any failed)",
    )

    parser.add_argument(
        "--log-level",
        type=str,
        default=os.environ.get("LOG_LEVEL", "INFO"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging level (default: INFO, or LOG_LEVEL environment variable)",
    )

    parser.add_argument(
        "--log-format",
        type=str,
        default=os.environ.get("LOG_FORMAT", "text"),
        choices=["text", "json"],
        help='Log output format: "text" (default, or LOG_FORMAT environment variable) '
        'for human-readable, "json" for structured logging (Splunk, ELK, CloudWatch compatible)',
    )

    parser.add_argument(
        "--production",
        action="store_true",
        help="Enable production mode (minimal logging for maximum performance)",
    )

    parser.add_argument(
        "--enable-cache",
        action="store_true",
        help="Enable validation result caching (50-90%% faster on repeated validations)",
    )

    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear validation cache before processing (use with --enable-cache for fresh validation)",
    )

    parser.add_argument(
        "--cache-size",
        type=_int_checked_by("generator._main_impl()"),
        default=DEFAULT_CACHE_SIZE,
        help=f"Maximum number of cached validation results (default: {DEFAULT_CACHE_SIZE})",
    )

    parser.add_argument(
        "--cache-ttl",
        type=_int_checked_by("generator._main_impl()"),
        default=DEFAULT_CACHE_TTL,
        help=f"Cache time-to-live in seconds (default: {DEFAULT_CACHE_TTL} = 1 hour)",
    )

    parser.add_argument(
        "--max-retries",
        type=_int_checked_by("generator._main_impl()"),
        default=int(_safe_env_number("MAX_RETRIES", DEFAULT_RETRY_CONFIG["max_retries"], int)),
        help=f"Maximum API retry attempts (default: {DEFAULT_RETRY_CONFIG['max_retries']}, or MAX_RETRIES env var)",
    )

    parser.add_argument(
        "--retry-base-delay",
        type=_finite_float,
        default=float(_safe_env_number("RETRY_BASE_DELAY", DEFAULT_RETRY_CONFIG["base_delay"], float)),
        help=f"Initial retry delay in seconds (default: {DEFAULT_RETRY_CONFIG['base_delay']}, or RETRY_BASE_DELAY env var)",
    )

    parser.add_argument(
        "--retry-max-delay",
        type=_finite_float,
        default=float(_safe_env_number("RETRY_MAX_DELAY", DEFAULT_RETRY_CONFIG["max_delay"], float)),
        help=f"Maximum retry delay in seconds (default: {DEFAULT_RETRY_CONFIG['max_delay']}, or RETRY_MAX_DELAY env var)",
    )

    # ==================== RELIABILITY/PERFORMANCE ARGUMENTS ====================

    reliability_group = parser.add_argument_group(
        "Reliability & Performance",
        "Options for API resilience and performance tuning",
    )

    reliability_group.add_argument(
        "--api-auto-tune",
        action="store_true",
        help="Measure API response times and log a suggested number of API workers. The scope is one data view, "
        "which needs three requests that start together, so the suggestion does not change the run. "
        "Only the limits --api-min-workers and --api-max-workers have an effect",
    )

    reliability_group.add_argument(
        "--api-min-workers",
        type=_min_int(1),
        default=1,
        metavar="N",
        help="Minimum API workers for each data view (default: 1, requires --api-auto-tune). "
        "A value above 3 has no further effect",
    )

    reliability_group.add_argument(
        "--api-max-workers",
        type=_min_int(1),
        default=10,
        metavar="N",
        help="Maximum API workers for each data view (default: 10, requires --api-auto-tune). "
        "With 1 or 2, fewer requests run at the same time",
    )

    reliability_group.add_argument(
        "--circuit-breaker",
        action="store_true",
        help="Count failed API requests and reject new ones after repeated failures. The scope is one data view, "
        "which needs three requests that start together, so it normally rejects none. "
        "It does not stop the requests of the other data views in a batch",
    )

    reliability_group.add_argument(
        "--circuit-failure-threshold",
        type=_min_int(1),
        default=5,
        metavar="N",
        help="Consecutive failures before opening circuit (default: 5, requires --circuit-breaker)",
    )

    reliability_group.add_argument(
        "--circuit-timeout",
        type=_min_float(0),
        default=30.0,
        metavar="SECONDS",
        help="Seconds before attempting recovery from open circuit (default: 30, requires --circuit-breaker)",
    )

    reliability_group.add_argument(
        "--shared-cache",
        action="store_true",
        help="Share validation cache across batch workers (requires --batch and --enable-cache). "
        "Enables cache reuse across data views for common validation patterns",
    )

    parser.add_argument(
        "--format",
        type=str,
        default=None,
        choices=[
            "console",
            "excel",
            "csv",
            "json",
            "html",
            "markdown",
            "notion",
            "ossie",
            "all",
            "reports",
            "data",
            "ci",
        ],
        help="Output format: excel, csv, json, html, markdown, notion, ossie, all, or shorthand (reports=excel+markdown, data=csv+json, ci=json+markdown). ossie writes an Apache Ossie model and a portability report and is not part of all or the shorthands. Default: excel for SDR, console for diff",
    )

    parser.add_argument(
        "--json-typed",
        action="store_true",
        dest="json_typed",
        help="Emit versioned typed JSON that keeps nested objects, lists, booleans, and numbers native (requires --format json)",
    )

    parser.add_argument(
        "--dry-run",
        "--validate-only",
        action="store_true",
        dest="dry_run",
        help="Validate configuration and connectivity without generating reports. "
        "With --prune-snapshots, list the files to delete and delete nothing",
    )

    parser.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="Quiet mode — suppress progress output and banners. Errors (stderr) and final file paths still print",
    )

    discovery_group = parser.add_argument_group(
        "Discovery",
        "Commands to explore available CJA resources (mutually exclusive)",
    )
    discovery_mx = discovery_group.add_mutually_exclusive_group()

    discovery_mx.add_argument(
        "--list-dataviews",
        action="store_true",
        help="List all accessible data views and exit (no data view ID required)",
    )

    discovery_mx.add_argument(
        "--list-connections",
        action="store_true",
        help="List all accessible connections, including dataset details when available, and exit",
    )

    discovery_mx.add_argument(
        "--list-datasets",
        action="store_true",
        help="List all data views with backing connection and dataset information when available, then exit",
    )

    discovery_mx.add_argument(
        "--describe-dataview",
        type=str,
        metavar="DATA_VIEW_ID_OR_NAME",
        help="Show detailed metadata and component counts for a single data view. Accepts a data view ID (dv_...) or name. Honors --name-match. Ignores --filter, --exclude, --sort, and --limit.",
    )

    discovery_mx.add_argument(
        "--list-metrics",
        type=str,
        metavar="DATA_VIEW_ID_OR_NAME",
        help="List all metrics in a data view (supports --filter, --exclude, --sort, --limit). Accepts a data view ID (dv_...) or name. Honors --name-match.",
    )

    discovery_mx.add_argument(
        "--list-dimensions",
        type=str,
        metavar="DATA_VIEW_ID_OR_NAME",
        help="List all dimensions in a data view (supports --filter, --exclude, --sort, --limit). Accepts a data view ID (dv_...) or name. Honors --name-match.",
    )

    discovery_mx.add_argument(
        "--list-segments",
        type=str,
        metavar="DATA_VIEW_ID_OR_NAME",
        help="List all segments/filters scoped to a data view (supports --filter, --exclude, --sort, --limit). Accepts a data view ID (dv_...) or name. Honors --name-match.",
    )

    discovery_mx.add_argument(
        "--list-calculated-metrics",
        type=str,
        metavar="DATA_VIEW_ID_OR_NAME",
        help="List all calculated metrics for a data view (supports --filter, --exclude, --sort, --limit). Accepts a data view ID (dv_...) or name. Honors --name-match.",
    )

    parser.add_argument(
        "--sort",
        type=str,
        dest="discovery_sort",
        metavar="FIELD",
        help='Sort discovery list/inspection output by field (supported fields vary by command; prefix "-" for descending), '
        "e.g. --sort name, --sort=-name, or --sort=-id",
    )

    parser.add_argument(
        "--skip-validation",
        action="store_true",
        help="Skip data quality validation for faster processing (20-30%% faster)",
    )

    parser.add_argument("--sample-config", action="store_true", help="Generate a sample configuration file and exit")

    parser.add_argument(
        "--validate-config",
        action="store_true",
        help="Validate configuration and API connectivity without processing any data views",
    )

    parser.add_argument(
        "--show-config",
        action="store_true",
        help="Show where the credential comes from, without an API call: every source that holds a value, "
        "the path of each file, the masked client ID, and any notices. Use --format json for JSON output",
    )

    parser.add_argument(
        "--config-status",
        action="store_true",
        help="Show configuration status (source, fields, masked credentials) without API call. "
        "Faster than --validate-config for quick troubleshooting",
    )

    parser.add_argument(
        "--config-json",
        action="store_true",
        help="Output --config-status as machine-readable JSON (for scripting and CI/CD)",
    )

    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        dest="assume_yes",
        help="Skip confirmation prompts (e.g., for large batch operations)",
    )

    parser.add_argument(
        "--max-issues",
        type=_int_checked_by("generator._main_impl()"),
        default=0,
        metavar="N",
        help="Limit data quality issues to top N by severity (0 = show all, default: 0)",
    )

    parser.add_argument(
        "--fail-on-quality",
        type=str.upper,
        choices=list(QUALITY_SEVERITY_ORDER),
        metavar="SEVERITY",
        help="Exit with code 2 when quality issues at or above SEVERITY are found (CRITICAL, HIGH, MEDIUM, LOW, INFO)",
    )

    parser.add_argument(
        "--quality-report",
        type=str,
        choices=["json", "csv"],
        metavar="FORMAT",
        help="Generate standalone quality issues report only (json or csv) without SDR files",
    )

    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="Opt-in exploratory mode: allow partial SDR output when component fetches or validation runtime fail. "
        "Default is strict fail-closed behavior.",
    )

    parser.add_argument(
        "--quality-policy",
        type=str,
        metavar="PATH",
        help="Load quality defaults from JSON file (e.g. policy.json). Supported keys: fail_on_quality, quality_report, "
        "max_issues, allow_partial. "
        "Explicit CLI flags take precedence over policy values",
    )

    # ==================== UX ENHANCEMENT ARGUMENTS ====================

    parser.add_argument(
        "--show-timings",
        action="store_true",
        help="Display performance timing breakdown after processing (API calls, validation, output generation)",
    )

    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the generated file(s) in the default application after creation",
    )

    parser.add_argument(
        "--stats",
        action="store_true",
        help="Show quick statistics about data view(s) without generating full reports. "
        "Displays counts of metrics, dimensions, and basic info",
    )

    parser.add_argument(
        "--interactive",
        "-i",
        action="store_true",
        help="Launch interactive mode for guided SDR generation. "
        "Walks through: (1) data view selection, (2) output format, "
        "(3) inventory options (segments, calculated metrics, derived fields). "
        "Ideal for new users or one-off generation tasks",
    )

    parser.add_argument(
        "--name-match",
        type=str,
        choices=["exact", "insensitive", "fuzzy"],
        default="exact",
        help="Data view name matching mode: exact (default), case-insensitive, or fuzzy nearest match",
    )

    parser.add_argument(
        "--output",
        type=str,
        metavar="PATH",
        help='Output file path. Use "-" or "stdout" to write to standard output (JSON/CSV only). '
        "For stdout, implies --quiet to suppress other output",
    )

    parser.add_argument(
        "--run-summary-json",
        type=str,
        metavar="PATH",
        help='Write a machine-readable run summary JSON (all modes). Use "-" or "stdout" for stdout.',
    )

    # ==================== DIFF COMPARISON ARGUMENTS ====================

    diff_group = parser.add_argument_group("Diff Comparison", "Options for comparing data views")

    diff_group.add_argument(
        "--diff",
        action="store_true",
        help="Compare two data views. Provide exactly 2 data view IDs/names as positional arguments",
    )

    diff_group.add_argument(
        "--snapshot",
        type=str,
        metavar="FILE",
        help="Save a snapshot of the data view to a JSON file (use with single data view)",
    )

    diff_group.add_argument(
        "--list-snapshots",
        action="store_true",
        help="List snapshots from --snapshot-dir (optional DATA_VIEW_ID filters via positional args)",
    )

    diff_group.add_argument(
        "--prune-snapshots",
        action="store_true",
        help="Apply retention policies to snapshots in --snapshot-dir without running a diff",
    )

    diff_group.add_argument(
        "--diff-snapshot",
        type=str,
        metavar="FILE",
        help="Compare data view against a saved snapshot file",
    )

    diff_group.add_argument(
        "--compare-with-prev",
        action="store_true",
        help="Compare data view against its most recent snapshot in --snapshot-dir (default: ./snapshots)",
    )

    diff_group.add_argument(
        "--compare-snapshots",
        nargs=2,
        metavar=("SOURCE", "TARGET"),
        help="Compare two snapshot files directly (no API calls required). "
        "Example: --compare-snapshots baseline.json current.json",
    )

    diff_group.add_argument(
        "--changes-only",
        action="store_true",
        help="Only show changed items in diff output (hide unchanged)",
    )

    diff_group.add_argument("--summary", action="store_true", help="Show summary statistics only (no detailed changes)")

    diff_group.add_argument(
        "--ignore-fields",
        type=str,
        metavar="FIELDS",
        help='Comma-separated list of fields to ignore during comparison (e.g., "description,title")',
    )

    diff_group.add_argument(
        "--diff-labels",
        nargs=2,
        metavar=("SOURCE", "TARGET"),
        help="Custom labels for the two sides of the comparison (default: Source, Target)",
    )

    diff_group.add_argument(
        "--show-only",
        type=str,
        metavar="TYPES",
        help="Filter diff output to show only specific change types. "
        'Comma-separated list: added,removed,modified,unchanged (e.g., "added,modified")',
    )

    diff_group.add_argument(
        "--metrics-only",
        action="store_true",
        help="Only include metrics (exclude dimensions). Works for both SDR generation and diff comparison",
    )

    diff_group.add_argument(
        "--dimensions-only",
        action="store_true",
        help="Only include dimensions (exclude metrics). Works for both SDR generation and diff comparison",
    )

    diff_group.add_argument(
        "--extended-fields",
        action="store_true",
        help="Use extended field comparison including attribution, format, bucketing, "
        "persistence settings (default: basic fields only)",
    )

    diff_group.add_argument(
        "--include-metadata-changes",
        action="store_true",
        help="Count data view name, owner, and description changes as changes for exit codes and change detection "
        "(default: reported but not counted)",
    )

    diff_group.add_argument(
        "--side-by-side",
        action="store_true",
        help="Show side-by-side comparison view for modified items (console and markdown)",
    )

    diff_group.add_argument("--no-color", action="store_true", help="Disable ANSI color codes in console output")

    diff_group.add_argument(
        "--color-theme",
        type=str,
        choices=["default", "accessible"],
        default="default",
        help='Color theme for diff output: "default" (green/red) or "accessible" (blue/orange for accessibility)',
    )

    diff_group.add_argument(
        "--quiet-diff",
        action="store_true",
        help="Suppress diff output, only return exit code (0=no changes, 2=changes found)",
    )

    diff_group.add_argument(
        "--reverse-diff",
        action="store_true",
        help="Reverse the comparison direction (swap source and target)",
    )

    diff_group.add_argument(
        "--warn-threshold",
        type=_min_float(0),
        metavar="PERCENT",
        help="Exit with code 3 if change percentage exceeds threshold (e.g., --warn-threshold 10)",
    )

    diff_group.add_argument(
        "--group-by-field",
        action="store_true",
        help="Group changes by field name instead of by component",
    )

    diff_group.add_argument(
        "--group-by-field-limit",
        type=_min_int(0),
        default=10,
        metavar="N",
        help="Max items per section in --group-by-field output (default: 10, 0 = unlimited)",
    )

    diff_group.add_argument(
        "--diff-output",
        type=str,
        metavar="FILE",
        help="Write diff output directly to file instead of stdout",
    )

    diff_group.add_argument(
        "--format-pr-comment",
        action="store_true",
        help="Output in GitHub/GitLab PR comment format (markdown with collapsible details)",
    )

    diff_group.add_argument(
        "--auto-snapshot",
        action="store_true",
        help="Automatically save snapshots of data views during diff comparison. "
        "Creates timestamped snapshots in --snapshot-dir for audit trail",
    )

    diff_group.add_argument(
        "--auto-prune",
        action="store_true",
        help=(
            "When used with --auto-snapshot, automatically apply default retention "
            f"(--keep-last {DEFAULT_AUTO_PRUNE_KEEP_LAST} and --keep-since {DEFAULT_AUTO_PRUNE_KEEP_SINCE}) "
            "if explicit retention flags are not provided"
        ),
    )

    diff_group.add_argument(
        "--snapshot-dir",
        type=str,
        default="./snapshots",
        metavar="DIR",
        help="Directory for auto-saved snapshots (default: ./snapshots). Used with --auto-snapshot",
    )

    diff_group.add_argument(
        "--keep-last",
        type=_min_int(0),
        default=0,
        metavar="N",
        help="Retention policy: keep only the last N snapshots per data view (0 = keep all). Used with --auto-snapshot",
    )

    diff_group.add_argument(
        "--keep-since",
        type=str,
        default=None,
        metavar="PERIOD",
        help="Date-based retention: delete snapshots older than PERIOD. "
        "Formats: 7d (7 days), 2w (2 weeks), 1m (1 month), 30 (30 days). "
        "Used with --auto-snapshot. Can be combined with --keep-last.",
    )

    # ==================== PROFILE MANAGEMENT ARGUMENTS ====================

    profile_group = parser.add_argument_group(
        "Profile Management",
        "Manage organization/credential profiles stored in ~/.cja/orgs/",
    )

    parser.set_defaults(profile_given=False)
    profile_group.add_argument(
        "--profile",
        "-p",
        action=_ProfileFlagAction,
        type=str,
        metavar="NAME",
        default=os.environ.get("CJA_PROFILE"),
        help="Use named profile from ~/.cja/orgs/<NAME>/. Can also be set via CJA_PROFILE environment variable. "
        "Cannot be given together with --config-file",
    )

    profile_group.add_argument("--profile-list", action="store_true", help="List all available profiles and exit")

    profile_group.add_argument("--profile-add", type=str, metavar="NAME", help="Create a new profile interactively")

    profile_group.add_argument(
        "--profile-test",
        type=str,
        metavar="NAME",
        help="Test a profile against Adobe. Reports sign-in and the data views call separately. "
        "Use --format json for JSON output",
    )

    profile_group.add_argument(
        "--profile-show",
        type=str,
        metavar="NAME",
        help="Show profile configuration (with masked secrets)",
    )

    profile_group.add_argument(
        "--profile-import",
        nargs=2,
        metavar=("NAME", "FILE"),
        help="Import profile credentials from JSON/.env file (or profile directory) without prompts",
    )

    profile_group.add_argument(
        "--profile-overwrite",
        action="store_true",
        help="Allow --profile-import to overwrite an existing profile",
    )

    # ==================== GIT INTEGRATION ARGUMENTS ====================

    git_group = parser.add_argument_group("Git Integration", "Options for version-controlled snapshots")

    git_group.add_argument(
        "--git-commit",
        action="store_true",
        help="Save snapshot in Git-friendly format and commit to Git repository. "
        "Creates separate JSON files (metrics.json, dimensions.json, metadata.json) "
        "for easy diffing in Git",
    )

    git_group.add_argument(
        "--git-push",
        action="store_true",
        help="Push to remote after committing (requires --git-commit)",
    )

    git_group.add_argument(
        "--git-message",
        type=str,
        metavar="MESSAGE",
        help="Custom message for Git commit (used with --git-commit)",
    )

    git_group.add_argument(
        "--git-dir",
        type=str,
        default="./sdr-snapshots",
        metavar="DIR",
        help="Directory for Git-tracked snapshots (default: ./sdr-snapshots). "
        "Will be initialized as Git repo if not already",
    )

    git_group.add_argument(
        "--git-init",
        action="store_true",
        help="Initialize a new Git repository for snapshots at --git-dir location",
    )

    # ==================== DERIVED FIELD INVENTORY ARGUMENTS ====================

    derived_group = parser.add_argument_group(
        "Derived Field Inventory",
        "Include summary inventory of derived fields in SDR output",
    )

    derived_group.add_argument(
        "--include-derived",
        action="store_true",
        dest="include_derived_inventory",
        help='Include derived field inventory in SDR output. Adds a "Derived Fields" sheet/section '
        "with complexity scores, functions used, and logic summaries. "
        "Note: For SDR generation only; not used in snapshot diff comparisons since derived "
        "fields are already captured in standard metrics/dimensions output.",
    )

    # ==================== CALCULATED METRICS INVENTORY ARGUMENTS ====================

    calc_metrics_group = parser.add_argument_group(
        "Calculated Metrics Inventory",
        "Include summary inventory of calculated metrics in SDR output",
    )

    calc_metrics_group.add_argument(
        "--include-calculated",
        action="store_true",
        dest="include_calculated_metrics",
        help='Include calculated metrics inventory in SDR output. Adds a "Calculated Metrics" sheet/section '
        "with complexity scores, formula summaries, and metric references",
    )

    # ==================== SEGMENTS INVENTORY ARGUMENTS ====================

    segments_group = parser.add_argument_group(
        "Segments Inventory",
        "Include summary inventory of segments (filters) in SDR output",
    )

    segments_group.add_argument(
        "--include-segments",
        action="store_true",
        dest="include_segments_inventory",
        help='Include segments inventory in SDR output. Adds a "Segments" sheet/section '
        "with complexity scores, definition summaries, and dimension/metric references",
    )

    # ==================== INVENTORY-ONLY MODE ====================

    inventory_only_group = parser.add_argument_group(
        "Inventory-Only Mode",
        "Generate output with only inventory sheets (no standard SDR content)",
    )

    inventory_only_group.add_argument(
        "--inventory-only",
        action="store_true",
        dest="inventory_only",
        help="Output only inventory sheets (Calculated Metrics, Segments, Derived Fields). "
        "Skips standard SDR sheets (Metadata, Data Quality, DataView, Metrics, Dimensions). "
        "Requires at least one --include-* flag.",
    )

    inventory_only_group.add_argument(
        "--inventory-summary",
        action="store_true",
        dest="inventory_summary",
        help="Display quick inventory statistics without generating full output files. "
        "Shows counts, complexity distribution, and high-complexity warnings. "
        "Requires at least one --include-* flag. Cannot be used with --inventory-only.",
    )

    inventory_only_group.add_argument(
        "--include-all-inventory",
        action="store_true",
        dest="include_all_inventory",
        help="Enable all inventory options. In SDR mode, enables --include-segments, "
        "--include-calculated, and --include-derived. In snapshot/snapshot-diff modes "
        "(--snapshot, --diff-snapshot, --compare-snapshots, --compare-with-prev) and "
        "with --git-commit, enables only --include-segments and --include-calculated "
        "(derived fields are not supported there).",
    )

    # ==================== ORG-WIDE ANALYSIS ARGUMENTS ====================

    org_group = parser.add_argument_group(
        "Org-Wide Analysis",
        "Analyze component distribution across all data views in the organization",
    )

    org_group.add_argument(
        "--org-report",
        action="store_true",
        help="Generate org-wide component analysis report. Analyzes all accessible "
        "data views to show component distribution, similarity matrix, and "
        "governance recommendations. No data view arguments required.",
    )

    org_group.add_argument(
        "--filter",
        type=str,
        metavar="PATTERN",
        dest="org_filter",
        help="For discovery commands and --org-report: include only data views whose name matches this regex pattern "
        '(e.g., "Prod.*" or "prod|production"). Avoid complex nested quantifiers',
    )

    org_group.add_argument(
        "--exclude",
        type=str,
        metavar="PATTERN",
        dest="org_exclude",
        help="For discovery commands and --org-report: exclude data views whose name matches this regex pattern "
        '(e.g., "Test.*|Dev.*|sandbox"). Avoid complex nested quantifiers',
    )

    org_group.add_argument(
        "--limit",
        type=_int_checked_by("the validation of --org-report and the discovery commands"),
        metavar="N",
        dest="org_limit",
        help="For discovery commands and --org-report: limit the number of data views to analyze (useful for testing or large orgs)",
    )

    org_group.add_argument(
        "--core-threshold",
        type=_bounded_float(0.0, 1.0),
        default=0.5,
        metavar="PERCENT",
        help='Threshold for "core" components as fraction of data views '
        "(default: 0.5 = components in >= 50%% of DVs are core)",
    )

    org_group.add_argument(
        "--core-min-count",
        type=_min_int(1),
        metavar="N",
        help='Minimum absolute count for "core" components (overrides --core-threshold). '
        "E.g., --core-min-count 5 means components in >= 5 DVs are core",
    )

    org_group.add_argument(
        "--overlap-threshold",
        type=_bounded_float(0.0, 1.0),
        default=0.8,
        metavar="PERCENT",
        help='Threshold for "high overlap" pairs in similarity analysis '
        "(default: 0.8). Note: For governance checks (--fail-on-threshold), "
        "values above 0.9 are capped at 90%% to ensure duplicate detection",
    )

    org_group.add_argument(
        "--skip-similarity",
        action="store_true",
        help="Skip the O(n^2) pairwise similarity matrix calculation. Useful for very large orgs with many data views",
    )

    org_group.add_argument(
        "--similarity-max-dvs",
        type=_min_int(0),
        metavar="N",
        dest="org_similarity_max_dvs",
        default=250,
        help="Guardrail to skip similarity when data views exceed N (default: 250). "
        "Use --force-similarity to override.",
    )

    org_group.add_argument(
        "--force-similarity",
        action="store_true",
        dest="org_force_similarity",
        help="Force similarity matrix even if guardrails would skip it",
    )

    org_group.add_argument(
        "--include-names",
        action="store_true",
        dest="org_include_names",
        help="Include component names in the report (slower - requires fetching full component details)",
    )

    org_group.add_argument(
        "--org-summary",
        action="store_true",
        help="Show only summary statistics, suppress detailed component lists",
    )

    org_group.add_argument(
        "--org-verbose",
        action="store_true",
        help="Has no effect at present: the report already holds the full component lists",
    )

    # Component type breakdown (enabled by default)
    org_group.add_argument(
        "--no-component-types",
        action="store_true",
        dest="no_component_types",
        help="Disable component type breakdown (standard vs derived metrics/dimensions)",
    )

    # Metadata
    org_group.add_argument(
        "--include-metadata",
        action="store_true",
        dest="org_include_metadata",
        help="Include data view metadata (owner, creation/modification dates, descriptions)",
    )

    # Drift detection
    org_group.add_argument(
        "--include-drift",
        action="store_true",
        dest="org_include_drift",
        help="Include component drift details showing exact differences between similar DV pairs",
    )

    org_group.add_argument(
        "--org-shared-client",
        action="store_true",
        dest="org_shared_client",
        help="Use a single shared cjapy client across threads. WARNING: This is experimental "
        "and may cause race conditions if cjapy is not thread-safe. Use only if you have "
        "tested with your cjapy version. Default creates one client per thread (safer)",
    )

    # Sampling options
    org_group.add_argument(
        "--sample",
        type=_int_checked_by("ORG_REPORT_MODE_SCOPED_OPTION_SPECS"),
        metavar="N",
        dest="org_sample_size",
        help="Randomly sample N data views (useful for very large orgs)",
    )

    org_group.add_argument(
        "--sample-seed",
        type=_int_checked_by("nobody, because every integer is a valid seed"),
        metavar="SEED",
        dest="org_sample_seed",
        help="Random seed for reproducible sampling",
    )

    org_group.add_argument(
        "--sample-stratified",
        action="store_true",
        dest="org_sample_stratified",
        help="Stratify sample by data view name prefix",
    )

    # Caching options
    org_group.add_argument(
        "--use-cache",
        action="store_true",
        dest="org_use_cache",
        help="Enable caching of data view components for faster repeat runs",
    )

    org_group.add_argument(
        "--cache-max-age",
        type=_min_int(0),
        metavar="HOURS",
        default=24,
        dest="org_cache_max_age",
        help="Maximum cache age in hours (default: 24)",
    )

    org_group.add_argument(
        "--refresh-cache",
        action="store_true",
        dest="org_clear_cache",
        help="Clear the org-report cache and fetch fresh data",
    )

    org_group.add_argument(
        "--validate-cache",
        action="store_true",
        dest="org_validate_cache",
        help="Validate cached entries against data view modification timestamps before using",
    )

    org_group.add_argument(
        "--memory-warning",
        type=_min_int(0),
        metavar="MB",
        default=100,
        dest="org_memory_warning",
        help="Warn if component index estimated memory exceeds this threshold in MB (default: 100, 0 to disable)",
    )

    org_group.add_argument(
        "--memory-limit",
        type=_min_int(0),
        metavar="MB",
        default=None,
        dest="org_memory_limit",
        help="Abort if component index exceeds this size in MB. Protects against OOM for very large orgs (default: no limit)",
    )

    # Clustering options
    org_group.add_argument(
        "--cluster",
        action="store_true",
        dest="org_cluster",
        help="Enable hierarchical clustering to group related data views (requires 'clustering' extra: uv pip install 'cja-auto-sdr[clustering]')",
    )

    org_group.add_argument(
        "--cluster-method",
        type=str,
        choices=["average", "complete"],
        default="average",
        dest="org_cluster_method",
        help="Clustering linkage method: average (recommended) or complete. Both work correctly with Jaccard distances",
    )

    # Feature 1: Governance exit codes
    org_group.add_argument(
        "--duplicate-threshold",
        type=_min_int(0),
        metavar="N",
        dest="org_duplicate_threshold",
        help="Maximum allowed high-similarity pairs (>=90%%). Exit with code 2 if exceeded when --fail-on-threshold is set",
    )

    org_group.add_argument(
        "--isolated-threshold",
        type=_bounded_float(0.0, 1.0),
        metavar="PERCENT",
        dest="org_isolated_threshold",
        help="Maximum isolated component percentage (0.0-1.0). Exit with code 2 if exceeded when --fail-on-threshold is set",
    )

    org_group.add_argument(
        "--fail-on-threshold",
        action="store_true",
        dest="org_fail_on_threshold",
        help="Enable exit code 2 when governance thresholds are exceeded (for CI/CD integration)",
    )

    # Feature 2: Org summary stats mode
    org_group.add_argument(
        "--org-stats",
        action="store_true",
        dest="org_stats_only",
        help="Quick summary stats only - skips similarity matrix and clustering for faster results",
    )

    # Feature 3: Naming convention audit
    org_group.add_argument(
        "--audit-naming",
        action="store_true",
        dest="org_audit_naming",
        help="Detect naming pattern inconsistencies (snake_case vs camelCase, stale prefixes, etc.)",
    )

    # Feature 4: Trending/drift report
    org_group.add_argument(
        "--compare-org-report",
        type=str,
        metavar="PREV.json",
        dest="org_compare_report",
        help="Compare current org-report to a previous JSON report for trending/drift analysis",
    )
    org_group.add_argument(
        "--trending-window",
        type=_int_checked_by("ORG_REPORT_MODE_SCOPED_OPTION_SPECS"),
        nargs="?",
        const=10,
        default=None,
        metavar="N",
        dest="trending_window",
        help="Show trending across the last N cached org-report snapshots (default: 10). "
        "Requires --org-report. Output appears in all requested formats.",
    )
    org_group.add_argument(
        "--list-org-report-snapshots",
        action="store_true",
        dest="list_org_report_snapshots",
        help="List cached org-report snapshots from the persistent trending history store",
    )
    org_group.add_argument(
        "--inspect-org-report-snapshot",
        type=str,
        metavar="FILE",
        dest="inspect_org_report_snapshot",
        help="Inspect one cached org-report snapshot JSON without running a fresh org-report",
    )
    org_group.add_argument(
        "--prune-org-report-snapshots",
        action="store_true",
        dest="prune_org_report_snapshots",
        help="Apply retention policies to cached org-report snapshots in the persistent trending history store",
    )
    org_group.add_argument(
        "--org-report-snapshot-org",
        type=str,
        metavar="ORG_ID",
        dest="org_report_snapshot_org",
        help="Filter org-report snapshot listing/pruning to one org ID",
    )
    org_group.add_argument(
        "--org-report-keep-last",
        type=_int_checked_by("_resolve_org_report_snapshot_prune_retention()"),
        default=0,
        metavar="N",
        dest="org_report_keep_last",
        help="For --prune-org-report-snapshots, keep only the last N snapshots per org (0 = keep all)",
    )
    org_group.add_argument(
        "--org-report-keep-since",
        type=str,
        default=None,
        metavar="PERIOD",
        dest="org_report_keep_since",
        help="For --prune-org-report-snapshots, delete org-report snapshots older than PERIOD (e.g. 30d, 12w)",
    )

    # Feature 5: Owner/team summary
    org_group.add_argument(
        "--owner-summary",
        action="store_true",
        dest="org_owner_summary",
        help="Group statistics by data view owner (requires --include-metadata)",
    )

    # Feature 6: Stale component heuristics
    org_group.add_argument(
        "--flag-stale",
        action="store_true",
        dest="org_flag_stale",
        help="Flag components with stale naming patterns (test, old, temp, deprecated, version suffixes, date patterns)",
    )

    # Lock stale-threshold control
    org_group.add_argument(
        "--lock-stale-threshold",
        type=_int_checked_by("ORG_REPORT_MODE_SCOPED_OPTION_SPECS"),
        metavar="SECONDS",
        default=3600,
        dest="org_lock_stale_threshold",
        help="Stale lease recovery threshold in seconds for the org-report concurrency lock (default: 3600)",
    )

    # --- Notion Integration --------------------------------------------------
    notion_group = parser.add_argument_group("Notion Integration")
    notion_group.add_argument(
        "--push-to-notion",
        type=str,
        default=None,
        metavar="JSON_FILE",
        dest="push_to_notion",
        help="Push an existing SDR JSON artifact to Notion without re-calling the CJA API. "
        "Mutually exclusive with generation flags. Requires NOTION_TOKEN and NOTION_PARENT_PAGE_ID env vars.",
    )
    notion_group.add_argument(
        "--notion-force-new",
        action="store_true",
        default=False,
        dest="notion_force_new",
        help="Force creation of a new Notion page even if one already exists for this data view. "
        "The new page ID replaces the old entry in .notion_pages.json.",
    )
    notion_group.add_argument(
        "--notion-database-id",
        type=str,
        default=None,
        dest="notion_database_id",
        help=(
            "Notion database ID for the SDR Registry. When set, each Notion publish "
            "also upserts a row in this database (keyed by Data View ID). Falls back "
            "to env var NOTION_DATABASE_ID if not provided."
        ),
    )
    notion_group.add_argument(
        "--notion-create-database",
        action="store_true",
        default=False,
        dest="notion_create_database",
        help=(
            "Create a fresh SDR Registry database under NOTION_PARENT_PAGE_ID on "
            "first run. Ignored if --notion-database-id (or NOTION_DATABASE_ID) is set."
        ),
    )
    notion_group.add_argument(
        "--notion-database-title",
        type=str,
        default=None,
        metavar="NAME",
        dest="notion_database_title",
        help=(
            "Title for the database created by --notion-create-database "
            "(default: 'CJA SDR Registry'). Falls back to env var NOTION_DATABASE_TITLE. "
            "Only applies when a new database is created; ignored when attaching an "
            "existing one with --notion-database-id."
        ),
    )
    notion_group.add_argument(
        "--notion-print-database-schema",
        action="store_true",
        default=False,
        dest="notion_print_database_schema",
        help="Print the canonical CJA SDR Registry database schema and exit. Needs no credentials.",
    )
    notion_group.add_argument(
        "--notion-repair-database",
        action="store_true",
        default=False,
        dest="notion_repair_database",
        help=(
            "Reconcile an existing CJA SDR Registry database with the canonical schema "
            "(add missing properties; never change or remove existing ones). Needs NOTION_TOKEN "
            "and a database id (--notion-database-id or NOTION_DATABASE_ID). Combine with --dry-run to preview."
        ),
    )
    notion_group.add_argument(
        "--notion-prune-orphans",
        action="store_true",
        default=False,
        dest="notion_prune_orphans",
        help=(
            "Archive detail pages left behind by --notion-force-new (tracked in "
            ".notion_pages.json under --output-dir). Pages go to Notion's trash "
            "(recoverable), not permanent deletion. Combine with --dry-run to preview."
        ),
    )

    # --- Watch Mode ----------------------------------------------------------
    watch_group = parser.add_argument_group("Watch")
    watch_group.add_argument(
        "--watch",
        nargs="+",
        metavar="DV_ID",
        dest="watch_data_views",
        default=None,
        help=(
            "Enter the watch loop for one or more data views. "
            "Requires --interval. Emits NDJSON events on stdout (cja-watch-event/v1)."
        ),
    )
    watch_group.add_argument(
        "--interval",
        type=str,
        metavar="PERIOD",
        dest="watch_interval",
        default=None,
        help="Watch loop cycle interval (e.g. 1h, 6h, 1d, 1w). Required with --watch.",
    )
    watch_group.add_argument(
        "--watch-threshold",
        type=_min_int(0),
        default=1,
        metavar="N",
        dest="watch_threshold",
        help=(
            "Minimum total change count to emit a `change` event. "
            "Pass 0 to emit every cycle including zero-change cycles (heartbeat). Default: 1."
        ),
    )

    # --- Agent Integration ---------------------------------------------------
    agent_group = parser.add_argument_group("Agent Integration")
    agent_group.add_argument(
        "--agent-mode",
        action="store_true",
        default=False,
        help=(
            "Agent-friendly preset: defaults to --format json --output - --log-format json. "
            "Existing stdout behavior still implies --quiet."
        ),
    )

    return parser


@overload
def parse_arguments(
    argv: list[str] | None = None, *, return_parser: Literal[False] = False, enable_autocomplete: bool = True
) -> argparse.Namespace: ...
@overload
def parse_arguments(
    argv: list[str] | None = None, *, return_parser: Literal[True], enable_autocomplete: bool = True
) -> argparse.ArgumentParser: ...
def parse_arguments(
    argv: list[str] | None = None,
    *,
    return_parser: bool = False,
    enable_autocomplete: bool = True,
) -> argparse.Namespace | argparse.ArgumentParser:
    """Build and parse CLI arguments.

    Args:
        argv: Optional argv list to parse. Defaults to sys.argv when None.
        return_parser: When True, return the configured parser without parsing.
        enable_autocomplete: Enable argcomplete integration when available.
    """
    parser = build_parser()

    # Enable shell tab-completion if argcomplete is installed
    if enable_autocomplete and _ARGCOMPLETE_AVAILABLE:
        argcomplete.autocomplete(parser)  # pragma: no cover

    if return_parser:
        return parser

    args = parser.parse_args(argv)
    # Record the user's own quiet choice (-q, -qy, --quiet) before any mode logic adjusts args.quiet.
    args.quiet_explicit = bool(getattr(args, "quiet", False))
    args.options_given = _given_dests(parser, argv)
    _apply_agent_mode_defaults(args, argv, known_long_options=_configured_long_options(parser))
    return args

"""Which command uses which option.

An option that the chosen command does not use must not be dropped in silence. This
module holds the one table that says which commands use an option, and
``describe_ineffective_options()`` turns the command line into warnings. ``generator.py``
prints them on stderr, and the exit code does not change.

The table is complete by test: ``tests/test_contract_option_scope.py`` fails when an
option of the parser has no entry here, and ``tests/test_contract_option_effects_integration.py``
runs every option in every command and compares what happens with what the table says.
So a new option needs a decision, and a wrong decision does not pass.

This module stays light: it imports nothing from the package.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping

__all__ = [
    "OPTION_COMMANDS",
    "OPTION_NEEDS",
    "OWN_WARNINGS",
    "SHARED_OPTIONS",
    "SINGLE_PURPOSE_COMMANDS",
    "active_command",
    "command_label",
    "describe_ineffective_options",
    "single_purpose_conflict",
]

# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
# A command is finer than a run mode: --list-metrics and --describe-dataview are one run
# mode, but they use different options. The name of a command is the parser dest of the
# flag that selects it. "sdr", "batch", "inventory_only" and "quality_report" are
# the ways to generate an SDR.

_COMMANDS_BY_RUN_MODE: Mapping[str, tuple[str, ...]] = {
    "profile_management": ("profile_list", "profile_import", "profile_add", "profile_test", "profile_show"),
    "discovery": (
        "list_dataviews",
        "list_connections",
        "list_datasets",
        "describe_dataview",
        "list_metrics",
        "list_dimensions",
        "list_segments",
        "list_calculated_metrics",
    ),
    "config_status": ("show_config", "config_status", "config_json"),
    "org_report_snapshots": (
        "list_org_report_snapshots",
        "inspect_org_report_snapshot",
        "prune_org_report_snapshots",
    ),
    "org_report": ("org_stats_only", "org_report"),
    "diff_snapshot": ("compare_with_prev", "diff_snapshot"),
    "notion_print_schema": ("notion_print_database_schema",),
    "watch": ("watch_data_views",),
}
"""Run mode -> its commands, in the order in which the dispatch looks at them."""


def active_command(args: argparse.Namespace, run_mode: str) -> str:
    """Return the command that *args* runs. *run_mode* is the value of the inferred ``RunMode``."""
    if run_mode == "sdr":
        if getattr(args, "quality_report", None):
            return "quality_report"
        if getattr(args, "inventory_only", False):
            return "inventory_only"
        several = len(getattr(args, "data_views", None) or []) > 1
        return "batch" if several or getattr(args, "batch", False) else "sdr"
    for command in _COMMANDS_BY_RUN_MODE.get(run_mode, ()):
        if getattr(args, command, None):
            return command
    return run_mode


def command_label(command: str, flags: Mapping[str, str]) -> str:
    """Return the command as text for a message, e.g. ``with --list-metrics``."""
    if command == "sdr":
        return "in SDR mode"
    return f"with {flags[command]}"


_CHECKED = frozenset({"sdr", "batch", "quality_report"})
_GENERATE = frozenset({"sdr", "batch", "inventory_only"})
_SDR = _GENERATE | {"quality_report"}
_LISTS = frozenset(
    {
        "list_dataviews",
        "list_connections",
        "list_datasets",
        "list_metrics",
        "list_dimensions",
        "list_segments",
        "list_calculated_metrics",
    }
)
_DISCOVERY = _LISTS | {"describe_dataview"}
_NAMED_DATA_VIEW = _DISCOVERY - {"list_dataviews", "list_connections", "list_datasets"}
_ORG = frozenset({"org_report", "org_stats_only"})
_ORG_SNAPSHOTS = frozenset({"list_org_report_snapshots", "inspect_org_report_snapshot", "prune_org_report_snapshots"})
_LIVE_SNAPSHOT_DIFF = frozenset({"compare_with_prev", "diff_snapshot"})
_DIFF = _LIVE_SNAPSHOT_DIFF | {"diff", "compare_snapshots"}
_CONFIG = frozenset({"show_config", "config_status", "config_json"})

SINGLE_PURPOSE_COMMANDS: Mapping[str, str] = {
    "push_to_notion": "it publishes to Notion",
    "notion_repair_database": "it changes a Notion database",
    "notion_prune_orphans": "it archives Notion pages",
    "watch_data_views": "it runs until it is stopped",
}
"""Commands that never run together with another command -> the reason.

Another command would run in place of these, and the user would believe that the work
was done. The validation rejects such a pair with exit 1. For every other pair of
commands the one that does not run is named in a warning.
"""

# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------

SHARED_OPTIONS: Mapping[str, str] = {
    "help": "it prints the help and exits before any command runs",
    "version": "it prints the version and exits before any command runs",
    "run_summary_json": "the run summary is written for every command",
    "agent_mode": "a preset that wrappers add to every call",
    "quiet": "a display setting that wrappers add to every call",
    "no_color": "a display setting that wrappers add to every call",
    "log_level": "a display setting that wrappers add to every call",
    "log_format": "a display setting that wrappers add to every call",
    "production": "a display setting that wrappers add to every call",
    "assume_yes": "it answers a question, and most commands ask none",
    "config_file": "wrappers name the credentials in every call, also for commands that need none",
    "profile": "wrappers name the credentials in every call, also for commands that need none",
    "max_retries": "a setting of the API client, which some commands do not need",
    "retry_base_delay": "a setting of the API client, which some commands do not need",
    "retry_max_delay": "a setting of the API client, which some commands do not need",
}
"""Options that are accepted with every command, without a warning -> the reason."""

OPTION_COMMANDS: Mapping[str, frozenset[str]] = {
    # Processing
    "data_views": _SDR
    | _DIFF - {"compare_snapshots"}
    | {"stats", "dry_run", "inventory_summary", "snapshot"}
    # These two take data view IDs as a filter.
    | {"list_snapshots", "prune_snapshots"},
    "batch": _SDR,
    # The wizard starts before these commands do.
    "interactive": _SDR
    | _ORG
    | _DIFF
    | {"stats", "dry_run", "inventory_summary", "snapshot", "list_snapshots", "prune_snapshots"},
    # One data view is a batch of one, so a script can pass these with any number of them.
    "workers": _GENERATE,
    "continue_on_error": _SDR | {"org_report"},
    "skip_validation": _GENERATE,
    # --inventory-only runs no validation, so there is nothing to cache or to limit.
    # The validation cache started empty in each run, and a run validates each data view once. So it never
    # saved time. The options stay until 4.0, so that scripts which pass them still work.
    "enable_cache": frozenset(),
    "clear_cache": frozenset(),
    "cache_size": frozenset(),
    "cache_ttl": frozenset(),
    "shared_cache": frozenset(),
    "api_auto_tune": _SDR,
    "api_min_workers": _SDR,
    "api_max_workers": _SDR,
    "circuit_breaker": _SDR,
    "circuit_failure_threshold": _SDR,
    "circuit_timeout": _SDR,
    "max_issues": _CHECKED,
    "fail_on_quality": _CHECKED,
    "quality_report": frozenset({"quality_report"}),
    "quality_policy": _CHECKED,
    "allow_partial": _GENERATE,
    "show_timings": _GENERATE,
    "name_match": _SDR
    | _NAMED_DATA_VIEW
    | _LIVE_SNAPSHOT_DIFF
    | {"diff", "snapshot", "stats", "dry_run", "inventory_summary"},
    # Output
    "output_dir": _SDR
    | _DIFF
    | _ORG
    | {"inventory_summary", "validate_config", "push_to_notion", "notion_prune_orphans"},
    # The diff commands use it only with "-", and print their own warning for a file.
    "output": _SDR
    | _DISCOVERY
    | _DIFF
    | _ORG
    | _ORG_SNAPSHOTS
    | {"stats", "inventory_summary", "list_snapshots", "prune_snapshots"},
    "format": _GENERATE
    | _DISCOVERY
    | _DIFF
    | _ORG
    | _ORG_SNAPSHOTS
    | {
        "stats",
        "inventory_summary",
        "list_snapshots",
        "prune_snapshots",
        "show_config",
        "profile_list",
        "profile_test",
    },
    "json_typed": _GENERATE,
    "open": _GENERATE,
    "metrics_only": _CHECKED | _DIFF,
    "dimensions_only": _CHECKED | _DIFF,
    "include_derived_inventory": _GENERATE | {"inventory_summary"},
    "include_calculated_metrics": _GENERATE | _DIFF - {"diff"} | {"inventory_summary", "snapshot"},
    "include_segments_inventory": _GENERATE | _DIFF - {"diff"} | {"inventory_summary", "snapshot"},
    "include_all_inventory": _GENERATE | _DIFF - {"diff"} | {"inventory_summary", "snapshot"},
    "inventory_only": frozenset({"inventory_only"}),
    # Discovery
    "org_filter": _LISTS | _ORG,
    "org_exclude": _LISTS | _ORG,
    "org_limit": _LISTS | _ORG,
    "discovery_sort": _LISTS,
    # Diff and snapshots
    "changes_only": _DIFF,
    "summary": _DIFF | {"org_report"},
    "ignore_fields": _DIFF,
    "diff_labels": _DIFF,
    "show_only": _DIFF,
    "extended_fields": _DIFF,
    "include_metadata_changes": _DIFF,
    "side_by_side": _DIFF,
    "color_theme": _DIFF,
    "quiet_diff": _DIFF,
    "reverse_diff": _DIFF,
    "warn_threshold": _DIFF,
    "group_by_field": _DIFF,
    "group_by_field_limit": _DIFF,
    "diff_output": _DIFF,
    "format_pr_comment": _DIFF,
    "auto_snapshot": _LIVE_SNAPSHOT_DIFF | {"diff"},
    "auto_prune": _LIVE_SNAPSHOT_DIFF | {"diff", "prune_snapshots"},
    "snapshot_dir": _LIVE_SNAPSHOT_DIFF | {"diff", "list_snapshots", "prune_snapshots"},
    "keep_last": _LIVE_SNAPSHOT_DIFF | {"diff", "prune_snapshots"},
    "keep_since": _LIVE_SNAPSHOT_DIFF | {"diff", "prune_snapshots"},
    # Profiles
    "profile_overwrite": frozenset({"profile_import"}),
    # Git
    "git_commit": _GENERATE,
    "git_push": _GENERATE,
    "git_message": _GENERATE,
    "git_dir": _GENERATE | {"git_init"},
    # Org report
    "core_threshold": _ORG,
    "core_min_count": _ORG,
    "overlap_threshold": _ORG,
    "skip_similarity": _ORG,
    "org_similarity_max_dvs": _ORG,
    "org_force_similarity": _ORG,
    "org_include_names": _ORG,
    "org_summary": frozenset({"org_report"}),
    # No writer of the org report reads it, so every command says that it has no effect.
    "org_verbose": frozenset(),
    "no_component_types": _ORG,
    "org_include_metadata": _ORG,
    "org_include_drift": _ORG,
    "org_shared_client": _ORG,
    "org_sample_size": _ORG,
    "org_sample_seed": _ORG,
    "org_sample_stratified": _ORG,
    "org_use_cache": _ORG,
    "org_cache_max_age": _ORG,
    "org_clear_cache": _ORG,
    "org_validate_cache": _ORG,
    "org_memory_warning": _ORG,
    "org_memory_limit": _ORG,
    "org_cluster": _ORG,
    "org_cluster_method": _ORG,
    "org_duplicate_threshold": _ORG,
    "org_isolated_threshold": _ORG,
    "org_fail_on_threshold": _ORG,
    "org_stats_only": _ORG,
    "org_audit_naming": _ORG,
    "org_compare_report": _ORG,
    "trending_window": _ORG,
    "org_owner_summary": _ORG,
    "org_flag_stale": _ORG,
    "org_lock_stale_threshold": _ORG,
    "org_report_snapshot_org": frozenset({"list_org_report_snapshots", "prune_org_report_snapshots"}),
    "org_report_keep_last": frozenset({"prune_org_report_snapshots"}),
    "org_report_keep_since": frozenset({"prune_org_report_snapshots"}),
    # Notion
    "notion_force_new": _GENERATE | {"push_to_notion"},
    "notion_database_id": _GENERATE | {"push_to_notion", "notion_repair_database", "org_report"},
    # A batch would create one database for each data view.
    "notion_create_database": _GENERATE - {"batch"} | {"push_to_notion", "org_report"},
    "notion_database_title": _GENERATE - {"batch"} | {"push_to_notion", "org_report"},
    # Watch
    "watch_interval": frozenset({"watch_data_views"}),
    "watch_threshold": frozenset({"watch_data_views"}),
    # Commands that change what another command does
    "dry_run": frozenset({"dry_run", "notion_repair_database", "notion_prune_orphans", "prune_snapshots"}),
    "config_json": _CONFIG,
    "org_report": _ORG,
}
"""Option (parser dest) -> the commands that use it.

The flags that select a command are not listed, except where another command uses them
too. An option that is neither here nor in ``SHARED_OPTIONS`` fails a test.
"""

OPTION_NEEDS: Mapping[str, tuple[str, ...]] = {
    "api_min_workers": ("api_auto_tune",),
    "api_max_workers": ("api_auto_tune",),
    "circuit_failure_threshold": ("circuit_breaker",),
    "circuit_timeout": ("circuit_breaker",),
    "group_by_field_limit": ("group_by_field",),
    "snapshot_dir": ("auto_snapshot", "compare_with_prev", "list_snapshots", "prune_snapshots"),
    "keep_last": ("auto_snapshot", "prune_snapshots"),
    "keep_since": ("auto_snapshot", "prune_snapshots"),
    "git_message": ("git_commit",),
    "git_dir": ("git_commit", "git_init"),
    "org_cache_max_age": ("org_use_cache",),
    "org_validate_cache": ("org_use_cache",),
    "org_cluster_method": ("org_cluster",),
    "org_sample_seed": ("org_sample_size",),
    "org_sample_stratified": ("org_sample_size",),
    "org_owner_summary": ("org_include_metadata",),
    "org_fail_on_threshold": ("org_duplicate_threshold", "org_isolated_threshold"),
    "notion_force_new": ("format=notion", "push_to_notion"),
    "notion_database_id": ("format=notion", "push_to_notion", "notion_repair_database"),
    "notion_create_database": ("format=notion", "push_to_notion"),
    "notion_database_title": ("notion_create_database",),
}
"""Option -> the options of which at least one must be there for it to have an effect.

``format=notion`` stands for ``--format notion``. Only options whose need is not checked
with an error elsewhere belong here.
"""

OWN_WARNINGS: Mapping[str, frozenset[str]] = {
    "output": _CONFIG | {"dry_run", "validate_config", "sample_config", "profile_list", "profile_test"},
    "org_filter": _SDR | {"describe_dataview"},
    "org_limit": _SDR | {"describe_dataview"},
    "org_exclude": frozenset({"describe_dataview"}),
    "discovery_sort": frozenset({"describe_dataview"}),
    "auto_snapshot": _SDR,
    "git_commit": _DIFF | {"quality_report", "snapshot", "inventory_summary"},
    "git_push": _DIFF | {"quality_report", "snapshot", "inventory_summary"},
    # The rest are errors.
    "include_derived_inventory": frozenset({"diff", "snapshot"}),
    "include_calculated_metrics": frozenset({"diff"}),
    "include_segments_inventory": frozenset({"diff"}),
    "include_all_inventory": frozenset({"diff"}),
    "inventory_only": _DIFF | {"inventory_summary"},
    "json_typed": frozenset({"inventory_summary"}),
}
"""Option -> commands that do not use it and that say so with a text of their own."""

_PREVIEWS: Mapping[str, frozenset[str]] = {"dry_run": _SDR}
"""A command that takes the full command line of other commands and does not run them.

``--dry-run`` is put at the end of a command line that generates an SDR, so the other
options on that line are not a mistake.
"""

_COMMAND_FLAGS: frozenset[str] = frozenset(
    {
        *(command for commands in _COMMANDS_BY_RUN_MODE.values() for command in commands),
        "completion",
        "compare_snapshots",
        "diff",
        "dry_run",
        "exit_codes",
        "explain_exit_code",
        "git_init",
        "inventory_only",
        "inventory_summary",
        "list_snapshots",
        "notion_prune_orphans",
        "notion_repair_database",
        "prune_snapshots",
        "push_to_notion",
        "quality_report",
        "sample_config",
        "snapshot",
        "stats",
        "validate_config",
    }
)
"""The parser dests that select a command."""


def _uses(command: str, dest: str) -> bool:
    return dest == command or command in OPTION_COMMANDS.get(dest, ())


def single_purpose_conflict(given: frozenset[str], command: str) -> tuple[str, str] | None:
    """Return two command flags that must not be combined, or ``None``."""
    commands = sorted(given & _COMMAND_FLAGS)
    for single in commands:
        if single not in SINGLE_PURPOSE_COMMANDS or command in {"exit_codes", "completion"}:
            continue
        for other in commands:
            if other != single and not _uses(single, other):
                return single, other
    return None


def _is_met(args: argparse.Namespace, need: str) -> bool:
    if need == "format=notion":
        # The wizard of --interactive chooses the format later.
        return getattr(args, "format", None) == "notion" or bool(getattr(args, "interactive", False))
    value = getattr(args, need, None)
    # A threshold of 0 is a value, and 0 == False.
    if value is None or value is False:
        return False
    # The other option may itself wait for one that is not there.
    return need not in OPTION_NEEDS or any(_is_met(args, further) for further in OPTION_NEEDS[need])


def describe_ineffective_options(
    args: argparse.Namespace,
    *,
    given: frozenset[str],
    command: str,
    flags: Mapping[str, str],
    tolerated: frozenset[str] = frozenset(),
) -> list[str]:
    """Return one sentence for each group of options that have no effect in this run.

    *given* holds the dests that the user typed, *flags* maps every dest to its option
    string, and *tolerated* holds the dests that the command accepts from wrappers on purpose.
    """
    unused = [
        flags[dest]
        for dest in flags
        if dest in given
        and dest not in SHARED_OPTIONS
        and dest not in tolerated
        and not _uses(command, dest)
        and command not in OWN_WARNINGS.get(dest, ())
        and not _PREVIEWS.get(command, frozenset()) & OPTION_COMMANDS.get(dest, frozenset())
    ]
    sentences = []
    if unused:
        verb = "has" if len(unused) == 1 else "have"
        sentences.append(f"{', '.join(unused)} {verb} no effect {command_label(command, flags)}")
    for dest, needs in OPTION_NEEDS.items():
        if dest in given and _uses(command, dest) and not any(_is_met(args, need) for need in needs):
            names = [flags.get(need, "--format notion") for need in needs if need in flags or "=" in need]
            sentences.append(f"{flags[dest]} has no effect without {' or '.join(names)}")
    # A script that passes "$NAME" with an empty variable must see that the option did nothing.
    sentences += [
        f"{flags[dest]} has no effect with an empty value"
        for dest in flags
        if dest in given and flags[dest] not in unused and getattr(args, dest, None) == ""
    ]
    return sentences

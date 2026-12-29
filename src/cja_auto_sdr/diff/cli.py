"""Snapshot and diff CLI dispatch helpers extracted from generator.py."""

# ruff: noqa: T201

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, NoReturn

from cja_auto_sdr.core.error_output import errors_as_json, report_error
from cja_auto_sdr.core.lazy import LazyModule

__all__ = ["dispatch_cross_data_view_diff_cli_mode", "dispatch_snapshot_cli_modes"]


def _generator_module() -> ModuleType:
    """Return the generator module. Tests replace this function to put a stand-in there."""
    from cja_auto_sdr import generator as _generator

    return _generator


if TYPE_CHECKING:
    from cja_auto_sdr import generator
else:
    generator = LazyModule(__name__, "_generator_module")


def _diff_output_to_stdout_requested(
    args: argparse.Namespace,
    *,
    output_format: str,
    output_path: str | None = None,
) -> bool:
    """Return whether a diff-family JSON request should emit to stdout."""
    effective_output_path = output_path if output_path is not None else getattr(args, "output", None)
    return output_format == "json" and effective_output_path in ("-", "stdout")


def _resolve_diff_output_path(args: argparse.Namespace, *, output_format: str) -> str | None:
    """Resolve the effective diff-family output path after agent-mode defaults.

    Delegates to the shared agent-output contract resolver with the diff
    command-family stdout capability set.
    """
    from cja_auto_sdr.cli.agent_output import DIFF_STDOUT_FORMATS, resolve_agent_output_path

    return resolve_agent_output_path(args, output_format=output_format, stdout_formats=DIFF_STDOUT_FORMATS)


def _resolve_diff_quiet(args: argparse.Namespace, *, output_path: str | None) -> bool:
    """Resolve the effective diff-family quiet flag after output coercion."""
    from cja_auto_sdr.cli.agent_output import resolve_agent_quiet

    return resolve_agent_quiet(args, output_path=output_path)


def _warn_diff_output_ignored(output_path: str | None, *, command: str) -> None:
    """Warn that diff-family modes write files via --diff-output, not --output."""
    generator._warn_output_ignored(
        output_path,
        scope=f"with {command}",
        hint="use --diff-output FILE or --output-dir DIR to write a file",
    )


def _warn_diff_stdout_non_json(output_path: str | None, *, output_format: str, format_pr_comment: bool = False) -> None:
    """Warn that ``--output -`` streams only JSON and the console report.

    Console and PR-comment output write no file, so they give no warning.
    """
    if format_pr_comment:
        return
    if output_path in ("-", "stdout") and output_format not in ("json", "console"):
        print(
            generator.ConsoleColors.warning(
                "Warning: --output - is only supported with --format json or --format console for diff commands; "
                f"writing {output_format} output to a file instead."
            ),
            file=sys.stderr,
        )


def _reject_diff_output_stdout(args: argparse.Namespace) -> None:
    """Exit before any work when ``--diff-output -`` is requested (it would create a file named ``-``)."""
    # cja-rule: allow CJA032 only '-' is refused; a file may have the name stdout
    if getattr(args, "diff_output", None) == "-":
        generator._exit_error(
            "--diff-output does not accept '-'; use --format json --output - to write the diff to stdout"
        )


def _exit_with_diff_result(
    *,
    success: bool,
    has_changes: bool,
    exit_code_override: int | None,
) -> None:
    """Exit using the standard diff-family exit-code contract."""
    if success:
        if exit_code_override is not None:
            sys.exit(exit_code_override)
        sys.exit(2 if has_changes else 0)
    sys.exit(1)


def _resolve_data_view_inputs_or_exit_on_config_error(
    data_view_inputs: list[str],
    *,
    args: argparse.Namespace,
) -> list[str]:
    """Resolve data view inputs; a credential or config failure exits 1 as ``configuration_error``.

    A failure to build the API client is not a missing data view, so it is reported with the
    credential error text (JSON when stderr errors are JSON), as SDR mode does.
    """
    from cja_auto_sdr.cli.commands.stats import _coerce_name_resolution_result

    with generator._name_resolution_logger(args) as temp_logger:
        resolution_result = generator.resolve_data_view_names(
            data_view_inputs,
            args.config_file,
            temp_logger,
            profile=getattr(args, "profile", None),
            match_mode=getattr(args, "name_match", "exact"),
            include_diagnostics=True,
        )
    resolved_ids, _, diagnostics = _coerce_name_resolution_result(resolution_result)

    if not resolved_ids and diagnostics.error_type == "configuration_error":
        generator._emit_discovery_error(
            diagnostics.error_message or "Failed to configure credentials",
            is_machine_readable=generator._stderr_errors_as_json(args),
            error_type="configuration_error",
            human_to_stderr=True,
        )
        sys.exit(1)
    if not resolved_ids and diagnostics.error_type == "connectivity_error" and generator._stderr_errors_as_json(args):
        # The lookup itself failed, so nothing is known about the names. The log tells people so.
        generator._emit_discovery_error(
            diagnostics.error_message or "Failed to resolve data view names",
            is_machine_readable=True,
            error_type="connectivity_error",
        )
        sys.exit(1)
    return resolved_ids


def _exit_ambiguous_name(subject: str, name: str, matches: list[str]) -> NoReturn:
    """Report a name that several data views have, with their IDs, and exit 1."""
    if errors_as_json():
        report_error(
            f"{subject} '{name}' is ambiguous and matches {len(matches)} data views. Specify an exact data view ID.",
            error_type="ambiguous_name",
            data_view_name=name,
            matches=matches,
        )
    else:
        report_error(
            f"{subject} '{name}' is ambiguous - matches {len(matches)} data views:", error_type="ambiguous_name"
        )
        for dv_id in matches:
            print(f"  • {dv_id}", file=sys.stderr)
        print("\nPlease specify the exact data view ID instead of the name.", file=sys.stderr)
    sys.exit(1)


def _resolve_single_data_view_id_or_exit(
    data_view_inputs: list[str],
    *,
    args: argparse.Namespace,
    command_name: str,
    usage: str,
) -> list[str]:
    """Resolve one data view input to exactly one ID or exit with the existing UX."""
    if len(data_view_inputs) != 1:
        print(
            generator.ConsoleColors.error(f"ERROR: {command_name} requires exactly 1 data view ID or name"),
            file=sys.stderr,
        )
        print(usage, file=sys.stderr)
        sys.exit(1)

    resolved_ids = _resolve_data_view_inputs_or_exit_on_config_error(data_view_inputs, args=args)

    if not resolved_ids:
        generator._emit_discovery_error(
            f"Could not resolve data view: '{data_view_inputs[0]}'",
            is_machine_readable=generator._stderr_errors_as_json(args),
            error_type="not_found",
            human_to_stderr=True,
        )
        sys.exit(1)

    if len(resolved_ids) > 1:
        dv_name = data_view_inputs[0]
        options = [(dv_id, f"{dv_name} ({dv_id})") for dv_id in resolved_ids]
        selected = generator.prompt_for_selection(
            options,
            f"Name '{dv_name}' matches {len(resolved_ids)} data views. Please select one:",
        )
        if selected:
            return [selected]

        _exit_ambiguous_name("Name", dv_name, resolved_ids)

    return [resolved_ids[0]]


def _resolve_diff_input_or_exit(
    data_view_input: str,
    *,
    args: argparse.Namespace,
    role: str,
) -> str:
    """Resolve one cross-data-view diff operand to a single data view ID or exit."""
    resolved_ids = _resolve_data_view_inputs_or_exit_on_config_error([data_view_input], args=args)

    if not resolved_ids:
        generator._emit_discovery_error(
            f"Could not resolve {role} data view: '{data_view_input}'",
            is_machine_readable=generator._stderr_errors_as_json(args),
            error_type="not_found",
            human_to_stderr=True,
        )
        sys.exit(1)

    if len(resolved_ids) == 1:
        return resolved_ids[0]

    options = [(dv_id, f"{data_view_input} ({dv_id})") for dv_id in resolved_ids]
    selected = generator.prompt_for_selection(
        options,
        f"{role.capitalize()} name '{data_view_input}' matches {len(resolved_ids)} data views. Please select one:",
    )
    if not selected:
        _exit_ambiguous_name(f"{role.capitalize()} name", data_view_input, resolved_ids)

    return selected


def _validate_keep_since(
    args: argparse.Namespace,
    *,
    keep_last_specified: bool,
    keep_since_specified: bool,
) -> None:
    """Exit 1 on an invalid effective ``--keep-since`` when ``--auto-snapshot`` retention will run."""
    if not getattr(args, "auto_snapshot", False):
        return
    _, effective_keep_since = generator.resolve_auto_prune_retention(
        keep_last=getattr(args, "keep_last", 0),
        keep_since=getattr(args, "keep_since", None),
        auto_prune=getattr(args, "auto_prune", False),
        keep_last_specified=keep_last_specified,
        keep_since_specified=keep_since_specified,
    )
    if effective_keep_since and generator.parse_positive_retention_period(effective_keep_since) is None:
        generator._exit_error(f"Invalid --keep-since value: {effective_keep_since}")


def dispatch_cross_data_view_diff_cli_mode(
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
    """Handle the cross-data-view ``--diff`` CLI branch and exit."""
    _reject_diff_output_stdout(args)
    _validate_keep_since(args, keep_last_specified=keep_last_specified, keep_since_specified=keep_since_specified)

    if len(data_view_inputs) != 2:
        print(generator.ConsoleColors.error("ERROR: --diff requires exactly 2 data view IDs or names"), file=sys.stderr)
        print("Usage: cja_auto_sdr --diff DATA_VIEW_A DATA_VIEW_B", file=sys.stderr)
        sys.exit(1)

    if getattr(args, "metrics_only", False) and getattr(args, "dimensions_only", False):
        print(
            generator.ConsoleColors.error("ERROR: Cannot use both --metrics-only and --dimensions-only"),
            file=sys.stderr,
        )
        sys.exit(1)

    inventory_flag_errors = (
        (
            # It has already switched on the three options below, which the user did not type.
            getattr(args, "include_all_inventory", False),
            "ERROR: --include-all-inventory cannot be used with --diff (cross-data-view comparison)",
        ),
        (
            getattr(args, "include_derived_inventory", False),
            "ERROR: --include-derived cannot be used with --diff (cross-data-view comparison)",
        ),
        (
            getattr(args, "include_calculated_metrics", False),
            "ERROR: --include-calculated cannot be used with --diff (cross-data-view comparison)",
        ),
        (
            getattr(args, "include_segments_inventory", False),
            "ERROR: --include-segments cannot be used with --diff (cross-data-view comparison)",
        ),
    )
    for enabled, message in inventory_flag_errors:
        if enabled:
            print(generator.ConsoleColors.error(message), file=sys.stderr)
            print(
                "Inventory IDs are data-view-scoped and cannot be matched across different data views.",
                file=sys.stderr,
            )
            print(
                "For same-data-view comparisons, use: --diff-snapshot, --compare-snapshots, or --compare-with-prev",
                file=sys.stderr,
            )
            sys.exit(1)

    if getattr(args, "inventory_only", False):
        print(
            generator.ConsoleColors.error("ERROR: --inventory-only is only available in SDR mode, not with --diff"),
            file=sys.stderr,
        )
        sys.exit(1)

    resolved_ids = [
        _resolve_diff_input_or_exit(data_view_inputs[0], args=args, role="source"),
        _resolve_diff_input_or_exit(data_view_inputs[1], args=args, role="target"),
    ]
    if run_state is not None:
        run_state["resolved_data_views"] = list(resolved_ids)

    diff_format = args.format or "console"
    resolved_output_path = _resolve_diff_output_path(args, output_format=diff_format)
    diff_quiet = _resolve_diff_quiet(args, output_path=resolved_output_path)
    _warn_diff_output_ignored(resolved_output_path, command="--diff")
    _warn_diff_stdout_non_json(
        resolved_output_path,
        output_format=diff_format,
        format_pr_comment=getattr(args, "format_pr_comment", False),
    )
    _diff_output_to_stdout = _diff_output_to_stdout_requested(
        args,
        output_format=diff_format,
        output_path=resolved_output_path,
    )
    diff_runtime_details: dict[str, Any] = {}
    success, has_changes, exit_code_override = generator.handle_diff_command(
        source_id=resolved_ids[0],
        target_id=resolved_ids[1],
        config_file=args.config_file,
        output_format=diff_format,
        output_dir=args.output_dir,
        changes_only=getattr(args, "changes_only", False),
        summary_only=getattr(args, "summary", False),
        ignore_fields=ignore_fields,
        labels=labels,
        quiet=diff_quiet,
        show_only=show_only,
        metrics_only=getattr(args, "metrics_only", False),
        dimensions_only=getattr(args, "dimensions_only", False),
        extended_fields=getattr(args, "extended_fields", False),
        include_metadata=getattr(args, "include_metadata_changes", False),
        side_by_side=getattr(args, "side_by_side", False),
        no_color=getattr(args, "no_color", False),
        quiet_diff=getattr(args, "quiet_diff", False),
        reverse_diff=getattr(args, "reverse_diff", False),
        warn_threshold=getattr(args, "warn_threshold", None),
        group_by_field=getattr(args, "group_by_field", False),
        group_by_field_limit=getattr(args, "group_by_field_limit", 10),
        diff_output=getattr(args, "diff_output", None),
        format_pr_comment=getattr(args, "format_pr_comment", False),
        auto_snapshot=getattr(args, "auto_snapshot", False),
        auto_prune=getattr(args, "auto_prune", False),
        snapshot_dir=getattr(args, "snapshot_dir", "./snapshots"),
        keep_last=getattr(args, "keep_last", 0),
        keep_since=getattr(args, "keep_since", None),
        keep_last_specified=keep_last_specified,
        keep_since_specified=keep_since_specified,
        profile=getattr(args, "profile", None),
        output_to_stdout=_diff_output_to_stdout,
        runtime_details=diff_runtime_details,
    )
    if run_state is not None:
        run_state["output_format"] = diff_format
        run_state["details"] = {
            "operation_success": success,
            "has_changes": has_changes,
            "warn_threshold_exit_code": exit_code_override,
        }
        advisory_rollup = diff_runtime_details.get("advisory_rollup")
        if advisory_rollup is not None:
            run_state["details"]["advisories"] = advisory_rollup

    _exit_with_diff_result(
        success=success,
        has_changes=has_changes,
        exit_code_override=exit_code_override,
    )


def dispatch_snapshot_cli_modes(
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
    """Handle snapshot/diff CLI branches that still exit directly from main."""
    # Local import, because generator imports this module.
    from cja_auto_sdr.generator import _resolve_table_output_format

    if (
        getattr(args, "compare_snapshots", None)
        or getattr(args, "compare_with_prev", False)
        or getattr(args, "diff_snapshot", None)
    ):
        _reject_diff_output_stdout(args)

    if getattr(args, "list_snapshots", False):
        generator._preflight_output_file(getattr(args, "output", None), output_to_stdout)
        if data_view_inputs and any(not generator.is_data_view_id(dv) for dv in data_view_inputs):
            generator._exit_error("--list-snapshots filters only support DATA_VIEW_ID values (e.g., dv_12345)")

        snapshot_manager = generator.SnapshotManager()
        snapshots = snapshot_manager.list_snapshots(getattr(args, "snapshot_dir", "./snapshots"))
        if data_view_inputs:
            selected_ids = set(data_view_inputs)
            snapshots = [s for s in snapshots if s.get("data_view_id") in selected_ids]

        list_output_format = _resolve_table_output_format(
            args.format, command="--list-snapshots", output_to_stdout=output_to_stdout
        )

        if list_output_format == "json":
            payload = {
                "snapshot_dir": str(getattr(args, "snapshot_dir", "./snapshots")),
                "count": len(snapshots),
                "snapshots": snapshots,
            }
            try:
                generator._emit_json_output(
                    payload,
                    output_file=getattr(args, "output", None),
                    is_stdout=output_to_stdout,
                    contract_label="Snapshot listing output",
                )
            except OSError as e:
                generator._exit_error(f"Failed to write output to '{getattr(args, 'output', None)}': {e}")
        elif list_output_format == "csv":
            rows = [
                {
                    "data_view_id": s.get("data_view_id", ""),
                    "data_view_name": s.get("data_view_name", ""),
                    "created_at": s.get("created_at", ""),
                    "metrics_count": s.get("metrics_count", 0),
                    "dimensions_count": s.get("dimensions_count", 0),
                    "filepath": s.get("filepath", ""),
                }
                for s in snapshots
            ]
            generator._emit_output_or_exit(
                generator._format_as_csv(
                    ["data_view_id", "data_view_name", "created_at", "metrics_count", "dimensions_count", "filepath"],
                    rows,
                ),
                getattr(args, "output", None),
                output_to_stdout,
            )
        else:
            if snapshots:
                table_rows = [
                    {
                        "data_view_id": s.get("data_view_id", ""),
                        "data_view_name": s.get("data_view_name", ""),
                        "created_at": s.get("created_at", ""),
                        "filepath": Path(str(s.get("filepath", ""))).name,
                    }
                    for s in snapshots
                ]
                table_text = generator._format_as_table(
                    f"Found {len(table_rows)} snapshot(s) in {getattr(args, 'snapshot_dir', './snapshots')}:",
                    table_rows,
                    columns=["data_view_id", "data_view_name", "created_at", "filepath"],
                    col_labels=["Data View ID", "Data View Name", "Created", "File"],
                )
            else:
                table_text = f"\nNo snapshots found in {getattr(args, 'snapshot_dir', './snapshots')}.\n"
            generator._emit_output_or_exit(table_text, getattr(args, "output", None), output_to_stdout)

        if run_state is not None:
            run_state["output_format"] = list_output_format
            run_state["details"] = {"operation_success": True, "snapshot_count": len(snapshots)}
            if data_view_inputs:
                run_state["resolved_data_views"] = list(data_view_inputs)
        sys.exit(0)

    if getattr(args, "prune_snapshots", False):
        generator._preflight_output_file(getattr(args, "output", None), output_to_stdout)
        if data_view_inputs and any(not generator.is_data_view_id(dv) for dv in data_view_inputs):
            generator._exit_error("--prune-snapshots filters only support DATA_VIEW_ID values (e.g., dv_12345)")

        snapshot_dir = getattr(args, "snapshot_dir", "./snapshots")
        snapshot_manager = generator.SnapshotManager()
        existing_snapshots = snapshot_manager.list_snapshots(snapshot_dir)
        available_ids = sorted({s.get("data_view_id", "") for s in existing_snapshots if s.get("data_view_id")})
        target_ids = list(data_view_inputs) if data_view_inputs else available_ids

        effective_keep_last, effective_keep_since = generator.resolve_auto_prune_retention(
            keep_last=getattr(args, "keep_last", 0),
            keep_since=getattr(args, "keep_since", None),
            auto_prune=getattr(args, "auto_prune", False),
            keep_last_specified=keep_last_specified,
            keep_since_specified=keep_since_specified,
        )
        if effective_keep_last <= 0 and not effective_keep_since:
            generator._exit_error(
                "--prune-snapshots requires --keep-last and/or --keep-since (or use --auto-prune for defaults)"
            )

        keep_since_days = None
        if effective_keep_since:
            keep_since_days = generator.parse_positive_retention_period(effective_keep_since)
            if keep_since_days is None:
                generator._exit_error(f"Invalid --keep-since value: {effective_keep_since}")

        dry_run = bool(getattr(args, "dry_run", False))
        deleted_paths: list[str] = []
        if effective_keep_last > 0:
            for dv_id in target_ids:
                deleted_paths.extend(
                    snapshot_manager.apply_retention_policy(snapshot_dir, dv_id, effective_keep_last, dry_run=dry_run)
                )

        if keep_since_days is not None:
            if target_ids:
                for dv_id in target_ids:
                    deleted_paths.extend(
                        snapshot_manager.apply_date_retention_policy(
                            snapshot_dir,
                            dv_id,
                            keep_since_days=keep_since_days,
                            dry_run=dry_run,
                        ),
                    )
            else:
                deleted_paths.extend(
                    snapshot_manager.apply_date_retention_policy(
                        snapshot_dir, "*", keep_since_days=keep_since_days, dry_run=dry_run
                    ),
                )

        unique_deleted = sorted(set(deleted_paths))
        counts: dict[str, Any] = {"deleted_count": len(unique_deleted)}
        files: dict[str, Any] = {"deleted_files": unique_deleted}
        if dry_run:
            counts = {"deleted_count": 0, "dry_run": True, "would_delete_count": len(unique_deleted)}
            files = {"deleted_files": [], "would_delete_files": unique_deleted}
        prune_output_format = _resolve_table_output_format(
            args.format, command="--prune-snapshots", output_to_stdout=output_to_stdout
        )

        if prune_output_format == "json":
            payload = {
                "snapshot_dir": str(snapshot_dir),
                **counts,
                **files,
                "target_data_view_ids": target_ids,
                "retention": {"keep_last": effective_keep_last, "keep_since": effective_keep_since},
            }
            try:
                generator._emit_json_output(
                    payload,
                    output_file=getattr(args, "output", None),
                    is_stdout=output_to_stdout,
                    contract_label="Snapshot prune output",
                )
            except OSError as e:
                generator._exit_error(f"Failed to write output to '{getattr(args, 'output', None)}': {e}")
        elif prune_output_format == "csv":
            column = "would_delete_filepath" if dry_run else "filepath"
            rows = [{column: path} for path in unique_deleted]
            generator._emit_output_or_exit(
                generator._format_as_csv([column], rows),
                getattr(args, "output", None),
                output_to_stdout,
            )
        else:
            lines = [
                "",
                f"Snapshot prune {'preview' if dry_run else 'complete'} for {snapshot_dir}",
                *(["Dry run: no file was deleted"] if dry_run else []),
                f"{'Files that would be deleted' if dry_run else 'Deleted files'}: {len(unique_deleted)}",
                f"Retention keep_last: {effective_keep_last}",
                f"Retention keep_since: {effective_keep_since or '-'}",
            ]
            if target_ids:
                lines.append(f"Target data views: {', '.join(target_ids)}")
            if unique_deleted:
                lines.extend(["", "Files to delete:" if dry_run else "Deleted files:"])
                lines.extend([f"  - {Path(path).name}" for path in unique_deleted])
            lines.append("")
            generator._emit_output_or_exit("\n".join(lines), getattr(args, "output", None), output_to_stdout)

        if run_state is not None:
            run_state["output_format"] = prune_output_format
            run_state["details"] = {
                "operation_success": True,
                **counts,
                "retention": {"keep_last": effective_keep_last, "keep_since": effective_keep_since},
            }
            run_state["resolved_data_views"] = list(target_ids)
        sys.exit(0)

    if hasattr(args, "compare_snapshots") and args.compare_snapshots:
        source_file, target_file = args.compare_snapshots

        if getattr(args, "metrics_only", False) and getattr(args, "dimensions_only", False):
            print(
                generator.ConsoleColors.error("ERROR: Cannot use both --metrics-only and --dimensions-only"),
                file=sys.stderr,
            )
            sys.exit(1)

        if getattr(args, "inventory_only", False):
            print(
                generator.ConsoleColors.error(
                    "ERROR: --inventory-only is only available in SDR mode, not with --compare-snapshots",
                ),
                file=sys.stderr,
            )
            sys.exit(1)

        diff_format = args.format or "console"
        resolved_output_path = _resolve_diff_output_path(args, output_format=diff_format)
        diff_quiet = _resolve_diff_quiet(args, output_path=resolved_output_path)
        _warn_diff_output_ignored(resolved_output_path, command="--compare-snapshots")
        _warn_diff_stdout_non_json(
            resolved_output_path,
            output_format=diff_format,
            format_pr_comment=getattr(args, "format_pr_comment", False),
        )
        _cs_output_to_stdout = _diff_output_to_stdout_requested(
            args,
            output_format=diff_format,
            output_path=resolved_output_path,
        )
        cs_runtime_details: dict[str, Any] = {}
        success, has_changes, exit_code_override = generator.handle_compare_snapshots_command(
            source_file=source_file,
            target_file=target_file,
            output_format=diff_format,
            output_dir=args.output_dir,
            changes_only=getattr(args, "changes_only", False),
            summary_only=getattr(args, "summary", False),
            ignore_fields=ignore_fields,
            labels=labels,
            quiet=diff_quiet,
            show_only=show_only,
            metrics_only=getattr(args, "metrics_only", False),
            dimensions_only=getattr(args, "dimensions_only", False),
            extended_fields=getattr(args, "extended_fields", False),
            include_metadata=getattr(args, "include_metadata_changes", False),
            side_by_side=getattr(args, "side_by_side", False),
            no_color=getattr(args, "no_color", False),
            quiet_diff=getattr(args, "quiet_diff", False),
            reverse_diff=getattr(args, "reverse_diff", False),
            warn_threshold=getattr(args, "warn_threshold", None),
            group_by_field=getattr(args, "group_by_field", False),
            group_by_field_limit=getattr(args, "group_by_field_limit", 10),
            diff_output=getattr(args, "diff_output", None),
            format_pr_comment=getattr(args, "format_pr_comment", False),
            include_calc_metrics=getattr(args, "include_calculated_metrics", False),
            include_segments=getattr(args, "include_segments_inventory", False),
            output_to_stdout=_cs_output_to_stdout,
            runtime_details=cs_runtime_details,
        )
        if run_state is not None:
            run_state["output_format"] = diff_format
            run_state["details"] = {
                "operation_success": success,
                "has_changes": has_changes,
                "warn_threshold_exit_code": exit_code_override,
            }
            advisory_rollup = cs_runtime_details.get("advisory_rollup")
            if advisory_rollup is not None:
                run_state["details"]["advisories"] = advisory_rollup
        _exit_with_diff_result(
            success=success,
            has_changes=has_changes,
            exit_code_override=exit_code_override,
        )

    if getattr(args, "snapshot", None):
        if getattr(args, "include_derived_inventory", False):
            print(
                generator.ConsoleColors.error("ERROR: --include-derived cannot be used with --snapshot"),
                file=sys.stderr,
            )
            print("Derived fields inventory is only available in SDR generation mode.", file=sys.stderr)
            print(
                "Use --extended-fields when comparing snapshots to detect captured fieldDefinition changes.",
                file=sys.stderr,
            )
            sys.exit(1)

        resolved_ids = _resolve_single_data_view_id_or_exit(
            data_view_inputs,
            args=args,
            command_name="--snapshot",
            usage="Usage: cja_auto_sdr DATA_VIEW --snapshot ./snapshots/baseline.json",
        )

        success = generator.handle_snapshot_command(
            data_view_id=resolved_ids[0],
            snapshot_file=args.snapshot,
            config_file=args.config_file,
            quiet=args.quiet,
            profile=getattr(args, "profile", None),
            include_calculated_metrics=getattr(args, "include_calculated_metrics", False),
            include_segments=getattr(args, "include_segments_inventory", False),
        )
        if run_state is not None:
            run_state["resolved_data_views"] = list(resolved_ids)
            run_state["details"] = {"operation_success": success}
        sys.exit(0 if success else 1)

    if getattr(args, "compare_with_prev", False):
        _validate_keep_since(args, keep_last_specified=keep_last_specified, keep_since_specified=keep_since_specified)
        if getattr(args, "inventory_only", False):
            print(
                generator.ConsoleColors.error(
                    "ERROR: --inventory-only is only available in SDR mode, not with --compare-with-prev",
                ),
                file=sys.stderr,
            )
            sys.exit(1)

        data_view_inputs = _resolve_single_data_view_id_or_exit(
            data_view_inputs,
            args=args,
            command_name="--compare-with-prev",
            usage="Usage: cja_auto_sdr DATA_VIEW --compare-with-prev",
        )

        snapshot_dir = getattr(args, "snapshot_dir", "./snapshots")
        snapshot_mgr = generator.SnapshotManager()
        prev_snapshot = snapshot_mgr.get_most_recent_snapshot(snapshot_dir, data_view_inputs[0])

        if not prev_snapshot:
            report_error(
                f"No previous snapshots found for data view '{data_view_inputs[0]}' in {snapshot_dir}",
                error_type="not_found",
            )
            if errors_as_json():
                sys.exit(1)
            print(
                f"Create a snapshot first with: cja_auto_sdr {data_view_inputs[0]} --snapshot {snapshot_dir}/baseline.json",
                file=sys.stderr,
            )
            print("Or use --auto-snapshot with --diff to automatically save snapshots.", file=sys.stderr)
            sys.exit(1)

        resolved_output_path = _resolve_diff_output_path(args, output_format=args.format or "console")
        diff_quiet = _resolve_diff_quiet(args, output_path=resolved_output_path)
        if not diff_quiet:
            print(f"Comparing against previous snapshot: {prev_snapshot}")

        args.diff_snapshot = prev_snapshot

    if hasattr(args, "diff_snapshot") and args.diff_snapshot:
        _validate_keep_since(args, keep_last_specified=keep_last_specified, keep_since_specified=keep_since_specified)
        if getattr(args, "metrics_only", False) and getattr(args, "dimensions_only", False):
            print(
                generator.ConsoleColors.error("ERROR: Cannot use both --metrics-only and --dimensions-only"),
                file=sys.stderr,
            )
            sys.exit(1)

        if getattr(args, "inventory_only", False):
            print(
                generator.ConsoleColors.error(
                    "ERROR: --inventory-only is only available in SDR mode, not with --diff-snapshot"
                ),
                file=sys.stderr,
            )
            sys.exit(1)

        include_calc_metrics = getattr(args, "include_calculated_metrics", False)
        include_segments = getattr(args, "include_segments_inventory", False)
        resolved_ids = _resolve_single_data_view_id_or_exit(
            data_view_inputs,
            args=args,
            command_name="--diff-snapshot",
            usage="Usage: cja_auto_sdr DATA_VIEW --diff-snapshot ./snapshots/baseline.json",
        )

        diff_format = args.format or "console"
        resolved_output_path = _resolve_diff_output_path(args, output_format=diff_format)
        diff_quiet = _resolve_diff_quiet(args, output_path=resolved_output_path)
        _warn_diff_output_ignored(resolved_output_path, command="--diff-snapshot")
        _warn_diff_stdout_non_json(
            resolved_output_path,
            output_format=diff_format,
            format_pr_comment=getattr(args, "format_pr_comment", False),
        )
        _ds_output_to_stdout = _diff_output_to_stdout_requested(
            args,
            output_format=diff_format,
            output_path=resolved_output_path,
        )
        ds_runtime_details: dict[str, Any] = {}
        success, has_changes, exit_code_override = generator.handle_diff_snapshot_command(
            data_view_id=resolved_ids[0],
            snapshot_file=args.diff_snapshot,
            config_file=args.config_file,
            output_format=diff_format,
            output_dir=args.output_dir,
            changes_only=getattr(args, "changes_only", False),
            summary_only=getattr(args, "summary", False),
            ignore_fields=ignore_fields,
            labels=labels,
            quiet=diff_quiet,
            show_only=show_only,
            metrics_only=getattr(args, "metrics_only", False),
            dimensions_only=getattr(args, "dimensions_only", False),
            extended_fields=getattr(args, "extended_fields", False),
            include_metadata=getattr(args, "include_metadata_changes", False),
            side_by_side=getattr(args, "side_by_side", False),
            no_color=getattr(args, "no_color", False),
            quiet_diff=getattr(args, "quiet_diff", False),
            reverse_diff=getattr(args, "reverse_diff", False),
            warn_threshold=getattr(args, "warn_threshold", None),
            group_by_field=getattr(args, "group_by_field", False),
            group_by_field_limit=getattr(args, "group_by_field_limit", 10),
            diff_output=getattr(args, "diff_output", None),
            format_pr_comment=getattr(args, "format_pr_comment", False),
            auto_snapshot=getattr(args, "auto_snapshot", False),
            auto_prune=getattr(args, "auto_prune", False),
            snapshot_dir=getattr(args, "snapshot_dir", "./snapshots"),
            keep_last=getattr(args, "keep_last", 0),
            keep_since=getattr(args, "keep_since", None),
            keep_last_specified=keep_last_specified,
            keep_since_specified=keep_since_specified,
            profile=getattr(args, "profile", None),
            include_calc_metrics=include_calc_metrics,
            include_segments=include_segments,
            output_to_stdout=_ds_output_to_stdout,
            runtime_details=ds_runtime_details,
        )
        if run_state is not None:
            run_state["output_format"] = diff_format
            run_state["resolved_data_views"] = list(resolved_ids)
            run_state["details"] = {
                "operation_success": success,
                "has_changes": has_changes,
                "warn_threshold_exit_code": exit_code_override,
            }
            advisory_rollup = ds_runtime_details.get("advisory_rollup")
            if advisory_rollup is not None:
                run_state["details"]["advisories"] = advisory_rollup
        _exit_with_diff_result(
            success=success,
            has_changes=has_changes,
            exit_code_override=exit_code_override,
        )

    return data_view_inputs

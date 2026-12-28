"""JSON diff file output writer.

Extracted from generator.py. Provides:
- build_diff_json_data: Build diff JSON payload dict (pure, no I/O)
- write_diff_json_output: Write diff comparison to JSON format
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.advisory_builders import build_diff_advisories
from cja_auto_sdr.core.colors import _format_error_msg
from cja_auto_sdr.core.json_io import replace_non_finite, write_json_atomic_compatible
from cja_auto_sdr.diff.models import (
    ChangeType,
    ComponentDiff,
    DiffResult,
    InventoryItemDiff,
)

if TYPE_CHECKING:
    from cja_auto_sdr.core.logging import AnyLogger


def _serialize_component_diff(d: ComponentDiff) -> dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "change_type": d.change_type.value,
        "changed_fields": {k: {"source": v[0], "target": v[1]} for k, v in (d.changed_fields or {}).items()},
        "source_data": d.source_data,
        "target_data": d.target_data,
    }


def _serialize_inventory_diff(d: InventoryItemDiff) -> dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "change_type": d.change_type.value,
        "inventory_type": d.inventory_type,
        "changed_fields": {k: {"source": v[0], "target": v[1]} for k, v in (d.changed_fields or {}).items()},
        "source_data": d.source_data,
        "target_data": d.target_data,
    }


def build_diff_json_data(
    diff_result: DiffResult,
    *,
    changes_only: bool = False,
) -> dict[str, Any]:
    """Build diff JSON payload dict (pure function, no I/O).

    Args:
        diff_result: The DiffResult to serialize
        changes_only: Only include changed items

    Returns:
        JSON-serializable dict with diff data and advisories
    """
    summary = diff_result.summary
    meta = diff_result.metadata_diff

    # Filter diffs if changes_only
    metric_diffs = diff_result.metric_diffs
    dimension_diffs = diff_result.dimension_diffs
    if changes_only:
        metric_diffs = [d for d in metric_diffs if d.change_type != ChangeType.UNCHANGED]
        dimension_diffs = [d for d in dimension_diffs if d.change_type != ChangeType.UNCHANGED]

    json_data: dict[str, Any] = {
        "metadata": {
            "generated_at": diff_result.generated_at,
            "tool_version": diff_result.tool_version,
            "source_label": diff_result.source_label,
            "target_label": diff_result.target_label,
        },
        "source": {
            "id": meta.source_id,
            "name": meta.source_name,
            "owner": meta.source_owner,
            "description": meta.source_description,
        },
        "target": {
            "id": meta.target_id,
            "name": meta.target_name,
            "owner": meta.target_owner,
            "description": meta.target_description,
        },
        "summary": {
            "source_metrics_count": summary.source_metrics_count,
            "target_metrics_count": summary.target_metrics_count,
            "source_dimensions_count": summary.source_dimensions_count,
            "target_dimensions_count": summary.target_dimensions_count,
            "metrics_added": summary.metrics_added,
            "metrics_removed": summary.metrics_removed,
            "metrics_modified": summary.metrics_modified,
            "metrics_unchanged": summary.metrics_unchanged,
            "metrics_change_percent": summary.metrics_change_percent,
            "dimensions_added": summary.dimensions_added,
            "dimensions_removed": summary.dimensions_removed,
            "dimensions_modified": summary.dimensions_modified,
            "dimensions_unchanged": summary.dimensions_unchanged,
            "dimensions_change_percent": summary.dimensions_change_percent,
            "has_changes": summary.has_changes,
            "total_changes": summary.total_changes,
            "total_added": summary.total_added,
            "total_removed": summary.total_removed,
            "total_modified": summary.total_modified,
            "total_summary": summary.total_summary,
            "metadata_changes": summary.metadata_changes,
            "metadata_policy": summary.metadata_policy,
        },
        "coverage": diff_result.coverage.to_dict() if diff_result.coverage is not None else None,
        "metric_diffs": [_serialize_component_diff(d) for d in metric_diffs],
        "dimension_diffs": [_serialize_component_diff(d) for d in dimension_diffs],
    }

    # Add inventory diffs if present
    if diff_result.has_inventory_diffs:
        inventory_summary: dict[str, Any] = {}
        if summary.source_calc_metrics_count > 0 or summary.target_calc_metrics_count > 0:
            inventory_summary["calculated_metrics"] = {
                "source_count": summary.source_calc_metrics_count,
                "target_count": summary.target_calc_metrics_count,
                "added": summary.calc_metrics_added,
                "removed": summary.calc_metrics_removed,
                "modified": summary.calc_metrics_modified,
                "unchanged": summary.calc_metrics_unchanged,
            }
        if summary.source_segments_count > 0 or summary.target_segments_count > 0:
            inventory_summary["segments"] = {
                "source_count": summary.source_segments_count,
                "target_count": summary.target_segments_count,
                "added": summary.segments_added,
                "removed": summary.segments_removed,
                "modified": summary.segments_modified,
                "unchanged": summary.segments_unchanged,
            }
        json_data["inventory_summary"] = inventory_summary

        if diff_result.calc_metrics_diffs is not None:
            calc_diffs = diff_result.calc_metrics_diffs
            if changes_only:
                calc_diffs = [d for d in calc_diffs if d.change_type != ChangeType.UNCHANGED]
            json_data["calculated_metrics_diffs"] = [_serialize_inventory_diff(d) for d in calc_diffs]

        if diff_result.segments_diffs is not None:
            seg_diffs = diff_result.segments_diffs
            if changes_only:
                seg_diffs = [d for d in seg_diffs if d.change_type != ChangeType.UNCHANGED]
            json_data["segments_diffs"] = [_serialize_inventory_diff(d) for d in seg_diffs]

    # Advisories — derived convenience layer
    advisory_summary = build_diff_advisories(diff_result, changes_only=changes_only)
    json_data["advisories"] = advisory_summary.to_dict()
    return json_data


def write_diff_json_output(
    diff_result: DiffResult,
    base_filename: str,
    output_dir: str | Path,
    logger: AnyLogger,
    changes_only: bool = False,
) -> str:
    """
    Write diff comparison to JSON format.

    Args:
        diff_result: The DiffResult to output
        base_filename: Base filename without extension
        output_dir: Output directory path
        logger: Logger instance
        changes_only: Only include changed items

    Returns:
        Path to JSON output file
    """
    try:
        logger.info("Generating diff JSON output...")

        json_data = replace_non_finite(build_diff_json_data(diff_result, changes_only=changes_only))

        json_file = os.path.join(output_dir, f"{base_filename}.json")
        write_json_atomic_compatible(json_file, json_data, indent=2, ensure_ascii=False, trailing_newline=False)

        logger.info("Diff JSON file created: %s", json_file)
        return json_file

    except (OSError, TypeError, ValueError) as e:
        logger.error(_format_error_msg("creating diff JSON file", error=e))
        raise

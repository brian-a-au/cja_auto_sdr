"""Grouped-by-field diff output renderer.

Extracted from generator.py. Provides:
- write_diff_grouped_by_field_output: Diff output grouped by changed field
"""

from __future__ import annotations

from cja_auto_sdr.diff.models import ChangeType, DiffResult
from cja_auto_sdr.output.diff.common import (
    ANSIColors,
    _display_name,
    _format_diff_value,
    detect_breaking_changes,
)


def write_diff_grouped_by_field_output(diff_result: DiffResult, use_color: bool = True, limit: int = 10) -> str:
    """
    Write diff output grouped by changed field instead of by component.

    Args:
        diff_result: The DiffResult to output
        use_color: Use ANSI color codes
        limit: Max items per section (0 = unlimited)

    Returns:
        Formatted string for console output
    """
    lines: list[str] = []
    summary = diff_result.summary
    meta = diff_result.metadata_diff
    c = use_color

    # Header
    lines.append("=" * 80)
    lines.append(ANSIColors.bold("DATA VIEW COMPARISON - GROUPED BY FIELD", c))
    lines.append("=" * 80)
    lines.append(f"{diff_result.source_label}: {_display_name(meta.source_name)}")
    lines.append(f"{diff_result.target_label}: {_display_name(meta.target_name)}")
    lines.append(f"Generated: {diff_result.generated_at}")
    lines.append("=" * 80)

    # Collect all changed fields across all components
    field_changes: dict[str, list[tuple[str, str, object, object]]] = {}  # field -> [(id, name, old, new), ...]

    all_diffs = diff_result.metric_diffs + diff_result.dimension_diffs
    for diff in all_diffs:
        if diff.change_type == ChangeType.MODIFIED and diff.changed_fields:
            for field, (old_val, new_val) in diff.changed_fields.items():
                if field not in field_changes:
                    field_changes[field] = []
                field_changes[field].append((diff.id, _display_name(diff.name), old_val, new_val))

    # Use shared detect_breaking_changes for breaking change detection
    breaking = detect_breaking_changes(diff_result)
    # Filter to only type/schema changes (not removals) for inline display
    breaking_field_changes = [b for b in breaking if b["change_type"] in ("type_changed", "schema_changed")]

    # Summary
    lines.append("")
    lines.append(ANSIColors.bold("SUMMARY", c))
    lines.append(f"Total changes: {summary.total_changes}")
    lines.append(f"  Added: {ANSIColors.green(str(summary.total_added), c)}")
    lines.append(f"  Removed: {ANSIColors.red(str(summary.total_removed), c)}")
    lines.append(f"  Modified: {ANSIColors.yellow(str(summary.total_modified), c)}")
    lines.append(f"Fields with changes: {len(field_changes)}")

    # Breaking changes warning
    if breaking_field_changes:
        lines.append("")
        lines.append(ANSIColors.red("⚠  BREAKING CHANGES DETECTED", c))
        lines.append("-" * 40)
        for bc in breaking_field_changes:
            lines.append(f"  {bc['component_id']}: {bc['field']} changed")
            lines.append(
                f"    '{_format_diff_value(bc['old_value'], truncate=False)}' → '{_format_diff_value(bc['new_value'], truncate=False)}'",
            )

    # Group by field
    lines.append("")
    lines.append(ANSIColors.bold("CHANGES BY FIELD", c))
    lines.append("-" * 80)

    for field in sorted(field_changes.keys()):
        changes = field_changes[field]
        lines.append("")
        lines.append(f"{ANSIColors.cyan(field, c)} ({len(changes)} component{'s' if len(changes) != 1 else ''}):")

        items_to_show = changes if limit == 0 else changes[:limit]
        for comp_id, _comp_name, old_val, new_val in items_to_show:
            old_str = _format_diff_value(old_val, truncate=True)
            new_str = _format_diff_value(new_val, truncate=True)
            lines.append(f"  {comp_id}: '{old_str}' → '{new_str}'")

        if limit > 0 and len(changes) > limit:
            lines.append(f"  ... and {len(changes) - limit} more")

    # Added/removed summary
    added = [d for d in all_diffs if d.change_type == ChangeType.ADDED]
    removed = [d for d in all_diffs if d.change_type == ChangeType.REMOVED]

    if added:
        lines.append("")
        lines.append(ANSIColors.green(f"ADDED ({len(added)})", c))
        added_to_show = added if limit == 0 else added[:limit]
        lines.extend(f"  [+] {diff.id}" for diff in added_to_show)
        if limit > 0 and len(added) > limit:
            lines.append(f"  ... and {len(added) - limit} more")

    if removed:
        lines.append("")
        lines.append(ANSIColors.red(f"REMOVED ({len(removed)})", c))
        removed_to_show = removed if limit == 0 else removed[:limit]
        lines.extend(f"  [-] {diff.id}" for diff in removed_to_show)
        if limit > 0 and len(removed) > limit:
            lines.append(f"  ... and {len(removed) - limit} more")

    # Inventory sections (counted in the totals above, so they must be listed too)
    inventory_sections = (
        ("Calculated Metrics", diff_result.calc_metrics_diffs),
        ("Segments", diff_result.segments_diffs),
    )
    markers = ((ChangeType.ADDED, "[+]"), (ChangeType.REMOVED, "[-]"), (ChangeType.MODIFIED, "[~]"))
    for title, inv_diffs in inventory_sections:
        if inv_diffs is None:
            continue
        entries = [
            f"  {marker} {d.id}  {_display_name(d.name)}" if _display_name(d.name) else f"  {marker} {d.id}"
            for change_type, marker in markers
            for d in inv_diffs
            if d.change_type == change_type
        ]
        if not entries:
            continue
        lines.append("")
        lines.append(ANSIColors.bold(f"{title} ({len(entries)})", c))
        lines.extend(entries if limit == 0 else entries[:limit])
        if limit > 0 and len(entries) > limit:
            lines.append(f"  ... and {len(entries) - limit} more")

    lines.append("")
    lines.append("=" * 80)
    lines.append(ANSIColors.cyan(f"Summary: {summary.natural_language_summary}", c))
    if summary.metadata_summary_line:
        lines.append(summary.metadata_summary_line)
    lines.append("=" * 80)

    return "\n".join(lines)

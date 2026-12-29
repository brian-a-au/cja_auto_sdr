"""Run-summary output and presentation helpers.

This module contains the output/presentation layer for run summaries:
writing JSON output, GitHub step summary generation, and quality/diff/org
step summary builders. The run-summary schema, payload assembly, and
status inference remain in ``generator.py``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.api.quality_policy import count_quality_issues_by_severity
from cja_auto_sdr.core.constants import QUALITY_SEVERITY_ORDER
from cja_auto_sdr.core.error_output import print_document
from cja_auto_sdr.core.json_io import dumps_json, write_json_atomic_compatible
from cja_auto_sdr.output.markdown_escape import escape_markdown_table_cell

if TYPE_CHECKING:
    from cja_auto_sdr.core.logging import AnyLogger
    from cja_auto_sdr.diff.models import DiffResult
    from cja_auto_sdr.org.models import OrgReportResult
    from cja_auto_sdr.pipeline.models import ProcessingResult


def aggregate_quality_issues(results: list[ProcessingResult]) -> list[dict[str, Any]]:
    """Flatten quality issues across processing results with data view context."""
    issues: list[dict[str, Any]] = []
    for result in results:
        for issue in result.dq_issues:
            issue_with_context = dict(issue)
            issue_with_context.setdefault("Data View ID", result.data_view_id)
            issue_with_context.setdefault("Data View Name", result.data_view_name)
            issues.append(issue_with_context)
    return issues


def write_run_summary_output(summary: dict[str, Any], output: str, output_dir: str | Path = ".") -> str:
    """Write structured run summary JSON to file or stdout."""
    output_to_stdout = output in ("-", "stdout")
    if output_to_stdout:
        print_document(dumps_json(summary, indent=2, ensure_ascii=False))
        return "stdout"

    output_path = Path(output)
    if not output_path.is_absolute():
        output_path = Path(output_dir) / output_path
    write_json_atomic_compatible(output_path, summary, indent=2, ensure_ascii=False, trailing_newline=True)
    return str(output_path)


def append_github_step_summary(markdown: str, logger: AnyLogger | None = None) -> bool:
    """Append markdown to GitHub Actions job summary when available."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return False

    try:
        # cja-rule: allow CJA002 GitHub gives the file, and each step appends to it
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(markdown.rstrip() + "\n\n")
        return True
    except OSError as e:
        if logger is not None:
            logger.warning("Failed to write GitHub step summary: %s", e)
        return False


def build_quality_step_summary(results: list[ProcessingResult]) -> str:
    """Build markdown summary table for quality issues."""
    return render_quality_step_summary(results, aggregate_quality_issues(results))


def render_quality_step_summary(results: list[ProcessingResult], all_issues: list[dict[str, Any]]) -> str:
    """Return the markdown summary of *all_issues*, the quality issues of *results*."""
    total_views = len(results)
    successful_views = sum(1 for r in results if r.success)
    severity_counts = count_quality_issues_by_severity(all_issues)

    lines = [
        "### Data Quality Summary",
        "",
        f"- Data views processed: {successful_views}/{total_views}",
        f"- Total quality issues: {len(all_issues)}",
        "",
    ]

    if severity_counts:
        lines.extend(["| Severity | Count |", "|---|---:|"])
        for severity in QUALITY_SEVERITY_ORDER:
            count = severity_counts.get(severity, 0)
            if count > 0:
                lines.append(f"| {severity} | {count} |")
        lines.append("")

    lines.extend(["| Data View | ID | Issues | Highest Severity |", "|---|---|---:|---|"])
    for result in results:
        highest = "NONE"
        for severity in QUALITY_SEVERITY_ORDER:
            if result.dq_severity_counts.get(severity, 0) > 0:
                highest = severity
                break
        lines.append(
            f"| {escape_markdown_table_cell(result.data_view_name or '-')} | `{result.data_view_id}` | {result.dq_issues_count} | {highest} |",
        )

    return "\n".join(lines)


def build_diff_step_summary(diff_result: DiffResult) -> str:
    """Build markdown summary table for diff output."""
    from cja_auto_sdr.output.diff.common import _display_name

    summary = diff_result.summary
    lines = [
        "### Diff Summary",
        "",
        f"- Source: `{diff_result.metadata_diff.source_id}` ({escape_markdown_table_cell(_display_name(diff_result.metadata_diff.source_name))})",
        f"- Target: `{diff_result.metadata_diff.target_id}` ({escape_markdown_table_cell(_display_name(diff_result.metadata_diff.target_name))})",
        f"- Total changes: {summary.total_changes}",
        *([f"- {summary.metadata_summary_line}"] if summary.metadata_summary_line else []),
        "",
        "| Type | Source | Target | Added | Removed | Modified | Unchanged |",
        "|---|---:|---:|---:|---:|---:|---:|",
        (
            f"| Metrics | {summary.source_metrics_count} | {summary.target_metrics_count} | "
            f"{summary.metrics_added} | {summary.metrics_removed} | {summary.metrics_modified} | {summary.metrics_unchanged} |"
        ),
        (
            f"| Dimensions | {summary.source_dimensions_count} | {summary.target_dimensions_count} | "
            f"{summary.dimensions_added} | {summary.dimensions_removed} | {summary.dimensions_modified} | {summary.dimensions_unchanged} |"
        ),
    ]

    if summary.source_calc_metrics_count > 0 or summary.target_calc_metrics_count > 0:
        lines.append(
            f"| Calc Metrics | {summary.source_calc_metrics_count} | {summary.target_calc_metrics_count} | "
            f"{summary.calc_metrics_added} | {summary.calc_metrics_removed} | {summary.calc_metrics_modified} | {summary.calc_metrics_unchanged} |",
        )
    if summary.source_segments_count > 0 or summary.target_segments_count > 0:
        lines.append(
            f"| Segments | {summary.source_segments_count} | {summary.target_segments_count} | "
            f"{summary.segments_added} | {summary.segments_removed} | {summary.segments_modified} | {summary.segments_unchanged} |",
        )

    return "\n".join(lines)


def build_org_step_summary(result: OrgReportResult) -> str:
    """Build markdown summary table for org-report output."""
    dist = result.distribution
    lines = [
        "### Org Report Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Data Views Analyzed | {result.successful_data_views} / {result.total_data_views} |",
        f"| Data View Fetch Failures | {result.failed_data_views} |",
        f"| Total Unique Components | {result.total_unique_components} |",
        f"| Total Unique Metrics | {result.total_unique_metrics} |",
        f"| Total Unique Dimensions | {result.total_unique_dimensions} |",
        f"| Core Components | {dist.total_core} |",
        f"| Common Components | {dist.total_common} |",
        f"| Limited Components | {dist.total_limited} |",
        f"| Isolated Components | {dist.total_isolated} |",
        f"| Recommendations | {len(result.recommendations)} |",
        f"| Governance Violations | {len(result.governance_violations or [])} |",
        f"| Duration (s) | {result.duration:.2f} |",
    ]
    return "\n".join(lines)

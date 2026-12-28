"""Markdown org-report writer.

Renders OrgReportResult as a GitHub-flavored Markdown document.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.constants import effective_governance_overlap_threshold
from cja_auto_sdr.core.json_io import write_text_atomic_compatible
from cja_auto_sdr.core.version import __version__
from cja_auto_sdr.org.models import (
    OrgReportResult,
    OrgReportTrending,
)
from cja_auto_sdr.org.writers.common import (
    _format_recommendation_context_entries as _format_recommendation_context_entries_impl,
)
from cja_auto_sdr.org.writers.common import _governance_check_rows, common_band_label, threshold_percent
from cja_auto_sdr.org.writers.common import (
    _normalize_recommendation_for_json as _normalize_recommendation_for_json_impl,
)
from cja_auto_sdr.org.writers.compat import make_override_proxy
from cja_auto_sdr.org.writers.trending import (
    _render_trending_markdown as _render_trending_markdown_impl,
)

if TYPE_CHECKING:
    from cja_auto_sdr.core.logging import AnyLogger

_format_recommendation_context_entries = make_override_proxy(
    __name__,
    "_format_recommendation_context_entries",
    _format_recommendation_context_entries_impl,
)
_normalize_recommendation_for_json = make_override_proxy(
    __name__,
    "_normalize_recommendation_for_json",
    _normalize_recommendation_for_json_impl,
)
_render_trending_markdown = make_override_proxy(
    __name__,
    "_render_trending_markdown",
    _render_trending_markdown_impl,
)


def escape_markdown_table_cell(value: Any) -> str:
    """Escape a Markdown cell (imported lazily to avoid re-entering the output package at load)."""
    from cja_auto_sdr.output.markdown_escape import escape_markdown_table_cell as _escape

    return _escape(value)


def write_org_report_markdown(
    result: OrgReportResult,
    output_path: Path | None,
    output_dir: str,
    logger: AnyLogger,
    trending: OrgReportTrending | None = None,
) -> str:
    """Write org report as GitHub-flavored markdown.

    Args:
        result: OrgReportResult from analysis
        output_path: Optional specific output path
        output_dir: Output directory if no path specified
        logger: Logger instance
        trending: Optional trending data to append

    Returns:
        Path to created Markdown file
    """
    if output_path:
        file_path = output_path if str(output_path).endswith(".md") else Path(f"{output_path}.md")
    else:
        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        file_path = Path(output_dir) / f"org_report_{result.org_id}_{timestamp}.md"

    lines = []

    # Header
    lines.append(f"# Org-Wide Component Analysis Report: {result.org_id}")
    lines.append("")
    lines.append(f"**Organization:** {result.org_id}")
    lines.append(f"**Generated:** {result.timestamp}")
    lines.append("")

    # Summary Table
    # Calculate total aggregates (non-unique counts across all data views)
    total_metrics_aggregate = sum(dv.metric_count for dv in result.data_view_summaries if dv.error is None)
    total_dimensions_aggregate = sum(dv.dimension_count for dv in result.data_view_summaries if dv.error is None)
    total_components_aggregate = sum(dv.total_components for dv in result.data_view_summaries if dv.error is None)
    total_derived_metrics = sum(dv.derived_metric_count for dv in result.data_view_summaries if dv.error is None)
    total_derived_dimensions = sum(dv.derived_dimension_count for dv in result.data_view_summaries if dv.error is None)
    total_derived_fields = total_derived_metrics + total_derived_dimensions

    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|--------|-------|")
    lines.append(f"| Data Views Analyzed | {result.successful_data_views} / {result.total_data_views} |")
    if result.is_sampled:
        lines.append(f"| Sampled From | {result.total_available_data_views} available data views |")
    lines.append(f"| Data View Fetch Failures | {result.failed_data_views} |")
    lines.append(f"| Total Unique Metrics | {result.total_unique_metrics:,} |")
    lines.append(f"| Total Unique Dimensions | {result.total_unique_dimensions:,} |")
    lines.append(f"| Total Unique Components | {result.total_unique_components:,} |")
    lines.append(f"| Total Metrics (Non-Unique) | {total_metrics_aggregate:,} |")
    lines.append(f"| Total Dimensions (Non-Unique) | {total_dimensions_aggregate:,} |")
    lines.append(f"| Total Components (Non-Unique) | {total_components_aggregate:,} |")
    lines.append(f"| Derived Metrics (Non-Unique) | {total_derived_metrics:,} |")
    lines.append(f"| Derived Dimensions (Non-Unique) | {total_derived_dimensions:,} |")
    lines.append(f"| Total Derived Fields (Non-Unique) | {total_derived_fields:,} |")
    lines.append(f"| Analysis Duration | {result.duration:.2f}s |")
    lines.append("")

    # Distribution
    lines.append("## Component Distribution")
    lines.append("")
    lines.append("| Category | Metrics | Dimensions | Total |")
    lines.append("|----------|--------:|----------:|------:|")

    dist = result.distribution
    # Build correct label for core threshold
    if result.parameters.core_min_count is None:
        core_label = f"{threshold_percent(result.parameters.core_threshold)}%+"
        core_desc = f"{threshold_percent(result.parameters.core_threshold)}% or more of"
    else:
        core_label = f">={result.parameters.core_min_count}"
        core_desc = f"{result.parameters.core_min_count} or more"

    lines.append(
        f"| Core ({core_label} DVs) | {len(dist.core_metrics)} | {len(dist.core_dimensions)} | {dist.total_core} |",
    )
    lines.append(
        f"| {common_band_label(result.parameters.core_threshold, result.parameters.core_min_count)} | {len(dist.common_metrics)} | {len(dist.common_dimensions)} | {dist.total_common} |",
    )
    lines.append(
        f"| Limited (2+ DVs) | {len(dist.limited_metrics)} | {len(dist.limited_dimensions)} | {dist.total_limited} |",
    )
    lines.append(
        f"| Isolated (1 DV only) | {len(dist.isolated_metrics)} | {len(dist.isolated_dimensions)} | {dist.total_isolated} |",
    )
    lines.append("")

    # Data Views Table
    lines.append("## Data Views")
    lines.append("")
    lines.append("| Name | ID | Metrics | Dimensions | Status |")
    lines.append("|------|----|---------:|----------:|--------|")

    for dv in sorted(result.data_view_summaries, key=lambda x: x.data_view_name):
        name = escape_markdown_table_cell(dv.data_view_name)
        if dv.error is not None:
            lines.append(f"| {name} | `{dv.data_view_id}` | ERROR | - | {dv.status} |")
        else:
            lines.append(f"| {name} | `{dv.data_view_id}` | {dv.metric_count} | {dv.dimension_count} | {dv.status} |")
    lines.append("")

    # Core Components
    if dist.total_core > 0:
        lines.append("## Core Components")
        lines.append("")
        lines.append(f"Components present in {core_desc} data views.")
        lines.append("")

        # Check if any components have names
        has_names = any(info.name for info in result.component_index.values())

        if dist.core_metrics:
            lines.append("### Core Metrics")
            lines.append("")
            if has_names:
                lines.append("| Component ID | Name | Data View Count |")
                lines.append("|--------------|------|----------------:|")
            else:
                lines.append("| Component ID | Data View Count |")
                lines.append("|--------------|----------------:|")
            for comp_id in dist.core_metrics[:20]:
                info = result.component_index.get(comp_id)
                if info:
                    if has_names:
                        name = escape_markdown_table_cell(info.name or "-")
                        lines.append(f"| `{comp_id}` | {name} | {info.presence_count} |")
                    else:
                        lines.append(f"| `{comp_id}` | {info.presence_count} |")
            if len(dist.core_metrics) > 20:
                if has_names:
                    lines.append(f"| *... {len(dist.core_metrics) - 20} more* | | |")
                else:
                    lines.append(f"| *... {len(dist.core_metrics) - 20} more* | |")
            lines.append("")

        if dist.core_dimensions:
            lines.append("### Core Dimensions")
            lines.append("")
            if has_names:
                lines.append("| Component ID | Name | Data View Count |")
                lines.append("|--------------|------|----------------:|")
            else:
                lines.append("| Component ID | Data View Count |")
                lines.append("|--------------|----------------:|")
            for comp_id in dist.core_dimensions[:20]:
                info = result.component_index.get(comp_id)
                if info:
                    if has_names:
                        name = escape_markdown_table_cell(info.name or "-")
                        lines.append(f"| `{comp_id}` | {name} | {info.presence_count} |")
                    else:
                        lines.append(f"| `{comp_id}` | {info.presence_count} |")
            if len(dist.core_dimensions) > 20:
                if has_names:
                    lines.append(f"| *... {len(dist.core_dimensions) - 20} more* | | |")
                else:
                    lines.append(f"| *... {len(dist.core_dimensions) - 20} more* | |")
            lines.append("")

    # Similarity Matrix
    # cja-rule: allow CJA006 the section needs at least one pair
    if result.similarity_pairs:
        lines.append("## High Overlap Pairs")
        lines.append("")
        effective_threshold = effective_governance_overlap_threshold(result.parameters.overlap_threshold)
        threshold_note = ""
        if result.parameters.overlap_threshold > 0.9:
            threshold_note = f" (configured {threshold_percent(result.parameters.overlap_threshold)}%, capped at 90% for governance checks)"
        lines.append(
            f"Data view pairs with >= {threshold_percent(effective_threshold)}% Jaccard similarity{threshold_note}."
        )
        lines.append("")
        lines.append("| Data View 1 | Data View 2 | Similarity | Shared |")
        lines.append("|-------------|-------------|------------|-------:|")

        for pair in result.similarity_pairs[:15]:
            name1 = escape_markdown_table_cell(pair.dv1_name)
            name2 = escape_markdown_table_cell(pair.dv2_name)
            lines.append(f"| {name1} | {name2} | {pair.jaccard_similarity * 100:.1f}% | {pair.shared_count} |")

        if len(result.similarity_pairs) > 15:
            lines.append(f"| *... {len(result.similarity_pairs) - 15} more pairs* | | | |")
        lines.append("")

    if result.governance_checks:
        lines.extend(["## Governance Checks", ""])
        lines.extend(
            "- " + "; ".join(f"**{key}:** {value}" for key, value in row.items() if value != "")
            for row in _governance_check_rows(result.governance_checks)
        )
        lines.append("")

    # Recommendations
    if result.recommendations:
        lines.append("## Recommendations")
        lines.append("")

        for i, raw_rec in enumerate(result.recommendations, 1):
            rec = _normalize_recommendation_for_json(raw_rec)
            severity = rec.get("severity", "low")
            severity_badge = {"high": "\U0001f534", "medium": "\U0001f7e1", "low": "\U0001f535"}.get(severity, "\u26aa")
            rec_type = str(rec.get("type", "Unknown")).replace("_", " ").title()
            lines.append(f"### {i}. {severity_badge} {rec_type}")
            lines.append("")
            reason = escape_markdown_table_cell(rec.get("reason", "No details provided."))
            lines.append(reason)
            lines.append("")

            for label, value in _format_recommendation_context_entries(rec):
                value_text = escape_markdown_table_cell(value)
                lines.append(f"- **{label}:** {value_text}")
            lines.append("")

    # Trending section (v3.4.0)
    if trending is not None and len(trending.snapshots) >= 2:
        lines.append(_render_trending_markdown(trending))

    # Footer
    lines.append("---")
    lines.append("")
    lines.append(f"*Report generated by CJA SDR Generator v{__version__}*")

    # Write file
    write_text_atomic_compatible(file_path, "\n".join(lines))

    logger.info("Markdown report written to %s", file_path)
    return str(file_path)

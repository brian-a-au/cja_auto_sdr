"""Characterization tests for `cja_auto_sdr.org.writers.csv.write_org_report_csv`.

Covers the distribution-bucket assignment for the components CSV, guarding the
refactor from an O(n) membership-list scan per component to an O(1) dict lookup
built once ahead of the loop (see B1 in the v3.11.2 performance plan).
"""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import PropertyMock, patch

from cja_auto_sdr.org.writers.csv import write_org_report_csv

# Exact `org_report_components.csv` body captured from a baseline run of the
# unchanged writer against `rich_org_report_result()`. Any refactor of the
# bucket-assignment logic must reproduce this byte-for-byte.
EXPECTED_COMPONENTS_CSV = (
    "Component ID,Component Type,Name,Data View Count,Coverage (%),Distribution Bucket,Data Views\n"
    "metric/common/1,Metric,Common Metric,2,100.0,Common,dv_001;dv_002\n"
    "dimension/common/1,Dimension,Common Dimension,2,100.0,Common,dv_001;dv_002\n"
    "metric/core/1,Metric,Core Metric One,2,100.0,Core,dv_001;dv_003\n"
    "metric/core/2,Metric,Core Metric Two,2,100.0,Core,dv_001;dv_003\n"
    "dimension/core/1,Dimension,Core Dimension,2,100.0,Core,dv_001;dv_003\n"
    "metric/isolated/1,Metric,Isolated Metric,1,50.0,Isolated,dv_003\n"
    "dimension/isolated/1,Dimension,Isolated Dimension,1,50.0,Isolated,dv_003\n"
    "metric/limited/1,Metric,Limited Metric,2,100.0,Limited,dv_001;dv_002\n"
    "dimension/limited/1,Dimension,Limited Dimension,2,100.0,Limited,dv_001;dv_002\n"
)


def test_components_csv_bucket_assignment_unchanged(tmp_path, rich_org_report_result):
    """Distribution-bucket assignment in the components CSV is byte-identical.

    Guards against regressions when the per-component `if/elif` membership-list
    scan is replaced with a single `bucket_by_id` dict built once before the
    loop.
    """
    result = rich_org_report_result
    logger = logging.getLogger("test_org_writers_csv")

    returned = write_org_report_csv(result, None, str(tmp_path), logger)

    body = (Path(returned) / "org_report_components.csv").read_text(encoding="utf-8")

    assert body == EXPECTED_COMPONENTS_CSV


def test_csv_writer_reads_successful_count_once_per_table(tmp_path, rich_org_report_result):
    """The property loops over every summary, so it is read per table, not per component.

    After hoisting there are two reads: one for the summary row and one ahead of
    the components loop.
    """
    result = rich_org_report_result
    logger = logging.getLogger("test_org_writers_csv")

    with patch.object(type(result), "successful_data_views", new_callable=PropertyMock, return_value=3) as prop:
        write_org_report_csv(result, None, str(tmp_path), logger)

    assert prop.call_count <= 2


def test_org_csv_with_no_components_writes_headers(tmp_path, rich_org_report_result):
    """Every view failed or was empty: the components CSV still gets its header row."""
    import dataclasses

    from cja_auto_sdr.org.models import ComponentDistribution

    result = dataclasses.replace(
        rich_org_report_result,
        component_index={},
        distribution=ComponentDistribution(),
        similarity_pairs=None,
    )
    logger = logging.getLogger("test_org_writers_csv")

    returned = write_org_report_csv(result, None, str(tmp_path), logger)

    body = (Path(returned) / "org_report_components.csv").read_text(encoding="utf-8")
    assert body == EXPECTED_COMPONENTS_CSV.splitlines(keepends=True)[0]


def test_csv_rerun_removes_only_its_own_optional_files(tmp_path, rich_org_report_result):
    """A rerun into the same folder must not leave tables of the earlier run beside the new ones."""
    import dataclasses

    from cja_auto_sdr.org.models import OrgReportTrending, SimilarityPair, TrendingDelta, TrendingSnapshot

    logger = logging.getLogger("test_org_writers_csv")
    first = dataclasses.replace(
        rich_org_report_result,
        similarity_pairs=[SimilarityPair("dv_001", "A", "dv_003", "B", 0.95, 19, 20)],
        recommendations=[{"type": "governance", "severity": "low", "reason": "Review the names"}],
        governance_checks=[
            {
                "type": "duplicate_threshold_exceeded",
                "status": "pass",
                "threshold": 3,
                "actual": 1,
                "denominator": 1,
                "denominator_type": "data_view_pairs",
                "reason": None,
                "scope": {
                    "selected_data_views": 3,
                    "successful_data_views": 2,
                    "failed_data_views": 1,
                    "total_available_data_views": 3,
                    "is_sampled": False,
                },
            }
        ],
    )
    trending = OrgReportTrending(
        snapshots=[TrendingSnapshot(timestamp="2026-01-01T00:00:00Z"), TrendingSnapshot("2026-02-01T00:00:00Z")],
        deltas=[TrendingDelta(from_timestamp="2026-01-01T00:00:00Z", to_timestamp="2026-02-01T00:00:00Z")],
        drift_scores={"dv_001": 0.5},
        window_size=2,
    )
    target = tmp_path / "report"
    always = {f"org_report_{name}.csv" for name in ("summary", "data_views", "components", "distribution")}
    optional = {
        f"org_report_{name}.csv"
        for name in (
            "similarity",
            "recommendations",
            "governance_checks",
            "trending",
            "trending_deltas",
            "trending_drift",
        )
    }

    write_org_report_csv(first, target, str(tmp_path), logger, trending=trending)
    assert {path.name for path in target.iterdir()} == always | optional

    # Files of the user stay, also when their name starts like the ones of the report.
    (target / "org_report_similarity_reviewed.csv").write_text("mine", encoding="utf-8")
    (target / "notes.csv").write_text("mine", encoding="utf-8")
    second = dataclasses.replace(first, similarity_pairs=[], recommendations=[], governance_checks=[])
    write_org_report_csv(second, target, str(tmp_path), logger)
    assert {path.name for path in target.iterdir()} == always | {"org_report_similarity_reviewed.csv", "notes.csv"}

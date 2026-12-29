"""``--compare-org-report`` never reports a difference that comes only from other settings.

Two reports can be compared only when both runs asked for the same thing. Every field of
``OrgReportConfig`` therefore needs a decision: either a different value gives a warning that names the
field, or the comparison fails, or the field cannot change the comparison and is in ``DOES_NOT_MATTER``.
The test does not believe the table: it compares two runs of the same organization that differ in one field.
"""

from __future__ import annotations

import dataclasses
import json
from unittest.mock import patch

import pytest

from cja_auto_sdr import generator
from cja_auto_sdr.org.models import OrgReportConfig
from tests.contract_harness import DV_ID, DV_ID_2, Workspace, component, healthy_org, run_cli

FIELDS = {field.name: field for field in dataclasses.fields(OrgReportConfig) if field.name != "compare_org_report"}

DOES_NOT_MATTER = {
    "summary_only": "it changes only what is printed",
    "verbose": "it changes only what is printed",
    "quiet": "it changes only what is printed",
    "include_names": "it adds names",
    "include_component_types": "it adds counts for each type",
    "include_metadata": "it adds owners and dates",
    "include_drift": "it adds details to a pair",
    "include_owner_summary": "it adds a table",
    "sample_seed": "it needs a sample, and a sampled report is refused",
    "sample_stratified": "it needs a sample, and a sampled report is refused",
    "use_cache": "a cached data view gives the same numbers",
    "cache_max_age_hours": "a cached data view gives the same numbers",
    "clear_cache": "a cached data view gives the same numbers",
    "validate_cache": "a cached data view gives the same numbers",
    "enable_clustering": "it adds clusters, and the comparison does not read them",
    "cluster_method": "it changes clusters, and the comparison does not read them",
    "skip_similarity": "without pairs in one report, the comparison leaves the pairs out",
    "similarity_max_dvs": "without pairs in one report, the comparison leaves the pairs out",
    "force_similarity": "without pairs in one report, the comparison leaves the pairs out",
    "org_stats_only": "without pairs in one report, the comparison leaves the pairs out",
    "cja_per_thread": "it changes only how the data is fetched",
    "isolated_review_threshold": "it changes the recommendations, and the comparison does not read them",
    "duplicate_threshold": "it changes the exit code, and the comparison does not read it",
    "isolated_threshold": "it changes the exit code, and the comparison does not read it",
    "fail_on_threshold": "it changes the exit code, and the comparison does not read it",
    "audit_naming": "it adds an audit",
    "flag_stale": "it adds an audit",
    "memory_warning_threshold_mb": "it only prints a warning",
    "memory_limit_mb": "it stops the run or changes nothing",
    "skip_lock": "it changes only which runs may work at the same time",
    "lock_stale_threshold_seconds": "it changes only which runs may work at the same time",
}
"""Field -> why another value cannot change what the comparison reports."""

_NOT_A_DIFFERENCE = {"current_timestamp", "previous_timestamp", "summary", "warnings"}


def _org():
    """Two equal data views and one that has a component of its own, so that every threshold decides something."""
    org = healthy_org()
    third = "dv_contract_three"
    org.data_views.append({**org.data_views[0], "id": third, "name": "Contract Three"})
    for kind in (org.metrics, org.dimensions):
        kind[third] = kind[DV_ID_2] = list(kind[DV_ID])
    org.metrics[DV_ID_2] = [*org.metrics[DV_ID_2], component("metrics", "only_two", "Only two")]
    return org


def _other_values(field: dataclasses.Field) -> tuple[object, ...]:
    if isinstance(field.default, bool):
        return (not field.default,)
    if "float" in str(field.type):
        return (0.05, 1.0)
    if "int" in str(field.type):
        return (1, 2)
    return ("Two",) if field.default is None else ("complete",)


def _run(folder, *options: str, **changed: object):
    """Run an org report whose configuration has the *changed* fields. Return the run and its comparison."""
    comparisons = []

    def _config(**values: object) -> OrgReportConfig:
        return OrgReportConfig(**{**values, **changed})

    def _compare(*args: object) -> object:
        comparisons.append(real(*args))
        return comparisons[-1]

    real = generator.compare_org_reports
    argv = ("--org-report", "--format", "json", "--output", "report.json", *options)
    with patch.object(generator, "OrgReportConfig", _config), patch.object(generator, "compare_org_reports", _compare):
        return run_cli(argv, Workspace.create(folder), org=_org()), next(iter(comparisons), None)


@pytest.fixture(scope="module")
def baseline(tmp_path_factory):
    result, _ = _run(tmp_path_factory.mktemp("baseline"))
    assert result.exit_code == 0, result.describe()
    return result.written["report.json"]


@pytest.mark.parametrize("name", FIELDS)
def test_other_settings_are_never_reported_as_drift(name, baseline, tmp_path):
    decided = set()
    for number, value in enumerate(_other_values(FIELDS[name])):
        result, comparison = _run(tmp_path / str(number), "--compare-org-report", str(baseline), **{name: value})
        if result.exit_code:
            decided.add("refused")
            continue
        assert comparison is not None, result.describe()
        drift = {
            key: found
            for key, found in dataclasses.asdict(comparison).items()
            if found and key not in _NOT_A_DIFFERENCE
        }
        if any(name in warning for warning in comparison.warnings):
            decided.add("named")
        else:
            assert not drift, (
                f"The same organization gives {drift} when {name}={value!r}, and no warning names {name}. Compare the "
                "field in _org_baseline_threshold_warnings() or _org_baseline_scope_warnings() in generator.py."
            )
    assert bool(decided) != (name in DOES_NOT_MATTER), (
        f"{name}: the comparison {' or '.join(decided)} another value, so remove it from DOES_NOT_MATTER."
        if decided
        else f"Nothing compares OrgReportConfig.{name} with the baseline. Compare it in generator.py, or add it to "
        "DOES_NOT_MATTER with the reason why another value cannot change the numbers of the comparison."
    )


def test_the_table_names_real_fields():
    assert set(DOES_NOT_MATTER) <= set(FIELDS), f"Remove {sorted(set(DOES_NOT_MATTER) - set(FIELDS))}"


def test_a_baseline_of_another_organization_is_refused(baseline, tmp_path):
    """Other data views are no drift. The report itself is still written."""
    report = json.loads(baseline.read_text(encoding="utf-8"))
    other = tmp_path / "other.json"
    other.write_text(json.dumps({**report, "org_id": "F" * 24 + "@AdobeOrg"}), encoding="utf-8")
    result, comparison = _run(tmp_path / "run", "--compare-org-report", str(other))
    assert result.exit_code == 1 and comparison is None, result.describe()
    assert "F" * 24 in result.stderr
    assert "report.json" in result.written

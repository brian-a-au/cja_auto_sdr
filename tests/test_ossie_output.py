"""Tests for the Apache Ossie output (``--format ossie``)."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd
import pytest

from cja_auto_sdr.api.fetch import EndpointFetchStatus
from cja_auto_sdr.core.constants import FORMAT_ALIASES
from cja_auto_sdr.core.json_io import write_text_atomic_compatible
from cja_auto_sdr.core.version import __version__
from cja_auto_sdr.inventory.calculated_metrics import CalculatedMetricsInventory, CalculatedMetricSummary
from cja_auto_sdr.inventory.derived_fields import DerivedFieldInventory, DerivedFieldSummary
from cja_auto_sdr.inventory.segments import SegmentsInventory, SegmentSummary
from cja_auto_sdr.output.ossie import (
    ADOBE_CJA,
    CONVERTER_NAME,
    OSSIE_SPEC_COMMIT,
    OSSIE_SPEC_VERSION,
    PORTABILITY_PROTOCOL_VERSION,
    assign_names,
    build_ossie_documents,
    canonical_json,
    serialize_ossie_json,
    slugify,
    write_ossie_output,
)

SCHEMA_PATH = Path(__file__).parent / "ossie_schema" / "ossie-schema.json"

DATA_VIEW = {
    "id": "dv_abc123",
    "name": "Web Sales",
    "description": "Sales on the web site",
    "owner": {"name": "Ana"},
    "timezoneDesignator": "US/Pacific",
}
DIMENSIONS = [
    {
        "id": "variables/page",
        "name": "Page",
        "title": "Page Name",
        "description": "The page a person saw",
        "type": "string",
        "schemaPath": "web.webPageDetails.name",
        "persistenceSetting": {"enabled": False},
        "hidden": False,
    },
    {"id": "variables/Revenue", "name": "Revenue Band", "title": "Revenue Band", "description": None},
]
METRICS = [
    {"id": "metrics/revenue", "name": "Revenue", "title": "Revenue", "description": "Money", "type": "currency"},
    {"id": "metrics/visits", "name": "Visits", "title": "Visits", "description": float("nan"), "precision": 0},
]
CALCULATED = [
    {
        "metric_id": "cm_rev_per_visit",
        "metric_name": "Revenue per Visit",
        "description": "Revenue divided by visits",
        "owner": "Ana",
        "owner_id": "u1",
        "formula_summary": "Revenue / Visits",
        "polarity": "positive",
        "metric_type": "currency",
        "precision": 2,
        "approved": True,
        "tags": ["finance"],
        "definition_json": '{"func": "calc-metric", "formula": {"func": "divide", "col1": 1}}',
    },
    {"metric_id": "cm_empty", "metric_name": "No Definition", "description": "", "definition_json": ""},
]
SEGMENTS = [
    {
        "segment_id": "s_mobile",
        "segment_name": "Mobile Visits",
        "description": "Visits on a phone",
        "container_type": "visit",
        "owner": "Ana",
        "tags": ["device"],
        "definition_json": '{"func": "segment", "container": {"context": "visits"}}',
    },
]
DERIVED = [
    {
        "component_id": "variables/page",
        "component_name": "Page",
        "logic_summary": "Lowercase of page URL",
        "functions_used": ["Lowercase"],
        "inferred_output_type": "string",
        "definition_json": '[{"func": "lowercase", "field": "url"}]',
    },
]


def _build(**overrides):
    arguments = {
        "data_view_id": "dv_abc123",
        "data_view": DATA_VIEW,
        "metrics": METRICS,
        "dimensions": DIMENSIONS,
        "calculated_metrics": CALCULATED,
        "segments": SEGMENTS,
        "derived_fields": DERIVED,
        "converter_version": "1.2.3",
    }
    arguments.update(overrides)
    return build_ossie_documents(**arguments)


def _walk(value):
    yield value
    if isinstance(value, dict):
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


class TestNaming:
    @pytest.mark.parametrize(
        ("adobe_id", "expected"),
        [
            ("variables/evar1", "evar1"),
            ("metrics/Revenue", "revenue"),
            ("variables/_tenant.web.pageName", "tenant_web_pagename"),
            ("dv_62ba17d5", "dv_62ba17d5"),
            ("variables/123abc", "c_123abc"),
            ("variables/a--b  c", "a_b_c"),
            ("variables/", "variables"),
            ("///", "component"),
            ("", "component"),
            ("variables/日本", "component"),
        ],
    )
    def test_slugify(self, adobe_id, expected):
        assert slugify(adobe_id) == expected

    def test_slug_is_cut_to_128_characters(self):
        assert len(slugify("variables/" + "a" * 300)) == 128

    def test_collisions_get_a_suffix_in_adobe_id_order(self):
        names = assign_names(["variables/revenue", "metrics/revenue", "metrics/Revenue"])
        assert names == {"metrics/Revenue": "revenue", "metrics/revenue": "revenue_2", "variables/revenue": "revenue_3"}

    def test_suffix_skips_a_name_that_is_in_use(self):
        names = assign_names(["a/x", "b/x", "c/x_2"])
        assert names == {"a/x": "x", "b/x": "x_3", "c/x_2": "x_2"}

    def test_names_do_not_depend_on_input_order(self):
        ids = ["variables/revenue", "metrics/revenue", "metrics/x", "other/x"]
        assert assign_names(ids) == assign_names(reversed(ids))

    def test_suffixed_name_stays_within_128_characters(self):
        long = "a" * 200
        names = assign_names([f"m/{long}", f"v/{long}"])
        assert sorted(len(name) for name in names.values()) == [128, 128]
        assert names[f"v/{long}"].endswith("_2")
        assert len(set(names.values())) == 2


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


class TestModel:
    def test_top_level(self):
        model, _ = _build()
        assert model["version"] == OSSIE_SPEC_VERSION == "0.3.0.dev0"
        assert model["name"] == "dv_abc123"
        assert model["description"] == "Web Sales\n\nSales on the web site"
        assert len(model["datasets"]) == 1

    def test_dataset_has_a_placeholder_source(self):
        dataset = _build()[0]["datasets"][0]
        assert dataset["name"] == "dv_abc123"
        assert dataset["source"] == "adobe-cja://dv_abc123"
        assert dataset["description"] == "Sales on the web site"
        data = dataset["nonportable_extensions"][0]["data"]
        assert data["id"] == "dv_abc123"
        assert data["owner"] == {"name": "Ana"}
        assert data["timezoneDesignator"] == "US/Pacific"
        assert "name" not in data

    def test_dimension_becomes_a_field(self):
        fields = _build()[0]["datasets"][0]["fields"]
        page = next(field for field in fields if field["name"] == "page")
        assert page["label"] == "Page"
        assert page["description"] == "The page a person saw"
        assert page["dimension"] == {}
        assert page["expression"] == {
            "nonportable_dialects": [{"dialect": "ADOBE_CJA", "expression": "variables/page"}]
        }
        assert page["ai_context"]["synonyms"] == ["Page", "Page Name", "variables/page"]
        extension = page["nonportable_extensions"][0]
        assert extension["vendor_name"] == ADOBE_CJA == "ADOBE_CJA"
        assert extension["data"]["id"] == "variables/page"
        assert extension["data"]["schemaPath"] == "web.webPageDetails.name"
        assert extension["data"]["type"] == "string"
        assert extension["data"]["hidden"] is False
        assert extension["data"]["persistenceSetting"] == {"enabled": False}

    def test_synonyms_have_no_repeats_and_nothing_invented(self):
        fields = _build()[0]["datasets"][0]["fields"]
        band = next(field for field in fields if field["label"] == "Revenue Band")
        assert band["ai_context"]["synonyms"] == ["Revenue Band", "variables/Revenue"]
        assert "description" not in band

    def test_metric_becomes_a_dataset_metric_without_label(self):
        metrics = _build()[0]["datasets"][0]["metrics"]
        visits = next(metric for metric in metrics if metric["name"] == "visits")
        assert "label" not in visits
        assert "dimension" not in visits
        assert "description" not in visits  # NaN is a missing value
        assert visits["expression"]["nonportable_dialects"][0]["expression"] == "metrics/visits"
        assert visits["ai_context"]["synonyms"] == ["Visits", "metrics/visits"]
        assert visits["nonportable_extensions"][0]["data"] == {"id": "metrics/visits", "precision": 0}

    def test_fields_and_metrics_share_one_namespace(self):
        dataset = _build()[0]["datasets"][0]
        names = [item["name"] for item in dataset["fields"] + dataset["metrics"]]
        assert len({name.lower() for name in names}) == len(names)
        by_id = {
            item["nonportable_extensions"][0]["data"]["id"]: item["name"]
            for item in dataset["fields"] + dataset["metrics"]
        }
        assert by_id["metrics/revenue"] == "revenue"
        assert by_id["variables/Revenue"] == "revenue_2"

    def test_calculated_metric_becomes_a_model_metric(self):
        metrics = _build()[0]["metrics"]
        metric = next(item for item in metrics if item["name"] == "cm_rev_per_visit")
        expression = metric["expression"]["nonportable_dialects"]
        assert expression == [
            {"dialect": "ADOBE_CJA", "expression": '{"formula":{"col1":1,"func":"divide"},"func":"calc-metric"}'}
        ]
        assert metric["description"] == "Revenue divided by visits"
        assert metric["ai_context"]["synonyms"] == ["Revenue per Visit", "cm_rev_per_visit"]
        assert metric["ai_context"]["instructions"] == "Calculated metric. Formula: Revenue / Visits"
        data = metric["nonportable_extensions"][0]["data"]
        assert data["id"] == "cm_rev_per_visit"
        assert data["polarity"] == "positive"
        assert data["precision"] == 2
        assert data["format"] == "currency"
        assert data["tags"] == ["finance"]
        assert data["owner"] == "Ana"

    def test_calculated_metric_without_definition_uses_its_id(self):
        model, report = _build()
        metric = next(item for item in model["metrics"] if item["name"] == "cm_empty")
        assert metric["expression"]["nonportable_dialects"][0]["expression"] == "cm_empty"
        row = next(item for item in report["components"] if item["component_id"] == "cm_empty")
        assert row == {
            "component_id": "cm_empty",
            "kind": "calculated_metric",
            "outcome": "SURVIVED_VENDOR_ONLY",
            "reason": "definition_unavailable",
        }

    def test_segments_are_a_model_level_extension(self):
        model, _ = _build()
        extension = model["nonportable_extensions"]
        assert len(extension) == 1
        assert extension[0]["vendor_name"] == "ADOBE_CJA"
        assert extension[0]["data"]["id"] == "dv_abc123"
        assert extension[0]["data"]["segments"] == [
            {
                "id": "s_mobile",
                "name": "Mobile Visits",
                "description": "Visits on a phone",
                "container_context": "visit",
                "definition": '{"container":{"context":"visits"},"func":"segment"}',
                "owner": "Ana",
                "tags": ["device"],
            }
        ]

    def test_derived_field_definition_is_attached_to_its_component(self):
        fields = _build()[0]["datasets"][0]["fields"]
        page = next(field for field in fields if field["name"] == "page")
        derived = page["nonportable_extensions"][0]["data"]["derived_field"]
        assert derived["definition"] == '[{"field":"url","func":"lowercase"}]'
        assert derived["logic_summary"] == "Lowercase of page URL"
        assert page["ai_context"]["instructions"] == "Derived field. Logic: Lowercase of page URL"

    def test_no_sql_anywhere(self):
        model, _ = _build()
        for node in _walk(model):
            if isinstance(node, dict):
                assert "sql" not in node
                assert node.get("dialect", ADOBE_CJA) == ADOBE_CJA
                assert node.get("vendor_name", ADOBE_CJA) == ADOBE_CJA

    def test_inventories_that_are_not_part_of_the_run_are_left_out(self):
        model, report = _build(calculated_metrics=None, segments=None, derived_fields=None)
        data = model["nonportable_extensions"][0]["data"]
        assert "metrics" not in model
        assert "segments" not in data
        assert data["not_included"] == {
            "calculated_metrics": "not_requested",
            "segments": "not_requested",
            "derived_fields": "not_requested",
        }
        assert {row["kind"] for row in report["components"]} == {"dimension", "metric"}

    def test_requested_but_empty_inventories_are_written_empty(self):
        model, _ = _build(calculated_metrics=[], segments=[], derived_fields=[])
        data = model["nonportable_extensions"][0]["data"]
        assert model["metrics"] == []
        assert data["segments"] == []
        assert "not_included" not in data
        assert "rows_without_id" not in data

    def test_failed_inventory_reason_is_recorded_in_the_model(self):
        model, _ = _build(segments=None, not_included={"segments": "unavailable"})
        assert model["nonportable_extensions"][0]["data"]["not_included"] == {"segments": "unavailable"}

    def test_excluded_metrics_and_dimensions_are_recorded_in_the_model(self):
        model, report = _build(metrics=None, dimensions=None, derived_fields=None)
        assert model["datasets"][0]["fields"] == []
        assert model["datasets"][0]["metrics"] == []
        assert model["nonportable_extensions"][0]["data"]["not_included"] == {
            "dimensions": "excluded",
            "metrics": "excluded",
            "derived_fields": "not_requested",
        }
        assert {row["kind"] for row in report["components"]} == {"calculated_metric", "segment"}

    def test_empty_data_view(self):
        model, report = build_ossie_documents(
            data_view_id="dv_1", data_view=None, metrics=[], dimensions=[], converter_version="1.2.3"
        )
        assert model["datasets"][0]["fields"] == []
        assert model["datasets"][0]["metrics"] == []
        assert "description" not in model
        assert report["components"] == []

    def test_unparsable_definition_is_kept_as_text(self):
        model, _ = _build(calculated_metrics=[{"metric_id": "cm_x", "definition_json": "{not json"}])
        assert model["metrics"][0]["expression"]["nonportable_dialects"][0]["expression"] == "{not json"

    def test_nan_and_infinity_never_reach_the_model(self):
        dimensions = [
            {
                "id": "variables/x",
                "name": "X",
                "score": float("inf"),
                "nested": {"a": float("nan"), "b": [float("-inf"), 1.5]},
                "other": object,
            }
        ]
        model, report = _build(dimensions=dimensions)
        data = model["datasets"][0]["fields"][0]["nonportable_extensions"][0]["data"]
        assert "score" not in data
        assert data["nested"] == {"a": None, "b": [None, 1.5]}
        assert isinstance(data["other"], str)
        serialize_ossie_json(model)
        serialize_ossie_json(report)

    def test_canonical_json_has_sorted_keys_and_no_spaces(self):
        assert canonical_json({"b": 1, "a": [1, {"d": "é", "c": None}]}) == '{"a":[1,{"c":null,"d":"é"}],"b":1}'


# ---------------------------------------------------------------------------
# Portability report (the ``ossie_portability`` input of sdr-grader)
# ---------------------------------------------------------------------------

OUTCOMES = {
    "PORTABLE",
    "REWRITTEN",
    "SURVIVED_VENDOR_ONLY",
    "PLACEHOLDER",
    "ADDED",
    "RELABELED",
    "DROPPED_DIAGNOSED",
    "DROPPED_SILENT",
    "REJECTED",
}
KIND_ORDER = ["dimension", "metric", "calculated_metric", "segment", "derived_field"]


def _rows(report):
    return {(row["kind"], row["component_id"]): (row["outcome"], row["reason"]) for row in report["components"]}


class TestReport:
    def test_top_level_keys_and_values(self):
        _, report = _build()
        assert PORTABILITY_PROTOCOL_VERSION == 1
        # The pinned commit is a constant in the code and not a report key.
        assert len(OSSIE_SPEC_COMMIT) == 40
        assert OSSIE_SPEC_COMMIT not in json.dumps(report)
        assert CONVERTER_NAME == "cja-auto-sdr"
        assert {key: value for key, value in report.items() if key != "components"} == {
            "protocol_version": 1,
            "converter_name": "cja-auto-sdr",
            "converter_version": "1.2.3",
            "ossie_spec_version": "0.3.0.dev0",
            "platform": "cja",
            "instance_id": "dv_abc123",
        }
        assert set(report) == {
            "protocol_version",
            "converter_name",
            "converter_version",
            "ossie_spec_version",
            "platform",
            "instance_id",
            "components",
        }

    @pytest.mark.parametrize("overrides", [{"data_view_id": " "}, {"converter_version": ""}])
    def test_empty_instance_or_version_is_never_reported(self, overrides):
        """sdr-grader stops with an input error on an empty ``instance_id`` or ``converter_version``."""
        with pytest.raises(ValueError):
            _build(**overrides)

    def test_rows_have_exactly_the_contract_keys(self):
        _, report = _build()
        for row in report["components"]:
            assert set(row) == {"component_id", "kind", "outcome", "reason"}
            assert row["kind"] in KIND_ORDER
            assert row["outcome"] in OUTCOMES
            assert isinstance(row["reason"], str)
            assert row["reason"]

    def test_emitted_components_survive_as_vendor_only(self):
        _, report = _build()
        assert _rows(report) == {
            ("dimension", "variables/Revenue"): ("SURVIVED_VENDOR_ONLY", "adobe_expression_only"),
            ("metric", "metrics/revenue"): ("SURVIVED_VENDOR_ONLY", "adobe_expression_only"),
            ("metric", "metrics/visits"): ("SURVIVED_VENDOR_ONLY", "adobe_expression_only"),
            ("calculated_metric", "cm_empty"): ("SURVIVED_VENDOR_ONLY", "definition_unavailable"),
            ("calculated_metric", "cm_rev_per_visit"): ("SURVIVED_VENDOR_ONLY", "adobe_expression_only"),
            ("segment", "s_mobile"): ("SURVIVED_VENDOR_ONLY", "no_ossie_construct"),
            ("derived_field", "variables/page"): ("SURVIVED_VENDOR_ONLY", "adobe_expression_only"),
        }

    def test_rows_are_ordered_by_kind_then_component_id(self):
        _, report = _build(
            dimensions=[*DIMENSIONS, {"id": "variables/a", "name": "A"}],
            metrics=list(reversed(METRICS)),
        )
        keys = [(KIND_ORDER.index(row["kind"]), row["component_id"]) for row in report["components"]]
        assert keys == sorted(keys)
        assert [row["kind"] for row in report["components"]] == [
            "dimension",
            "dimension",
            "metric",
            "metric",
            "calculated_metric",
            "calculated_metric",
            "segment",
            "derived_field",
        ]

    def test_derived_field_is_a_dimension_or_metric_without_the_derived_inventory(self):
        _, report = _build(derived_fields=None)
        assert _rows(report)[("dimension", "variables/page")] == ("SURVIVED_VENDOR_ONLY", "adobe_expression_only")
        assert "derived_field" not in {row["kind"] for row in report["components"]}

    def test_derived_metric_is_reported_as_a_derived_field(self):
        derived = [{"component_id": "metrics/visits", "component_name": "Visits", "definition_json": "[]"}]
        model, report = _build(derived_fields=derived)
        assert _rows(report)[("derived_field", "metrics/visits")] == ("SURVIVED_VENDOR_ONLY", "adobe_expression_only")
        assert ("metric", "metrics/visits") not in _rows(report)
        assert "visits" in [metric["name"] for metric in model["datasets"][0]["metrics"]]

    def test_derived_field_with_no_component_row_is_dropped_with_a_reason(self):
        derived = [*DERIVED, {"component_id": "variables/gone", "component_name": "Gone"}]
        _, report = _build(derived_fields=derived)
        assert _rows(report)[("derived_field", "variables/gone")] == ("DROPPED_DIAGNOSED", "component_row_unavailable")

    def test_repeated_id_with_different_content_is_dropped_with_a_reason(self):
        model, report = _build(
            dimensions=[*DIMENSIONS, {"id": "variables/Revenue", "name": "Another Name"}],
            calculated_metrics=[*CALCULATED, {"metric_id": "cm_empty", "metric_name": "Other"}],
            segments=[*SEGMENTS, {"segment_id": "s_mobile", "segment_name": "Other"}],
            derived_fields=[*DERIVED, {"component_id": "variables/page", "logic_summary": "Other"}],
        )
        rows = _rows(report)
        assert rows[("dimension", "variables/Revenue")] == ("DROPPED_DIAGNOSED", "repeated_id")
        assert rows[("calculated_metric", "cm_empty")] == ("DROPPED_DIAGNOSED", "repeated_id")
        assert rows[("segment", "s_mobile")] == ("DROPPED_DIAGNOSED", "repeated_id")
        # The component row is clear, so the field is in the model without the unclear definition.
        assert rows[("derived_field", "variables/page")] == ("SURVIVED_VENDOR_ONLY", "adobe_expression_only")
        page = model["datasets"][0]["fields"][0]
        assert page["name"] == "page"
        assert "derived_field" not in page["nonportable_extensions"][0]["data"]
        assert len(model["datasets"][0]["fields"]) == 1
        assert [metric["name"] for metric in model["metrics"]] == ["cm_rev_per_visit"]
        assert model["nonportable_extensions"][0]["data"]["segments"] == []

    def test_repeated_derived_field_without_a_component_row_is_dropped_as_repeated(self):
        derived = [{"component_id": "variables/gone", "logic_summary": "A"}, {"component_id": "variables/gone"}]
        _, report = _build(derived_fields=derived)
        assert _rows(report)[("derived_field", "variables/gone")] == ("DROPPED_DIAGNOSED", "repeated_id")

    def test_repeated_dimension_in_the_derived_inventory_is_dropped_as_a_derived_field(self):
        dimensions = [*DIMENSIONS, {"id": "variables/page", "name": "Another Name"}]
        _, report = _build(dimensions=dimensions)
        rows = _rows(report)
        assert rows[("derived_field", "variables/page")] == ("DROPPED_DIAGNOSED", "repeated_id")
        assert ("dimension", "variables/page") not in rows

    def test_identical_repeated_rows_are_one_component(self):
        model, report = _build(dimensions=[*DIMENSIONS, dict(DIMENSIONS[1])])
        assert len(model["datasets"][0]["fields"]) == 2
        assert _rows(report)[("dimension", "variables/Revenue")][0] == "SURVIVED_VENDOR_ONLY"

    def test_metric_with_the_id_of_a_dimension_is_dropped_with_a_reason(self):
        model, report = _build(metrics=[*METRICS, {"id": "variables/Revenue", "name": "Same ID as a dimension"}])
        rows = _rows(report)
        assert rows[("metric", "variables/Revenue")] == ("DROPPED_DIAGNOSED", "id_used_by_dimension")
        assert rows[("dimension", "variables/Revenue")][0] == "SURVIVED_VENDOR_ONLY"
        assert len(model["datasets"][0]["metrics"]) == 2

    def test_component_id_is_exactly_the_id_of_the_snapshot(self):
        """sdr-grader compares IDs as text, with no trimming and no change of case."""
        model, report = _build(
            dimensions=[{"id": " variables/Spaced ", "name": "Spaced"}, {"id": 42, "name": "Number"}],
            metrics=[],
            calculated_metrics=None,
            segments=[{"segment_id": "S_Mixed Case "}],
            derived_fields=None,
        )
        assert [row["component_id"] for row in report["components"]] == [" variables/Spaced ", "42", "S_Mixed Case "]
        fields = model["datasets"][0]["fields"]
        assert [field["name"] for field in fields] == ["spaced", "c_42"]
        assert fields[0]["nonportable_extensions"][0]["data"]["id"] == " variables/Spaced "

    def test_rows_with_no_id_are_counted_in_the_model(self):
        model, report = _build(
            dimensions=[*DIMENSIONS, {"name": "No ID"}, "not a row"],
            metrics=[*METRICS, {"id": " ", "name": "Blank ID"}],
            segments=[*SEGMENTS, {"segment_name": "No ID"}],
        )
        assert model["nonportable_extensions"][0]["data"]["rows_without_id"] == {
            "dimensions": 2,
            "metrics": 1,
            "segments": 1,
        }
        assert len(report["components"]) == 7

    @pytest.mark.parametrize(
        "overrides",
        [
            {},
            {"derived_fields": None},
            {"calculated_metrics": None, "segments": None, "derived_fields": None},
            {
                "dimensions": [*DIMENSIONS, {"id": "variables/Revenue", "name": "Another Name"}],
                "metrics": [*METRICS, {"id": "variables/page", "name": "Same ID"}, dict(METRICS[0])],
                "calculated_metrics": [*CALCULATED, {"metric_id": "cm_empty", "metric_name": "Other"}],
                "segments": [*SEGMENTS, {"segment_id": "s_mobile"}, {"segment_id": "s_other"}],
                "derived_fields": [*DERIVED, {"component_id": "variables/gone"}, {"component_id": "metrics/visits"}],
            },
        ],
    )
    def test_every_input_component_is_in_the_report_exactly_once(self, overrides):
        """No component is dropped silently, and no ID is reported twice."""
        arguments = {
            "dimensions": DIMENSIONS,
            "metrics": METRICS,
            "calculated_metrics": CALCULATED,
            "segments": SEGMENTS,
            "derived_fields": DERIVED,
            **overrides,
        }
        derived_ids = {record["component_id"] for record in arguments["derived_fields"] or []}
        expected = set()
        for kind, key in (("dimension", "dimensions"), ("metric", "metrics")):
            for row in arguments[key]:
                expected.add(("derived_field" if row["id"] in derived_ids else kind, row["id"]))
        expected |= {("derived_field", adobe_id) for adobe_id in derived_ids}
        expected |= {("calculated_metric", record["metric_id"]) for record in arguments["calculated_metrics"] or []}
        expected |= {("segment", record["segment_id"]) for record in arguments["segments"] or []}

        model, report = _build(**overrides)
        reported = [(row["kind"], row["component_id"]) for row in report["components"]]
        assert len(reported) == len(set(reported))
        assert set(reported) == expected
        assert "DROPPED_SILENT" not in {row["outcome"] for row in report["components"]}

        # A row says SURVIVED_VENDOR_ONLY only for a component that is in the model.
        dataset = model["datasets"][0]
        in_model = {
            item["nonportable_extensions"][0]["data"]["id"]
            for item in [*dataset["fields"], *dataset["metrics"], *model.get("metrics", [])]
        }
        in_model |= {segment["id"] for segment in model["nonportable_extensions"][0]["data"].get("segments", [])}
        for row in report["components"]:
            assert (row["component_id"] in in_model) == (row["outcome"] == "SURVIVED_VENDOR_ONLY"), row

    def test_report_does_not_depend_on_row_order(self):
        overrides = {
            "dimensions": [*DIMENSIONS, {"id": "variables/Revenue", "name": "Another Name"}],
            "metrics": [*METRICS, {"id": "variables/page", "name": "Same ID"}],
        }
        reverse = {key: list(reversed(value)) for key, value in overrides.items()}
        assert _build(**overrides) == _build(**reverse)


# ---------------------------------------------------------------------------
# Validation against the pinned Ossie schema and the Ossie SDK
# ---------------------------------------------------------------------------


class TestOssieValidation:
    def test_pinned_schema_matches_the_pinned_version(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        assert schema["properties"]["version"]["const"] == OSSIE_SPEC_VERSION

    @pytest.mark.parametrize("with_inventories", [True, False])
    def test_model_passes_the_pinned_schema(self, with_inventories):
        jsonschema = pytest.importorskip("jsonschema")
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        overrides = {} if with_inventories else {"calculated_metrics": None, "segments": None, "derived_fields": None}
        model, _ = _build(**overrides)
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)
        assert list(validator.iter_errors(json.loads(serialize_ossie_json(model)))) == []

    def test_model_loads_in_the_ossie_sdk(self):
        ossie = pytest.importorskip("ossie")
        model, _ = _build()
        loaded = ossie.OssieSemanticModel.from_ossie_json(serialize_ossie_json(model))
        assert loaded.name == "dv_abc123"
        assert len(loaded.datasets[0].fields) == 2
        assert len(loaded.datasets[0].metrics) == 2
        assert len(loaded.metrics) == 2

    def test_model_file_reads_as_yaml(self):
        yaml = pytest.importorskip("yaml")
        model, _ = _build()
        assert yaml.safe_load(serialize_ossie_json(model)) == model


# ---------------------------------------------------------------------------
# Serialization and files
# ---------------------------------------------------------------------------


def _inventories():
    calculated = CalculatedMetricsInventory(
        data_view_id="dv_abc123",
        data_view_name="Web Sales",
        metrics=[
            CalculatedMetricSummary(
                metric_id="cm_rev_per_visit",
                metric_name="Revenue per Visit",
                description="Revenue divided by visits",
                owner="Ana",
                complexity_score=1.0,
                functions_used=["Divide"],
                functions_used_internal=["divide"],
                nesting_depth=1,
                operator_count=1,
                metric_references=["metrics/revenue", "metrics/visits"],
                segment_references=[],
                conditional_count=0,
                formula_summary="Revenue / Visits",
                polarity="positive",
                metric_type="currency",
                precision=2,
                definition_json='{"func":"calc-metric"}',
            )
        ],
    )
    segments = SegmentsInventory(
        data_view_id="dv_abc123",
        data_view_name="Web Sales",
        segments=[
            SegmentSummary(
                segment_id="s_mobile",
                segment_name="Mobile Visits",
                description="Visits on a phone",
                owner="Ana",
                complexity_score=1.0,
                functions_used=[],
                functions_used_internal=[],
                predicate_count=1,
                logic_operator_count=0,
                nesting_depth=1,
                container_count=1,
                dimension_references=[],
                metric_references=[],
                other_segment_references=[],
                definition_summary="Mobile",
                container_type="visit",
                definition_json='{"func":"segment"}',
            )
        ],
    )
    return {"calculated": calculated, "segments": segments, "derived": None}


def _write(tmp_path, **overrides):
    arguments = {
        "data_view_id": "dv_abc123",
        "data_view": DATA_VIEW,
        "metrics": pd.DataFrame(METRICS),
        "dimensions": pd.DataFrame(DIMENSIONS),
        "base_filename": "Web_Sales_SDR",
        "output_dir": str(tmp_path),
        "logger": logging.getLogger("test_ossie"),
        "inventory_objects": _inventories(),
        "inventory_statuses": {"calculated": "completed", "segments": "completed", "derived": "failed"},
    }
    arguments.update(overrides)
    return write_ossie_output(**arguments)


class TestWriter:
    def test_serialization_rules(self):
        text = serialize_ossie_json({"b": "é", "a": {"d": 1, "c": 2}})
        assert text == '{\n  "a": {\n    "c": 2,\n    "d": 1\n  },\n  "b": "é"\n}\n'

    def test_nan_is_rejected_by_the_serializer(self):
        with pytest.raises(ValueError):
            serialize_ossie_json({"a": float("nan")})

    def test_writes_two_files_with_the_same_base_name(self, tmp_path):
        paths = _write(tmp_path)
        assert [Path(path).name for path in paths] == [
            "Web_Sales_SDR.ossie.json",
            "Web_Sales_SDR.ossie.portability.json",
        ]
        assert sorted(path.name for path in tmp_path.iterdir()) == sorted(Path(path).name for path in paths)
        model = json.loads(Path(paths[0]).read_text(encoding="utf-8"))
        report = json.loads(Path(paths[1]).read_text(encoding="utf-8"))
        assert model["metrics"][0]["name"] == "cm_rev_per_visit"
        assert model["nonportable_extensions"][0]["data"]["segments"][0]["id"] == "s_mobile"
        # sdr-grader checks the exact type, so 1.0, "1" and true are all wrong.
        assert type(report["protocol_version"]) is int
        assert report["protocol_version"] == 1
        assert '"protocol_version": 1\n' in Path(paths[1]).read_text(encoding="utf-8")
        for key in ("converter_name", "converter_version", "ossie_spec_version", "instance_id"):
            assert isinstance(report[key], str)
            assert 0 < len(report[key]) <= 200
            assert report[key].isprintable()
        assert report["converter_name"] == "cja-auto-sdr"
        assert report["converter_version"] == __version__
        assert report["instance_id"] == "dv_abc123"
        assert [row["kind"] for row in report["components"]] == [
            "dimension",
            "dimension",
            "metric",
            "metric",
            "calculated_metric",
            "segment",
        ]
        assert model["nonportable_extensions"][0]["data"]["not_included"] == {"derived_fields": "unavailable"}

    def test_files_are_utf8_with_a_trailing_newline_and_sorted_keys(self, tmp_path):
        paths = _write(tmp_path, data_view={**DATA_VIEW, "name": "Ventes été"})
        raw = Path(paths[0]).read_bytes()
        assert raw.endswith(b"}\n")
        assert "Ventes été".encode() in raw
        assert b"NaN" not in raw
        assert b"Infinity" not in raw
        model = json.loads(raw)
        assert list(model) == sorted(model)

    def test_line_ends_are_the_same_on_every_platform(self, tmp_path):
        with patch(
            "cja_auto_sdr.output.ossie.writer.write_text_atomic_compatible", wraps=write_text_atomic_compatible
        ) as write:
            paths = _write(tmp_path)
        assert [call.kwargs for call in write.call_args_list] == [{"newline": "\n"}, {"newline": "\n"}]
        for path in paths:
            assert b"\r" not in Path(path).read_bytes()

    @pytest.mark.parametrize("exists", [False, True])
    def test_text_writer_passes_newline_to_open(self, tmp_path, exists):
        """A new file is staged and an existing file is written in place; both honor ``newline``."""
        target = tmp_path / "file.txt"
        if exists:
            target.write_text("old", encoding="utf-8")
        write_text_atomic_compatible(target, "a\nb\n", newline="\r\n")
        assert target.read_bytes() == b"a\r\nb\r\n"
        write_text_atomic_compatible(target, "a\nb\n", newline="\n")
        assert target.read_bytes() == b"a\nb\n"

    def test_same_input_gives_the_same_bytes_in_any_row_order(self, tmp_path):
        first = _write(tmp_path / "a")
        second = _write(
            tmp_path / "b",
            metrics=pd.DataFrame(list(reversed(METRICS))),
            dimensions=pd.DataFrame(list(reversed(DIMENSIONS))),
        )
        for one, two in zip(first, second, strict=True):
            assert Path(one).read_bytes() == Path(two).read_bytes()

    def test_missing_frames_and_inventories(self, tmp_path):
        paths = _write(
            tmp_path, metrics=None, dimensions=pd.DataFrame(), inventory_objects=None, inventory_statuses=None
        )
        model = json.loads(Path(paths[0]).read_text(encoding="utf-8"))
        report = json.loads(Path(paths[1]).read_text(encoding="utf-8"))
        assert report["components"] == []
        assert model["nonportable_extensions"][0]["data"]["not_included"] == {
            "metrics": "excluded",
            "calculated_metrics": "not_requested",
            "segments": "not_requested",
            "derived_fields": "not_requested",
        }

    def test_left_out_components_are_logged(self, tmp_path):
        logger = Mock()
        dimensions = pd.DataFrame([*DIMENSIONS, {"id": "variables/page", "name": "Other"}, {"id": None, "name": "X"}])
        _write(tmp_path, dimensions=dimensions, logger=logger)
        messages = [call.args[0] for call in logger.warning.call_args_list]
        assert any("left out %d component(s)" in message for message in messages)
        assert any("rows with no ID" in message for message in messages)

    def test_derived_inventory_is_read(self, tmp_path):
        derived = DerivedFieldInventory(
            data_view_id="dv_abc123",
            data_view_name="Web Sales",
            fields=[
                DerivedFieldSummary(
                    component_id="variables/page",
                    component_name="Page",
                    component_type="Dimension",
                    complexity_score=1.0,
                    functions_used=["Lowercase"],
                    functions_used_internal=["lowercase"],
                    branch_count=0,
                    nesting_depth=0,
                    operator_count=0,
                    schema_field_count=1,
                    schema_fields=["web.url"],
                    lookup_references=[],
                    component_references=[],
                    rule_names=[],
                    rule_descriptions=[],
                    logic_summary="Lowercase of URL",
                    inferred_output_type="string",
                    definition_json='[{"func":"lowercase"}]',
                )
            ],
        )
        paths = _write(tmp_path, inventory_objects={"derived": derived})
        model = json.loads(Path(paths[0]).read_text(encoding="utf-8"))
        page = next(field for field in model["datasets"][0]["fields"] if field["name"] == "page")
        assert page["nonportable_extensions"][0]["data"]["derived_field"]["schema_fields"] == ["web.url"]

    def test_serialization_error_leaves_no_file(self, tmp_path):
        logger = Mock()
        with (
            patch("cja_auto_sdr.output.ossie.writer.serialize_ossie_json", side_effect=ValueError("bad value")),
            pytest.raises(ValueError),
        ):
            _write(tmp_path, logger=logger)
        assert list(tmp_path.iterdir()) == []
        assert "Ossie serialization error" in logger.error.call_args_list[0].args[0]

    @pytest.mark.parametrize(
        ("error", "message"),
        [
            (PermissionError("denied"), "Permission denied creating Ossie output"),
            (OSError("disk full"), "OS error creating Ossie output"),
        ],
    )
    def test_write_errors_are_logged_and_raised(self, tmp_path, error, message):
        logger = Mock()
        with (
            patch("cja_auto_sdr.output.ossie.writer.write_text_atomic_compatible", side_effect=error),
            pytest.raises(type(error)),
        ):
            _write(tmp_path, logger=logger)
        assert message in logger.error.call_args_list[0].args[0]


# ---------------------------------------------------------------------------
# CLI and the single data view run
# ---------------------------------------------------------------------------


class TestCli:
    def test_parser_accepts_ossie(self):
        from cja_auto_sdr.generator import parse_arguments

        with patch("sys.argv", ["cja_auto_sdr", "dv_1", "--format", "ossie"]):
            assert parse_arguments().format == "ossie"

    def test_ossie_is_in_no_alias(self):
        from cja_auto_sdr.core.constants import should_generate_format
        from cja_auto_sdr.generator import _resolve_requested_output_formats

        for alias in ("all", *FORMAT_ALIASES):
            assert "ossie" not in _resolve_requested_output_formats(alias)
            assert should_generate_format(alias, "ossie") is False
        assert _resolve_requested_output_formats("ossie") == frozenset({"ossie"})

    def test_registry_has_ossie(self):
        from cja_auto_sdr.output.registry import get_writer

        assert get_writer("ossie") is write_ossie_output

    def test_other_modes_reject_ossie(self, capsys):
        from cja_auto_sdr.generator import RunMode, _validate_semantic_flag_relationships

        args = argparse.Namespace(format="ossie", skip_validation=False, workers=1, watch_data_views=None)
        with pytest.raises(SystemExit) as exc_info:
            _validate_semantic_flag_relationships(args, inferred_mode=RunMode.ORG_REPORT)
        assert exc_info.value.code == 1
        assert "--format ossie is only supported in SDR generation mode" in capsys.readouterr().err

    def test_sdr_mode_accepts_ossie(self):
        from cja_auto_sdr.generator import RunMode, _validate_semantic_flag_relationships

        args = argparse.Namespace(format="ossie", skip_validation=False, workers=1, watch_data_views=None)
        assert _validate_semantic_flag_relationships(args, inferred_mode=RunMode.SDR) is None


def _run(tmp_path, **kwargs):
    from cja_auto_sdr.generator import process_single_dataview

    config = tmp_path / "config.json"
    config.write_text(json.dumps({"org_id": "o@AdobeOrg", "client_id": "c", "secret": "s", "scopes": "openid"}))
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    with (
        patch("cja_auto_sdr.generator.setup_logging") as mock_setup_logging,
        patch("cja_auto_sdr.generator.initialize_cja") as mock_init,
        patch("cja_auto_sdr.generator.ParallelAPIFetcher") as mock_fetcher_class,
        patch("cja_auto_sdr.generator.DataQualityChecker") as mock_dq_class,
    ):
        logger = Mock()
        logger.handlers = []
        mock_setup_logging.return_value = logger
        mock_init.return_value = Mock()
        fetcher = Mock()
        fetcher.fetch_all_data.return_value = (pd.DataFrame(METRICS), pd.DataFrame(DIMENSIONS), dict(DATA_VIEW))
        fetcher.get_fetch_statuses.return_value = {
            "metrics": EndpointFetchStatus(endpoint="metrics", status="success"),
            "dimensions": EndpointFetchStatus(endpoint="dimensions", status="success"),
        }
        fetcher.get_tuner_statistics.return_value = None
        mock_fetcher_class.return_value = fetcher
        dq = Mock()
        dq.issues = []
        dq.get_issues_dataframe.return_value = pd.DataFrame(
            [], columns=["Severity", "Category", "Type", "Item Name", "Issue", "Details"]
        )
        mock_dq_class.return_value = dq
        result = process_single_dataview(
            data_view_id="dv_abc123", config_file=str(config), output_dir=str(output_dir), **kwargs
        )
    return result, output_dir


class TestSingleDataViewRun:
    def test_ossie_run_writes_only_the_two_files(self, tmp_path):
        result, output_dir = _run(tmp_path, output_format="ossie")
        assert result.success is True
        names = sorted(path.name for path in output_dir.iterdir())
        assert len(names) == 2
        assert names[0].endswith(".ossie.json")
        assert names[1].endswith(".ossie.portability.json")
        assert names[0][: -len(".ossie.json")] == names[1][: -len(".ossie.portability.json")]
        model = json.loads((output_dir / names[0]).read_text(encoding="utf-8"))
        assert model["datasets"][0]["source"] == "adobe-cja://dv_abc123"
        page = next(field for field in model["datasets"][0]["fields"] if field["name"] == "page")
        # The native value, not the display string of the other formats.
        assert page["nonportable_extensions"][0]["data"]["persistenceSetting"] == {"enabled": False}
        report = json.loads((output_dir / names[1]).read_text(encoding="utf-8"))
        assert report["platform"] == "cja"
        assert report["instance_id"] == "dv_abc123"
        assert [(row["kind"], row["outcome"]) for row in report["components"]] == [
            ("dimension", "SURVIVED_VENDOR_ONLY"),
            ("dimension", "SURVIVED_VENDOR_ONLY"),
            ("metric", "SURVIVED_VENDOR_ONLY"),
            ("metric", "SURVIVED_VENDOR_ONLY"),
        ]
        assert len(model["nonportable_extensions"][0]["data"]["not_included"]) == 3

    def test_output_file_does_not_apply(self, tmp_path, capsys):
        target = tmp_path / "elsewhere" / "model.json"
        result, output_dir = _run(tmp_path, output_format="ossie", output_file=str(target))
        assert result.success is True
        assert not target.exists()
        assert len(list(output_dir.iterdir())) == 2
        assert "--output is not supported with --format ossie" in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("option", "excluded", "kept"),
        [("metrics_only", "dimensions", "metric"), ("dimensions_only", "metrics", "dimension")],
    )
    def test_metrics_only_and_dimensions_only_are_honored(self, tmp_path, option, excluded, kept):
        result, output_dir = _run(tmp_path, output_format="ossie", **{option: True})
        assert result.success is True
        model = json.loads(next(output_dir.glob("*.ossie.json")).read_text(encoding="utf-8"))
        report = json.loads(next(output_dir.glob("*.ossie.portability.json")).read_text(encoding="utf-8"))
        assert [row["kind"] for row in report["components"]] == [kept, kept]
        assert model["nonportable_extensions"][0]["data"]["not_included"][excluded] == "excluded"

    @pytest.mark.parametrize("alias", ["all", "data", "ci"])
    def test_aliases_do_not_write_ossie_files(self, tmp_path, alias):
        result, output_dir = _run(tmp_path, output_format=alias)
        assert result.success is True
        assert not list(output_dir.rglob("*.ossie*"))

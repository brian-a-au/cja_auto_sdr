"""The tables of docs/INVENTORY_OVERVIEW.md have the weights and the summary texts of the code."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from cja_auto_sdr.inventory import calculated_metrics, derived_fields, segments

PAGE = (Path(__file__).resolve().parents[1] / "docs" / "INVENTORY_OVERVIEW.md").read_text(encoding="utf-8")

FACTORS = {
    "Calculated metrics": {
        "Arithmetic operators": "operators",
        "Different metrics": "metric_refs",
        "Nesting depth": "nesting",
        "Different functions": "functions",
        "Different segments": "segments",
        "Conditions": "conditionals",
    },
    "Segments": {
        "Predicates": "predicates",
        "Logic operators": "logic_operators",
        "Nesting depth": "nesting",
        "Different dimensions": "dimension_refs",
        "Different metrics": "metric_refs",
        "Regex patterns": "regex",
    },
    "Derived fields": {
        "Operators": "operators",
        "Case When branches": "branches",
        "Nesting depth": "nesting",
        "Different functions": "functions",
        "Schema fields": "schema_fields",
        "Regex patterns": "regex",
    },
}
MODULES = {"Calculated metrics": calculated_metrics, "Segments": segments, "Derived fields": derived_fields}


@pytest.mark.parametrize("inventory", MODULES)
def test_the_table_of_weights_has_the_constants_of_the_code(inventory):
    rows = re.findall(rf"^\| {inventory} \| ([^|]+) \| (\d+)% \| (\d+) \|$", PAGE, re.MULTILINE)
    shown = {FACTORS[inventory][name]: (int(weight), int(maximum)) for name, weight, maximum in rows}
    module = MODULES[inventory]
    assert shown == {
        key: (round(weight * 100), module.COMPLEXITY_MAX_VALUES[key])
        for key, weight in module.COMPLEXITY_WEIGHTS.items()
    }


# ---------------------------------------------------------------------------
# Example summaries, in the order of the page
# ---------------------------------------------------------------------------


def _metric(short: str) -> dict[str, Any]:
    return {"func": "metric", "name": f"metrics/{short}"}


def _two(func: str, left: object, right: object) -> dict[str, Any]:
    return {"func": func, "col1": left, "col2": right}


def _attribute(short: str) -> dict[str, Any]:
    return {"func": "attr", "name": f"dimensions/{short}"}


def _equals(short: str, value: str) -> dict[str, Any]:
    return {"func": "streq", "val": _attribute(short), "str": value}


def _exists(short: str) -> dict[str, Any]:
    return {"func": "exists", "val": _attribute(short)}


def _raw(field_id: str, label: str) -> dict[str, Any]:
    return {"func": "raw-field", "id": field_id, "label": label}


REVENUE, ORDERS, VISITS = _metric("revenue"), _metric("orders"), _metric("visits")

FORMULAS = [
    _two("divide", REVENUE, ORDERS),
    _two("multiply", _two("divide", REVENUE, ORDERS), 100),
    _two("divide", _two("subtract", REVENUE, _metric("cost")), ORDERS),
    _two(
        "divide",
        REVENUE,
        {"func": "calc-metric", "formula": VISITS, "filters": [{"func": "segment-ref", "id": "s_1"}]},
    ),
    {"func": "col-sum", "col": REVENUE},
    {"func": "percentile", "col": _metric("load_time"), "percentile": 90},
    {"func": "cumulative", "col": ORDERS},
    {"func": "count-distinct-metric", "field": _attribute("page")},
    {"func": "count-rows"},
    {"func": "median", "col": _metric("session_duration")},
    {"func": "if", "condition": _two("gt", VISITS, 0), "then": _two("divide", REVENUE, VISITS), "else": 0},
]

CONDITIONS = [
    ("hits", {"func": "contains", "val": _attribute("page"), "str": "checkout"}),
    (
        "visits",
        {
            "func": "and",
            "preds": [
                _equals("channel", "paid"),
                {"func": "gt", "val": {"func": "event", "name": "metrics/pageviews"}, "num": 5},
            ],
        },
    ),
    ("hits", {"func": "streq-in", "val": _attribute("country"), "list": ["US", "CA"]}),
    ("hits", {"func": "and", "preds": [_exists(name) for name in ("page", "channel", "country", "city")]}),
    ("hits", {"func": "without", "pred": _equals("ip", "10.0.0.1")}),
    ("visitors", {"func": "sequence", "stream": [{"func": "container"}] * 3}),
]

FIELDS = [
    [
        _raw("marketing.channel", "channel"),
        {
            "func": "match",
            "field": "channel",
            "branches": [
                {"pred": {"func": "streq", "val": "email"}, "map-to": "Email"},
                {"pred": {"func": "streq", "val": "paid"}, "map-to": "Paid"},
            ],
            "default": "Other",
        },
    ],
    [
        {
            "func": "classify",
            "mapping": {"key-field": "sku", "value-field": "categoryName", "dataset": "product_catalog"},
        }
    ],
    [
        _raw("unitPrice", "unitPrice"),
        _raw("quantity", "quantity"),
        {"func": "multiply", "fields": ["unitPrice", "quantity"]},
    ],
    [{"func": "url-parse", "component": {"func": "query", "param": "campaign"}, "args": [{"id": "referrer"}]}],
    [{"func": "split", "delimiter": "/", "index": 2, "args": [{"id": "page"}]}, {"func": "lowercase"}],
    [{"func": "find-replace", "find": "www.", "replace": "", "args": [{"id": "page"}]}],
    [
        _raw("web.pageCategory", "1"),
        {
            "func": "shift-field-values",
            "bead-field": "1",
            "shift-offset": 2,
            "strand-container": {"context": "session"},
        },
    ],
    [
        _raw("commerce.orderId", "1"),
        {"func": "deduplicate", "field": "1", "scope": "session", "selection-criteria": "last"},
    ],
    [_raw("mk.campaign", "1"), _raw("mk.channel", "2"), {"func": "merge", "fields": ["1", "2"]}],
    [{"func": "concatenate", "delimiter": " | ", "args": [_raw("web.a", "1"), _raw("web.b", "2")]}],
    [_raw("web.page", "1"), {"func": "regex-replace", "field": "1", "regex": "[0-9]+", "output-format": "N"}],
    [{"func": "datetime-bucket", "bucket": "week", "args": [_raw("web.timestamp", "1")]}],
    [{"func": "typecast", "type": "integer", "args": [_raw("web.price", "1")]}],
    [
        {
            "func": "depth",
            "bead-container": {"context": "event"},
            "strand-container": {"context": "session"},
            "pred": {"func": "true"},
        }
    ],
]


def _formula_summary(formula: dict[str, Any]) -> str:
    row = {"id": "cm_1", "name": "Metric", "definition": {"func": "calc-metric", "formula": formula}}
    return calculated_metrics.CalculatedMetricsInventoryBuilder()._process_metric(row).formula_summary


def _definition_summary(condition: tuple[str, dict[str, Any]]) -> str:
    context, predicate = condition
    container = {"func": "container", "context": context, "pred": predicate}
    row = {"id": "s_1", "name": "Segment", "definition": {"func": "segment", "container": container}}
    return segments.SegmentsInventoryBuilder()._process_segment(row).definition_summary


def _logic_summary(functions: list[dict[str, Any]]) -> str:
    row = {"id": "d_1", "name": "Field", "sourceFieldType": "derived", "fieldDefinition": functions}
    return derived_fields.DerivedFieldInventoryBuilder()._process_row(row, "Dimension").logic_summary


@pytest.mark.parametrize(
    ("inventory", "summary_of", "definitions"),
    [
        ("Calculated metrics", _formula_summary, FORMULAS),
        ("Segments", _definition_summary, CONDITIONS),
        ("Derived fields", _logic_summary, FIELDS),
    ],
    ids=["calculated metrics", "segments", "derived fields"],
)
def test_the_example_summaries_are_the_texts_of_the_builder(inventory, summary_of, definitions):
    table = re.search(rf"^{inventory}:\n\n((?:\|.*\n)+)", PAGE, re.MULTILINE)[1]
    shown = [
        line.split(" | ", 1)[1].removesuffix(" |").strip("`").replace("\\|", "|") for line in table.splitlines()[2:]
    ]
    assert shown == [summary_of(definition) for definition in definitions]


def test_the_score_of_the_simple_ratio_is_the_one_in_the_text():
    row = {"id": "cm_1", "name": "Metric", "definition": {"func": "calc-metric", "formula": FORMULAS[0]}}
    score = calculated_metrics.CalculatedMetricsInventoryBuilder()._process_metric(row).complexity_score
    assert f"`revenue / orders` has a score of {score}." in PAGE

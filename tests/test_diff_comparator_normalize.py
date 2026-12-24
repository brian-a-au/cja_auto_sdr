"""Tests for DataViewComparator._normalize_value method

Validates that _normalize_value correctly normalizes various input types
for consistent diff comparison.
"""

import ast
import inspect
import json
import logging

import numpy as np
import pandas as pd
import pytest

from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.inventory import calculated_metrics, segments
from cja_auto_sdr.inventory.calculated_metrics import CalculatedMetricsInventoryBuilder
from cja_auto_sdr.inventory.segments import SegmentsInventoryBuilder

QUIET = logging.getLogger("test_diff_comparator_normalize.quiet")
QUIET.disabled = True


class TestDerivedDefinitions:
    @pytest.mark.parametrize(
        ("before", "after", "changed"),
        [
            ('[{"func":"match","value":"a"}]', [{"value": "a", "func": "match"}], False),
            ({"rules": [1, 2]}, {"rules": [2, 1]}, True),
            ({"value": True}, {"value": 1}, True),
            ({"value": None}, {"value": ""}, True),
            ({"value": {}}, {}, True),
            ({"value": []}, {}, True),
            ({"value": None}, {}, True),
            ({"value": " a "}, {"value": "a"}, True),
            ({"value": "true"}, {"value": True}, True),
            ("malformed {", " malformed { ", True),
            ("malformed {", "malformed {", False),
            (pd.NA, None, False),
            (np.nan, None, False),
            (None, "", True),
        ],
    )
    def test_definition_fidelity(self, before, after, changed):
        from cja_auto_sdr.diff.comparator import DataViewComparator
        from cja_auto_sdr.diff.models import DataViewSnapshot

        source = DataViewSnapshot(
            data_view_id="dv_1", data_view_name="Test", metrics=[{"id": "m1", "fieldDefinition": before}], dimensions=[]
        )
        target = DataViewSnapshot(
            data_view_id="dv_1", data_view_name="Test", metrics=[{"id": "m1", "fieldDefinition": after}], dimensions=[]
        )
        result = DataViewComparator(compare_fields=["fieldDefinition"]).compare(source, target)
        assert bool(result.summary.metrics_modified) is changed


class TestNormalizeValue:
    """Tests for _normalize_value method of DataViewComparator"""

    def test_normalize_value_stable_across_types(self):
        """Test that _normalize_value produces expected outputs for all supported types.

        Validates:
        - None → ""
        - NaN (float) → ""
        - NaN (numpy) → ""
        - Strings are stripped
        - Numbers pass through
        - Booleans pass through
        - Lists are normalized element-wise
        - Dicts are normalized recursively
        - Tuples pass through
        """
        from cja_auto_sdr.diff.comparator import DataViewComparator

        cmp = DataViewComparator()  # confirmed: all constructor args are optional

        # None and NaN values normalize to ""
        assert cmp._normalize_value(None) == ""
        assert cmp._normalize_value(float("nan")) == ""
        assert cmp._normalize_value(np.nan) == ""

        # Strings are stripped of leading/trailing whitespace
        assert cmp._normalize_value("  s  ") == "s"
        assert cmp._normalize_value("") == ""

        # Numbers pass through unchanged
        assert cmp._normalize_value(0) == 0
        assert cmp._normalize_value(1) == 1
        assert cmp._normalize_value(2.5) == 2.5

        # Booleans pass through unchanged (identity check)
        assert cmp._normalize_value(True) is True
        assert cmp._normalize_value(False) is False

        # Lists are normalized element-wise, order preserved by default
        assert cmp._normalize_value([1, 2]) == [1, 2]
        assert cmp._normalize_value(["  a  ", "  b  "]) == ["a", "b"]

        # Dicts are normalized recursively (keys sorted, empty values removed)
        assert cmp._normalize_value({"a": 1}) == {"a": 1}
        assert cmp._normalize_value({"a": "  s  "}) == {"a": "s"}

        # Tuples fall through to `return value` (pass through unchanged)
        assert cmp._normalize_value((1,)) == (1,)
        assert cmp._normalize_value(("a", "b")) == ("a", "b")


class TestInventoryDefinitions:
    @staticmethod
    def compare(source, target, kind="segment", ignores=()):
        from cja_auto_sdr.diff.comparator import DataViewComparator

        return DataViewComparator(ignore_fields=list(ignores))._find_inventory_changed_fields(
            {"id": "one", "definition_json": source}, {"id": "one", "definition_json": target}, kind
        )

    def test_json_types_order_and_whitespace(self):
        assert not self.compare('{"b": 2, "a": [true, 1]}', '{ "a": [true,1], "b":2}')
        for left, right in (("true", "1"), ("false", "0"), ("[1,2]", "[2,1]"), ('"a"', '"b"')):
            assert set(self.compare(left, right)) == {"definition_json"}

    def test_missing_empty_and_ignored_do_not_parse(self, caplog):
        for missing in (None, ""):
            assert not self.compare(missing, "invalid")
        assert "missing or empty definition_json" in caplog.text
        assert not self.compare("invalid", "also invalid", ignores=("definition_json",))

    def test_invalid_compared_pair_fails(self):
        import pytest

        with pytest.raises(ValueError, match="Invalid target segment definition_json"):
            self.compare("{}", "invalid")

    def test_only_shared_items_parse_definitions(self):
        from cja_auto_sdr.diff.comparator import DataViewComparator
        from cja_auto_sdr.diff.models import ChangeType

        diffs = DataViewComparator()._compare_inventory_items(
            [{"segment_id": "old", "definition_json": "invalid"}],
            [{"segment_id": "new", "definition_json": "invalid"}],
            "segment",
            id_field="segment_id",
        )
        assert {item.change_type for item in diffs} == {ChangeType.ADDED, ChangeType.REMOVED}

    def test_reference_masks_preserve_unrelated_fields_and_shape(self):
        import json
        from copy import deepcopy

        cases = [
            (
                "segment",
                "segment_references",
                {"pred": {"segment": {"id": "old", "name": "untouched"}, "val": 4}},
                ("pred", "segment", "id"),
            ),
            (
                "segment",
                "dimension_references",
                {"pred": {"dim": [None, {"name": "old", "id": None}], "val": 4}},
                ("pred", "dim", 1, "name"),
            ),
            ("segment", "metric_references", {"pred": {"metric": "old", "val": 4}}, ("pred", "metric")),
            (
                "calculated_metric",
                "metric_references",
                {"formula": {"func": " metric ", "name": {"metric": "old", "extra": 4}, "value": 4}},
                ("formula", "name", "metric"),
            ),
            (
                "calculated_metric",
                "segment_references",
                {"formula": {"func": "segment", "id": "old", "value": 4}},
                ("formula", "id"),
            ),
            (
                "calculated_metric",
                "segment_references",
                {
                    "formula": {
                        "func": "segment",
                        "segment_id": [None, {"segment_id": "old", "name": "untouched"}],
                        "value": 4,
                    }
                },
                ("formula", "segment_id", 1, "segment_id"),
            ),
        ]
        for kind, ignore, source, path in cases:
            target = deepcopy(source)
            parent = target
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = "new"
            before = deepcopy((source, target))
            assert not self.compare(json.dumps(source), json.dumps(target), kind, (ignore,))
            assert self.compare(json.dumps(source), json.dumps(target), kind)
            assert (source, target) == before
            node = target["pred" if kind == "segment" else "formula"]
            node["val" if kind == "segment" else "value"] = 5
            assert self.compare(json.dumps(source), json.dumps(target), kind, (ignore,))
            node["unknown"] = {"id": "different", "name": "different", "segment": "different"}
            assert self.compare(json.dumps(source), json.dumps(target), kind, (ignore,))

    def test_unknown_traversal_nodes_are_not_masked(self):
        assert self.compare(
            '{"unknown":{"segment":"old"}}', '{"unknown":{"segment":"new"}}', ignores=("segment_references",)
        )
        assert self.compare(
            '{"formula":{"func":"other","name":"old","id":"old"}}',
            '{"formula":{"func":"other","name":"new","id":"new"}}',
            "calculated_metric",
            ("metric_references", "segment_references"),
        )


REFERENCE_FIELDS = ("dimension_references", "metric_references", "segment_references")


def _builder_references(kind, definition):
    """Return the reference lists that the inventory builder reads from a definition."""
    item = {"id": "one", "name": "One", "definition": definition}
    if kind == "segment":
        built = SegmentsInventoryBuilder(QUIET)._process_segment(item).to_full_dict()
        built["segment_references"] = built["other_segment_references"]
    else:
        built = CalculatedMetricsInventoryBuilder(QUIET)._process_metric(item).to_full_dict()
    return {field: built[field] for field in REFERENCE_FIELDS}


def _definition_change_is_masked(kind, source, target, ignores=REFERENCE_FIELDS):
    items = [{"id": "one", "definition_json": json.dumps(definition)} for definition in (source, target)]
    comparator = DataViewComparator(ignore_fields=list(ignores), logger=QUIET)
    return "definition_json" not in comparator._find_inventory_changed_fields(*items, kind)


def _module_strings(module):
    """Every text in the source of a module, so also every key and function name that it knows."""
    tree = ast.parse(inspect.getsource(module))
    return sorted({n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)})


class TestReferenceMaskFollowsTheBuilders:
    """The mask and the inventory builders must read references at the same places.

    The expected result comes from the builder itself: when it reads the changed name as
    a reference, the mask must hide the change, and when it does not, the change stays.
    """

    SHAPES = {
        "segment": [
            ("dimension_references", lambda n: {"func": "streq", "val": {"func": "attr", "name": n}, "str": "a"}),
            ("metric_references", lambda n: {"func": "event-exists", "evt": {"func": "event", "name": n}}),
            (
                "metric_references",
                lambda n: {"func": "gt", "val": {"func": "total", "evt": {"func": "event", "name": n}}, "num": 1},
            ),
            (
                "dimension_references",
                lambda n: {"func": "gt", "val": {"func": "total-distinct", "field": {"func": "attr", "name": n}}},
            ),
            (
                "dimension_references",
                lambda n: {"func": "dimension-restriction", "attribute": {"func": "attr", "name": n}, "limit": "same"},
            ),
            (
                "metric_references",
                lambda n: {
                    "func": "sequence",
                    "stream": [
                        {
                            "func": "container",
                            "context": "hits",
                            "pred": {"func": "event-exists", "evt": {"func": "event", "name": n}},
                        }
                    ],
                },
            ),
        ],
        "calculated_metric": [
            ("metric_references", lambda n: {"func": "col-sum", "cols": [{"func": "metric", "name": n}]}),
            ("metric_references", lambda n: {"func": "waskr-lift", "success-metric": {"func": "metric", "name": n}}),
            (
                "metric_references",
                lambda n: {"func": "if", "cond": {"func": "gt", "col1": {"func": "metric", "name": n}, "col2": 0}},
            ),
            ("dimension_references", lambda n: {"func": "count-distinct-metric", "field": {"func": "attr", "name": n}}),
            (
                "segment_references",
                lambda n: {
                    "func": "calc-metric",
                    "formula": {"func": "metric", "name": "metrics/orders"},
                    "filters": [{"func": "segment-ref", "id": n}],
                },
            ),
            ("metric_references", lambda n: [None, {"func": "metric", "name": n}]),
            ("metric_references", lambda n: n),
        ],
    }

    @staticmethod
    def _wrap(kind, node):
        if kind == "segment":
            return {"func": "segment", "container": {"func": "container", "context": "hits", "pred": node}}
        return {"func": "calc-metric", "formula": node}

    @pytest.mark.parametrize(
        ("kind", "field", "shape"), [(kind, *case) for kind, cases in SHAPES.items() for case in cases]
    )
    def test_cja_shapes(self, kind, field, shape):
        source, target = (self._wrap(kind, shape(name)) for name in ("x/old", "x/new"))
        assert "old" in _builder_references(kind, source)[field]
        assert _builder_references(kind, source)[field] != _builder_references(kind, target)[field]
        assert _definition_change_is_masked(kind, source, target, (field,))
        others = [name for name in REFERENCE_FIELDS if name != field]
        assert not _definition_change_is_masked(kind, source, target, others)

    def test_filters_beside_the_formula(self):
        source, target = (
            {
                **self._wrap("calculated_metric", {"func": "metric", "name": "metrics/orders"}),
                "filters": [{"func": "segment-ref", "id": name}],
            }
            for name in ("old", "new")
        )
        assert _definition_change_is_masked("calculated_metric", source, target, ("segment_references",))
        assert not _definition_change_is_masked("calculated_metric", source, target, ("metric_references",))

    def test_other_edits_beside_a_masked_reference_stay(self):
        def segment(name, value):
            return self._wrap("segment", {"func": "streq", "val": {"func": "attr", "name": name}, "str": value})

        assert _definition_change_is_masked("segment", segment("x/old", "a"), segment("x/new", "a"))
        assert not _definition_change_is_masked("segment", segment("x/old", "a"), segment("x/new", "b"))

    @pytest.mark.parametrize("kind", ["segment", "calculated_metric"])
    def test_every_key_and_function_of_the_builder(self, kind):
        """Try each text of the builder module as a key and as a function name."""
        references = [
            lambda n: n,
            lambda n: {"func": "attr", "name": n},
            lambda n: {"func": "event", "name": n},
            lambda n: {"func": "metric", "name": n},
            lambda n: {"func": "segment", "id": n},
            lambda n: {"func": "segment-ref", "segment_id": n},
            lambda n: {"func": "other", "evt": {"func": "event", "name": n}},
            lambda n: {"func": "other", "val": {"func": "other", "field": {"func": "attr", "name": n}}},
        ]
        strings = _module_strings(segments if kind == "segment" else calculated_metrics)
        shapes = [
            (f"{key}{'[]' if as_list else ''}/{index}", key, as_list, reference)
            for key in strings
            if key not in ("func", "context")
            for as_list in (False, True)
            for index, reference in enumerate(references)
        ]
        read, wrong = 0, []
        for label, key, as_list, reference in shapes:
            nodes = [reference(name) for name in ("x/old", "x/new")]
            source, target = (self._wrap(kind, {"func": "other", key: [node] if as_list else node}) for node in nodes)
            is_reference = _builder_references(kind, source) != _builder_references(kind, target)
            read += is_reference
            if is_reference != _definition_change_is_masked(kind, source, target):
                wrong.append(label)
        for func in strings:
            for key in ("name", "id", "segment_id"):
                source, target = (self._wrap(kind, {"func": func, key: name}) for name in ("x/old", "x/new"))
                is_reference = _builder_references(kind, source) != _builder_references(kind, target)
                read += is_reference
                if is_reference != _definition_change_is_masked(kind, source, target):
                    wrong.append(f"{func}.{key}")
        assert wrong == []
        assert read > 20


class TestMaskSkipping:
    def test_mask_skipped_without_reference_ignores(self):
        from unittest.mock import patch

        from cja_auto_sdr.diff.comparator import DataViewComparator

        for ignores in ([], ["description"], ["name", "definition_summary"]):
            comparator = DataViewComparator(ignore_fields=ignores)
            with patch.object(DataViewComparator, "_mask_definition_references") as masker:
                comparator._find_inventory_changed_fields(
                    {"id": "one", "definition_json": '{"a": 1}'},
                    {"id": "one", "definition_json": '{"a": 2}'},
                    "segment",
                )
            masker.assert_not_called()

        comparator = DataViewComparator(ignore_fields=["segment_references"])
        with patch.object(DataViewComparator, "_mask_definition_references") as masker:
            comparator._find_inventory_changed_fields(
                {"id": "one", "definition_json": '{"a": 1}'},
                {"id": "one", "definition_json": '{"a": 2}'},
                "segment",
            )
        assert masker.call_count == 2

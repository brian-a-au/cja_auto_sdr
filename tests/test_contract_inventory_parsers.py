"""The three inventory parsers must survive any definition, and must not hide what they do not know.

Adobe adds functions and keys to its definitions without notice. A parser that knows a fixed
list of names dropped such parts, and the inventory then looked complete. Three rules:

* A function with an unknown name leaves its name in the inventory item, and the references
  inside it stay, under any key.
* A summary that shows a formula has the same value as the formula.
* A null, a missing key or a value of another JSON type never raises an error.
"""

from __future__ import annotations

import copy
import json
import logging
import random
import re
import traceback
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any, get_type_hints

import pandas as pd
import pytest

from cja_auto_sdr.core.api_types import ComponentPayload, OwnerPayload
from cja_auto_sdr.inventory.calculated_metrics import CalculatedMetricsInventoryBuilder
from cja_auto_sdr.inventory.derived_fields import FUNCTION_DISPLAY_NAMES, DerivedFieldInventoryBuilder
from cja_auto_sdr.inventory.segments import SegmentsInventoryBuilder

QUIET = logging.getLogger("contract_inventory_parsers")
QUIET.addHandler(logging.NullHandler())
QUIET.propagate = False
UNKNOWN = "zz-new-function"


class _Api:
    """Answers every list call of the builders with the same rows."""

    def __init__(self, rows: Any) -> None:
        self._rows = rows

    def __getattr__(self, _name: str) -> Callable[..., Any]:
        return lambda *_args, **_options: self._rows


def _build(kind: str, rows: Any) -> Any:
    if kind == "derived":
        return DerivedFieldInventoryBuilder(QUIET).build(pd.DataFrame(rows), pd.DataFrame(), "dv", "View")
    builder = CalculatedMetricsInventoryBuilder if kind == "calculated" else SegmentsInventoryBuilder
    return builder(QUIET).build(_Api(rows), "dv", "View")


def _items(inventory: Any) -> list[Any]:
    return next(value for value in vars(inventory).values() if isinstance(value, list))


def _calculated(formula: Any) -> Any:
    definition = {"func": "calc-metric", "formula": formula}
    return _items(_build("calculated", [{"id": "c1", "name": "Metric", "definition": definition}]))[0]


def _segment(condition: Any) -> Any:
    container = {"func": "container", "context": "hits", "pred": condition}
    definition = {"func": "segment", "container": container}
    return _items(_build("segment", [{"id": "s1", "name": "Segment", "definition": definition}]))[0]


def _derived(functions: Any) -> Any:
    row = {"id": "m1", "name": "Field", "sourceFieldType": "derived", "fieldDefinition": json.dumps(functions)}
    return _items(_build("derived", [row]))[0]


def _metric(name: str) -> dict[str, Any]:
    return {"func": "metric", "name": f"metrics/{name}"}


# ---------------------------------------------------------------------------
# Unknown functions
# ---------------------------------------------------------------------------

_ATTR = {"func": "attr", "name": "variables/inside"}
_EVENT = {"func": "event", "name": "metrics/inside"}
_FIELD = {"func": "raw-field", "id": "web.inside", "label": "a"}
_BESIDE = {"func": "streq", "val": {"func": "attr", "name": "variables/beside"}, "str": "x"}

# name -> (parse, a definition with a hole for the unknown function, what the function holds)
PLACES: dict[str, tuple[Callable[[Any], Any], Callable[[Any], Any], Any]] = {
    "calculated: whole formula": (_calculated, lambda node: node, _metric("inside")),
    "calculated: operand": (
        _calculated,
        lambda node: {"func": "divide", "col1": node, "col2": _metric("beside")},
        _metric("inside"),
    ),
    "segment: whole condition": (_segment, lambda node: node, _ATTR),
    "segment: in a group": (_segment, lambda node: {"func": "and", "preds": [node, _BESIDE]}, _ATTR),
    "segment: compared value": (_segment, lambda node: {"func": "gt", "val": node, "num": 1}, _EVENT),
    "derived: function": (_derived, lambda node: [node], _FIELD),
    "derived: condition": (
        _derived,
        lambda node: [{"func": "match", "field": "a", "branches": [{"pred": node, "map-to": "Y"}], "label": "b"}],
        _FIELD,
    ),
}


@pytest.mark.parametrize("wrap", [lambda child: child, lambda child: [child]], ids=["value", "list"])
@pytest.mark.parametrize("place", PLACES)
def test_an_unknown_function_stays_visible_and_keeps_its_references(place, wrap):
    """The keys of the unknown function are unknown too, so the test uses one that nobody knows."""
    parse, hole, content = PLACES[place]
    item = vars(parse(hole({"func": UNKNOWN, "zz-new-key": wrap(content)})))
    shown = {name: value for name, value in item.items() if name != "definition_json"}
    text = re.sub(r"[ _]", "-", json.dumps(shown, default=str).lower())
    assert UNKNOWN in text, (
        f"The parser drops the name of a function that it does not know, in the place '{place}'. A reader takes the "
        f"item for complete. Add the name to the used functions or to the summary.\n{shown}"
    )
    references = [
        name for name, value in shown.items() if isinstance(value, list) and any("inside" in str(v) for v in value)
    ]
    assert references, (
        f"The parser drops the references inside a function that it does not know, in the place '{place}'. "
        f"Walk the definition with child_nodes() of inventory/utils.py.\n{shown}"
    )


def test_a_summary_does_not_hide_a_condition():
    """A group that shows only some of its conditions says how many are missing."""
    group = {"func": "and", "preds": [_BESIDE, {"func": UNKNOWN, "zz-new-key": _ATTR}]}
    assert "+1 more" in _segment(group).definition_summary


# ---------------------------------------------------------------------------
# Random formulas
# ---------------------------------------------------------------------------

OPERATORS: dict[str, Callable[[float, float], float]] = {
    "add": lambda a, b: a + b,
    "subtract": lambda a, b: a - b,
    "multiply": lambda a, b: a * b,
    "divide": lambda a, b: a / b,
}
FUNCTIONS = ("abs", "sqrt", "col-sum", "col-max", "cumulative", "count-distinct", "median", UNKNOWN)


def _opaque(value: float) -> float:
    """Stands for any function of one value. It is not linear, so a formula that leaves it out differs."""
    return value * value * 0.37 + 11.3


def _tree(chance: random.Random, depth: int) -> tuple[Any, Callable[[dict[str, float]], float], set[str]]:
    """Return a formula, a function that computes it, and its metrics."""
    kind = chance.random()
    if depth == 0 or kind < 0.2:
        if chance.random() < 0.2:
            number = chance.randint(2, 99)
            return {"func": "number", "val": number}, lambda _values: float(number), set()
        name = f"mq{chance.randint(0, 9)}"
        return _metric(name), lambda values: values[name], {name}
    if kind < 0.8:
        func = chance.choice(sorted(OPERATORS))
        left, left_value, left_names = _tree(chance, depth - 1)
        right, right_value, right_names = _tree(chance, depth - 1)
        formula = {"func": func, "col1": left, "col2": right}
        operator = OPERATORS[func]
        return formula, lambda values: operator(left_value(values), right_value(values)), left_names | right_names
    inner, inner_value, names = _tree(chance, depth - 1)
    return {"func": chance.choice(FUNCTIONS), "col": inner}, lambda values: _opaque(inner_value(values)), names


def _formula_value(summary: str, values: dict[str, float]) -> float | None:
    """Compute a summary that is a formula. Return None when it is a sentence."""
    text = summary.removeprefix("= ").replace(" x ", " * ")
    text = re.sub(r"\b[A-Z][A-Za-z ]*(?=\()", "opaque", text)
    if re.search(r"[a-z]", re.sub(r"\bmq\d\b|\bopaque\b", "", text), re.IGNORECASE):
        return None
    return eval(text, {"__builtins__": {}}, {**values, "opaque": _opaque})  # noqa: S307 - only names from this test


def test_random_formulas_keep_all_metrics_and_their_meaning():
    """300 formulas from a fixed seed, so that each run is the same."""
    chance = random.Random(20261228)
    values = {f"mq{index}": 3.1 + index * 1.7 for index in range(10)}
    computed = 0
    for _ in range(300):
        formula, value, names = _tree(chance, chance.randint(1, 4))
        item = _calculated(formula)
        assert set(item.metric_references) == names, f"The references are wrong for {json.dumps(formula)}"
        try:
            expected = value(values)
        except ZeroDivisionError:
            continue
        shown = _formula_value(item.formula_summary, values)
        if shown is None:
            continue
        computed += 1
        assert shown == pytest.approx(expected), (
            f"The summary '{item.formula_summary}' is not the formula {json.dumps(formula)}. "
            "Add brackets, or use a sentence when a part cannot be shown."
        )
    assert computed > 100, f"Only {computed} summaries were formulas, so the test checks too little."


# ---------------------------------------------------------------------------
# Damaged definitions
# ---------------------------------------------------------------------------

MISSING = object()
WRONG_VALUES = (
    None,
    MISSING,
    0,
    1.5,
    float("inf"),
    True,
    "",
    "text",
    [],
    {},
    ["a"],
    [None],
    {"func": "x"},
    {"a": {"b": 1}},
)
"""What JSON can hold in place of the expected value. ``MISSING`` removes the key.

A number such as 1e999 is legal in JSON, and Python reads it as infinity.
"""

_COMMON = {
    "description": "Text",
    "owner": {"id": "1", "name": "Owner"},
    "tags": [{"name": "Tag"}],
    "approved": True,
    "created": "2024-01-01T00:00:00Z",
    "modified": "2024-01-01T00:00:00Z",
}
SEGMENT_ROW = {
    "id": "s1",
    "name": "Segment",
    **_COMMON,
    "definition": {
        "func": "segment",
        "container": {
            "func": "container",
            "context": "hits",
            "pred": {
                "func": "and",
                "preds": [
                    {"func": "streq", "val": {"func": "attr", "name": "variables/evar1"}, "str": "x"},
                    {"func": "streq-in", "val": {"func": "attr", "name": "variables/evar2"}, "list": ["a", "b"]},
                    {
                        "func": "sequence",
                        "stream": [{"func": "event-exists", "evt": {"func": "event", "name": "metrics/orders"}}],
                    },
                    {"func": "not", "pred": {"func": "gt", "val": {"func": "total", "evt": _EVENT}, "num": 3}},
                ],
            },
        },
    },
}
CALCULATED_ROW = {
    "id": "c1",
    "name": "Metric",
    **_COMMON,
    "polarity": "positive",
    "precision": 2,
    "type": "decimal",
    "definition": {
        "func": "calc-metric",
        "formula": {
            "func": "divide",
            "col1": _metric("orders"),
            "col2": {
                "func": "segment",
                "segment_id": "s1",
                "metric": {
                    "func": "if",
                    "cond": {"func": "gt", "col1": _metric("visits"), "col2": {"func": "number", "val": 3}},
                    "then": {"func": "number", "val": 1},
                    "else": {"func": "add", "operands": [_metric("a"), _metric("b")]},
                },
            },
        },
        "filters": [{"func": "segment-ref", "id": "s1"}],
    },
}
DERIVED_FUNCTIONS = [
    {"func": "url-parse", "field": "a", "component": {"func": "query", "param": "q"}, "label": "b"},
    {"func": "split", "field": "a", "delimiter": "|", "index": 1, "label": "b"},
    {
        "func": "match",
        "field": "a",
        "branches": [
            {"pred": {"func": "streq", "field": "a", "val": "x"}, "map-to": "Y"},
            {"pred": {"func": "or", "preds": [{"func": "contains", "val": "y"}, {"func": "isset"}]}, "map-to": "Z"},
            {"pred": {"func": "true"}, "map-to": {"type": "field", "value": "a"}},
        ],
        "#rule_name": "Rule",
        "label": "b",
    },
    {"func": "concatenate", "args": ["a", "a"], "delimiter": "-", "label": "b"},
    {"func": "regex-replace", "field": "a", "regex": "x", "replacement": "y", "label": "b"},
    {"func": "find-replace", "field": "a", "find": "x", "replace": "y", "label": "b"},
    {"func": "divide", "args": ["a", 2], "label": "b"},
    {"func": "classify", "mapping": {"key-field": "k", "value-field": "v"}, "field": "a", "label": "b"},
    {"func": "typecast", "field": "a", "type": "string", "label": "b"},
]
DERIVED_ROW = {
    "id": "m1",
    "name": "Field",
    "description": "Text",
    "sourceFieldType": "derived",
    "dataSetType": "event",
    "type": "string",
    "fieldDefinition": DERIVED_FUNCTIONS,
}


def _derived_definitions() -> list[list[dict[str, Any]]]:
    """A short definition for each function that the parser knows.

    The summary describes the last function only, so each function must be the last one in one definition.
    """
    examples = {node["func"]: node for node in DERIVED_FUNCTIONS}
    source = {"func": "raw-field", "id": "web.page", "label": "a"}
    general = {"field": "a", "args": [{"func": "raw-field", "id": "web.name"}, "a"], "label": "b"}
    return [[source, examples.get(name, {"func": name, **general})] for name in FUNCTION_DISPLAY_NAMES]


def _paths(node: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    if path:
        yield path
    for key in node if isinstance(node, dict) else range(len(node)) if isinstance(node, list) else ():
        yield from _paths(node[key], (*path, key))


def _damage(node: Any, path: tuple[Any, ...], value: Any) -> Any:
    damaged = copy.deepcopy(node)
    parent = damaged
    for key in path[:-1]:
        parent = parent[key]
    if value is MISSING:
        del parent[path[-1]]
    else:
        parent[path[-1]] = value
    return damaged


def _rows(kind: str, row: dict[str, Any], good: dict[str, Any]) -> Iterator[Any]:
    """The shapes in which the API client can give *row*: a list, or a table with another row."""
    if kind == "derived":
        definition = row.get("fieldDefinition")
        yield [row | {"fieldDefinition": json.dumps(definition)} if isinstance(definition, list) else row, good]
        return
    yield [row]
    yield pd.DataFrame([row, good])


@pytest.mark.parametrize("kind", ["segment", "calculated", "derived"])
def test_a_damaged_definition_does_not_stop_the_inventory(kind):
    """Every value of a full definition is replaced by null, by nothing and by other JSON types."""
    row = {"segment": SEGMENT_ROW, "calculated": CALCULATED_ROW, "derived": DERIVED_ROW}[kind]
    good = {**row, "id": "good"} | ({"fieldDefinition": json.dumps(DERIVED_FUNCTIONS)} if kind == "derived" else {})
    crashes: Counter[str] = Counter()
    examples: dict[str, str] = {}
    lost = []
    samples = [(row, path) for path in _paths(row)]
    if kind == "derived":
        shorts = [row | {"fieldDefinition": definition} for definition in _derived_definitions()]
        samples += [(short, path) for short in shorts for path in _paths(short) if path[:2] == ("fieldDefinition", 1)]
    for sample, path in samples:
        for value in WRONG_VALUES:
            case = f"{'.'.join(map(str, path))} = {'<no key>' if value is MISSING else json.dumps(value)}"
            for rows in _rows(kind, _damage(sample, path, value), good):
                try:
                    inventory = _build(kind, rows)
                    inventory.get_dataframe()
                    json.dumps(inventory.to_json(), allow_nan=False)
                except Exception as error:
                    frame = [f for f in traceback.extract_tb(error.__traceback__) if "cja_auto_sdr" in f.filename][-1]
                    where = f"{type(error).__name__} in {frame.name} (line {frame.lineno}): {error}"
                    crashes[where] += 1
                    examples.setdefault(where, case)
                    continue
                if len(rows) > 1 and "good" not in str([vars(item) for item in _items(inventory)]):
                    lost.append(case)
    assert not crashes, (
        "These values can arrive from the API and stop the whole inventory. Check the type of the value first, with "
        "the helpers in inventory/utils.py.\n"
        + "\n".join(f"{count} times {where}, for example {examples[where]}" for where, count in crashes.most_common(15))
    )
    assert not lost, f"One damaged item removes the good item beside it: {lost[:10]}"


# ---------------------------------------------------------------------------
# Spellings of one key
# ---------------------------------------------------------------------------

SPELLINGS = {
    "created": [key for key in get_type_hints(ComponentPayload) if key.startswith("creat")],
    "modified": [key for key in get_type_hints(ComponentPayload) if key.startswith("modif")],
    "owner_id": [key for key in get_type_hints(OwnerPayload) if key.lower().endswith(("id", "login"))],
}
"""A field of an inventory item -> the keys in which the API sends it, from core/api_types.py."""


@pytest.mark.parametrize(("field", "key"), [(field, key) for field, keys in SPELLINGS.items() for key in keys])
@pytest.mark.parametrize("kind", ["calculated", "segment"])
def test_an_inventory_reads_every_spelling_of_a_key(kind, field, key):
    """The endpoints of the API spell a date and an owner in different ways. A missed spelling leaves the cell empty."""
    condition = {"func": "container", "context": "hits", "pred": {"func": "exists", "val": "variables/a"}}
    definition = {"formula": _metric("a")} if kind == "calculated" else {"container": condition}
    row = {"id": "i1", "name": "Item", "definition": {"func": "x", **definition}, "owner": {"name": "Owner"}}
    value = "2026-01-02T10:00:00Z" if field != "owner_id" else "owner-1"
    (row["owner"] if field == "owner_id" else row)[key] = value
    item = _items(_build(kind, [row]))[0]
    assert getattr(item, field) == value, f"The {kind} inventory does not read {key!r}. Add it to the keys for {field}."

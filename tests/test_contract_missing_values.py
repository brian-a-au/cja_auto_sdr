"""A value that is missing means the same in each form, and a value that is there is never taken for missing.

The API sends null or leaves a key out. pandas turns that into NaN, NA or NaT, and a snapshot
file holds null or an empty text. The functions are found by their signature, so a new
helper is covered with no edit here.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import importlib
import inspect
import itertools
import json
import logging
import re
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
import pytest

from cja_auto_sdr import output as output_package  # noqa: F401 - loads the renderers in the normal order
from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.diff.models import ChangeType, DataViewSnapshot
from cja_auto_sdr.output.registry import WRITER_REGISTRY
from tests.contract_harness import Workspace
from tests.contract_notion import NOTION_ENV, FakeNotion
from tests.contract_oracles import read_document, read_text, text_problems
from tests.test_contract_parity import DIFF_RENDERERS, _render

QUIET = logging.getLogger("contract.missing")
QUIET.setLevel(logging.CRITICAL)

MISSING = {"NaN": float("nan"), "numpy NaN": np.float64("nan"), "NA": pd.NA, "NaT": pd.NaT}
"""What pandas makes of a null."""
CONTAINERS = {"list": ["a", "b"], "empty list": [], "dictionary": {"a": 1}}
DATES = {
    "Timestamp": pd.Timestamp("2026-03-02T10:00:00Z"),
    "datetime": dt.datetime(2026, 3, 2, 10, tzinfo=dt.UTC),
}

HELPER_MODULES = (
    "core.discovery_normalization",
    "core.discovery_payloads",
    "inventory.utils",
    "output.diff.common",
)


def _helpers(annotations: tuple[str, ...]) -> dict[str, Callable[[Any], Any]]:
    """The functions of the helper modules that need one argument, and whose first parameter has this type."""
    found = {}
    for name in HELPER_MODULES:
        module = importlib.import_module(f"cja_auto_sdr.{name}")
        for key, function in vars(module).items():
            own = inspect.isfunction(function) and function.__module__ == module.__name__
            if not own or key.startswith("_"):  # The caller of a private helper has already looked for a missing value.
                continue
            parameters = list(inspect.signature(function).parameters.values())
            required = [item for item in parameters if item.default is item.empty and item.kind is not item.VAR_KEYWORD]
            if parameters and required == parameters[:1] and str(parameters[0].annotation) in annotations:
                found[f"{name}.{key}"] = function
    return found


VALUE_HELPERS = {
    name: helper
    for name, helper in _helpers(("object",)).items()
    if "payload" not in next(iter(inspect.signature(helper).parameters))  # A whole answer is never NaN.
}
RECORD_HELPERS = _helpers(("Mapping[str, object]", "Mapping[str, Any]", "dict[str, Any]"))


def _plain(value: Any) -> str:
    return repr(value)


@pytest.mark.parametrize("name", VALUE_HELPERS)
def test_a_helper_reads_each_missing_value_like_none(name):
    helper = VALUE_HELPERS[name]
    expected = _plain(helper(None))
    wrong = {key: _plain(helper(value)) for key, value in MISSING.items() if _plain(helper(value)) != expected}
    assert not wrong, (
        f"{name}(None) gives {expected}, but {wrong}. Test for a missing value with is_missing_value() of "
        "core/discovery_normalization.py."
    )
    for value in CONTAINERS.values():
        helper(value)  # pd.isna() of a list is a list, and "if" on it raises.


@pytest.mark.parametrize("name", RECORD_HELPERS)
def test_a_helper_reads_each_missing_value_in_a_record_like_none(name):
    def record(value: Any, place: str) -> dict[str, Any]:
        row = {"id": "dv_1", "name": "One", "owner": {"name": "Owner", "id": "1"}, "description": "Text"}
        if place == "owner.name":
            return {**row, "owner": {**row["owner"], "name": value}}
        return dict.fromkeys(row, value) if place == "all" else {**row, place: value}

    helper = RECORD_HELPERS[name]
    wrong = [
        f"{key} in {place}"
        for place in ("id", "name", "owner", "owner.name", "description", "all")
        for key, value in MISSING.items()
        if (_shown(helper(record(value, place))) != _shown(helper(record(None, place))))
    ]
    assert not wrong, f"{name} reads these in another way than null: {wrong}. Use is_missing_value()."


def _shown(value: Any) -> str:
    """The result as text, in which every missing value looks the same."""
    if isinstance(value, dict):
        return str({key: _shown(item) for key, item in value.items()})
    if isinstance(value, (list, tuple, set)):
        return str([_shown(item) for item in value])
    if value is None or any(value is item for item in MISSING.values()):
        return "missing"
    return repr(value)


NOT_FOR_DATES = {"inventory.utils.normalize_func_name": "The name of a function is always a text."}
TEXT_HELPERS = [
    name
    for name, helper in VALUE_HELPERS.items()
    if isinstance(helper("a text"), str) and name not in NOT_FOR_DATES and helper("2026-03-02") == "2026-03-02"
]
"""The helpers that return a text as it is."""


@pytest.mark.parametrize("name", TEXT_HELPERS)
def test_a_text_helper_keeps_a_date(name):
    """A date of pandas is a value. A helper that returns "" for a type that it does not know loses it."""
    lost = [key for key, value in DATES.items() if "2026" not in VALUE_HELPERS[name](value)]
    assert not lost, f"{name} drops {lost}. Use coerce_scalar_text() of inventory/utils.py."


# ---------------------------------------------------------------------------
# Diffs
# ---------------------------------------------------------------------------

KEPT = ("id", "_json")
EVERY_FORM = {**MISSING, "None": None, "empty": "", "spaces": "  "}


def _stored(tmp_path) -> dict[str, Any]:
    return json.loads(Workspace.create(tmp_path).make_snapshot().read_text(encoding="utf-8"))


def _with(snapshot: dict[str, Any], value: Any) -> DataViewSnapshot:
    """A live snapshot in which each text is *value*. IDs and definitions stay, because a report needs them."""

    def replaced(row: dict[str, Any]) -> dict[str, Any]:
        return {key: value if isinstance(item, str) and not key.endswith(KEPT) else item for key, item in row.items()}

    lists = {key: [replaced(row) for row in rows] for key, rows in snapshot.items() if isinstance(rows, list)}
    texts = dict.fromkeys(("data_view_name", "owner", "description"), value)
    return dataclasses.replace(DataViewSnapshot.from_dict(snapshot), **lists, **texts)


def _compare(source: DataViewSnapshot, target: DataViewSnapshot) -> Any:
    options = {"use_extended_fields": True, "include_calc_metrics": True, "include_segments": True}
    return DataViewComparator(QUIET, **options).compare(source, target)


def test_a_diff_sees_no_change_between_two_forms_of_nothing(tmp_path):
    stored = _stored(tmp_path)
    versions = {name: _with(stored, value) for name, value in EVERY_FORM.items()}
    pairs = [("NaN", "NaN"), ("NA", "NA"), *itertools.combinations(versions, 2)]
    problems = []
    for one, other in pairs:
        try:
            result = _compare(versions[one], versions[other])
        except TypeError as error:
            problems.append(f"{one} and {other}: {error}")
            continue
        problems += [
            f"{one} and {other}: {key} {diff.changed_fields}"
            for key, diffs in vars(result).items()
            if key.endswith("_diffs")
            for diff in diffs or ()
            if diff.change_type is not ChangeType.UNCHANGED
        ]
        if result.metadata_diff.changed_fields:
            problems.append(f"{one} and {other}: {result.metadata_diff.changed_fields}")
    assert not problems, "Compare with _normalize_value() of the comparator.\n" + "\n".join(problems[:30])


@pytest.mark.parametrize("name", DIFF_RENDERERS)
def test_a_diff_shows_a_missing_value_as_empty(name, tmp_path):
    stored = _stored(tmp_path / "stored")
    problems = []
    forms = {**MISSING, "None": None}
    for number, (form, value, side) in enumerate((*item, side) for item in forms.items() for side in ("old", "new")):
        folder = tmp_path / str(number)
        folder.mkdir()
        sides = [_with(stored, value), _with(stored, "text")]
        result = _compare(*(sides if side == "old" else sides[::-1]))
        shown = _render(DIFF_RENDERERS[name], result, folder, use_color=False, limit=0, side_by_side=True)
        files = [read_document(path) for path in sorted(folder.rglob("*")) if path.is_file()]
        for document in files or [read_text(name, shown)]:
            problems += [f"{form} on the {side} side: {document.name} {problem}" for problem in text_problems(document)]
    assert not problems, "Show the value with _format_diff_value() of output/diff/common.py.\n" + "\n".join(
        problems[:10]
    )


# ---------------------------------------------------------------------------
# Tables without rows or columns
# ---------------------------------------------------------------------------

SHAPES = {
    "no columns": pd.DataFrame(),
    "no rows": pd.DataFrame(columns=["id", "name"]),
    "rows without columns": pd.DataFrame(index=[0, 1]),
    "missing values": pd.DataFrame({"id": ["a", None], "name": [pd.NA, float("nan")], "Score": [3, None]}),
}


@pytest.mark.parametrize(
    "format_name",
    sorted(name for name, writer in WRITER_REGISTRY.items() if "data_dict" in inspect.signature(writer).parameters),
)
def test_every_writer_accepts_every_shape_of_a_table(format_name, tmp_path, monkeypatch):
    """A section can be empty in more than one way. The writer still makes a valid document."""
    for key, value in NOTION_ENV.items():
        monkeypatch.setenv(key, value)
    data = {"Metadata": pd.DataFrame({"Property": ["Data View ID"], "Value": ["dv_1"]})}
    data |= {"Metrics": SHAPES["missing values"], "Dimensions": SHAPES["no rows"], "Segments": SHAPES["no columns"]}
    data |= {"Calculated Metrics": SHAPES["rows without columns"]}
    notion = FakeNotion()
    writer = WRITER_REGISTRY[format_name]
    known = inspect.signature(writer).parameters
    values = {"data_dict": data, "metadata_dict": {"Data View ID": "dv_1", "Data View Name": "One"}, "logger": QUIET}
    values |= {"base_filename": "report", "output_dir": str(tmp_path)}
    with notion.patcher():
        writer(**{key: value for key, value in values.items() if key in known})
    documents = [read_document(path) for path in sorted(tmp_path.rglob("*")) if path.is_file()]
    problems = [f"{item.name} {problem}" for item in documents for problem in [*item.problems, *text_problems(item)]]
    # A CSV file of a table without columns has nothing to name.
    problems = [
        problem for problem in problems if not re.search("(calculated_metrics|segments).csv has no header", problem)
    ]
    problems += [f"Notion refused: {text}" for text in notion.refused]
    assert len(documents) + len(notion.pages) > 0, f"The writer of {format_name} made nothing."
    assert not problems, "\n".join(problems)

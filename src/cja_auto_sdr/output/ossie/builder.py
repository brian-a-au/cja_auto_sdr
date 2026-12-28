"""Build an Apache Ossie semantic model and its portability report.

The functions here are pure: they take plain Python data (the data view
record, the metric and dimension rows, and the inventory records) and return
two dictionaries. Nothing is read from Adobe and nothing is written to disk.

The model is description only. A CJA component has no SQL table behind it
here, so no expression has ``sql``. Every expression is a
``nonportable_dialects`` entry in the ``ADOBE_CJA`` dialect, and every
Adobe-only property is under ``nonportable_extensions`` with the same token.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from cja_auto_sdr.core.json_io import dumps_json, parse_json
from cja_auto_sdr.output.ossie.naming import assign_names, slugify

__all__ = [
    "ADOBE_CJA",
    "CONVERTER_NAME",
    "OSSIE_SPEC_COMMIT",
    "OSSIE_SPEC_VERSION",
    "PORTABILITY_PROTOCOL_VERSION",
    "build_ossie_documents",
    "canonical_json",
]

# The Ossie specification is still changing, so one commit of apache/ossie is pinned.
OSSIE_SPEC_VERSION = "0.3.0.dev0"
OSSIE_SPEC_COMMIT = "d168c31c3295a4b8d01e6061d6ad8b7ea8a99fcc"

# One token is both the ``dialect`` and the ``vendor_name``.
ADOBE_CJA = "ADOBE_CJA"

# The portability report is the ``ossie_portability`` input of sdr-grader.
PORTABILITY_PROTOCOL_VERSION = 1
CONVERTER_NAME = "cja-auto-sdr"
PLATFORM = "cja"

# Outcomes come from the Apache Ossie portability vocabulary
# (apache/ossie ``compliance/portability/manifest.yaml``). A description-only
# model uses two of them: a component in the model keeps only its Adobe form,
# and a component left out is always reported with a reason.
OUTCOME_SURVIVED_VENDOR_ONLY = "SURVIVED_VENDOR_ONLY"
OUTCOME_DROPPED_DIAGNOSED = "DROPPED_DIAGNOSED"

REASON_ADOBE_EXPRESSION = "adobe_expression_only"
REASON_NO_CONSTRUCT = "no_ossie_construct"
REASON_NO_DEFINITION = "definition_unavailable"
REASON_REPEATED_ID = "repeated_id"
REASON_ID_USED_BY_DIMENSION = "id_used_by_dimension"
REASON_NO_COMPONENT_ROW = "component_row_unavailable"

# Report order of the kinds. Rows of one kind are in component ID order.
_KIND_ORDER = ("dimension", "metric", "calculated_metric", "segment", "derived_field")

_NAME_KEYS = ("id", "name", "title", "description")
_OPTIONAL_KINDS = ("dimensions", "metrics", "calculated_metrics", "segments", "derived_fields")
_DEFAULT_REASONS = {"dimensions": "excluded", "metrics": "excluded"}


def canonical_json(value: object) -> str:
    """Serialize a value as canonical JSON: sorted keys and no spaces."""
    return dumps_json(_strict(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, reject_non_finite=True)


def _canonical_definition(definition: object) -> str:
    """Return a stored definition as canonical JSON.

    The inventories keep a definition as a JSON string. A string that does not
    parse is kept as it is, so nothing is lost.
    """
    if isinstance(definition, str):
        text = definition.strip()
        if not text:
            return ""
        try:
            return canonical_json(parse_json(text))
        except ValueError:
            return text
    if definition is None:
        return ""
    return canonical_json(definition)


def _strict(value: object) -> object:
    """Make a value strict JSON: NaN and Infinity become ``None``."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(key): _strict(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strict(item) for item in value]
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def _strict_object(value: Mapping[str, object]) -> dict[str, object]:
    """Make the values of a mapping strict JSON."""
    return {key: _strict(item) for key, item in value.items()}


def _is_empty(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and not math.isfinite(value):
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (Mapping, list, tuple)):
        return len(value) == 0
    return False


def _text(value: object) -> str:
    """Return a trimmed string, or ``""`` for a missing value."""
    if _is_empty(value) or isinstance(value, (Mapping, list, tuple)):
        return ""
    return str(value).strip()


def _id(value: object) -> str:
    """Return an Adobe ID as text, exactly as given, or ``""`` when there is none.

    The ID is not trimmed and its case is not changed, because the portability
    report must name a component exactly as the snapshot holds it.
    """
    return str(value) if _text(value) else ""


def _without_empty(data: Mapping[str, Any]) -> dict[str, Any]:
    """Drop the keys with no value and make the rest strict JSON."""
    return {str(key): _strict(value) for key, value in data.items() if not _is_empty(value)}


def _synonyms(*candidates: Any) -> list[str]:
    """Return the non-empty candidates in order, each one once."""
    seen: list[str] = []
    for candidate in candidates:
        text = _text(candidate)
        if text and text not in seen:
            seen.append(text)
    return seen


def _expression(text: str) -> dict[str, Any]:
    return {"nonportable_dialects": [{"dialect": ADOBE_CJA, "expression": text}]}


def _extension(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{"vendor_name": ADOBE_CJA, "data": dict(data)}]


def _component(
    row: Mapping[str, Any],
    *,
    name: str,
    derived: Mapping[str, Any] | None,
    is_field: bool,
) -> dict[str, Any]:
    """Build one field or one dataset metric from a data view component row."""
    adobe_id = _id(row.get("id"))
    friendly = _text(row.get("name"))
    title = _text(row.get("title"))
    description = _text(row.get("description"))

    data = _without_empty({key: value for key, value in row.items() if key not in _NAME_KEYS})
    data["id"] = adobe_id
    ai_context: dict[str, Any] = {"synonyms": _synonyms(friendly, title, adobe_id)}
    if derived is not None:
        summary = _text(derived.get("logic_summary"))
        data["derived_field"] = _without_empty(
            {
                "definition": _canonical_definition(derived.get("definition_json")),
                "functions_used": derived.get("functions_used"),
                "logic_summary": summary,
                "lookup_references": derived.get("lookup_references"),
                "output_type": derived.get("inferred_output_type"),
                "schema_fields": derived.get("schema_fields"),
            }
        )
        if summary:
            ai_context["instructions"] = f"Derived field. Logic: {summary}"

    component: dict[str, Any] = {"name": name, "expression": _expression(adobe_id)}
    if is_field:
        component["dimension"] = {}
        if friendly:
            component["label"] = friendly
    if description:
        component["description"] = description
    component["ai_context"] = ai_context
    component["nonportable_extensions"] = _extension(data)
    return component


def _calculated_metric(record: Mapping[str, Any], *, name: str) -> tuple[dict[str, Any], str]:
    """Build one model metric. Returns the metric and the report reason."""
    adobe_id = _id(record.get("metric_id"))
    friendly = _text(record.get("metric_name"))
    description = _text(record.get("description"))
    summary = _text(record.get("formula_summary"))
    definition = _canonical_definition(record.get("definition_json"))

    reason = REASON_ADOBE_EXPRESSION if definition else REASON_NO_DEFINITION

    data = _without_empty(
        {
            "approved": record.get("approved"),
            "created": record.get("created"),
            "format": record.get("metric_type"),
            "functions_used": record.get("functions_used"),
            "metric_references": record.get("metric_references"),
            "modified": record.get("modified"),
            "owner": record.get("owner"),
            "owner_id": record.get("owner_id"),
            "polarity": record.get("polarity"),
            "segment_references": record.get("segment_references"),
            "tags": record.get("tags"),
        }
    )
    data["id"] = adobe_id
    precision = record.get("precision")
    if isinstance(precision, int) and not isinstance(precision, bool):
        data["precision"] = precision

    ai_context: dict[str, Any] = {"synonyms": _synonyms(friendly, adobe_id)}
    if summary:
        ai_context["instructions"] = f"Calculated metric. Formula: {summary}"

    metric: dict[str, Any] = {"name": name, "expression": _expression(definition or adobe_id)}
    if description:
        metric["description"] = description
    metric["ai_context"] = ai_context
    metric["nonportable_extensions"] = _extension(data)
    return metric, reason


def _segment(record: Mapping[str, Any]) -> dict[str, Any]:
    data = _without_empty(
        {
            "approved": record.get("approved"),
            "container_context": record.get("container_type"),
            "created": record.get("created"),
            "definition": _canonical_definition(record.get("definition_json")),
            "definition_summary": record.get("definition_summary"),
            "description": record.get("description"),
            "modified": record.get("modified"),
            "name": record.get("segment_name"),
            "owner": record.get("owner"),
            "owner_id": record.get("owner_id"),
            "tags": record.get("tags"),
        }
    )
    data["id"] = _id(record.get("segment_id"))
    return data


def _index_by_id(records: Iterable[Any] | None, id_key: str) -> tuple[dict[str, Mapping[str, Any]], list[str], int]:
    """Index records by Adobe ID.

    Returns ``(usable, repeated, without_id)``:

    * ``usable`` maps an ID to its record. Records that repeat an ID with the
      same content count as one record.
    * ``repeated`` lists each ID that two or more different records share. It
      is not possible to say which record is right, so none of them is used.
    * ``without_id`` counts the records that have no ID, or are not a mapping.
      Such a record is not a component of the snapshot and cannot be named.

    The result does not depend on the order of the records.
    """
    groups: dict[str, list[Mapping[str, Any]]] = {}
    without_id = 0
    for record in records or ():
        adobe_id = _id(record.get(id_key)) if isinstance(record, Mapping) else ""
        if not adobe_id:
            without_id += 1
            continue
        groups.setdefault(adobe_id, []).append(record)

    usable: dict[str, Mapping[str, Any]] = {}
    repeated: list[str] = []
    for adobe_id, group in groups.items():
        if len({canonical_json(record) for record in group}) == 1:
            usable[adobe_id] = group[0]
        else:
            repeated.append(adobe_id)
    return usable, sorted(repeated), without_id


def _report_row(component_id: str, kind: str, outcome: str, reason: str) -> dict[str, Any]:
    return {"component_id": component_id, "kind": kind, "outcome": outcome, "reason": reason}


def build_ossie_documents(
    *,
    data_view_id: str,
    data_view: Mapping[str, Any] | None,
    metrics: Iterable[Mapping[str, Any]] | None,
    dimensions: Iterable[Mapping[str, Any]] | None,
    calculated_metrics: Sequence[Mapping[str, Any]] | None = None,
    segments: Sequence[Mapping[str, Any]] | None = None,
    derived_fields: Sequence[Mapping[str, Any]] | None = None,
    not_included: Mapping[str, str] | None = None,
    converter_version: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the Ossie model and the portability report for one data view.

    ``metrics`` and ``dimensions`` are the raw component rows of the data
    view, or ``None`` when the run leaves that kind out (``--metrics-only``,
    ``--dimensions-only``). The three inventory arguments are lists of
    inventory records as dictionaries, or ``None`` when that inventory is not
    part of the run. ``not_included`` gives the reason for each kind that is
    ``None``; the default reason is ``excluded`` for metrics and dimensions
    and ``not_requested`` for an inventory. The model records these reasons in
    its model-level extension data. They are not part of the report.

    The report has one row for every component of the input, and each ID
    appears once. A component in the model is ``SURVIVED_VENDOR_ONLY``. A
    component left out is ``DROPPED_DIAGNOSED`` with a reason. When the
    derived field inventory is part of the run, a component in it is reported
    with the kind ``derived_field`` and not as a dimension or a metric.

    Returns ``(model, report)``. Both are strict JSON data.

    Raises ``ValueError`` when ``data_view_id`` or ``converter_version`` is
    empty. sdr-grader stops with an input error on a report with an empty
    ``instance_id`` or ``converter_version``, so such a report is never built.
    """
    data_view = data_view or {}
    data_view_id = _id(data_view_id)
    converter_version = _text(converter_version)
    if not data_view_id:
        raise ValueError("The Ossie output needs a data view ID")
    if not converter_version:
        raise ValueError("The Ossie output needs a converter version")
    data_view_name = _text(data_view.get("name"))
    data_view_description = _text(data_view.get("description"))
    model_name = slugify(data_view_id)

    dimension_rows, repeated_dimensions, dimensions_without_id = _index_by_id(dimensions, "id")
    metric_rows, repeated_metrics, metrics_without_id = _index_by_id(metrics, "id")
    derived_by_id, repeated_derived, derived_without_id = _index_by_id(derived_fields, "component_id")
    calculated_by_id, repeated_calculated, calculated_without_id = _index_by_id(calculated_metrics, "metric_id")
    segments_by_id, repeated_segments, segments_without_id = _index_by_id(segments, "segment_id")

    # (kind, component_id) -> (outcome, reason)
    outcomes: dict[tuple[str, str], tuple[str, str]] = {}

    def dropped(kind: str, adobe_id: str, reason: str) -> None:
        outcomes[(kind, adobe_id)] = (OUTCOME_DROPPED_DIAGNOSED, reason)

    def survived(kind: str, adobe_id: str, reason: str) -> None:
        outcomes[(kind, adobe_id)] = (OUTCOME_SURVIVED_VENDOR_ONLY, reason)

    for adobe_id in repeated_dimensions:
        dropped("dimension", adobe_id, REASON_REPEATED_ID)
    for adobe_id in repeated_metrics:
        dropped("metric", adobe_id, REASON_REPEATED_ID)
    # A dataset's fields and metrics share one namespace, and an ID names one component.
    dimension_ids = {*dimension_rows, *repeated_dimensions}
    for adobe_id in sorted(adobe_id for adobe_id in metric_rows if adobe_id in dimension_ids):
        del metric_rows[adobe_id]
        dropped("metric", adobe_id, REASON_ID_USED_BY_DIMENSION)

    # The snapshot holds a component of the derived field inventory as a derived field.
    derived_ids = {*derived_by_id, *repeated_derived}

    def component_kind(adobe_id: str, kind: str) -> str:
        return "derived_field" if adobe_id in derived_ids else kind

    for kind, adobe_id in [*outcomes]:
        if adobe_id in derived_ids:
            outcomes[("derived_field", adobe_id)] = outcomes.pop((kind, adobe_id))

    dataset_names = assign_names([*dimension_rows, *metric_rows])
    model_metric_names = assign_names(calculated_by_id)

    fields: list[dict[str, Any]] = []
    for adobe_id in sorted(dimension_rows):
        fields.append(
            _component(
                dimension_rows[adobe_id],
                name=dataset_names[adobe_id],
                derived=derived_by_id.get(adobe_id),
                is_field=True,
            )
        )
        survived(component_kind(adobe_id, "dimension"), adobe_id, REASON_ADOBE_EXPRESSION)

    dataset_metrics: list[dict[str, Any]] = []
    for adobe_id in sorted(metric_rows):
        dataset_metrics.append(
            _component(
                metric_rows[adobe_id],
                name=dataset_names[adobe_id],
                derived=derived_by_id.get(adobe_id),
                is_field=False,
            )
        )
        survived(component_kind(adobe_id, "metric"), adobe_id, REASON_ADOBE_EXPRESSION)

    # A derived field with no usable component row, or with records that disagree.
    for adobe_id in sorted(derived_ids):
        if ("derived_field", adobe_id) not in outcomes:
            dropped("derived_field", adobe_id, REASON_NO_COMPONENT_ROW)
    for adobe_id in repeated_derived:
        if outcomes[("derived_field", adobe_id)][0] == OUTCOME_DROPPED_DIAGNOSED:
            dropped("derived_field", adobe_id, REASON_REPEATED_ID)

    model_metrics: list[dict[str, Any]] = []
    for adobe_id in sorted(calculated_by_id):
        metric, reason = _calculated_metric(calculated_by_id[adobe_id], name=model_metric_names[adobe_id])
        model_metrics.append(metric)
        survived("calculated_metric", adobe_id, reason)
    for adobe_id in repeated_calculated:
        dropped("calculated_metric", adobe_id, REASON_REPEATED_ID)

    segment_entries: list[dict[str, Any]] = []
    for adobe_id in sorted(segments_by_id):
        segment_entries.append(_segment(segments_by_id[adobe_id]))
        survived("segment", adobe_id, REASON_NO_CONSTRUCT)
    for adobe_id in repeated_segments:
        dropped("segment", adobe_id, REASON_REPEATED_ID)

    dataset_data = _without_empty({key: value for key, value in data_view.items() if key not in _NAME_KEYS})
    dataset_data["id"] = data_view_id
    dataset: dict[str, Any] = {"name": model_name, "source": f"adobe-cja://{data_view_id}"}
    if data_view_description:
        dataset["description"] = data_view_description
    dataset["ai_context"] = {"synonyms": _synonyms(data_view_name, data_view_id)}
    dataset["fields"] = fields
    dataset["metrics"] = dataset_metrics
    dataset["nonportable_extensions"] = _extension(dataset_data)

    provided = {
        "dimensions": dimensions,
        "metrics": metrics,
        "calculated_metrics": calculated_metrics,
        "segments": segments,
        "derived_fields": derived_fields,
    }
    reasons_not_included = {**_DEFAULT_REASONS, **(not_included or {})}
    missing = {
        kind: reasons_not_included.get(kind, "not_requested") for kind in _OPTIONAL_KINDS if provided[kind] is None
    }
    rows_without_id = {
        kind: count
        for kind, count in (
            ("dimensions", dimensions_without_id),
            ("metrics", metrics_without_id),
            ("calculated_metrics", calculated_without_id),
            ("segments", segments_without_id),
            ("derived_fields", derived_without_id),
        )
        if count
    }

    model_data: dict[str, Any] = {"id": data_view_id}
    if segments is not None:
        model_data["segments"] = segment_entries
    if missing:
        model_data["not_included"] = missing
    if rows_without_id:
        # A row with no ID is not a component of the snapshot, so the report cannot name it.
        model_data["rows_without_id"] = rows_without_id

    model: dict[str, Any] = {"version": OSSIE_SPEC_VERSION, "name": model_name}
    description = "\n\n".join(part for part in (data_view_name, data_view_description) if part)
    if description:
        model["description"] = description
    model["ai_context"] = {
        "instructions": (
            "Description-only model of an Adobe Customer Journey Analytics data view. "
            "No expression is SQL. Each expression holds an Adobe component ID or an Adobe "
            "definition in the ADOBE_CJA dialect, and it cannot be run outside Adobe."
        ),
        "synonyms": _synonyms(data_view_name, data_view_id),
    }
    model["datasets"] = [dataset]
    if calculated_metrics is not None:
        model["metrics"] = model_metrics
    model["nonportable_extensions"] = _extension(model_data)

    components = [
        _report_row(adobe_id, kind, *outcomes[(kind, adobe_id)])
        for kind, adobe_id in sorted(outcomes, key=lambda key: (_KIND_ORDER.index(key[0]), key[1]))
    ]
    report: dict[str, Any] = {
        "protocol_version": PORTABILITY_PROTOCOL_VERSION,
        "converter_name": CONVERTER_NAME,
        "converter_version": converter_version,
        "ossie_spec_version": OSSIE_SPEC_VERSION,
        "platform": PLATFORM,
        "instance_id": data_view_id,
        "components": components,
    }
    return _strict_object(model), _strict_object(report)

"""Write the Apache Ossie output of one data view (``--format ossie``).

Two files are written with the same base name: ``<base>.ossie.json`` is the
semantic model and ``<base>.ossie.portability.json`` is the portability report.
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.core.json_io import dumps_json, write_text_atomic_compatible
from cja_auto_sdr.core.version import __version__
from cja_auto_sdr.output.ossie.builder import build_ossie_documents

if TYPE_CHECKING:
    import pandas as pd

    from cja_auto_sdr.core.logging import AnyLogger

__all__ = ["OSSIE_MODEL_SUFFIX", "OSSIE_REPORT_SUFFIX", "serialize_ossie_json", "write_ossie_output"]

OSSIE_MODEL_SUFFIX = ".ossie.json"
OSSIE_REPORT_SUFFIX = ".ossie.portability.json"

# Inventory key of the SDR run -> (name in the Ossie report, attribute that holds the records).
_INVENTORIES = {
    "calculated": ("calculated_metrics", "metrics"),
    "segments": ("segments", "segments"),
    "derived": ("derived_fields", "fields"),
}


def serialize_ossie_json(document: Mapping[str, Any]) -> str:
    """Serialize a document as strict JSON with sorted keys and a trailing newline.

    NaN and Infinity are rejected (``allow_nan=False``), so they can never
    reach a file. A YAML parser reads the result as it is.
    """
    return dumps_json(document, sort_keys=True, indent=2, ensure_ascii=False, reject_non_finite=True) + "\n"


def _frame_records(frame: pd.DataFrame | None) -> list[dict[str, Any]] | None:
    """Return the rows of a component frame as strict, native JSON data.

    ``None`` means the run leaves this kind of component out.
    """
    if frame is None:
        return None
    if getattr(frame, "empty", True):
        return []
    from cja_auto_sdr.output.sdr import to_native_json

    return [
        {str(key): to_native_json(value) for key, value in record.items()} for record in frame.to_dict(orient="records")
    ]


def _inventory_records(inventory: object, attribute: str) -> list[dict[str, Any]] | None:
    if inventory is None:
        return None
    return [dataclasses.asdict(record) for record in getattr(inventory, attribute, None) or []]


def write_ossie_output(
    *,
    data_view_id: str,
    data_view: Mapping[str, Any] | None,
    metrics: pd.DataFrame | None,
    dimensions: pd.DataFrame | None,
    base_filename: str,
    output_dir: str | Path,
    logger: AnyLogger,
    inventory_objects: Mapping[str, Any] | None = None,
    inventory_statuses: Mapping[str, str] | None = None,
) -> list[str]:
    """Write the Ossie model and the portability report. Returns the two paths.

    ``metrics`` and ``dimensions`` are the component frames as the API
    returned them, before display formatting, or ``None`` when the run leaves
    that kind out (``--metrics-only``, ``--dimensions-only``). ``inventory_objects`` holds the
    inventories of the run under ``derived``, ``calculated`` and ``segments``;
    one that is ``None`` is left out of the model, and the model-level
    extension data says why with its entry in ``inventory_statuses``.

    Both documents are serialized before anything is written, so a value that
    is not strict JSON raises ``ValueError`` and leaves no file behind.
    """
    try:
        logger.info("Generating Apache Ossie output...")
        inventory_objects = inventory_objects or {}
        inventory_statuses = inventory_statuses or {}
        records: dict[str, list[dict[str, Any]] | None] = {}
        not_included: dict[str, str] = {}
        for key, (kind, attribute) in _INVENTORIES.items():
            records[kind] = _inventory_records(inventory_objects.get(key), attribute)
            if records[kind] is None:
                status = inventory_statuses.get(key, "not_requested")
                not_included[kind] = "unavailable" if status == "failed" else "not_requested"

        model_file = os.path.join(output_dir, f"{base_filename}{OSSIE_MODEL_SUFFIX}")
        report_file = os.path.join(output_dir, f"{base_filename}{OSSIE_REPORT_SUFFIX}")
        model, report = build_ossie_documents(
            data_view_id=data_view_id,
            data_view=data_view if isinstance(data_view, Mapping) else {},
            metrics=_frame_records(metrics),
            dimensions=_frame_records(dimensions),
            calculated_metrics=records["calculated_metrics"],
            segments=records["segments"],
            derived_fields=records["derived_fields"],
            not_included=not_included,
            converter_version=__version__,
        )
        dropped = [row for row in report["components"] if row["outcome"] == "DROPPED_DIAGNOSED"]
        if dropped:
            logger.warning(
                "Ossie output left out %d component(s); the portability report gives the reason for each", len(dropped)
            )
        rows_without_id = model["nonportable_extensions"][0]["data"].get("rows_without_id")
        if rows_without_id:
            logger.warning("Ossie output left out rows with no ID: %s", rows_without_id)
        model_text = serialize_ossie_json(model)
        report_text = serialize_ossie_json(report)
        # A fixed line end keeps the bytes the same on every platform.
        write_text_atomic_compatible(model_file, model_text, newline="\n")
        write_text_atomic_compatible(report_file, report_text, newline="\n")
        logger.info("✓ Ossie model created: %s", model_file)
        logger.info("✓ Ossie portability report created: %s", report_file)
        return [model_file, report_file]
    except PermissionError as error:
        logger.error("Permission denied creating Ossie output: %s", error)
        logger.error("Check write permissions for the output directory")
        raise
    except OSError as error:
        logger.error("OS error creating Ossie output: %s", error)
        logger.error("Check disk space and path validity")
        raise
    except (TypeError, ValueError) as error:
        logger.error("Ossie serialization error: %s", error_text(error))
        raise

"""Typed helpers for pandas values."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    import pandas as pd

    from cja_auto_sdr.core.api_types import ComponentPayload


def frame_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Return the rows of *df* as dicts.

    pandas types the keys of ``to_dict(orient="records")`` as ``Hashable``, because a column label can
    be any hashable value. All frames in this package have text column labels, so the keys are ``str``.
    """
    return cast("list[dict[str, Any]]", df.to_dict(orient="records"))


def component_records(df: pd.DataFrame) -> list[ComponentPayload]:
    """Return the rows of a metrics, dimensions, segments or calculated metrics table from the API."""
    return cast("list[ComponentPayload]", df.to_dict(orient="records"))

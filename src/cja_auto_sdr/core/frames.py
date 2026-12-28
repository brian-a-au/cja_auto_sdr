"""Typed helpers for pandas values."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    import pandas as pd


def frame_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Return the rows of *df* as dicts.

    pandas types the keys of ``to_dict(orient="records")`` as ``Hashable``, because a column label can
    be any hashable value. All frames in this package have text column labels, so the keys are ``str``.
    """
    return cast("list[dict[str, Any]]", df.to_dict(orient="records"))

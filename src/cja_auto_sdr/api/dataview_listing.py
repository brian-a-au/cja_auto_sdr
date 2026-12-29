"""List all data views with one page size for the whole package.

This module imports only the standard library and ``core.constants`` so that any
caller can use it without joining the ``api.client`` import cycle.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cja_auto_sdr.core.constants import DATA_VIEW_LIST_LIMIT

if TYPE_CHECKING:
    import cjapy
    import pandas as pd


def list_data_views(cja: cjapy.CJA) -> pd.DataFrame:
    """Return ``cja.getDataViews()`` with ``DATA_VIEW_LIST_LIMIT`` rows for each page.

    cjapy reads the further pages itself since 0.3.2.post1 (pitchmuc/cjapy#34). The payload is
    returned unchanged, so callers keep their own normalization and error handling.
    """
    return cja.getDataViews(limit=DATA_VIEW_LIST_LIMIT)

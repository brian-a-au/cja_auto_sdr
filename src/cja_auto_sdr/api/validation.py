"""Data view validation (current implementation lives in generator)."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["validate_data_view"]


if TYPE_CHECKING:
    from cja_auto_sdr.generator import validate_data_view
else:
    from cja_auto_sdr.core.lazy import make_getattr

    __getattr__ = make_getattr(__name__, __all__, target_module="cja_auto_sdr.generator")

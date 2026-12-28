"""Excel formatting helpers (implementation in output/sdr/)."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["ExcelFormatCache", "apply_excel_formatting"]


if TYPE_CHECKING:
    from cja_auto_sdr.output.sdr import (
        ExcelFormatCache,
        apply_excel_formatting,
    )
else:
    from cja_auto_sdr.core.lazy import make_getattr

    __getattr__ = make_getattr(__name__, __all__, target_module="cja_auto_sdr.output.sdr")

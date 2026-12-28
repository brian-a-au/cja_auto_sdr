"""Inventory summary mode (canonical implementation in output.inventory)."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["display_inventory_summary"]


if TYPE_CHECKING:
    from cja_auto_sdr.output.inventory import display_inventory_summary
else:
    from cja_auto_sdr.core.lazy import make_getattr

    __getattr__ = make_getattr(__name__, __all__, target_module="cja_auto_sdr.output.inventory")

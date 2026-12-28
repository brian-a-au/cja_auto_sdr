"""CLI entrypoint (current implementation lives in generator)."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["main"]


if TYPE_CHECKING:
    from cja_auto_sdr.generator import main
else:
    from cja_auto_sdr.core.lazy import make_getattr

    __getattr__ = make_getattr(__name__, __all__, target_module="cja_auto_sdr.generator")

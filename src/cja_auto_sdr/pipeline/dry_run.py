"""Dry-run wrapper."""

from __future__ import annotations

from types import ModuleType
from typing import TYPE_CHECKING

from cja_auto_sdr.core.lazy import LazyModule

__all__ = ["run_dry_run"]


def _generator_module() -> ModuleType:
    """Return the generator module. Tests replace this function to put a stand-in there."""
    from cja_auto_sdr import generator as _generator

    return _generator


if TYPE_CHECKING:
    from cja_auto_sdr import generator
    from cja_auto_sdr.core.logging import AnyLogger
else:
    generator = LazyModule(__name__, "_generator_module")


def run_dry_run(
    data_views: list[str],
    config_file: str,
    logger: AnyLogger,
    profile: str | None = None,
    unresolved_names: list[str] | None = None,
) -> bool:
    """Delegate dry-run validation to the generator implementation."""
    extra = {"unresolved_names": unresolved_names} if unresolved_names else {}
    return generator.run_dry_run(data_views, config_file, logger, profile=profile, **extra)

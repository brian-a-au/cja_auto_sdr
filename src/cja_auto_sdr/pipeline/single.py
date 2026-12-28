"""Single data view processing wrapper."""

from __future__ import annotations

import inspect
from functools import lru_cache
from types import ModuleType
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.lazy import LazyModule
from cja_auto_sdr.pipeline.models import ProcessingResult

__all__ = ["process_single_dataview"]


def _generator_module() -> ModuleType:
    """Return the generator module. Tests replace this function to put a stand-in there."""
    from cja_auto_sdr import generator as _generator

    return _generator


if TYPE_CHECKING:
    from cja_auto_sdr import generator
else:
    generator = LazyModule(__name__, "_generator_module")


@lru_cache(maxsize=1)
def _process_single_dataview_signature() -> inspect.Signature:
    return inspect.signature(generator.process_single_dataview)


def process_single_dataview(*args: Any, **kwargs: Any) -> ProcessingResult:
    """Delegate to the generator implementation while preserving its call contract."""
    bound_args = _process_single_dataview_signature().bind(*args, **kwargs)
    return generator.process_single_dataview(*bound_args.args, **bound_args.kwargs)

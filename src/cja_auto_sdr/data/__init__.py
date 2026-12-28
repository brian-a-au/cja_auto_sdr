"""Data module - Data structures and comparison logic.

This module provides future-facing imports for the modular structure.
Currently, all symbols should be imported from cja_auto_sdr.generator
to avoid circular import issues.

Example usage:
    # Current (use this)
    from cja_auto_sdr.generator import ProcessingResult, DiffSummary

    # Future (when extraction is complete)
    from cja_auto_sdr.data import ProcessingResult, DiffSummary
"""

from __future__ import annotations

from typing import TYPE_CHECKING

# Deferred imports to avoid circular import with generator.py
# Will be populated when code is fully extracted

__all__: list[str] = []

_LAZY_EXPORTS = [
    "ProcessingResult",
    "DiffSummary",
]

if TYPE_CHECKING:
    from cja_auto_sdr.generator import DiffSummary as DiffSummary
    from cja_auto_sdr.generator import ProcessingResult as ProcessingResult
else:
    from cja_auto_sdr.core.lazy import make_getattr

    __getattr__ = make_getattr(__name__, _LAZY_EXPORTS, target_module="cja_auto_sdr.generator")

"""Shared text helpers (standard library only)."""

from __future__ import annotations

import math


def cut_text(text: str, limit: int, mark: str = "...") -> str:
    """Return *text* with at most *limit* characters. A text that was cut ends with *mark*."""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(mark))] + mark


def threshold_percent(fraction: float) -> str:
    """Render a 0-1 threshold as a whole percent without the % sign (0.57 -> "57"); fractions floor so the label is a lower bound."""
    return f"{math.floor(round(fraction * 100, 9))}"

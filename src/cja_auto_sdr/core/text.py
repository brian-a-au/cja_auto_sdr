"""Shared text helpers (standard library only)."""

from __future__ import annotations


def cut_text(text: str, limit: int, mark: str = "...") -> str:
    """Return *text* with at most *limit* characters. A text that was cut ends with *mark*."""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(mark))] + mark

"""Shared identifier normalization helpers for org snapshot/trending flows."""

from __future__ import annotations


def normalize_org_report_data_view_id(value: object) -> str:
    """Normalize a serialized org-report identifier for stable comparisons."""
    if value is None:
        return ""
    return str(value).strip()

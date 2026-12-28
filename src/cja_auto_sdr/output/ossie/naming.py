"""Identifier names for the Apache Ossie output (``--format ossie``).

Ossie names follow ANSI SQL regular identifiers: letters, digits and
underscores, starting with a letter, at most 128 characters, compared without
case. An Adobe component ID such as ``variables/evar1`` is turned into such a
name (``evar1``). Two IDs that give the same name are told apart with a
numeric suffix, in Adobe ID order, so the result never depends on input order.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

__all__ = ["MAX_NAME_LENGTH", "assign_names", "slugify"]

MAX_NAME_LENGTH = 128
_FALLBACK = "component"
_DIGIT_PREFIX = "c_"
_NOT_ALLOWED = re.compile(r"[^a-z0-9_]+")
_UNDERSCORES = re.compile(r"_+")


def slugify(adobe_id: str) -> str:
    """Return the identifier slug of one Adobe ID.

    The part after the last ``/`` is lower-cased, every run of other
    characters becomes one ``_``, and a name that starts with a digit gets the
    prefix ``c_``. An ID with no usable character gives ``component``.
    """
    tail = str(adobe_id).rstrip("/").rsplit("/", 1)[-1].lower()
    slug = _UNDERSCORES.sub("_", _NOT_ALLOWED.sub("_", tail)).strip("_")
    if not slug:
        return _FALLBACK
    if not slug[0].isalpha():
        slug = _DIGIT_PREFIX + slug
    # cja-rule: allow CJA012 an identifier, and the caller makes it unique
    return slug[:MAX_NAME_LENGTH].rstrip("_")


def assign_names(adobe_ids: Iterable[str]) -> dict[str, str]:
    """Give every Adobe ID in one namespace a unique name.

    IDs are handled in sorted order. The first ID of a slug keeps the slug.
    Each later one gets ``_2``, ``_3`` and so on, skipping any name that is
    already in use, and the slug is cut so the name stays within 128 characters.
    """
    ordered = sorted({str(adobe_id) for adobe_id in adobe_ids})
    slugs = {adobe_id: slugify(adobe_id) for adobe_id in ordered}

    names: dict[str, str] = {}
    taken: set[str] = set()
    waiting: list[str] = []
    for adobe_id in ordered:
        slug = slugs[adobe_id]
        if slug in taken:
            waiting.append(adobe_id)
        else:
            taken.add(slug)
            names[adobe_id] = slug

    for adobe_id in waiting:
        slug = slugs[adobe_id]
        number = 2
        while True:
            suffix = f"_{number}"
            candidate = slug[: MAX_NAME_LENGTH - len(suffix)].rstrip("_") + suffix
            if candidate not in taken:
                break
            number += 1
        taken.add(candidate)
        names[adobe_id] = candidate
    return names

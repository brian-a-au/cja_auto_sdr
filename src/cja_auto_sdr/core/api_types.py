"""Types of the records that the CJA API sends.

These describe a record as it arrives, before any normalization. Adobe can leave out every
field and can send null for every field. A record that comes out of a DataFrame holds NaN, a
float, in place of a missing value. So each class has ``total=False``, and a text field is an
``ApiText``. mypy then reports ``row["name"].lower()``, ``dv.get("name").startswith(x)`` and
``dv.get("name") or "Unknown"`` used as a ``str``. Past releases crashed on a data view with no
name, or showed "nan" or "None", because of code like that.

Keep these types from the fetch up to the function that normalizes the value, for example
``normalize_display_text(dv.get("name"))``. Do not widen them to ``dict[str, Any]`` on the
way, because mypy checks nothing on a value of type ``Any``.

A key that is not listed here is an error for mypy. Add it when ``src/`` reads a new field. A
field that Adobe sends in more than one shape is an ``object``, which mypy lets no one use
before an ``isinstance`` check.
"""

from __future__ import annotations

from typing import TypeAlias, TypedDict

# A text field. ``float`` stands for NaN, which pandas writes for a missing value.
ApiText: TypeAlias = str | float | None


class OwnerPayload(TypedDict, total=False):
    """The ``owner`` object of a data view or a component."""

    id: ApiText
    imsUserId: ApiText
    ownerId: ApiText
    name: ApiText
    fullName: ApiText
    login: ApiText
    email: ApiText


class DataViewPayload(TypedDict, total=False):
    """One row of ``getDataViews`` or the answer of ``getDataView``."""

    id: ApiText
    name: ApiText
    description: ApiText
    owner: OwnerPayload | ApiText
    created: ApiText
    createdDate: ApiText
    modified: ApiText
    modifiedDate: ApiText
    status: ApiText
    parentDataGroupId: ApiText
    connectionId: ApiText
    connection_id: ApiText


class ComponentPayload(TypedDict, total=False):
    """One row of ``getMetrics``, ``getDimensions``, ``getSegments`` or ``getCalculatedMetrics``."""

    id: ApiText
    name: ApiText
    title: ApiText
    description: ApiText
    type: ApiText
    owner: OwnerPayload | ApiText
    created: ApiText
    createdDate: ApiText
    createDate: ApiText
    modified: ApiText
    modifiedDate: ApiText
    sourceFieldType: ApiText
    fieldDefinition: object
    definition: object
    dataId: ApiText
    rsid: ApiText
    siteTitle: ApiText
    polarity: ApiText
    precision: int | float | None
    approved: bool | float | None
    favorite: bool | float | None
    shares: object
    tags: object


def api_text(value: object, default: str = "") -> str:
    """Return *value* when it is text, else *default*. Null and NaN are not text."""
    return value if isinstance(value, str) else default

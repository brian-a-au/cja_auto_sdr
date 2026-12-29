"""Types for the part of cjapy that cja_auto_sdr uses. cjapy itself ships no types.

Add a method or a parameter here before you use it in ``src/``.
``tests/test_type_check_setup.py`` compares every name in this folder with the installed
cjapy, so it fails when a cjapy update renames or removes one of them.

Two differences from the installed signatures are on purpose:

- The methods have no ``**kwargs``. cjapy accepts any extra keyword and ignores it, so a
  misspelled keyword gives wrong data and no error. Without ``**kwargs`` mypy reports it.
- The return types say what a call can really give back. cjapy annotates ``getMetrics`` as
  ``dict``, for example, but it returns a DataFrame.
"""

from typing import Any, Literal, TypeAlias, overload

import pandas as pd
from typing_extensions import deprecated

from cjapy.connector import AdobeRequest

# An answer of the API, read as JSON. cjapy does not raise for a rejected request. It returns
# the error body, e.g. ``{"statusCode": 403, "message": "..."}`` or ``{"error": "Request Error"}``.
# Any value inside an answer can be null, so ``None`` is part of the type at every level.
JsonValue: TypeAlias = dict[str, JsonValue] | list[JsonValue] | str | int | float | bool | None
JsonObject: TypeAlias = dict[str, JsonValue]

def configure(
    org_id: str | None = None,
    secret: str | None = None,
    client_id: str | None = None,
    scopes: str | None = None,
) -> None: ...

class CJA:
    connector: AdobeRequest
    endpoint: str

    def __init__(self) -> None: ...

    # These two return the answer with no check. The answer can be an error body, so test its
    # type and its keys before you read a field.
    def getDataView(self, dataViewId: str, full: bool = True) -> JsonValue: ...
    def getConnection(self, connectionId: str, full: bool = False, expansion: str | None = None) -> JsonValue: ...

    # cjapy reads ``inclType`` only when it is "hidden". The tool passes True for "no filter".
    @deprecated("It gives an empty table for a rejected request. Call api.fetch.fetch_component_payload().")
    def getMetrics(self, dataviewId: str, full: bool = False, inclType: str | bool | None = None) -> pd.DataFrame: ...
    @deprecated("It gives an empty table for a rejected request. Call api.fetch.fetch_component_payload().")
    def getDimensions(
        self, dataviewId: str, full: bool = False, inclType: str | bool | None = None
    ) -> pd.DataFrame: ...

    # A rejected request raises ``KeyError('content')`` in these three.
    @deprecated("It stops after one page. Call api.dataview_listing.list_data_views(), which asks for all data views.")
    def getDataViews(self, limit: int = 100, full: bool = True) -> pd.DataFrame: ...
    def getSegments(self, limit: int = 1000, full: bool = False, *, dataIds: str | None = None) -> pd.DataFrame: ...
    def getCalculatedMetrics(
        self, full: bool = False, inclType: str = "all", dataIds: str | None = None
    ) -> pd.DataFrame: ...

    # With "raw", a rejected request gives an empty list, and ``"content": null`` gives None.
    @overload
    def getConnections(
        self, limit: int = 1000, full: bool = False, expansion: str | None = None, output: Literal["df"] = "df"
    ) -> pd.DataFrame: ...
    @overload
    def getConnections(
        self, limit: int = 1000, full: bool = False, expansion: str | None = None, *, output: Literal["raw"]
    ) -> list[JsonObject] | None: ...

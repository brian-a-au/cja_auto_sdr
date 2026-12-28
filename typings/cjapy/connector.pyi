"""Types for the part of ``cjapy.connector`` that cja_auto_sdr uses."""

from types import ModuleType
from typing import Any

from requests import Session

# The tool replaces this name for a moment, to see the answer to cjapy's token request.
requests: ModuleType | Any

class AdobeRequest:
    session: Session

    def getData(self, endpoint: str, params: dict[str, Any] | None = None) -> Any: ...

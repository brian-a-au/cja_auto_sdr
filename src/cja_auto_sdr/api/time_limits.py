"""A time limit for the requests that cjapy sends.

cjapy passes no timeout to ``requests``, and ``requests`` then waits for ever. A connection that Adobe
or a proxy accepts and never answers would hang the whole run.
"""

from __future__ import annotations

from typing import Any

import cjapy
import requests

from cja_auto_sdr.core.constants import ADOBE_CONNECT_TIMEOUT, ADOBE_READ_TIMEOUT

_LIMIT = (ADOBE_CONNECT_TIMEOUT, ADOBE_READ_TIMEOUT)


class _LimitedSession(requests.Session):
    """A session that adds the time limit to each request that has none."""

    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = _LIMIT
        return super().send(request, **kwargs)


class _RequestsWithTimeLimit:
    """The ``requests`` module as cjapy's connector sees it."""

    Session = _LimitedSession

    @staticmethod
    def post(*args: Any, **kwargs: Any) -> requests.Response:
        """Send cjapy's token request."""
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = _LIMIT
        return requests.post(*args, **kwargs)  # noqa: S113 - the limit is in kwargs

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401  # any attribute of any object
        return getattr(requests, name)


def limit_cjapy_requests() -> None:
    """Give every later request of cjapy a time limit. A second call changes nothing.

    Only the name ``requests`` inside ``cjapy.connector`` is replaced. Call it before a client is created.
    The limit is the time to connect and the longest pause in an answer, and not the length of the whole answer.
    """
    connector: Any = getattr(cjapy, "connector", None)
    if getattr(connector, "requests", None) is requests:
        connector.requests = _RequestsWithTimeLimit()

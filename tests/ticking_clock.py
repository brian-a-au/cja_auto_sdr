"""Give the product a clock that is one second later each time it looks.

A report holds the time at which it was made. A test that runs a command twice and compares the two outputs
passes as long as both runs fall into the same second, so it fails once in a while, on a slow runner. With this
clock the second run is always later, and such a test fails at once, on every machine.

``conftest.py`` installs the clock for the whole run. Only ``datetime`` in the modules of the product is
replaced. ``time.time()``, ``time.monotonic()`` and the clock of the tests themselves stay real. The clock
goes back to the real time before each test, so a time from the product is only a few seconds ahead.
"""

from __future__ import annotations

from datetime import datetime, timedelta, tzinfo
from typing import Any

from tests.product_state import product_modules

STEP = timedelta(seconds=1)
_ahead = [timedelta(0)]


class _SameAsDatetime(type):
    def __instancecheck__(cls, value: object) -> bool:
        return isinstance(value, datetime)


class TickingDatetime(datetime, metaclass=_SameAsDatetime):
    """``datetime`` with another ``now()``. All its constructors return plain ``datetime`` objects."""

    def __new__(cls, *args: Any, **kwargs: Any) -> datetime:  # type: ignore[misc]
        return datetime(*args, **kwargs)  # the caller decides about the time zone

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
        _ahead[0] += STEP
        return datetime.now(tz) + _ahead[0]


def install() -> None:
    """Replace ``datetime`` in every module of the product."""
    for module in product_modules():
        if vars(module).get("datetime") is datetime:
            module.datetime = TickingDatetime


def reset() -> None:
    """Go back to the real time."""
    _ahead[0] = timedelta(0)

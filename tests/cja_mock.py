"""The one way to fake the cjapy client in a test.

A plain ``Mock()`` answers every method name, also one that cjapy does not have. Tests with such mocks
passed for code that called ``cja.dataviews.get_single()``, which failed for every user. The mock made
here takes its names from the installed ``cjapy.CJA``, so a wrong name is an ``AttributeError``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, Mock

import cjapy

# Set in CJA.__init__, so the class itself does not show them.
INSTANCE_ATTRIBUTES = ("connector", "endpoint", "header", "logger")


def make_cja_mock(*, magic: bool = False, **attributes: Any) -> Mock:
    """Return a mock of ``cjapy.CJA``. ``magic=True`` makes its methods return MagicMock objects."""
    kind = MagicMock if magic else Mock
    client = kind(spec=cjapy.CJA)
    for name in INSTANCE_ATTRIBUTES:
        setattr(client, name, kind())
    client.configure_mock(**attributes)
    return client

"""Put the module-level state of the product back after each test.

A cache or a stop flag at module level lives as long as the process. In production that is one command. In a
test run it is all tests of a worker, so a test that mocks a failing API got the answer that an earlier test
had put into the cache, and it passed or failed with the order of the tests.

The state is found and not listed: every container, every ``threading.Event`` and every object of a product class
at module level. ``conftest.py`` takes a copy before each test and puts it back afterwards, as it does
with environment variables. A constant table, i.e. an upper-case name that is not empty after the import, is left out.
"""

from __future__ import annotations

import importlib
import pkgutil
import threading
from collections import deque
from collections.abc import Iterator, MutableMapping, MutableSequence, MutableSet
from typing import Any

import cja_auto_sdr

_Container = (MutableMapping, MutableSequence, MutableSet, deque)


def product_modules() -> Iterator[Any]:
    """Import and return every module of the product, without the entry point."""
    for info in pkgutil.walk_packages(cja_auto_sdr.__path__, "cja_auto_sdr."):
        if not info.name.endswith("__main__"):
            yield importlib.import_module(info.name)


_parts: list[tuple[Any, str, Any]] = []
"""The containers inside product objects. A test can put another container in the place of one."""


def _find() -> list[Any]:
    found: dict[int, Any] = {}
    _parts.clear()
    for module in product_modules():
        for name, value in list(vars(module).items()):
            if name.startswith("__") or isinstance(value, type):
                continue
            if isinstance(value, _Container):
                if not (name.isupper() and value):
                    found[id(value)] = value
            elif isinstance(value, threading.Event):
                found[id(value)] = value
            elif type(value).__module__.startswith("cja_auto_sdr.") and "__name__" not in getattr(
                value, "__dict__", {}
            ):
                # An object with a __name__ is a LazyModule. Its __dict__ is that of the module, with the builtins.
                for attribute, part in getattr(value, "__dict__", {}).items():
                    if isinstance(part, _Container):
                        found[id(part)] = part
                        _parts.append((value, attribute, part))
    return list(found.values())


_state: list[Any] = []


def install() -> None:
    """Find the state once, before the first test."""
    if not _state:
        _state.extend(_find())


def take() -> list[Any]:
    """Return a copy of the state."""
    return [value.is_set() if isinstance(value, threading.Event) else value.copy() for value in _state]


def restore(saved: list[Any]) -> None:
    """Put the content of *saved* back into the same objects."""
    for owner, attribute, part in _parts:
        if vars(owner).get(attribute) is not part:
            object.__setattr__(owner, attribute, part)
    for value, before in zip(_state, saved, strict=True):
        if isinstance(value, threading.Event):
            if value.is_set() != before:
                (value.set if before else value.clear)()
        elif value != before:
            value.clear()
            (value.update if isinstance(value, MutableMapping | MutableSet) else value.extend)(before)

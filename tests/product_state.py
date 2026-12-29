"""Put the module-level state of the product back after each test.

A cache or a stop flag at module level lives as long as the process. In production that is one command. In a
test run it is all tests of a worker, so a test that mocks a failing API got the answer that an earlier test
had put into the cache, and it passed or failed with the order of the tests.

The state is found and not listed: every container, every ``threading.Event`` and every object of a product class
at module level. The caches of ``functools`` are emptied, so that no test passes only because an earlier one
filled a cache. ``conftest.py`` takes a copy before each test and puts it back afterwards, as it does
with environment variables. A constant table, i.e. an upper-case name that is not empty after the import, is left out.
"""

from __future__ import annotations

import functools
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


_caches: dict[int, Any] = {}
"""The functions and methods of the product with a functools cache."""


_Plain = (bool, int, float, str, type(None))
_plain_owners: list[Any] = []
"""The modules and classes of the product. Their plain values, e.g. ``ConsoleColors._enabled``, are state too."""


def _plain_values() -> list[dict[str, Any]]:
    return [
        {name: value for name, value in vars(owner).items() if type(value) in _Plain and name[:2] != "__"}
        for owner in _plain_owners
    ]


def _find() -> list[Any]:
    found: dict[int, Any] = {}
    _parts.clear()
    _plain_owners.clear()
    for module in product_modules():
        classes = [value for value in vars(module).values() if isinstance(value, type)]
        _plain_owners.append(module)
        _plain_owners.extend(owner for owner in classes if owner.__module__ == module.__name__)
        for name, value in list(vars(module).items()):
            in_class = vars(value).values() if isinstance(value, type) else ()
            for candidate in (value, *(getattr(member, "__func__", member) for member in in_class)):
                if isinstance(candidate, functools._lru_cache_wrapper) and candidate.__module__.startswith(
                    "cja_auto_sdr"
                ):
                    _caches[id(candidate)] = candidate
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


def take() -> tuple[list[Any], list[dict[str, Any]]]:
    """Return a copy of the state."""
    return [value.is_set() if isinstance(value, threading.Event) else value.copy() for value in _state], _plain_values()


def restore(state: tuple[list[Any], list[dict[str, Any]]]) -> None:
    """Put the content of *state* back into the same objects, and empty the caches."""
    saved, plain = state
    for owner, before, now in zip(_plain_owners, plain, _plain_values(), strict=True):
        if before != now:
            for name in before:
                if name not in now or now[name] != before[name]:
                    setattr(owner, name, before[name])
    for cache in _caches.values():
        cache.cache_clear()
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

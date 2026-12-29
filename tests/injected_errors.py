"""Fail a test that injects an error which the code under test never meets.

``mock.side_effect = FileNotFoundError(...)`` says "the program copes with this error". When the code stopped to call
that function long ago, the test still passes, for another reason, and tests nothing. This was the most
frequent mistake in the reviewed tests. ``conftest.py`` watches every mock, so no test needs an edit.

Rules: an exception in ``side_effect`` must be raised at least once in the test. When several mocks get the same
exception, one of them is enough. To say "this must not be called", inject an ``AssertionError``.
"""

from __future__ import annotations

from typing import Any
from unittest import mock

_injected: dict[str, list[str]] = {}
_raised: set[str] = set()
_installed: list[bool] = []


def _key(value: object) -> str | None:
    kind = value if isinstance(value, type) else type(value)
    if not issubclass(kind, BaseException) or issubclass(kind, AssertionError):
        return None
    return repr(value)


def install() -> None:
    """Watch ``side_effect`` and the calls of every mock. The behavior of the mocks stays the same."""
    if _installed:
        return
    _installed.append(True)
    original_init, original_call = mock.CallableMixin.__init__, mock.CallableMixin._mock_call
    original = mock.NonCallableMock.side_effect

    def note(target: Any, value: object) -> None:
        key = _key(value)
        if key is not None:
            _injected.setdefault(key, []).append(target._extract_mock_name())

    def init(self: Any, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        note(self, self.__dict__.get("_mock_side_effect"))

    def set_side_effect(self: Any, value: object) -> None:
        original.fset(self, value)
        note(self, value)

    def call(self: Any, *args: Any, **kwargs: Any) -> Any:
        key = _key(self.side_effect)
        if key is not None:
            _raised.add(key)
        return original_call(self, *args, **kwargs)

    mock.CallableMixin.__init__ = init
    mock.CallableMixin._mock_call = call
    mock.NonCallableMock.side_effect = property(original.fget, set_side_effect)


def begin() -> None:
    _injected.clear()
    _raised.clear()


def end() -> list[str]:
    """One message for each injected exception that nothing raised."""
    return [
        f"The test injects {key} into {', '.join(sorted(set(names)))}, but nothing calls it, so the test proves "
        "nothing about that error. Inject it where the code meets it now. If it must not be called, inject an "
        "AssertionError (tests/injected_errors.py)."
        for key, names in _injected.items()
        if key not in _raised
    ]

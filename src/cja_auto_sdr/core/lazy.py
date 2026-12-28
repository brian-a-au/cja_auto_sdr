"""Small helpers for lazy attribute resolution to avoid import cycles.

mypy cannot see through a lazy lookup, so a module that uses one of these helpers names the
real target for mypy in an ``if TYPE_CHECKING:`` block and calls the helper in the ``else:``
block. ``tests/test_type_check_setup.py`` checks this for every module under ``src/``.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Iterable
from typing import Any


def make_getattr(
    module_name: str,
    export_names: Iterable[str],
    *,
    target_module: str | None = None,
    mapping: dict[str, str] | None = None,
) -> Callable[[str], object]:
    """
    Create a __getattr__ that lazily resolves exports from target modules.

    Args:
        module_name: Name of the current module (for error messages).
        export_names: Iterable of export names.
        target_module: Single module path that contains all exports.
        mapping: Explicit mapping of name -> module path (overrides target_module).
    """
    export_set = set(export_names)
    if mapping is None:
        if not target_module:
            raise ValueError("target_module or mapping is required")
        mapping = dict.fromkeys(export_set, target_module)

    def __getattr__(name: str) -> object:
        if name in mapping:
            module = importlib.import_module(mapping[name])
            return getattr(module, name)
        if name in export_set:
            raise AttributeError(f"module {module_name!r} has no attribute {name!r} (lazy target missing)")
        raise AttributeError(f"module {module_name!r} has no attribute {name!r}")

    return __getattr__


class LazyModule:
    """Stand-in for a module that is looked up again on each attribute access.

    ``loader_name`` names a function of the module ``module_name`` that returns the real
    module. The function is found by its name on every access, so a test that replaces the
    function changes what the caller sees.
    """

    __slots__ = ("_loader_name", "_module_name")

    def __init__(self, module_name: str, loader_name: str) -> None:
        self._module_name = module_name
        self._loader_name = loader_name

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401  # any attribute of any object
        load = getattr(sys.modules[self._module_name], self._loader_name)
        return getattr(load(), name)

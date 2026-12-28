"""mypy plugin: report an ``ApiText`` that goes into an f-string before it was normalized.

``ApiText`` (``core/api_types.py``) is the type of a text field of the CJA API: a string, ``None``
for a null, or NaN, a float, when the value came out of a DataFrame. mypy reports most uses of such
a value as a ``str``. It accepts every value inside an f-string, though, so ``f"Name: {dv.name}"``
printed "Name: None" and "Name: nan" in past releases. This plugin closes that gap.

pyproject.toml turns it on with ``plugins`` in ``[tool.mypy]``. mypy checks an f-string as a call of
``str.format``, which is the call that the plugin looks at.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mypy.errorcodes import ErrorCode
from mypy.plugin import MethodContext, Plugin
from mypy.types import Instance, NoneType, UnionType, get_proper_type

if TYPE_CHECKING:
    from collections.abc import Callable

    from mypy.types import Type

API_TEXT = ErrorCode("api-text", "Report a raw API text inside an f-string", "General")
_PARTS = {"None", "builtins.str", "builtins.float"}


def _is_api_text(value: Type) -> bool:
    """Return True for a union that holds exactly the three parts of ``ApiText``."""
    proper = get_proper_type(value)
    if not isinstance(proper, UnionType):
        return False
    parts = set()
    for item in map(get_proper_type, proper.items):
        if isinstance(item, NoneType):
            parts.add("None")
        elif isinstance(item, Instance):
            parts.add(item.type.fullname)
        else:
            return False
    return parts == _PARTS


def _check_format(ctx: MethodContext) -> Type:
    for types, expressions in zip(ctx.arg_types, ctx.args, strict=True):
        for value, expression in zip(types, expressions, strict=True):
            if _is_api_text(value):
                ctx.api.fail(
                    "This text comes from the API and can be null or NaN, so the f-string can show "
                    '"None" or "nan". Normalize it first, e.g. with api_text() or normalize_display_text()',
                    expression,
                    code=API_TEXT,
                )
    return ctx.default_return_type


class ApiTextPlugin(Plugin):
    """Look at each call of ``str.format``."""

    def get_method_hook(self, fullname: str) -> Callable[[MethodContext], Type] | None:
        return _check_format if fullname == "builtins.str.format" else None


def plugin(_version: str) -> type[Plugin]:
    return ApiTextPlugin

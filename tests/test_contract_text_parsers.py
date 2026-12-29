"""Every function that reads a value from text stands any text, in little memory.

The functions are found by their name and signature: a function of a module in ``src`` whose name starts with
``parse_`` or ``_parse_`` and whose first parameter is text. So a new parser is tested with no edit. It may
return a value or raise ``ValueError``. Any other exception reaches the user as a traceback.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import tracemalloc
from collections.abc import Callable
from typing import Any

import pytest

import cja_auto_sdr

HOSTILE_TEXTS = (
    "",
    " ",
    "-",
    "--",
    ",",
    "\u00b2",  # str.isdigit() is true for a superscript two, and int() rejects it.
    "\u00b2d",
    "\u0663d",  # An Arabic three, which int() accepts.
    "nan",
    "inf",
    "1e999",
    "-1",
    "1-9999999",
    "9999999-1",
    "1-2-3",
    "1000000d",
    "99999999999999999999d",
    "99999999999999999999w",
    "99999999999999999999m",
    "9" * 5000,  # int() refuses more than 4300 digits.
    "9" * 5000 + "d",
    "1-" + "9" * 5000,
    "1," * 5000,
    "\x00",
    "\ud800",
    "((",
    "a=b=c",
    "[" * 5000,
    "[" * 200_000,  # json.loads() of each Python version gives up here.
)
MOST_MEMORY = 20_000_000
"""Bytes. json.loads() itself takes up to 7 MB for the open brackets, and a range that is expanded takes gigabytes."""

_OTHER_ARGUMENTS = {"int": 5, "Callable[[str], _NumberT]": int}
"""Annotation of a further parameter -> a value for it."""


def _parsers() -> dict[str, Callable[..., Any]]:
    found = {}
    for module_info in pkgutil.walk_packages(cja_auto_sdr.__path__, "cja_auto_sdr."):
        if module_info.name.endswith("__main__"):
            continue
        module = importlib.import_module(module_info.name)
        for name, function in vars(module).items():
            if not name.lstrip("_").startswith("parse_") or not inspect.isfunction(function):
                continue
            parameters = list(inspect.signature(function).parameters.values())
            if function.__module__ == module.__name__ and parameters and "str" in str(parameters[0].annotation):
                if "list" not in str(parameters[0].annotation):
                    found[f"{module.__name__.removeprefix('cja_auto_sdr.')}.{name}"] = function
    return found


PARSERS = _parsers()


def test_the_parsers_are_found():
    assert {"diff.snapshot.parse_retention_period", "cli.interactive._parse_multi_selection"} <= set(PARSERS)


@pytest.mark.parametrize("name", sorted(PARSERS))
def test_any_text_gives_a_value_or_a_value_error(name):
    function = PARSERS[name]
    others = []
    for parameter in list(inspect.signature(function).parameters.values())[1:]:
        if parameter.default is inspect.Parameter.empty:
            assert parameter.annotation in _OTHER_ARGUMENTS, (
                f"{name} needs a value for {parameter.name}: {parameter.annotation}. Add it to _OTHER_ARGUMENTS."
            )
            others.append(_OTHER_ARGUMENTS[parameter.annotation])
    problems = []
    for text in HOSTILE_TEXTS:
        shown = text if len(text) < 30 else f"{text[:20]}... ({len(text)} characters)"
        tracemalloc.start()
        try:
            function(text, *others)
        except ValueError:
            pass  # the right answer to a text that is not a value
        except Exception as error:
            problems.append(f"{shown!r} raises {error!r:.200}")
        finally:
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        if peak > MOST_MEMORY:
            problems.append(f"{shown!r} takes {peak // 1_000_000} MB. Check the ends of a range before you expand it.")
    assert not problems, f"{name}:\n" + "\n".join(problems)

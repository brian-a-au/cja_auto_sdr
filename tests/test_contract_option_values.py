"""No value of any option, and no value of any environment variable, makes a traceback.

A value is either used, or the run stops with an error (or prints a warning) that names
the option, so that the user knows what to change. All options and variables come from
the real parser and from its source.
"""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

import pytest

from cja_auto_sdr.cli import parser as parser_module
from tests.cli_lab import ACTIONS, Lab, home_argv, is_number, names_option, option_flag, sample
from tests.contract_harness import CliResult

NUMBERS = ("nan", "inf", "-1", "0", "9" * 25)
# str.isdigit() is true for a superscript two, and int() rejects it.
GARBAGE = ("", "((", "\u00b2")
EMPTY_PERIODS = ("0", "0d", "-1d")
# datetime has no date that long ago. It is fine to take it as "since ever".
LONG_PERIOD = "9999999d"
ZERO_DAYS_IS_FINE = {"org_report_keep_since": "zero days means every snapshot"}
"""Options for which a period of zero days has a meaning -> why."""

NEGATIVE_IS_FINE = {"explain_exit_code": "the text says that the code is unknown", "org_sample_seed": "any seed works"}
"""Numeric options for which -1 is a value like any other -> why."""

ANY_TEXT: dict[str, str] = {
    "diff_output": "a path",
    "git_dir": "a path",
    "git_message": "free text of a commit",
    "ignore_fields": "a field that no component has is a normal case",
    "notion_database_id": "Notion checks the ID, and the tests have no Notion",
    "notion_database_title": "free text",
    "org_exclude": "a pattern that matches nothing excludes nothing",
    "org_filter": "a pattern that matches nothing gives an empty list",
    "org_report_snapshot_org": "an ID that matches no stored report gives an empty list",
    "output": "a path",
    "output_dir": "a path",
    "run_summary_json": "a path",
    "snapshot_dir": "a path",
}
"""Options for which a wrong value cannot be told from a right one -> why."""

TYPED_NUMERIC = {dest for dest, action in ACTIONS.items() if is_number(action)}
# Some options take a number or a word, such as --workers auto. Their sample value is a number.
NUMERIC = sorted(
    TYPED_NUMERIC
    | {
        dest
        for dest, action in ACTIONS.items()
        if action.option_strings and dest not in ANY_TEXT and sample(action)[-1].isdecimal()
    }
)
TEXT = sorted(
    dest
    for dest, action in ACTIONS.items()
    if action.option_strings and action.nargs is None and not action.choices and dest not in TYPED_NUMERIC
)


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    return Lab(tmp_path_factory.mktemp("values"))


def test_no_option_takes_a_bare_int_or_float():
    """``float`` accepts nan and inf, and both types accept values that break the code later."""
    bare = [option_flag(action) for action in ACTIONS.values() if action.type in (int, float)]
    assert not bare, (
        f"{bare} use type=int or type=float. Use _min_int(), _min_float(), _bounded_float() or _finite_float() "
        "from cli/parser.py, so that argparse rejects a bad value and names the option."
    )


def _is_told(result: CliResult, action: argparse.Action, value: str) -> bool:
    """Return True when a message names the option or the bad value."""
    # An error may name the bad value instead, as "Could not resolve data view: 'x'" does.
    # The discovery commands print their errors on stdout in the table format.
    quoted = re.compile(rf"(?<![\w-]){re.escape(value)}(?!\w)")
    is_word = len(value) > 1 or not value.isascii()
    return any(
        names_option(text, action) or bool(is_word and quoted.search(text))
        for text in (result.stderr, *re.findall(r"^ERROR: .*", result.stdout, re.MULTILINE))
    )


def _problem(result: CliResult, action: argparse.Action, value: str, *, must_tell: bool) -> str | None:
    if result.escaped is not None or "Traceback (most recent call last)" in result.stderr:
        return f"value {value[:12]!r} makes a traceback:\n{result.describe()}"
    told = _is_told(result, action, value)
    if (must_tell or result.exit_code not in (0, 2, 3)) and not told:
        return f"value {value[:12]!r}: stderr does not name {option_flag(action)}:\n{result.describe()}"
    return None


@pytest.mark.parametrize("dest", NUMERIC)
def test_numbers_at_the_edge_of_the_range(dest, lab):
    """A number out of range gives an error that names the option. A number in range gives a normal run."""
    action = ACTIONS[dest]
    results = {value: lab.run((*home_argv(dest), option_flag(action), value)).result for value in NUMBERS}
    problems = [
        _problem(
            result, action, value, must_tell=value in ("nan", "inf") or (value == "-1" and dest not in NEGATIVE_IS_FINE)
        )
        for value, result in results.items()
    ]
    problems = [problem for problem in problems if problem]
    if dest in NEGATIVE_IS_FINE and _is_told(results["-1"], action, "-1"):
        problems.append("A message names -1 now. Remove the option from NEGATIVE_IS_FINE.")
    assert not problems, "\n\n".join(problems)


def _exception_for(action: argparse.Action, value: str) -> str | None:
    """Return the name of the table that would allow *value* without a message."""
    if value in ("0", "0d"):
        return "ZERO_DAYS_IS_FINE"
    if not value or value in EMPTY_PERIODS or (value == "((" and action.metavar == "PATTERN"):
        return None  # An empty value does nothing, and "((" is not a regular expression.
    return "ANY_TEXT"


@pytest.mark.parametrize("dest", TEXT)
def test_text_that_means_nothing(dest, lab):
    """A period, a pattern, a field or a name that means nothing is reported and never ignored."""
    action = ACTIONS[dest]
    tables = {name for name in ("ANY_TEXT", "ZERO_DAYS_IS_FINE") if dest in globals()[name]}
    problems, needed = [], set()
    for value in (*GARBAGE, *EMPTY_PERIODS, LONG_PERIOD) if action.metavar == "PERIOD" else GARBAGE:
        # The = form, because argparse reads a separate empty or dashed value differently.
        result = lab.run((*home_argv(dest), f"{option_flag(action)}={value}")).result
        table = _exception_for(action, value)
        problems.append(
            _problem(result, action, value, must_tell=value != LONG_PERIOD and (table is None or table not in tables))
        )
        if not _is_told(result, action, value):
            needed.add(table)
    problems = [problem for problem in problems if problem]
    problems += [f"A message names every wrong value now. Remove {dest} from {table}." for table in tables - needed]
    assert not problems, (
        f"{len(problems)} meaningless value(s) of {option_flag(action)} are accepted in silence or crash. Check the "
        "value before the first API call, and name the option in the message. If any text is a valid value, add the "
        "option to ANY_TEXT with the reason.\n\n" + "\n\n".join(problems)
    )


def test_the_exceptions_for_free_text_are_real_options():
    assert set(ANY_TEXT) <= set(TEXT), f"Remove from ANY_TEXT: {sorted(set(ANY_TEXT) - set(TEXT))}"
    assert set(ZERO_DAYS_IS_FINE) <= set(TEXT)
    assert set(NEGATIVE_IS_FINE) <= set(NUMERIC)


# ---------------------------------------------------------------------------
# Environment variables that set a default
# ---------------------------------------------------------------------------


def _variables_of_the_parser() -> dict[str, str]:
    """Environment variable -> dest of the option whose default it sets, read from the source of the parser."""
    tree = ast.parse(Path(parser_module.__file__).read_text(encoding="utf-8"))
    found = {}
    for call in ast.walk(tree):
        if not (
            isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "add_argument"
        ):
            continue
        flags = [
            item.value for item in call.args if isinstance(item, ast.Constant) and str(item.value).startswith("--")
        ]
        default = next((word.value for word in call.keywords if word.arg == "default"), None)
        if not flags or default is None:
            continue
        dest = next(dest for dest, action in ACTIONS.items() if flags[0] in action.option_strings)
        for node in ast.walk(default):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and re.fullmatch(r"[A-Z][A-Z_]+", node.value)
            ):
                source = ast.unparse(default)
                if f"environ.get('{node.value}'" in source or f"_safe_env_number('{node.value}'" in source:
                    found[node.value] = dest
    return found


def _must_not_be_silent(variable: str, value: str) -> bool:
    return value in ("((", "\u00b2") and VARIABLES[variable] not in ANY_TEXT


VARIABLES = _variables_of_the_parser()


def test_the_variables_of_the_parser_are_found():
    assert {"LOG_LEVEL", "LOG_FORMAT", "OUTPUT_DIR", "MAX_RETRIES", "CJA_PROFILE"} <= set(VARIABLES)


@pytest.mark.parametrize("variable", sorted(VARIABLES))
def test_environment_variables_with_any_value(variable, lab):
    """A bad value of a variable is replaced by the default, or the error names the variable.

    argparse does not check a default against the choices or the range of the option, so
    the code must do it. A word that means nothing is never replaced in silence.
    """
    problems = []
    report = ("dv_contract_one", "--format", "json")
    for value in (*NUMBERS, *GARBAGE, "60"):
        for command in (("--list-dataviews",), report):
            result = lab.run(command, env={variable: value}).result
            if result.escaped is not None:
                problems.append(f"{variable}={value} makes a traceback:\n{result.describe()}")
            elif (
                (result.exit_code != 0 or (command == report and _must_not_be_silent(variable, value)))
                and variable not in result.stderr
                and f"'{value}'" not in result.stderr
            ):
                problems.append(
                    f"{variable}={value} stops the run or is ignored, and stderr does not name it:\n{result.describe()}"
                )
    assert not problems, "\n\n".join(problems[:4])

"""Code that reads options uses names that the parser has, and reads them from the parsed result.

``getattr(args, "name", default)`` never fails, so a wrong name gives the default in every
run. A look into ``sys.argv`` misses aliases and abbreviations. Both are found here in the
source, without a run.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import cja_auto_sdr
from cja_auto_sdr import generator
from cja_auto_sdr.cli import agent_output
from tests.cli_lab import ACTIONS, PARSER

SRC = Path(cja_auto_sdr.__file__).parent
FILES = sorted(SRC.rglob("*.py"))


def _trees() -> list[tuple[str, ast.Module]]:
    return [(path.relative_to(SRC).as_posix(), ast.parse(path.read_text(encoding="utf-8"))) for path in FILES]


SET_BY_THE_CODE: dict[str, str] = {
    "options_given": "cli/parser.py: the options on the command line",
    "profile_given": "cli/parser.py: a default of the parser that the --profile action changes",
    "quiet_explicit": "cli/parser.py: --quiet before --agent-mode changes it",
}
"""Attributes of ``args`` that are not options -> the place that sets them."""

RAW_ARGUMENTS: dict[str, str] = {
    "__main__.py:_run": "the fast path runs before argparse is loaded",
    "cli/agent_output.py:_cli_option_specified": "the lookup that knows abbreviations of long names",
    "cli/execution.py:prepare_sdr_execution_context": "the order of the inventory options is not in the parsed result",
    "cli/option_resolution.py:explicit_long_option_dests": "a lookup that knows abbreviations of long names",
    "cli/parser.py:parse_known_args": "this is argparse itself",
    "core/credential_notices.py:_command_line_asks_for_json_logs": "a notice can come before argparse has run",
    "generator.py:_build_run_summary_payload": "the run summary records the command as it was typed",
    "generator.py:_cli_option_specified": "the lookup that knows abbreviations of long names",
    "generator.py:_cli_option_value": "the lookup that knows abbreviations of long names",
    "generator.py:_profile_flag_given": "a fallback for a namespace that the parser did not make",
}
"""``file:function`` that may read ``sys.argv`` -> why the parsed result is not enough."""

LONG_NAME_ONLY: dict[str, str] = {
    "--profile": "generator._profile_flag_given() looks for -p itself",
    "--quiet": "agent_output.py asks args.quiet_explicit first",
}
"""Options with a short name that are looked up by the long name -> why ``-x`` is not missed."""


def _is_args(node: ast.AST) -> bool:
    """Return True for the names by which the code calls the parsed command line."""
    return isinstance(node, ast.Name) and node.id == "args"


def _reads(tree: ast.AST) -> list[tuple[int, str]]:
    """Return the attributes of ``args`` in *tree*. An ``args: WorkerArgs`` is another class and is left out."""
    others = {
        id(node)
        for function in ast.walk(tree)
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
        for argument in function.args.args
        if argument.arg == "args"
        and argument.annotation is not None
        and "Namespace" not in ast.unparse(argument.annotation)
        for node in ast.walk(function)
    }
    found = []
    for node in ast.walk(tree):
        if id(node) in others:
            continue
        if isinstance(node, ast.Attribute) and _is_args(node.value):
            found.append((node.lineno, node.attr))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"getattr", "hasattr", "setattr"}
            and len(node.args) > 1
            and _is_args(node.args[0])
            and isinstance(node.args[1], ast.Constant)
        ):
            found.append((node.lineno, node.args[1].value))
    return found


def test_the_code_reads_only_options_that_exist():
    reads = [(f"{name}:{line}", attribute) for name, tree in _trees() for line, attribute in _reads(tree)]
    known = {*ACTIONS, *SET_BY_THE_CODE, "__class__", "__dict__"}
    problems = [f"{where}: args.{attribute}" for where, attribute in reads if attribute not in known]
    assert not problems, (
        "No option of the parser has these names, so the code always sees the default. Use the dest of the option in "
        "cli/parser.py. If the code sets the attribute itself, add it to SET_BY_THE_CODE:\n" + "\n".join(problems)
    )
    stale = sorted(set(SET_BY_THE_CODE) - {attribute for _, attribute in reads})
    assert not stale, f"Remove from SET_BY_THE_CODE: {stale}"


def _functions_with_raw_arguments() -> dict[str, int]:
    found: dict[str, int] = {}
    for name, tree in _trees():
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            # sys.argv[0] is the name of the program.
            program = {
                id(node.value)
                for node in ast.walk(function)
                if isinstance(node, ast.Subscript) and ast.unparse(node.slice) == "0"
            }
            conditions = {id(node.test) for node in ast.walk(function) if isinstance(node, ast.IfExp)}
            for node in ast.walk(function):
                if (
                    isinstance(node, ast.Attribute)
                    and ast.unparse(node) == "sys.argv"
                    and id(node) not in program | conditions
                ):
                    found.setdefault(f"{name}:{function.name}", node.lineno)
    return found


def test_no_new_code_reads_the_raw_command_line():
    """C098, C114, G069: a search in sys.argv missed ``-q``, ``-qy`` and ``--include-calc``."""
    found = _functions_with_raw_arguments()
    new = [f"{where} (line {line})" for where, line in found.items() if where not in RAW_ARGUMENTS]
    assert not new, (
        "sys.argv also holds aliases, abbreviations and groups of short options. Read the parsed value, or ask "
        "'dest in args.options_given'. If the code runs before argparse, add it to RAW_ARGUMENTS with the reason: "
        f"{new}"
    )
    assert set(RAW_ARGUMENTS) <= set(found), f"Remove from RAW_ARGUMENTS: {sorted(set(RAW_ARGUMENTS) - set(found))}"


def test_every_name_that_the_code_looks_for_on_the_command_line_is_right():
    """``_cli_option_specified("--name")`` never finds a name that does not exist, and it misses a short name."""
    problems, seen = [], set()
    for file, tree in _trees():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args or not isinstance(node.args[0], ast.Constant):
                continue
            if "_cli_option_specified" not in ast.unparse(node.func):
                continue
            name = node.args[0].value
            seen.add(name)
            action = PARSER._option_string_actions.get(name)
            if action is None:
                problems.append(f"{file}:{node.lineno}: {name} does not exist")
            elif name not in LONG_NAME_ONLY and any(not other.startswith("--") for other in action.option_strings):
                problems.append(f"{file}:{node.lineno}: {name} also has a short name. Use args.options_given")
    assert seen, "The name of the lookup function has changed. Correct this test."
    assert not problems, "\n".join(problems)
    assert set(LONG_NAME_ONLY) <= seen, f"Remove from LONG_NAME_ONLY: {sorted(set(LONG_NAME_ONLY) - seen)}"


_LONG_NAMES = [name for name in PARSER._option_string_actions if name.startswith("--")]


def _spellings(name: str) -> list[str]:
    """Return every abbreviation of *name* that argparse takes for this option, and the name itself."""
    return [
        name[:end]
        for end in range(3, len(name) + 1)
        if name[:end] == name
        or (
            name[:end] not in PARSER._option_string_actions
            and [found[1] for found in PARSER._get_option_tuples(name[:end])] == [name]
        )
    ]


@pytest.mark.parametrize("module", [generator, agent_output], ids=lambda module: module.__name__)
def test_the_lookup_on_the_command_line_knows_every_spelling(module):
    """The code asks "was it typed?" only to tell a typed default, such as ``--keep-last 0``, from no option.

    A run with another value cannot show a wrong answer, so the lookup itself is tested, for all options.
    """
    problems = []
    for name in _LONG_NAMES:
        for spelling in _spellings(name):
            for argv in ([spelling, "0"], [f"{spelling}=0"], ["dv_one", "--not-an-option", spelling, "0"]):
                if not module._cli_option_specified(name, argv=argv):
                    problems.append(f"{' '.join(argv)}: {name} is not found")
                if module is generator and generator._cli_option_value(name, argv=argv) != "0":
                    problems.append(f"{' '.join(argv)}: the value of {name} is not found")
    assert not problems, f"{len(problems)} spellings that argparse accepts are not found:\n" + "\n".join(problems[:20])


def test_every_option_is_read_somewhere():
    """An option that no code reads does nothing."""
    names: set[str] = set()
    for file, tree in _trees():
        if file in {"cli/parser.py", "cli/option_scope.py"}:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.add(node.value)
    unread = sorted(set(ACTIONS) - names - {"help", "version"})
    assert not unread, f"No code outside the parser and the option table reads these options: {unread}"

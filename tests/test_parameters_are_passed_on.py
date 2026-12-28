"""Guard: a function passes its own parameters on to the functions that accept them.

Past releases added a parameter with a default, e.g. ``quiet`` or ``metrics_only``, and forgot it in
one call. Nothing failed: the called function used its default, and the option that the user typed had
no effect there. mypy cannot see this, because a call without an optional argument is valid.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

SRC = Path(__file__).resolve().parents[1] / "src" / "cja_auto_sdr"
FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef

# (file, calling function, called function, parameter): why the call may leave it out.
EXCEPTIONS = {
    ("diff/commands.py", "handle_diff_snapshot_command", "create_snapshot", "include_segments"): (
        "the segments are fetched in their own step below, so that a failure there can be reported"
    ),
    ("generator.py", "_dispatch_post_validation_report_modes", "_resolve_command_output_format", "output_to_stdout"): (
        "--show-config always prints to stdout and says that --output is ignored"
    ),
    ("inventory/segments.py", "_parse_definition", "_reference_from_node", "depth"): (
        "the two functions count different things: nested definitions and nested reference nodes"
    ),
    ("org/snapshot_utils.py", "org_report_snapshot_search_dirs", "org_report_snapshot_dir_paths", "org_id"): (
        "this branch runs only when org_id is None"
    ),
    ("output/diff/common.py", "_join_changed_fields", "_format_diff_value", "max_len"): (
        "the limit is for the whole line here and for one value there"
    ),
}


class Definition(NamedTuple):
    positional: tuple[str, ...]
    optional: frozenset[str]


def _definition(function: FunctionNode) -> Definition:
    arguments = function.args
    positional = [arg.arg for arg in (*arguments.posonlyargs, *arguments.args)]
    optional = set(positional[len(positional) - len(arguments.defaults) :])
    optional |= {
        arg.arg for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True) if default is not None
    }
    return Definition(tuple(name for name in positional if name not in {"self", "cls"}), frozenset(optional))


def _called_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        # `path.resolve()` is not our resolve(). Skip a name that the types of Python have too.
        name = call.func.attr
        return None if any(hasattr(kind, name) for kind in (str, bytes, list, dict, set, Path)) else name
    return None


def find_dropped_parameters(source: Path) -> dict[tuple[str, str, str, str], int]:
    """Return {(file, caller, called function, parameter): line} for each parameter that is not passed on."""
    functions = [
        (path.relative_to(source).as_posix(), node)
        for path in sorted(source.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, FunctionNode)
    ]
    definitions = defaultdict(set)
    for _, function in functions:
        definitions[function.name].add(_definition(function))

    found = {}
    for file, function in functions:
        own = {arg.arg for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)}
        for call in ast.walk(function):
            if not isinstance(call, ast.Call):
                continue
            name = _called_name(call)
            # A name with several signatures is ambiguous. *args and **kwargs can hold anything.
            if name is None or name == function.name or len(definitions[name]) != 1:
                continue
            if any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):
                continue
            (called,) = definitions[name]
            passed = {*called.positional[: len(call.args)], *(keyword.arg for keyword in call.keywords)}
            for parameter in (called.optional & own) - passed:
                found[(file, function.name, name, parameter)] = call.lineno
    return found


def test_a_parameter_is_passed_on_to_each_function_that_takes_it():
    dropped = {key: line for key, line in find_dropped_parameters(SRC).items() if key not in EXCEPTIONS}
    report = "\n".join(
        f"  {file}:{line} {caller}() has `{parameter}` but calls {called}() without it"
        for (file, caller, called, parameter), line in sorted(dropped.items())
    )
    assert not dropped, (
        f"A parameter is not passed on:\n{report}\n"
        "The called function then uses its default, and the option of the user has no effect there. Pass the "
        "parameter. When the call is right as it is, rename one of the two parameters if they mean different "
        "things, or add the call to EXCEPTIONS in this file with the reason."
    )


def test_each_exception_is_still_needed():
    stale = EXCEPTIONS.keys() - find_dropped_parameters(SRC).keys()
    assert not stale, f"These calls pass the parameter now, or are gone. Remove them from EXCEPTIONS: {sorted(stale)}"


def test_the_search_sees_a_dropped_parameter(tmp_path):
    (tmp_path / "example.py").write_text(
        "def show(text, quiet=False): ...\n"
        "def good(quiet): show('a', quiet=quiet); show('a', quiet)\n"
        "def bad(quiet): show('a')\n",
        encoding="utf-8",
    )
    assert find_dropped_parameters(tmp_path) == {("example.py", "bad", "show", "quiet"): 3}

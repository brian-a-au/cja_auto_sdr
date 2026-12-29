"""The fast path of ``__main__.py`` does the same as the full parser, for each way to start the tool.

``--version``, ``--help`` and the other light options run without the generator, so the same answer
exists twice. Every line of ``COMMAND_LINES`` runs on both paths, as the installed script and as
``python -m cja_auto_sdr``, and the exit code and both streams must be equal. CI runs this file on every
supported Python version, because argparse differs between them.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import types
from collections.abc import Iterator
from unittest.mock import patch

import pytest

from cja_auto_sdr import __main__ as entry
from cja_auto_sdr import generator
from cja_auto_sdr.cli import parser as parser_module
from cja_auto_sdr.cli.standalone_policy import standalone_prevalidation_policy
from tests.cli_lab import ACTIONS, option_flag, sample

LIGHT_DESTS = ("help", "version", *entry._STANDALONE_FAST_PATH_MODE_NAMES.values())
"""The options that the fast path knows."""

STARTS = {
    "script": "/usr/local/bin/cja_auto_sdr",
    "script with dashes": "/usr/local/bin/cja-auto-sdr",
    "module": entry.__file__,
}


def _wrapper_options(dest: str) -> list[str]:
    """Return the options that a wrapper may add to a light option, all in one command line."""
    policy = standalone_prevalidation_policy(dest)
    names = sorted(policy.tolerated_fast_path_dests()) if policy else ["quiet", "log_format"]
    return [token for name in names if name in ACTIONS and name != dest for token in sample(ACTIONS[name])]


def _command_lines() -> Iterator[tuple[str, ...]]:
    for dest in LIGHT_DESTS:
        action = ACTIONS[dest]
        tokens = sample(action)
        flag = option_flag(action)
        yield tuple(tokens)
        for name in action.option_strings:
            if name != flag:
                yield (name, *tokens[1:])
        abbreviation = next(
            flag[:end]
            for end in range(3, len(flag) + 1)
            if {name for name in entry._fast_path_option_spec()[0] if name.startswith(flag[:end])} == {flag}
        )
        yield (abbreviation, *tokens[1:])
        yield (*tokens, *_wrapper_options(dest))
        yield (*_wrapper_options(dest), *tokens)
        yield ("dv_one", *tokens)
        yield (*tokens, "--not-an-option")
        # An ambiguous abbreviation. Python 3.11 rejects it before it looks at the options in front of it.
        yield (*tokens, "--v")
        yield (*tokens, "--run")
        if len(tokens) > 1:
            yield (f"{flag}={tokens[1]}",)
            yield (flag,)
            yield (flag, "((")
        else:
            yield (f"{flag}=1",)


COMMAND_LINES = list(dict.fromkeys(_command_lines()))


@contextlib.contextmanager
def _started_as(start: str, argv: tuple[str, ...], environment: dict[str, str] | None = None) -> Iterator[None]:
    """Make the process look as if *argv* had been typed after the script, or after ``python -m``."""
    main_module = types.ModuleType("__main__")
    main_module.__spec__ = importlib.util.find_spec("cja_auto_sdr.__main__") if start == "module" else None
    with (
        patch.object(sys, "argv", [STARTS[start], *argv]),
        patch.dict(sys.modules, {"__main__": main_module}),
        patch.dict("os.environ", {"COLUMNS": "80", "NO_COLOR": "1", **(environment or {})}),
    ):
        yield


def _outcome(function, start: str, argv: tuple[str, ...]) -> tuple[object, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code: object = 0
    with _started_as(start, argv), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            function()
        except SystemExit as exit_:
            code = exit_.code or 0
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("start", STARTS)
@pytest.mark.parametrize("dest", LIGHT_DESTS)
def test_the_fast_path_does_the_same_as_the_full_parser(dest, start):
    problems = []
    names = set(ACTIONS[dest].option_strings)
    for argv in COMMAND_LINES:
        if not any(token.split("=")[0] in names or option_flag(ACTIONS[dest]).startswith(token) for token in argv):
            continue
        fast, full = _outcome(entry._run, start, argv), _outcome(generator.main, start, argv)
        if fast != full:
            different = [
                name for name, one, two in zip(("exit code", "stdout", "stderr"), fast, full, strict=True) if one != two
            ]
            problems.append(f"{' '.join(argv)}: {different}\n  fast: {str(fast)[:400]}\n  full: {str(full)[:400]}")
    assert not problems, "__main__.py answers differently than generator.main():\n" + "\n".join(problems)


@pytest.mark.parametrize("dest", ["help", "version"])
def test_what_follows_help_or_version_does_not_matter(dest):
    """argparse stops there. In Python 3.11 it looks for ambiguous options first, so "--version --v" was an error."""
    for name in ACTIONS[dest].option_strings:
        expected = _outcome(generator.main, "script", (name,))
        assert expected[0] == 0, expected
        for rest in ("--v", "--run", "--not-an-option", "--format=nothing"):
            for function in (entry._run, generator.main):
                assert _outcome(function, "script", (name, rest)) == expected, f"{name} {rest}"


@pytest.mark.parametrize("dest", LIGHT_DESTS)
def test_the_usual_form_takes_the_fast_path(dest):
    """Without this, the comparison could run the full parser twice."""
    assert entry._resolve_fast_path_request(["cja_auto_sdr", *sample(ACTIONS[dest])]) is not None


@pytest.mark.parametrize("start", STARTS)
def test_messages_name_the_command_that_was_typed(start):
    """A user can copy the name from the usage text. ``__main__.py`` is no command."""
    name = {"module": "-m cja_auto_sdr"}.get(start, STARTS[start].rsplit("/", 1)[-1])
    for argv in (("--version",), ("--help",), ("--not-an-option",)):
        _, stdout, stderr = _outcome(generator.main, start, argv)
        first = (stdout or stderr).splitlines()[0]
        assert name in first, f"{argv[0]} shows {first!r}, and the command is {name!r}"
        assert "__main__.py" not in first


class _Completes(BaseException):
    """Raised at the point where argcomplete answers the shell."""


@pytest.mark.parametrize("dest", LIGHT_DESTS)
def test_tab_completion_reaches_argcomplete(dest, monkeypatch):
    """The shell runs the tool to complete a word. An answer of the fast path would show up as a suggestion."""

    def _complete(_parser: object) -> None:
        raise _Completes

    monkeypatch.setattr(parser_module, "_ARGCOMPLETE_AVAILABLE", True)
    monkeypatch.setattr(parser_module, "argcomplete", types.SimpleNamespace(autocomplete=_complete), raising=False)
    out = io.StringIO()
    with (
        _started_as("script", tuple(sample(ACTIONS[dest])), {"_ARGCOMPLETE": "1"}),
        contextlib.redirect_stdout(out),
        pytest.raises(_Completes),
    ):
        entry._run()
    assert not out.getvalue()

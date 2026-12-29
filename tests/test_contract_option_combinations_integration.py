"""Rules for two options, or two values, that meet in one command line.

Each rule runs for every command of ``MODES`` that takes the options, so a new command is judged with no edit.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest

from cja_auto_sdr.cli.option_scope import OPTION_COMMANDS
from tests.cli_lab import (
    ACTIONS,
    MODES,
    Lab,
    base_argv,
    command_of,
    names_option,
    option_flag,
    sample,
    validate,
)
from tests.contract_harness import DV_ID, Mode

MODE_IDS = [mode.name for mode in MODES]

ONLY_A_DIALOG = {"profile_add": "the command has no other way to get the values, and the tests give it no terminal"}
"""Commands that ask questions also with ``--agent-mode`` -> why."""

_RANGE = "the range of the number is checked for every command, as argparse does for the other numbers"
SAME_RANGE_EVERYWHERE = {"workers": _RANGE, "cache_size": _RANGE, "cache_ttl": _RANGE}
"""Options whose value is checked before their command -> why."""


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    return Lab(tmp_path_factory.mktemp("combinations"))


# ---------------------------------------------------------------------------
# The same value twice
# ---------------------------------------------------------------------------


def _with_the_id_twice(mode: Mode) -> tuple[str, ...]:
    at = mode.argv.index(DV_ID)
    return (*mode.argv[: at + 1], DV_ID, *mode.argv[at + 1 :])


@pytest.mark.parametrize("mode", [mode for mode in MODES if DV_ID in mode.argv], ids=lambda mode: mode.name)
def test_the_same_data_view_twice_counts_once(mode, lab):
    """A repeated ID gives the result of one ID, or the run stops. Either way a message says so."""
    once, twice = lab.baseline(mode.argv), lab.run(_with_the_id_twice(mode))
    result = twice.result
    assert result.escaped is None, result.describe()
    if result.exit_code == 1 and once.result.exit_code != 1:
        assert "exactly" in result.stderr, f"The error does not say how many IDs are allowed.\n{result.describe()}"
        return
    kinds = ("exit", "request", "file", "commit")
    changed = lab.lasting_changes(mode.argv, _with_the_id_twice(mode), ignore=lambda fact: fact[0] not in kinds)
    assert not changed, (
        f"The second {DV_ID} changes the result: {sorted(changed)[:5]}. Remove repeated IDs with dict.fromkeys(), and "
        f"print a warning.\n{result.describe()}"
    )
    told = re.search(r"(?i)duplicat|more than once|has no effect", f"{result.stderr}\n{result.stdout}")
    assert told, f"No message says that the ID was given twice.\n{result.describe()}"


# ---------------------------------------------------------------------------
# Two options for one stream
# ---------------------------------------------------------------------------


def _is_json(text: str) -> bool:
    """Return True for one JSON document, or for one document on each line."""
    try:
        json.loads(text)
    except ValueError:
        try:
            return bool([json.loads(line) for line in text.splitlines()])
        except ValueError:
            return False
    return True


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
def test_two_reports_for_stdout_stay_readable_or_are_rejected(mode, lab):
    """``--run-summary-json -`` takes stdout. A JSON result of the command must then be alone on stderr."""
    summary = ACTIONS["run_summary_json"]
    starts = [mode.argv]
    if command_of(mode) in OPTION_COMMANDS["format"] and "--format" not in mode.argv:
        starts.append((*mode.argv, *sample(ACTIONS["format"], "json")))
    for start in starts:
        before = lab.baseline(start).result
        result = lab.run((*start, option_flag(summary), "-")).result
        if result.exit_code == 1 and before.exit_code != 1:
            assert names_option(result.stderr, summary), result.describe()
            continue
        document = json.loads(result.stdout)
        assert "summary_version" in document, f"stdout holds something else than the summary.\n{result.describe()}"
        if before.stdout.strip() and _is_json(before.stdout):
            assert _is_json(result.stderr), (
                f"{' '.join(start)} writes JSON on stdout. With {option_flag(summary)} - it goes to stderr, mixed with "
                "other lines, so no program can read it. Reject the pair in _validate_semantic_flag_relationships() "
                f"in generator.py.\n{result.describe()}"
            )


# ---------------------------------------------------------------------------
# --show-only
# ---------------------------------------------------------------------------


def _changes(node: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Yield the section and the change type of every row in a JSON report."""
    if isinstance(node, dict):
        if isinstance(node.get("change_type"), str):
            yield path, node["change_type"]
        for name, value in node.items():
            yield from _changes(value, f"{path}/{name}")
    elif isinstance(node, list):
        for item in node:
            yield from _changes(item, path)


@pytest.mark.parametrize(
    "mode", [mode for mode in MODES if command_of(mode) in OPTION_COMMANDS["show_only"]], ids=lambda mode: mode.name
)
def test_a_filter_for_changes_holds_in_every_section(mode, lab):
    """``--show-only`` filters metrics, dimensions and every inventory, also one that is added later."""
    argv = (*mode.argv, "--format", "json")
    for dest in ("include_segments_inventory", "include_calculated_metrics"):
        if (
            command_of(mode) in OPTION_COMMANDS[dest]
            and not validate(lab.workspace.expand((*argv, *sample(ACTIONS[dest])))).rejected
        ):
            argv = (*argv, *sample(ACTIONS[dest]))

    def _report(*options: str) -> set[tuple[str, str]]:
        result = lab.run((*argv, "--output", "-", *options)).result
        assert result.escaped is None and result.exit_code in (0, 2), result.describe()
        return set(_changes(json.loads(result.stdout)))

    everything = _report()
    types = {change for _, change in everything}
    assert types, "The two states do not differ, so this test shows nothing."
    for change in sorted(types):
        shown = _report("--show-only", change)
        assert shown == {(section, found) for section, found in everything if found == change}, (
            f"--show-only {change} shows {sorted(shown)}. The full report has {sorted(everything)}. "
            "Filter every list of DiffResult in diff/comparator.py."
        )


# ---------------------------------------------------------------------------
# --agent-mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", [*MODE_IDS, "interactive", "profile_add"])
def test_a_program_is_never_asked_a_question(name, lab):
    """No person can answer in a run with ``--agent-mode``."""
    argv = {
        "interactive": ("--interactive",),
        "profile_add": ("--profile-add", "new"),
        **{mode.name: mode.argv for mode in MODES},
    }[name]
    questions = []

    def _ask(prompt: str = "") -> str:
        questions.append(prompt)
        raise EOFError

    starts = [argv] if name in ("interactive", "profile_add") else [argv, (*argv, "--interactive")]
    with patch("builtins.input", _ask), patch("getpass.getpass", _ask):
        for start in starts:
            result = lab.run((*start, "--agent-mode")).result
            assert result.escaped is None, result.describe()
    assert bool(questions) == (name in ONLY_A_DIALOG), (
        f"{' '.join(starts[-1])} --agent-mode asks {questions}. Reject the pair in "
        "_validate_semantic_flag_relationships() in generator.py."
        if questions
        else f"{name} asks nothing now. Remove it from ONLY_A_DIALOG."
    )


# ---------------------------------------------------------------------------
# Texts that name the choices
# ---------------------------------------------------------------------------


def _choices_named_as_supported(text: str) -> set[str]:
    """Return the values of ``--format`` that a message lists as supported."""
    found = set()
    for sentence in re.findall(r"\(supported: ([^)]*)\)|only supported (?:for|with) ([^;.]*)", text):
        found |= set(re.findall(r"[a-z]+", " ".join(sentence))) & set(ACTIONS["format"].choices)
    return found


@pytest.mark.parametrize("target", [(), ("--output", "-")], ids=["", "stdout"])
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
def test_a_message_names_the_formats_that_work(mode, target, lab):
    """A message such as "only supported with --format json" lists the formats that give no such message."""
    command = command_of(mode)
    if command not in OPTION_COMMANDS["format"] or "--format" in mode.argv:
        pytest.skip("the command has no choice of formats")
    if target and command not in OPTION_COMMANDS["output"]:
        pytest.skip("the command does not use --output")
    named: dict[str, set[str]] = {}
    works = set()
    for choice in ACTIONS["format"].choices:
        result = lab.run((*mode.argv, "--format", choice, *target)).result
        found = _choices_named_as_supported(result.stderr)
        if found:
            named[choice] = found
        elif result.exit_code != 1:
            works.add(choice)
    problems = [
        f"--format {choice}: the message names {sorted(found)}" for choice, found in named.items() if found != works
    ]
    assert not problems, f"These formats work: {sorted(works)}.\n" + "\n".join(problems)


# ---------------------------------------------------------------------------
# A wrong value in a wrong command
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
def test_the_wrong_command_is_told_before_the_wrong_value(mode, lab):
    """A user who corrects the value of an option must not learn afterwards that the command does not use it."""
    command, argv = command_of(mode), lab.workspace.expand(base_argv(mode))
    problems = {}
    for dest, action in ACTIONS.items():
        commands = OPTION_COMMANDS.get(dest)
        if commands is None or command in commands or not action.option_strings or action.nargs is not None:
            continue
        value = "((" if action.type is None and not action.choices else "0"
        verdict = validate((*argv, f"{option_flag(action)}={value}"))
        if verdict.exit_code in (None, 2):
            continue  # A warning, or argparse. It checks the value before the code knows the command.
        good = validate((*argv, *sample(action)))
        if verdict.stderr.replace(value, "?") != good.stderr.replace(sample(action)[-1], "?"):
            problems[dest] = f"{option_flag(action)}={value}: {verdict.stderr.strip()[-200:]}"
    new = [problem for dest, problem in problems.items() if dest not in SAME_RANGE_EVERYWHERE]
    assert not new, (
        f"{command!r} does not use these options, and the error is about the value. Check the command first, with "
        "_validate_mode_scoped_option() in generator.py:\n" + "\n".join(new)
    )
    if command == "validate_config":  # This command uses none of the options in the table.
        assert set(SAME_RANGE_EVERYWHERE) <= set(problems), "Remove an option from SAME_RANGE_EVERYWHERE."

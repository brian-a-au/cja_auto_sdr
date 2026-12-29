"""Every option does something in every command, or the user is told that it does not.

``cli/option_scope.py`` says which command uses which option. These tests do not believe
the table: they run every command of ``MODES`` in ``tests/contract_harness.py`` with and
without each option of the real parser and compare what happened (exit code, both streams,
requests to the API, and every line of every file).

* An option that a command uses must change something, or a message must name it.
* An option that a command does not use must be named, and must change nothing.

So a new option, a new choice, a new command or a wrong entry in the table fails here
until the code uses the option or says that it does not.
"""

from __future__ import annotations

import argparse
import json
import re
from functools import cache
from pathlib import Path

import pytest

from cja_auto_sdr import generator
from cja_auto_sdr.cli.option_scope import _COMMAND_FLAGS, _PREVIEWS, OPTION_COMMANDS, OPTION_NEEDS, SHARED_OPTIONS
from cja_auto_sdr.cli.standalone_policy import standalone_prevalidation_policy
from tests.cli_lab import (
    ACTIONS,
    MODES,
    PARSER,
    SAMPLE_VALUES,
    Lab,
    Mode,
    Outcome,
    accepted_together,
    base_argv,
    command_of,
    home_argv,
    names_option,
    option_flag,
    sample,
    with_companions,
)
from tests.contract_harness import CliResult

MODE_IDS = [mode.name for mode in MODES]

_ONE_DATA_VIEW = "it is for several data views, and the command line of the test has one"

NO_VISIBLE_EFFECT: dict[str, tuple[frozenset[str] | None, str]] = {
    "allow_partial": (None, "it needs an API that answers only in part"),
    "batch": (frozenset({"quality_report"}), _ONE_DATA_VIEW),
    "cache_ttl": (None, "no time passes in a test"),
    "circuit_timeout": (None, "no time passes in a test"),
    "continue_on_error": (
        frozenset({"sdr", "inventory_only", "quality_report", "org_report"}),
        "no data view of the tests fails, and in an org report it is for --format notion only",
    ),
    "dry_run": (frozenset({"notion_repair_database"}), "the database of the tests needs no repair"),
    "fail_on_quality=CRITICAL": (None, "the organization of the tests has no critical issue"),
    "format=excel": (frozenset({"sdr", "batch", "inventory_only"}), "it is the default of these commands"),
    "format=console": (None, "it is the default of every command that has it"),
    "color_theme": (None, "the output of a test has no colors"),
    "org_cluster_method": (None, "two data views give the same clusters with every method"),
    "org_lock_stale_threshold": (None, "no other run holds the lock"),
    "org_memory_limit": (None, "the organization of the tests is small"),
    "org_memory_warning": (None, "the organization of the tests is small"),
    "org_sample_stratified": (None, "both data views of the tests are in the same group"),
    "workers": (frozenset({"sdr", "inventory_only"}), _ONE_DATA_VIEW),
}
"""Option, or ``option=choice`` -> (commands or ``None`` for all, why a run cannot show the effect)."""


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    return Lab(tmp_path_factory.mktemp("effects"))


def _choices(dest: str) -> list[str | None]:
    action = ACTIONS[dest]
    return [str(item) for item in action.choices if item != action.default] if action.choices else [None]


def _exception(dest: str, choice: str | None, command: str) -> bool:
    for key in (dest, f"{dest}={choice}"):
        if key in NO_VISIBLE_EFFECT:
            commands = NO_VISIBLE_EFFECT[key][0]
            if commands is None or command in commands:
                return True
    return False


def _is_typed(argv: tuple[str, ...], dest: str) -> bool:
    return any(token.split("=")[0] in ACTIONS[dest].option_strings for token in argv)


def _without_echo(effect: frozenset, action: argparse.Action) -> frozenset:
    """Drop the lines on stdout that only repeat the option, such as "--include-all-inventory enabled"."""
    lines = {fact for fact in effect if fact[0] == "stdout"}
    echo = {fact for fact in lines if names_option(fact[-1], action)}
    if echo and echo == lines:
        return frozenset(fact for fact in effect if fact[0] not in ("stdout", "order of stdout"))
    return effect


def _effect(lab: Lab, mode: Mode, dest: str, choice: str | None) -> tuple[bool, Outcome]:
    """Run *mode* with the option. Return whether something changes or a message names the option, and the run.

    An option may matter only for a report in a file, so the JSON report is tried when the console shows nothing.
    """
    action = ACTIONS[dest]
    lines = [mode.argv if dest == "format" else base_argv(mode)]
    if dest != "format" and not _is_typed(lines[0], "format") and command_of(mode) in OPTION_COMMANDS["format"]:
        lines.append((*lines[0], "--format", "json"))
    for line in lines:
        start = with_companions(line, dest)
        before = lab.baseline(start).result
        after, effect = lab.effect(start, sample(action, choice))
        told = names_option(after.result.stderr, action) and not names_option(before.stderr, action)
        if _without_echo(effect, action) or told or after.result.escaped is not None:
            return True, after
    return False, after


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_an_option_that_the_command_uses_has_an_effect(mode, lab):
    """An option that the table gives to a command must change the outcome, or a message must name it."""
    command, argv = command_of(mode), base_argv(mode)
    problems = []
    for dest, action in ACTIONS.items():
        if dest == command or command not in OPTION_COMMANDS.get(dest, ()):
            continue
        if _is_typed(argv if dest != "format" else mode.argv, dest):
            continue
        for choice in _choices(dest):
            found, last = _effect(lab, mode, dest, choice)
            where = f"{option_flag(action)} {choice or ''}".strip()
            if last.result.escaped is not None:
                problems.append(f"{where}: traceback\n{last.result.describe()}")
            elif not found and not _exception(dest, choice, command):
                problems.append(
                    f"{where}: nothing changes and no message names it. The command "
                    f"{'reads' if dest in last.reads else 'never reads'} the option.\n    $ {last.result.command}"
                )
    assert not problems, (
        f"{len(problems)} option(s) are ignored in silence by {command!r}. Use the option in the command. If the "
        "command does not use it, correct OPTION_COMMANDS or OPTION_NEEDS in cli/option_scope.py, and a warning then "
        "names it. If the effect cannot be seen in a test, add it to NO_VISIBLE_EFFECT with the reason.\n"
        + "\n".join(problems)
    )


def test_the_exceptions_are_still_needed(lab):
    """An exception whose option now has a visible effect in each of its commands is out of date."""
    stale = []
    for key, (commands, _reason) in NO_VISIBLE_EFFECT.items():
        dest, _, chosen = key.partition("=")
        needed = False
        for mode in MODES:
            command = command_of(mode)
            if needed or command not in OPTION_COMMANDS[dest] or (commands is not None and command not in commands):
                continue
            for choice in [chosen] if chosen else _choices(dest):
                needed = needed or not _effect(lab, mode, dest, choice)[0]
        if not needed:
            stale.append(key)
    assert not stale, f"These options have a visible effect now. Remove them from NO_VISIBLE_EFFECT: {stale}"


def _without(words: list[str], dest: str) -> list[str]:
    tokens = sample(ACTIONS[dest])
    at = words.index(tokens[0])
    return [*words[:at], *words[at + len(tokens) :]]


def _run_with_all(lab: Lab, argv: tuple[str, ...], command: str, dests: list[str]) -> list[str]:
    """Run *argv* with all of *dests* that the validation accepts together, and return the problems."""
    problems = []
    files = [lab.workspace.expand([word])[0] for word in argv]
    options = {dest: [lab.workspace.expand([word])[0] for word in sample(ACTIONS[dest])] for dest in dests}
    names, rejected = accepted_together(files, options)
    for dest, verdict in rejected.items():
        if not names_option(verdict.stderr, ACTIONS[dest]) and option_flag(ACTIONS[command]) not in verdict.stderr:
            problems.append(f"the rejection of {option_flag(ACTIONS[dest])} names no option\n{verdict.describe()}")
    # A positional argument works at any place.
    accepted = [token for name in names for token in options[name]]
    typed = [dest for dest in dests if any(word.split("=")[0] == option_flag(ACTIONS[dest]) for word in accepted)]
    after = lab.run((*argv, *accepted))
    while after.result.exit_code:
        # Some checks come after the warning. An error that names the option is as good.
        errors = "\n".join(re.findall(r"^ERROR.*", after.result.stderr, re.MULTILINE))
        named = [dest for dest in typed if names_option(errors, ACTIONS[dest])]
        if not named:
            break
        for dest in named:
            accepted = _without(accepted, dest)
            typed.remove(dest)
        after = lab.run((*argv, *accepted))
    together = (*argv, *accepted)
    if after.result.escaped is not None:
        return [*problems, f"traceback\n{after.result.describe()}"]
    silent = [option_flag(ACTIONS[dest]) for dest in typed if not names_option(after.result.stderr, ACTIONS[dest])]
    if silent:
        problems.append(f"no message names {', '.join(silent)}\n{after.result.describe()}")
    # A JSON report repeats the settings of the run.
    settings = {f'"{name}": ' for dest in typed for name in (dest, dest.removeprefix("org_"))}

    def _repeats(fact: tuple[str, ...]) -> bool:
        return fact[0] == "stderr" or (fact[0] == "file" and fact[-1].startswith(tuple(settings)))

    changed = lab.lasting_changes(argv, together, ignore=_repeats)
    if changed:
        guilty = [
            option_flag(ACTIONS[dest])
            for dest in typed
            if lab.lasting_changes(argv, (*argv, *sample(ACTIONS[dest])), ignore=_repeats)
        ]
        problems.append(
            f"the message says that they have no effect, but {guilty or 'their combination'} changes "
            f"{sorted(changed)[:4]}"
        )
    return problems


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_an_option_of_another_command_is_named_and_changes_nothing(mode, lab):
    """All options that the command does not use together: each one is named, and the outcome stays the same."""
    command, argv = command_of(mode), base_argv(mode)
    previews = _PREVIEWS.get(command, frozenset())
    policy = standalone_prevalidation_policy(mode.run_mode)
    # cli/standalone_policy.py: options that wrappers may add to every call.
    tolerated = policy.tolerated_fast_path_dests() if policy else frozenset()
    unused = [
        dest
        for dest, commands in OPTION_COMMANDS.items()
        if command not in commands
        and not commands & previews
        and dest not in tolerated
        and dest not in _COMMAND_FLAGS
        and dest != command
        and not _is_typed(argv, dest)
    ]
    problems = _run_with_all(lab, argv, command, unused)
    assert not problems, (
        f"Options that OPTION_COMMANDS in cli/option_scope.py does not give to {command!r}: " + "\n".join(problems)
    )


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_an_option_without_its_companion_is_named_and_changes_nothing(mode, lab):
    """OPTION_NEEDS: for example --cache-size does nothing without --enable-cache."""
    command, argv = command_of(mode), base_argv(mode)
    alone = [
        dest
        for dest in OPTION_NEEDS
        if command in OPTION_COMMANDS[dest] and not _is_typed(argv, dest) and with_companions(argv, dest) != argv
    ]
    problems = _run_with_all(lab, argv, command, alone)
    assert not problems, f"OPTION_NEEDS in cli/option_scope.py is wrong for {command!r}: " + "\n".join(problems)


# ---------------------------------------------------------------------------
# --output with every format
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
@pytest.mark.parametrize("target", ["-", "option_file.out"])
def test_output_works_with_every_format_or_is_named(mode, target, lab):
    """``--output`` moves the report for each value of ``--format``, or a message says that it does not."""
    command = command_of(mode)
    argv = mode.argv
    if command not in OPTION_COMMANDS["output"] or _is_typed(argv, "output"):
        pytest.skip("the command does not use --output, and the other tests check the warning")
    # The first choice stands for no --format at all.
    choices = [None] if _is_typed(argv, "format") else [None, *_choices("format")]
    problems = []
    for choice in choices:
        start = (*argv, *(sample(ACTIONS["format"], choice) if choice else ()))
        after = lab.baseline((*start, "--output", target))
        # With "-" the report belongs on stdout, so a file means that the option was not followed.
        files = [name for name in after.result.written if not name.startswith("logs")]
        ignored = bool(files) if target == "-" else not any(Path(target).stem in name for name in files)
        if after.result.escaped is not None or (ignored and not names_option(after.result.stderr, ACTIONS["output"])):
            # An exit code of 1 without --output: the command rejects this format.
            if lab.baseline(start).result.exit_code != 1:
                problems.append(after.result.describe())
    assert not problems, "--output is ignored in silence, or crashes:\n" + "\n\n".join(problems)


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_a_group_of_formats_writes_each_format_of_the_group(mode, lab):
    """``--format reports`` writes the files that ``--format excel`` and ``--format markdown`` write."""
    if command_of(mode) not in OPTION_COMMANDS["format"] or _is_typed(mode.argv, "format"):
        pytest.skip("the command has no choice of formats")

    def written(choice: str) -> CliResult:
        return lab.baseline((*mode.argv, *sample(ACTIONS["format"], choice))).result

    def kinds(result: CliResult) -> set[str]:
        return {Path(name).suffix for name in result.written if not name.startswith("logs")}

    problems = []
    for group in _choices("format"):
        members = generator._resolve_requested_output_formats(group) - {group}
        if not members:
            continue
        result = written(group)
        if command_of(mode) == "inventory_summary" and names_option(result.stderr, ACTIONS["format"]):
            continue  # It takes one format, and the message says that a group is not supported.
        missing = set().union(*(kinds(written(member)) for member in members)) - kinds(result)
        if missing:
            problems.append(f"--format {group} writes no {sorted(missing)} file, and {sorted(members)} do")
    assert not problems, (
        "Compare with _resolve_requested_output_formats(args.format), never with args.format itself:\n"
        + "\n".join(problems)
    )


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_other_file_options_work_with_every_format(mode, lab):
    """An option that names a file has an effect with each format and with ``--output -``, or a message names it."""
    command = command_of(mode)
    if command not in OPTION_COMMANDS["output"] or _is_typed(mode.argv, "output") or _is_typed(mode.argv, "format"):
        pytest.skip("the command has no report on stdout")
    starts = [(*mode.argv, *sample(ACTIONS["format"], choice)) for choice in _choices("format")]
    starts.append((*mode.argv, "--format", "json", "--output", "-"))
    problems = []
    for dest, action in ACTIONS.items():
        if (
            action.metavar in ("FILE", "PATH")
            and dest not in ("output", *_COMMAND_FLAGS)
            and command in OPTION_COMMANDS.get(dest, ())
            and not _exception(dest, None, command)
        ):
            # An option with a value of its own reads a file. Only a written file depends on the format.
            for start in starts if dest not in SAMPLE_VALUES else starts[-1:]:
                line = with_companions(start, dest)
                if lab.baseline(line).result.exit_code == 1:
                    continue  # The command rejects this format.
                after, effect = lab.effect(line, sample(action))
                if after.result.escaped is not None or (not effect and not names_option(after.result.stderr, action)):
                    problems.append(f"{option_flag(action)}\n{after.result.describe()}")
    assert not problems, "These options for a file are ignored in silence:\n" + "\n\n".join(problems)


# ---------------------------------------------------------------------------
# Every spelling of an option
# ---------------------------------------------------------------------------


@cache
def _shortest_abbreviation(dest: str) -> str | None:
    """Return the shortest prefix that argparse accepts for the option, or ``None``."""
    name = option_flag(ACTIONS[dest])
    for end in range(3, len(name)):
        if {found[0].dest for found in PARSER._get_option_tuples(name[:end])} == {dest}:
            return name[:end]
    return None


def _shows_the_command(fact: tuple[str, ...]) -> bool:
    """The run summary holds the command line as it was typed."""
    return '"--' in fact[-1] or '"-' in fact[-1]


def _differences(lab: Lab, argv: tuple[str, ...], dest: str, spellings: list[str]) -> list[str]:
    action = ACTIONS[dest]
    tokens = sample(action)
    problems = []
    for name in spellings:
        other = (*argv, tokens[0].replace(option_flag(action), name, 1), *tokens[1:])
        changed = lab.lasting_changes((*argv, *tokens), other, ignore=_shows_the_command)
        if changed:
            problems.append(f"{name} and {tokens[0]} differ in {sorted(changed)[:5]}\n    $ {' '.join(argv)}")
    return problems


@pytest.mark.parametrize("dest", [dest for dest, action in ACTIONS.items() if action.option_strings])
def test_every_spelling_of_an_option_does_the_same(dest, lab):
    """argparse accepts aliases and abbreviations, so code that looks for one name in sys.argv is wrong."""
    names = [name for name in ACTIONS[dest].option_strings if name != option_flag(ACTIONS[dest])]
    short = _shortest_abbreviation(dest)
    argv = home_argv(dest)
    problems = _differences(lab, argv, dest, [*names, *([short] if short else [])])
    assert not problems, "Ask args.options_given or the parsed value, not sys.argv:\n" + "\n".join(problems)


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_short_options_work_in_every_command(mode, lab):
    """``-q`` and a group such as ``-qy`` do the same as the long names, also for options that all commands share."""
    argv = base_argv(mode)
    names = {
        dest: [option_flag(ACTIONS[dest]), next(name for name in ACTIONS[dest].option_strings if name[:2] != "--")]
        for dest in SHARED_OPTIONS
        if any(name[:2] != "--" for name in ACTIONS[dest].option_strings) and not _is_typed(argv, dest)
    }
    tokens = {dest: sample(ACTIONS[dest]) for dest in names}
    # --quiet hides what the others change, and --help and --version end the run.
    together, _ = accepted_together(
        lab.workspace.expand(argv), {dest: tokens[dest] for dest in names if dest not in ("quiet", "help", "version")}
    )
    long, short = (
        (*argv, *(word for dest in together for word in (names[dest][at], *tokens[dest][1:]))) for at in (0, 1)
    )
    alone = [dest for dest in names if dest not in together]
    if lab.lasting_changes(long, short, ignore=_shows_the_command):
        alone = list(names)
    problems = [problem for dest in alone for problem in _differences(lab, argv, dest, [names[dest][1]])]
    if alone == list(names) and not problems:
        problems.append(f"{' '.join(short)} differs from {' '.join(long)}")
    changed = lab.lasting_changes((*argv, "--quiet", "--yes"), (*argv, "-qy"), ignore=_shows_the_command)
    if changed:
        problems.append(f"-qy differs from --quiet --yes in {sorted(changed)[:5]}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_a_rejected_shared_option_is_named(mode, lab):
    """C148: ``--watch --agent-mode`` was rejected with a message about ``--format``, which nobody had typed."""
    options = {dest: sample(ACTIONS[dest]) for dest in SHARED_OPTIONS if dest not in ("help", "version")}
    _, rejected = accepted_together(lab.workspace.expand(base_argv(mode)), options)
    problems = [
        f"{option_flag(ACTIONS[dest])}\n{verdict.describe()}"
        for dest, verdict in rejected.items()
        if not names_option(verdict.stderr, ACTIONS[dest])
    ]
    assert not problems, "The error does not name the option that causes it:\n" + "\n".join(problems)


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS, scope="module")
def test_json_log_format_holds_for_the_whole_log(mode, lab):
    """``--log-format json`` reaches the logger of every command."""
    outcome = lab.run((*base_argv(mode), "--log-format", "json"))
    wrong = []
    for path in lab.workspace.root.rglob("*.log"):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                json.loads(line)
            except ValueError:
                wrong.append(line)
    assert not wrong, f"Plain lines in the log of {outcome.result.argv}: {wrong[:5]}"

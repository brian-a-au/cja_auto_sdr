"""Every option has a decision for every command, and no two commands run as one in silence.

``cli/option_scope.py`` says which command uses which option. Here the table is compared
with the real parser, and every pair of command flags goes through the real validation.
``test_contract_option_effects_integration.py`` checks that the table tells the truth.
"""

from __future__ import annotations

import argparse

import pytest

from cja_auto_sdr import generator
from cja_auto_sdr.cli import option_scope
from cja_auto_sdr.cli.option_scope import (
    OPTION_COMMANDS,
    OPTION_NEEDS,
    OWN_WARNINGS,
    SHARED_OPTIONS,
    SINGLE_PURPOSE_COMMANDS,
)
from cja_auto_sdr.cli.standalone_policy import standalone_prevalidation_policy
from tests.cli_lab import ACTIONS, PARSER, is_number, names_option, option_flag, sample, validate

TABLE = "src/cja_auto_sdr/cli/option_scope.py"
_INFORMATIONAL = {"exit_codes", "explain_exit_code", "completion"}


def _selects_a_mode(dest: str) -> bool:
    """Return True when the option alone makes the CLI leave the default SDR mode."""
    if dest in {"help", "version", "data_views"}:
        return False
    return bool(generator._active_run_modes(PARSER.parse_args(sample(ACTIONS[dest]))))


COMMAND_DESTS = sorted({dest for dest in ACTIONS if _selects_a_mode(dest)} | {"quality_report"})


def test_every_option_has_a_decision():
    """An option that no table names would be dropped in silence by every command that does not read it."""
    known = set(OPTION_COMMANDS) | set(SHARED_OPTIONS) | option_scope._COMMAND_FLAGS
    missing = sorted(option_flag(ACTIONS[dest]) for dest in set(ACTIONS) - known)
    assert not missing, (
        f"No table in {TABLE} names {missing}. Add each one to OPTION_COMMANDS with the commands that use it. "
        "Every other command then warns that the option has no effect."
    )


def test_the_tables_name_only_real_options_and_commands():
    """A renamed option leaves a dead entry, and the new name then has no decision."""
    named = {*OPTION_COMMANDS, *SHARED_OPTIONS, *OPTION_NEEDS, *OWN_WARNINGS, *SINGLE_PURPOSE_COMMANDS}
    named |= option_scope._COMMAND_FLAGS
    named |= {need for needs in OPTION_NEEDS.values() for need in needs if "=" not in need}
    assert not named - set(ACTIONS), f"{TABLE} names options that the parser does not have: {named - set(ACTIONS)}"
    commands = set().union(*OPTION_COMMANDS.values(), *OWN_WARNINGS.values(), SINGLE_PURPOSE_COMMANDS)
    unknown = commands - option_scope._COMMAND_FLAGS - {"sdr", "batch"}
    assert not unknown, f"{TABLE} names commands that do not exist: {unknown}"


def test_no_option_is_in_two_tables():
    """A shared option never warns, so a list of commands for it would have no meaning."""
    both = set(SHARED_OPTIONS) & (set(OPTION_COMMANDS) | set(OPTION_NEEDS) | set(OWN_WARNINGS))
    assert not both, f"{sorted(both)} are in SHARED_OPTIONS and in another table of {TABLE}. Keep one entry."
    used_and_warned = {
        dest: sorted(commands & OPTION_COMMANDS.get(dest, frozenset())) for dest, commands in OWN_WARNINGS.items()
    }
    assert not any(used_and_warned.values()), (
        f"OWN_WARNINGS is for commands that do not use the option, but OPTION_COMMANDS says they do: {used_and_warned}"
    )


@pytest.mark.parametrize(
    "need",
    sorted({need for needs in OPTION_NEEDS.values() for need in needs if need in ACTIONS and is_number(ACTIONS[need])}),
)
def test_zero_is_a_value_of_a_companion(need):
    """``--fail-on-threshold`` works with ``--isolated-threshold 0``, so no warning may appear. 0 == False."""
    args = argparse.Namespace(**{need: 0})
    for further in OPTION_NEEDS.get(need, ()):
        setattr(args, further, True)
    assert option_scope._is_met(args, need), f"_is_met() in {TABLE} takes 0 for an option that was not given."


def test_every_command_flag_is_known_as_a_command():
    """``active_command()`` and the check of two commands work only for flags in ``_COMMAND_FLAGS``."""
    modifiers = {
        "profile_overwrite": "it changes --profile-import and is rejected without it",
        "inventory_only": "it changes what the SDR holds, and it has a command name of its own",
        "org_stats_only": "it changes --org-report and is rejected without it",
    }
    missing = set(COMMAND_DESTS) - option_scope._COMMAND_FLAGS - set(modifiers)
    assert not missing, (
        f"{sorted(missing)} select a run mode in generator._run_mode_checks(), but {TABLE} does not know them as "
        "commands. Add each one to _COMMAND_FLAGS, or to _COMMANDS_BY_RUN_MODE when its run mode has several commands."
    )
    extra = option_scope._COMMAND_FLAGS - set(COMMAND_DESTS) - set(modifiers)
    assert not extra, f"{sorted(extra)} are in _COMMAND_FLAGS, but they select no run mode."


@pytest.mark.parametrize("first", COMMAND_DESTS)
def test_two_commands_are_never_run_as_one_in_silence(first):
    """Only one command runs. The user must hear about the other one.

    A command in SINGLE_PURPOSE_COMMANDS is always rejected together with another one.
    For all other pairs the flag that does not run is named on stderr.
    """
    problems = []
    for second in COMMAND_DESTS:
        if second <= first:
            continue
        argv = [*sample(ACTIONS[first]), *sample(ACTIONS[second])]
        if "watch_data_views" in (first, second):
            argv += ["--interval", "1h"]
        verdict = validate(argv)
        told = names_option(verdict.stderr, ACTIONS[first]) or names_option(verdict.stderr, ACTIONS[second])
        policy = standalone_prevalidation_policy(verdict.run_mode or "")
        if policy and {first, second} & policy.tolerated_fast_path_dests():
            continue  # cli/standalone_policy.py: a wrapper may add these to every call.
        together = option_scope._uses(first, second) or option_scope._uses(second, first)
        single = {first, second} & set(SINGLE_PURPOSE_COMMANDS) and not {first, second} & _INFORMATIONAL
        if together and not verdict.rejected:
            continue
        if not told:
            problems.append(f"nothing on stderr names one of the two flags\n{verdict.describe()}")
        elif single and not verdict.rejected:
            problems.append(f"this pair must be rejected, see SINGLE_PURPOSE_COMMANDS in {TABLE}\n{verdict.describe()}")
    assert not problems, (
        f"{len(problems)} pair(s) of commands with {option_flag(ACTIONS[first])} drop one command. "
        "Reject the pair in generator._validate_semantic_flag_relationships(), or let "
        "_warn_ineffective_options() name the flag.\n\n" + "\n\n".join(problems[:5])
    )


def _spellings(dest: str) -> list[list[str]]:
    """Every way to write one option: each name, each shortest abbreviation, and ``--option=value``."""
    action = ACTIONS[dest]
    flag, *values = sample(action)
    if "=" in flag:
        flag, value = flag.split("=", 1)
        values = [value.lstrip("-")]
    longs = [name for name in PARSER._option_string_actions if name.startswith("--")]
    spellings = [[name, *values] for name in action.option_strings]
    for name in action.option_strings:
        if name.startswith("--"):
            prefixes = (name[:end] for end in range(3, len(name)))
            short = next(
                (text for text in prefixes if [item for item in longs if item.startswith(text)] == [name]), None
            )
            if short:
                spellings.append([short, *values])
        elif action.nargs == 0:
            spellings.append(["-q" + name[1:]] if name != "-q" else ["-yq"])
        elif len(values) == 1:
            spellings.append([name + values[0]])
            spellings.append(["-q" + name[1:], *values])
    if len(values) == 1:
        spellings.append([f"{flag}={values[0]}"])
    return spellings


@pytest.mark.parametrize("dest", sorted(set(ACTIONS) - {"help", "version", "data_views"}))
def test_every_spelling_of_an_option_counts_as_given(dest):
    """Code that compares the raw tokens of ``sys.argv`` misses short options and abbreviations.

    ``args.options_given`` comes from argparse and knows them all. Use it, and never
    look for an option in ``sys.argv``.
    """
    from cja_auto_sdr.cli.parser import parse_arguments

    for spelling in _spellings(dest):
        given = parse_arguments(spelling, enable_autocomplete=False).options_given
        assert dest in given, f"{spelling} sets '{dest}', but options_given holds only {sorted(given)}"

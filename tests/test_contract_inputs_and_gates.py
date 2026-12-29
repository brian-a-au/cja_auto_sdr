"""What the user names on the command line: data views, credentials, snapshots and thresholds.

A data view that is not found, a name that two data views have, credentials that cannot be used
and a check that had no data must each give a clear failure in every mode. The modes, the
positions of the data views and the options come from ``MODES`` and from the real parser.
"""

from __future__ import annotations

import ast
import io
import itertools
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import cja_auto_sdr
from cja_auto_sdr.cli.interactive import interactive_select_dataviews
from tests.contract_harness import (
    CREDENTIALS,
    DV_ID,
    DV_ID_2,
    MODES,
    CliResult,
    FakeOrg,
    Mode,
    Workspace,
    component,
    data_view,
    healthy_org,
    mode_ids,
    run_cli,
)
from tests.contract_run_oracles import (
    Accepted,
    error_report_problems,
    json_document,
    json_errors,
    readable_text,
    report_files,
    settle,
    traceback_problems,
)

ONLINE = [mode for mode in MODES if mode.network and not mode.subprocess_only]
WITH_DATA_VIEW = [mode for mode in ONLINE if {DV_ID, DV_ID_2} & set(mode.argv)]
JSON_ERRORS = ("--format", "json", "--output", "-")
NAMES = {DV_ID: "Contract One", DV_ID_2: "Contract Two"}


def _problems(result: CliResult, *, as_json: bool) -> list[str]:
    return [*traceback_problems(result), *error_report_problems(result, json_expected=as_json)]


def _takes_json(mode: Mode, folder: Path) -> bool:
    """Whether the mode writes a JSON document to stdout on request. The others print text for people."""
    result = run_cli((*mode.argv, *JSON_ERRORS), Workspace.create(folder / "accepts json"))
    return json_document(result.stdout) is not None


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

TWINS = ("dv_twin_a", "dv_twin_b")


def twin_org() -> FakeOrg:
    """The healthy organization with two more data views that have the same name."""
    org = healthy_org()
    for dv_id in TWINS:
        org.data_views.append(data_view(dv_id, "Twin"))
        org.metrics[dv_id], org.dimensions[dv_id] = org.metrics[DV_ID], org.dimensions[DV_ID]
    org.metrics[DV_ID_2].append(component("metrics", "only_here", "Only here"))
    return org


NAME_RULE = (
    "Why: a run that takes the wrong data view, or leaves one out, gives a report that looks correct.\n"
    "Fix: resolve every argument on its own with resolve_data_view_names(), and report each one that has no match or "
    "too many matches with core.error_output.report_error() and exit code 1. The data views that exist still run in "
    "the modes that take several."
)
ACCEPTED_NAMES = tuple(
    Accepted(
        mode,
        "one more unknown name at .*",
        "claims success",
        "The report of the data view that exists was written, and an error line about the other one follows.",
    )
    for mode in ("sdr", "sdr_inventory_only")
)


def _asked_for(result: CliResult) -> set[str]:
    """The data views whose own data the run read."""
    found = (re.search(r"/dataviews/(\w+)", path) for _, path in result.requests)
    return {match[1] for match in found if match}


@pytest.mark.parametrize("mode", WITH_DATA_VIEW, ids=mode_ids(WITH_DATA_VIEW))
def test_each_name_finds_its_own_data_view(mode, tmp_path):
    """The three kinds of a name, at each position of the command line: one match, two matches, no match."""
    problems: dict[str, list[str]] = {}
    org = twin_org()
    by_id = run_cli(mode.argv, Workspace.create(tmp_path / "id"), org=org)
    takes_json = _takes_json(mode, tmp_path)
    commands = {"": mode.argv}
    if DV_ID_2 not in mode.argv:
        after = mode.argv.index(DV_ID) + 1
        line = (*mode.argv[:after], DV_ID_2, *mode.argv[after:])
        several = run_cli(line, Workspace.create(tmp_path / "several"), org=org)
        if DV_ID_2 in _asked_for(several):
            commands["one more "] = line
        elif several.exit_code != 1 and DV_ID_2 not in several.stderr:
            problems["one more"] = [f"exit {several.exit_code}, but the second data view is ignored without a word"]
    for title, argv in commands.items():
        for index in [index for index, argument in enumerate(argv) if argument in NAMES]:
            others = [argument for argument in argv if argument in NAMES and argument != argv[index]]
            for kind, name in (("unique", NAMES[argv[index]]), ("duplicate", "Twin"), ("unknown", "No Such View")):
                for as_json in (False, True) if kind != "unique" and takes_json else (False,):
                    case = f"{title}{kind} name at {index}{' json' if as_json else ''}"
                    line = (*argv[:index], name, *argv[index + 1 :], *(JSON_ERRORS if as_json else ()))
                    result = run_cli(line, Workspace.create(tmp_path / case), org=org)
                    found = _problems(result, as_json=as_json)
                    if kind == "unique" and result.exit_code != by_id.exit_code:
                        found.append(f"exit {result.exit_code} with the name, but {by_id.exit_code} with the ID")
                    if kind == "unknown" and result.exit_code != 1:
                        found.append(f"the data view does not exist, but the run exits {result.exit_code}")
                    if kind == "duplicate" and not all(twin in readable_text(result) for twin in TWINS):
                        found.append("the output does not name both data views that have this name")
                    if result.exit_code != 1 and kind != "unknown":
                        wanted = {*others, *(TWINS if kind == "duplicate" else (argv[index],))}
                        if missing := wanted - _asked_for(result):
                            found.append(f"exit {result.exit_code}, but the run never read {sorted(missing)}")
                    if name not in readable_text(result) and kind != "duplicate":
                        found.append("no message names the argument")
                    problems[case] = found
    settle(mode.name, problems, ACCEPTED_NAMES, NAME_RULE)


USE_OR_NEED_NO_DATA_VIEW = {
    "list_snapshots": "It lists the snapshots of this data view only.",
    "prune_snapshots": "It deletes the snapshots of this data view only.",
    "exit_codes": "It prints a fixed text.",
    "completion": "It prints a fixed text.",
}
OTHER_MODES = [mode for mode in MODES if mode not in WITH_DATA_VIEW and not mode.subprocess_only]


@pytest.mark.parametrize("mode", OTHER_MODES, ids=mode_ids(OTHER_MODES))
def test_data_view_argument_is_used_or_named_as_ignored(mode, tmp_path):
    """As ``--org-report ID``, where a user believes that the report is about this data view only."""
    result = run_cli((*mode.argv, DV_ID), Workspace.create(tmp_path))
    text = re.sub(r"(?s)\A.*usage:", "", result.stderr)
    if mode.name in USE_OR_NEED_NO_DATA_VIEW or result.exit_code == 1:
        return
    assert DV_ID in text, (
        f"The command does not use the data view argument, and it does not say so.\n{result.describe()}\n"
        "Fix: add the run mode to _MODES_WITHOUT_POSITIONAL_DATA_VIEWS, or reject the argument."
    )


# ---------------------------------------------------------------------------
# Credentials that cannot be used
# ---------------------------------------------------------------------------

BAD_CREDENTIALS = {
    "none": None,
    "no secret": json.dumps({key: value for key, value in CREDENTIALS.items() if key != "secret"}),
    "empty secret": json.dumps(CREDENTIALS | {"secret": ""}),
    "not JSON": "{",
}
CREDENTIAL_RULE = (
    "Why: the user must learn that the credentials are the problem. 'No data views found' sends the user to the wrong "
    "place.\n"
    "Fix: read the diagnostics of the name resolution, and report the failure of the credentials with "
    "core.error_output.report_error(..., error_type='configuration_error')."
)
ACCEPTED_CREDENTIALS: tuple[Accepted, ...] = ()


@pytest.mark.parametrize("mode", ONLINE, ids=mode_ids(ONLINE))
def test_unusable_credentials_are_named_as_the_problem(mode, tmp_path):
    takes_json = _takes_json(mode, tmp_path)
    argv = [NAMES.get(argument, argument) for argument in mode.argv]
    if not run_cli(argv, Workspace.create(tmp_path / "healthy")).requests:
        pytest.skip("this mode calls Notion only")
    problems: dict[str, list[str]] = {}
    for number, (case, content) in enumerate(BAD_CREDENTIALS.items()):
        workspace = Workspace.create(tmp_path / case)
        workspace.expand(argv)
        for path in (workspace.root / "config.json", workspace.home / ".cja" / "orgs" / "contract" / "config.json"):
            path.unlink() if content is None else path.write_text(content, encoding="utf-8")
        as_json = takes_json and number % 2 == 0
        result = run_cli((*argv, *(JSON_ERRORS if as_json else ())), workspace)
        found = _problems(result, as_json=as_json)
        if result.exit_code != 1:
            found.append(f"the credentials cannot be used, but the run exits {result.exit_code}")
        text = result.stdout + result.stderr
        if re.search(r"no (?:valid )?data views? (?:were )?found|could not resolve", text, re.IGNORECASE):
            found.append("the output says that a data view was not found, but no request was possible")
        if wrong := {entry["error_type"] for entry in json_errors(result)} - {"configuration_error"}:
            found.append(f"error_type is {wrong}, and not configuration_error")
        if not re.search(r"credential|config|secret|profile", text, re.IGNORECASE):
            found.append("no message speaks about the credentials")
        problems[case] = found
    settle(mode.name, problems, ACCEPTED_CREDENTIALS, CREDENTIAL_RULE)


# ---------------------------------------------------------------------------
# A snapshot of another data view
# ---------------------------------------------------------------------------

SNAPSHOT_MODES = [mode for mode in MODES if "{snapshot}" in mode.argv and "diff" in f"{mode.run_mode} compare_diff"]


def test_snapshot_of_another_data_view_fails_the_same_way_in_every_mode(tmp_path):
    """The IDs of segments and calculated metrics hold for one data view only, so a comparison makes no sense."""
    outcomes: dict[str, tuple[int, str, str]] = {}
    for mode in SNAPSHOT_MODES:
        for option in ("--include-segments", "--include-calculated"):
            for output in ((), ("--format", "json"), JSON_ERRORS):
                workspace = Workspace.create(tmp_path / f"{mode.name} {option} {len(output)}")
                argv = [*mode.argv, option, *output]
                foreign = workspace.make_snapshot()
                document = json.loads(foreign.read_text(encoding="utf-8"))
                workspace.expand(argv)  # The second snapshot of the harness is a copy of the first one.
                foreign.write_text(json.dumps(document | {"data_view_id": "dv_foreign"}), encoding="utf-8")
                result = run_cli(argv, workspace)
                problems = _problems(result, as_json=bool(output))
                assert not problems, f"{problems}\n{result.describe()}"
                kind = str([error["error_type"] for error in json_errors(result)]) if output else ""
                said = "same data view" in result.stderr and "dv_foreign" in result.stderr
                outcomes[f"{mode.name} {option} {' '.join(output)}"] = (result.exit_code, kind, str(said))
    assert len(SNAPSHOT_MODES) > 1
    assert set(outcomes.values()) == {(1, "", "True"), (1, "['comparison_error']", "True")}, (
        f"{outcomes}\nWhy: each entry is exit code, error_type, and whether stderr names the other data view. A script "
        "must be able to handle this error in the same way in every mode.\n"
        "Fix: call _print_cross_data_view_inventory_error() in each handler that compares inventories."
    )


# ---------------------------------------------------------------------------
# Thresholds
# ---------------------------------------------------------------------------

GATES = {
    "diff": ("--diff", DV_ID, DV_ID_2, "--warn-threshold", "0"),
    "duplicates": ("--org-report", "--duplicate-threshold", "0", "--fail-on-threshold"),
    "isolated": ("--org-report", "--isolated-threshold", "0", "--fail-on-threshold"),
    "quality": (DV_ID, "--quality-report", "json", "--fail-on-quality", "LOW"),
}
"""Command lines whose check fails for the organization of ``twin_org()``, so exit code 0 always means that it did not run."""
GATE_RULE = (
    "Why: a pipeline reads exit code 0 as 'the check passed'. A check without its data has not passed.\n"
    "Fix: report the check as not_evaluated and exit 1, or reject the combination of options."
)
ACCEPTED_GATES = (
    Accepted(
        "quality",
        "--dimensions-only",
        "exit 0",
        "The issues of this data are in the metrics, and the user left them out.",
    ),
)


def _gate_options() -> set[str]:
    """The options that set a limit for the exit code, by their help text."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True, enable_autocomplete=False)
    return {
        action.option_strings[-1]
        for action in parser._actions
        if action.nargs != 0 and re.search(r"exit (?:with )?code \d", str(action.help), re.IGNORECASE)
    }


def _other_switches() -> list[str]:
    """Every option without a value, except those that choose a mode."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True, enable_autocomplete=False)
    chosen = {argument for mode in MODES for argument in mode.argv} | {"--interactive"}
    names = [max(action.option_strings, key=len) for action in parser._actions if action.nargs == 0]
    return [name for name in names if name not in chosen]


@pytest.mark.parametrize("gate", GATES)
def test_check_without_its_data_never_passes(gate, tmp_path):
    argv = GATES[gate]
    healthy = run_cli(argv, Workspace.create(tmp_path / "healthy"), org=twin_org())
    assert healthy.exit_code in (2, 3), healthy.describe()
    problems: dict[str, list[str]] = {}
    for switch in _other_switches():
        if switch in argv:
            continue
        result = run_cli((*argv, switch), Workspace.create(tmp_path / switch), org=twin_org())
        if result.exit_code == 0 and result.requests:  # Without a request it is no report, for example --help.
            problems[switch] = ["exit 0, but the check fails for this data without the switch"]
    metrics_fail = healthy_org().fail(
        "/metrics$", status=500, body={"statusCode": 500, "message": "The service failed"}
    )
    result = run_cli(argv, Workspace.create(tmp_path / "failed request"), org=metrics_fail)
    if result.exit_code == 0:
        problems["failed request"] = ["exit 0, but the data of the check could not be read"]
    settle(gate, problems, ACCEPTED_GATES, GATE_RULE)


def test_every_threshold_has_a_gate():
    missing = _gate_options() - {argument for argv in GATES.values() for argument in argv}
    assert not missing, f"These options set an exit code, but GATES has no command line for them: {sorted(missing)}"


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------

PROMPT_FUNCTIONS = {"input": "builtins.input", "getpass": "getpass.getpass"}
"""The functions that wait for a person: the name in a call, and the object that the test replaces."""


def _question_sites() -> set[str]:
    """Every call in src that waits for a person, as ``file:line``."""
    sites = set()
    for path in Path(cja_auto_sdr.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if name in PROMPT_FUNCTIONS:
                    sites.add(f"{path.name}:{node.lineno}")
    return sites


class Person:
    """Answers the first questions, and is gone at question number *leaves_at*."""

    ANSWERS = ("y", "1")
    """Taken in turn. A question that does not know the first answer asks again."""

    def __init__(self, leaves_at: int, error: type[BaseException]) -> None:
        self.leaves_at, self.error = leaves_at, error
        self.questions: list[str] = []

    def _answer(self, _prompt: str = "", stream: object = None) -> str:
        caller = sys._getframe(1)
        self.questions.append(f"{Path(caller.f_code.co_filename).name}:{caller.f_lineno}")
        number = len(self.questions) - 1
        if number > self.leaves_at + 1:
            raise AssertionError(f"{self.questions[-1]} still asks, but nobody is there")
        if number >= self.leaves_at:
            raise self.error
        repeated = len(list(itertools.takewhile(self.questions[-1].__eq__, reversed(self.questions)))) - 1
        return self.ANSWERS[repeated % len(self.ANSWERS)]

    def start(self) -> None:
        terminal = io.StringIO("")
        terminal.isatty = lambda: True  # type: ignore[method-assign]
        self.patches = [patch(target, self._answer) for target in PROMPT_FUNCTIONS.values()]
        self.patches.append(patch.object(sys, "stdin", terminal))
        for one in self.patches:
            one.start()

    def stop(self) -> None:
        for one in reversed(self.patches):
            one.stop()


MANY = [f"dv_many_{number:02d}" for number in range(20)]


def _select_only() -> Any:
    """``interactive_select_dataviews`` is for programs that import it. No option of the CLI calls it."""

    def select(config_file: str, profile: str | None = None) -> None:
        interactive_select_dataviews(config_file, profile)

    return patch("cja_auto_sdr.generator.interactive_wizard", select)


ASKING: dict[str, tuple[tuple[str, ...], tuple[Callable[[], Any], ...]]] = {
    "--interactive": (("--interactive",), ()),
    "new profile": (("--profile-add", "new"), ()),
    "profile that exists": (("--profile-add", "contract"), ()),
    "name of two data views": (("Twin",), ()),
    "name of two data views, inspection": (("--describe-dataview", "Twin"), ()),
    "large batch": (("--batch", *MANY), ()),
    "selection for programs": (("--interactive",), (_select_only,)),
}
"""The command lines that ask a question. The test fails when a call in src is reached by none of them."""
QUESTION_RULE = (
    "Why: a script or an agent has no person who answers. The command must end at once, and not wait or crash.\n"
    "Fix: catch EOFError and KeyboardInterrupt at every input(), read secrets with core.profiles.read_secret(), and "
    "return. Add a command line that reaches a new question to ASKING."
)


def test_no_question_waits_for_a_person_who_is_gone(tmp_path):
    """The input ends, or the user presses Ctrl+C, at every question in src."""
    org = twin_org()
    for dv_id in MANY:
        org.data_views.append(data_view(dv_id, dv_id))
    problems: dict[str, list[str]] = {}
    reached = set()
    for name, (argv, patches) in ASKING.items():
        for leaves_at, error in ((at, error) for at in range(30) for error in (EOFError, KeyboardInterrupt)):
            case = f"{name}, {error.__name__} at question {leaves_at + 1}"
            person = Person(leaves_at, error)
            result = run_cli(argv, Workspace.create(tmp_path / case), org=org, patches=[*patches, lambda p=person: p])
            if len(person.questions) <= leaves_at:
                break  # Every question of this command has its answer.
            reached.add(person.questions[leaves_at])
            problems[case] = [f"{problem} (at {person.questions[-1]})" for problem in traceback_problems(result)]
            if report_files(result):
                problems[case].append("the command went on and wrote a file")
    missed = _question_sites() - reached
    assert not missed, f"No command line of ASKING reaches these questions: {sorted(missed)}\n{QUESTION_RULE}"
    settle("questions", problems, (), QUESTION_RULE)

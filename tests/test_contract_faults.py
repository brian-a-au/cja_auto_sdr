"""Streams, exit codes and failures of every mode of the CLI, against a fake Adobe API.

The modes come from ``MODES`` of the harness, the endpoints from the requests of a healthy
run, and the options that take a path from the real parser. The rules are in
``contract_run_oracles``. A new mode, endpoint or option is therefore covered with no edit here.
Runs that need real processes are in ``test_contract_faults_e2e.py``.
"""

from __future__ import annotations

import errno
import io
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import pytest

from cja_auto_sdr.core.locks.backends import FcntlFileLockBackend
from tests.contract_harness import (
    CREDENTIALS,
    DV_ID,
    DV_ID_2,
    MODES,
    MODES_BY_NAME,
    CliResult,
    FakeOrg,
    Mode,
    Workspace,
    healthy_org,
    mode_ids,
    run_cli,
)
from tests.contract_run_oracles import (
    Accepted,
    error_report_problems,
    hidden_failure_problems,
    json_document,
    json_errors,
    lost_neighbour_problems,
    lost_result_problems,
    misplaced_error_problems,
    settle,
    stream_problems,
    traceback_problems,
    zero_problems,
)

IN_PROCESS = [mode for mode in MODES if not mode.subprocess_only]
ONLINE = [mode for mode in IN_PROCESS if mode.network]
JSON_STDOUT = ("--format", "json", "--output", "-")

NAMES = {DV_ID: "Contract One", DV_ID_2: "Contract Two"}


def by_name(argv: tuple[str, ...]) -> tuple[str, ...]:
    """The same command line with data view names. The lookup of a name is code of its own, with its own logs."""
    return tuple(NAMES.get(argument, argument) for argument in argv)


# ---------------------------------------------------------------------------
# 1. Streams
# ---------------------------------------------------------------------------

VARIANTS = {
    "plain": (),
    "quiet": ("--quiet",),
    "json": ("--format", "json"),
    "csv": ("--format", "csv"),
    "stdout": ("--output", "-"),
    "console to stdout": ("--format", "console", "--output", "-"),
    "json to stdout": JSON_STDOUT,
    "csv to stdout": ("--format", "csv", "--output", "-"),
    "quiet json": ("--quiet", "--format", "json"),
    "agent mode": ("--agent-mode",),
    "agent mode to a file": ("--agent-mode", "--output", "report.json"),
    "json logs": ("--log-format", "json"),
    "run summary to stdout": ("--run-summary-json", "-"),
    "timings": ("--show-timings",),
}

STREAM_RULE = (
    "Why: programs read stdout, and a log line, a banner or a progress bar in it breaks them. With --quiet a cron "
    "job must stay silent.\nFix: send logs and progress to stderr, print through the quiet check, and do not log "
    "and print the same message. If the behaviour is documented, add an Accepted entry with the reason."
)

_TO_STDOUT = "(json|csv) to stdout|agent mode"
_NO_DOCUMENT = "not one (JSON document|CSV table)"
ACCEPTED_STREAMS = (
    *(
        Accepted(
            name, _TO_STDOUT, _NO_DOCUMENT, "The mode prints text for people in every format. The docs name no JSON."
        )
        for name in (
            *("dry_run", "sample_config", "profile_import", "git_init"),
            *("exit_codes", "explain_exit_code", "notion_print_schema"),
        )
    ),
    Accepted(
        "config_status", _TO_STDOUT, _NO_DOCUMENT, "docs/AGENT_AUTOMATION.md: use --config-json or --show-config."
    ),
    Accepted("validate_config", _TO_STDOUT, _NO_DOCUMENT, "docs/AGENT_AUTOMATION.md: callers read the exit code."),
    Accepted("profile_show", _TO_STDOUT, _NO_DOCUMENT, "The JSON form of this view is --show-config --profile NAME."),
    *(
        Accepted(name, "csv to stdout", _NO_DOCUMENT, "JSON is the only machine format, and a warning says so.")
        for name in ("show_config", "profile_list", "profile_test")
    ),
    *(
        Accepted(name, "csv to stdout", "gives JSON", "docs/CLI_REFERENCE.md: stdout has only JSON in this mode.")
        for name in ("quality_report", "inventory_summary", "config_json")
    ),
    Accepted("notion_prune_orphans", _TO_STDOUT, _NO_DOCUMENT, "The mode has no document."),
    Accepted("completion", _TO_STDOUT, _NO_DOCUMENT, "The answer is a program for the shell."),
    *(
        Accepted(name, "quiet( json)?", "--quiet and the result", "The text is the only answer of a setup command.")
        for name in ("sample_config", "git_init")
    ),
    Accepted(
        "batch",
        "plain|json|csv|timings",
        "both a log record|same block of text",
        "The summary is for the terminal and for the log file of the run.",
    ),
)


@pytest.mark.parametrize("mode", IN_PROCESS, ids=mode_ids(IN_PROCESS))
def test_streams_hold_only_what_the_caller_asked_for(mode, tmp_path):
    problems = {}
    # --completion needs an optional package. The result must not depend on the machine.
    package = {"argcomplete": ModuleType("argcomplete")} if mode.name == "completion" else {}
    for number, (name, options) in enumerate(VARIANTS.items()):
        workspace = Workspace.create(tmp_path / str(number))
        with patch.dict(sys.modules, package):
            result = run_cli((*by_name(mode.argv), *options), workspace, allow_network=mode.network)
        problems[name] = [*traceback_problems(result), *stream_problems(result)]
        problems[name] += error_report_problems(result, json_expected=False)
    settle(mode.name, problems, ACCEPTED_STREAMS, STREAM_RULE)


@pytest.mark.parametrize("name", ["org_report", "org_stats"])
def test_a_system_without_fcntl_is_no_reason_for_a_warning(name, tmp_path):
    """Windows has no fcntl, so the other lock is its normal one. The user can change nothing about it."""
    without_fcntl = patch.object(FcntlFileLockBackend, "is_supported", return_value=False)
    argv = (*MODES_BY_NAME[name].argv, "--quiet")
    result = run_cli(argv, Workspace.create(tmp_path), patches=[lambda: without_fcntl])
    assert result.exit_code == 0, result.describe()
    assert not result.stderr, result.describe()


def _formats() -> list[str]:
    """Every value of ``--format`` that is one format and needs no network."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True, enable_autocomplete=False)
    formats = next(action.choices for action in parser._actions if "--format" in action.option_strings)
    return [name for name in formats if name not in ("notion", "all", "reports", "data", "ci")]


ONE_PER_COMMAND = list({mode.run_mode if mode.name != "batch" else "batch": mode for mode in reversed(ONLINE)}.values())
LOST_RULE = (
    "Why: with --agent-mode or --output - the caller has only stdout and stderr. A report that is in a file, or that "
    "was not made, is lost when no line says so.\n"
    "Fix: write the document to stdout, or print the path of the file. When the mode cannot write this format to "
    "stdout, take the format out of the *_STDOUT_FORMATS table in cli/agent_output.py, or reject the options."
)
ACCEPTED_LOST: tuple[Accepted, ...] = ()


@pytest.mark.parametrize("mode", ONE_PER_COMMAND, ids=mode_ids(ONE_PER_COMMAND))
def test_result_is_on_stdout_or_a_message_names_its_file(mode, tmp_path):
    """Every format, for the caller that reads stdout and for the one that is an agent."""
    problems = {}
    for output_format in _formats():
        for title, options in (("agent mode", ("--agent-mode",)), ("stdout", ("--output", "-"))):
            case = f"{title}, {output_format}"
            result = run_cli((*mode.argv, *options, "--format", output_format), Workspace.create(tmp_path / case))
            problems[case] = [*traceback_problems(result), *lost_result_problems(result)]
    settle(mode.name, problems, ACCEPTED_LOST, LOST_RULE)


# ---------------------------------------------------------------------------
# 2. API faults
# ---------------------------------------------------------------------------


def _error_body(status: int, code: str) -> dict:
    body = {"statusCode": status, "errorCode": code, "errorId": "contract", "message": f"The service said {code}"}
    return {"status": status, "body": body}


API_FAULTS: dict[str, dict] = {
    "HTTP 401": _error_body(401, "unauthorized"),
    "HTTP 403": _error_body(403, "forbidden"),
    "HTTP 404": _error_body(404, "resource_missing"),
    "HTTP 429": _error_body(429, "too_many_requests"),
    "HTTP 500": _error_body(500, "internal"),
    "error body with HTTP 200": {**_error_body(500, "internal"), "status": 200},
    "HTML": {"status": 502, "body": "<html><body>Bad gateway</body></html>"},
    "null": {"status": 200, "body": None},
    "empty object": {"status": 200, "body": {}},
    "empty list": {"status": 200, "body": []},
    "number": {"status": 200, "body": 5},
    "ConnectionError": {"raise": "ConnectionError"},
    "ReadTimeout": {"raise": "ReadTimeout"},
    # Not from requests: cjapy itself raises these for an answer that it did not expect.
    "KeyError": {"raise": "KeyError"},
    "TypeError": {"raise": "TypeError"},
    "RuntimeError": {"raise": "RuntimeError"},
}
MAY_BE_NOT_FOUND = {"HTTP 403", "HTTP 404", "null", "empty object", "empty list", "number"}
"""Only these answers can mean that the data view does not exist or is hidden: a refusal, or no data at all."""

API_RULE = (
    "Why: a report made after a failed request looks complete, and a wrong error sends the user to the wrong place.\n"
    "Fix: check the answer with classify_component_payload() or assess_dataview_lookup_payload(), catch errors of the "
    "client in one of the RECOVERABLE_* groups, report with core.error_output.report_error(), and show 'N/A' or a "
    "status for a part that is missing."
)

ACCEPTED_UNKNOWN: tuple[Accepted, ...] = ()
_NOT_NAMED = "a request failed, but the run exits 0"
ACCEPTED_API = (
    *(
        Accepted(
            name, ".*/dimensions .*json", "derived_dimensions_non_unique", "The sum of the data views that were read."
        )
        for name in ("org_report", "org_stats")
    ),
    Accepted(
        "list_datasets",
        "/data/connections/.* json",
        _NOT_NAMED,
        "schemaInfo is optional: the key is absent, never empty.",
    ),
    *(
        Accepted(
            "inventory_summary", case, _NOT_NAMED, "Older clients answer so. Only the name is unknown: the ID is shown."
        )
        for case in ("/data/dataviews/dv_contract_one empty list", "/data/dataviews/dv_contract_one number json")
    ),
    *(
        Accepted(
            "profile_test", f"/ims/token/v3 {case}", "left main|no line|neither", "No client is used: only HTTP errors."
        )
        for case in ("(KeyError|RuntimeError)", "TypeError json")
    ),
)


def endpoint_kind(path: str) -> str:
    """The word for what an endpoint returns, as reports write it."""
    name = path.rstrip("/").rpartition("/")[2]
    return {"calculatedmetrics": "calculated metrics"}.get(name, name)


def endpoints(result: CliResult) -> list[str]:
    return list(dict.fromkeys(path for _, path in result.requests))


SMALL_REPORT = dict.fromkeys(("batch", "sdr_inventory_only"), ("--format", "markdown"))
"""These modes run the same writers as the mode sdr. An Excel file takes longer than the rest of the run."""


def _api_problems(mode: Mode, org: FakeOrg, options: tuple[str, ...], workspace: Workspace) -> dict[str, list[str]]:
    argv = (*mode.argv, *SMALL_REPORT.get("batch" if mode.name == "sdr" else mode.name, ()))
    if options:  # The run with JSON output also covers the lookup by name.
        argv = (*by_name(mode.argv), *options)
    with_inventory = (*argv, "--include-segments", "--include-calculated")
    if run_cli(with_inventory, workspace, org=org).exit_code != 1:
        argv = with_inventory
    healthy = run_cli(argv, workspace, org=org)
    streams_json = bool(options) and json_document(healthy.stdout) is not None
    paths = endpoints(healthy)
    two_views = any(DV_ID in path for path in paths) and any(DV_ID_2 in path for path in paths)
    problems = {}
    for path in paths:
        for number, (fault, answer) in enumerate(API_FAULTS.items()):
            if number % 2 == bool(options) and fault not in ("HTTP 500", "ConnectionError"):
                continue  # Each fault runs with one of the two outputs, the two common ones with both.
            if two_views and (DV_ID in path or DV_ID_2 in path) and number // 2 % 2 == (DV_ID_2 in path):
                continue  # The endpoints of the two data views are the same code, so they share the faults.
            result = run_cli(argv, workspace, org=org.fail(re.escape(path) + "$", **answer))
            found = [*traceback_problems(result), *hidden_failure_problems(result, healthy)]
            found += error_report_problems(result, json_expected=streams_json)
            found += zero_problems(result, healthy, endpoint_kind(path))
            if "diff" not in mode.name:  # A comparison needs both of its data views.
                here = [name for name in (DV_ID, DV_ID_2) if name in path]
                neighbours = [name for name in (DV_ID, DV_ID_2) if here and name not in here]
                found += lost_neighbour_problems(result, healthy, neighbours)
            if '"error_type": "not_found"' in result.stderr and fault not in MAY_BE_NOT_FOUND:
                found.append("error_type is not_found, but the service failed and nothing is known about the item")
            if re.search(
                r"no data views? (?:were )?(?:found|match)|not found or no access",
                result.stdout + result.stderr,
                re.IGNORECASE,
            ):
                if fault not in MAY_BE_NOT_FOUND:
                    found.append("the output says that nothing was found, but the service failed")
            problems[f"{path} {fault}" + (" json" if options else "")] = found
    return problems


@pytest.mark.parametrize("output", ["text", "json"])
@pytest.mark.parametrize("mode", ONLINE, ids=mode_ids(ONLINE))
def test_api_failure_is_reported(mode, output, tmp_path):
    options = JSON_STDOUT if output == "json" else ()
    problems = _api_problems(mode, healthy_org(), options, Workspace.create(tmp_path))
    accepted = [entry for entry in ACCEPTED_API if entry.case.endswith("json") == bool(options)]
    settle(mode.name, problems, accepted, API_RULE)


@pytest.mark.parametrize(
    "mode", [mode for mode in ONLINE if DV_ID in mode.argv], ids=[mode.name for mode in ONLINE if DV_ID in mode.argv]
)
def test_unknown_data_view_is_named_and_fails(mode, tmp_path):
    """An unknown name or ID fails the run, also next to a data view that exists."""
    problems = {}
    healthy = run_cli((*mode.argv, *JSON_STDOUT), Workspace.create(tmp_path / "healthy"))
    streams_json = json_document(healthy.stdout) is not None  # Some modes print text for people in every format.
    for unknown in ("No Such View", "dv_no_such_view"):
        argv = tuple(unknown if argument == DV_ID else argument for argument in mode.argv)
        # Both ways to ask for JSON errors are in use, one for a name and one for an ID.
        for options in ((), JSON_STDOUT if unknown.startswith("dv_") else ("--agent-mode",)):
            result = run_cli((*argv, *options), Workspace.create(tmp_path / f"{unknown} {len(options)}"))
            found = [
                *traceback_problems(result),
                *error_report_problems(result, json_expected=bool(options) and streams_json),
            ]
            if result.exit_code != 1:
                found.append(f"the data view does not exist, but the run exits {result.exit_code}")
            if unknown not in result.stdout + result.stderr:
                found.append("no message names the data view")
            problems[f"{unknown}{' json' if options else ''}"] = found
    settle(mode.name, problems, ACCEPTED_UNKNOWN, API_RULE)


# ---------------------------------------------------------------------------
# 3. File system faults
# ---------------------------------------------------------------------------

TARGET_PARENT, TARGET = "made", "made/new"
"""Every write case points its option at this path. Neither folder exists before the run."""

OLD_TEXT = "old content of the user\n"


class FullDisk:
    """Every file under the folder ``made`` takes half of the first text and then fails, as on a full disk."""

    def start(self) -> None:
        real_open, real_os_open = io.open, os.open
        descriptors: set[int] = set()

        def is_target(path) -> bool:
            return not isinstance(path, int) and TARGET_PARENT in Path(os.fsdecode(path)).parts

        class File:
            def __init__(self, file):
                self.file = file

            def write(self, data):
                self.file.write(data[: len(data) // 2])
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

            def writelines(self, lines):
                self.write("".join(lines))

            def __getattr__(self, name):
                return getattr(self.file, name)

            def __enter__(self):
                return self

            def __exit__(self, *_details):
                self.file.close()

            def __iter__(self):
                return iter(self.file)

        def os_open(path, flags, *args, **kwargs):
            descriptor = real_os_open(path, flags, *args, **kwargs)
            (descriptors.add if is_target(path) else descriptors.discard)(descriptor)
            return descriptor

        def opened(path, mode="r", *args, **kwargs):
            file = real_open(path, mode, *args, **kwargs)
            full = path in descriptors if isinstance(path, int) else is_target(path)
            return File(file) if full and set(mode) & set("wax+") else file

        self.patches = [patch("builtins.open", opened), patch("io.open", opened), patch("os.open", os_open)]
        for item in self.patches:
            item.start()

    def stop(self) -> None:
        for item in self.patches:
            item.stop()


def _write_options(mode: Mode) -> dict[str, tuple[str, ...]]:
    """Every way in which this mode may be told where to write. Those that write nothing are dropped later."""
    single = _formats()
    if mode.name in SMALL_REPORT:
        single = ["json", "markdown"]
    cases = {f"--output, {name}": ("--format", name, "--output", TARGET) for name in single}
    cases["--output-dir"] = ("--output-dir", TARGET)
    cases["--output-dir, json"] = ("--format", "json", "--output-dir", TARGET)
    if mode.run_mode in ("diff", "diff_snapshot", "compare_snapshots"):
        cases |= {f"--diff-output, {name}": ("--format", name, "--diff-output", TARGET) for name in single}
        cases["--snapshot-dir"] = ("--auto-snapshot", "--snapshot-dir", TARGET)
    if mode.name in ("snapshot", "git_init"):
        return {"own target": ()}
    if mode.name in ("sdr", "batch"):
        cases["--git-dir"] = ("--git-commit", "--git-dir", TARGET)
        cases["--run-summary-json"] = ("--run-summary-json", TARGET)
    return cases


def _prepare_fault(fault: str, target: Path, *, folder: bool) -> None:
    parent = target.parent
    if fault == "parent is a file":
        parent.write_text(OLD_TEXT)
        return
    parent.mkdir()
    if fault == "target has the wrong type":
        target.write_text(OLD_TEXT) if folder else target.mkdir()
    elif fault == "parent is read-only":
        parent.chmod(0o500)
    elif not folder:
        target.write_text(OLD_TEXT)


FILE_FAULTS = ("target has the wrong type", "parent is a file", "parent is read-only", "disk is full")

FILE_RULE = (
    "Why: a user who gets exit 0, or a broken file in place of the old one, loses a report without knowing it.\n"
    "Fix: write with core.json_io.write_*_atomic_compatible() or a staged writer, catch OSError at the command, and "
    "report it with core.error_output.report_error(..., error_type='output_error') and the path."
)

ACCEPTED_FILES = tuple(
    Accepted("sdr", f"--{option} / .*", "claims success", "The report itself was written, and an error line follows.")
    for option in ("git-dir", "run-summary-json")
)


def _file_problems(result: CliResult, target: Path, fault: str, *, folder: bool) -> list[str]:
    found = [*traceback_problems(result), *error_report_problems(result, json_expected=False)]
    if result.exit_code != 1:
        found.append(f"the file could not be written, but the run exits {result.exit_code}")
    wrong = {entry["error_type"] for entry in json_errors(result)} & {"connectivity_error", "not_found"}
    if wrong:
        found.append(f"the file could not be written, but error_type is {wrong}")
    if TARGET_PARENT not in result.stderr + result.stdout:
        found.append("no message names the path")
    kept = {"parent is a file": target.parent, "disk is full": target}.get(fault)
    if fault == "target has the wrong type" and folder:
        kept = target
    if kept is not None and not (folder and fault == "disk is full") and kept.read_text() != OLD_TEXT:
        found.append("the old file of the user is lost")
    if target.parent.is_dir():
        left = [path.name for path in target.parent.iterdir() if path != target]
        if left:
            found.append(f"a temporary file stays behind: {left}")
    return found


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs file permissions that bind")
@pytest.mark.parametrize("mode", IN_PROCESS, ids=mode_ids(IN_PROCESS))
def test_write_failure_is_reported_and_loses_nothing(mode, tmp_path):
    problems = {}
    for number, (name, options) in enumerate(_write_options(mode).items()):
        argv = [TARGET if argument in ("new_snapshot.json", "git_snapshots") else argument for argument in mode.argv]
        argv += options
        workspace = Workspace.create(tmp_path / f"{number}")
        workspace.expand(argv)  # This makes the input files.
        inputs = set(workspace.root.rglob("*"))
        healthy = run_cli(argv, workspace)
        deletes = bool(inputs - set(workspace.root.rglob("*")))
        made = [path for path in healthy.written if path.startswith(TARGET)]
        if not made and healthy.exit_code == 1:
            for folder in (TARGET_PARENT, TARGET):  # With the folder it works, so only the folder was the problem.
                (workspace.root / folder).mkdir()
                if any(path.startswith(TARGET) for path in run_cli(argv, workspace).written):
                    problems[f"{name} / folder is missing"] = ["the folder of the output is not created"]
                    break
        if not made:
            continue
        folder = (workspace.root / TARGET).is_dir()
        # Some formats add their own suffix to the name, so the real path comes from the healthy run.
        target = workspace.root / (TARGET if folder else made[0])
        relative_target = target.relative_to(workspace.root)
        if healthy.exit_code == 1:
            problems[f"{name} / folder is missing"] = ["the folder of the output is not created"]
        for fault in FILE_FAULTS:
            if deletes:
                workspace = Workspace.create(tmp_path / f"{number} {fault}")
                workspace.expand(argv)
                target = workspace.root / relative_target
                number_of_inputs = len(list(workspace.root.rglob("*")))
            shutil.rmtree(workspace.root / TARGET_PARENT, ignore_errors=True)
            (workspace.root / TARGET_PARENT).unlink(missing_ok=True)
            _prepare_fault(fault, target, folder=folder)
            result = run_cli(argv, workspace, patches=[FullDisk] if fault == "disk is full" else [])
            (workspace.root / TARGET_PARENT).chmod(0o700)
            found = _file_problems(result, target, fault, folder=folder)
            shutil.rmtree(workspace.root / TARGET_PARENT, ignore_errors=True)
            if deletes and fault != "disk is full" and len(list(workspace.root.rglob("*"))) < number_of_inputs:
                found.append("the run deleted files, although it could know before that it cannot report them")
            problems[f"{name} / {fault}"] = found
    settle(mode.name, problems, ACCEPTED_FILES, FILE_RULE)


def _switches() -> list[str]:
    """Every option without a value."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True, enable_autocomplete=False)
    return [name for action in parser._actions if action.nargs == 0 for name in action.option_strings[-1:]]


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs file permissions that bind")
@pytest.mark.parametrize("mode", IN_PROCESS, ids=mode_ids(IN_PROCESS))
def test_log_or_state_folder_that_cannot_be_written_stops_nothing(mode, tmp_path):
    """The logs, the cache and the locks are not what the user asked for. The run goes on with a warning, or says why not."""
    problems = {}
    argv = mode.argv
    if mode.network:  # Add the switches that turn a cache on, where the mode takes them.
        with_cache = (*argv, *(flag for flag in _switches() if re.search("(?:use|enable)-.*cache", flag)))
        healthy = [run_cli(line, Workspace.create(tmp_path / f"healthy {len(line)}")) for line in (argv, with_cache)]
        if healthy[0].exit_code == healthy[1].exit_code:
            argv = with_cache
    for name in ("logs", ".cja_auto_sdr"):
        for fault in ("is a file", "is read-only"):
            workspace = Workspace.create(tmp_path / f"{name} {fault}")
            workspace.expand(argv)
            folder = (workspace.home if name.startswith(".") else workspace.root) / name
            shutil.rmtree(folder, ignore_errors=True)
            folder.write_text("") if fault == "is a file" else folder.mkdir()
            folder.chmod(0o500)
            result = run_cli(argv, workspace)
            folder.chmod(0o700)
            found = [*traceback_problems(result), *error_report_problems(result, json_expected=False)]
            if name == "logs" and result.exit_code == 1 and run_cli(argv, workspace).exit_code != 1:
                found.append("the log file could not be written, and the run stops")
            problems[f"{name} {fault}"] = found
    settle(mode.name, problems, (), FILE_RULE)


# ---------------------------------------------------------------------------
# 4. Bad input files
# ---------------------------------------------------------------------------

BAD_FILE = "bad_input.json"
READ_OPTIONS: dict[str, tuple[tuple[str, ...], Callable[[Workspace], str]]] = {
    "--config-file": ((DV_ID, "--config-file", BAD_FILE), lambda _: json.dumps(CREDENTIALS)),
    "--validate-config": (("--validate-config", "--config-file", BAD_FILE), lambda _: json.dumps(CREDENTIALS)),
    "--dry-run": ((DV_ID, "--dry-run", "--config-file", BAD_FILE), lambda _: json.dumps(CREDENTIALS)),
    "--quality-policy": (
        (DV_ID, "--quality-policy", BAD_FILE),
        lambda _: json.dumps({"fail_on_quality": "CRITICAL", "quality_report": "json", "max_issues": 5}),
    ),
    "--compare-org-report": (
        ("--org-report", "--compare-org-report", BAD_FILE),
        lambda workspace: workspace.make_org_snapshot().read_text(encoding="utf-8"),
    ),
}
"""Options that read a file next to a mode. The files of the modes themselves come from ``MODES``."""


def _read_cases() -> Iterator[tuple[str, tuple[str, ...], Callable[[Workspace], str]]]:
    """Each file that a command line reads: its option, the command line with a bad file there, and a good content."""
    for option, (argv, good) in READ_OPTIONS.items():
        yield option, argv, good
    for mode in IN_PROCESS:
        for index, argument in enumerate(mode.argv):
            placeholder = re.fullmatch(r"\{(\w+)\}", argument)
            option = next((item for item in reversed(mode.argv[:index]) if item.startswith("--")), "")
            if argument == "config.json" or (placeholder and not placeholder[1].endswith("_dir")):

                def good(workspace: Workspace, source: str = argument) -> str:
                    return (workspace.root / workspace.expand([source])[0]).read_text(encoding="utf-8")

                yield f"{option} {index}", (*mode.argv[:index], BAD_FILE, *mode.argv[index + 1 :]), good


READ_CASES = {name: (argv, good) for name, argv, good in _read_cases()}
NO_JSON_OBJECT = {
    "missing": None,
    "empty": b"",
    "list": b"[]",
    "number": b"5",
    "null": b"null",
    "not UTF-8": b'\xff\xfe{"a": 1}',
}

INPUT_RULE = (
    "Why: a damaged file must give one clear message, and never a traceback or a report made from half of the data.\n"
    "Fix: check that the file holds a JSON object with the expected types before the code uses it, and report "
    "OSError and ValueError (it covers JSON and UTF-8 errors) with the name of the file."
)
_ON_STDOUT = "message is on stdout and not on stderr"
ACCEPTED_INPUTS = (
    Accepted("--validate-config", ".*", _ON_STDOUT, "The list of the checks is the answer of this command."),
    Accepted("--compare-org-report", ".*", _ON_STDOUT, "The text form of the org report prints its status on stdout."),
)


@pytest.mark.parametrize("option", READ_CASES)
def test_damaged_input_file_is_one_clear_error(option, tmp_path):
    argv, good_text = READ_CASES[option]
    good = good_text(Workspace.create(tmp_path / "good"))
    document = json.loads(good)
    contents = NO_JSON_OBJECT | {"cut": good[: len(good) // 2].encode(), "directory": b"directory"}
    contents |= {
        f"key {key} is {json.dumps(value)}": json.dumps(document | {key: value}).encode()
        for key in document
        for value in (None, 5, [], "x")
    }
    problems = {}
    for number, (name, content) in enumerate(contents.items()):
        workspace = Workspace.create(tmp_path / str(number))
        path = workspace.root / BAD_FILE
        if name == "directory":
            path.mkdir()
        elif content is not None:
            path.write_bytes(content)
        result = run_cli(argv, workspace)
        found = [*traceback_problems(result), *error_report_problems(result, json_expected=False)]
        found += misplaced_error_problems(result)
        if not name.startswith("key "):
            if result.exit_code != 1:
                found.append(f"the file is useless, but the run exits {result.exit_code}")
            if BAD_FILE not in result.stdout + result.stderr:
                found.append("no message names the file")
        problems[name] = found
    settle(option, problems, ACCEPTED_INPUTS, INPUT_RULE)


FOLDER_MODES = [mode for mode in IN_PROCESS if any(argument.endswith("_dir}") for argument in mode.argv)]


@pytest.mark.parametrize("mode", FOLDER_MODES, ids=mode_ids(FOLDER_MODES))
def test_damaged_file_next_to_good_ones_stops_nothing(mode, tmp_path):
    """A folder of snapshots can hold a cut file or a file of another tool. The good files stay usable."""
    workspace = Workspace.create(tmp_path / "healthy")
    healthy = run_cli(mode.argv, workspace)
    good = workspace.make_snapshot().read_text(encoding="utf-8")
    document = json.loads(good)
    contents = NO_JSON_OBJECT | {"cut": good[: len(good) // 2].encode()}
    contents |= {
        f"key {key} is {json.dumps(value)}": json.dumps(document | {key: value}).encode()
        for key in document
        for value in (None, 5, [], [5], "x")
    }
    del contents["missing"]
    problems = {}
    for number, (name, content) in enumerate(contents.items()):
        workspace = Workspace.create(tmp_path / str(number))
        folder = workspace.root / "inputs" / "snapshots"
        shutil.copytree(tmp_path / "healthy" / "work" / "inputs", workspace.root / "inputs")
        if mode.name.startswith("prune"):
            shutil.rmtree(workspace.root / "inputs")
            workspace.expand(mode.argv)
        (folder / "contract_one_dv_contract_one_20260204_100000.json").write_bytes(content)
        result = run_cli(mode.argv, workspace)
        found = [*traceback_problems(result), *error_report_problems(result, json_expected=False)]
        if result.exit_code == 1 != healthy.exit_code:
            found.append("one damaged file stops the run")
        problems[name] = found
    settle(mode.name, problems, (), INPUT_RULE)


def test_every_path_option_is_in_a_fault_test():
    """An option that takes a path is read by a case of part 4 or written by a case of part 3."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True, enable_autocomplete=False)
    tested = {argument for mode in IN_PROCESS for argument in mode.argv}
    tested |= {argument for mode in IN_PROCESS for options in _write_options(mode).values() for argument in options}
    tested |= {argument for argv, _ in READ_CASES.values() for argument in argv}
    missing = []
    for action in parser._actions:
        hint = f"{action.metavar} {action.dest}"
        if (
            action.nargs == 0
            or action.choices
            or not re.search(r"(?<!pro)file|path|json|dir\b|output", hint, re.IGNORECASE)
        ):
            continue
        if not tested & set(action.option_strings):
            missing.append(action.option_strings[-1])
    assert not missing, (
        f"No fault test covers these options that take a path: {missing}.\n"
        "Why: a wrong path or a damaged file is the most common user error, and it must give a clear message.\n"
        "Fix: add an option that reads a file to READ_OPTIONS, and one that writes to _write_options()."
    )

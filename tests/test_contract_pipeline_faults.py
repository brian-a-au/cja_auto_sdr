"""Failures inside the tool itself: a stage of the pipeline raises, and the run must say so.

A broad ``except`` in ``src`` is a promise that a failure there is reported. The tests find
every function that is called under such an ``except`` by a trace of a healthy run, let
each one raise once, and check what the user sees. A new stage or writer is covered with no edit.
"""

from __future__ import annotations

import ast
import functools
import json
import re
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import CodeType, FrameType, SimpleNamespace
from typing import NamedTuple
from unittest.mock import patch

import httpx
import pytest

import cja_auto_sdr
from tests.contract_harness import DV_ID, DV_ID_2, MODES, MODES_BY_NAME, CliResult, Workspace, run_cli, with_slashes
from tests.contract_notion import NOTION_ENV, FakeNotion
from tests.contract_run_oracles import (
    Accepted,
    error_report_problems,
    hidden_failure_problems,
    report_files,
    settle,
    traceback_problems,
)

PACKAGE = str(Path(cja_auto_sdr.__file__).resolve().parent)
LIBRARIES = ("api", "core", "inventory", "output")
"""Folders whose functions work the same in every mode. Their stages fail in one mode only, the cheapest."""
SUMMARY = "run_summary.json"
WITH_SUMMARY = ("--run-summary-json", SUMMARY)


class Run(NamedTuple):
    """One command line whose stages fail. *known* names the run that already covers the stages that both have."""

    name: str
    argv: tuple[str, ...]
    known: str = ""
    env: tuple[tuple[str, str], ...] = ()


INVENTORIES = ("--include-segments", "--include-calculated")
RICH = {
    "sdr": ("--format", "json", *INVENTORIES, "--show-timings", *WITH_SUMMARY),
    "quality_report": WITH_SUMMARY,
    "batch": ("--format", "json", *WITH_SUMMARY),
}
"""Options that switch more stages on."""
SDR = next(mode.argv for mode in MODES if mode.name == "sdr")
RUNS = {
    run.name: run
    for run in (
        *(
            Run(
                mode.name,
                (*mode.argv, *RICH.get(mode.name, ())),
                "sdr" if mode.name in ("sdr_inventory_only", "batch") else "",
            )
            for mode in MODES
            if not mode.subprocess_only
        ),
        Run("sdr in all formats", (*SDR, "--format", "all", *INVENTORIES, *WITH_SUMMARY), "sdr"),
        Run("sdr in git", (*SDR, "--format", "json", "--git-commit", "--git-dir", "history", *WITH_SUMMARY), "sdr"),
        # Windows has only this lock, and its stages must fail in a test on every system.
        Run("org_stats with a lease", MODES_BY_NAME["org_stats"].argv, "org_stats", (("CJA_LOCK_BACKEND", "lease"),)),
    )
}


class Stage(NamedTuple):
    """One function that is called under a broad ``except``."""

    caller: str
    home: str
    code: CodeType
    mistakes_only: bool = False
    """An ``except`` around the call lists the errors of a mistake in the code, and not every error."""

    @property
    def name(self) -> str:
        return f"{self.caller} -> {self.code.co_qualname}"

    @property
    def writes(self) -> bool:
        return Path(self.code.co_filename).is_relative_to(Path(PACKAGE, "output"))


@functools.cache
def guarded_lines(path: str) -> tuple[frozenset[int], frozenset[int]]:
    """The lines of the ``try`` bodies of a module that catch every error, and those that catch a mistake in the code.

    An ``except`` that ends in ``raise`` passes the failure on, so another place reports it.
    """
    every: set[int] = set()
    mistakes: set[int] = set()
    for node in ast.walk(ast.parse(Path(path).read_text(encoding="utf-8"))):
        for handler in node.handlers if isinstance(node, ast.Try) else ():
            types = ast.walk(handler.type) if handler.type else [ast.Name("BaseException")]
            names = {getattr(part, "id", getattr(part, "attr", "")) for part in types}
            broad = any(name in ("Exception", "BaseException") or name.endswith("_EXCEPTIONS") for name in names)
            mistake = not broad and {"KeyError", "TypeError", "ValueError"} <= names
            if (broad or mistake) and not isinstance(handler.body[-1], ast.Raise):
                body = range(node.body[0].lineno, (node.body[-1].end_lineno or 0) + 1)
                (mistakes if mistake else every).update(body)
    return frozenset(every), frozenset(mistakes)


def _stage_of(frame: FrameType) -> Stage | None:
    """The stage that a call enters, or None when the call is not one."""
    code, caller = frame.f_code, frame.f_back
    if not code.co_filename.startswith(PACKAGE) or code.co_name.startswith("<"):
        return None
    while caller is not None and caller.f_code.co_name in ("<genexpr>", "<lambda>"):
        caller = caller.f_back
    if caller is None:
        return None
    path = caller.f_code.co_filename
    in_pool = Path(path).parts[-2:] == ("futures", "thread.py")
    if in_pool:
        return Stage(caller.f_code.co_qualname, "", code)
    if not path.startswith(PACKAGE):
        return None
    every, mistakes = guarded_lines(path)
    if caller.f_lineno not in every | mistakes:
        return None
    home = Path(path).relative_to(PACKAGE).parts[0]
    return Stage(caller.f_code.co_qualname, home, code, caller.f_lineno in mistakes)


class Tracer:
    """Calls ``on_stage`` for each stage that a run enters. An exception from there comes out of the stage."""

    def __init__(self, on_stage: Callable[[Stage], None], only: CodeType | None = None) -> None:
        self.on_stage, self.only = on_stage, only
        # run_cli() hides the tracer of coverage during the run, so it is read here, before the run.
        self.before = sys.gettrace(), threading.gettrace()

    def _trace(self, frame: FrameType, _event: str, _argument: object) -> None:
        if self.only is not None and frame.f_code is not self.only:
            return
        stage = _stage_of(frame)
        if stage is not None:
            self.on_stage(stage)

    def start(self) -> None:
        threading.settrace(self._trace)
        sys.settrace(self._trace)

    def stop(self) -> None:
        sys.settrace(self.before[0])
        threading.settrace(self.before[1])


class StageError(RuntimeError):
    """An error that nobody expects. An ``except`` with a list of types that misses it lets it through."""


class StageMistakeError(StageError, TypeError, ValueError):
    """The same for a handler that catches only the errors of a mistake in the code."""


DENIED = "/contract/denied.file"
STAGE_TEXT = "the stage failed"
FAULTS: dict[str, Callable[[], Exception]] = {
    "StageError": lambda: StageError(STAGE_TEXT),
    "StageMistakeError": lambda: StageMistakeError(STAGE_TEXT),
    "PermissionError": lambda: PermissionError(13, "Permission denied", DENIED),
}


def unlisted_file_problems(result: CliResult) -> list[str]:
    """The run summary names every report that the run wrote, also when the run fails later."""
    if SUMMARY not in result.written:
        return []
    listed = result.written[SUMMARY].read_text(encoding="utf-8")
    names = {Path(name).parts[0] for name in report_files(result)} - {SUMMARY, "history"}
    return [f"the run wrote {name}, but its summary does not list it" for name in sorted(names) if name not in listed]


REPORT_FILE = re.compile(r"[^\s/'\"]+\.(?:xlsx|csv|json|html|md)\b")
LOG_RECORD = re.compile(r"\d{4}-\d\d-\d\d[ T]")
TRACE_END = re.compile(r"\bStage(?:Mistake)?Error: ")
ERROR_RECORD = re.compile(r"^(?:\W*|.* - )(?:ERROR|CRITICAL)\b.*", re.MULTILINE)


def ignored_error_problems(result: CliResult) -> list[str]:
    """An error is a failure of the run. A part that may be missing gets a warning."""
    record = ERROR_RECORD.search(result.stdout + "\n" + result.stderr) if result.exit_code != 1 else None
    return [f"the run reports an error and still exits {result.exit_code}: {record[0].strip()!r}"] if record else []


def second_error_problems(result: CliResult, cause: str) -> list[str]:
    """A run that fails names the first cause, not an error that its own ``except`` block made later.

    The records and the traceback of the log do not count, because a user reads the message at the end.
    """
    lines = [line for line in (result.stdout + "\n" + result.stderr).splitlines() if line.strip()]
    shown = [line for line in lines if not LOG_RECORD.match(line) and not TRACE_END.search(line)]
    if result.exit_code != 1 or any(cause in line for line in shown):
        return []
    return [f"the run fails, but no message has the text {cause!r} of the failure. The last one is {shown[-1:]}"]


def wrong_file_problems(result: CliResult) -> list[str]:
    """After the file DENIED could not be written, no message about a denied file names another report."""
    text = with_slashes(result.stdout + "\n" + result.stderr)
    lines = [line for line in text.splitlines() if "denied writing" in line]
    named = {name for line in lines for name in REPORT_FILE.findall(line)}
    return [f"the message names {name}, but another file could not be written" for name in sorted(named)]


STAGE_RULE = (
    "Why: a stage that fails without a word leaves a report that looks complete, and a program that reads the exit "
    "code goes on with it.\n"
    "Fix: in the except block, return a failed result with the text of the error and the files that are finished, "
    "or write a warning that names the missing part. Do not only log it at the level DEBUG."
)
_REPORT_IS_THERE = "The report itself was written, and an error line follows."
ACCEPTED_STAGES = (
    Accepted(
        "sdr",
        r"process_single_dataview -> (_build_sdr_metadata_dataframe|QualityStatus\.metadata_rows) .*",
        "reports an error and still exits 0: .* creating metadata",
        "The metadata part of the report then says that it could not be made. The components are complete.",
    ),
    Accepted(
        "sdr",
        r"process_single_dataview\.<locals>\._build_(derived|calculated|segments)_inventory -> .*",
        "reports an error and still exits 0: .* inventory:",
        "An inventory is an optional part. The report has its status, and the run goes on.",
    ),
    Accepted(
        "library",
        "make_api_call_with_retry -> .*",
        "reports an error and still exits 0: .* non-retryable",
        "The next way to read the same data works, so nothing is missing.",
    ),
    Accepted(
        "library",
        "initialize_cja -> .* StageError",
        "no message has the text .* Failed to initialize CJA connection",
        "The function gives its caller only None. It writes the cause to the console before, as an ERROR record.",
    ),
    Accepted(
        "library",
        "test_profile -> _watch_product_answers StageError",
        "no message has the text",
        "The live test says that Adobe answered and that the answer could not be read. The standard fixes that text.",
    ),
    Accepted(
        "library",
        r"LockInfo\._(parse_best_effort -> LockInfo\._from_modern_dict|from_modern_dict -> LockInfo\._coerce_pid) .*",
        "nothing says that a part is missing",
        "The lock could not read its own metadata one time. It writes them again, and the report is complete.",
    ),
    Accepted("sdr", "main -> write_run_summary_output .*", "claims success", _REPORT_IS_THERE),
    Accepted("sdr in git", "_refetch_git_snapshot_for_commit -> .*", "claims success", _REPORT_IS_THERE),
    Accepted(
        "sdr in all formats",
        "process_single_dataview -> csv_bundle_size PermissionError",
        "no message names",
        "The function only adds up the file sizes that the summary shows. All files are complete.",
    ),
)


def _stages(run: Run, folder: Path) -> tuple[CliResult, dict[str, Stage]]:
    """The healthy run of a command line, and the stages that it enters."""
    env = dict(run.env)
    before = run_cli(
        run.argv, Workspace.create(folder / "warm"), env=env
    )  # Imports and caches of the first run are no stages.
    found: dict[str, Stage] = {}

    def remember(stage: Stage) -> None:
        found[stage.name] = stage

    healthy = run_cli(run.argv, Workspace.create(folder / "healthy"), env=env, patches=[lambda: Tracer(remember)])
    assert healthy.exit_code == before.exit_code
    if run.name in RICH:
        assert healthy.exit_code != 1, healthy.describe()
    return healthy, found


def _fail(run: Run, stage: Stage, fault: str, workspace: Workspace) -> CliResult:
    left = [1]

    def on_stage(entered: Stage) -> None:
        if entered == stage and left:
            left.pop()
            error = FAULTS["StageMistakeError" if fault == "StageError" and stage.mistakes_only else fault]()
            raise error

    return run_cli(run.argv, workspace, env=dict(run.env), patches=[lambda: Tracer(on_stage, stage.code)])


def _stage_problems(run: Run, healthy: CliResult, stage: Stage, folder: Path) -> Iterator[tuple[str, list[str]]]:
    for fault in ("StageError", "PermissionError") if stage.writes else ("StageError",):
        result = _fail(run, stage, fault, Workspace.create(folder / f"{abs(hash(stage))} {fault}"))
        found = [*traceback_problems(result), *error_report_problems(result, json_expected=False)]
        found += [*hidden_failure_problems(result, healthy), *ignored_error_problems(result)]
        if not unlisted_file_problems(healthy):
            found += unlisted_file_problems(result)
        if fault == "StageError":
            found += second_error_problems(result, STAGE_TEXT)
        if fault == "PermissionError" and DENIED not in with_slashes(result.stdout + result.stderr):
            found.append("no message names the file that could not be written")
        if fault == "PermissionError":
            found += wrong_file_problems(result)
        yield f"{stage.name} {fault}", found


@pytest.mark.parametrize("name", RUNS)
def test_stage_that_raises_is_reported(name, tmp_path):
    run = RUNS[name]
    healthy, stages = _stages(run, tmp_path)
    if run.known not in ("", name):
        for known in _stages(RUNS[run.known], tmp_path / "known")[1]:
            stages.pop(known, None)
    problems: dict[str, list[str]] = {}
    for stage in stages.values():
        if stage.home not in LIBRARIES:
            problems.update(_stage_problems(run, healthy, stage, tmp_path))
    settle(name, problems, ACCEPTED_STAGES, STAGE_RULE)


def test_library_stage_that_raises_is_reported(tmp_path):
    """The stages that many modes share. Each one fails in the smallest run that has it."""
    runs = {name: _stages(run, tmp_path / name) for name, run in RUNS.items()}
    chosen = {
        stage: name
        for name, (_, stages) in sorted(runs.items(), key=lambda item: -len(item[1][1]))
        for stage in stages.values()
        if stage.home in LIBRARIES
    }
    assert chosen, "The trace of the healthy runs found no stage. Look at Tracer."
    problems: dict[str, list[str]] = {}
    for stage, name in chosen.items():
        problems.update(_stage_problems(RUNS[name], runs[name][0], stage, tmp_path / name))
    settle("library", problems, ACCEPTED_STAGES, STAGE_RULE)


# ---------------------------------------------------------------------------
# Notion
# ---------------------------------------------------------------------------


def _refusal(status: int, code: str) -> Callable[[httpx.Request], httpx.Response]:
    body = {"object": "error", "status": status, "code": code, "message": f"Notion said {code}"}
    return lambda request: httpx.Response(status, json=body, request=request)


def _no_connection(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("The connection failed", request=request)


NOTION_FAULTS = {
    "HTTP 400": _refusal(400, "validation_error"),
    "HTTP 401": _refusal(401, "unauthorized"),
    "HTTP 403": _refusal(403, "restricted_resource"),
    "HTTP 404": _refusal(404, "object_not_found"),
    "HTTP 409": _refusal(409, "conflict_error"),
    "HTTP 429": _refusal(429, "rate_limited"),
    "HTTP 500": _refusal(500, "internal_server_error"),
    "HTTP 502 with HTML": lambda request: httpx.Response(502, text="<html>Bad gateway</html>", request=request),
    "HTTP 503": _refusal(503, "service_unavailable"),
    "no connection": _no_connection,
}
_NEW_DATABASE = ("--notion-create-database",)
NOTION_COMMANDS = {
    "sdr": (*SDR, "--format", "notion", *_NEW_DATABASE),
    "batch": ("--batch", DV_ID, DV_ID_2, "--format", "notion", "--continue-on-error", *WITH_SUMMARY),
    "push": ("--push-to-notion", "{sdr_json}", *_NEW_DATABASE),
    "org report": ("--org-report", "--format", "notion", *_NEW_DATABASE),
}


class FailingNotion(FakeNotion):
    """Answers the request with the given number, and every repetition of it, with a fault."""

    def __init__(self, position: int | None = None, fault: str = "") -> None:
        super().__init__()
        self.position, self.fault = position, fault
        self.seen: list[tuple[str, str, bytes]] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        key = (request.method, request.url.path, request.content)
        if key not in self.seen:
            self.seen.append(key)
        if self.seen.index(key) == self.position:
            return NOTION_FAULTS[self.fault](request)
        return super().answer(request)


NOTION_RULE = (
    "Why: a token that has expired or a page that is not shared is a common user error. The user must read what to do, "
    "and the other data views of a batch must still be published.\n"
    "Fix: call the client inside the try block that raises NotionAPIError(_friendly_notion_error_message(exc)), and "
    "return a failed result in a worker. A library never exits the process."
)


@pytest.fixture
def no_waiting(monkeypatch):
    """The retries of the tool and of notion_client wait for seconds."""
    for module in ("cja_auto_sdr.output.writers.notion", "notion_client.client"):
        monkeypatch.setattr(f"{module}.time", SimpleNamespace(sleep=lambda _seconds: None))


def _notion_problems(result: CliResult) -> list[str]:
    found = [*traceback_problems(result), *error_report_problems(result, json_expected=False)]
    if result.exit_code != 1:
        found.append(f"nothing or not all was published, but the run exits {result.exit_code}")
    if not re.search("notion", result.stdout + result.stderr, re.IGNORECASE):
        found.append("no message says that Notion is the problem")
    return found


def _data_views_with_a_result(result: CliResult) -> set[str]:
    summary = result.written.get(SUMMARY)
    entries = json.loads(summary.read_text(encoding="utf-8"))["results"] if summary else []
    return {entry["data_view_id"] for entry in entries}


@pytest.mark.parametrize("command", NOTION_COMMANDS)
def test_notion_failure_is_reported(command, no_waiting, tmp_path):
    argv = NOTION_COMMANDS[command]
    healthy = FailingNotion()
    result = run_cli(argv, Workspace.create(tmp_path / "healthy"), env=NOTION_ENV, patches=[healthy.patcher])
    assert result.exit_code == 0, result.describe()
    problems: dict[str, list[str]] = {}
    for number, fault in enumerate(NOTION_FAULTS):
        notion = FailingNotion(number % len(healthy.seen), fault)
        workspace = Workspace.create(tmp_path / fault)
        result = run_cli(argv, workspace, env=NOTION_ENV, patches=[notion.patcher])
        found = _notion_problems(result)
        if command == "batch" and (missing := {DV_ID, DV_ID_2} - _data_views_with_a_result(result)):
            found.append(f"the run has no result for {missing}, although each data view must run on its own")
        problems[f"{fault} for request {notion.position}"] = found
    missing_package = patch.dict(sys.modules, {"notion_client": None})
    for case, env, patches in (("no token", {}, []), ("no package", NOTION_ENV, [lambda: missing_package])):
        result = run_cli(argv, Workspace.create(tmp_path / case), env=env, patches=patches)
        problems[case] = _notion_problems(result)
    settle(command, problems, (), NOTION_RULE)

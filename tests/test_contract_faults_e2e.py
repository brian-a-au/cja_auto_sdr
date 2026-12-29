"""Faults that need real processes: worker processes, closed pipes, no terminal, and signals.

The rules are in ``contract_run_oracles``, as for ``test_contract_faults.py``. Every run has a
time limit, so a command that waits for ever is a failure.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time

import pytest

from tests.contract_harness import (
    DELAY_MARKER_VARIABLE,
    DV_ID,
    MODES_BY_NAME,
    START_METHOD_VARIABLE,
    CliResult,
    Workspace,
    child_text,
    healthy_org,
    mode_ids,
    run_cli,
    run_cli_subprocess,
    subprocess_environment,
)
from tests.contract_run_oracles import (
    error_report_problems,
    json_document,
    stream_problems,
    traceback_problems,
)

TIME_LIMIT = 90
JSON_STDOUT = ("--format", "json", "--output", "-")
SERVER_ERROR = {"status": 500, "body": {"statusCode": 500, "errorCode": "internal", "message": "The service failed"}}

LONG_MODES = [MODES_BY_NAME[name] for name in ("batch", "org_report", "watch")]
"""The modes that a user stops with Ctrl+C or that a scheduler stops with SIGTERM."""


def _start(argv, workspace, org, env=None) -> subprocess.Popen:
    # A background job starts with SIGINT ignored, and a child process inherits that. A handler is not inherited.
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return subprocess.Popen(
            [sys.executable, "-u", "-m", "cja_auto_sdr", *workspace.expand(argv)],
            cwd=workspace.root,
            env=subprocess_environment(workspace, org, env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            # Windows can then send Ctrl+Break to this process alone.
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    finally:
        signal.signal(signal.SIGINT, previous)


def _finish(process: subprocess.Popen, argv) -> CliResult:
    try:
        out, err = process.communicate(timeout=TIME_LIMIT)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        process.kill()
        out, err = process.communicate()
        pytest.fail(f"The command did not end in {TIME_LIMIT} s.\n{child_text(err)[-2000:]}")
    return CliResult(tuple(argv), process.returncode, child_text(out), child_text(err), {})


@pytest.mark.parametrize(
    "options",
    [(), ("--quiet",), ("--format", "json", "--log-format", "json"), ("--run-summary-json", "-", "--show-timings")],
    ids=" ".join,
)
def test_batch_with_real_workers_keeps_the_streams_clean(options, tmp_path):
    """Worker processes have their own logging and progress code, which a run in one process cannot test."""
    argv = (*MODES_BY_NAME["batch"].argv, "--workers", "2", *options)
    result = run_cli_subprocess(argv, Workspace.create(tmp_path))
    assert result.exit_code == 0, result.describe()
    problems = [*traceback_problems(result), *stream_problems(result)]
    problems = [problem for problem in problems if "both a log record" not in problem]  # ACCEPTED_STREAMS, batch
    assert not problems, f"{problems}\n{result.describe()}"


def test_batch_with_real_workers_reports_the_failed_data_view(tmp_path):
    org = healthy_org().fail("dv_contract_two/metrics$", **SERVER_ERROR)
    argv = (*MODES_BY_NAME["batch"].argv, "--workers", "2", "--format", "json", "--continue-on-error")
    result = run_cli_subprocess(argv, Workspace.create(tmp_path), org=org)
    problems = [*traceback_problems(result), *error_report_problems(result, json_expected=True)]
    assert result.exit_code == 1, result.describe()
    assert not problems, f"{problems}\n{result.describe()}"
    assert any("dv_contract_one" in name for name in result.written), "The healthy data view has no report"


SMALL_CHARACTER_SET = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0", START_METHOD_VARIABLE: "spawn"}
"""A pipe on Windows. Its encoding has no check mark and no arrow, and a new worker process does not get the settings
that the main process made for its own streams."""


@pytest.mark.parametrize(
    ("argv", "exit_code", "shown"),
    [
        ((*MODES_BY_NAME["batch"].argv, "--workers", "2"), 0, r"\u2713 dv_contract_two"),
        ((DV_ID, "--format", "json"), 0, r"\u2713 CJA connection"),
        (("--profile-add", "new"), 1, r"Console \u2192 Project"),
    ],
    ids=["batch", "sdr", "profile_add"],
)
def test_a_character_that_the_output_lacks_stops_nothing(argv, exit_code, shown, tmp_path):
    result = run_cli_subprocess(argv, Workspace.create(tmp_path), env=SMALL_CHARACTER_SET)
    assert "UnicodeEncodeError" not in result.stdout + result.stderr, result.describe()
    assert not traceback_problems(result), result.describe()
    assert result.exit_code == exit_code, result.describe()
    assert shown in result.stdout, f"The line is lost, or its character was replaced.\n{result.describe()}"


def test_a_character_that_the_output_lacks_leaves_the_json_valid(tmp_path):
    """The escapes in a JSON document are those of JSON, so a program reads the same names."""
    org = healthy_org()
    org.data_views[0]["name"] = name = "caf\u00e9 \u540d\u524d \U0001f600 \u0081"
    result = run_cli_subprocess((DV_ID, *JSON_STDOUT), Workspace.create(tmp_path), org=org, env=SMALL_CHARACTER_SET)
    assert result.exit_code == 0, result.describe()
    document = json_document(result.stdout)
    assert document is not None, result.describe()
    assert name in json.dumps(document, ensure_ascii=False), result.describe()


@pytest.mark.skipif(os.name != "posix", reason="Windows has no SIGTERM and no process groups")
@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM], ids=lambda item: item.name)
@pytest.mark.parametrize("mode", LONG_MODES, ids=mode_ids(LONG_MODES))
def test_signal_ends_a_long_run(mode, stop, tmp_path):
    """Ctrl+C reaches the whole process group. A scheduler sends SIGTERM to the main process only."""
    workspace = Workspace.create(tmp_path)
    marker = tmp_path / "request_started"
    slow = healthy_org().fail(r"/(metrics|dimensions)$", delay=3)
    process = _start(mode.argv, workspace, slow, {DELAY_MARKER_VARIABLE: str(marker)})
    deadline = time.monotonic() + TIME_LIMIT
    while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)
    assert process.poll() is None, _finish(process, mode.argv).describe()
    os.killpg(process.pid, stop) if stop == signal.SIGINT else process.send_signal(stop)
    result = _finish(process, mode.argv)
    assert result.exit_code == (0 if mode.name == "watch" else 128 + stop), result.describe()
    assert not traceback_problems(result), result.describe()
    if not mode.subprocess_only:
        again = run_cli(mode.argv, workspace)
        assert again.exit_code == 0, f"The stopped run blocks the next one, e.g. with its lock.\n{again.describe()}"


@pytest.mark.skipif(os.name != "posix", reason="Windows has no process groups")
def test_ctrl_c_reaches_a_worker_that_waits_for_its_next_data_view(tmp_path):
    """One worker is done and idle, and the other one still waits for the service."""
    workspace = Workspace.create(tmp_path)
    marker = tmp_path / "request_started"
    slow = healthy_org().fail("dv_contract_one/(metrics|dimensions)$", delay=5)
    argv = (*MODES_BY_NAME["batch"].argv, "--workers", "2", "--format", "json")
    process = _start(argv, workspace, slow, {DELAY_MARKER_VARIABLE: str(marker)})
    deadline = time.monotonic() + TIME_LIMIT
    while process.poll() is None and time.monotonic() < deadline:
        logs = "".join(path.read_text("utf-8") for path in workspace.root.rglob("SDR_Batch_Generation_*.log"))
        if marker.exists() and "dv_contract_two: SUCCESS" in logs:
            break  # The main process has the result, so that worker asks for the next data view.
        time.sleep(0.05)
    assert process.poll() is None, _finish(process, argv).describe()
    os.killpg(process.pid, signal.SIGINT)
    result = _finish(process, argv)
    assert result.exit_code == 128 + signal.SIGINT, result.describe()
    assert not traceback_problems(result), result.describe()


PIPE_MODES = [
    MODES_BY_NAME[name] for name in ("list_dataviews", "exit_codes", "sdr", "quality_report", "org_report", "diff")
]


@pytest.mark.skipif(os.name != "posix", reason="Windows reports a closed pipe in another way")
@pytest.mark.parametrize("mode", PIPE_MODES, ids=mode_ids(PIPE_MODES))
def test_reader_that_closes_the_pipe_early_causes_no_traceback(mode, tmp_path):
    """As in ``cja_auto_sdr --list-dataviews | head -1``."""
    options = JSON_STDOUT if mode.network else ()
    process = _start((*mode.argv, *options), Workspace.create(tmp_path), healthy_org())
    process.stdout.close()
    process.stdout = None
    _, err = process.communicate(timeout=TIME_LIMIT)
    result = CliResult(mode.argv, process.returncode, "", child_text(err), {})
    assert not traceback_problems(result), result.describe()
    assert "Exception ignored" not in result.stderr, result.describe()
    # The reader wanted no more lines, so there is no failure to report.
    assert not re.search(r"^\W*(ERROR|FAILED)|\"error\"", result.stderr, re.MULTILINE), result.describe()


@pytest.mark.parametrize(
    "argv", [("--interactive",), ("--profile-add", "new"), ("--profile-add", "contract")], ids=" ".join
)
def test_question_without_a_terminal_is_an_error(argv, tmp_path):
    """A question on a closed stdin must not wait, and must not end in a traceback."""
    result = run_cli_subprocess(argv, Workspace.create(tmp_path), timeout=TIME_LIMIT)
    assert result.exit_code in (0, 1, 130), result.describe()  # 0: the interactive mode was cancelled.
    assert not traceback_problems(result), result.describe()


def test_watch_reports_a_failed_sign_in(tmp_path):
    org = healthy_org().fail("/ims/token/v3$", **{"raise": "ConnectionError"})
    result = run_cli_subprocess(MODES_BY_NAME["watch"].argv, Workspace.create(tmp_path), org=org)
    assert result.exit_code == 1, result.describe()
    problems = [*traceback_problems(result), *error_report_problems(result, json_expected=False)]
    assert not problems, f"{problems}\n{result.describe()}"
    assert not result.stdout, "stdout is only for events"


def test_watch_writes_one_json_event_per_line(tmp_path):
    workspace = Workspace.create(tmp_path)
    process = _start(MODES_BY_NAME["watch"].argv, workspace, healthy_org())
    line = child_text(process.stdout.readline())
    process.send_signal(signal.SIGTERM if os.name == "posix" else signal.CTRL_BREAK_EVENT)
    result = _finish(process, MODES_BY_NAME["watch"].argv)
    assert json_document(line) is not None, f"The first line is not a JSON event: {line!r}\n{result.describe()}"
    assert not traceback_problems(result), result.describe()

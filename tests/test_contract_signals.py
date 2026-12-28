"""Ctrl+C and SIGTERM work at every moment.

``--watch`` runs once for each line of its code, and the signal arrives at that line. The run must
end soon, with exit code 0, whole output lines and the signal handlers of the caller.
A second rule covers what a line cannot show: the inside of ``threading``.
"""

from __future__ import annotations

import ast
import json
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from types import FrameType, SimpleNamespace
from typing import Any

import pytest

import cja_auto_sdr
from cja_auto_sdr.cli.commands import watch
from tests.contract_harness import DV_ID, DV_ID_2, CliResult, Workspace, run_cli

SOURCE = Path(cja_auto_sdr.__file__).parent
SIGNALS = (signal.SIGINT, signal.SIGTERM)
STOP_WITHIN = 1.0
"""Seconds that ``--watch`` may sleep after the signal."""


class SignalAtLine:
    """Sends a signal when the given number of lines of ``watch.py`` ran, and keeps the time.

    ``time.sleep`` only moves the clock. Before the signal it moves by minutes, so that an hour is a few steps.
    """

    def __init__(self, position: int, signum: int):
        self.position, self.signum = position, signum
        self.lines: list[int] = []
        self.now = 1000.0
        self.sent_at: float | None = None

    def start(self) -> None:
        self.real_time, self.real_trace = watch.time, sys.gettrace()
        watch.time = SimpleNamespace(sleep=self._sleep, monotonic=lambda: self.now, time=lambda: self.now)
        sys.settrace(self._trace)

    def stop(self) -> None:
        sys.settrace(self.real_trace)
        watch.time = self.real_time

    def _sleep(self, seconds: float) -> None:
        self.now += seconds if self.sent_at is not None else 1000
        if self.sent_at is not None and self.now > self.sent_at + STOP_WITHIN:
            raise AssertionError(f"--watch still sleeps {self.now - self.sent_at:.1f} s after the signal")

    def _trace(self, frame: FrameType, _event: str, _argument: Any) -> Callable[..., Any] | None:
        return self._line if frame.f_code.co_filename == watch.__file__ else None

    def _line(self, frame: FrameType, event: str, _argument: Any) -> Callable[..., Any]:
        # Before the handlers are there, a signal stops the whole test process.
        if event == "line" and watch._previous_handlers and signal.SIGTERM in watch._previous_handlers:
            if len(self.lines) == self.position and self.sent_at is None:
                self.sent_at = self.now
                signal.raise_signal(self.signum)
            self.lines.append(frame.f_lineno)
        return self._line


@pytest.fixture
def handlers():
    """Handlers of the caller, which are not the defaults."""

    def of_the_caller(_signum: int, _frame: Any) -> None:
        raise AssertionError("The signal went to the handler of the caller, while --watch was running.")

    old = {signum: signal.signal(signum, of_the_caller) for signum in SIGNALS}
    yield of_the_caller
    for signum, handler in old.items():
        signal.signal(signum, handler)


def _watch(workspace: Workspace, position: int, signum: int) -> tuple[CliResult, SignalAtLine]:
    watch._stop_requested.clear()
    watch._stop_reason_holder.clear()
    sender = SignalAtLine(position, signum)
    argv = ("--watch", DV_ID, DV_ID_2, "--interval", "1h")
    return run_cli(argv, workspace, patches=[lambda: sender]), sender


def test_watch_stops_at_every_line(handlers, tmp_path):
    """The first run gets the signal in its third cycle and notes the lines. Then each line gets a signal."""
    workspace = Workspace.create(tmp_path)
    result, noted = _watch(workspace, 300, signal.SIGTERM)
    assert result.exit_code == 0, result.describe()
    positions = sorted({noted.lines.index(line) for line in set(noted.lines)})
    assert len(positions) > 30, "Almost no line was noted. Look at SignalAtLine."
    problems = []
    for number, position in enumerate(positions):
        signum = SIGNALS[number % 2]
        result, sender = _watch(workspace, position, signum)
        where = f"{signum.name} at watch.py:{noted.lines[position]}"
        if sender.sent_at is None:
            problems.append(f"{where}: the signal was not sent")
        if result.escaped is not None or result.exit_code != 0:
            problems.append(f"{where}: exit code {result.exit_code}, {result.escaped!r}")
        problems += [f"{where}: {one.name} is not back" for one in SIGNALS if signal.getsignal(one) is not handlers]
        for line in result.stdout.splitlines():
            json.loads(line)
        for one in SIGNALS:
            signal.signal(one, handlers)
    assert not problems, (
        "--watch must end soon after a signal, whatever it does at that moment, and give the signal handlers back:\n"
        + "\n".join(problems)
    )


LOCKS = {"Event", "Lock", "RLock", "Condition", "Semaphore", "BoundedSemaphore", "Barrier"}


def test_a_signal_handler_shares_no_lock_with_the_code_that_it_stops():
    """A handler runs between two steps of the main thread. When that thread holds the lock, the program hangs."""
    problems = []
    handlers_found = 0
    for path in SOURCE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        if not any(ast.unparse(call.func) in {"signal.signal", "signal.setitimer"} for call in calls):
            continue
        handlers_found += 1
        problems += [
            f"{path.relative_to(SOURCE)}:{call.lineno}: {ast.unparse(call)}"
            for call in calls
            if ast.unparse(call.func).rsplit(".", 1)[-1] in LOCKS
        ]
    assert handlers_found, "No module installs a signal handler any more. Remove this rule."
    assert not problems, (
        "A module that installs a signal handler must not use threading.Event or a lock: set() in the handler waits "
        f"for the lock that wait() holds in the same thread. Set a plain attribute and poll it: {problems}"
    )

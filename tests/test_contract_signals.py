"""Ctrl+C and SIGTERM work at every moment.

``--watch`` runs once for each line of its code, and the signal arrives at that line. The run must
end soon, with exit code 0, whole output lines and the signal handlers of the caller.
A second rule covers what a line cannot show: the inside of ``threading``.
"""

from __future__ import annotations

import ast
import contextlib
import json
import signal
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import FrameType, SimpleNamespace
from typing import Any

import pytest
import requests
from tqdm import tqdm

import cja_auto_sdr
from cja_auto_sdr.cli.commands import watch
from cja_auto_sdr.core.constants import (
    DEFAULT_API_FETCH_WORKERS,
    DEFAULT_BATCH_WORKERS,
    DEFAULT_ORG_REPORT_WORKERS,
)
from cja_auto_sdr.core.exceptions import LockOwnershipLostError
from cja_auto_sdr.core.locks.manager import LockManager
from tests.contract_harness import DV_ID, DV_ID_2, MODES, CliResult, Workspace, data_view, healthy_org, run_cli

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
        self.real_trace = sys.gettrace()  # Read before the run, because run_cli() hides the tracer of coverage.

    def start(self) -> None:
        self.real_time = watch.time
        self.after: set[str] = set()
        self.real_request = request = requests.Session.request

        def note(session: requests.Session, method: str, url: str, **kwargs: Any) -> Any:
            if self.sent_at is not None:
                self.after.update(dv_id for dv_id in (DV_ID, DV_ID_2) if dv_id in url)
            return request(session, method, url, **kwargs)

        requests.Session.request = note  # type: ignore[method-assign]
        watch.time = SimpleNamespace(sleep=self._sleep, monotonic=lambda: self.now, time=lambda: self.now)
        sys.settrace(self._trace)

    def stop(self) -> None:
        sys.settrace(self.real_trace)
        watch.time = self.real_time
        requests.Session.request = self.real_request  # type: ignore[method-assign]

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
        if len(sender.after) > 1:
            problems.append(f"{where}: the cycle went on with the other data views")
        for line in result.stdout.splitlines():
            json.loads(line)
        for one in SIGNALS:
            signal.signal(one, handlers)
    assert not problems, (
        "--watch must end soon after a signal, whatever it does at that moment, and give the signal handlers back:\n"
        + "\n".join(problems)
    )


MANY = [f"dv_many_{number:02d}" for number in range(40)]
INTERRUPTED_RUNS = {
    **{
        mode.name: mode.argv
        for mode in MODES
        if mode.network and not mode.subprocess_only and "notion" not in mode.name
    },
    "batch": ("--batch", *MANY, "--continue-on-error", "--workers", str(DEFAULT_BATCH_WORKERS)),
    "stats": (*MANY, "--stats"),
}
"""Every mode that calls Adobe. The two with a list of data views get many."""


def _most_late_requests(name: str, requests_for_one_report: int) -> int:
    """The requests that the running jobs may still send: the number of workers x the requests of one job.

    A job of ``--batch`` is one whole report. A job of the org report reads the metrics and the
    dimensions of one data view. In the other modes a job is one request.
    """
    if name == "batch":
        return DEFAULT_BATCH_WORKERS * requests_for_one_report
    if name in ("org_report", "org_stats"):
        return DEFAULT_ORG_REPORT_WORKERS * 2
    return DEFAULT_API_FETCH_WORKERS


def _wait_for_worker_threads() -> None:
    """A worker that outlives its run goes on in the folder of the test process, which is the repository."""
    for thread in threading.enumerate():
        if thread.name.startswith("ThreadPoolExecutor"):
            thread.join(30)


class InterruptAtRequest:
    """Presses Ctrl+C during the given API request, and counts the requests that start later.

    From then on no request ends before the main thread shuts its pool down. Otherwise a worker could end its job
    before the main thread wakes up, and take one more from the queue. The count would depend on the machine.

    Three gaps are not the fault of the tool, and none may decide the result:

    * A Ctrl+C just before the main thread starts to wait is noticed only when the wait ends. ``wake_up`` ends it.
    * Python drops a Ctrl+C that arrives in a cleanup callback, e.g. of a weak reference. ``dropped`` tells the test.
    * A Ctrl+C inside tqdm can leave the lock of the progress bars taken. The real workers of ``--batch`` are processes
      with a lock of their own, but here they are threads and would wait for ever. ``release_bar_lock`` gives it back.
    """

    def __init__(self, position: int):
        self.position = position
        self.seen = 0
        self.after = 0
        self.running = 0
        self.lock = threading.Lock()
        self.pool_is_shut_down = threading.Event()
        self.dropped = False

    def wait_for_the_shutdown(self) -> None:
        for _ in range(50):
            if self.pool_is_shut_down.wait(0.1):
                return
            self.wake_up()

    @staticmethod
    def wake_up() -> None:
        """Send a signal that does nothing. The main thread then also handles the Ctrl+C that it has not seen yet."""
        signal.pthread_kill(threading.main_thread().ident, signal.SIGURG)

    def release_bar_lock(self) -> None:
        with contextlib.suppress(RuntimeError):  # This thread does not hold the lock, or not any more.
            while True:
                self.bar_lock.release()

    def start(self) -> None:
        self.real_bar_lock = tqdm.get_lock()
        self.bar_lock = threading.RLock()
        tqdm.set_lock(self.bar_lock)
        self.real = request = requests.Session.request
        self.real_shutdown = shutdown = ThreadPoolExecutor.shutdown

        def tell(pool: ThreadPoolExecutor, wait: bool = True, *, cancel_futures: bool = False) -> None:
            if self.seen >= self.position and threading.current_thread() is threading.main_thread():
                self.release_bar_lock()
                shutdown(pool, wait=False, cancel_futures=cancel_futures)
                self.pool_is_shut_down.set()
            shutdown(pool, wait=wait, cancel_futures=cancel_futures)

        ThreadPoolExecutor.shutdown = tell  # type: ignore[method-assign]
        self.real_hook = hook = sys.unraisablehook

        def note(unraisable: Any) -> None:
            if issubclass(unraisable.exc_type, KeyboardInterrupt):
                self.dropped = True
            else:
                hook(unraisable)

        sys.unraisablehook = note

        def interrupt(session: requests.Session, method: str, url: str, **kwargs: Any) -> Any:
            with self.lock:
                self.seen += 1
                self.after += self.seen > self.position
                self.running += 1
                now = self.seen == self.position
            try:
                if now:
                    signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
                time.sleep(0.005)  # slower than the main thread, so the queue fills
                return request(session, method, url, **kwargs)
            finally:
                if self.seen >= self.position and threading.current_thread() is not threading.main_thread():
                    self.wait_for_the_shutdown()
                with self.lock:
                    self.running -= 1

        requests.Session.request = interrupt  # type: ignore[method-assign]

    def stop(self) -> None:
        self.running_at_exit = self.running
        self.pool_is_shut_down.set()
        _wait_for_worker_threads()  # When Ctrl+C lands inside Thread.start(), the executor does not wait for that one.
        tqdm.set_lock(self.real_bar_lock)
        requests.Session.request = self.real  # type: ignore[method-assign]
        ThreadPoolExecutor.shutdown = self.real_shutdown  # type: ignore[method-assign]
        sys.unraisablehook = self.real_hook


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="needs a signal for the main thread")
def test_a_late_ctrl_c_does_not_change_the_count(tmp_path, monkeypatch):
    """The first gap, made on purpose: Python knows of the Ctrl+C, and the waiting main thread does not wake up."""
    send = signal.pthread_kill

    def unnoticed(thread: int, signum: int) -> None:
        if signum != signal.SIGINT:
            send(thread, signum)
            return
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT})
        signal.raise_signal(signal.SIGINT)  # in this worker thread, so the wait of the main thread goes on

    monkeypatch.setattr(signal, "pthread_kill", unnoticed)
    old = [(signum, signal.getsignal(signum)) for signum in (signal.SIGINT, signal.SIGURG)]
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGURG, lambda _signum, _frame: None)
    org = healthy_org()
    for dv_id in MANY[:12]:
        org.data_views.append(data_view(dv_id, dv_id))
        org.metrics[dv_id], org.dimensions[dv_id] = org.metrics[DV_ID], org.dimensions[DV_ID]
    sender = InterruptAtRequest(2)
    try:
        argv = ("--batch", *MANY[:12], "--workers", str(DEFAULT_BATCH_WORKERS))
        result = run_cli(argv, Workspace.create(tmp_path), org=org, patches=[lambda: sender])
    finally:
        for signum, handler in old:
            signal.signal(signum, handler)
    assert result.exit_code == 130
    assert sender.after <= _most_late_requests("batch", 4)


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="needs a signal for the main thread")
def test_ctrl_c_ends_every_mode(tmp_path):
    """Requests that are under way may finish. The queued ones must not start."""
    org = healthy_org()
    for number, dv_id in enumerate(MANY):
        org.data_views.append(data_view(dv_id, f"Many {number}"))
        org.metrics[dv_id], org.dimensions[dv_id] = org.metrics[DV_ID], org.dimensions[DV_ID]
    one_report = len(run_cli(("--batch", DV_ID), Workspace.create(tmp_path / "one")).requests)
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    old_wake_up = signal.signal(signal.SIGURG, lambda _signum, _frame: None)
    problems = []
    try:
        for number, (name, argv) in enumerate(INTERRUPTED_RUNS.items()):
            workspace = Workspace.create(tmp_path / str(number))
            prepared = workspace.expand(argv)
            for position in (1, 2, 20):
                for _attempt in range(3):
                    sender = InterruptAtRequest(position)
                    result = run_cli(prepared, workspace, org=org, patches=[lambda sender=sender: sender])
                    if not sender.dropped:
                        break
                if sender.seen < position:
                    continue
                where = f"{name}, Ctrl+C at request {position}"
                # Python itself turns a KeyboardInterrupt that leaves main() into exit code 130.
                if result.exit_code != 130 and not isinstance(result.escaped, KeyboardInterrupt):
                    problems.append(f"{where}: exit code {result.exit_code}, {result.escaped!r}")
                if sender.after > (most := _most_late_requests(name, one_report)):
                    problems.append(f"{where}: {sender.after} more requests, the running jobs need {most} at most")
                # One is allowed: when Ctrl+C lands inside Thread.start(), the executor never learns of that thread.
                if "--org-report" in argv and sender.running_at_exit > 1:
                    problems.append(f"{where}: the org lock is free, and {sender.running_at_exit} requests still run")
    finally:
        signal.signal(signal.SIGINT, old)
        signal.signal(signal.SIGURG, old_wake_up)
    assert not problems, (
        "After Ctrl+C cancel the queued futures, wait for the running ones, and let KeyboardInterrupt through:\n"
        + "\n".join(problems)
    )


class LoseLock:
    """Takes the org lock away while the run waits for its first requests. They hang until the run is over."""

    def __init__(self) -> None:
        self.lost = False
        self.started = 0
        self.gave_up = False
        self.over = threading.Event()

    def start(self) -> None:
        self.real = request = requests.Session.request
        self.real_check = check = LockManager.ensure_held

        def hang(session: requests.Session, method: str, url: str, **kwargs: Any) -> Any:
            if not url.split("?")[0].endswith(("/metrics", "/dimensions")):
                return request(session, method, url, **kwargs)
            self.started += 1
            if self.started == 1:
                time.sleep(0.4)  # longer than the main thread needs to start waiting
                self.lost = True
            if not self.over.wait(20):
                self.gave_up = True
            raise requests.ConnectionError("the run is over")

        def ensure_held(lock: LockManager) -> None:
            if self.lost:
                raise LockOwnershipLostError(str(lock.lock_path), reason="taken away by the test")
            check(lock)

        requests.Session.request, LockManager.ensure_held = hang, ensure_held  # type: ignore[method-assign]

    def stop(self) -> None:
        self.started_in_run = self.started
        self.over.set()
        _wait_for_worker_threads()
        requests.Session.request, LockManager.ensure_held = self.real, self.real_check  # type: ignore[method-assign]


def test_an_org_report_that_lost_its_lock_stops_at_once(tmp_path):
    """It must not wait for a request that hangs, and must not start the queued ones."""
    org = healthy_org()
    for number, dv_id in enumerate(MANY):
        org.data_views.append(data_view(dv_id, f"Many {number}"))
        org.metrics[dv_id], org.dimensions[dv_id] = org.metrics[DV_ID], org.dimensions[DV_ID]
    thief = LoseLock()
    result = run_cli(("--org-report",), Workspace.create(tmp_path), org=org, patches=[lambda: thief])
    assert thief.lost, "The org report sends no component request any more, so this test checks nothing."
    assert result.escaped is None, result.describe()
    assert result.exit_code not in (0, 2), "An org report without its lock ended as a success."
    rule = "Poll the lock with a timeout while requests run, and shut the executor down with wait=False on a lost lock."
    assert not thief.gave_up, f"The run waited for requests that hang. {rule}"
    assert thief.started == thief.started_in_run <= len(MANY) // 2, f"Queued requests started later. {rule}"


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

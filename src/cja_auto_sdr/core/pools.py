"""Shared helpers for worker pools."""

from __future__ import annotations

import multiprocessing
import signal
import sys
import threading
from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import contextmanager
from types import FrameType

from cja_auto_sdr.core.logging import release_abandoned_log_locks


@contextmanager
def cancel_on_error(executor: Executor) -> Iterator[Executor]:
    """Use *executor* as a context manager that drops the queued work when the block fails.

    A plain ``with ThreadPoolExecutor(...)`` runs all queued work to the end before an error or Ctrl+C can
    leave the block. Here only the work that already runs is finished.
    """
    with executor as pool:
        try:
            yield pool
        except BaseException:
            release_abandoned_log_locks()
            pool.shutdown(wait=False, cancel_futures=True)
            raise


@contextmanager
def interrupts_held_back() -> Iterator[None]:
    """Keep Ctrl+C waiting inside the block. Start worker processes in it.

    A new process inherits the block, so Ctrl+C cannot end it with a traceback while it still imports its
    modules. ``interruptible_task`` ends the block in the worker, and nothing is lost: the signal then arrives.
    """
    if sys.platform == "win32":
        yield
        return
    before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


_worker_state = {"interrupted while idle": False}


def _remember_interrupt(_signum: int, _frame: FrameType | None) -> None:
    _worker_state["interrupted while idle"] = True


@contextmanager
def interruptible_task() -> Iterator[None]:
    """Let Ctrl+C end the block, which is one task of a worker process, and never the wait for the next task.

    A pool runs no code of ours between two tasks, so a ``KeyboardInterrupt`` there prints a traceback. An
    idle worker only remembers the signal. The main process gets the same signal and ends the pool. In the
    main process and in a thread this does nothing.
    """
    if multiprocessing.parent_process() is None or threading.current_thread() is not threading.main_thread():
        yield
        return
    try:
        signal.signal(signal.SIGINT, signal.default_int_handler)
        if sys.platform != "win32":
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT})
        if _worker_state["interrupted while idle"]:
            raise KeyboardInterrupt
        yield
    finally:
        signal.signal(signal.SIGINT, _remember_interrupt)

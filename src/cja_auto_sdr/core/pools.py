"""Shared helper for worker pools."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Executor
from contextlib import contextmanager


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
            pool.shutdown(wait=False, cancel_futures=True)
            raise

"""Tests for the shared helpers that scripts/check_code_rules.py and the banned calls of ruff point to."""

from __future__ import annotations

import getpass
import io
import json
import logging
import os
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest

from cja_auto_sdr.core.json_io import (
    dumps_json,
    load_json,
    parse_json,
    write_csv_atomic_compatible,
    write_text_atomic_compatible,
)
from cja_auto_sdr.core.pools import cancel_on_error
from cja_auto_sdr.core.profiles import load_profile_config_json, read_secret
from cja_auto_sdr.core.text import cut_text


def test_dumps_json_equals_json_dumps_for_ordinary_data():
    value = {"b": [1, 2.5, None, True], "a": {"name": "Größe"}}
    options = {"indent": 2, "sort_keys": True, "ensure_ascii": False}
    assert dumps_json(value, **options) == json.dumps(value, **options)


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_dumps_json_has_no_number_that_json_does_not_know(number):
    assert json.loads(dumps_json({"a": [number, 1]})) == {"a": [None, 1]}
    assert json.loads(dumps_json({"a": object()}, default=lambda _item: [number])) == {"a": [None]}
    with pytest.raises(ValueError, match="Out of range"):
        dumps_json({"a": number}, reject_non_finite=True)


def test_dumps_json_keeps_other_errors():
    loop: list[object] = []
    loop.append(loop)
    with pytest.raises(ValueError, match="Circular"):
        dumps_json(loop)
    with pytest.raises(TypeError):
        dumps_json(object())


@pytest.mark.parametrize("read", [parse_json, lambda text: load_json(io.StringIO(text))], ids=["text", "file"])
def test_json_with_too_many_levels_is_a_bad_file(read):
    """json raises a RecursionError here, which no handler for a damaged file expects."""
    with pytest.raises(json.JSONDecodeError, match="Too many levels"):
        read("[" * 200_000)


def test_csv_writer_has_the_bytes_of_pandas(tmp_path):
    frame = pd.DataFrame({"name": ['a,"b"', "line\nbreak", None, "Größe"], "n": [1.5, 2, None, 4]})
    frame.to_csv(tmp_path / "pandas.csv", index=False)
    write_csv_atomic_compatible(frame, tmp_path / "ours.csv")
    assert (tmp_path / "ours.csv").read_bytes() == (tmp_path / "pandas.csv").read_bytes()


def test_text_writer_accepts_a_device():
    write_text_atomic_compatible(os.devnull, "text")
    assert not os.path.isfile(os.devnull)


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [("abc", 3, "abc"), ("abcdef", 5, "ab..."), ("", 0, "")],
)
def test_cut_text_marks_a_cut(text, limit, expected):
    assert cut_text(text, limit) == expected


def test_cancel_on_error_drops_queued_work():
    started = threading.Event()
    release = threading.Event()
    done: list[int] = []

    def first() -> None:
        started.set()
        release.wait(30)

    def fail() -> None:
        with cancel_on_error(ThreadPoolExecutor(max_workers=1)) as pool:
            pool.submit(first)
            for number in range(20):
                pool.submit(done.append, number)
            started.wait(30)
            threading.Timer(0.05, release.set).start()
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        fail()
    assert done == []


def test_ctrl_c_inside_a_log_handler_does_not_stop_the_other_threads(monkeypatch):
    """Before Python 3.13, a signal can end ``Handler.handle`` between ``acquire()`` and its ``try`` block."""
    handler = logging.StreamHandler(io.StringIO())
    monkeypatch.setattr(logging.root, "handlers", [handler])

    def fail() -> None:
        with cancel_on_error(ThreadPoolExecutor(max_workers=1)):
            handler.acquire()
            handler.acquire()  # flush() takes it a second time
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        fail()
    with ThreadPoolExecutor(max_workers=1) as other:
        assert other.submit(handler.lock.acquire, timeout=5).result(), "A worker thread that logs now waits for ever."


def test_read_secret_reads_nothing_when_the_text_would_show(monkeypatch):
    def shows_the_text(_prompt: str) -> str:
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        return "secret"

    monkeypatch.setattr(getpass, "getpass", shows_the_text)
    with pytest.raises(getpass.GetPassWarning):
        read_secret("Client Secret: ")


@pytest.mark.parametrize("content", [b"\xff\xfe{\x00", b"[" + b"9" * 5000 + b"]", b"{"])
def test_profile_file_with_bad_content_is_no_traceback(tmp_path, content):
    (tmp_path / "config.json").write_bytes(content)
    assert load_profile_config_json(tmp_path) is None


@pytest.mark.parametrize("which", ["a handler that was replaced", "the logging module"])
def test_ctrl_c_gives_back_every_lock_of_the_logging_module(which):
    """Before Python 3.13, a Ctrl+C in the middle of a log call leaves such a lock taken."""
    handler = logging.StreamHandler(io.StringIO())  # On no logger: another worker has just replaced it.
    lock = logging._lock if which == "the logging module" else handler.lock

    def interrupted() -> None:
        with cancel_on_error(ThreadPoolExecutor(max_workers=1)):
            lock.acquire()
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        interrupted()
    with ThreadPoolExecutor(max_workers=1) as other:
        free = other.submit(lock.acquire, timeout=5).result()
        if free:
            other.submit(lock.release).result()
    if not free:
        lock.release()
    assert free, "A worker thread that logs now waits for ever."

"""The cross-process lock keeps its promise for every backend, every leftover file and every failing OS call.

Twenty-seven lock bugs came one after the other, and most of them were caused by the fix before.
Each fix had a test for its own case only. These tests check the promise itself:

1. There are never two holders.
2. A live holder is never taken over, whatever its files say.
3. A dead holder is taken over in the end, and a released lock is free at once.
4. A failed acquire leaves nothing that blocks the next one.
5. A release or a heartbeat of an old holder does not touch the lock of the new one.
6. No exception other than ``OSError`` leaves ``acquire()``, and none leaves ``release()``.

The backends come from the module, so a new backend is covered with no edit. The time stands
still, because ``time.sleep`` only moves a fake clock.
"""

from __future__ import annotations

import ast
import ctypes
import errno
import inspect
import itertools
import json
import os
import pkgutil
import socket
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from cja_auto_sdr.core.exceptions import LockOwnershipLostError
from cja_auto_sdr.core.locks import backends as lock_backends
from cja_auto_sdr.core.locks.manager import LockManager
from tests.contract_harness import Workspace, run_cli
from tests.state_harness import (
    DEAD_PID,
    FILE_CALLS,
    NOT_FILE_CALLS,
    ContextPatch,
    Interleaver,
    Killed,
    OsCalls,
    fail_at,
    kill_at,
    os_functions_used,
)

THRESHOLD = 60
LONG_AGO = 10 * THRESHOLD
RULE = "\nThe promise that this breaks is in the docstring of tests/test_contract_locks.py.\n"


def _backends() -> dict[str, type]:
    """Every class of the backends module that can hold a lock on this system."""
    found = {}
    for _name, cls in inspect.getmembers(lock_backends, inspect.isclass):
        if cls.__module__ != lock_backends.__name__ or not hasattr(cls, "release") or getattr(cls, "_is_protocol", 0):
            continue
        if getattr(cls, "is_supported", lambda: True)():
            found[cls.name] = cls
    return found


BACKENDS = _backends()
PAIRS = list(itertools.product(BACKENDS, BACKENDS))
OTHER_LIVE_PID = os.getppid()


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch):
    """Keep the waits of the backends short. The clock moves on with each wait."""
    offset = {"value": 0.0}

    def sleep(seconds: float) -> None:
        offset["value"] += seconds

    clock = SimpleNamespace(sleep=sleep, time=lambda: time.time() + offset["value"], monotonic=time.monotonic)
    monkeypatch.setattr(lock_backends, "time", clock)
    monkeypatch.setattr(os, "fsync", lambda _fd: None)  # slow, and no test here ends the computer
    return offset


def manager(folder: Path, backend: str) -> LockManager:
    made = LockManager(
        lock_path=folder / "x.lock", owner="owner", stale_threshold_seconds=THRESHOLD, backend_name=backend
    )
    assert made.backend_name == backend, f"The manager does not know the backend {backend!r} by its name."
    return made


def rewrite_info(folder: Path, seconds: float = 0, **fields: object) -> None:
    """Change fields of the lock metadata, make the files *seconds* older, and keep everything else."""
    moment = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()
    for path in folder.iterdir():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, RecursionError):
            data = None
        if isinstance(data, dict):
            dates = {key: moment for key in ("started_at", "updated_at") if seconds and key in data}
            if seconds and "timestamp" in data:
                dates["timestamp"] = time.time() - seconds
            path.write_text(json.dumps(data | dates | fields), encoding="utf-8")
        if seconds:
            os.utime(path, (time.time() - seconds,) * 2)


def seen_by_another_process(folder: Path) -> None:
    """Put another live process in the place of this one, because a backend knows which locks its own process holds."""
    path = folder / "x.lock.info"
    with suppress(FileNotFoundError):
        if json.loads(path.read_text(encoding="utf-8"))["pid"] == os.getpid():
            rewrite_info(folder, pid=OTHER_LIVE_PID)


def forget_process(calls: OsCalls | None = None, held: LockManager | None = None) -> None:
    """End the "process" that ran so far: its files close and its memory is gone."""
    if held is not None:
        held._stop_heartbeat()
        if held._handle is not None:
            os.close(held._handle.fd)
    if calls is not None:
        calls.close_all()
    getattr(lock_backends, "_HELD_LEASE_LOCK_IDS", set()).clear()


def try_acquire(folder: Path, backend: str) -> bool | str:
    """Acquire and release. Return True or False, or the text of an exception that is not allowed."""
    contender = manager(folder, backend)
    try:
        result = contender.acquire()
    except Exception as error:
        return f"raised {type(error).__name__}: {error}"
    if result:
        contender.release()
    return result


@contextmanager
def subfolders(tmp_path: Path):
    numbers = itertools.count()

    def make() -> Path:
        folder = tmp_path / str(next(numbers))
        folder.mkdir()
        return folder

    yield make


def report(problems: list[str]) -> None:
    assert not problems, RULE + "\n".join(dict.fromkeys(problems))


def test_the_backends_are_found():
    assert len(BACKENDS) >= (2 if lock_backends.fcntl else 1), BACKENDS


def test_every_os_function_of_the_locks_can_be_made_to_fail():
    """A new ``os`` function in the lock code must be known to the tests that make each call fail."""
    unknown = os_functions_used(Path(lock_backends.__file__).parent) - set(FILE_CALLS) - NOT_FILE_CALLS
    assert not unknown, f"Add {sorted(unknown)} to FILE_CALLS or NOT_FILE_CALLS in tests/state_harness.py."


# ---------------------------------------------------------------------------
# 1. A live holder, seen by every backend
# ---------------------------------------------------------------------------

LIVE_HOLDER_INFO = {
    "as written": {},
    "old metadata": {"seconds": LONG_AGO},
    "another live process": {"pid": OTHER_LIVE_PID},
    "another live process, old metadata": {"pid": OTHER_LIVE_PID, "seconds": LONG_AGO},
    "another computer": {"pid": DEAD_PID, "host": "another-computer"},
    "a later version of the tool": {"version": 99, "a_new_field": {"x": 1}},
}


@pytest.mark.parametrize(("holder", "contender"), PAIRS)
def test_a_live_holder_keeps_the_lock_and_a_release_frees_it(holder, contender, tmp_path):
    problems = []
    for name, changes in LIVE_HOLDER_INFO.items():
        folder = tmp_path / name
        folder.mkdir()
        held = manager(folder, holder)
        assert held.acquire()
        rewrite_info(folder, **changes)
        if (answer := try_acquire(folder, contender)) is not False:
            problems.append(f"{name}: the {contender} backend took a lock that {holder} holds: {answer}")
        held.release()
        if (answer := try_acquire(folder, contender)) is not True:
            problems.append(f"{name}: {contender} cannot take the lock that {holder} released: {answer}")
    report(problems)


@pytest.mark.skipif(lock_backends.fcntl is None, reason="needs flock")
def test_a_flock_holder_on_another_computer_keeps_the_lock_at_any_age(tmp_path):
    """The age of the metadata says nothing about a lock that the file system can prove."""
    for contender in BACKENDS:
        folder = tmp_path / contender
        folder.mkdir()
        held = manager(folder, "fcntl")
        assert held.acquire()
        rewrite_info(folder, LONG_AGO, host="another-computer", pid=DEAD_PID)
        assert try_acquire(folder, contender) is False
        held.release()


# ---------------------------------------------------------------------------
# 2. A dead holder and leftover files
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("holder", "contender"), PAIRS)
@pytest.mark.parametrize("pid", ["own", "dead"])
def test_a_process_that_ends_at_any_file_call_leaves_no_lock_behind(holder, contender, pid, tmp_path):
    """The first process ends at each file call of acquire() in turn, and after it.

    Its PID is dead, or a new process (this one) has it. A complete lock of a dead process is
    free at once. A half written one is free when it is old.
    """
    problems = []
    for position in range(1000):
        folder = tmp_path / str(position)
        folder.mkdir()
        first = manager(folder, holder)
        calls = OsCalls(folder, kill_at(position))
        with calls.installed():
            try:
                complete = first.acquire()
            except Killed:
                complete = False
        first._stop_heartbeat()
        forget_process(calls)
        if pid == "dead":
            rewrite_info(folder, pid=DEAD_PID)
        left = sorted(path.name for path in folder.iterdir())
        at_once = try_acquire(folder, contender)
        later = at_once
        if at_once is False:
            rewrite_info(folder, LONG_AGO)
            later = try_acquire(folder, contender)
        if later is not True or (complete and at_once is not True):
            problems.append(f"ended at file call {position} ({calls.seen[-1:]}), left {left}: {at_once}, later {later}")
        if complete:
            break
    else:
        problems.append("acquire() never came to its end")
    report(problems)


def _info(**fields: object) -> bytes:
    now = datetime.now(UTC).isoformat()
    base = {
        "lock_id": "left-behind",
        "pid": DEAD_PID,
        "host": socket.gethostname(),
        "owner": "owner",
        "started_at": now,
        "updated_at": now,
        "backend": "lease",
        "version": 1,
    }
    return json.dumps(base | fields).encode()


def _legacy(**fields: object) -> bytes:
    """The one-file format of 3.2.1 and earlier: no lock ID, no host, a number as time."""
    return json.dumps(
        {"pid": DEAD_PID, "timestamp": time.time(), "started_at": "2026-01-01T00:00:00"} | fields
    ).encode()


ODD_VALUES = (None, True, False, "", "x", -1, 0, 1.5, 10**30, float("inf"), float("nan"), [], {}, [1], "9" * 5000)
NOT_JSON = {
    "missing": None,
    "empty": b"",
    "blank": b"\n",
    "garbage": b"{bad json",
    "a list": b"[1]",
    "a number": b"7",
    "not UTF-8": b"\xff\xfe{",
    "NUL bytes": b"\0" * 32,
    "too many digits": b'{"pid": ' + b"9" * 5000 + b"}",
    "too deep": b"[" * 100_000,
}


def _leftovers() -> dict[str, tuple[bytes | None, bytes | None, bool | None]]:
    """Leftover files as name -> (lock file, metadata file, is the lock free at once). None means: when it is old."""
    cases: dict[str, tuple[bytes | None, bytes | None, bool | None]] = {}
    for name, content in NOT_JSON.items():
        cases[f"{name} metadata"] = (b"id\n", content, None)
        cases[f"{name} metadata, empty lock file"] = (b"", content, None)
        if content is not None:
            cases[f"{name} lock file, no metadata"] = (content, None, None)
            cases[f"only {name} metadata"] = (None, content, None)
    for shape, write in (("metadata", _info), ("old format", _legacy)):

        def place(content: bytes, shape: str = shape) -> tuple[bytes, bytes | None]:
            return (b"id\n", content) if shape == "metadata" else (content, None)

        cases[f"{shape}, dead process"] = (*place(write()), True)
        cases[f"{shape}, a later version, dead process"] = (*place(write(version=99, extra={"x": 1})), True)
        cases[f"{shape}, live process"] = (*place(write(pid=OTHER_LIVE_PID)), False)
        cases[f"{shape}, live process, old date"] = (
            *place(write(pid=OTHER_LIVE_PID, updated_at="2020-01-01T00:00:00+00:00")),
            False,
        )
        for field in ("pid", "lock_id", "host", "started_at", "updated_at", "version", "timestamp", "backend"):
            for number, value in enumerate(ODD_VALUES):
                cases[f"{shape}, {field} is {str(value)[:20]!r} ({number})"] = (*place(write(**{field: value})), None)
    return cases


LEFTOVERS = _leftovers()


@pytest.mark.parametrize("contender", [*BACKENDS, "lease on a system without flock"])
def test_leftover_files_never_lock_everyone_out(contender, tmp_path, monkeypatch):
    """Each leftover is judged fresh first and then as old files. No content may raise."""
    if contender not in BACKENDS:
        monkeypatch.setattr(lock_backends, "fcntl", None)
        contender = "lease"
    problems = []
    for number, (name, (lock_file, metadata, free_at_once)) in enumerate(LEFTOVERS.items()):
        folder = tmp_path / str(number)
        folder.mkdir()
        for path, content in (("x.lock", lock_file), ("x.lock.info", metadata)):
            if content is not None:
                (folder / path).write_bytes(content)
        fresh = try_acquire(folder, contender)
        expected = (True, False) if free_at_once is None else (free_at_once,)
        if fresh not in expected:
            problems.append(f"{name}: fresh files give {fresh}, expected {expected}")
        if fresh is False and free_at_once is None:
            rewrite_info(folder, LONG_AGO)
            if (old := try_acquire(folder, contender)) is not True:
                problems.append(f"{name}: still locked when the files are old: {old}")
    report(problems)


def test_an_odd_process_id_is_never_probed_and_never_alive():
    """``os.kill`` takes 0 and negative numbers as process groups, and fails for numbers above a C int."""
    probed = []
    alive = [value for value in ODD_VALUES if patch_kill(probed, value)]
    assert not alive, f"These process IDs count as alive: {alive}"
    assert all(isinstance(pid, int) and pid > 0 for pid in probed), f"os.kill was called with {probed}"


def patch_kill(probed: list, value: object) -> bool:
    def kill(pid, _signal):
        probed.append(pid)
        if pid > 2**31:
            raise OverflowError("signed integer is greater than maximum")
        raise ProcessLookupError

    with patch.object(os, "kill", kill), patch.object(lock_backends, "_IS_WINDOWS", False, create=True):
        return lock_backends._is_process_running(value)


def _process_probes() -> dict[str, Callable[[int], bool]]:
    """Every function in src/ that takes ``pid`` first and answers with a bool."""
    package = Path(lock_backends.__file__).parents[2]
    probes: dict[str, Callable[[int], bool]] = {}
    for path in package.rglob("*.py"):
        module = ".".join(("cja_auto_sdr", *path.relative_to(package).with_suffix("").parts))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        owners = [("", tree), *((node.name + ".", node) for node in tree.body if isinstance(node, ast.ClassDef))]
        for owner, node in owners:
            for item in node.body:
                if not isinstance(item, ast.FunctionDef) or not item.returns or ast.unparse(item.returns) != "bool":
                    continue
                if [argument.arg for argument in item.args.args if argument.arg != "self"][:1] == ["pid"]:
                    name = f"{module}.{owner}{item.name}"
                    probes[name] = pkgutil.resolve_name(f"{module}:{owner}{item.name}")
    return probes


WINDOWS_ONLY = "_windows_"
"""A probe with this in its name is called on Windows only."""

STILL_ACTIVE, ACCESS_DENIED, INVALID_PARAMETER = 259, 5, 87
POSIX_ANSWERS = {
    "exists": (None, True),
    "no process": (ProcessLookupError(), False),
    "process of another user": (PermissionError(errno.EPERM, "other user"), True),
}
WINDOWS_ANSWERS = {
    "exists": ({"handle": 7, "exit_code": STILL_ACTIVE}, True),
    "has ended": ({"handle": 7, "exit_code": 0}, False),
    "no process": ({"handle": 0, "error": INVALID_PARAMETER}, False),
    "process of another user": ({"handle": 0, "error": ACCESS_DENIED}, True),
    "no answer about its state": ({"handle": 7, "exit_code": None}, True),
}


def _windows(handle: int, exit_code: int | None = None, error: int = 0) -> Any:
    """The three calls of the Windows API that a probe needs."""

    def get_exit_code(_handle: int, target: Any) -> bool:
        if exit_code is not None:
            target._obj.value = exit_code
        return exit_code is not None

    kernel = MagicMock()
    kernel.OpenProcess.return_value = handle
    kernel.GetExitCodeProcess.side_effect = get_exit_code
    return patch.multiple(ctypes, create=True, WinDLL=lambda *_a, **_k: kernel, get_last_error=lambda: error)


def test_every_process_probe_gives_the_same_answers():
    """A lock is taken over when its process is gone. A probe that is wrong takes it from a run that works.

    A process of another user is alive, although the question is refused. On Windows ``os.kill(pid, 0)`` is
    no question at all: it sends Ctrl+C to the process group of the other run.
    """
    probes = _process_probes()
    assert len(probes) >= 3, f"The search for the probes finds too little: {sorted(probes)}"
    wrong = []
    for name, probe in probes.items():
        if WINDOWS_ONLY not in name:
            for case, (error, alive) in POSIX_ANSWERS.items():
                with (
                    patch.object(lock_backends, "_IS_WINDOWS", False, create=True),
                    patch.object(os, "kill", side_effect=error),
                ):
                    if probe(OTHER_LIVE_PID) is not alive:
                        wrong.append(f"{name}, POSIX, {case}: must be {alive}")
        for case, (answers, alive) in WINDOWS_ANSWERS.items():
            with (
                patch.object(lock_backends, "_IS_WINDOWS", True, create=True),
                patch.object(os, "kill") as kill,
                _windows(**answers),
            ):
                if probe(OTHER_LIVE_PID) is not alive:
                    wrong.append(f"{name}, Windows, {case}: must be {alive}")
                if kill.called:
                    wrong.append(f"{name}, Windows, {case}: os.kill() sends Ctrl+C")
    assert not wrong, "Use is_process_running() from core/locks/backends.py to look for a process:\n" + "\n".join(wrong)


# ---------------------------------------------------------------------------
# 3. Every file call fails in turn
# ---------------------------------------------------------------------------


CANNOT_SEE = ("stat", "fstat", "lstat", "flock")
"""Without these the code cannot know whose file it is, so it must leave the file alone."""


FULL_DISK = ("write", "fsync", "ftruncate", "replace", "rename", "link")
"""These fail on a full disk. Another run is not the reason, so the user must see the error."""


def _before_acquire(folder: Path, start: str) -> None:
    if start == "dead holder":
        (folder / "x.lock").write_bytes(b"id\n")
        (folder / "x.lock.info").write_bytes(_info())


@pytest.mark.parametrize("start", ["free", "dead holder"])
@pytest.mark.parametrize("keep_failing", [False, True], ids=["fails once", "keeps failing"])
@pytest.mark.parametrize("backend", BACKENDS)
def test_a_file_call_that_fails_in_acquire(backend, keep_failing, start, tmp_path):
    """After the failure either this process holds the lock alone, or the lock is free for the next one."""
    problems = []
    for position in range(1000):
        folder = tmp_path / str(position)
        folder.mkdir()
        _before_acquire(folder, start)
        first = manager(folder, backend)
        calls = OsCalls(folder, fail_at(position, keep_failing=keep_failing))
        result: bool | str
        with calls.installed():
            try:
                result = first.acquire()
            except OSError as error:
                result = f"OSError: {error}"
            except Exception as error:
                result = "not allowed"
                problems.append(f"file call {position}: acquire() raised {type(error).__name__}: {error}")
        if len(calls.seen) <= position:
            assert result is True, f"acquire() fails with no injected failure: {result}"
            first.release()
            break
        failed = calls.seen[position]
        where = f"file call {position} ({failed}) failed, acquire() gave {result}"
        if result is True:
            problems += [
                f"{where}: {contender} took the lock too"
                for contender in BACKENDS
                if try_acquire(folder, contender) is not False
            ]
            calls.before = lambda _name: None
            with calls.installed():
                first.release()
        elif result is False and (
            (keep_failing and calls.seen.index("open") == position)
            or (failed in FULL_DISK and first.acquire_error is None)
        ):
            problems.append(f"{where}: a failed file call is reported as a run of someone else")
        for contender in BACKENDS:
            after = try_acquire(folder, contender)
            if after is False and (keep_failing or failed in CANNOT_SEE):
                # A file that cannot be removed, or that may belong to another run, is taken over when it is old.
                rewrite_info(folder, LONG_AGO)
                after = try_acquire(folder, contender)
            if after is not True:
                problems.append(f"{where}: {contender} cannot take the lock afterwards: {after}")
        if failed != "unlink" and (left := [path.name for path in folder.glob("*.tmp")]):
            problems.append(f"{where}: a temporary file stays in the folder: {left}")
        if calls.open_fds:
            problems.append(f"{where}: files stay open: {sorted(calls.open_fds.values())}")
            calls.close_all()
    else:
        problems.append("acquire() never came to its end")
    report(problems)


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_full_disk_is_not_another_run(backend, tmp_path):
    """The user of an org report must see the reason, and not wait for a run that does not exist."""
    workspace = Workspace.create(tmp_path)
    folder = workspace.home / ".cja_auto_sdr" / "locks"

    def full(name: str) -> None:
        if name == "write":
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    result = run_cli(
        ["--org-report"],
        workspace,
        env={"CJA_LOCK_BACKEND": backend},
        patches=[lambda: ContextPatch(OsCalls(folder, full).installed())],
    )
    said = result.stdout + result.stderr
    assert result.exit_code == 1, result.describe()
    assert os.strerror(errno.ENOSPC) in said, result.describe()
    assert "already running" not in said, result.describe()


@pytest.mark.parametrize("keep_failing", [False, True], ids=["fails once", "keeps failing"])
@pytest.mark.parametrize("backend", BACKENDS)
def test_a_file_call_that_fails_in_release(backend, keep_failing, tmp_path):
    """release() never raises, and the lock is free afterwards, although a call failed."""
    problems = []
    for position in range(1000):
        folder = tmp_path / str(position)
        folder.mkdir()
        held = manager(folder, backend)
        assert held.acquire()
        calls = OsCalls(folder, fail_at(position, keep_failing=keep_failing))
        calls.open_fds[held._handle.fd] = str(folder / "x.lock")
        with calls.installed():
            try:
                held.release()
            except Exception as error:
                problems.append(f"file call {position}: release() raised {type(error).__name__}: {error}")
        if len(calls.seen) <= position:
            break
        if calls.seen[position] not in CANNOT_SEE:
            seen_by_another_process(folder)
        for contender in BACKENDS:
            after = try_acquire(folder, contender)
            if after is False and calls.seen[position] in CANNOT_SEE:
                rewrite_info(folder, LONG_AGO)
                after = try_acquire(folder, contender)
            if after is not True:
                problems.append(f"file call {position} ({calls.seen[position]}) failed: {contender} gets {after}")
    else:
        problems.append("release() never came to its end")
    report(problems)


@pytest.mark.parametrize("backend", BACKENDS)
def test_release_works_where_an_open_file_cannot_be_removed(backend, tmp_path, monkeypatch):
    """Windows refuses to remove or replace a file that is open. Close it first."""
    if backend != "fcntl":
        monkeypatch.setattr(lock_backends, "fcntl", None)  # Windows has no flock
    calls = OsCalls(tmp_path, windows=True)
    with calls.installed():
        for _ in range(2):
            held = manager(tmp_path, backend)
            assert held.acquire(), f"The {backend} lock cannot be taken twice in a row." + RULE
            info = held.read_info()
            held.release()
            assert info is not None
    if backend != "fcntl":
        assert sorted(path.name for path in tmp_path.iterdir()) == [], "The release left files behind."


@pytest.mark.parametrize("name", ["write", "replace"])
def test_the_cleanup_after_a_failed_write_leaves_the_lock_of_another_run_alone(name, tmp_path, fake_clock):
    """A write of the first run fails. At one later file call of its cleanup, a second run takes the lock."""
    problems, taken = [], 0
    with subfolders(tmp_path) as make:
        for (old, new), failing in itertools.product(PAIRS, range(3)):
            for position in range(100):
                folder = make()
                fake_clock["value"] = 0  # else the files of the first run look old
                first, second = manager(folder, old), manager(folder, new)
                state = {"writes": -1, "after": -1, "second": None}

                def before(called: str, state=state, second=second, failing=failing, position=position) -> None:
                    if state["after"] >= 0 or (called == name and state["writes"] == failing):
                        state["after"] += 1
                    if state["after"] == position + 1:
                        state["second"] = False  # its own file calls are not counted
                        state["second"] = second.acquire()
                    state["writes"] += called == name
                    if called == name and state["writes"] == failing:
                        state["after"] = 0
                        raise OSError(errno.ENOSPC, "injected failure")

                calls = OsCalls(folder, before, only_threads=lambda state=state: state["second"] is not False)
                with calls.installed(), suppress(OSError):
                    first.acquire()
                if state["second"] is None:
                    first.release()
                    break
                if state["second"]:
                    taken += 1
                    info = second.read_info()
                    if info is None or info["lock_id"] != second._handle.lock_id or not (folder / "x.lock").exists():
                        after = calls.seen[-1]
                        problems.append(f"{old} cleans up, {new} took the lock before the call of {after}: {info}")
                second.release()
                first.release()
    assert taken, "The second run never got the lock, so this test checks nothing."
    report(problems)


STALL_GIVES_TWO_HOLDERS = {("lease", "fcntl")}
"""Pairs of backends for which a stall of the first run, longer than the grace period, can end in two holders.

The lease backend leaves its lock file without a flock. The fcntl backend takes over that same file, and the first
run sees that its file is still in place. It needs two runs with different backends, and a stall in the few
milliseconds between the creation of the lock file and the check of its identity.
"""


def test_a_run_that_stalls_in_acquire_does_not_keep_a_lock_that_was_taken_over(tmp_path):
    """The first run stops at one file call until its files look old. Another run then takes the lock."""
    with subfolders(tmp_path) as make:
        two_holders, finished = set(), set()
        for (old, new), start, position in itertools.product(PAIRS, ("free", "dead holder"), range(1000)):
            if (old, new, start) in finished:
                continue
            folder = make()
            _before_acquire(folder, start)
            first, second = manager(folder, old), manager(folder, new)
            state = {"position": -1, "stalled": False, "taken": False}

            def before(_name: str, folder=folder, second=second, state=state, position=position) -> None:
                state["position"] += 1
                if state["position"] == position:
                    state["stalled"] = True
                    rewrite_info(folder, LONG_AGO)
                    state["taken"] = second.acquire()
                    state["stalled"] = False

            calls = OsCalls(folder, before, only_threads=lambda state=state: not state["stalled"])
            with calls.installed():
                result = first.acquire()
            if len(calls.seen) <= position:
                finished.add((old, new, start))
            elif result and state["taken"]:
                two_holders.add((old, new))
            second.release()
            first.release()
    assert len(finished) == 2 * len(PAIRS), "acquire() never came to its end."
    assert two_holders == STALL_GIVES_TWO_HOLDERS & set(PAIRS), (
        f"Two runs hold the lock after a stall: {two_holders - STALL_GIVES_TWO_HOLDERS}. acquire() must check, as its "
        "last step, that the lock file on the disk is still its own. If a pair in STALL_GIVES_TWO_HOLDERS is safe now, "
        "remove it there." + RULE
    )


UNSUPPORTED = ("ENOTSUP", "EOPNOTSUPP", "ENOSYS")
"""The names and not the numbers: two of them are equal on Linux, and the number of tests must not depend on the system."""


@pytest.mark.skipif(lock_backends.fcntl is None, reason="needs flock")
@pytest.mark.parametrize("name", UNSUPPORTED)
def test_a_file_system_without_flock_uses_the_other_backend(name, tmp_path):
    error = getattr(errno, name)

    def before(name: str) -> None:
        if name == "flock":
            raise OSError(error, os.strerror(error))

    with OsCalls(tmp_path, before).installed():
        held = manager(tmp_path, "fcntl")
        assert held.acquire() is True, "A file system without flock looks like a lock of someone else." + RULE
        assert held.backend_name != "fcntl"
        assert manager(tmp_path, "fcntl").acquire() is False, "Two holders without flock." + RULE
        held.release()
        assert try_acquire(tmp_path, "fcntl") is True


# ---------------------------------------------------------------------------
# 4. An old holder that comes back
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="Windows does not remove the lock file of a live holder")
@pytest.mark.parametrize(("old", "new"), PAIRS)
@pytest.mark.parametrize("action", ["release", "heartbeat"])
def test_an_old_holder_does_not_touch_the_new_lock(old, new, action, tmp_path):
    """The lock files were removed and another run took the lock. The first run then goes on."""
    first = manager(tmp_path, old)
    assert first.acquire()
    for path in tmp_path.iterdir():
        path.unlink()
    second = manager(tmp_path, new)
    assert second.acquire()
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    if action == "release":
        first.release()
    else:
        beat_once(first)
        assert first.lock_lost, "The first run does not notice that it lost the lock." + RULE
        with pytest.raises(LockOwnershipLostError):
            first.ensure_held()
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before, (
        f"The {action} of the old holder changed the files of the new one." + RULE
    )
    assert try_acquire(tmp_path, old) is False
    second.release()


def beat_once(held: LockManager) -> None:
    """Run one turn of the heartbeat loop in this thread, also for a backend that needs no heartbeat."""
    held._stop_heartbeat()  # The thread of the lock itself would never see the stand-in below.
    waits = iter([False, True])
    stop = SimpleNamespace(wait=lambda _seconds: next(waits), is_set=lambda: False, set=lambda: None)
    with patch.object(held, "_heartbeat_stop", stop):
        held._heartbeat_loop(0)


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_heartbeat_that_cannot_write_gives_the_lock_up(backend, tmp_path):
    """Without a fresh heartbeat another run may take the lock, so this run must stop using it."""
    held = manager(tmp_path, backend)
    assert held.acquire()

    def before(name: str) -> None:
        if name in ("replace", "fsync"):
            raise OSError(errno.EIO, "injected failure")

    with OsCalls(tmp_path, before).installed():
        beat_once(held)
    assert held.lock_lost
    assert not held.acquired
    with pytest.raises(LockOwnershipLostError):
        held.ensure_held()
    assert try_acquire(tmp_path, backend) is True


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_release_during_a_heartbeat_is_not_a_lost_lock(backend, tmp_path):
    """The heartbeat writes while the main thread releases. Its write fails, and that is no failure of the run."""
    held = manager(tmp_path, backend)
    assert held.acquire()
    held._stop_heartbeat()
    held._heartbeat_stop.clear()
    real_write = held.backend.write_info

    def write_info(handle, info):
        held.release()
        return real_write(handle, info)

    with patch.object(held.backend, "write_info", write_info), patch.object(held._heartbeat_stop, "wait", bool):
        held._heartbeat_loop(0)
    assert not held.lock_lost, "A normal release is reported as a lost lock." + RULE


# ---------------------------------------------------------------------------
# 5. Several runs at the same time
# ---------------------------------------------------------------------------

ROUNDS = 40


@pytest.mark.parametrize(("one", "two"), [pair for pair in PAIRS if pair[0] <= pair[1]])
@pytest.mark.parametrize("start", ["free", "held", "dead holder", "free, writes fail"])
def test_runs_that_switch_at_every_file_call_never_hold_the_lock_together(one, two, start, tmp_path, monkeypatch):
    """Three runs switch at every file call in a random order. The seed gives the same order again.

    With "writes fail" three writes in ten fail, so the cleanup after a failure runs next to the other runs.
    """
    for seed in range(ROUNDS):
        folder = tmp_path / str(seed)
        folder.mkdir()
        interleaver = Interleaver(seed)
        holders: list[str] = []
        taken: list[str] = []
        _before_acquire(folder, start)
        earlier = manager(folder, one)
        if start == "held":
            assert earlier.acquire()

        def contend(name: str, backend: str) -> None:
            mine = manager(folder, backend)
            for _ in range(2):
                try:
                    got_it = mine.acquire()
                except OSError:
                    if not start.endswith("writes fail"):
                        raise
                    got_it = False
                if not got_it:
                    interleaver.switch()
                    continue
                holders.append(name)
                taken.append(name)
                assert holders == [name], f"{holders} hold the lock together"
                assert mine.read_info()["lock_id"] == mine._handle.lock_id, "the metadata names another holder"
                interleaver.switch()
                assert holders == [name], f"{holders} hold the lock together"
                holders.remove(name)
                mine.release()

        def give_back() -> None:
            interleaver.switch()
            assert not taken, "a held lock was taken"
            taken.append("released")
            earlier.release()

        clock = SimpleNamespace(sleep=lambda _seconds: interleaver.switch(), time=time.time, monotonic=time.monotonic)
        monkeypatch.setattr(lock_backends, "time", clock)
        runs = {"a": lambda: contend("a", one), "b": lambda: contend("b", two), "c": lambda: contend("c", two)}
        if start == "held":
            runs["c"] = give_back

        def before(name: str, interleaver=interleaver) -> None:
            interleaver.switch()
            if start.endswith("writes fail") and name in ("write", "replace") and interleaver.random.random() < 0.3:
                raise OSError(errno.ENOSPC, "injected failure")

        with OsCalls(folder, before, only_threads=interleaver.is_member).installed():
            interleaver.run(runs)
        assert not interleaver.errors, f"seed {seed}: {interleaver.errors}" + RULE
        if (after := try_acquire(folder, one)) is False:
            rewrite_info(folder, LONG_AGO)
            after = try_acquire(folder, one)
        assert after is True, f"seed {seed}: the lock is not free after all runs: {after}" + RULE

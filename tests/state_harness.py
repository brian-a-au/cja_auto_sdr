"""Make single OS calls fail, stop the process at an OS call, or switch between two runs at an OS call.

State that outlives one call (locks, caches, registries, snapshots) breaks when an OS call
fails half way or when another run comes in between. The tests use ``OsCalls`` to do both at
**every** OS call in turn, so a new call in the code is covered with no new test.
"""

from __future__ import annotations

import ast
import builtins
import contextlib
import errno
import json
import os
import random
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

FILE_CALLS = tuple(
    name
    for name in (
        "chmod fchmod close fdatasync fstat fsync ftruncate link lseek lstat mkdir open read remove rename replace "
        "rmdir stat symlink truncate unlink utime write"
    ).split()
    if hasattr(os, name)
)
"""The ``os`` functions that ``OsCalls`` can see. ``pathlib`` and ``os.path`` call them too."""

NOT_FILE_CALLS = frozenset(
    {
        "access",
        "environ",
        "getcwd",
        "getpid",
        "kill",
        "name",
        "path",
        "umask",
        "getuid",
        "geteuid",
        "fspath",
        "strerror",
    }
)
"""Uses of ``os`` that need no failure: they change nothing on disk."""

DEAD_PID = 2**31 - 2
"""A PID that is above the limit of every supported system, so no process has it."""


class Killed(BaseException):
    """The process ended at this OS call. No handler and no cleanup of the code under test gets a result after it."""


def os_functions_used(folder: Path) -> set[str]:
    """Return every ``os.<name>`` that the modules below *folder* use."""
    used = set()
    for path in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                used.add(node.attr)
    return {name for name in used if not name.isupper() and not name.startswith("O_")}


class OsCalls:
    """Watch the file calls below *root*. *before* runs ahead of each call and may raise, wait or return a value.

    Calls for other paths, and calls of threads that *only_threads* rejects, go straight to the system.
    """

    def __init__(
        self,
        root: Path,
        before: Callable[[str], Any] | None = None,
        *,
        only_threads: Callable[[], bool] = lambda: True,
        windows: bool = False,
    ):
        self.root = os.path.realpath(root)
        self.before = before or (lambda _name: None)
        self.only_threads = only_threads
        self.windows = windows
        """True: a file that is still open cannot be removed or replaced, as on Windows."""
        self.seen: list[str] = []
        self.open_fds: dict[int, str] = {}
        self._real = {name: getattr(os, name) for name in FILE_CALLS}

    def _path(self, argument: Any) -> str | None:
        if isinstance(argument, bool):
            return None
        if isinstance(argument, int):
            return self.open_fds.get(argument)
        try:
            text = os.path.abspath(os.fsdecode(argument))
        except TypeError:
            return None
        # The parent is resolved with the real functions only: tests use folders without symlinks.
        return text if text.startswith((self.root, str(Path(self.root)))) else None

    def _wrap(self, name: str, real: Callable) -> Callable:
        def call(*args: Any, **kwargs: Any) -> Any:
            path = self._path(args[0]) if args else None
            if path is None or not self.only_threads():
                return real(*args, **kwargs)
            self.seen.append(name)
            if name == "close":
                # A failed close() has closed the file on every supported system.
                self.open_fds.pop(args[0], None)
                result = real(*args, **kwargs)
                self.before(name)
                return result
            answer = self.before(name)
            if answer is not None:
                return answer(real, *args, **kwargs)
            if self.windows and name in ("unlink", "remove", "rename", "replace"):
                targets = [self._path(argument) for argument in args[:2]]
                if any(target in self.open_fds.values() for target in targets if target):
                    raise PermissionError(errno.EACCES, "the file is open in another handle", path)
            result = real(*args, **kwargs)
            if name == "open":
                self.open_fds[result] = path
            if name == "open()" and set("wax+") & set(kwargs.get("mode") or (args[1] if len(args) > 1 else "r")):
                # The file object writes without a call that can be seen here. So the point after open() stands for it.
                self.seen.append("write()")
                self.before("write()")
            return result

        return call

    @contextlib.contextmanager
    def installed(self) -> Iterator[OsCalls]:
        patches = [patch.object(os, name, self._wrap(name, real)) for name, real in self._real.items()]
        patches.append(patch.object(builtins, "open", self._wrap("open()", builtins.open)))
        try:
            import fcntl
        except ImportError:
            pass
        else:
            patches.append(patch.object(fcntl, "flock", self._wrap("flock", fcntl.flock)))
        with contextlib.ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            yield self

    def close_all(self) -> None:
        """Close every file that is still open, as the system does when a process ends."""
        for fd in list(self.open_fds):
            with contextlib.suppress(OSError):
                self._real["close"](fd)
        self.open_fds.clear()


class ContextPatch:
    """Give a context manager the ``start`` and ``stop`` that ``run_cli(patches=...)`` calls."""

    def __init__(self, context: Any):
        self.context = context

    def start(self) -> None:
        self.context.__enter__()

    def stop(self) -> None:
        self.context.__exit__(None, None, None)


def fail_at(position: int, *, keep_failing: bool = False, error: int = errno.EIO) -> Callable[[str], None]:
    """Make the file call number *position* fail, and with *keep_failing* each later call of the same function."""
    state = {"count": -1, "name": None}

    def before(name: str) -> None:
        state["count"] += 1
        if state["count"] == position:
            state["name"] = name
            raise OSError(error, f"injected failure of {name} (file call {position})")
        if keep_failing and name == state["name"]:
            raise OSError(error, f"injected failure of {name} (again)")

    return before


def kill_at(position: int) -> Callable[[str], None]:
    """End the "process" at file call number *position*. No later call reaches the system."""
    state = {"count": -1}

    def before(_name: str) -> None:
        state["count"] += 1
        if state["count"] >= position:
            raise Killed

    return before


class Interleaver:
    """Run several functions as threads, one at a time, and switch between them at file calls.

    The seed decides every switch, so a failing order runs again in the same way.
    """

    def __init__(self, seed: int):
        self.random = random.Random(seed)
        self.stay = (0, 0.5, 0.9)[seed % 3]
        """How often a thread keeps the turn. Some faults need many short turns, others one long one."""
        self.turn: dict[int, threading.Semaphore] = {}
        self.names: dict[int, str] = {}
        self.finished = threading.Semaphore(0)
        self.errors: list[BaseException] = []

    def is_member(self) -> bool:
        return threading.get_ident() in self.names

    def switch(self, _name: str = "") -> None:
        """Give the turn to a random runnable thread, which can be this one."""
        me = threading.get_ident()
        if self.random.random() < self.stay:
            return
        chosen = self.random.choice(sorted(self.turn, key=self.names.__getitem__))
        if chosen != me:
            self.turn[chosen].release()
            self.turn[me].acquire()

    def run(self, functions: dict[str, Callable[[], None]]) -> None:
        ready = threading.Barrier(len(functions) + 1)

        def body(name: str, function: Callable[[], None]) -> None:
            me = threading.get_ident()
            self.names[me] = name
            gate = self.turn[me] = threading.Semaphore(0)
            ready.wait()
            gate.acquire()
            try:
                function()
            except BaseException as error:
                self.errors.append(error)
            finally:
                del self.turn[me]
                if self.turn:
                    chosen = self.random.choice(sorted(self.turn, key=self.names.__getitem__))
                    self.turn[chosen].release()
                self.finished.release()

        threads = [threading.Thread(target=body, args=item, daemon=True) for item in functions.items()]
        for thread in threads:
            thread.start()
        ready.wait()
        first = self.random.choice(sorted(self.turn, key=self.names.__getitem__))
        self.turn[first].release()
        for _ in threads:
            if not self.finished.acquire(timeout=20):
                raise AssertionError("The interleaved functions wait for each other.")
        for thread in threads:
            thread.join(timeout=20)


# ---------------------------------------------------------------------------
# Damaged files
# ---------------------------------------------------------------------------

WRONG_VALUES: tuple[tuple[str, Any], ...] = (
    ("null", None),
    ("true", True),
    ("number", 7),
    ("negative", -1),
    ("huge", 10**400),
    ("nan", float("nan")),
    ("infinity", float("inf")),
    ("empty text", ""),
    ("text", "x"),
    ("late date", "9999-12-31T23:59:59-12:00"),
    ("list", []),
    ("list of null", [None]),
    ("object", {}),
    ("nested list", [{"id": ["x"]}]),
)
"""A value of every JSON type, and the numbers and dates that Python cannot convert."""


def damaged_payloads(payload: Any, *, depth: int = 3) -> Iterator[tuple[str, Any]]:
    """Yield *payload* with each key removed and with each value replaced by each wrong value.

    Lists are followed into their first row. *depth* is the number of levels.
    """

    def places(node: Any, path: tuple, level: int) -> Iterator[tuple]:
        if level == 0:
            return
        items: list[tuple[Any, Any]] = []
        if isinstance(node, dict):
            items = list(node.items())
        elif isinstance(node, list) and node:
            items = [(0, node[0])]
        for key, value in items:
            yield (*path, key)
            yield from places(value, (*path, key), level - 1)

    text = json.dumps(payload)
    for path in places(payload, (), depth):
        label = ".".join(map(str, path))
        for name, wrong in (("removed", ...), *WRONG_VALUES):
            changed = json.loads(text)
            node = changed
            for key in path[:-1]:
                node = node[key]
            if wrong is ...:
                del node[path[-1]]
            else:
                node[path[-1]] = wrong
            yield f"{label} {name}", changed


def damaged_files(text: str) -> Iterator[tuple[str, bytes]]:
    """Yield file contents that are not the JSON object that a loader expects."""
    raw = text.encode("utf-8")
    yield "empty file", b""
    yield "cut file", raw[: len(raw) // 2]
    yield "one byte", raw[:1]
    yield "not UTF-8", b'{"name": "\xff\xfe\xe9"}' + raw
    yield "UTF-16", text.encode("utf-16")
    yield "byte order mark", b"\xef\xbb\xbf" + raw
    yield "NUL bytes", b"\0" * 64
    yield "too many digits", b'{"value": ' + b"9" * 5000 + b"}"
    for name, value in WRONG_VALUES:
        if not isinstance(value, dict):
            yield f"root is {name}", json.dumps(value).encode()
    yield "root is an empty object", b"{}"

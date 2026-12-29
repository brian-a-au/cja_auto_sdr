"""Stop a test from touching the world outside its temporary folder, and from leaving anything behind.

``conftest.py`` turns this on for every test, so a new test is covered with no edit. Two parts:

* A Python audit hook sees every file that is opened for writing, every folder change and every
  network address, whatever library asks for it. It raises ``HermeticViolation`` at the exact call.
  Product code sometimes catches broad exceptions, so the violation is also recorded and reported
  when the test ends.
* A snapshot from before the test is compared with the state after its teardown. Environment variables
  and the current folder are put back. A signal handler, thread or worker process that is left fails the test.

A child process has no audit hook. For those, ``block_network_for_child_processes`` points the proxy
variables at a closed port, and ``new_entries`` compares the repository root at the end of the run.
"""

from __future__ import annotations

import contextlib
import multiprocessing
import os
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
WHY = "Tests must not depend on, or change, the machine they run on (tests/hermetic.py)."

# Names that the test tools themselves write in the repository root.
TOOL_ENTRIES = (".pytest_cache", ".ruff_cache", ".mypy_cache", ".coverage", "htmlcov", "__pycache__")

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# Audit event -> positions of the paths that the call changes, and position of the dir_fd argument.
_PATH_EVENTS: dict[str, tuple[tuple[int, ...], int | None]] = {
    "os.mkdir": ((0,), 2),
    "os.remove": ((0,), 1),
    "os.rmdir": ((0,), 1),
    "os.rename": ((0, 1), 2),
    "os.link": ((1,), 3),
    "os.symlink": ((1,), 2),
    "os.truncate": ((0,), None),
    "os.chmod": ((0,), 2),
    "os.utime": ((0,), 3),
}
_ADDRESS_EVENTS = frozenset({"socket.connect", "socket.sendto"})
_LOOKUP_EVENTS = frozenset({"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"})
_LOCAL_HOSTS = frozenset({"", "localhost", "::", "::1", "0.0.0.0"})  # noqa: S104  # compared, never bound


class HermeticViolation(AssertionError):
    """A test reached the network, or changed a file outside its temporary folder."""


class _Guard:
    def __init__(self) -> None:
        self.current_test: str | None = None
        self.violations: list[str] = []
        self.protected: tuple[str, ...] = ()
        self.allowed: tuple[str, ...] = ()
        self.installed = False


_guard = _Guard()


def _spellings(path: str | Path) -> set[str]:
    return {os.path.abspath(path), os.path.realpath(path)}


def _is_below(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == root or path.startswith(root + os.sep) for root in roots)


def protected_path(path: object) -> str | None:
    """Return the absolute path when a test must not change it, else None."""
    if isinstance(path, int) or path is None:
        return None
    absolute = os.path.abspath(os.fsdecode(path))  # type: ignore[arg-type]
    if not _is_below(absolute, _guard.protected) or _is_below(absolute, _guard.allowed):
        return None
    if "__pycache__" in absolute or absolute == os.devnull:
        return None
    for root in _guard.protected:
        if absolute.startswith(root + os.sep) and absolute[len(root) + 1 :].startswith(TOOL_ENTRIES):
            return None
    return absolute


def _is_local(host: object) -> bool:
    if host is None:
        return True
    name = os.fsdecode(host) if isinstance(host, bytes) else str(host)
    return name in _LOCAL_HOSTS or name.startswith("127.")


def _refuse(message: str) -> None:
    text = f"{message}\n{WHY}"
    _guard.violations.append(text)
    raise HermeticViolation(text)


def _audit(event: str, args: tuple) -> None:
    # Called for every audit event of the interpreter, so the common case must return at once.
    if _guard.current_test is None:
        return
    if event == "open":
        path, _mode, flags = args
        if isinstance(flags, int) and flags & _WRITE_FLAGS and (bad := protected_path(path)):
            _refuse(f"The test opened {bad} for writing. Write below the tmp_path fixture instead.")
    elif event in _PATH_EVENTS:
        positions, dir_fd = _PATH_EVENTS[event]
        if dir_fd is not None and len(args) > dir_fd and args[dir_fd] not in (-1, None):
            return
        for position in positions:
            if bad := protected_path(args[position]):
                _refuse(f"The test changed {bad} ({event}). Work below the tmp_path fixture instead.")
    elif event in _ADDRESS_EVENTS:
        address = args[-1]
        if isinstance(address, tuple) and not _is_local(address[0]):
            _refuse(f"The test tried to connect to {address[0]}. Fake the HTTP layer (tests/contract_harness.py).")
    elif event in _LOOKUP_EVENTS and not _is_local(args[0]):
        _refuse(f"The test tried to look up the host {args[0]!r}. Fake the HTTP layer (tests/contract_harness.py).")


def install() -> None:
    """Add the audit hook once per process. An audit hook cannot be removed, so it stays idle between tests."""
    if _guard.installed:
        return
    home = os.path.expanduser("~")
    _guard.protected = tuple(sorted(_spellings(REPOSITORY) | _spellings(home)))
    # On Windows the temporary folder is below the home folder.
    temporary = [tempfile.gettempdir(), *filter(None, (os.environ.get("RUNNER_TEMP"),))]
    _guard.allowed = tuple(sorted(set().union(*(_spellings(path) for path in temporary))))
    _guard.installed = True
    sys.addaudithook(_audit)


def allow_folder(path: str | Path) -> None:
    """Allow writing below one more folder, e.g., the one of ``pytest --basetemp``."""
    _guard.allowed = tuple(sorted({*_guard.allowed, *_spellings(path)}))


@contextlib.contextmanager
def expect_violation() -> Iterator[list[str]]:
    """Collect the violations of a block, so that a test of the guard itself does not fail."""
    before = len(_guard.violations)
    found: list[str] = []
    try:
        yield found
    finally:
        found.extend(_guard.violations[before:])
        del _guard.violations[before:]


def block_network_for_child_processes(environ: dict[str, str] | os._Environ[str]) -> None:
    """Send the HTTP requests of child processes to a port where nothing listens."""
    # One spelling each: the lower-case one wins, and a test that sets the other would have no effect.
    for name in ("http_proxy", "HTTPS_PROXY", "ALL_PROXY"):
        for other in {name.upper(), name.lower()} - {name}:
            environ.pop(other, None)
        environ[name] = "http://127.0.0.1:9"
    environ.pop("no_proxy", None)
    environ["NO_PROXY"] = "localhost,127.0.0.1,::1"
    # `uv run` would otherwise first install or remove packages in the environment that runs the tests.
    environ["UV_NO_SYNC"] = environ["UV_OFFLINE"] = "1"


def leave_the_ci_job_alone(environ: dict[str, str] | os._Environ[str]) -> None:
    """Remove the files through which a program talks to GitHub Actions. The tool adds a report to the job summary."""
    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH"):
        environ.pop(name, None)


def keep_git_in_the_foreground(environ: dict[str, str] | os._Environ[str]) -> None:
    """Stop Git from tidying a repository in the background, where its files change after the command has ended."""
    first = int(environ.get("GIT_CONFIG_COUNT", "0"))
    if "maintenance.auto" in {environ.get(f"GIT_CONFIG_KEY_{number}") for number in range(first)}:
        return  # A worker of pytest-xdist has the environment of the controller.
    settings = {"gc.auto": "0", "maintenance.auto": "false"}
    for number, (name, value) in enumerate(settings.items(), start=first):
        environ[f"GIT_CONFIG_KEY_{number}"], environ[f"GIT_CONFIG_VALUE_{number}"] = name, value
    environ["GIT_CONFIG_COUNT"] = str(first + len(settings))


def root_entries() -> set[str]:
    """Return the names in the repository root, without those of the test tools."""
    return {name for name in os.listdir(REPOSITORY) if not name.startswith(TOOL_ENTRIES)}


@dataclass(frozen=True)
class Snapshot:
    """The process-wide state that a test must leave as it found it."""

    environment: dict[str, str]
    folder: str
    handlers: tuple[object, ...]
    threads: frozenset[int]
    children: frozenset[int | None]

    @classmethod
    def take(cls) -> Snapshot:
        return cls(
            environment=_environment(),
            folder=os.getcwd(),
            handlers=_signal_handlers(),
            threads=frozenset(id(thread) for thread in threading.enumerate()),
            children=_children(),
        )

    def leaks(self, *, patience: float = 10.0) -> list[str]:
        """Put the state back, and describe what a test must clean up itself."""
        found: list[str] = []
        # main() itself sets variables for its worker processes, so a changed variable is no mistake of the test.
        for name, _ in _environment().items() ^ self.environment.items():
            if name in self.environment:
                os.environ[name] = self.environment[name]
            else:
                os.environ.pop(name, None)
        os.chdir(self.folder)
        if _signal_handlers() != self.handlers:
            found.append("a SIGINT or SIGTERM handler was replaced (use monkeypatch or put it back)")
            for number, handler in zip(_WATCHED_SIGNALS, self.handlers, strict=True):
                signal.signal(number, handler)  # type: ignore[arg-type]
        deadline = time.monotonic() + patience
        for thread in threading.enumerate():
            waits_for_nobody = thread.daemon and "heartbeat" not in thread.name  # A heartbeat goes on for ever.
            if id(thread) in self.threads or waits_for_nobody or thread is threading.current_thread():
                continue
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                found.append(f"the thread {thread.name} still runs (join it, or stop its executor)")
        if _children() - self.children:
            for child in multiprocessing.active_children():
                if child.daemon or child.pid in self.children:
                    continue
                child.join(max(0.0, deadline - time.monotonic()))
                if child.is_alive():
                    found.append(f"the child process {child.name} still runs (join it)")
        return found


_WATCHED_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def _signal_handlers() -> tuple[object, ...]:
    return tuple(signal.getsignal(number) for number in _WATCHED_SIGNALS)


def _children() -> frozenset[int | None]:
    return frozenset(child.pid for child in multiprocessing.active_children())


def _environment() -> dict[str, str]:
    environment = dict(os.environ)
    environment.pop("PYTEST_CURRENT_TEST", None)  # pytest itself changes it for each phase
    return environment


def begin(test: str) -> Snapshot:
    """Start to watch one test."""
    snapshot = Snapshot.take()
    _guard.current_test = test
    return snapshot


def end(snapshot: Snapshot) -> list[str]:
    """Stop to watch, and return one message for each rule that the test broke."""
    problems = [f"The test left something behind: {leak}. {WHY}" for leak in snapshot.leaks()]
    _guard.current_test = None
    problems = [*_guard.violations, *problems]
    _guard.violations.clear()
    return problems

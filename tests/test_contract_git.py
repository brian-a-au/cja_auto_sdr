"""What ``--git-commit`` says about Git is true, also when a step of it fails.

Real Git runs in a real repository. Each ``git`` command fails in turn, and each API request of the
snapshot fails in turn. After every run the test compares the messages with the repository.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import requests

from tests.contract_harness import DV_ID, CliResult, FakeAdobe, Workspace, healthy_org, run_cli

GIT_SETTINGS = {"core.fsync": "none", "gc.auto": "0", "maintenance.auto": "false"}
"""These only make Git faster."""
GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_COUNT": str(len(GIT_SETTINGS)),
    **{f"GIT_CONFIG_KEY_{number}": name for number, name in enumerate(GIT_SETTINGS)},
    **{f"GIT_CONFIG_VALUE_{number}": value for number, value in enumerate(GIT_SETTINGS.values())},
}
USER_FILES = {"README.md": "My own notes\n", ".gitignore": "*.bak\n", "staged.txt": "not for this commit\n"}
"""Files that the user keeps in the folder. ``staged.txt`` waits for a commit of the user."""


class Git:
    """Counts the ``git`` commands of a run, and makes the one at ``position`` fail in the given way.

    After ``fails`` the same command keeps failing, as in a damaged repository. The other faults happen once.
    """

    def __init__(self, position: int = -1, fault: str = ""):
        self.position, self.fault = position, fault
        self.commands: list[str] = []

    def start(self) -> None:
        self.real = subprocess.run
        subprocess.run = self._run  # type: ignore[assignment]

    def stop(self) -> None:
        subprocess.run = self.real

    def _run(self, args: Any, **options: Any) -> subprocess.CompletedProcess[Any]:
        if not isinstance(args, list) or args[0] != "git":
            return self.real(args, **options)
        self.commands.append(" ".join(args[1:3]))
        now = len(self.commands) - 1
        again = self.fault == "fails" and now > self.position and self.commands[now] == self.commands[self.position]
        if now != self.position and not again:
            return self.real(args, **options)
        if self.fault == "timeout":
            raise subprocess.TimeoutExpired(args, options.get("timeout") or 1)
        if self.fault == "missing":
            raise FileNotFoundError(2, "No such file or directory", "git")
        empty: Any = "" if options.get("text") else b""
        error = "fatal: injected failure"
        return subprocess.CompletedProcess(args, 128, empty, error if options.get("text") else error.encode())


def report(problems: list[str]) -> None:
    assert not problems, (
        "The run must say what the repository holds, exit with an error when the snapshot is not committed, and "
        "leave the files of the user alone:\n" + "\n".join(dict.fromkeys(problems))
    )


def _git(folder: Path, *arguments: str) -> str:
    # Only the settings of the test count here, and not those of the user who runs it.
    env = {**os.environ, **GIT_ENV, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TEMPLATE_DIR": ""}
    command = ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *arguments]
    return subprocess.run(
        command, cwd=folder, env=env, capture_output=True, text=True, check=True, timeout=60
    ).stdout.strip()


@pytest.fixture(scope="module")
def templates(tmp_path_factory) -> Path:
    """The folders that the runs start from: ``plain`` is no repository, ``repo`` has a remote and a commit."""
    base = tmp_path_factory.mktemp("git_templates")
    for start in ("plain", "repo"):
        folder = base / start / "snaps"
        folder.mkdir(parents=True)
        for name, text in USER_FILES.items():
            (folder / name).write_text(text, encoding="utf-8")
    folder = base / "repo" / "snaps"
    _git(base / "repo", "init", "-q", "--bare", "-b", "main", "remote.git")
    _git(folder, "init", "-q", "-b", "main")
    for name, value in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(folder, "config", name, value)
    _git(folder, "add", "README.md", ".gitignore")
    _git(folder, "commit", "-q", "-m", "Mine")
    _git(folder, "remote", "add", "origin", "../remote.git")
    _git(folder, "push", "-q", "-u", "origin", "main")
    _git(folder, "add", "staged.txt")
    return base


def _head(repository: Path, git_dir: str = ".git") -> str | None:
    """The commit of the branch, read from the files."""
    folder = repository / git_dir
    if not (folder / "HEAD").exists():
        return None
    reference = folder / (folder / "HEAD").read_text(encoding="utf-8").strip().removeprefix("ref: ")
    return reference.read_text(encoding="utf-8").strip() if reference.exists() else None


def _run(
    tmp_path: Path, templates: Path, start: str, git: Git, answer: Callable[[], Any] | None = None
) -> tuple[CliResult, list[str]]:
    """One run of the SDR with a commit and a push. Returns also what is not true in its messages."""
    workspace = Workspace.create(tmp_path)
    shutil.copytree(templates / start, workspace.root, dirs_exist_ok=True)
    folder = workspace.root / "snaps"
    before = _head(folder)
    result = run_cli(
        [DV_ID, "--format", "json", "--skip-validation", "--git-commit", "--git-push", "--git-dir", "snaps"],
        workspace,
        env=GIT_ENV,
        patches=[lambda: git, *([answer] if answer else [])],
    )
    said = result.stdout + result.stderr
    after, remote = _head(folder), _head(workspace.root, "remote.git")
    names = _git(folder, "ls-tree", "-r", "--name-only", "HEAD").splitlines() if after else []
    parts = [name for name in names if DV_ID in name]
    problems = []
    if result.escaped is not None:
        problems.append(f"a traceback: {result.escaped!r}")
    if bool(re.search(r"^\s*Committed: ", said, re.MULTILINE)) is not bool(parts):
        problems.append(f"the message about the commit is wrong, the last commit holds {names}")
    if ("Pushed to remote" in said) is not (bool(parts) and remote == after):
        problems.append("the message about the push is wrong")
    if (result.exit_code == 0) is not (bool(parts) and remote == after):
        problems.append(f"exit code {result.exit_code}, the commit holds {parts}, pushed: {remote == after}")
    if not parts and start == "repo" and after != before:
        problems.append("a commit with no snapshot")
    settings = Path("snaps", ".git", "config")
    if start == "repo" and (workspace.root / settings).read_bytes() != (templates / start / settings).read_bytes():
        problems.append("the settings of the repository of the user were changed, as if it was a new one")
    if "staged.txt" in names:
        problems.append("the commit holds a file of the user")
    problems += [
        f"{name} of the user was changed"
        for name, text in USER_FILES.items()
        if (folder / name).read_text(encoding="utf-8") != text
    ]
    if parts:
        files = [next(part for part in parts if part.endswith(f"/{name}.json")) for name in ("metrics", "dimensions")]
        text = _git(folder, "show", *(f"HEAD:{file}" for file in files))
        for name in ("metrics", "dimensions"):
            rows, end = json.JSONDecoder().raw_decode(text)
            text = text[end:].lstrip()
            wanted = getattr(healthy_org(), name)[DV_ID]
            if len(rows) != len(wanted):
                problems.append(f"the commit holds {len(rows)} rows in {name}.json, the data view has {len(wanted)}")
    return result, problems


@pytest.mark.parametrize("start", ["plain", "repo"])
def test_each_git_command_fails_in_turn(start, templates, tmp_path):
    good = Git()
    result, problems = _run(tmp_path / "good", templates, start, good)
    assert (start == "repo") is ("Pushed to remote" in result.stdout), result.describe()
    problems = [f"with no failure: {problem}" for problem in problems]
    # After the setup of a new repository the commands are those of the other start.
    commands = good.commands[: good.commands.index("commit -m") + 1] if start == "plain" else good.commands
    for position, command in enumerate(commands):
        # A timeout and a missing program take the same way through the code, so they take turns.
        faults = ("fails", ("timeout", "missing")[position % 2])
        for fault in faults if start == "repo" else [faults[position // 2 % 2]]:
            git = Git(position, fault)
            _result, found = _run(tmp_path / f"{position}_{fault}", templates, start, git)
            problems += [f"git {command} (call {position}, {fault}): {problem}" for problem in found]
    report(problems)


class FailRequest:
    """Answers the API requests from the given one on with an error, as when the API goes down."""

    def __init__(self, position: int):
        self.position, self.seen = position, 0
        self.lock = threading.Lock()

    def start(self) -> None:
        self.real = request = requests.Session.request

        def answer(session: requests.Session, method: str, url: str, **options: Any) -> requests.Response:
            with self.lock:
                self.seen += 1
                down = self.seen > self.position
            if down:
                return FakeAdobe._response(url, 500, {"statusCode": 500, "message": "injected failure"})
            return request(session, method, url, **options)

        requests.Session.request = answer  # type: ignore[method-assign]

    def stop(self) -> None:
        requests.Session.request = self.real  # type: ignore[method-assign]


def test_an_api_that_goes_down_leaves_no_cut_commit(templates, tmp_path):
    """The snapshot of the commit has requests of its own. An empty one records every component as removed."""
    problems = []
    for position in range(1, 200):
        outage = FailRequest(position)
        result, found = _run(tmp_path / str(position), templates, "repo", Git(), lambda outage=outage: outage)
        problems += [f"the API is down after request {position}: {problem}" for problem in found]
        if outage.seen <= position:
            assert result.exit_code == 0, result.describe()
            break
    report(problems)

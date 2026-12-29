"""Tools of the contract tests for the command line.

Everything here comes from the real parser: ``PARSER`` is what ``parse_arguments()``
builds, ``sample()`` gives a working value for any option, ``validate()`` runs a command
line up to the point where the command would start, and ``Lab`` runs it to the end and
returns the outcome as a set of facts that two runs can be compared by.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import io
import json
import logging
import os
import random
import re
import shutil
import sys
import tempfile
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Executor, Future
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cja_auto_sdr import generator
from cja_auto_sdr.cli import option_scope
from cja_auto_sdr.cli.commands import watch
from cja_auto_sdr.cli.option_scope import OPTION_COMMANDS, OPTION_NEEDS, active_command
from cja_auto_sdr.cli.parser import parse_arguments
from cja_auto_sdr.output import notion_org_publisher
from cja_auto_sdr.output.notion_database import DATABASE_SCHEMA
from cja_auto_sdr.output.writers import notion
from tests.contract_harness import (
    CREDENTIALS,
    DV_ID,
    DV_ID_2,
    MODES,
    CliResult,
    FakeOrg,
    Mode,
    Workspace,
    component,
    healthy_org,
    remove_file,
    remove_tree,
    run_cli,
    with_slashes,
)
from tests.logging_isolation import LoggerState, LoggingState, restore_logging_state, snapshot_logging_state

_DEFAULTS_FROM_ENVIRONMENT = re.compile(r"^(CJA_|LOG_|NOTION_|RETRY_|MAX_RETRIES$|OUTPUT_DIR$)")

with patch.dict(os.environ):
    for _name in [name for name in os.environ if _DEFAULTS_FROM_ENVIRONMENT.match(name)]:
        del os.environ[_name]
    PARSER: argparse.ArgumentParser = parse_arguments([], return_parser=True, enable_autocomplete=False)

ACTIONS: dict[str, argparse.Action] = {action.dest: action for action in PARSER._actions}
"""Every option and argument of the CLI by its dest."""

# ---------------------------------------------------------------------------
# A working value for every option
# ---------------------------------------------------------------------------

SAMPLE_VALUES: dict[str, tuple[str, ...]] = {
    "data_views": (DV_ID_2,),
    "circuit_timeout": ("7",),
    "compare_snapshots": ("{snapshot}", "{snapshot_2}"),
    "config_file": ("other_config.json",),
    "diff_labels": ("Left", "Right"),
    "discovery_sort": ("-name",),
    "explain_exit_code": ("1",),
    "git_dir": ("other_git",),
    "git_message": ("my message",),
    "ignore_fields": ("description,name,title",),
    "inspect_org_report_snapshot": ("{org_snapshot}",),
    "keep_since": ("1d",),
    "max_retries": ("1",),
    "notion_database_id": ("0" * 32,),
    "notion_database_title": ("My title",),
    "org_cache_max_age": ("0",),
    "org_compare_report": ("{org_snapshot}",),
    "org_duplicate_threshold": ("0",),
    "org_exclude": ("Two|orders|page|Two",),
    "org_filter": ("Two|orders|page|spring",),
    "org_limit": ("1",),
    "org_report_keep_since": ("1d",),
    "org_report_snapshot_org": ("OTHER@AdobeOrg",),
    "org_similarity_max_dvs": ("1",),
    "org_sample_size": ("1",),
    "output_dir": ("other_dir",),
    "profile": ("contract",),
    "profile_add": ("added",),
    "profile_import": ("imported", "config.json"),
    "profile_show": ("contract",),
    "profile_test": ("contract",),
    "push_to_notion": ("{sdr_json}",),
    "quality_policy": ("policy.json",),
    "retry_max_delay": ("60",),
    "show_only": ("added",),
    "trending_window": ("2",),
    "snapshot_dir": ("{snapshot_dir}",),
    "diff_snapshot": ("{snapshot}",),
    "warn_threshold": ("0",),
    "watch_data_views": (DV_ID,),
    "watch_interval": ("2h",),
    "workers": ("2",),
}
"""Values for options where a value made from the metavar and the type would do nothing."""

_SAMPLE_BY_METAVAR = {"DATA_VIEW_ID_OR_NAME": DV_ID, "FILE": "option_file.out", "PATH": "option_path.json"}


def accepted_together(argv: Iterable[str], options: dict[str, list[str]]) -> tuple[list[str], dict[str, Verdict]]:
    """Return the names of the *options* that the validation accepts in one command line, and why it rejects the others.

    *options* holds the tokens of each option. They are tried together. A message that names one of them says which
    one to leave out, and otherwise each half is tried.
    """
    line, accepted, rejected = tuple(argv), [], {}

    def _try(names: list[str]) -> None:
        if not names:
            return
        tokens = [token for name in (*accepted, *names) for token in options[name]]
        verdict = validate((*line, *tokens))
        if not verdict.rejected:
            accepted.extend(names)
            return
        named = names if len(names) == 1 else [name for name in names if names_option(verdict.stderr, ACTIONS[name])]
        if len(named) == 1:
            rejected[named[0]] = verdict
            _try([name for name in names if name != named[0]])
        else:
            _try(names[: len(names) // 2])
            _try(names[len(names) // 2 :])

    _try(list(options))
    return accepted, rejected


def sample(action: argparse.Action, choice: str | None = None) -> list[str]:
    """Return the tokens that give *action* a valid value that is not its default."""
    flag = [option_flag(action)] if action.option_strings else []
    if choice is not None:
        return [*flag, choice]
    if action.nargs == 0:
        return flag
    if action.dest in SAMPLE_VALUES:
        values = SAMPLE_VALUES[action.dest]
        # argparse takes a separate value that starts with a dash for an option.
        return [f"{flag[0]}={values[0]}"] if values[0].startswith("-") else [*flag, *values]
    if action.choices:
        return [*flag, next(str(item) for item in action.choices if item != action.default)]
    if action.metavar in _SAMPLE_BY_METAVAR:
        return [*flag, _SAMPLE_BY_METAVAR[action.metavar]]
    if is_number(action):
        # A small number is above every default of 0 and below every other default.
        return [*flag, "0.1" if isinstance(action.type("1"), float) else "2" if action.default == 1 else "1"]
    raise AssertionError(
        f"There is no sample value for {flag or action.dest}. The contract tests run every option once, and they "
        f"cannot guess a value for the metavar {action.metavar!r}. Add '{action.dest}' to SAMPLE_VALUES in {__file__}."
    )


def is_number(action: argparse.Action) -> bool:
    """Return True when the type of *action* makes a number from text."""
    if action.type is None or action.nargs == 0 or action.choices:
        return False
    for text in ("1", "0"):
        with contextlib.suppress(Exception):
            return isinstance(action.type(text), (int, float))
    return False


def option_flag(action: argparse.Action) -> str:
    """Return the first long name of the option, or its only name."""
    return next((name for name in action.option_strings if name.startswith("--")), action.dest)


def names_option(text: str, action: argparse.Action) -> bool:
    """Return True when *text* names the option by one of its names, or a data view argument."""
    if not action.option_strings:
        return "data view" in text.lower()
    return any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) for name in action.option_strings)


# ---------------------------------------------------------------------------
# Validation only
# ---------------------------------------------------------------------------


class _CommandStarts(BaseException):
    """Raised at the point where the validation is done and the command would run."""


@dataclass
class Verdict:
    """What the validation layer says about a command line."""

    argv: tuple[str, ...]
    exit_code: int | None
    """The exit code of a rejection, or ``None`` when the command would run."""
    stderr: str
    run_mode: str | None = None

    @property
    def rejected(self) -> bool:
        return self.exit_code not in (None, 0)

    def describe(self) -> str:
        return f"$ cja_auto_sdr {' '.join(self.argv)}\nexit {self.exit_code}\n{self.stderr[-1500:]}"


@cache
def _folder_for_validation() -> tempfile.TemporaryDirectory:
    """The run summary and the log are written also when the command does not start."""
    return tempfile.TemporaryDirectory()


def validate(argv: Iterable[str]) -> Verdict:
    """Parse and validate one command line with the real ``main()``. The command does not run."""
    arguments = tuple(argv)
    seen: dict[str, Any] = {}
    real = generator._warn_ineffective_options

    def _stop(args: argparse.Namespace, mode: Any) -> None:
        real(args, mode)
        seen["mode"] = mode.value
        raise _CommandStarts

    out, err = io.StringIO(), io.StringIO()
    environment = {name: value for name, value in os.environ.items() if not _DEFAULTS_FROM_ENVIRONMENT.match(name)}
    code: int | None = None
    with (
        contextlib.chdir(_folder_for_validation().name),
        patch.dict(os.environ, {**environment, "NO_COLOR": "1", "CJA_NO_DOTENV": "1"}, clear=True),
        patch.object(sys, "argv", ["cja_auto_sdr", *arguments]),
        patch.object(generator, "_warn_ineffective_options", _stop),
        # Some commands print their own warning later, after the point where this stops.
        patch.object(option_scope, "OWN_WARNINGS", {}),
        # The policy file of an example does not exist.
        patch.object(generator, "_load_quality_policy_if_configured"),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        try:
            generator.main()
        except _CommandStarts:
            pass  # the options were accepted, and that is all we want to know
        except SystemExit as exit_:
            code = exit_.code if isinstance(exit_.code, int) else int(exit_.code is not None)
    return Verdict(arguments, code, err.getvalue(), seen.get("mode"))


# ---------------------------------------------------------------------------
# Whole runs that can be compared
# ---------------------------------------------------------------------------

_NOISE = [
    (re.compile(pattern), replacement)
    for pattern, replacement in (
        (r"\x1b\[[0-9;]*[A-Za-z]", ""),
        (r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d)?([.,]\d+)?(\+\d\d:\d\d|Z)?( [A-Z]{2,4}\b)?", "<time>"),
        (r"\b\d\d:\d\d:\d\d\b", "<time>"),
        (r"\d{8}_\d{6}(_\d+)?", "<stamp>"),
        (r"\d+(\.\d+)? ?(s|ms|seconds?|minutes?)\b", "<duration>"),
        (r'"[a-z_]*(duration|seconds|elapsed|time)[a-z_]*": -?[\d.e-]+', "<duration>"),
        (r"\( *\d+\.\d+%\)", "<percent>"),
        (r"\d+(\.\d+)? [a-z ]+(/| per )(second|s|sec|minute)\b", "<rate>"),
        (r"\b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "<uuid>"),
        (r'\b[0-9a-f]{40}\b|\b[0-9a-f]{64}\b|\b[0-9a-f]{7,8}\b|"batch_id": "\w+"', "<hash>"),
        (r'pid[=: ]+\d+|"(pid|process|thread)(_?[a-z]+)?": ("[^"]*"|\d+)', "<process>"),
        (r"\d+(\.\d+)? (B|KB|MB)\b", "<size>"),
    )
]


def _clean(text: str, folder: Path) -> str:
    text = with_slashes(text).replace(folder.as_posix(), "<folder>")
    for pattern, replacement in _NOISE:
        text = pattern.sub(replacement, text)
    return text


def _lines(cleaned: str) -> set[str]:
    # A progress bar redraws itself, so its text depends on the speed of the machine.
    parts = re.split(r"[\r\n]+", cleaned)
    # The steps in the performance summary are sorted by their time.
    drawn = ("it/s", "%|", "PERFORMANCE SUMMARY")
    return {part.strip() for part in parts if part.strip() and not any(word in part for word in drawn)}


def _file_text(data: bytes) -> str:
    if data[:2] != b"PK":
        return data.decode("utf-8", "replace")
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        return "\n".join(
            book.read(name).decode("utf-8", "replace") for name in book.namelist() if "docProps" not in name
        )


@dataclass
class Outcome:
    """The facts of one run: exit code, lines of both streams, requests, and the content of every file."""

    result: CliResult
    facts: frozenset[tuple[str, ...]]
    reads: frozenset[str] = field(default=frozenset())
    """The options that the code of the command read, without the checks before it."""


class _RecordingNamespace(argparse.Namespace):
    """Notes which attributes the command reads."""

    def __getattribute__(self, name: str) -> Any:
        if not name.startswith("_") and sys._getframe(1).f_code.co_name not in {"_main_impl", "_stderr_errors_as_json"}:
            _reads.add(name)
        return super().__getattribute__(name)


_reads: set[str] = set()


def _record_reads() -> Any:
    real = generator._warn_ineffective_options

    def _warn(args: argparse.Namespace, mode: Any) -> None:
        real(args, mode)
        _reads.clear()
        args.__class__ = _RecordingNamespace

    return patch.object(generator, "_warn_ineffective_options", _warn)


class FakeNotion:
    """Stands for the client of the notion-client package, and prints every call to Notion."""

    run = ""
    """Makes the IDs of the pages of one run differ from those of another run."""
    calls = 0

    def __init__(self, path: str = "notion") -> None:
        self._path = path

    def __getattr__(self, name: str) -> FakeNotion:
        return FakeNotion(f"{self._path}.{name}")

    def __call__(self, **arguments: Any) -> dict[str, Any]:
        print(f"{self._path} {json.dumps(arguments, sort_keys=True, default=str)}")
        FakeNotion.calls += 1
        listing = self._path.endswith((".list", ".query"))
        fields = {name: {"type": next(iter(entry), None)} for name, entry in DATABASE_SCHEMA.items()}
        return {
            "id": hashlib.md5(f"{FakeNotion.run}{FakeNotion.calls}".encode(), usedforsecurity=False).hexdigest(),
            "url": "https://notion.example/page",
            "results": [] if listing else None,
            "data_sources": [{"id": "d" * 32}],
            "properties": fields,
        }


def _notion(module: Any) -> Any:
    return patch.object(module, "_require_notion_client", lambda: lambda *_args, **_options: FakeNotion())


def _open_nothing() -> Any:
    def _open(path: Any) -> bool:
        print(f"opened {path}")
        return True

    return patch.object(generator, "open_file_in_default_app", _open)


def _no_chance() -> Any:
    """Give the runs without ``--sample-seed`` the same sample each time."""
    seed = random.seed
    return patch.object(random, "seed", lambda value=None: seed(0 if value is None else value))


def _one_watch_cycle() -> Any:
    watch._stop_requested.clear()

    def _sleep(seconds: int) -> None:
        print(f"next cycle in {seconds} units", file=sys.stderr)
        watch._stop_requested.set()

    return patch.object(watch, "_sleep_with_stop", _sleep)


def lab_org(*, earlier: bool = False) -> FakeOrg:
    """The healthy organization, changed so that every option has work.

    Both data views have quality issues in the metrics and in the dimensions, and the same
    components, so they are a pair with high similarity. In three metrics a field differs
    between the two data views, and between the state now and the *earlier* state, which the
    snapshots hold. The dimensions never differ.
    """
    org = healthy_org()
    org.metrics[DV_ID].append(component("metrics", "orders_copy", "Orders", description=""))
    org.dimensions[DV_ID].append(component("dimensions", "page_copy", "Page", description=""))
    org.metrics[DV_ID_2] = copy.deepcopy(org.metrics[DV_ID])
    org.dimensions[DV_ID_2] = copy.deepcopy(org.dimensions[DV_ID])
    org.connections.append({**org.connections[0], "id": "dg_connection_two", "name": "Connection Two"})
    # One item of each kind of inventory changed, one is new and one is gone.
    for rows in (org.segments, org.calculated_metrics):
        extra = copy.deepcopy(rows[0])
        state = "gone" if earlier else "new"
        rows.append({**extra, "id": f"{extra['id']}_{state}", "name": f"A {state} item"})
        if not earlier:
            rows[0]["description"] = "A new description"
    if not earlier:
        orders, revenue, visits, _ = org.metrics[DV_ID]
        orders["description"] = "A new description"
        revenue["description"] = "Another new description"
        # Not "hidden": Adobe leaves a hidden component out, so the data views would no longer be equal.
        visits["precision"] = 3
        org.data_views[0].update(description="A new description of the data view", modifiedDate="2026-03-05T10:00:00Z")
    return org


_FRESH_LOGGING = LoggingState(loggers={None: LoggerState((), logging.WARNING, True, False)}, disable_level=0)


def _stamp(path: str) -> tuple[int, ...]:
    info = os.stat(path)
    return info.st_mtime_ns, info.st_size, info.st_ino, info.st_mode


class _Folder:
    """A folder that goes back to its first state, by touching only what a run changed."""

    def __init__(self, live: Path, template: Path) -> None:
        self.live, self.template = live, template
        shutil.copytree(live, template)
        self._folders = {str(path.relative_to(live)) for path in live.rglob("*") if path.is_dir()} | {"."}
        self._files = {str(path.relative_to(live)): _stamp(str(path)) for path in live.rglob("*") if not path.is_dir()}

    def _walk(self) -> Iterator[tuple[str, bool]]:
        """Yield each path below the folder, and whether it is a folder. A new folder is one entry."""
        waiting = ["."]
        while waiting:
            parent = waiting.pop()
            with os.scandir(self.live / parent) as entries:
                for entry in entries:
                    name = os.path.normpath(os.path.join(parent, entry.name))
                    is_folder = entry.is_dir(follow_symlinks=False)
                    if is_folder and name in self._folders:
                        waiting.append(name)
                    yield name, is_folder

    def restore(self) -> None:
        seen = set()
        for name, is_folder in list(self._walk()):
            path = str(self.live / name)
            seen.add(name)
            if is_folder and name not in self._folders:
                remove_tree(Path(path))
            elif not is_folder and name not in self._files:
                remove_file(Path(path))
            elif not is_folder and _stamp(path) != self._files[name]:
                self._copy(name)
        for name in sorted(self._folders - seen - {"."}):
            (self.live / name).mkdir()
        for name in self._files.keys() - seen:
            self._copy(name)

    def _copy(self, name: str) -> None:
        path = str(self.live / name)
        with contextlib.suppress(FileNotFoundError):
            remove_file(Path(path))
        shutil.copy2(self.template / name, path)
        self._files[name] = _stamp(path)

    def changed(self) -> Iterator[tuple[str, bytes | None]]:
        """Yield each file that is new or has other content, and with ``None`` each file that is gone."""
        seen = set()
        for name, is_folder in self._walk():
            seen.add(name)
            path = self.live / name
            if is_folder:
                if name not in self._folders:
                    for new in path.rglob("*"):
                        if new.is_file():
                            yield str(new.relative_to(self.live)), new.read_bytes()
            elif name not in self._files:
                yield name, path.read_bytes()
            elif _stamp(str(path)) != self._files[name]:
                data = path.read_bytes()
                if data != (self.template / name).read_bytes():
                    yield name, data
        for name in self._files.keys() - seen:
            yield name, None


class OneJobAfterTheOther(Executor):
    """Runs each data view of a batch inside ``submit()``.

    The real workers are processes, and each one has its own log handlers. As threads they replace the handlers of
    each other, and a log line that comes in between is lost. Two equal runs then differ by chance.
    """

    def __init__(self, max_workers: int | None = None) -> None:
        self.max_workers = max_workers

    def submit(self, function: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        job: Future[Any] = Future()
        try:
            job.set_result(function(*args, **kwargs))
        except Exception as error:
            job.set_exception(error)
        return job


def _one_job_after_the_other() -> Any:
    return patch.object(generator, "ProcessPoolExecutor", OneJobAfterTheOther)


class Lab:
    """Runs command lines, each one in the same fresh workspace."""

    def __init__(self, tmp_path: Path) -> None:
        self.folder = tmp_path.resolve()
        self.workspace = Workspace.create(self.folder / "live")
        root, home = self.workspace.root, self.workspace.home
        inputs = root / "inputs"
        inputs.mkdir(exist_ok=True)
        inventory = ("--include-segments", "--include-calculated", "--quiet")
        for name, org in (("first.json", lab_org(earlier=True)), ("second.json", lab_org())):
            self._start((DV_ID, "--snapshot", str(inputs / name), *inventory), org=org)
        for name in ("snapshot", "snapshot_2", "snapshot_dir", "sdr_json", "org_snapshot"):
            getattr(self.workspace, f"make_{name}")()
        # Old snapshots in the default folder, so that --keep-last and --keep-since have work.
        shutil.copytree(inputs / "snapshots", root / "snapshots")
        (root / "policy.json").write_text(json.dumps({"max_issues": 1}), encoding="utf-8")
        for path, letter in ((root / "other_config.json", "F"), (home / ".cja/orgs/contract/config.json", "E")):
            path.write_text(json.dumps({**CREDENTIALS, "org_id": letter * 24 + "@AdobeOrg"}), encoding="utf-8")
            path.chmod(0o600)
        org_report = ("--org-report", "--include-names", "--include-metadata", "--quiet")
        publish = (DV_ID, "--format", "notion", "--quiet")
        for argv in (
            (*org_report, "--use-cache"),
            # The window needs stored reports, and each run stores one.
            (*org_report, "--trending-window", "2"),
            # The page of the second publish leaves the first one behind as an orphan.
            publish,
            (*publish, "--notion-force-new"),
        ):
            FakeNotion.run = " ".join(argv)
            earlier = self._start(argv, org=lab_org(earlier=True))
            assert earlier.exit_code == 0, earlier.describe()
        FakeNotion.run = ""
        shutil.rmtree(root / "logs", ignore_errors=True)
        self._files = _Folder(self.folder / "live", self.folder / "template")
        self._outcomes: dict[tuple[str, ...], Outcome] = {}
        self._noise: dict[tuple[str, ...], frozenset] = {}

    def run(self, argv: Iterable[str], *, org: FakeOrg | None = None, env: dict[str, str] | None = None) -> Outcome:
        self._files.restore()
        result = self._start(argv, org=org, env=env)
        return Outcome(result, self._facts(result), frozenset(_reads))

    def _start(
        self, argv: Iterable[str], *, org: FakeOrg | None = None, env: dict[str, str] | None = None
    ) -> CliResult:
        _reads.clear()
        FakeNotion.calls = 0
        # Without a handler, logging prints warnings on stderr. A handler of an earlier run or of pytest hides them.
        logging_before = snapshot_logging_state()
        restore_logging_state(_FRESH_LOGGING)
        handlers, logging.root.handlers = logging.root.handlers, []
        try:
            return run_cli(
                argv,
                self.workspace,
                org=org or lab_org(),
                env={"NOTION_TOKEN": "token", "NOTION_PARENT_PAGE_ID": "a" * 32, **(env or {})},
                patches=(
                    _open_nothing,
                    _no_chance,
                    _one_watch_cycle,
                    _one_job_after_the_other,
                    _record_reads,
                    lambda: _notion(notion),
                    lambda: _notion(notion_org_publisher),
                ),
            )
        finally:
            logging.root.handlers = handlers
            restore_logging_state(logging_before)

    def _facts(self, result: CliResult) -> frozenset[tuple[str, ...]]:
        facts: set[tuple[str, ...]] = {("exit", str(result.exit_code))}
        if result.escaped is not None:
            facts.add(("traceback", repr(result.escaped)))
        stdout = _clean(result.stdout, self.folder)
        facts.update(("stdout", line) for line in _lines(stdout))
        # The order of the lines, without the log lines, which come from several threads.
        printed = [
            line
            for line in stdout.splitlines()
            # The performance summary is sorted by time.
            if not re.search(r" - [A-Z]+ - |<percent>", line)
        ]
        # The workers of a batch print at the same time.
        if not any("SDR_Batch" in name for name in result.written):
            facts.add(("order of stdout", *printed))
        facts.update(("stderr", line) for line in _lines(_clean(result.stderr, self.folder)))
        for request, count in Counter(result.requests).items():
            # Each thread of the org report signs in, and how many threads start depends on the speed of the machine.
            # With --org-shared-client there is always one sign-in, and without it there are at least two.
            several = "/ims/token/" in request[1] and count > 1
            facts.add(("request", *request, "several" if several else str(count)))
        for relative, data in self._files.changed():
            name = _clean(relative, self.folder)
            if ".git" in Path(relative).parts:
                if name.endswith("logs/HEAD") and data is not None:
                    facts.update(("commit", line.split("\t")[-1]) for line in data.decode("utf-8").splitlines())
                continue
            if data is None:
                facts.add(("file is gone", name))
                continue
            # The lines of worker threads are mixed between the log files.
            name = "log" if name.endswith(".log") else name
            facts.add(("file", name))
            facts.update(("file", name, line) for line in _lines(_clean(_file_text(data), self.folder)))
        return frozenset(facts)

    def baseline(self, argv: tuple[str, ...]) -> Outcome:
        """Return the outcome of *argv*. The tests of one mode run one after the other and share the outcomes."""
        if argv not in self._outcomes:
            if len(self._outcomes) >= 100:
                del self._outcomes[next(iter(self._outcomes))]
            self._outcomes[argv] = self.run(argv)
        return self._outcomes[argv]

    def noise(self, argv: tuple[str, ...]) -> frozenset:
        """Return the facts that differ between two runs of the same command."""
        if argv not in self._noise:
            self._noise[argv] = self.baseline(argv).facts ^ self.run(argv).facts
        return self._noise[argv]

    def changes(self, argv: tuple[str, ...], after: Outcome) -> frozenset:
        """Return the facts in which *after* differs from the baseline of *argv*."""
        before = self.baseline(argv)
        if before.facts == after.facts:
            return frozenset()
        noise = self.noise(argv)
        order_is_noise = any(fact[0] == "order of stdout" for fact in noise)
        return frozenset(
            fact
            for fact in (before.facts ^ after.facts) - noise
            if not (order_is_noise and fact[0] == "order of stdout")
        )

    def lasting_changes(
        self, argv: tuple[str, ...], other: tuple[str, ...], *, ignore: Callable[[tuple[str, ...]], bool]
    ) -> frozenset:
        """Return the facts in which *other* differs from *argv* in each of seven runs, so not by chance.

        Facts that *ignore* accepts do not count, and without another difference one run is enough. With three
        runs, a fact that changes in every second run gave a false alarm in one of about 60 comparisons.
        """

        def changes(words: tuple[str, ...]) -> frozenset:
            return frozenset(fact for fact in self.changes(argv, self.run(words)) if not ignore(fact))

        changed = changes(other)
        for _ in range(6):
            if changed:
                # A difference that also comes back between two runs of the same command is chance.
                again = changes(argv)
                if any(fact[0] == "order of stdout" for fact in again):
                    changed = frozenset(fact for fact in changed if fact[0] != "order of stdout")
                changed = (changed - again) & changes(other)
        return changed

    def effect(self, argv: tuple[str, ...], extra: Iterable[str]) -> tuple[Outcome, frozenset]:
        """Return the run of *argv* with *extra* and the facts that *extra* changes."""
        after = self.baseline((*argv, *extra))
        return after, self.changes(argv, after)


def base_argv(mode: Mode) -> tuple[str, ...]:
    """The command line of *mode* for the comparison of runs. JSON is faster than Excel and shows more than the console."""
    action = ACTIONS["format"]
    if command_of(mode) in ("sdr", "batch", "inventory_only", "org_stats_only") and not any(
        name in mode.argv for name in action.option_strings
    ):
        return (*mode.argv, "--format", "json")
    return mode.argv


def command_of(mode: Mode) -> str:
    """The command of ``cli/option_scope.py`` that *mode* runs."""
    argv = [token if not token.startswith("{") else "file.json" for token in mode.argv]
    return active_command(PARSER.parse_args(argv), mode.run_mode)


_OTHER_WORDS: dict[str, dict[str, str]] = {
    # The commands of MODES use IDs, which match in every way, and ask for every inventory.
    "name_match": {DV_ID: "contract one"},
    "include_segments_inventory": {"--include-all-inventory": "--include-derived"},
    "include_calculated_metrics": {"--include-all-inventory": "--include-derived"},
    "include_derived_inventory": {"--include-all-inventory": "--include-segments"},
    "auto_prune": {"--keep-last": "", "1": ""},
    "profile_overwrite": {"imported": "contract"},
}
"""Option -> words to replace in the command line of a mode, or to take away, so that the option has work."""


def with_companions(argv: tuple[str, ...], dest: str) -> tuple[str, ...]:
    """Add the option without which *dest* has no effect, as ``OPTION_NEEDS`` tells it."""
    argv = tuple(word for word in (_OTHER_WORDS.get(dest, {}).get(word, word) for word in argv) if word)
    needs = OPTION_NEEDS.get(dest, ())
    args = PARSER.parse_args([token if not token.startswith("{") else "file.json" for token in argv])
    if not needs or any(
        getattr(args, need, None) is not None and getattr(args, need) is not False for need in needs if "=" not in need
    ):
        return argv
    if needs[0] == "format=notion":
        kept = argv[:-2] if argv[-2:-1] == ("--format",) else argv
        return (*kept, "--format", "notion")
    return (*with_companions(argv, needs[0]), *sample(ACTIONS[needs[0]]))


def _without(argv: tuple[str, ...], action: argparse.Action) -> tuple[str, ...]:
    """Take the option and its values out of *argv*."""
    for at, word in enumerate(argv):
        if word in action.option_strings:
            return argv[:at] + argv[at + (0 if action.nargs == 0 else action.nargs or 1) + 1 :]
    return argv


def home_argv(dest: str) -> tuple[str, ...]:
    """A command line in which the option *dest* has work to do, without the option itself."""
    action = ACTIONS[dest]
    if any(dest == command_of(mode) for mode in MODES):
        return ()
    homes = [mode for mode in MODES if command_of(mode) in OPTION_COMMANDS.get(dest, {"sdr"})]
    for mode in homes:
        if not set(action.option_strings) & set(mode.argv):
            return with_companions(base_argv(mode), dest)
    # The option is part of every command line that uses it. An option that nothing uses gets any command.
    return _without(base_argv((homes or MODES)[0]), action)

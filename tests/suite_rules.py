"""Static rules for the test suite itself, applied to every Python file below ``tests/``.

A test that is flaky, or that cannot fail, is worse than no test: it hides a bug or stops an
unrelated change. The rules read the source only, so a new test file is covered with no edit.

``EXCEPTIONS`` holds the places where a rule does not fit, each with its reason. The test in
``test_contract_test_suite.py`` also fails when an exception is no longer needed.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from tests.category_rules import auto_test_markers_for_file

MINIMUM_WAIT_SECONDS = 10

RULES = {
    "sleep": (
        "time.sleep() outside a polling loop. A fixed sleep is a guess about the speed of the machine: too short on a "
        "busy runner, and wasted time elsewhere. Wait for a threading.Event, poll in a while loop with a deadline, or "
        "move the clock with monkeypatch."
    ),
    "clock": (
        "an assertion on measured time in the unit slice. The runners are shared and the slice runs in parallel, so a "
        "time limit fails at random. Assert the work that was done (e.g., count the calls), or mark the test with "
        "pytest.mark.slow and skip it when PYTEST_XDIST_WORKER is set, so that it runs alone."
    ),
    "deadline": (
        f"a wait of less than {MINIMUM_WAIT_SECONDS} seconds for something that must happen. A busy runner needs "
        "longer to start a process or a thread. A long limit costs nothing, because the wait ends at the event."
    ),
    "signal-file": (
        "a file that another process waits for, written in two steps. The file exists before it holds the text, so "
        "the reader sees an empty file on a busy runner. Write a temporary file and rename it with os.replace()."
    ),
    "hollow": (
        "a test with no assertion, so it passes whatever the code returns. Assert the result, even when the point is "
        "that nothing is raised."
    ),
    "mock-client": (
        "a Mock without a spec in place of the cjapy client. It accepts calls to methods that cjapy does not have, "
        "and that hid real bugs. Use tests.cja_mock.make_cja_mock()."
    ),
    "os-patch": (
        "a fake for a low-level function of the os module that does not fall back to the real one. The module is "
        "shared, so pytest, its output capture and every other thread call the fake too. Let the fake handle only "
        "the path or descriptor of the test, and call the real function for everything else."
    ),
}

_CLOCKS = {"time", "monotonic", "perf_counter", "process_time"}
_CLOCKS |= {f"{name}_ns" for name in _CLOCKS}
_WAITS = {"join", "wait", "communicate", "result", "get", "run", "check_output", "acquire"}
_MOCKS = {"Mock", "MagicMock", "NonCallableMock", "NonCallableMagicMock"}
_SHARED_OS_FUNCTIONS = {"close", "dup", "fstat", "lseek", "open", "read", "stat", "write"}
_ASSERTING_CALLS = ("raises", "warns", "fail", "deprecated_call", "exit")


@dataclass(frozen=True)
class Finding:
    rule: str
    file: str
    scope: str
    line: int

    @property
    def key(self) -> tuple[str, str]:
        return self.rule, f"{self.file}::{self.scope}"

    def __str__(self) -> str:
        return f"{self.file}:{self.line} ({self.scope}): {RULES[self.rule]}"


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else "?"


def _number(node: ast.AST | None, names: dict[str, float]) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool):
        return float(node.value)
    return names.get(node.id) if isinstance(node, ast.Name) else None


class _Module:
    """One parsed file. Its nodes are kept in reading order, so that a walk of a part is a slice of a list."""

    def __init__(self, path: Path, root: Path) -> None:
        self.name = path.relative_to(root).as_posix()
        self.tree = ast.parse(path.read_text(encoding="utf-8"))
        self.parents: dict[ast.AST, ast.AST] = {}
        self.nodes: list[ast.AST] = []
        self.end: dict[ast.AST, tuple[int, int]] = {}
        self._index(self.tree)
        self.slow_file = "slow" in auto_test_markers_for_file(path.name)
        self.functions = [node for node in self.nodes if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
        self.calls = [node for node in self.nodes if isinstance(node, ast.Call)]
        clock_names = {
            alias.asname or alias.name
            for node in self.nodes
            if isinstance(node, ast.ImportFrom) and node.module == "time"
            for alias in node.names
            if alias.name in _CLOCKS
        }
        self.clock_calls: set[ast.AST] = set()
        for call in self.calls:
            owner, _, function = _dotted(call.func).rpartition(".")
            if (owner.lstrip("_") == "time" and function in _CLOCKS) or (not owner and function in clock_names):
                self.clock_calls.add(call)

    def _index(self, node: ast.AST) -> None:
        start = len(self.nodes)
        self.nodes.append(node)
        for child in ast.iter_child_nodes(node):
            # Python shares one object for all uses of, e.g., ast.Load, and those hold nothing of interest.
            if not isinstance(child, ast.expr_context | ast.operator | ast.cmpop | ast.boolop | ast.unaryop):
                self.parents[child] = node
                self._index(child)
        self.end[node] = (start, len(self.nodes))

    def walk(self, node: ast.AST) -> list[ast.AST]:
        start, end = self.end[node]
        return self.nodes[start:end]

    def ancestors(self, node: ast.AST) -> Iterator[ast.AST]:
        while node in self.parents:
            node = self.parents[node]
            yield node

    def scope(self, node: ast.AST) -> str:
        names = [
            parent.name
            for parent in (node, *self.ancestors(node))
            if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        ]
        return "::".join(reversed(names)) or "<module>"

    def finding(self, rule: str, node: ast.AST) -> Finding:
        return Finding(rule, self.name, self.scope(node), getattr(node, "lineno", 0))

    def is_slow(self, node: ast.AST) -> bool:
        decorated = (node, *self.ancestors(node))
        return self.slow_file or any(
            _dotted(decorator).endswith("mark.slow")
            for parent in decorated
            for decorator in getattr(parent, "decorator_list", ())
        )


def _sleeps(module: _Module) -> Iterator[Finding]:
    for call in module.calls:
        if _dotted(call.func) not in ("time.sleep", "sleep"):
            continue
        # Polling: a loop with a condition that is checked again after each short pause.
        if not any(isinstance(parent, ast.While) for parent in module.ancestors(call)):
            yield module.finding("sleep", call)


def _durations(module: _Module, function: ast.AST, helpers: frozenset[str]) -> set[str]:
    """Return the names in a function that hold a measured duration."""
    clocks: set[str] = set()
    durations: set[str] = set()

    def from_clock(node: ast.AST) -> bool:
        return any(n in module.clock_calls or (isinstance(n, ast.Name) and n.id in clocks) for n in module.walk(node))

    assignments: list[tuple[list[ast.expr], ast.expr]] = []
    for node in module.walk(function):
        if isinstance(node, ast.Assign):
            assignments.append((node.targets, node.value))
        elif isinstance(node, ast.AnnAssign) and node.value:
            assignments.append(([node.target], node.value))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append":
            assignments.append(([node.func.value], node.args[0]))
    for _ in range(3):  # a name can depend on one that is assigned further down, e.g., in a loop
        for targets, value in assignments:
            names = {n.id for target in targets for n in module.walk(target) if isinstance(n, ast.Name)}
            measured = any(
                (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub) and from_clock(n.left) and from_clock(n.right))
                or (isinstance(n, ast.Name) and n.id in durations)
                or (isinstance(n, ast.Call) and _dotted(n.func).rpartition(".")[2] in helpers)
                for n in module.walk(value)
            )
            if measured:
                durations |= names
            elif from_clock(value):
                clocks |= names
    return durations


def _returns_duration(module: _Module, function: ast.AST, helpers: frozenset[str]) -> bool:
    durations = _durations(module, function, helpers)
    returned = [n.value for n in module.walk(function) if isinstance(n, ast.Return) and n.value]
    return any(
        (isinstance(n, ast.Name) and n.id in durations)
        or (isinstance(n, ast.Call) and _dotted(n.func).rpartition(".")[2] in helpers)
        or (
            isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub) and not module.clock_calls.isdisjoint(module.walk(n))
        )
        for value in returned
        for n in module.walk(value)
    )


def _runs_alone(module: _Module, function: ast.AST) -> bool:
    """The test, or its class, is skipped in a worker of pytest-xdist."""
    owners = [node for node in (function, *module.ancestors(function)) if hasattr(node, "decorator_list")]
    return any("PYTEST_XDIST_WORKER" in ast.unparse(mark) for node in owners for mark in node.decorator_list)


def _signal_files(module: _Module) -> Iterator[Finding]:
    """Writes in a function that runs in another process, or in a function that it calls."""
    by_name = {function.name: function for function in module.functions}
    todo = [
        keyword.value.id
        for call in module.calls
        if _dotted(call.func).rpartition(".")[2] == "Process"
        for keyword in call.keywords
        if keyword.arg == "target" and isinstance(keyword.value, ast.Name)
    ]
    seen: set[str] = set()
    while todo:
        name = todo.pop()
        if name in seen or name not in by_name:
            continue
        seen.add(name)
        calls = [node for node in module.walk(by_name[name]) if isinstance(node, ast.Call)]
        names = [_dotted(call.func) for call in calls]
        todo += names
        if "os.replace" not in names:
            for call in calls:
                if isinstance(call.func, ast.Attribute) and call.func.attr in {"write_text", "write_bytes"}:
                    yield module.finding("signal-file", call)


def _clock_assertions(module: _Module) -> Iterator[Finding]:
    if not module.clock_calls:
        return
    helpers: frozenset[str] = frozenset()
    while new := {f.name for f in module.functions if _returns_duration(module, f, helpers)} - helpers:
        helpers |= new
    for function in module.functions:
        if not function.name.startswith("test") or (module.is_slow(function) and _runs_alone(module, function)):
            continue
        durations = _durations(module, function, helpers)
        for node in module.walk(function):
            if not isinstance(node, ast.Assert):
                continue
            compared = [n for n in module.walk(node.test) if isinstance(n, ast.Compare)]
            ordered = [c for c in compared if any(isinstance(op, ast.Lt | ast.LtE | ast.Gt | ast.GtE) for op in c.ops)]
            if any(
                (isinstance(n, ast.Name) and n.id in durations)
                or (isinstance(n, ast.Call) and _dotted(n.func).rpartition(".")[2] in helpers)
                or (
                    isinstance(n, ast.BinOp)
                    and isinstance(n.op, ast.Sub)
                    and not module.clock_calls.isdisjoint(module.walk(n))
                )
                for c in ordered
                for n in module.walk(c)
            ):
                yield module.finding("clock", node)


def _short_deadlines(module: _Module) -> Iterator[Finding]:
    constants = {
        target.id: number
        for node in module.tree.body
        if isinstance(node, ast.Assign) and (number := _number(node.value, {})) is not None
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for node in module.nodes:
        limit: float | None = None
        is_wait = isinstance(node, ast.Call) and _dotted(node.func).rpartition(".")[2] in _WAITS
        if not is_wait and not isinstance(node, ast.BinOp):
            continue
        names = dict(constants)
        for parent in module.ancestors(node):
            if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
                arguments = parent.args
                positional = [*arguments.posonlyargs, *arguments.args]
                pairs = [
                    *zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults, strict=True),
                    *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
                ]
                names |= {arg.arg: value for arg, default in pairs if (value := _number(default, {})) is not None}
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and node.left in module.clock_calls:
            limit = _number(node.right, names)
        elif isinstance(node, ast.Call):
            limit = next((_number(k.value, names) for k in node.keywords if k.arg == "timeout"), None)
        if limit is not None and 0 < limit < MINIMUM_WAIT_SECONDS:
            yield module.finding("deadline", node)


def _asserts(module: _Module, function: ast.AST, asserting: set[str]) -> bool:
    for node in module.walk(function):
        if isinstance(node, ast.Assert):
            return True
        if isinstance(node, ast.Raise) and node.exc and "AssertionError" in ast.unparse(node.exc):
            return True
        if isinstance(node, ast.Call):
            name = _dotted(node.func).rpartition(".")[2]
            if name in _ASSERTING_CALLS or name.lstrip("_").startswith("assert") or name in asserting:
                return True
    return False


def _asserting_helpers(modules: Iterable[_Module]) -> set[str]:
    """Return the names of the helpers that assert, also through another helper."""
    helpers = [(module, f) for module in modules for f in module.functions if not f.name.startswith("test")]
    asserting: set[str] = set()
    while new := {f.name for module, f in helpers if f.name not in asserting and _asserts(module, f, asserting)}:
        asserting |= new
    return asserting


def _hollow_tests(modules: list[_Module]) -> Iterator[Finding]:
    # A helper counts when it is in the file of the test or in a shared module, e.g., conftest.py.
    shared = _asserting_helpers(module for module in modules if not Path(module.name).name.startswith("test_"))
    for module in modules:
        asserting = shared | _asserting_helpers([module])
        for function in module.functions:
            is_nested = any(isinstance(p, ast.FunctionDef | ast.AsyncFunctionDef) for p in module.ancestors(function))
            if function.name.startswith("test") and not is_nested and not _asserts(module, function, asserting):
                yield module.finding("hollow", function)


def _os_patches(module: _Module) -> Iterator[Finding]:
    for call in module.calls:
        function = _dotted(call.func)
        if not function.endswith(("patch", "patch.object", "setattr")) or not call.args:
            continue
        first, *rest = call.args
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            target = first.value
        elif rest and isinstance(rest[0], ast.Constant):
            target = f"{_dotted(first)}.{rest.pop(0).value}"
        else:
            continue
        owner, _, name = target.rpartition(".")
        if name not in _SHARED_OS_FUNCTIONS or owner.rpartition(".")[2] != "os":
            continue
        fakes = rest + [keyword.value for keyword in call.keywords if keyword.arg in ("side_effect", "new", "wraps")]
        named = {n.id for fake in fakes for n in module.walk(fake) if isinstance(n, ast.Name)}
        bodies = [*fakes, *(f for f in module.functions if f.name in named)]
        used = {
            _dotted(n).lower() for body in bodies for n in module.walk(body) if isinstance(n, ast.Name | ast.Attribute)
        }
        if not any(word in name for name in used for word in ("real", "orig")):
            yield module.finding("os-patch", call)


def _is_client_name(name: str) -> bool:
    """Say whether a name holds a client: ``mock_cja``, ``x.CJA.return_value``, ``init_cja.return_value``."""
    parts = name.lower().split(".")
    is_result = parts[-1] == "return_value" and len(parts) > 1
    words = {word for word in parts[-2 if is_result else -1].split("_") if word}
    if is_result:
        return words == {"cja"} or ("cja" in words and bool(words & {"init", "initialize"}))
    return "cja" in words and not words & {"class", "cls", "config", "generator", "module", "extracted"}


def _unspecified_clients(module: _Module) -> Iterator[Finding]:
    for node in module.nodes:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if _dotted(call.func).rpartition(".")[2] not in _MOCKS or call.args:
            continue
        if any(keyword.arg in ("spec", "spec_set") for keyword in call.keywords):
            continue
        targets = [_dotted(target) for target in node.targets]
        if any(map(_is_client_name, targets)):
            yield module.finding("mock-client", node)


def check(root: Path) -> list[Finding]:
    """Apply every rule to the Python files below a tests folder."""
    modules = [_Module(path, root) for path in sorted(root.rglob("*.py"))]
    findings = list(_hollow_tests(modules))
    for module in modules:
        for rule in (_sleeps, _clock_assertions, _signal_files, _short_deadlines, _unspecified_clients, _os_patches):
            findings.extend(rule(module))
    return sorted(findings, key=lambda finding: (finding.rule, finding.file, finding.line))


def weak_assertions(root: Path) -> Iterator[str]:
    """Yield the file name once for each ``assert a or b``."""
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Assert) and isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.Or):
                yield path.relative_to(root).as_posix()


def stale(findings: Iterable[Finding], exceptions: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
    """Return the exceptions that match nothing any more."""
    return set(exceptions) - {finding.key for finding in findings}


# (rule, "file::scope") -> why the rule does not fit there.
_OVERLAP = (
    "The pause is inside a fake that is meant to be slow. It gives wrong code the time to go wrong. When the machine "
    "is busy, the test can miss a bug, but it never fails without one."
)
EXCEPTIONS: dict[tuple[str, str], str] = {
    (
        "sleep",
        "test_contract_signals.py::InterruptAtRequest::start::interrupt",
    ): "Each request must take longer than the main thread needs to queue the next one, so that the queue fills.",
    (
        "sleep",
        "test_contract_signals.py::LoseLock::start::hang",
    ): "The main thread must already wait for the requests, and it gives no sign of that. Too short only hides a bug.",
    (
        "sleep",
        "test_batch_processor.py::TestBatchStopOnErrorCollectsRunningViews::test_stop_on_error_collects_running_views::fake_worker",
    ): _OVERLAP,
    (
        "sleep",
        "test_inventory_summary_cjapy_payloads.py::test_inventory_summary_metrics_error_still_reported_and_dimensions_joined::fake_fetch",
    ): _OVERLAP,
    (
        "sleep",
        "test_main_impl_coverage.py::TestProcessSingleDataviewInventoryBuilding::test_parallel_inventory_serializes_shared_cja_calls::_probe_build",
    ): _OVERLAP,
    (
        "deadline",
        "test_main_impl_coverage.py::TestProcessSingleDataviewInventoryBuilding::test_parallel_inventory_serializes_shared_cja_calls::_probe_build",
    ): "Correct code never sets the event, so each run waits for the whole time.",
    (
        "sleep",
        "test_org_analyzer_coverage.py::test_keyboard_interrupt_cancels_queued_fetches::slow_fetch",
    ): _OVERLAP,
    (
        "sleep",
        "test_parallel_validation.py::TestParallelValidation::test_parallel_cache_isolation_between_metrics_and_dimensions::SlowIssueChecker::add_issue",
    ): _OVERLAP,
    (
        "sleep",
        "test_snapshot.py::TestCreateSnapshotPrefetch::test_create_snapshot_metrics_error_still_raises_metrics_stage::fake_fetch",
    ): _OVERLAP,
    (
        "deadline",
        "test_process_liveness_smoke.py::test_probe_reports_live_child_without_disturbing_it",
    ): "The test expects that the wait times out, because the child must still run.",
}

# File -> how many ``assert a or b`` it had when the rule was added. A limit may only fall.
WEAK_ASSERTIONS = {
    "test_agent_contract_docs.py": 5,
    "test_agent_playbooks.py": 1,
    "test_api_coverage.py": 1,
    "test_calculated_metrics_inventory.py": 66,
    "test_classify_component_payload.py": 1,
    "test_cli.py": 2,
    "test_cli_commands_config_coverage.py": 1,
    "test_cli_diff_contracts.py": 6,
    "test_cli_execution.py": 2,
    "test_cli_notion_repair.py": 1,
    "test_config_and_resolution.py": 2,
    "test_config_validation.py": 2,
    "test_contract_workflows.py": 1,
    "test_derived_fields_coverage.py": 20,
    "test_derived_fields_edge_cases.py": 4,
    "test_derived_inventory.py": 7,
    "test_diff_comparison.py": 3,
    "test_diff_snapshot_cjapy_payloads.py": 1,
    "test_discovery_extraction.py": 3,
    "test_e2e_integration.py": 3,
    "test_edge_cases.py": 1,
    "test_error_messages.py": 3,
    "test_excel_publication.py": 2,
    "test_explain_exit_code.py": 1,
    "test_generator_trending_coverage.py": 1,
    "test_interactive_discovery_coverage.py": 1,
    "test_inventory_summary_cjapy_payloads.py": 1,
    "test_logging_redaction.py": 1,
    "test_main_impl_cli_coverage.py": 3,
    "test_name_resolution.py": 1,
    "test_org_trending_adversarial.py": 1,
    "test_org_trending_contracts.py": 1,
    "test_org_writer_coverage.py": 2,
    "test_output_content_validation.py": 1,
    "test_output_formats.py": 3,
    "test_output_writer_coverage.py": 1,
    "test_parallel_api_fetcher.py": 2,
    "test_parallel_validation.py": 1,
    "test_process_single_dataview.py": 1,
    "test_profiles.py": 2,
    "test_quality_edge_cases.py": 1,
    "test_quality_policy_and_run_summary.py": 3,
    "test_retry.py": 1,
    "test_segments_coverage.py": 6,
    "test_segments_inventory.py": 4,
    "test_snapshot_commands.py": 1,
    "test_tool_manifests.py": 1,
    "test_trending_integration.py": 1,
    "test_utils.py": 1,
    "test_watch_prevalidation.py": 1,
}

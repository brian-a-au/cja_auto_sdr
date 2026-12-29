"""The rules for the tests themselves: tests/suite_rules.py (static) and tests/hermetic.py (at run time)."""

from __future__ import annotations

import builtins
import os
import re
import socket
import subprocess
import sys
import threading
import urllib.request
import warnings
from collections import Counter
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from cja_auto_sdr import generator
from cja_auto_sdr.core.colors import ConsoleColors
from tests import hermetic, injected_errors, product_state, suite_rules
from tests.cja_mock import make_cja_mock

TESTS = Path(__file__).resolve().parent


def test_the_suite_follows_the_rules():
    """One test for all rules, because reading the whole suite takes about two seconds."""
    findings = suite_rules.check(TESTS)
    problems = []
    for rule, text in suite_rules.RULES.items():
        places = [
            f"  {finding.file}:{finding.line} {finding.scope}"
            for finding in findings
            if finding.rule == rule and finding.key not in suite_rules.EXCEPTIONS
        ]
        if places:
            problems.append("\n".join([f"[{rule}] {text}", *places]))
    assert not problems, "\n\n".join(
        [
            *problems,
            "When a rule does not fit a place, add the place to EXCEPTIONS in tests/suite_rules.py with the reason.",
        ]
    )
    stale = suite_rules.stale(findings, suite_rules.EXCEPTIONS)
    assert not stale, f"Remove these from EXCEPTIONS in tests/suite_rules.py: {sorted(stale)}"


def test_the_number_of_weak_assertions_only_falls():
    """``assert a or b`` passes when one half is right by accident. New tests must not use it."""
    counts = Counter(suite_rules.weak_assertions(TESTS))
    allowed = suite_rules.WEAK_ASSERTIONS
    more = {name: (count, allowed.get(name, 0)) for name, count in counts.items() if count > allowed.get(name, 0)}
    assert not more, f"Assert the one exact value instead of `assert a or b`. File: (found, allowed) {more}"
    fewer = {name: counts[name] for name, limit in allowed.items() if counts[name] < limit}
    assert not fewer, f"Good. Now lower the limits of WEAK_ASSERTIONS in tests/suite_rules.py to {fewer}"


# ---------------------------------------------------------------------------
# Each static rule finds the mistake that it is for
# ---------------------------------------------------------------------------

BAD = {
    "sleep": """
        import time
        def test_x(worker):
            worker.start()
            time.sleep(0.2)
            assert worker.done
        """,
    "clock": """
        import time
        def _duration(run):
            start = time.perf_counter()
            run()
            return time.perf_counter() - start
        def _best(run):
            return min(_duration(run) for _ in range(3))
        def test_x(a, b):
            fast = []
            fast.append(_best(a))
            assert min(fast) < 0.2
        """,
    "deadline": """
        def test_x(process):
            process.wait(timeout=3)
            assert process.returncode == 0
        """,
    "signal-file": """
        import multiprocessing
        from pathlib import Path
        def _tell(path):
            Path(path).write_text("1", encoding="utf-8")
        def _worker(path):
            _tell(path)
        def test_x(tmp_path):
            process = multiprocessing.Process(target=_worker, args=(tmp_path / "ready",))
            process.start()
            process.join()
            assert process.exitcode == 0
        """,
    "hollow": """
        def _build():
            return 1
        def test_x():
            _build()
        """,
    "mock-client": """
        from unittest.mock import MagicMock
        def test_x(module):
            module.cjapy.CJA.return_value = MagicMock()
            assert module.run() == 0
        """,
    "os-patch": """
        import os
        def test_x(monkeypatch, run):
            monkeypatch.setattr(os, "fstat", lambda fd: None)
            assert run() is None
        """,
}


@pytest.mark.parametrize("rule", suite_rules.RULES)
def test_each_rule_finds_its_mistake(rule, tmp_path):
    from textwrap import dedent

    (tmp_path / "test_bad.py").write_text(dedent(BAD[rule]), encoding="utf-8")
    assert {finding.rule for finding in suite_rules.check(tmp_path)} == {rule}


# ---------------------------------------------------------------------------
# The guard at run time
# ---------------------------------------------------------------------------


def test_a_connection_to_another_host_is_refused():
    with hermetic.expect_violation() as found:
        with pytest.raises(hermetic.HermeticViolation):
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://example.invalid", timeout=1)
        with socket.socket() as client, pytest.raises(hermetic.HermeticViolation):
            client.connect(("192.0.2.1", 80))
    assert len(found) == 2


def test_a_connection_to_this_computer_is_allowed():
    with socket.create_server(("127.0.0.1", 0)) as server:
        with socket.create_connection(server.getsockname(), timeout=30) as client:
            assert client.getpeername() == server.getsockname()


@pytest.mark.parametrize("name", ["leftover.txt", "logs/run.log", "src/cja_auto_sdr/leftover.txt"])
def test_writing_in_the_repository_is_refused(name):
    target = hermetic.REPOSITORY / name
    with hermetic.expect_violation() as found, pytest.raises(hermetic.HermeticViolation):
        target.write_text("x", encoding="utf-8")
    assert len(found) == 1
    assert not os.path.exists(target)


def test_the_folders_of_a_test_are_private_and_empty(tmp_path):
    assert os.listdir(Path.home()) == []
    assert os.listdir() == []
    assert hermetic.protected_path(tmp_path / "file") is None
    assert hermetic.protected_path("file") is None


def test_a_change_that_a_test_leaves_behind_is_found_and_undone(tmp_path):
    before = hermetic.Snapshot.take()
    release = threading.Event()
    thread = threading.Thread(target=release.wait, name="left-running")
    os.environ["LEFT_BEHIND"] = "1"
    os.chdir(tmp_path)
    thread.start()
    try:
        leaks = "\n".join(before.leaks(patience=0.0))
    finally:
        release.set()
        thread.join()
    assert "LEFT_BEHIND" not in os.environ
    assert os.path.realpath(os.getcwd()) != os.path.realpath(tmp_path)
    assert "left-running" in leaks
    assert before.leaks() == []


def test_child_processes_have_no_way_to_the_network():
    code = "import os, urllib.request; print(sorted(urllib.request.getproxies().values()))"
    shown = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert "http://127.0.0.1:9" in shown


def test_our_own_warnings_are_errors():
    """The filters of pytest.ini name our modules. A typo in a filter would switch it off without a sign."""
    names = {"module": "cja_auto_sdr.api.client", "filename": "client.py", "lineno": 1}
    for category in (DeprecationWarning, FutureWarning, EncodingWarning, RuntimeWarning):
        with pytest.raises(category):
            warnings.warn_explicit("x", category, **names)


def test_the_mock_client_has_only_the_methods_of_cjapy():
    client = make_cja_mock()
    client.getMetrics.return_value = []
    assert client.getMetrics("dv") == []
    with pytest.raises(AttributeError):
        _ = client.dataviews


def test_a_leftover_fails_the_run_and_the_order_can_be_repeated(tmp_path):
    """Run pytest once more on a small suite, to see that the hooks of conftest.py really fail a run."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "conftest.py").write_text("from tests.conftest import *  # noqa: F403\n", encoding="utf-8")
    (suite / "test_small.py").write_text(
        "import os, signal, socket\nfrom unittest.mock import Mock\nfrom cja_auto_sdr import generator\n"
        "def test_leaves_a_variable():\n    os.environ['LEFT'] = '1'\n    assert True\n"
        "def test_leaves_a_handler():\n    signal.signal(signal.SIGTERM, lambda *_: None)\n    assert True\n"
        "def test_swallows_the_refusal():\n"
        "    try:\n        socket.create_connection(('192.0.2.1', 80))\n    except Exception:\n        pass\n"
        "    assert True\n"
        "def test_injects_an_error_in_vain():\n    Mock(side_effect=OSError('never raised'))\n    assert True\n"
        "def test_two_looks_at_the_clock():\n"
        "    assert (generator.datetime.now() - generator.datetime.now()).total_seconds() <= -1\n"
        + "".join(
            f"def test_cache_{number}():\n    assert generator._data_view_cache.get('key') is None\n"
            "    generator._data_view_cache.set('key', [{'id': 'dv_old'}])\n"
            for number in range(2)
        )
        + "".join(f"def test_{number}():\n    assert 'LEFT' not in os.environ\n" for number in range(8)),
        encoding="utf-8",
    )

    def run(*options: str) -> tuple[int, str]:
        command = [sys.executable, "-m", "pytest", str(suite), "-v", "-p", "no:cacheprovider", "--rootdir", str(suite)]
        environment = {**os.environ, "PYTHONPATH": str(hermetic.REPOSITORY)}
        done = subprocess.run(
            [*command, *options], env=environment, cwd=suite, capture_output=True, text=True, check=False
        )
        return done.returncode, done.stdout + done.stderr

    def order(output: str) -> list[str]:
        return [line.split()[0].rpartition("::")[2] for line in output.splitlines() if " PASSED " in line]

    code, output = run("--order-seed", "7")
    assert code == 1, output
    assert "15 passed" in output
    assert "3 errors" in output
    assert "a SIGINT or SIGTERM handler was replaced" in output
    assert "OSError('never raised')" in output
    assert "tried to look up the host '192.0.2.1'" in output
    in_file = re.findall(r"^def (test_\w+)", (suite / "test_small.py").read_text(encoding="utf-8"), re.MULTILINE)
    assert order(output) != in_file
    assert sorted(order(output)) == sorted(in_file)
    assert order(run("--order-seed", "7")[1]) == order(output)

    # The workers of pytest-xdist stop with an error when their orders differ.
    code, output = run("--order-seed", "random", "-n", "2")
    assert code == 1, output
    assert "15 passed" in output


# ---------------------------------------------------------------------------
# State, time and injected errors
# ---------------------------------------------------------------------------


def test_the_state_of_the_product_does_not_reach_the_next_test():
    """A cache at module level answered a test with the data of an earlier one."""
    before = product_state.take()
    assert all(before), "no module-level state was found, so product_state._find() is broken"
    generator._data_view_cache.set("left", [{"id": "dv_left"}])
    assert product_state.take() != before
    generator._data_view_cache._cache = {}  # A test can also replace the container.
    colors = ConsoleColors._enabled
    ConsoleColors._enabled = not colors  # A plain value of a class was once not put back.
    product_state.restore(before)
    assert product_state.take() == before
    assert ConsoleColors._enabled is colors
    assert generator._data_view_cache.get("left") is None
    generator._data_view_cache.set("left", [])
    assert product_state.take() != before, "the state of an earlier container is watched, and not the present one"
    assert not [value for value in product_state._state if value is vars(builtins)]


def test_two_runs_never_share_a_second():
    """A test that compares two outputs with a time in them must fail always, and not once in a while."""
    first, second = (generator.datetime.now() for _ in range(2))
    assert (second - first).total_seconds() >= 1
    assert isinstance(first, generator.datetime)
    assert type(first) is datetime


def test_an_injected_error_that_nothing_raises_is_found():
    injected_errors.begin()
    unused, used, forbidden = (Mock(side_effect=error) for error in (OSError("a"), ValueError("b"), AssertionError))
    with pytest.raises(ValueError, match="b"):
        used()
    problems = injected_errors.end()
    injected_errors.begin()
    assert not unused.called
    assert not forbidden.called
    assert len(problems) == 1
    assert "OSError('a')" in problems[0]

"""Signal tests for watch mode.

The in-process tests at the top drive `run_watch` and the signal handler directly
and run in the default unit slice. The subprocess tests further down exercise the
actual signal handler installation, loop sleep, signal delivery, and clean unwind
without real CJA credentials; those are marked @pytest.mark.slow and excluded from
the default unit slice.
"""

import os
import queue
import signal
import subprocess
import sys
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from cja_auto_sdr.cli.commands import watch as watch_mod
from cja_auto_sdr.output.watch_event import ErrorEvent


def _error_event(cycle: int, dv: str) -> ErrorEvent:
    return ErrorEvent(
        ts="2026-05-11T00:00:00Z",
        cycle=cycle,
        data_view_id=dv,
        stage="fetch",
        error_class="ConnectionError",
        error_message="boom",
    )


def _watch_args(dvs: list[str]) -> MagicMock:
    args = MagicMock()
    args.watch_data_views = dvs
    args.watch_interval = "1h"
    args.watch_threshold = 1
    args.quiet = True
    return args


def _loop_stop_calls(mock_emit: MagicMock) -> list:
    return [c for c in mock_emit.call_args_list if c.args and c.args[1] == "watch_loop_stop"]


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_stop_requested_mid_cycle_skips_remaining_data_views(MockRunner, mock_emit, capsys):
    def fake_cycle(*, should_stop=None, **_kwargs):
        # Mirrors WatchCycleRunner: check should_stop before each data view.
        # The signal arrives while the first data view is in flight.
        MockRunner.return_value.last_cycle_stopped_early = False
        for i, dv in enumerate(["dv_a", "dv_b", "dv_c"]):
            if should_stop is not None and should_stop():
                MockRunner.return_value.last_cycle_stopped_early = True
                return
            if i == 0:
                watch_mod._stop_requested.set()
            yield _error_event(1, dv)

    MockRunner.return_value.run_cycle.side_effect = fake_cycle

    rc = watch_mod.run_watch(_watch_args(["dv_a", "dv_b", "dv_c"]), cja=MagicMock())

    out_lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert rc == 0
    assert len(out_lines) == 1
    stops = _loop_stop_calls(mock_emit)
    assert len(stops) == 1
    assert stops[0].kwargs["cycles_completed"] == 0


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_forced_exit_logs_signal_reason_not_fatal(MockRunner, mock_emit):
    def fake_cycle(**_kwargs):
        handler = signal.getsignal(signal.SIGINT)
        handler(signal.SIGINT, None)
        handler(signal.SIGINT, None)  # second signal forces exit
        yield  # pragma: no cover

    MockRunner.return_value.run_cycle.side_effect = fake_cycle

    with pytest.raises(KeyboardInterrupt):
        watch_mod.run_watch(_watch_args(["dv_a"]), cja=MagicMock())

    stops = _loop_stop_calls(mock_emit)
    assert len(stops) == 1
    assert stops[0].kwargs["reason"] == "sigint"


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.DataViewComparator")
@patch("cja_auto_sdr.cli.commands.watch.SnapshotManager")
def test_quiet_cycle_stops_before_next_data_view(MockSnap, MockCmp, mock_emit, capsys):
    """A cycle that yields no events (below threshold) must still honor the stop flag."""
    from cja_auto_sdr.pipeline.watch import WatchCycleRunner

    dvs = ["dv_a", "dv_b", "dv_c"]
    snap_mgr = MockSnap.return_value

    def create_snapshot(*_a, **_kw):
        watch_mod._stop_requested.set()
        return MagicMock()

    snap_mgr.create_snapshot.side_effect = create_snapshot
    MockCmp.return_value.compare.return_value.summary.total_changes = 0

    real_runner = WatchCycleRunner(snapshot_manager=snap_mgr, comparator=MockCmp.return_value, threshold=1)
    real_runner._prior = {dv: MagicMock() for dv in dvs}  # baselines already taken

    with patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner", return_value=real_runner):
        rc = watch_mod.run_watch(_watch_args(dvs), cja=MagicMock())

    assert rc == 0
    assert snap_mgr.create_snapshot.call_count == 1
    assert capsys.readouterr().out == ""
    stops = _loop_stop_calls(mock_emit)
    assert len(stops) == 1
    assert stops[0].kwargs["cycles_completed"] == 0


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.DataViewComparator")
@patch("cja_auto_sdr.cli.commands.watch.SnapshotManager")
def test_signal_during_last_data_view_counts_cycle_complete(MockSnap, MockCmp, mock_emit, capsys):
    from cja_auto_sdr.pipeline.watch import WatchCycleRunner

    snap_mgr = MockSnap.return_value
    snap_mgr.create_snapshot.side_effect = lambda *_a, **_kw: (watch_mod._stop_requested.set(), MagicMock())[1]
    MockCmp.return_value.compare.return_value.summary.total_changes = 0
    real_runner = WatchCycleRunner(snapshot_manager=snap_mgr, comparator=MockCmp.return_value, threshold=1)
    real_runner._prior = {"dv_a": MagicMock()}

    with patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner", return_value=real_runner):
        rc = watch_mod.run_watch(_watch_args(["dv_a"]), cja=MagicMock())

    assert rc == 0
    assert _loop_stop_calls(mock_emit)[0].kwargs["cycles_completed"] == 1


def test_second_signal_raises_keyboard_interrupt():
    watch_mod._install_signal_handlers()
    try:
        handler = signal.getsignal(signal.SIGINT)
        handler(signal.SIGINT, None)
        assert watch_mod._stop_requested.is_set()
        with pytest.raises(KeyboardInterrupt):
            handler(signal.SIGINT, None)
    finally:
        watch_mod._restore_signal_handlers()


def test_signal_at_any_line_of_the_sleep_does_not_hang():
    """A signal can run the handler between any two lines, also inside library code that holds a lock."""
    watch_mod._install_signal_handlers()
    handler = signal.getsignal(signal.SIGTERM)
    watch_mod._restore_signal_handlers()

    def sleep_with_signal_at(line_number: int) -> None:
        remaining = line_number

        def trace(_frame, event, _arg):
            nonlocal remaining
            if event == "line":
                remaining -= 1
                if remaining == 0:
                    sys.settrace(None)
                    handler(signal.SIGTERM, None)
            return trace

        sys.settrace(trace)
        try:
            watch_mod._sleep_with_stop(3600)
        finally:
            sys.settrace(None)

    # A flag of its own: after a failure, the cleanup of the shared one would hang too.
    own_flag = patch.object(watch_mod, "_stop_requested", type(watch_mod._stop_requested)())
    with own_flag, patch("cja_auto_sdr.cli.commands.watch.time.sleep"):
        for line_number in range(1, 31):
            watch_mod._stop_requested.clear()
            sleeper = threading.Thread(target=sleep_with_signal_at, args=(line_number,), daemon=True)
            sleeper.start()
            sleeper.join(timeout=30)
            assert not sleeper.is_alive(), f"the loop hangs when the signal arrives at line {line_number}"
            assert watch_mod._stop_requested.is_set()


@patch("cja_auto_sdr.cli.commands.watch._sleep_with_stop")
@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_signal_during_sleep_stops_before_next_cycle(MockRunner, mock_emit, mock_sleep, capsys):
    MockRunner.return_value.run_cycle.side_effect = lambda **_kw: iter([_error_event(1, "dv_a")])
    mock_sleep.side_effect = lambda _s: watch_mod._stop_requested.set()

    rc = watch_mod.run_watch(_watch_args(["dv_a"]), cja=MagicMock())

    assert rc == 0
    assert MockRunner.return_value.run_cycle.call_count == 1
    stops = _loop_stop_calls(mock_emit)
    assert len(stops) == 1
    assert stops[0].kwargs["cycles_completed"] == 1


def _wait_for_watch_ready(proc: subprocess.Popen, deadline_s: float = 60.0) -> threading.Thread:
    """Block until the child prints its post-handler-install note on stderr. Return the thread that reads it.

    A reader thread feeds a queue so a hung child cannot block the test.
    """
    lines: queue.Queue = queue.Queue()

    def _reader() -> None:
        for raw in iter(proc.stderr.readline, b""):
            lines.put(raw)
        lines.put(None)

    reader = threading.Thread(target=_reader, daemon=True)
    reader.start()
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        try:
            raw = lines.get(timeout=deadline_s)
        except queue.Empty:
            continue
        if raw is None:
            break
        if b"watch holds snapshots" in raw:
            return reader
    proc.kill()
    pytest.fail("watch did not report readiness (handlers installed) within deadline")


def _run_signal_test(sig: signal.Signals) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "cja_auto_sdr", "--watch", "dv_does_not_exist", "--interval", "1h"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "CJA_AUTO_SDR_WATCH_TEST_MODE": "1"},
    )
    with proc:
        reader = _wait_for_watch_ready(proc)
        proc.send_signal(sig)
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            pytest.fail(f"watch loop did not respond to {sig.name}")
        reader.join(timeout=60)

    assert proc.returncode == 0


@pytest.mark.slow
def test_sigint_exits_zero():
    _run_signal_test(signal.SIGINT)


@pytest.mark.slow
def test_sigterm_exits_zero():
    _run_signal_test(signal.SIGTERM)

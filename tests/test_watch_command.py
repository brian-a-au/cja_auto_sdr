"""In-process tests for the watch command entry point.

Signal tests are in test_watch_signals.py (subprocess-based, @pytest.mark.slow).
"""

import json
import signal as _signal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests

from cja_auto_sdr.cli.commands.watch import (
    _LoggingEmitter,
    _stop_requested,
    run_watch,
)
from cja_auto_sdr.diff.models import DiffSummary
from cja_auto_sdr.output.watch_event import BaselineEvent, ChangeEvent, ErrorEvent


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
def test_logging_emitter_loop_start_emits_diagnostic(mock_emit):
    emitter = _LoggingEmitter(logger=MagicMock())
    emitter.loop_start(data_view_count=2, interval_seconds=3600, watch_threshold=1)

    assert mock_emit.call_count == 1
    args, kwargs = mock_emit.call_args
    assert args[1] == "watch_loop_start"
    assert args[2] == "watch"
    assert kwargs == {"data_view_count": 2, "interval_seconds": 3600, "watch_threshold": 1}


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
def test_logging_emitter_loop_stop_emits_diagnostic(mock_emit):
    emitter = _LoggingEmitter(logger=MagicMock())
    emitter.loop_stop(reason="sigint", cycles_completed=5)

    assert mock_emit.call_count == 1
    args, kwargs = mock_emit.call_args
    assert args[1] == "watch_loop_stop"
    assert args[2] == "watch"
    assert kwargs == {"reason": "sigint", "cycles_completed": 5}


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
def test_logging_emitter_cycle_complete_fires_per_event(mock_emit):
    emitter = _LoggingEmitter(logger=MagicMock())
    emitter.cycle_complete(cycle=2, data_view_id="dv_abc", total_changes=0)
    emitter.cycle_complete(cycle=2, data_view_id="dv_def", total_changes=3)

    assert mock_emit.call_count == 2
    args_first, kwargs_first = mock_emit.call_args_list[0]
    _, kwargs_second = mock_emit.call_args_list[1]
    assert args_first[1] == "watch_cycle_complete"
    assert kwargs_first == {"cycle": 2, "data_view_id": "dv_abc", "total_changes": 0}
    assert kwargs_second == {"cycle": 2, "data_view_id": "dv_def", "total_changes": 3}


@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_run_watch_skips_cycle_complete_for_error_events(MockRunner, mock_emit, capsys):
    """Regression: per spec, watch_cycle_complete must NOT fire for ErrorEvents."""
    runner = MockRunner.return_value
    runner.run_cycle.return_value = iter(
        [
            ErrorEvent(
                ts="2026-05-11T00:00:00Z",
                cycle=1,
                data_view_id="dv_bad",
                stage="fetch",
                error_class="ConnectionError",
                error_message="boom",
            ),
        ]
    )
    args = MagicMock()
    args.watch_data_views = ["dv_bad"]
    args.watch_interval = "1h"
    args.watch_threshold = 1

    _stop_requested.set()
    try:
        run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    # Filter for cycle_complete events only (loop_start/loop_stop also fire).
    cycle_complete_calls = [c for c in mock_emit.call_args_list if c.args and c.args[1] == "watch_cycle_complete"]
    assert cycle_complete_calls == [], "watch_cycle_complete must not fire for error events"


@patch("cja_auto_sdr.cli.commands.watch._sleep_with_stop")
@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_run_watch_no_phantom_cycle_when_signal_arrives_during_sleep(MockRunner, mock_emit, mock_sleep, capsys):
    """Regression: signal arriving during sleep must NOT trigger a second cycle.

    Simulates the production bug where SIGINT during _sleep_with_stop left the
    outer `while True:` loop free to run a phantom cycle. _sleep_with_stop is
    mocked to set _stop_requested mid-call.
    """
    runner = MockRunner.return_value
    # Return a fresh iterator each call (cycle 1 emits baseline; if a phantom
    # cycle 2 runs, this side_effect makes it observable).
    cycles = [
        iter(
            [
                BaselineEvent(
                    ts="2026-05-11T00:00:00Z",
                    cycle=1,
                    data_view_id="dv_abc",
                    snapshot_id="s1",
                    component_counts={},
                ),
            ]
        ),
        iter(
            [
                ChangeEvent(
                    ts="2026-05-11T01:00:00Z",
                    cycle=2,
                    data_view_id="dv_abc",
                    previous_snapshot_id="s1",
                    current_snapshot_id="s2",
                    total_changes=1,
                    changes_by_category={},
                ),
            ]
        ),
    ]
    runner.run_cycle.side_effect = lambda **_: cycles.pop(0)

    def fake_sleep(_secs):
        # Mid-sleep: signal handler fires and sets the stop flag.
        _stop_requested.set()

    mock_sleep.side_effect = fake_sleep

    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1

    try:
        exit_code = run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    assert exit_code == 0
    captured = capsys.readouterr()
    event_lines = [line for line in captured.out.split("\n") if line.strip()]
    assert len(event_lines) == 1, f"expected 1 NDJSON event, got {len(event_lines)}: {event_lines}"
    assert '"type":"baseline"' in event_lines[0]
    assert '"type":"change"' not in "\n".join(event_lines)

    # loop_stop should report cycles_completed=1, not 2.
    loop_stop_calls = [c for c in mock_emit.call_args_list if c.args and c.args[1] == "watch_loop_stop"]
    assert len(loop_stop_calls) == 1
    assert loop_stop_calls[0].kwargs["cycles_completed"] == 1


@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
@patch("cja_auto_sdr.cli.commands.watch.setup_logging")
def test_run_watch_initializes_logging_before_emitting_diagnostics(mock_setup_logging, MockRunner, capsys):
    """Codex review found: _main_impl's sys.exit(run_watch(args)) skips the SDR
    setup_logging() call, so without an explicit call inside run_watch the
    structured-log events were dropped. Verify setup_logging is called before
    the first diagnostic fires, with log_level/log_format threaded through."""
    mock_setup_logging.return_value = MagicMock()
    runner = MockRunner.return_value
    runner.run_cycle.return_value = iter(
        [
            BaselineEvent(
                ts="2026-05-11T00:00:00Z",
                cycle=1,
                data_view_id="dv_abc",
                snapshot_id="s1",
                component_counts={},
            ),
        ]
    )
    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1
    args.log_level = "DEBUG"
    args.log_format = "json"

    _stop_requested.set()
    try:
        run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    mock_setup_logging.assert_called_once()
    kwargs = mock_setup_logging.call_args.kwargs
    assert kwargs["log_level"] == "DEBUG"
    assert kwargs["log_format"] == "json"
    assert kwargs["batch_mode"] is True


@pytest.mark.parametrize("log_format", ["text", "json"])
@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_run_watch_stdout_is_only_ndjson_events(MockRunner, log_format, capsys, tmp_path, monkeypatch):
    """Log lines go to stderr so stdout stays a pure cja-watch-event/v1 stream."""
    monkeypatch.chdir(tmp_path)
    runner = MockRunner.return_value
    runner.run_cycle.return_value = iter(
        [
            BaselineEvent(
                ts="2026-05-11T00:00:00Z",
                cycle=1,
                data_view_id="dv_abc",
                snapshot_id="s1",
                component_counts={},
            ),
        ]
    )
    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1
    args.log_level = "INFO"
    args.log_format = log_format

    _stop_requested.set()
    try:
        run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    captured = capsys.readouterr()
    lines = [line for line in captured.out.splitlines() if line.strip()]
    assert lines, "expected the baseline event on stdout"
    for line in lines:
        assert json.loads(line)["schema"] == "cja-watch-event/v1", line
    assert "watch_loop_start" in captured.err


@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_run_watch_emits_baseline_then_exits_on_stop(MockRunner, capsys):
    runner = MockRunner.return_value
    runner.run_cycle.return_value = iter(
        [
            BaselineEvent(
                ts="2026-05-11T00:00:00Z",
                cycle=1,
                data_view_id="dv_abc",
                snapshot_id="s1",
                component_counts={},
            ),
        ]
    )
    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1

    _stop_requested.set()
    try:
        exit_code = run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    assert exit_code == 0
    captured = capsys.readouterr()
    assert '"type":"baseline"' in captured.out
    assert '"data_view_id":"dv_abc"' in captured.out


@patch("cja_auto_sdr.cli.commands.watch.parse_duration_seconds")
def test_run_watch_invalid_interval_uses_exit_error(mock_parse, capsys):
    """Issue 3: defensive --interval failure path now uses _exit_error
    (ConsoleColors.error wrapper + sys.exit(1)) instead of raw print/return."""
    mock_parse.return_value = None  # simulate invalid interval

    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "garbage"
    args.watch_threshold = 1

    with pytest.raises(SystemExit) as exc:
        run_watch(args, cja=MagicMock())

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "ERROR:" in captured.err
    assert "garbage" in captured.err


@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_run_watch_restores_signal_handlers_on_exit(MockRunner):
    """Issue 1: run_watch must restore the previous SIGINT/SIGTERM handlers
    so calling it from a test session doesn't leave the watch handler
    installed across subsequent SIGINT delivery."""
    sentinel_int = _signal.getsignal(_signal.SIGINT)
    sentinel_term = _signal.getsignal(_signal.SIGTERM)

    runner = MockRunner.return_value
    runner.run_cycle.return_value = iter([])
    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1

    _stop_requested.set()
    try:
        run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    assert _signal.getsignal(_signal.SIGINT) is sentinel_int
    assert _signal.getsignal(_signal.SIGTERM) is sentinel_term


@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_run_watch_emits_in_memory_note_on_stderr(MockRunner, capsys):
    """Issue 6: operators should be told once that watch holds snapshots in memory."""
    runner = MockRunner.return_value
    runner.run_cycle.return_value = iter([])
    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1
    args.quiet = False

    _stop_requested.set()
    try:
        run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    captured = capsys.readouterr()
    assert "snapshots in memory" in captured.err
    assert captured.err.count("snapshots in memory") == 1, "note should fire once, not per cycle"


@patch("cja_auto_sdr.cli.commands.watch.WatchCycleRunner")
def test_run_watch_suppresses_in_memory_note_in_quiet_mode(MockRunner, capsys):
    """Quiet mode suppresses the in-memory note."""
    runner = MockRunner.return_value
    runner.run_cycle.return_value = iter([])
    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1
    args.quiet = True

    _stop_requested.set()
    try:
        run_watch(args, cja=MagicMock())
    finally:
        _stop_requested.clear()

    captured = capsys.readouterr()
    assert "snapshots in memory" not in captured.err


# ---------------------------------------------------------------------------
# Internal helpers — installed signal handler, _sleep_with_stop, _NullCja,
# _resolve_cja_client. These are mocked away in the loop-level tests above, so
# the unit slice never exercised their bodies (the real behavior was only
# covered by the @slow subprocess tests in test_watch_signals.py).
# ---------------------------------------------------------------------------


def test_installed_signal_handler_records_reason_and_sets_stop_flag():
    """The handler installed by _install_signal_handlers maps the signal to a
    reason string and sets the module stop flag (both SIGINT and SIGTERM)."""
    from cja_auto_sdr.cli.commands import watch as watch_mod

    watch_mod._install_signal_handlers()

    sigint_handler = _signal.getsignal(_signal.SIGINT)
    sigint_handler(_signal.SIGINT, None)
    assert watch_mod._stop_requested.is_set()
    assert watch_mod._stop_reason_holder["reason"] == "sigint"

    watch_mod._stop_requested.clear()
    watch_mod._stop_reason_holder.clear()

    sigterm_handler = _signal.getsignal(_signal.SIGTERM)
    sigterm_handler(_signal.SIGTERM, None)
    assert watch_mod._stop_requested.is_set()
    assert watch_mod._stop_reason_holder["reason"] == "sigterm"
    # reset_watch_module_state (autouse) restores the previous handlers + state.


def test_sleep_with_stop_returns_when_deadline_already_passed():
    """A zero-second interval takes the remaining<=0 early-return path."""
    from cja_auto_sdr.cli.commands.watch import _sleep_with_stop

    _stop_requested.clear()
    with patch("cja_auto_sdr.cli.commands.watch.time.sleep") as sleep:
        _sleep_with_stop(0)
    sleep.assert_not_called()


def test_sleep_with_stop_wakes_soon_after_the_stop_flag_is_set():
    """The loop looks at the flag after each short pause, and does not sleep the full interval at once."""
    from cja_auto_sdr.cli.commands.watch import _STOP_POLL_SECONDS, _sleep_with_stop

    _stop_requested.clear()
    with patch("cja_auto_sdr.cli.commands.watch.time.sleep", side_effect=lambda _s: _stop_requested.set()) as sleep:
        _sleep_with_stop(3600)
    _stop_requested.clear()
    sleep.assert_called_once_with(_STOP_POLL_SECONDS)


def test_null_cja_getdataview_raises_connection_error():
    """The test-mode stub fails fast so snapshot fetch errors without real creds."""
    from cja_auto_sdr.cli.commands.watch import _NullCja

    with pytest.raises(ConnectionError, match="test mode"):
        _NullCja().getDataView("dv_x")


def test_resolve_cja_client_returns_null_cja_in_test_mode(monkeypatch):
    """With the test-mode env var set, _resolve_cja_client short-circuits to _NullCja."""
    from cja_auto_sdr.cli.commands import watch as watch_mod

    monkeypatch.setenv("CJA_AUTO_SDR_WATCH_TEST_MODE", "1")
    client = watch_mod._resolve_cja_client(MagicMock())
    assert isinstance(client, watch_mod._NullCja)


def test_resolve_cja_client_configures_and_returns_real_client(monkeypatch):
    """Without test mode, _resolve_cja_client configures credentials then returns
    generator.cjapy.CJA()."""
    from cja_auto_sdr.cli.commands import watch as watch_mod

    monkeypatch.delenv("CJA_AUTO_SDR_WATCH_TEST_MODE", raising=False)
    args = MagicMock()
    args.profile = "prod"
    args.config_file = "cfg.json"

    with (
        patch("cja_auto_sdr.api.client.configure_cjapy", return_value=(True, "env", {})) as mock_cfg,
        patch("cja_auto_sdr.generator.cjapy") as mock_cjapy,
    ):
        result = watch_mod._resolve_cja_client(args)

    mock_cfg.assert_called_once()
    assert mock_cfg.call_args.kwargs["profile"] == "prod"
    assert mock_cfg.call_args.kwargs["config_file"] == "cfg.json"
    assert result is mock_cjapy.CJA.return_value


def test_resolve_cja_client_raises_when_configuration_fails(monkeypatch):
    """A failed configure_cjapy surfaces as a RuntimeError."""
    from cja_auto_sdr.cli.commands import watch as watch_mod

    monkeypatch.delenv("CJA_AUTO_SDR_WATCH_TEST_MODE", raising=False)
    args = MagicMock()
    args.profile = None
    args.config_file = "config.json"

    with patch("cja_auto_sdr.api.client.configure_cjapy", return_value=(False, None, None)):
        with pytest.raises(RuntimeError, match="Failed to configure CJA credentials"):
            watch_mod._resolve_cja_client(args)


@patch("cja_auto_sdr.cli.commands.watch._resolve_cja_client", side_effect=RuntimeError("cred boom"))
def test_run_watch_returns_1_when_credential_resolution_fails(mock_resolve, capsys):
    """When cja is None and credential resolution raises RuntimeError, run_watch
    prints the error to stderr and returns exit code 1."""
    args = MagicMock()
    args.watch_data_views = ["dv_abc"]
    args.watch_interval = "1h"
    args.watch_threshold = 1

    exit_code = run_watch(args, cja=None)

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "ERROR: cred boom" in captured.err
    mock_resolve.assert_called_once()


@pytest.mark.parametrize(
    "error",
    [
        requests.exceptions.ConnectionError("sign-in host unreachable"),
        ValueError("invalid_client"),
        KeyError("access_token"),
    ],
)
def test_run_watch_prints_one_error_line_when_the_client_cannot_be_built(error, monkeypatch, capsys):
    """A failed sign-in in cjapy.CJA() gives one ERROR line and exit 1, not a traceback."""
    monkeypatch.delenv("CJA_AUTO_SDR_WATCH_TEST_MODE", raising=False)
    args = SimpleNamespace(
        watch_data_views=["dv_abc"], watch_interval="1h", watch_threshold=1, profile=None, config_file="config.json"
    )

    with (
        patch("cja_auto_sdr.api.client.configure_cjapy", return_value=(True, "env", {})),
        patch("cja_auto_sdr.generator.cjapy") as mock_cjapy,
    ):
        mock_cjapy.CJA.side_effect = error
        assert run_watch(args) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    error_lines = [line for line in captured.err.splitlines() if line.startswith("ERROR:")]
    text = "the expected key 'access_token' is missing" if isinstance(error, KeyError) else str(error)
    assert error_lines == [f"ERROR: Failed to connect to CJA API: {text}"]
    assert "Traceback" not in captured.err


@patch("cja_auto_sdr.cli.commands.watch._resolve_cja_client", side_effect=KeyboardInterrupt)
def test_run_watch_does_not_swallow_an_interrupt_during_sign_in(_mock_resolve):
    args = SimpleNamespace(watch_data_views=["dv_abc"], watch_interval="1h", watch_threshold=1)
    with pytest.raises(KeyboardInterrupt):
        run_watch(args)


@patch("cja_auto_sdr.cli.commands.watch._sleep_with_stop")
@patch("cja_auto_sdr.cli.commands.watch.emit_diagnostic")
@patch("cja_auto_sdr.cli.commands.watch.DataViewComparator")
@patch("cja_auto_sdr.cli.commands.watch.SnapshotManager")
def test_run_watch_reports_real_aggregate_once(MockSnapshots, MockComparator, mock_emit, mock_sleep, capsys):
    """The real runner passes mixed totals unchanged to NDJSON and cycle diagnostics."""
    snapshot = MagicMock()
    snapshot.data_view_id = "dv_abc"
    snapshot.metrics = []
    snapshot.dimensions = []
    snapshot.calculated_metrics_inventory = []
    snapshot.segments_inventory = []
    MockSnapshots.return_value.create_snapshot.return_value = snapshot
    MockComparator.return_value.compare.return_value.summary = DiffSummary(
        metrics_added=1,
        dimensions_removed=1,
        calc_metrics_modified=2,
        segments_added=1,
    )

    def stop_after_second_cycle(_seconds):
        if mock_sleep.call_count == 2:
            _stop_requested.set()

    mock_sleep.side_effect = stop_after_second_cycle
    args = SimpleNamespace(
        watch_data_views=["dv_abc"],
        watch_interval="1h",
        watch_threshold=5,
        quiet=True,
    )
    try:
        assert run_watch(args, cja=MagicMock()) == 0
    finally:
        _stop_requested.clear()
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert [event["type"] for event in events] == ["baseline", "change"]
    assert events[1]["total_changes"] == 5
    cycle_totals = [
        call.kwargs["total_changes"] for call in mock_emit.call_args_list if call.args[1] == "watch_cycle_complete"
    ]
    assert cycle_totals == [0, 5]
    assert MockComparator.call_args.kwargs["include_calc_metrics"] is True
    assert MockComparator.call_args.kwargs["include_segments"] is True

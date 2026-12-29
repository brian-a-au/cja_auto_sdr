# ruff: noqa: T201
"""Watch mode command entry point.

Owns: signal handler installation, the outer loop (cycle pacing via time.monotonic),
the stdout NDJSON writer, and the three structured-log events
(`watch_loop_start`, `watch_cycle_complete`, `watch_loop_stop`).
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import time
from types import FrameType
from typing import TYPE_CHECKING, Any, NoReturn, cast

from cja_auto_sdr.core.error_output import report_error
from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.core.logging import emit_diagnostic, setup_logging
from cja_auto_sdr.diff.comparator import DataViewComparator
from cja_auto_sdr.diff.snapshot import SnapshotManager, parse_duration_seconds
from cja_auto_sdr.output.watch_event import ErrorEvent, serialize_event
from cja_auto_sdr.pipeline.watch import WatchCycleRunner

if TYPE_CHECKING:
    import argparse

    import cjapy

    from cja_auto_sdr.core.logging import AnyLogger

_logger = logging.getLogger(__name__)
# Longest pause between two checks of the stop flag, in seconds.
_STOP_POLL_SECONDS = 0.2


class _StopFlag:
    """A flag that a signal handler can set at any moment.

    ``threading.Event`` is not safe here: ``set()`` takes the lock that ``wait()`` holds for a
    moment, so a signal in that moment stopped the process forever.
    """

    def __init__(self) -> None:
        self._is_set = False

    def is_set(self) -> bool:
        return self._is_set

    def set(self) -> None:
        self._is_set = True

    def clear(self) -> None:
        self._is_set = False


# Module-level mutable state below (`_stop_requested`, `_stop_reason_holder`,
# `_previous_handlers`) is reset between tests by an autouse fixture in
# `tests/conftest.py::reset_watch_module_state` — keep names in sync if renaming.
_stop_requested = _StopFlag()
# Module-scope holder for the signal reason. Mutated by the signal handler closure
# inside `_install_signal_handlers`; read by `run_watch` after the loop exits.
_stop_reason_holder: dict[str, str] = {}


# Module-scope cache of previous signal handlers, populated by
# _install_signal_handlers and consumed by _restore_signal_handlers.
_previous_handlers: dict[int, Any] = {}


def _install_signal_handlers() -> None:
    """Install SIGINT/SIGTERM handlers and remember the previous values."""
    # Defensive: clear stale state from a prior invocation whose restore
    # didn't run (e.g. a test crashed between install and the finally block).
    # Without this, the second install would capture the watch handler as
    # "previous" and a subsequent restore would re-install it — silent test
    # pollution that's hard to debug.
    _previous_handlers.clear()

    def _handler(signum: int, _frame: FrameType | None) -> None:
        # First signal asks for a graceful stop after the current data view; a second
        # one means the operator wants out now, so escape the in-flight API call.
        if _stop_requested.is_set():
            raise KeyboardInterrupt
        _stop_reason_holder["reason"] = "sigint" if signum == signal.SIGINT else "sigterm"
        _stop_requested.set()

    _previous_handlers[signal.SIGINT] = signal.signal(signal.SIGINT, _handler)
    _previous_handlers[signal.SIGTERM] = signal.signal(signal.SIGTERM, _handler)


def _restore_signal_handlers() -> None:
    """Restore the handlers that were in place before _install_signal_handlers."""
    for signum, previous in _previous_handlers.items():
        if previous is not None:
            signal.signal(signum, previous)
    _previous_handlers.clear()


class _LoggingEmitter:
    """Bridges loop lifecycle events to the structured-log diagnostic channel."""

    def __init__(self, *, logger: AnyLogger) -> None:
        self._logger = logger

    def loop_start(self, *, data_view_count: int, interval_seconds: int, watch_threshold: int) -> None:
        emit_diagnostic(
            self._logger,
            "watch_loop_start",
            "watch",
            data_view_count=data_view_count,
            interval_seconds=interval_seconds,
            watch_threshold=watch_threshold,
        )

    def cycle_complete(self, *, cycle: int, data_view_id: str, total_changes: int) -> None:
        emit_diagnostic(
            self._logger,
            "watch_cycle_complete",
            "watch",
            cycle=cycle,
            data_view_id=data_view_id,
            total_changes=total_changes,
        )

    def loop_stop(self, *, reason: str, cycles_completed: int) -> None:
        emit_diagnostic(
            self._logger,
            "watch_loop_stop",
            "watch",
            reason=reason,
            cycles_completed=cycles_completed,
        )


def _sleep_with_stop(seconds: int) -> None:
    """Sleep up to *seconds*, but return soon after _stop_requested is set."""
    deadline = time.monotonic() + seconds
    while not _stop_requested.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(remaining, _STOP_POLL_SECONDS))


class _NullCja:
    """Test-mode stub that causes snapshot fetch to fail fast without real creds."""

    def getDataView(self, _dv_id: str) -> NoReturn:
        raise ConnectionError("test mode: no real CJA client")


def _resolve_cja_client(args: argparse.Namespace) -> cjapy.CJA:
    """Resolve a configured cja client for the watch loop.

    Mirrors the two-step pattern used by cli/commands/list.py:150-163:
    `configure_cjapy(profile=..., config_file=...)` then `cjapy.CJA()`.
    Test-mode bail-out via env var lets tests/test_watch_signals.py exercise the
    loop without real credentials.
    """
    if os.environ.get("CJA_AUTO_SDR_WATCH_TEST_MODE") == "1":
        # The loop calls only getDataView before this stand-in raises.
        return cast("cjapy.CJA", _NullCja())
    from cja_auto_sdr import generator  # import generator to use its already-bound cjapy
    from cja_auto_sdr.api.client import configure_cjapy

    success, _source, _meta = configure_cjapy(
        profile=getattr(args, "profile", None),
        config_file=getattr(args, "config_file", "config.json"),
        logger=_logger,
    )
    if not success:
        raise RuntimeError("Failed to configure CJA credentials for watch mode")
    return generator.cjapy.CJA()


def run_watch(args: argparse.Namespace, *, cja: cjapy.CJA | None = None) -> int:
    """Run the watch loop. Returns the process exit code (always 0 on clean exit)."""
    # Imported lazily to avoid a circular import with generator → cli.commands.watch.
    from cja_auto_sdr.generator import RECOVERABLE_COMMAND_HANDLER_EXCEPTIONS, _exit_error

    interval_seconds = parse_duration_seconds(args.watch_interval)
    if interval_seconds is None:
        _exit_error(f"Invalid --interval value: {args.watch_interval}")

    # Initialize logging so the three structured-log events (watch_loop_start,
    # watch_cycle_complete, watch_loop_stop) actually reach handlers. _main_impl's
    # `sys.exit(run_watch(args))` bypasses the SDR-path setup_logging() call, so
    # without this the diagnostics get dropped at INFO level — particularly
    # breaking --log-format json for watch mode. Console logs go to stderr so
    # stdout stays a pure NDJSON event stream.
    global _logger  # noqa: PLW0603 — module-scope logger refresh after setup_logging
    _logger = setup_logging(
        data_view_id=None,
        batch_mode=True,
        log_level=getattr(args, "log_level", None),
        log_format=getattr(args, "log_format", "text"),
        stream=sys.stderr,
    )

    if cja is None:
        try:
            cja = _resolve_cja_client(args)
        except RuntimeError as exc:
            report_error(str(exc), error_type="configuration_error")
            return 1
        except RECOVERABLE_COMMAND_HANDLER_EXCEPTIONS as exc:
            # cjapy signs in while it builds the client, so bad credentials or an
            # unreachable host end up here.
            report_error(f"Failed to connect to CJA API: {error_text(exc)}", error_type="connectivity_error", cause=exc)
            return 1

    snapshot_manager = SnapshotManager(logger=_logger)
    # `include_calc_metrics=True, include_segments=True` ensures the diff result populates
    # calc_metrics_* and segments_* counters for the aggregate total and category details.
    comparator = DataViewComparator(
        logger=_logger,
        include_calc_metrics=True,
        include_segments=True,
    )
    runner = WatchCycleRunner(
        snapshot_manager=snapshot_manager,
        comparator=comparator,
        threshold=args.watch_threshold,
    )
    emitter = _LoggingEmitter(logger=_logger)

    _install_signal_handlers()
    emitter.loop_start(
        data_view_count=len(args.watch_data_views),
        interval_seconds=interval_seconds,
        watch_threshold=args.watch_threshold,
    )
    if not getattr(args, "quiet", False):
        from cja_auto_sdr.core.colors import ConsoleColors

        print(
            ConsoleColors.info(
                "note: watch holds snapshots in memory; baselines reset on restart. "
                "For persistent snapshots, run `cja_auto_sdr <dv_id> --snapshot file.json` first."
            ),
            file=sys.stderr,
        )

    cycle = 0
    cycles_completed = 0
    stop_reason = "fatal"  # overwritten if signal handler runs
    try:
        while True:
            cycle += 1
            events = runner.run_cycle(
                cja=cja,
                data_view_ids=args.watch_data_views,
                cycle=cycle,
                should_stop=_stop_requested.is_set,
            )
            try:
                for event in events:
                    sys.stdout.write(serialize_event(event))
                    sys.stdout.flush()
                    # cycle_complete fires per emitted NDJSON event but NOT for error events
                    # (the error event itself is the signal).
                    if not isinstance(event, ErrorEvent):
                        emitter.cycle_complete(
                            cycle=cycle,
                            data_view_id=event.data_view_id,
                            total_changes=getattr(event, "total_changes", 0),
                        )
                # The runner checks should_stop before each data view, so a signal ends the
                # cycle after the current data view even when no events are being emitted.
            finally:
                # Close the generator so the cycle's cleanup runs when we stop early
                # (plain iterators used as test doubles have no close()).
                close = getattr(events, "close", None)
                if close is not None:
                    close()
            if getattr(runner, "last_cycle_stopped_early", False) is True:
                # Partial cycle: leave cycles_completed at the last full cycle.
                break
            cycles_completed = cycle
            if _stop_requested.is_set():
                break
            _sleep_with_stop(interval_seconds)
            # Catch signals that arrived DURING sleep so we don't run a phantom cycle
            # before observing the stop flag.
            if _stop_requested.is_set():
                break
        stop_reason = _stop_reason_holder.get("reason", "fatal")
    finally:
        # A forced exit (second signal) raises before stop_reason is computed, so fall
        # back to the recorded signal reason rather than reporting "fatal".
        emitter.loop_stop(reason=_stop_reason_holder.get("reason", stop_reason), cycles_completed=cycles_completed)
        _stop_reason_holder.clear()
        _restore_signal_handlers()

    return 0

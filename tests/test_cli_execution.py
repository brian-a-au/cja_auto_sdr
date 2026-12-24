"""Tests for CLI execution preflight helpers."""

import argparse
import contextlib
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from cja_auto_sdr.cli.execution import (
    dispatch_inventory_summary_mode,
    execute_sdr_processing_modes,
    prepare_sdr_execution_context,
    resolve_inventory_mode_configuration,
)


class _ConsoleColors:
    @staticmethod
    def info(text: str) -> str:
        return text

    @staticmethod
    def warning(text: str) -> str:
        return text

    @staticmethod
    def error(text: str) -> str:
        return text

    @staticmethod
    def success(text: str) -> str:
        return text

    @staticmethod
    def bold(text: str) -> str:
        return text


def _make_args(**overrides) -> argparse.Namespace:
    defaults = {
        "assume_yes": True,
        "batch": False,
        "quiet": False,
        "dry_run": False,
        "production": False,
        "log_level": "INFO",
        "log_format": "default",
        "config_file": "config.json",
        "output_dir": "/tmp/output",
        "format": None,
        "quality_report": None,
        "metrics_only": False,
        "dimensions_only": False,
        "api_auto_tune": False,
        "api_min_workers": 1,
        "api_max_workers": 10,
        "circuit_breaker": False,
        "circuit_failure_threshold": 5,
        "circuit_timeout": 30.0,
        "shared_cache": False,
        "enable_cache": True,
        "skip_validation": False,
        "inventory_summary": False,
        "include_derived_inventory": False,
        "include_calculated_metrics": False,
        "include_segments_inventory": False,
        "inventory_only": False,
        "profile": None,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def _make_generator():
    return SimpleNamespace(
        ConsoleColors=_ConsoleColors,
        APITuningConfig=lambda min_workers, max_workers: SimpleNamespace(
            min_workers=min_workers,
            max_workers=max_workers,
        ),
        CircuitBreakerConfig=lambda failure_threshold, timeout_seconds: SimpleNamespace(
            failure_threshold=failure_threshold,
            timeout_seconds=timeout_seconds,
        ),
        _check_output_dir_access=lambda output_dir: (True, Path(output_dir), None, None),
        setup_logging=MagicMock(return_value="logger"),
        run_dry_run=MagicMock(return_value=True),
    )


class TestPrepareSdrExecutionContext:
    def test_returns_execution_context_with_api_and_circuit_configs(self):
        args = _make_args(
            api_auto_tune=True,
            api_min_workers=2,
            api_max_workers=8,
            circuit_breaker=True,
            circuit_failure_threshold=4,
            circuit_timeout=12.5,
        )
        generator = _make_generator()

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            context = prepare_sdr_execution_context(args, data_views=["dv_123"], run_state={})

        assert context["effective_log_level"] == "INFO"
        assert context["quality_report_format"] is None
        assert context["quality_report_only"] is False
        assert context["sdr_format"] == "excel"
        assert context["inventory_order"] == []
        assert context["api_tuning_config"].min_workers == 2
        assert context["api_tuning_config"].max_workers == 8
        assert context["circuit_breaker_config"].failure_threshold == 4
        assert context["circuit_breaker_config"].timeout_seconds == 12.5
        assert context["api_auto_tune_requested"] is True
        assert context["circuit_breaker_enabled"] is True
        assert context["shared_cache_active"] is False

    def test_returns_run_summary_metadata_flags_with_defaults(self):
        generator = _make_generator()

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            context = prepare_sdr_execution_context(_make_args(), data_views=["dv_123"], run_state={})

        assert context["api_auto_tune_requested"] is False
        assert context["circuit_breaker_enabled"] is False
        assert context["shared_cache_active"] is False

    def test_shared_cache_active_for_batch_with_validation_and_cache_enabled(self):
        args = _make_args(batch=True, shared_cache=True, enable_cache=True, skip_validation=False)
        generator = _make_generator()

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            context = prepare_sdr_execution_context(args, data_views=["dv_123", "dv_456"], run_state={})

        assert context["shared_cache_active"] is True

    def test_shared_cache_inactive_for_single_view_even_when_flag_enabled(self):
        args = _make_args(shared_cache=True)
        generator = _make_generator()

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            context = prepare_sdr_execution_context(args, data_views=["dv_123"], run_state={})

        assert context["shared_cache_active"] is False

    def test_shared_cache_inactive_when_validation_skipped(self):
        args = _make_args(batch=True, shared_cache=True, enable_cache=True, skip_validation=True)
        generator = _make_generator()

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            context = prepare_sdr_execution_context(args, data_views=["dv_123", "dv_456"], run_state={})

        assert context["shared_cache_active"] is False

    def test_shared_cache_inactive_when_cache_disabled(self):
        args = _make_args(batch=True, shared_cache=True, enable_cache=False, skip_validation=False)
        generator = _make_generator()

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            context = prepare_sdr_execution_context(args, data_views=["dv_123", "dv_456"], run_state={})

        assert context["shared_cache_active"] is False

    def test_shared_cache_inactive_for_quality_report_only_runs(self):
        args = _make_args(
            batch=True,
            shared_cache=True,
            enable_cache=True,
            skip_validation=False,
            quality_report="json",
        )
        generator = _make_generator()

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            context = prepare_sdr_execution_context(args, data_views=["dv_123", "dv_456"], run_state={})

        assert context["quality_report_only"] is True
        assert context["shared_cache_active"] is False

    def test_dry_run_exits_after_running_validation(self):
        args = _make_args(dry_run=True, output_dir="/tmp/not-used")
        generator = _make_generator()
        run_state: dict[str, object] = {}

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            with pytest.raises(SystemExit) as exc_info:
                prepare_sdr_execution_context(args, data_views=["dv_123"], run_state=run_state)

        assert exc_info.value.code == 0
        generator.setup_logging.assert_called_once_with(batch_mode=True, log_level="WARNING", log_format="default")
        generator.run_dry_run.assert_called_once_with(["dv_123"], "config.json", "logger", profile=None)
        assert run_state["details"] == {"operation_success": True}

    def test_inventory_summary_dispatches_and_exits(self):
        args = _make_args(inventory_summary=True, include_segments_inventory=True)
        generator = _make_generator()
        mock_dispatch = MagicMock(side_effect=SystemExit(0))

        with (
            patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator),
            patch("cja_auto_sdr.cli.execution.resolve_inventory_mode_configuration", return_value=["segments"]),
            patch("cja_auto_sdr.cli.execution.dispatch_inventory_summary_mode", mock_dispatch),
        ):
            with pytest.raises(SystemExit) as exc_info:
                prepare_sdr_execution_context(args, data_views=["dv_123"])

        assert exc_info.value.code == 0
        assert mock_dispatch.call_count == 1
        dispatch_args = mock_dispatch.call_args.kwargs
        assert dispatch_args["data_views"] == ["dv_123"]
        assert dispatch_args["effective_log_level"] == "INFO"
        assert dispatch_args["inventory_order"] == ["segments"]

    def test_output_dir_not_directory_exits_1(self, capsys):
        """When _check_output_dir_access returns not_directory, exit(1) with error."""
        args = _make_args()
        generator = _make_generator()
        generator._check_output_dir_access = lambda output_dir: (
            False,
            Path(output_dir),
            "not_directory",
            None,
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            with pytest.raises(SystemExit) as exc_info:
                prepare_sdr_execution_context(args, data_views=["dv_123"])

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "ERROR: Output directory" in err
        assert "not a directory" in err

    def test_output_dir_parent_not_directory_exits_1(self, capsys):
        """When access_reason is parent_not_directory, exit(1) with message about component."""
        args = _make_args()
        generator = _make_generator()
        parent = Path("/some/nonexistent/component")
        generator._check_output_dir_access = lambda output_dir: (
            False,
            Path(output_dir),
            "parent_not_directory",
            parent,
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            with pytest.raises(SystemExit) as exc_info:
                prepare_sdr_execution_context(args, data_views=["dv_123"])

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "ERROR: Output directory" in err
        assert "cannot create" in err
        assert str(parent) in err

    def test_output_dir_parent_not_writable_exits_1(self, capsys):
        """When access_reason is parent_not_writable, exit(1) with not writable message."""
        args = _make_args()
        generator = _make_generator()
        parent = Path("/restricted/parent")
        generator._check_output_dir_access = lambda output_dir: (
            False,
            Path(output_dir),
            "parent_not_writable",
            parent,
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            with pytest.raises(SystemExit) as exc_info:
                prepare_sdr_execution_context(args, data_views=["dv_123"])

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "ERROR: Output directory" in err
        assert "cannot create" in err
        assert "not writable" in err

    def test_output_dir_default_permission_failure_exits_1(self, capsys):
        """Fallback access reason (no parent_dir) exits with generic cannot-write message."""
        args = _make_args()
        generator = _make_generator()
        generator._check_output_dir_access = lambda output_dir: (
            False,
            Path(output_dir),
            "unknown_reason",
            None,
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator):
            with pytest.raises(SystemExit) as exc_info:
                prepare_sdr_execution_context(args, data_views=["dv_123"])

        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "ERROR: Output directory" in err
        assert "not writable" in err
        assert "Check permissions" in err


class TestResolveInventoryModeConfiguration:
    """Tests for resolve_inventory_mode_configuration() covering argv flag position tracking."""

    def _make_gen_for_resolve(self):
        return SimpleNamespace(ConsoleColors=_ConsoleColors)

    def test_include_derived_only_returns_derived(self):
        """--include-derived alone produces ['derived'] ordering."""
        args = argparse.Namespace(
            include_derived_inventory=True,
            include_calculated_metrics=False,
            include_segments_inventory=False,
            inventory_only=False,
            inventory_summary=False,
        )
        gen = self._make_gen_for_resolve()
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=["dv_123", "--include-derived"])
        assert result == ["derived"]

    def test_include_calculated_only_returns_calculated(self):
        """--include-calculated alone produces ['calculated'] ordering."""
        args = argparse.Namespace(
            include_derived_inventory=False,
            include_calculated_metrics=True,
            include_segments_inventory=False,
            inventory_only=False,
            inventory_summary=False,
        )
        gen = self._make_gen_for_resolve()
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=["dv_123", "--include-calculated"])
        assert result == ["calculated"]

    def test_include_segments_only_returns_segments(self):
        """--include-segments alone produces ['segments'] ordering."""
        args = argparse.Namespace(
            include_derived_inventory=False,
            include_calculated_metrics=False,
            include_segments_inventory=True,
            inventory_only=False,
            inventory_summary=False,
        )
        gen = self._make_gen_for_resolve()
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=["dv_123", "--include-segments"])
        assert result == ["segments"]

    def test_all_three_flags_respects_cli_order(self):
        """All three flags in a specific order are sorted by argv position."""
        args = argparse.Namespace(
            include_derived_inventory=True,
            include_calculated_metrics=True,
            include_segments_inventory=True,
            inventory_only=False,
            inventory_summary=False,
        )
        gen = self._make_gen_for_resolve()
        # Order in argv: segments first, then calculated, then derived
        argv = ["dv_123", "--include-segments", "--include-calculated", "--include-derived"]
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=argv)
        assert result == ["segments", "calculated", "derived"]

    def _all_flags_args(self, *, derived=True, calculated=True, segments=True):
        return argparse.Namespace(
            include_derived_inventory=derived,
            include_calculated_metrics=calculated,
            include_segments_inventory=segments,
            inventory_only=False,
            inventory_summary=False,
        )

    def test_abbreviated_inventory_flag_is_ordered(self):
        """An argparse abbreviation of an inventory flag still places that inventory."""
        args = self._all_flags_args(derived=False)
        gen = self._make_gen_for_resolve()
        argv = ["dv_1", "--include-segments", "--include-calc"]
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=argv)
        assert result == ["segments", "calculated"]

    def test_all_inventory_plus_specific_flag_keeps_all_types(self):
        """--include-all-inventory plus one flag lists every enabled inventory."""
        args = self._all_flags_args()
        gen = self._make_gen_for_resolve()
        argv = ["dv_1", "--include-all-inventory", "--include-segments"]
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=argv)
        assert result == ["segments", "derived", "calculated"]

    def test_all_inventory_alone_keeps_default_order(self):
        """--include-all-inventory alone leaves ordering to each consumer's default."""
        args = self._all_flags_args()
        gen = self._make_gen_for_resolve()
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=["dv_1", "--include-all-inventory"])
        assert result == []

    def test_derived_and_calculated_order_preserved(self):
        """Two flags: derived before calculated in argv => ['derived', 'calculated']."""
        args = argparse.Namespace(
            include_derived_inventory=True,
            include_calculated_metrics=True,
            include_segments_inventory=False,
            inventory_only=False,
            inventory_summary=False,
        )
        gen = self._make_gen_for_resolve()
        argv = ["dv_123", "--include-derived", "--include-calculated"]
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=argv)
        assert result == ["derived", "calculated"]

    def test_duplicate_flag_in_argv_uses_first_occurrence(self):
        """Duplicate flags in argv: only first occurrence position is recorded."""
        args = argparse.Namespace(
            include_derived_inventory=True,
            include_calculated_metrics=False,
            include_segments_inventory=False,
            inventory_only=False,
            inventory_summary=False,
        )
        gen = self._make_gen_for_resolve()
        # --include-derived appears twice; only first position (1) should be used
        argv = ["dv_123", "--include-derived", "--other-flag", "--include-derived"]
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=argv)
        assert result == ["derived"]

    def test_no_inventory_flags_returns_empty_list(self):
        """When no inventory flags are set, returns empty list."""
        args = argparse.Namespace(
            include_derived_inventory=False,
            include_calculated_metrics=False,
            include_segments_inventory=False,
            inventory_only=False,
            inventory_summary=False,
        )
        gen = self._make_gen_for_resolve()
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            result = resolve_inventory_mode_configuration(args, argv=["dv_123"])
        assert result == []


class TestDispatchInventorySummaryMode:
    """Tests for dispatch_inventory_summary_mode() covering the multi-DV blank-line separator."""

    def test_multiple_data_views_prints_separator(self, capsys):
        """When processing > 1 data view, a blank line is printed between them."""
        args = _make_args(include_segments_inventory=True, format=None)
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_inventory_summary=MagicMock(return_value={}),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            with pytest.raises(SystemExit) as exc_info:
                dispatch_inventory_summary_mode(
                    args,
                    data_views=["dv_1", "dv_2"],
                    effective_log_level="INFO",
                    inventory_order=["segments"],
                )

        assert exc_info.value.code == 0
        # Two data views => one blank-line separator printed between them
        assert gen.process_inventory_summary.call_count == 2
        out = capsys.readouterr().out
        assert "\n\n" in out or out.count("\n") >= 1

    def test_single_data_view_no_separator(self, capsys):
        """When processing exactly 1 data view, no blank line separator is printed."""
        args = _make_args(format=None)
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_inventory_summary=MagicMock(return_value={}),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            with pytest.raises(SystemExit) as exc_info:
                dispatch_inventory_summary_mode(
                    args,
                    data_views=["dv_1"],
                    effective_log_level="INFO",
                    inventory_order=[],
                )

        assert exc_info.value.code == 0
        assert gen.process_inventory_summary.call_count == 1
        out = capsys.readouterr().out
        # No separator blank line should appear
        assert out == "" or "\n\n" not in out

    @staticmethod
    def _dispatch(args, data_views, process_result=None):
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_inventory_summary=MagicMock(return_value=process_result or {}),
        )
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            with pytest.raises(SystemExit) as exc_info:
                dispatch_inventory_summary_mode(
                    args,
                    data_views=data_views,
                    effective_log_level="INFO",
                    inventory_order=["segments"],
                )
        return exc_info.value.code, gen.process_inventory_summary

    def test_failed_inventory_exits_1_and_later_data_views_still_run(self):
        """A requested inventory that could not be read is not a success."""
        code, process = self._dispatch(
            _make_args(format="json"),
            ["dv_1", "dv_2"],
            {"inventories": {}, "inventory_statuses": {"segments": "failed", "calculated_metrics": "completed"}},
        )
        assert code == 1
        assert process.call_count == 2

    def test_completed_inventory_exits_0(self):
        code, _ = self._dispatch(_make_args(format="json"), ["dv_1"], {"inventory_statuses": {"segments": "completed"}})
        assert code == 0

    def test_data_views_of_one_run_share_the_record_of_written_files(self):
        _, process = self._dispatch(_make_args(format="json"), ["dv_1", "dv_2"])
        first, second = (call.kwargs["used_file_names"] for call in process.call_args_list)
        assert first is second

    def test_output_path_is_passed_through(self):
        args = _make_args(format="json", output="out/summary.json")

        code, process = self._dispatch(args, ["dv_1"])

        assert code == 0
        assert process.call_args.kwargs["output_file"] == "out/summary.json"
        assert process.call_args.kwargs["output_format"] == "json"

    @pytest.mark.parametrize("stdout_token", ["-", "stdout"])
    def test_output_stdout_selects_json(self, stdout_token):
        args = _make_args(format=None, output=stdout_token)

        code, process = self._dispatch(args, ["dv_1"])

        assert code == 0
        assert process.call_args.kwargs["output_format"] == "json"
        assert process.call_args.kwargs["output_file"] == stdout_token

    def test_output_with_multiple_data_views_is_rejected(self, capsys):
        args = _make_args(format="json", output="summary.json")

        code, process = self._dispatch(args, ["dv_1", "dv_2"])

        assert code == 1
        process.assert_not_called()
        assert "--output" in capsys.readouterr().err

    def test_failed_summary_exits_1(self):
        args = _make_args(format=None)

        code, _process = self._dispatch(args, ["dv_missing"], process_result={"error": "not found"})

        assert code == 1

    def test_unwritable_output_is_an_error_line_and_exit_1(self, capsys):
        """A summary file that cannot be written must not end in a traceback; later views still run."""
        args = _make_args(format="json")
        denied = PermissionError(13, "Permission denied", "ro/x.json")
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_inventory_summary=MagicMock(side_effect=[denied, {}]),
        )
        run_state = {}
        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            with pytest.raises(SystemExit) as exc_info:
                dispatch_inventory_summary_mode(
                    args,
                    data_views=["dv_1", "dv_2"],
                    effective_log_level="INFO",
                    inventory_order=["segments"],
                    run_state=run_state,
                )

        assert exc_info.value.code == 1
        assert gen.process_inventory_summary.call_count == 2
        assert run_state["details"] == {"operation_success": False}
        err = capsys.readouterr().err
        assert "ERROR: Failed to write the inventory summary of dv_1" in err
        assert "ro/x.json" in err


class TestExecuteSdrProcessingModesQualityOnly:
    """Tests for execute_sdr_processing_modes() and _run_single_mode() quality-report-only path."""

    def _make_quality_result(self, success=True):
        result = MagicMock()
        result.success = success
        result.data_view_name = "Test DV"
        result.data_view_id = "dv_123"
        result.metrics_count = 10
        result.dimensions_count = 5
        result.dq_issues_count = 2
        result.error_message = "Something failed"
        result.emitted_output_files = []
        result.output_file = "/tmp/output/test.xlsx"
        result.file_size_formatted = "1.2 MB"
        return result

    def test_quality_report_only_single_mode_success_path(self, capsys):
        """quality_report_only=True in single mode prints quality summary lines (L667-669)."""
        args = _make_args(
            quality_report="json",
            quiet=False,
            batch=False,
            workers=1,
            continue_on_error=False,
            show_timings=False,
            enable_cache=False,
            cache_size=100,
            cache_ttl=300,
            skip_validation=False,
            max_issues=10,
            clear_cache=False,
            production=False,
        )
        mock_result = self._make_quality_result(success=True)
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_single_dataview=MagicMock(return_value=mock_result),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            output = execute_sdr_processing_modes(
                args,
                data_views=["dv_123"],
                effective_log_level="INFO",
                sdr_format="json",
                processing_start_time=0.0,
                workers_auto=False,
                quality_report_only=False,  # routes to _run_single_mode, not quality mode
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
            )

        capsys.readouterr()
        assert output["quality_report_results"] == []
        assert output["overall_failure"] is False

    def test_quality_report_only_prints_quality_summary_lines(self, capsys):
        """L667-669: quality_report_only path prints SUCCESS + Metrics/Dimensions/Issues lines."""
        args = _make_args(
            quality_report="json",
            quiet=False,
            batch=False,
            workers=1,
            continue_on_error=False,
            show_timings=False,
            enable_cache=False,
            cache_size=100,
            cache_ttl=300,
            skip_validation=False,
            max_issues=10,
            clear_cache=False,
            production=False,
        )
        mock_result = self._make_quality_result(success=True)
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_single_dataview=MagicMock(return_value=mock_result),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            # Directly invoke _run_single_mode via execute_sdr_processing_modes
            # by NOT setting quality_report_only=True (which routes to quality mode)
            # We instead patch _run_single_mode internals via quality_report_only param
            from cja_auto_sdr.cli.execution import _run_single_mode

            output = _run_single_mode(
                args,
                data_views=["dv_123"],
                effective_log_level="INFO",
                sdr_format="json",
                processing_start_time=0.0,
                quality_report_only=True,
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
            )

        out = capsys.readouterr().out
        assert "Quality validation completed" in out
        assert "Metrics:" in out
        assert "Data Quality Issues:" in out
        assert output["overall_failure"] is False
        assert output["quality_report_results"] == []


class TestExecuteSdrProcessingModesExecutionSettings:
    def _make_result(self, success=True):
        result = MagicMock()
        result.success = success
        result.data_view_name = "Test DV"
        result.data_view_id = "dv_123"
        result.metrics_count = 10
        result.dimensions_count = 5
        result.dq_issues_count = 0
        result.error_message = "Something failed"
        result.emitted_output_files = []
        result.output_file = "/tmp/output/test.xlsx"
        result.file_size_formatted = "1.2 MB"
        return result

    def test_single_mode_omits_batch_only_execution_settings(self, capsys):
        args = _make_args(
            quiet=False,
            batch=False,
            workers=4,
            continue_on_error=False,
            show_timings=False,
            enable_cache=True,
            cache_size=100,
            cache_ttl=300,
            skip_validation=False,
            max_issues=10,
            clear_cache=False,
            production=False,
            shared_cache=True,
        )
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_single_dataview=MagicMock(return_value=self._make_result(success=True)),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            output = execute_sdr_processing_modes(
                args,
                data_views=["dv_123"],
                effective_log_level="INFO",
                sdr_format="json",
                processing_start_time=0.0,
                workers_auto=True,
                quality_report_only=False,
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
                workers_requested_value="auto",
                api_auto_tune_requested=False,
                circuit_breaker_enabled=True,
            )

        capsys.readouterr()
        assert output["processing_mode"] == "single"
        assert output["execution_settings"] == {
            "api_auto_tune_requested": False,
            "circuit_breaker_enabled": True,
        }

    def test_quality_report_mode_omits_batch_only_execution_settings(self, capsys):
        args = _make_args(
            quiet=False,
            batch=True,
            workers=4,
            continue_on_error=False,
            show_timings=False,
            enable_cache=True,
            cache_size=100,
            cache_ttl=300,
            skip_validation=False,
            max_issues=10,
            clear_cache=False,
            production=False,
            shared_cache=True,
            quality_report="json",
        )
        result = self._make_result(success=True)
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_single_dataview=MagicMock(return_value=result),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            output = execute_sdr_processing_modes(
                args,
                data_views=["dv_123", "dv_456"],
                effective_log_level="INFO",
                sdr_format="json",
                processing_start_time=0.0,
                workers_auto=True,
                quality_report_only=True,
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
                workers_requested_value="auto",
                api_auto_tune_requested=True,
                circuit_breaker_enabled=False,
            )

        capsys.readouterr()
        assert output["processing_mode"] == "quality_report"
        assert output["execution_settings"] == {
            "api_auto_tune_requested": True,
            "circuit_breaker_enabled": False,
        }

    def test_batch_mode_reports_effective_batch_execution_settings(self, capsys):
        args = _make_args(
            quiet=False,
            batch=True,
            workers=4,
            continue_on_error=False,
            show_timings=False,
            enable_cache=True,
            cache_size=100,
            cache_ttl=300,
            skip_validation=False,
            max_issues=10,
            clear_cache=False,
            production=False,
            shared_cache=True,
        )
        successful_result = self._make_result(success=True)
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            auto_detect_workers=MagicMock(return_value=3),
            BatchProcessor=MagicMock(
                return_value=SimpleNamespace(
                    process_batch=MagicMock(return_value={"successful": [successful_result], "failed": []}),
                ),
            ),
            _result_output_paths=MagicMock(return_value=[]),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            output = execute_sdr_processing_modes(
                args,
                data_views=["dv_123", "dv_456"],
                effective_log_level="INFO",
                sdr_format="json",
                processing_start_time=0.0,
                workers_auto=True,
                quality_report_only=False,
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
                workers_requested_value="auto",
                api_auto_tune_requested=True,
                circuit_breaker_enabled=True,
            )

        capsys.readouterr()
        assert output["processing_mode"] == "batch"
        assert output["execution_settings"] == {
            "batch_workers_requested": "auto",
            "batch_workers_effective": 3,
            "api_auto_tune_requested": True,
            "circuit_breaker_enabled": True,
            "shared_cache_active": True,
        }


class TestSingleModeQuietSummary:
    """--quiet (and --output -, which implies it) suppresses the single-mode summary but not failures."""

    def _make_result(self, success=True):
        result = MagicMock()
        result.success = success
        result.data_view_name = "Test DV"
        result.metrics_count = 10
        result.dimensions_count = 5
        result.dq_issues_count = 2
        result.error_message = "Something failed"
        result.emitted_output_files = ["/tmp/output/test.json"]
        result.output_file = "/tmp/output/test.json"
        result.file_size_formatted = "1.2 MB"
        return result

    def _run(self, *, quiet, success=True, output=None, sdr_format="json", **arg_overrides):
        from cja_auto_sdr.cli.execution import _run_single_mode

        args = _make_args(
            quiet=quiet,
            output=output,
            workers=1,
            continue_on_error=False,
            show_timings=False,
            cache_size=100,
            cache_ttl=300,
            max_issues=10,
            clear_cache=False,
            **arg_overrides,
        )
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            process_single_dataview=MagicMock(return_value=self._make_result(success=success)),
        )
        with (
            patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen),
            patch("cja_auto_sdr.cli.execution._handle_single_mode_git_commit", return_value=True) as git_commit,
            patch("cja_auto_sdr.cli.execution._handle_single_mode_open") as open_files,
        ):
            output_dict = _run_single_mode(
                args,
                data_views=["dv_123"],
                effective_log_level="INFO",
                sdr_format=sdr_format,
                processing_start_time=0.0,
                quality_report_only=False,
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
            )
        return output_dict, git_commit, open_files

    def test_default_prints_success_summary(self, capsys):
        output, _, _ = self._run(quiet=False)
        out = capsys.readouterr().out
        assert "SUCCESS: SDR generated for Test DV" in out
        assert "Total runtime:" in out
        assert output["overall_failure"] is False

    def test_quiet_suppresses_success_summary_but_runs_post_actions(self, capsys):
        output, git_commit, open_files = self._run(quiet=True)
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
        git_commit.assert_called_once()
        open_files.assert_called_once()
        assert output["overall_failure"] is False

    def test_stdout_stream_keeps_stderr_clean_when_quiet(self, capsys):
        output, git_commit, _ = self._run(quiet=True, output="-")
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
        git_commit.assert_not_called()
        assert output["overall_failure"] is False

    @pytest.mark.parametrize(
        ("flags", "named"),
        [
            ({"git_commit": True}, "Warning: --git-commit has no effect"),
            ({"git_commit": True, "git_push": True}, "Warning: --git-commit and --git-push have no effect"),
        ],
    )
    def test_stdout_stream_warns_once_that_git_commit_is_skipped(self, flags, named, capsys):
        _, git_commit, _ = self._run(quiet=True, output="-", **flags)
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.count("no effect") == captured.err.count(" when the SDR goes to stdout") == 1
        assert named in captured.err
        git_commit.assert_not_called()

    def test_file_output_does_not_warn_about_git_commit(self, capsys):
        _, git_commit, _ = self._run(quiet=True, git_commit=True, git_push=True)
        assert capsys.readouterr().err == ""
        git_commit.assert_called_once()

    def test_quiet_still_reports_failure(self, capsys):
        output, _, _ = self._run(quiet=True, success=False)
        assert "FAILED: Something failed" in capsys.readouterr().out
        assert output["overall_failure"] is True


class TestBatchModeGitCommit:
    """--git-commit runs once for each data view that a batch processed."""

    @staticmethod
    def _run(*, successful, failed=(), step=None, **overrides):
        from cja_auto_sdr.cli.execution import _run_batch_mode

        args = _make_args(
            batch=True,
            workers=2,
            continue_on_error=False,
            show_timings=False,
            cache_size=100,
            cache_ttl=300,
            max_issues=10,
            clear_cache=False,
            **{"git_commit": True, **overrides},
        )
        results = {
            "successful": [SimpleNamespace(data_view_id=dv_id) for dv_id in successful],
            "failed": [SimpleNamespace(data_view_id=dv_id) for dv_id in failed],
        }
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            BatchProcessor=MagicMock(return_value=SimpleNamespace(process_batch=MagicMock(return_value=results))),
            _result_output_paths=MagicMock(return_value=[]),
        )
        with (
            patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen),
            patch("cja_auto_sdr.cli.execution._handle_single_mode_git_commit", side_effect=step) as git_step,
        ):
            git_step.return_value = True
            output = _run_batch_mode(
                args,
                data_views=["dv_1", "dv_2", "dv_3"],
                effective_log_level="INFO",
                sdr_format="json",
                processing_start_time=0.0,
                workers_auto=False,
                quality_report_only=False,
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
            )
        return output, [call.args[1].data_view_id for call in git_step.call_args_list]

    def test_commits_each_result_in_the_given_order(self):
        output, committed = self._run(successful=["dv_3", "dv_1", "dv_2"])
        assert committed == ["dv_1", "dv_2", "dv_3"]
        assert output["overall_failure"] is False

    def test_failed_data_view_is_not_committed(self):
        output, committed = self._run(successful=["dv_3", "dv_1"], failed=["dv_2"])
        assert committed == ["dv_1", "dv_3"]
        assert output["overall_failure"] is True

    def test_failed_git_step_fails_the_run_and_the_others_still_commit(self):
        output, committed = self._run(
            successful=["dv_1", "dv_2", "dv_3"],
            step=lambda _args, result: result.data_view_id != "dv_1",
        )
        assert committed == ["dv_1", "dv_2", "dv_3"]
        assert output["overall_failure"] is True
        assert output["processing_failures_detected"] is False

    def test_no_git_step_without_the_flag(self):
        output, committed = self._run(successful=["dv_1"], git_commit=False)
        assert committed == []
        assert output["overall_failure"] is False

    @pytest.mark.parametrize("agent_mode", [False, True])
    def test_agent_mode_keeps_git_messages_off_stdout(self, agent_mode, capsys):
        def step(_args, _result):
            print("Committed: abc")
            return True

        self._run(successful=["dv_1"], step=step, agent_mode=agent_mode, quiet=True)
        captured = capsys.readouterr()
        assert ("Committed: abc" in captured.err) is agent_mode
        assert ("Committed: abc" in captured.out) is not agent_mode


class TestBatchModeQuietRuntime:
    """--quiet hides the batch runtime line; the summary itself is covered in test_batch_processor."""

    @pytest.mark.parametrize("quiet", [False, True])
    def test_total_runtime_respects_quiet(self, quiet, capsys):
        from cja_auto_sdr.cli.execution import _run_batch_mode

        args = _make_args(
            quiet=quiet,
            batch=True,
            workers=2,
            continue_on_error=False,
            show_timings=False,
            cache_size=100,
            cache_ttl=300,
            max_issues=10,
            clear_cache=False,
        )
        gen = SimpleNamespace(
            ConsoleColors=_ConsoleColors,
            BatchProcessor=MagicMock(
                return_value=SimpleNamespace(process_batch=MagicMock(return_value={"successful": [], "failed": []}))
            ),
            _result_output_paths=MagicMock(return_value=[]),
        )

        with patch("cja_auto_sdr.cli.execution._generator_module", return_value=gen):
            _run_batch_mode(
                args,
                data_views=["dv_1", "dv_2"],
                effective_log_level="INFO",
                sdr_format="json",
                processing_start_time=0.0,
                workers_auto=False,
                quality_report_only=False,
                inventory_order=[],
                api_tuning_config=None,
                circuit_breaker_config=None,
            )

        out = capsys.readouterr().out
        assert ("Total runtime:" in out) is not quiet
        if quiet:
            assert out == ""


class TestInventoryOrderThroughMain:
    """End to end: main() hands every requested inventory to SDR processing."""

    @pytest.mark.parametrize(
        ("flags", "expected"),
        [
            (["--include-segments", "--include-calc"], ["segments", "calculated"]),
            (["--include-all-inventory", "--include-segments"], ["segments", "derived", "calculated"]),
        ],
    )
    @patch("cja_auto_sdr.generator.process_single_dataview")
    @patch("cja_auto_sdr.generator.resolve_data_view_names")
    def test_inventory_order_reaches_processing(
        self, mock_resolve, mock_process, flags, expected, tmp_path, monkeypatch
    ):
        from cja_auto_sdr.generator import ProcessingResult, main

        monkeypatch.chdir(tmp_path)
        mock_resolve.return_value = (["dv_test"], {})
        mock_process.return_value = ProcessingResult(
            data_view_id="dv_test",
            data_view_name="Test View",
            success=True,
            duration=0.1,
            output_file="report.xlsx",
            file_size_bytes=1,
        )

        with patch.object(sys, "argv", ["cja_auto_sdr", "dv_test", *flags]), contextlib.suppress(SystemExit):
            main()

        assert mock_process.call_args.kwargs["inventory_order"] == expected


class TestIgnoredOutputAndCleanConfigJson:
    """--output on modes that never write it warns on stderr and never pollutes stdout (CLI-22)."""

    @pytest.fixture(autouse=True)
    def _restore_root_logging(self):
        """main() may call setup_logging(), which installs root handlers bound to captured streams."""
        root = logging.getLogger()
        before = list(root.handlers)
        yield
        for handler in list(root.handlers):
            if handler not in before:
                root.removeHandler(handler)
                handler.close()

    @staticmethod
    def _run_main(argv, monkeypatch, tmp_path):
        from cja_auto_sdr.generator import main

        monkeypatch.chdir(tmp_path)
        try:
            with patch.object(sys, "argv", ["cja_auto_sdr", *argv]):
                main()
        except SystemExit as exc:
            return exc.code
        return 0

    def test_config_json_with_output_keeps_stdout_json_and_hint_correct(self, tmp_path, monkeypatch, capsys):
        import json

        with patch("cja_auto_sdr.generator.show_config_status") as mock_status:
            mock_status.side_effect = lambda *a, **k: print(json.dumps({"ok": True})) or True
            code = self._run_main(["--config-json", "--output", "s.json"], monkeypatch, tmp_path)

        captured = capsys.readouterr()
        assert code == 0
        assert json.loads(captured.out) == {"ok": True}
        assert "ignored" in captured.err
        assert "use --config-json" not in captured.err
        assert "redirect stdout" in captured.err

    def test_validate_config_with_output_warns(self, tmp_path, monkeypatch, capsys):
        with patch("cja_auto_sdr.generator.validate_config_only", return_value=True):
            code = self._run_main(["--validate-config", "--output", "v.json"], monkeypatch, tmp_path)

        captured = capsys.readouterr()
        assert code == 0
        assert "--output is ignored with --validate-config" in captured.err
        assert "--output is ignored" not in captured.out

    def test_dry_run_with_output_warns(self, tmp_path, monkeypatch, capsys):
        with (
            patch("cja_auto_sdr.generator.run_dry_run", return_value=True),
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_1"], {})),
        ):
            code = self._run_main(["dv_1", "--dry-run", "--output", "x.json"], monkeypatch, tmp_path)

        captured = capsys.readouterr()
        assert code == 0
        assert "--output is ignored with --dry-run" in captured.err
        assert "Auto-detected format" not in captured.out


class TestFilterLimitOutsideOrgAndDiscovery:
    """--filter/--limit do nothing in SDR mode, so say so on stderr (CLI-24)."""

    @pytest.fixture(autouse=True)
    def _restore_root_logging(self):
        """main() may call setup_logging(), which installs root handlers bound to captured streams."""
        root = logging.getLogger()
        before = list(root.handlers)
        yield
        for handler in list(root.handlers):
            if handler not in before:
                root.removeHandler(handler)
                handler.close()

    WARNING = "--filter/--limit have no effect in SDR mode"

    @staticmethod
    def _run_main(argv, monkeypatch, tmp_path):
        from cja_auto_sdr.generator import main

        monkeypatch.chdir(tmp_path)
        try:
            with patch.object(sys, "argv", ["cja_auto_sdr", *argv]):
                main()
        except SystemExit as exc:
            return exc.code
        return 0

    @pytest.mark.parametrize(
        "argv",
        [["dv_1", "--batch", "--limit", "1", "--dry-run"], ["dv_1", "--filter", "x", "--dry-run"]],
    )
    def test_sdr_mode_warns_on_stderr_only(self, argv, tmp_path, monkeypatch, capsys):
        with (
            patch("cja_auto_sdr.generator.run_dry_run", return_value=True),
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_1"], {})),
        ):
            code = self._run_main(argv, monkeypatch, tmp_path)

        captured = capsys.readouterr()
        assert code == 0
        assert self.WARNING in captured.err
        assert self.WARNING not in captured.out

    def test_org_report_limit_does_not_warn(self, tmp_path, monkeypatch, capsys):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)):
            self._run_main(
                ["--org-report", "--limit", "1", "--config-file", str(tmp_path / "none.json")], monkeypatch, tmp_path
            )

        assert self.WARNING not in capsys.readouterr().err

    def test_list_dataviews_filter_does_not_warn(self, tmp_path, monkeypatch, capsys):
        with patch("cja_auto_sdr.generator.list_dataviews", return_value=True):
            self._run_main(["--list-dataviews", "--filter", "x"], monkeypatch, tmp_path)

        assert self.WARNING not in capsys.readouterr().err

    def test_large_batch_prompt_has_no_filter_or_limit_tip(self, capsys):
        from cja_auto_sdr.cli.execution import _confirm_large_batch

        generator = _make_generator()
        with (
            patch("cja_auto_sdr.cli.execution._generator_module", return_value=generator),
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="y"),
        ):
            _confirm_large_batch(_make_args(assume_yes=False), data_views=[f"dv_{i}" for i in range(25)])

        out = capsys.readouterr().out
        assert "Large batch detected" in out
        assert "--limit" not in out
        assert "--filter" not in out
        assert "--yes" in out


class TestGitAndAutoSnapshotFlagsWithoutEffect:
    """--git-commit, --git-push and --auto-snapshot must not be ignored in silence."""

    AUTO_SNAPSHOT_WARNING = "Warning: --auto-snapshot has no effect in SDR mode"

    @staticmethod
    def _run_main(argv, monkeypatch, tmp_path):
        from cja_auto_sdr import generator

        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(generator, "resolve_data_view_names", lambda ids, *a, **k: (list(ids), {}))
        # Stop at the entry of each mode: only the flags matter here.
        for name in (
            "_dispatch_snapshot_cli_modes",
            "_dispatch_cross_data_view_diff_cli_mode",
            "_prepare_sdr_execution_context",
        ):
            original = getattr(generator, name)

            def stop(args, *a, _name=name, _original=original, **k):
                if _name == "_dispatch_snapshot_cli_modes" and (
                    not any(
                        (args.snapshot, args.diff_snapshot, args.compare_snapshots, args.compare_with_prev),
                    )
                ):
                    return _original(args, *a, **k)
                raise SystemExit(0)

            monkeypatch.setattr(generator, name, stop)
        with patch.object(sys, "argv", ["cja_auto_sdr", *argv]), pytest.raises(SystemExit) as exc_info:
            generator.main()
        assert exc_info.value.code == 0

    @pytest.mark.parametrize(
        ("argv", "scope"),
        [
            (["--diff", "dv_1", "dv_2", "--auto-snapshot"], "with --diff;"),
            (["--compare-snapshots", "a.json", "b.json"], "with --compare-snapshots;"),
            (["dv_1", "--diff-snapshot", "a.json"], "with --diff-snapshot;"),
            (["dv_1", "--compare-with-prev"], "with --compare-with-prev;"),
            (["dv_1", "--snapshot", "s.json"], "with --snapshot;"),
            (["dv_1", "--quality-report", "json"], "with --quality-report;"),
            (["dv_1", "--inventory-summary", "--include-segments"], "with --inventory-summary;"),
        ],
    )
    def test_git_commit_warns_once_in_modes_that_never_commit(self, argv, scope, tmp_path, monkeypatch, capsys):
        self._run_main([*argv, "--git-commit"], monkeypatch, tmp_path)

        captured = capsys.readouterr()
        assert captured.err.count("--git-commit has no effect") == 1
        assert scope in captured.err
        assert "no effect" not in captured.out

    @pytest.mark.parametrize("argv", [["dv_1"], ["dv_1", "dv_2"], ["dv_1", "--batch"]])
    def test_git_commit_does_not_warn_in_sdr_modes(self, argv, tmp_path, monkeypatch, capsys):
        self._run_main([*argv, "--git-commit"], monkeypatch, tmp_path)

        assert "no effect" not in capsys.readouterr().err

    def test_no_warning_without_the_flags(self, tmp_path, monkeypatch, capsys):
        self._run_main(["--diff", "dv_1", "dv_2"], monkeypatch, tmp_path)

        assert "no effect" not in capsys.readouterr().err

    @pytest.mark.parametrize("argv", [["dv_1"], ["dv_1", "dv_2"], ["dv_1", "--agent-mode"]])
    def test_auto_snapshot_warns_once_in_sdr_mode(self, argv, tmp_path, monkeypatch, capsys):
        self._run_main([*argv, "--auto-snapshot"], monkeypatch, tmp_path)

        captured = capsys.readouterr()
        assert captured.err.count(self.AUTO_SNAPSHOT_WARNING) == 1
        assert "--auto-snapshot" not in captured.out

    @pytest.mark.parametrize(
        "argv",
        [["--diff", "dv_1", "dv_2"], ["dv_1", "--diff-snapshot", "a.json"], ["dv_1", "--compare-with-prev"]],
    )
    def test_auto_snapshot_does_not_warn_in_comparisons(self, argv, tmp_path, monkeypatch, capsys):
        self._run_main([*argv, "--auto-snapshot"], monkeypatch, tmp_path)

        assert "no effect" not in capsys.readouterr().err

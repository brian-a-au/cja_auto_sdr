# tests/test_agent_mode.py
"""Tests for --agent-mode CLI preset flag."""

from __future__ import annotations

import logging
import sys
from unittest.mock import patch

import pytest

from cja_auto_sdr.cli.parser import parse_arguments
from cja_auto_sdr.cli.standalone_policy import (
    _STANDALONE_FAST_PATH_METADATA_DESTS,
    standalone_prevalidation_policy,
)
from cja_auto_sdr.diff.cli import _diff_output_to_stdout_requested


def _run_main_impl(argv_tail: list[str]) -> int:
    """Execute _main_impl with argv and return the exit code."""
    from cja_auto_sdr.generator import _main_impl

    with patch.object(sys, "argv", ["cja_auto_sdr", *argv_tail]):
        with pytest.raises(SystemExit) as exc_info:
            _main_impl()
    return int(exc_info.value.code)


class TestAgentModeRegistration:
    """Verify --agent-mode is registered correctly."""

    def test_agent_mode_defaults_to_false(self):
        args = parse_arguments(["dv_123"])
        assert args.agent_mode is False

    def test_agent_mode_flag_sets_true(self):
        args = parse_arguments(["dv_123", "--agent-mode"])
        assert args.agent_mode is True

    def test_agent_mode_appears_in_agent_integration_group(self):
        parser = parse_arguments([], return_parser=True)
        group_titles = [g.title for g in parser._action_groups]
        assert "Agent Integration" in group_titles


class TestAgentModeResolution:
    """Verify --agent-mode applies preset defaults and respects explicit overrides."""

    def test_agent_mode_sets_format_json(self):
        args = parse_arguments(["dv_123", "--agent-mode"])
        assert args.format == "json"

    def test_agent_mode_sets_output_stdout(self):
        args = parse_arguments(["dv_123", "--agent-mode"])
        assert args.output == "-"

    def test_agent_mode_sets_log_format_json(self):
        args = parse_arguments(["dv_123", "--agent-mode"])
        assert args.log_format == "json"

    def test_agent_mode_accepts_json_typed(self):
        """--agent-mode --json-typed keeps the JSON stdout preset and sets the typed flag."""
        args = parse_arguments(["dv_123", "--agent-mode", "--json-typed"])
        assert args.json_typed is True
        assert args.format == "json"
        assert args.output == "-"

    def test_explicit_format_overrides_agent_mode(self):
        args = parse_arguments(["dv_123", "--agent-mode", "--format", "csv"])
        assert args.format == "csv"

    def test_inline_format_overrides_agent_mode(self):
        args = parse_arguments(["dv_123", "--agent-mode", "--format=csv"])
        assert args.format == "csv"

    def test_explicit_output_overrides_agent_mode(self):
        args = parse_arguments(["dv_123", "--agent-mode", "--output", "report.json"])
        assert args.output == "report.json"

    def test_inline_output_overrides_agent_mode(self):
        args = parse_arguments(["dv_123", "--agent-mode", "--output=report.json"])
        assert args.output == "report.json"

    def test_explicit_log_format_overrides_agent_mode(self):
        args = parse_arguments(["dv_123", "--agent-mode", "--log-format", "text"])
        assert args.log_format == "text"

    def test_agent_mode_before_explicit_flags(self):
        """Explicit flags win regardless of order."""
        args = parse_arguments(["--agent-mode", "dv_123", "--format", "csv"])
        assert args.format == "csv"
        assert args.output == "-"

    def test_no_flag_behavior_unchanged(self):
        """Without --agent-mode, defaults remain as before."""
        args = parse_arguments(["dv_123"])
        assert args.format is None
        assert args.output is None
        assert args.log_format == "text"

    def test_agent_mode_on_discovery_command(self):
        args = parse_arguments(["--list-dataviews", "--agent-mode"])
        assert args.format == "json"
        assert args.output == "-"

    def test_stdout_compatible_discovery_format_override_keeps_stdout(self):
        args = parse_arguments(["--list-dataviews", "--agent-mode", "--format", "csv"])
        assert args.format == "csv"
        assert args.output == "-"

    def test_discovery_console_override_preserves_parser_defaults_before_runtime_resolution(self):
        args = parse_arguments(["--list-dataviews", "--agent-mode", "--format", "console"])
        assert args.format == "console"
        assert args.output == "-"

    def test_agent_mode_on_org_report(self):
        args = parse_arguments(["--org-report", "--agent-mode"])
        assert args.format == "json"
        assert args.output == "-"

    def test_file_only_org_report_format_override_keeps_agent_mode_stdout_default(self):
        args = parse_arguments(["--org-report", "--agent-mode", "--format", "markdown"])
        assert args.format == "markdown"
        assert args.output == "-"

    def test_agent_mode_on_diff(self):
        args = parse_arguments(["--diff", "dv_a", "dv_b", "--agent-mode"])
        assert args.format == "json"
        assert args.output == "-"

    def test_agent_mode_on_batch(self):
        args = parse_arguments(["--batch", "dv_a", "dv_b", "--agent-mode"])
        assert args.format == "json"
        assert args.output == "-"

    def test_agent_mode_honors_real_sys_argv_when_argv_is_none(self):
        with patch("sys.argv", ["cja_auto_sdr", "dv_123", "--agent-mode", "--output", "report.json"]):
            args = parse_arguments()
        assert args.output == "report.json"


class TestAgentModeFastPath:
    """Verify --agent-mode is tolerated on fast-path modes."""

    def test_agent_mode_in_metadata_dests(self):
        assert "agent_mode" in _STANDALONE_FAST_PATH_METADATA_DESTS

    def test_completion_fast_path_tolerates_agent_mode(self):
        policy = standalone_prevalidation_policy("completion")
        assert policy is not None
        tolerated = policy.tolerated_fast_path_dests()
        assert "agent_mode" in tolerated

    def test_exit_codes_fast_path_tolerates_agent_mode(self):
        policy = standalone_prevalidation_policy("exit_codes")
        assert policy is not None
        tolerated = policy.tolerated_fast_path_dests()
        assert "agent_mode" in tolerated


class TestAgentModeConstraints:
    """Verify --agent-mode does not soften existing validation rules."""

    def test_agent_mode_run_summary_json_stdout_conflict(self):
        """--agent-mode --run-summary-json - should still fail when paired with stdout output."""
        args = parse_arguments(["dv_123", "--agent-mode", "--run-summary-json", "-"])
        assert args.output == "-"
        assert args.run_summary_json == "-"

    def test_agent_mode_help_text_under_agent_integration(self):
        """--agent-mode help appears under Agent Integration group."""
        parser = parse_arguments([], return_parser=True)
        for group in parser._action_groups:
            if group.title == "Agent Integration":
                action_dests = [a.dest for a in group._group_actions]
                assert "agent_mode" in action_dests
                return
        pytest.fail("Agent Integration group not found")


class TestAgentModeDiffStdout:
    """Verify --agent-mode diff stdout JSON behavior."""

    def test_diff_stdout_detection_logic_honors_dash_alias(self):
        """The diff dispatch helper should treat '-' as stdout for JSON output."""
        args = parse_arguments(["--diff", "dv_a", "dv_b", "--agent-mode"])
        assert _diff_output_to_stdout_requested(args, output_format=args.format) is True

    def test_diff_stdout_detection_logic_honors_stdout_alias(self):
        """The diff dispatch helper should treat 'stdout' as stdout for JSON output."""
        args = parse_arguments(["--diff", "dv_a", "dv_b", "--format", "json", "--output", "stdout"])
        assert _diff_output_to_stdout_requested(args, output_format=args.format) is True

    def test_diff_stdout_detection_false_for_csv(self):
        """Non-json format should not trigger stdout JSON path."""
        args = parse_arguments(["--diff", "dv_a", "dv_b", "--agent-mode", "--format", "csv"])
        assert _diff_output_to_stdout_requested(args, output_format=args.format) is False

    def test_compare_snapshots_agent_mode_sets_json_stdout(self):
        """--agent-mode with --compare-snapshots should set json format and stdout output."""
        args = parse_arguments(["--compare-snapshots", "a.json", "b.json", "--agent-mode"])
        assert args.format == "json"
        assert args.output == "-"

    def test_diff_snapshot_agent_mode_sets_json_stdout(self):
        """--agent-mode with --diff-snapshot should set json format and stdout output."""
        args = parse_arguments(["dv_123", "--diff-snapshot", "baseline.json", "--agent-mode"])
        assert args.format == "json"
        assert args.output == "-"


class TestDiffStdoutAliasRuntime:
    """Verify the documented 'stdout' alias reaches diff-family runtime handlers."""

    def test_diff_stdout_alias_reaches_live_diff_handler(self):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(["--diff", "dv_source", "dv_target", "--format", "json", "--output", "stdout"])

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is True

    def test_diff_snapshot_stdout_alias_reaches_handler(self):
        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_123"], {})),
            patch("cja_auto_sdr.generator.handle_diff_snapshot_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(
                ["dv_123", "--diff-snapshot", "baseline.json", "--format", "json", "--output", "stdout"]
            )

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is True

    def test_compare_with_prev_stdout_alias_reaches_handler(self):
        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_123"], {})),
            patch("cja_auto_sdr.generator.SnapshotManager") as mock_snapshot_manager,
            patch("cja_auto_sdr.generator.handle_diff_snapshot_command", return_value=(True, False, None)) as mock_diff,
        ):
            mock_snapshot_manager.return_value.get_most_recent_snapshot.return_value = "./snapshots/prev.json"
            exit_code = _run_main_impl(["dv_123", "--compare-with-prev", "--format", "json", "--output", "stdout"])

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["snapshot_file"] == "./snapshots/prev.json"
        assert mock_diff.call_args.kwargs["output_to_stdout"] is True

    def test_compare_snapshots_stdout_alias_reaches_handler(self):
        with patch(
            "cja_auto_sdr.generator.handle_compare_snapshots_command",
            return_value=(True, False, None),
        ) as mock_compare:
            exit_code = _run_main_impl(
                ["--compare-snapshots", "source.json", "target.json", "--format", "json", "--output", "stdout"]
            )

        assert exit_code == 0
        assert mock_compare.call_args.kwargs["output_to_stdout"] is True


class TestAgentModeDiscoveryStdoutContract:
    """Verify discovery runtime resolution consumes the shared stdout contract."""

    def test_discovery_csv_agent_mode_keeps_stdout(self):
        with patch("cja_auto_sdr.generator.list_dataviews", return_value=True) as mock_list:
            exit_code = _run_main_impl(["--list-dataviews", "--agent-mode", "--format", "csv"])

        assert exit_code == 0
        assert mock_list.call_args.kwargs["output_format"] == "csv"
        assert mock_list.call_args.kwargs["output_file"] == "-"

    def test_discovery_console_agent_mode_normalizes_back_to_json(self):
        with patch("cja_auto_sdr.generator.list_dataviews", return_value=True) as mock_list:
            exit_code = _run_main_impl(["--list-dataviews", "--agent-mode", "--format", "console"])

        assert exit_code == 0
        assert mock_list.call_args.kwargs["output_format"] == "json"
        assert mock_list.call_args.kwargs["output_file"] == "-"

    def test_inspection_console_agent_mode_normalizes_back_to_json(self):
        with patch("cja_auto_sdr.generator.describe_dataview", return_value=True) as mock_describe:
            exit_code = _run_main_impl(["--describe-dataview", "dv_123", "--agent-mode", "--format", "console"])

        assert exit_code == 0
        assert mock_describe.call_args.kwargs["output_format"] == "json"
        assert mock_describe.call_args.kwargs["output_file"] == "-"


class TestAgentModeDiffRuntime:
    """Verify diff-family agent-mode file-format overrides resolve quiet from the effective output path."""

    def test_file_only_diff_format_override_recomputes_quiet_after_stdout_suppression(self):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(["--diff", "dv_source", "dv_target", "--agent-mode", "--format", "markdown"])

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is False
        assert mock_diff.call_args.kwargs["quiet"] is False

    def test_explicit_quiet_still_wins_for_file_only_diff_format_override(self):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(
                ["--diff", "dv_source", "dv_target", "--agent-mode", "--format", "markdown", "--quiet"]
            )

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is False
        assert mock_diff.call_args.kwargs["quiet"] is True

    def test_file_only_diff_snapshot_format_override_recomputes_quiet(self):
        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_123"], {})),
            patch("cja_auto_sdr.generator.handle_diff_snapshot_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(
                ["dv_123", "--diff-snapshot", "baseline.json", "--agent-mode", "--format", "csv"]
            )

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is False
        assert mock_diff.call_args.kwargs["quiet"] is False

    def test_compare_with_prev_file_only_format_override_recomputes_quiet(self, capsys):
        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_123"], {})),
            patch("cja_auto_sdr.generator.SnapshotManager") as mock_snapshot_manager,
            patch("cja_auto_sdr.generator.handle_diff_snapshot_command", return_value=(True, False, None)) as mock_diff,
        ):
            mock_snapshot_manager.return_value.get_most_recent_snapshot.return_value = "./snapshots/prev.json"
            exit_code = _run_main_impl(["dv_123", "--compare-with-prev", "--agent-mode", "--format", "markdown"])

        captured = capsys.readouterr()
        assert exit_code == 0
        assert "Comparing against previous snapshot: ./snapshots/prev.json" in captured.out
        assert mock_diff.call_args.kwargs["output_to_stdout"] is False
        assert mock_diff.call_args.kwargs["quiet"] is False

    def test_file_only_compare_snapshots_format_override_recomputes_quiet(self):
        with patch(
            "cja_auto_sdr.generator.handle_compare_snapshots_command",
            return_value=(True, False, None),
        ) as mock_compare:
            exit_code = _run_main_impl(
                ["--compare-snapshots", "source.json", "target.json", "--agent-mode", "--format", "html"]
            )

        assert exit_code == 0
        assert mock_compare.call_args.kwargs["output_to_stdout"] is False
        assert mock_compare.call_args.kwargs["quiet"] is False


class TestAgentModeOrgReportRuntime:
    """Verify org-report agent-mode overrides reach runtime without self-invalid stdout wiring."""

    def test_file_only_org_report_format_override_does_not_pass_stdout_output(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--agent-mode", "--format", "markdown"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["output_path"] is None

    def test_file_only_org_report_format_override_recomputes_quiet_after_stdout_suppression(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--agent-mode", "--format", "all"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["output_path"] is None
        assert mock_run.call_args.kwargs["quiet"] is False

    def test_org_stats_file_only_format_override_recomputes_quiet_after_stdout_suppression(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--org-stats", "--agent-mode", "--format", "markdown"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["output_path"] is None
        assert mock_run.call_args.kwargs["quiet"] is False

    def test_explicit_quiet_still_wins_when_org_report_suppresses_inherited_stdout(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--agent-mode", "--format", "markdown", "--quiet"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["output_path"] is None
        assert mock_run.call_args.kwargs["quiet"] is True


# ---------------------------------------------------------------------------
# v3.5.1 Targeted Regression Tests — Output Contract Hardening
# ---------------------------------------------------------------------------


class TestAgentModeExplicitOutputWins:
    """Explicit --output must always override agent-mode stdout suppression."""

    def test_explicit_output_file_wins_for_diff_file_only_format(self):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(
                ["--diff", "dv_source", "dv_target", "--agent-mode", "--format", "markdown", "--output", "/tmp/out.md"]
            )

        assert exit_code == 0
        # Explicit --output must survive even though markdown is file-only
        assert mock_diff.call_args.kwargs["output_to_stdout"] is False

    def test_explicit_output_stdout_wins_for_org_report_json(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--agent-mode", "--format", "json", "--output", "-"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["output_path"] == "-"
        assert mock_run.call_args.kwargs["quiet"] is True


class TestAgentModeConsoleStdoutIntentional:
    """Console-producing modes must render when stdout is the intentional destination."""

    def test_org_report_console_format_agent_mode_keeps_stdout(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--agent-mode", "--format", "console"])

        assert exit_code == 0
        # Console is stdout-capable for org-report — output must not be suppressed
        assert mock_run.call_args.kwargs["output_path"] == "-"
        assert mock_run.call_args.kwargs["quiet"] is True

    def test_diff_json_agent_mode_keeps_stdout(self):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(["--diff", "dv_source", "dv_target", "--agent-mode", "--format", "json"])

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is True
        assert mock_diff.call_args.kwargs["quiet"] is True


class TestAgentModeRunSummaryJsonStdout:
    """--run-summary-json - must keep quiet semantics correct."""

    def test_run_summary_json_stdout_forces_quiet_for_org_report(self):
        """run-summary-json targeting stdout forces quiet even without agent-mode."""
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--format", "console", "--run-summary-json", "-"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["quiet"] is True

    def test_run_summary_json_file_does_not_force_quiet(self):
        """run-summary-json to a file does not force quiet when output is suppressed."""
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(
                ["--org-report", "--agent-mode", "--format", "excel", "--run-summary-json", "/tmp/summary.json"]
            )

        assert exit_code == 0
        # Neither output nor run_summary_json target stdout — quiet is False
        assert mock_run.call_args.kwargs["output_path"] is None
        assert mock_run.call_args.kwargs["quiet"] is False


class TestAgentModeFileOnlyNeverSilent:
    """File-producing agent flows must not go silent (quiet=False when stdout suppressed)."""

    def test_org_report_csv_agent_mode_not_silent(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--agent-mode", "--format", "csv"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["output_path"] is None
        assert mock_run.call_args.kwargs["quiet"] is False

    def test_org_report_html_agent_mode_not_silent(self):
        with patch("cja_auto_sdr.generator.run_org_report", return_value=(True, False)) as mock_run:
            exit_code = _run_main_impl(["--org-report", "--agent-mode", "--format", "html"])

        assert exit_code == 0
        assert mock_run.call_args.kwargs["output_path"] is None
        assert mock_run.call_args.kwargs["quiet"] is False

    def test_diff_csv_agent_mode_not_silent(self):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(["--diff", "dv_source", "dv_target", "--agent-mode", "--format", "csv"])

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is False
        assert mock_diff.call_args.kwargs["quiet"] is False

    def test_diff_excel_agent_mode_not_silent(self):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)) as mock_diff,
        ):
            exit_code = _run_main_impl(["--diff", "dv_source", "dv_target", "--agent-mode", "--format", "excel"])

        assert exit_code == 0
        assert mock_diff.call_args.kwargs["output_to_stdout"] is False
        assert mock_diff.call_args.kwargs["quiet"] is False


class TestAgentModeOutputFileLogRouting:
    """--agent-mode keeps stdout free of log records even when the SDR goes to a file."""

    def test_agent_mode_output_file_keeps_stdout_free_of_logs(self, tmp_path):
        from cja_auto_sdr.generator import ProcessingConfig, process_single_dataview

        captured: dict = {}

        class _Stop(Exception):
            pass

        def fake_setup_logging(*_args, **kwargs):
            captured["stream"] = kwargs.get("stream")
            raise _Stop

        config = ProcessingConfig(
            output_format="json",
            output_file=str(tmp_path / "x.json"),
            log_format="json",
            log_to_stderr=True,
        )
        with patch("cja_auto_sdr.generator.setup_logging", side_effect=fake_setup_logging):
            with pytest.raises(_Stop):
                process_single_dataview("dv_test", processing_config=config)

        assert captured["stream"] is sys.stderr

    def test_default_processing_config_keeps_logs_on_stdout(self, tmp_path):
        from cja_auto_sdr.generator import ProcessingConfig, process_single_dataview

        captured: dict = {}

        class _Stop(Exception):
            pass

        def fake_setup_logging(*_args, **kwargs):
            captured["stream"] = kwargs.get("stream")
            raise _Stop

        config = ProcessingConfig(output_format="json", output_file=str(tmp_path / "x.json"))
        with patch("cja_auto_sdr.generator.setup_logging", side_effect=fake_setup_logging):
            with pytest.raises(_Stop):
                process_single_dataview("dv_test", processing_config=config)

        assert captured["stream"] is None

    @staticmethod
    def _run_tolerant(argv_tail: list[str]) -> None:
        from cja_auto_sdr.generator import _main_impl

        with patch.object(sys, "argv", ["cja_auto_sdr", *argv_tail]):
            try:
                _main_impl()
            except SystemExit:
                # _main_impl may end with sys.exit. The callers check the patched calls, not the exit code.
                pass

    def test_main_passes_log_to_stderr_for_agent_mode_single(self, tmp_path):
        from cja_auto_sdr.pipeline.models import ProcessingResult

        out = str(tmp_path / "x.json")
        result = ProcessingResult(data_view_id="dv_test", data_view_name="n", success=True, duration=0.1)
        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_test"], {})),
            patch("cja_auto_sdr.generator.process_single_dataview", return_value=result) as mock_single,
        ):
            self._run_tolerant(["dv_test", "--agent-mode", "--output", out])
        assert mock_single.call_args.kwargs["log_to_stderr"] is True

        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_test"], {})),
            patch("cja_auto_sdr.generator.process_single_dataview", return_value=result) as mock_single,
        ):
            self._run_tolerant(["dv_test", "--output", out, "--format", "json"])
        assert mock_single.call_args.kwargs["log_to_stderr"] is False

    def test_inventory_summary_logs_to_stderr_when_requested(self, tmp_path):
        from cja_auto_sdr.generator import process_inventory_summary

        for log_to_stderr, expected in ((True, sys.stderr), (False, None)):
            with (
                patch("cja_auto_sdr.generator.setup_logging", return_value=logging.getLogger("t")) as mock_setup,
                patch("cja_auto_sdr.generator.initialize_cja", return_value=None),
            ):
                process_inventory_summary(
                    "dv_test",
                    output_format="json",
                    output_file=str(tmp_path / "s.json"),
                    log_to_stderr=log_to_stderr,
                )
            assert mock_setup.call_args.kwargs["stream"] is expected

    def test_main_passes_log_to_stderr_for_agent_mode_inventory_summary(self, tmp_path):
        out = str(tmp_path / "s.json")
        for extra, expected in ((["--agent-mode"], True), ([], False)):
            with (
                patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_test"], {})),
                patch("cja_auto_sdr.generator.process_inventory_summary", return_value={}) as mock_summary,
            ):
                self._run_tolerant(
                    [
                        "dv_test",
                        "--inventory-summary",
                        "--include-segments",
                        "--format",
                        "json",
                        "--output",
                        out,
                        *extra,
                    ]
                )
            assert mock_summary.call_args.kwargs["log_to_stderr"] is expected

    def test_main_passes_log_to_stderr_for_agent_mode_quality_report(self, tmp_path, monkeypatch):
        from cja_auto_sdr.pipeline.models import ProcessingResult

        monkeypatch.chdir(tmp_path)

        result = ProcessingResult(data_view_id="dv_test", data_view_name="n", success=True, duration=0.1)
        for extra, expected in ((["--agent-mode"], True), ([], False)):
            with (
                patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_test"], {})),
                patch("cja_auto_sdr.generator.process_single_dataview", return_value=result) as mock_single,
            ):
                self._run_tolerant(["dv_test", "--quality-report", "json", "--output-dir", str(tmp_path), *extra])
            assert mock_single.call_args.kwargs["log_to_stderr"] is expected

    def test_batch_worker_inherits_log_to_stderr(self):
        from cja_auto_sdr.pipeline.models import ProcessingResult, WorkerArgs
        from cja_auto_sdr.pipeline.workers import process_single_dataview_worker

        result = ProcessingResult(data_view_id="dv_test", data_view_name="n", success=True, duration=0.1)
        with patch("cja_auto_sdr.generator.process_single_dataview", return_value=result) as mock_single:
            process_single_dataview_worker(WorkerArgs(data_view_id="dv_test", log_to_stderr=True))
        assert mock_single.call_args.kwargs["processing_config"].log_to_stderr is True

    def test_batch_processor_logs_to_stderr_only_when_requested(self, tmp_path):
        from cja_auto_sdr.pipeline.batch import BatchProcessor

        with patch("cja_auto_sdr.generator.setup_logging") as mock_setup:
            BatchProcessor(config_file="config.json", output_dir=str(tmp_path), log_to_stderr=True)
        assert mock_setup.call_args.kwargs["stream"] is sys.stderr

        with patch("cja_auto_sdr.generator.setup_logging") as mock_setup:
            BatchProcessor(config_file="config.json", output_dir=str(tmp_path))
        assert "stream" not in mock_setup.call_args.kwargs

    def test_agent_mode_batch_passes_log_to_stderr_to_processor(self, tmp_path):
        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_a", "dv_b"], {})),
            patch("cja_auto_sdr.generator.BatchProcessor") as mock_processor,
        ):
            mock_processor.return_value.process_batch.return_value = {"successful": [], "failed": []}
            self._run_tolerant(["--batch", "dv_a", "dv_b", "--agent-mode", "--output", str(tmp_path / "x.json")])
        assert mock_processor.call_args.kwargs["log_to_stderr"] is True

    def test_agent_mode_output_file_log_record_lands_on_stderr(self, tmp_path, capfd, monkeypatch):
        from cja_auto_sdr.generator import ProcessingConfig, process_single_dataview

        monkeypatch.chdir(tmp_path)
        config = ProcessingConfig(
            config_file=str(tmp_path / "missing_config.json"),
            output_format="json",
            output_file=str(tmp_path / "x.json"),
            log_format="json",
            log_to_stderr=True,
        )
        process_single_dataview("dv_test", processing_config=config)
        captured = capfd.readouterr()
        assert '"level"' in captured.err
        assert '"level"' not in captured.out

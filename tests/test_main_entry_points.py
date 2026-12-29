"""Tests for main() and _main_impl() entry points.

Validates that the CLI entry points correctly dispatch to different modes,
handle exit codes, track run_state, and emit run summary JSON.
"""

import json
import logging
import os
import runpy
import subprocess
import sys
import warnings
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO, TextIOWrapper
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from cja_auto_sdr.__main__ import (
    _COMPLETION_OPTION,
    _fast_path_allowed_option_dests,
    _fast_path_options_fit_policy,
    _OptionScanResult,
    _OptionSpec,
    _primary_fast_path_option_dest,
    _resolve_non_version_fast_path_request,
    _scan_option_tokens,
)
from cja_auto_sdr.core.output_streams import ESCAPE_ERRORS, escape_missing_characters
from cja_auto_sdr.generator import RunMode, _main_impl, _resolve_semantic_validation_args, main, parse_arguments


def _mock_cli_option_specified(option_name, argv=None):
    """Stub that always returns False — prevents _known_long_options() from
    calling parse_arguments(return_parser=True) while it is mocked."""
    return False


class TestEscapeMissingCharacters:
    """What the program does with a character that the encoding of a pipe lacks."""

    @staticmethod
    def _written(encoding: str, errors: str, text: str) -> bytes:
        raw = BytesIO()
        stream = TextIOWrapper(raw, encoding=encoding, errors=errors)
        with redirect_stdout(stream):
            escape_missing_characters()
        stream.write(text)
        stream.flush()
        return raw.getvalue()

    @pytest.mark.parametrize(
        ("encoding", "errors", "expected"),
        [
            ("cp1252", "strict", b"\\u2713 caf\xe9 \\ud83d\\ude00"),
            ("ascii", "surrogateescape", rb"\u2713 caf\u00e9 \ud83d\ude00"),
            ("cp1252", "replace", b"? caf\xe9 ?"),
            ("utf-8", "strict", "\u2713 caf\u00e9 \U0001f600".encode()),
        ],
    )
    def test_only_a_missing_character_is_escaped(self, encoding, errors, expected):
        assert self._written(encoding, errors, "\u2713 caf\u00e9 \U0001f600") == expected

    def test_half_of_a_surrogate_pair_is_escaped(self):
        assert self._written("utf-8", "strict", "a\ud83d") == rb"a\ud83d"

    def test_the_bytes_of_a_file_name_stay_in_utf_8(self):
        assert self._written("utf-8", "surrogateescape", "a\udcff") == b"a\xff"

    def test_a_decoding_error_stays_an_error(self):
        with redirect_stdout(StringIO()):
            escape_missing_characters()
        with pytest.raises(UnicodeDecodeError):
            b"\xff".decode("utf-8", errors=ESCAPE_ERRORS)


class TestMainImplDiscoveryDispatch:
    """Test _main_impl dispatches discovery commands correctly."""

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_dataviews")
    @patch("cja_auto_sdr.generator.configure_cjapy")
    def test_list_dataviews_dispatches_and_exits_zero(self, _mock_conf, mock_list_dv):
        mock_list_dv.return_value = True
        run_state = {"mode": "unknown", "details": {}}

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--list-dataviews"])
                _main_impl(run_state=run_state)

        assert exc_info.value.code == 0
        mock_list_dv.assert_called_once()
        assert run_state["mode"] == "discovery"
        assert run_state["details"]["discovery_command"] == "list_dataviews"

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_connections")
    @patch("cja_auto_sdr.generator.configure_cjapy")
    def test_list_connections_dispatches_and_exits_zero(self, _mock_conf, mock_list_conn):
        mock_list_conn.return_value = True
        run_state = {"mode": "unknown", "details": {}}

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--list-connections"])
                _main_impl(run_state=run_state)

        assert exc_info.value.code == 0
        mock_list_conn.assert_called_once()

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_dataviews")
    @patch("cja_auto_sdr.generator.configure_cjapy")
    def test_discovery_failure_exits_one(self, _mock_conf, mock_list_dv):
        mock_list_dv.return_value = False  # Simulate failure

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--list-dataviews"])
                _main_impl()

        assert exc_info.value.code == 1


class TestStandalonePrevalidationPolicy:
    """Test standalone semantic-validation policy shaping."""

    @pytest.mark.parametrize(
        ("argv", "inferred_mode"),
        [
            (["--completion", "bash", "--auto-snapshot", "--auto-prune", "--skip-validation"], RunMode.COMPLETION),
            (
                ["--explain-exit-code", "2", "--auto-snapshot", "--auto-prune", "--skip-validation"],
                RunMode.EXPLAIN_EXIT_CODE,
            ),
            (["--exit-codes", "--auto-snapshot", "--auto-prune", "--skip-validation"], RunMode.EXIT_CODES),
            (["--sample-config", "--auto-snapshot", "--auto-prune", "--skip-validation"], RunMode.SAMPLE_CONFIG),
        ],
    )
    def test_wrapper_tolerated_modes_sanitize_shared_sdr_flags(self, argv, inferred_mode):
        args = parse_arguments(argv)

        sanitized_args = _resolve_semantic_validation_args(args, inferred_mode=inferred_mode)

        assert sanitized_args is not args
        assert sanitized_args.auto_prune is False
        assert sanitized_args.auto_snapshot is False
        assert sanitized_args.skip_validation is False

    def test_sdr_mode_keeps_shared_sdr_flags_intact(self):
        args = parse_arguments(["dv_test", "--auto-snapshot", "--auto-prune", "--skip-validation"])

        sanitized_args = _resolve_semantic_validation_args(args, inferred_mode=RunMode.SDR)

        assert sanitized_args is args
        assert sanitized_args.auto_prune is True
        assert sanitized_args.skip_validation is True

    @pytest.mark.parametrize(
        ("argv", "expected_dest", "expected_value"),
        [
            (["--sample-config", "--quality-report", "json"], "quality_report", "json"),
            (["--sample-config", "--fail-on-quality", "HIGH"], "fail_on_quality", "HIGH"),
            (["--sample-config", "--allow-partial"], "allow_partial", True),
        ],
    )
    def test_sample_config_preserves_sdr_only_policy_flags_for_fail_closed_validation(
        self,
        argv,
        expected_dest,
        expected_value,
    ):
        args = parse_arguments(argv)

        sanitized_args = _resolve_semantic_validation_args(args, inferred_mode=RunMode.SAMPLE_CONFIG)

        assert sanitized_args is not args
        assert getattr(sanitized_args, expected_dest) == expected_value


class TestMainImplExitCodes:
    """Test _main_impl --exit-codes mode."""

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    def test_exit_codes_prints_reference_and_exits_zero(self):
        stdout = StringIO()

        with pytest.raises(SystemExit) as exc_info:
            with redirect_stdout(stdout):
                with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                    mock_pa.return_value = parse_arguments(["--exit-codes"])
                    _main_impl()

        assert exc_info.value.code == 0
        output = stdout.getvalue()
        assert "EXIT CODE REFERENCE" in output
        assert "0" in output and "Success" in output
        assert "1" in output and "Error" in output
        assert "2" in output

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    def test_exit_codes_bypass_auto_prune_semantic_validation(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--exit-codes", "--auto-prune"])
                _main_impl()

        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "EXIT CODE REFERENCE" in captured.out
        assert "--auto-prune requires --auto-snapshot or --prune-snapshots" not in captured.err

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    def test_exit_codes_bypass_quality_policy_loading(self, capsys, tmp_path):
        missing_policy = tmp_path / "missing_quality_policy.json"

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--exit-codes", "--quality-policy", str(missing_policy)])
                _main_impl()

        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "EXIT CODE REFERENCE" in captured.out
        assert f"Failed to load --quality-policy '{missing_policy}'" not in captured.err

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    def test_exit_codes_run_state_ignores_allow_partial_metadata(self):
        run_state = {"mode": "unknown", "details": {}, "allow_partial": True, "run_summary_output": "stdout"}

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--exit-codes", "--allow-partial", "--run-summary-json", "-"])
                _main_impl(run_state=run_state)

        assert exc_info.value.code == 0
        assert run_state["allow_partial"] is False

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.core.exit_codes.print_exit_codes")
    def test_exit_codes_still_reject_snapshot_conflicts(self, mock_print_exit_codes, capsys):
        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--exit-codes", "--list-snapshots", "--prune-snapshots"])
                _main_impl()

        assert exc_info.value.code == 1
        assert "Use either --list-snapshots or --prune-snapshots, not both" in capsys.readouterr().err
        mock_print_exit_codes.assert_not_called()

    @pytest.mark.parametrize(
        "argv",
        [
            ["--exit-codes", "--trending-window", "3"],
            ["--exit-codes", "--cluster"],
            ["--exit-codes", "--duplicate-threshold", "5"],
        ],
    )
    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.core.exit_codes.print_exit_codes")
    def test_exit_codes_still_reject_org_report_only_flags(self, mock_print_exit_codes, capsys, argv):
        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(argv)
                _main_impl()

        assert exc_info.value.code == 1
        assert "--org-report" in capsys.readouterr().err
        mock_print_exit_codes.assert_not_called()


class TestMainImplSampleConfig:
    """Test _main_impl --sample-config mode."""

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.generate_sample_config")
    def test_sample_config_success_exits_zero(self, mock_gen):
        mock_gen.return_value = True
        run_state = {"mode": "unknown", "details": {}}

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--sample-config"])
                _main_impl(run_state=run_state)

        assert exc_info.value.code == 0
        assert run_state["details"]["operation_success"] is True

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.generate_sample_config")
    def test_sample_config_failure_exits_one(self, mock_gen):
        mock_gen.return_value = False

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--sample-config"])
                _main_impl()

        assert exc_info.value.code == 1

    @pytest.mark.parametrize(
        ("argv", "expected_error"),
        [
            (
                ["--sample-config", "--quality-report", "json"],
                "--quality-report is only supported in SDR generation mode",
            ),
            (
                ["--sample-config", "--fail-on-quality", "HIGH"],
                "--fail-on-quality is only supported in SDR generation mode",
            ),
            (["--sample-config", "--allow-partial"], "--allow-partial is only supported in SDR generation mode"),
        ],
    )
    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.generate_sample_config")
    def test_sample_config_rejects_sdr_only_policy_flags_before_generation(
        self,
        mock_gen,
        capsys,
        argv,
        expected_error,
    ):
        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(argv)
                _main_impl()

        assert exc_info.value.code == 1
        assert expected_error in capsys.readouterr().err
        mock_gen.assert_not_called()

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.generate_sample_config")
    def test_sample_config_bypasses_auto_prune_semantic_validation(self, mock_gen, capsys):
        mock_gen.return_value = True

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(
                    ["--sample-config", "--auto-snapshot", "--auto-prune", "--skip-validation"],
                )
                _main_impl()

        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "--auto-prune requires --auto-snapshot or --prune-snapshots" not in captured.err
        mock_gen.assert_called_once()

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.generate_sample_config")
    def test_sample_config_ignores_quality_policy_file_errors(self, mock_gen, capsys, tmp_path):
        mock_gen.return_value = True
        missing_policy = tmp_path / "missing_quality_policy.json"

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--sample-config", "--quality-policy", str(missing_policy)])
                _main_impl()

        assert exc_info.value.code == 0
        assert f"Failed to load --quality-policy '{missing_policy}'" not in capsys.readouterr().err
        mock_gen.assert_called_once()


class TestMainImplProfileManagement:
    """Test _main_impl profile management commands."""

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_profiles")
    def test_profile_list_dispatches(self, mock_list):
        mock_list.return_value = True

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--profile-list"])
                _main_impl()

        assert exc_info.value.code == 0
        mock_list.assert_called_once()

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_profiles")
    def test_profile_list_excel_warns_and_falls_back_to_table(self, mock_list, caplog):
        """Unsupported --profile-list formats should warn and route to table output."""
        mock_list.return_value = True

        with caplog.at_level(logging.WARNING, logger="cja_auto_sdr.generator"):
            with pytest.raises(SystemExit) as exc_info:
                with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                    mock_pa.return_value = parse_arguments(["--profile-list", "--format", "excel"])
                    _main_impl()

        assert exc_info.value.code == 0
        mock_list.assert_called_once_with(output_format="table")
        assert "--profile-list" in caplog.text
        assert "using table" in caplog.text

    @pytest.mark.parametrize(("output", "warned"), [("profiles.json", True), ("-", False)])
    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_profiles")
    def test_profile_list_warns_when_output_file_is_ignored(self, mock_list, capsys, output, warned):
        mock_list.return_value = True

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--profile-list", "--output", output])
                _main_impl()

        assert exc_info.value.code == 0
        err = capsys.readouterr().err
        assert ("Warning: --output is ignored with --profile-list" in err) is warned

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.test_profile")
    def test_profile_test_dispatches(self, mock_test):
        mock_test.return_value = True

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--profile-test", "myprofile"])
                _main_impl()

        assert exc_info.value.code == 0
        mock_test.assert_called_once_with("myprofile", output_format="table")

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.show_profile")
    def test_profile_show_dispatches(self, mock_show):
        mock_show.return_value = True

        with pytest.raises(SystemExit) as exc_info:
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--profile-show", "myprofile"])
                _main_impl()

        assert exc_info.value.code == 0
        mock_show.assert_called_once_with("myprofile")


class TestMainImplRunState:
    """Test that _main_impl populates run_state correctly."""

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    def test_run_state_mode_set_for_exit_codes(self):
        run_state = {"mode": "unknown", "details": {}}

        with pytest.raises(SystemExit):
            with redirect_stdout(StringIO()):
                with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                    mock_pa.return_value = parse_arguments(["--exit-codes"])
                    _main_impl(run_state=run_state)

        assert run_state["mode"] == "exit_codes"

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.__main__._handle_completion")
    def test_run_state_mode_set_for_completion(self, mock_handle_completion):
        run_state = {"mode": "unknown", "details": {}}
        mock_handle_completion.side_effect = SystemExit(0)

        with pytest.raises(SystemExit):
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--completion", "bash"])
                _main_impl(run_state=run_state)

        assert run_state["mode"] == "completion"
        mock_handle_completion.assert_called_once()

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_profiles")
    def test_run_state_mode_set_for_profile_management(self, mock_list):
        mock_list.return_value = True
        run_state = {"mode": "unknown", "details": {}}

        with pytest.raises(SystemExit):
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--profile-list"])
                _main_impl(run_state=run_state)

        assert run_state["mode"] == "profile_management"

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    @patch("cja_auto_sdr.generator.list_dataviews")
    @patch("cja_auto_sdr.generator.configure_cjapy")
    def test_run_state_captures_discovery_format(self, _mock_conf, mock_list_dv):
        mock_list_dv.return_value = True
        run_state = {"mode": "unknown", "details": {}}

        with pytest.raises(SystemExit):
            with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                mock_pa.return_value = parse_arguments(["--list-dataviews", "--format", "json"])
                _main_impl(run_state=run_state)

        assert run_state["output_format"] == "json"


class TestMainWrapper:
    """Test the main() wrapper function."""

    def test_main_normal_completion_no_system_exit(self):
        """Normal completion of _main_impl should not raise SystemExit."""
        with patch("cja_auto_sdr.generator._main_impl") as mock_impl:
            mock_impl.return_value = None  # Normal completion
            with patch("cja_auto_sdr.generator._cli_option_value", return_value=None):
                # Should not raise — main() returns normally when _main_impl succeeds
                main()
            mock_impl.assert_called_once()

    def test_main_captures_keyboard_interrupt(self):
        with patch("cja_auto_sdr.generator._main_impl") as mock_impl:
            mock_impl.side_effect = KeyboardInterrupt()
            with pytest.raises(KeyboardInterrupt):
                with patch("cja_auto_sdr.generator._cli_option_value", return_value=None):
                    main()

    def test_main_captures_system_exit(self):
        with patch("cja_auto_sdr.generator._main_impl") as mock_impl:
            mock_impl.side_effect = SystemExit(2)
            with pytest.raises(SystemExit) as exc_info:
                with patch("cja_auto_sdr.generator._cli_option_value", return_value=None):
                    main()
            assert exc_info.value.code == 2

    def test_main_emits_run_summary_json(self, tmp_path):
        summary_file = str(tmp_path / "summary.json")
        with patch("cja_auto_sdr.generator._main_impl") as mock_impl:
            mock_impl.return_value = None
            with patch("cja_auto_sdr.generator._cli_option_value", return_value=summary_file):
                main()

        # Verify the summary file was created and is valid JSON
        assert os.path.isfile(summary_file)
        with open(summary_file) as f:
            summary = json.load(f)

        assert "summary_version" in summary
        assert "tool_version" in summary
        assert "exit_code" in summary
        assert summary["exit_code"] == 0
        assert "started_at" in summary
        assert "ended_at" in summary
        assert "duration_seconds" in summary
        assert summary["duration_seconds"] >= 0

    def test_main_emits_run_summary_on_failure(self, tmp_path):
        summary_file = str(tmp_path / "fail_summary.json")
        with patch("cja_auto_sdr.generator._main_impl") as mock_impl:
            mock_impl.side_effect = SystemExit(1)
            with pytest.raises(SystemExit):
                with patch("cja_auto_sdr.generator._cli_option_value", return_value=summary_file):
                    main()

        assert os.path.isfile(summary_file)
        with open(summary_file) as f:
            summary = json.load(f)
        assert summary["exit_code"] == 1

    def test_main_restores_sys_exit(self):
        """main() must restore the original sys.exit even on failure."""
        original_exit = sys.exit
        with patch("cja_auto_sdr.generator._main_impl") as mock_impl:
            mock_impl.side_effect = SystemExit(0)
            with pytest.raises(SystemExit):
                with patch("cja_auto_sdr.generator._cli_option_value", return_value=None):
                    main()
        # sys.exit should be restored to original
        assert sys.exit is original_exit


class TestMainImplNoDataViews:
    """Test _main_impl when no data views are provided for SDR mode."""

    @patch("cja_auto_sdr.generator._cli_option_specified", _mock_cli_option_specified)
    def test_no_data_views_exits_with_error(self):
        stderr = StringIO()

        with pytest.raises(SystemExit) as exc_info:
            with redirect_stderr(stderr):
                with patch("cja_auto_sdr.generator.parse_arguments") as mock_pa:
                    # No data views, no special flags — should trigger the
                    # "no data views provided" error path
                    args = parse_arguments([])
                    # Override data_views to be empty
                    args.data_views = []
                    mock_pa.return_value = args
                    _main_impl()

        # Should exit with error code
        assert exc_info.value.code != 0


# ---------------------------------------------------------------------------
# Coverage gap tests (moved from test_remaining_gap_coverage_pass2.py)
# ---------------------------------------------------------------------------


def test_main_fast_path_helpers_cover_remaining_scanner_and_policy_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "cja_auto_sdr.__main__._fast_path_option_spec",
        lambda: (
            frozenset({"--version"}),
            {
                "-q": _OptionSpec(dest="quiet", min_arity=0, accepts_inline_value=False),
                "-p": _OptionSpec(dest="profile", min_arity=1, accepts_inline_value=True),
            },
        ),
    )

    with patch(
        "cja_auto_sdr.__main__._resolve_long_option_token",
        return_value=SimpleNamespace(is_ambiguous=False, canonical_option="--version"),
    ):
        assert _scan_option_tokens(["--ver"]) == _OptionScanResult(options=(), has_parse_error=False)

    assert _scan_option_tokens(["-qx"]) == _OptionScanResult(options=("-q",), has_parse_error=False)
    assert _scan_option_tokens(["-pVALUE"]) == _OptionScanResult(options=("-p",), has_parse_error=False)
    assert _scan_option_tokens(["-q=value"]).has_parse_error is True

    with patch("cja_auto_sdr.__main__._fast_path_option_spec", return_value=(frozenset(), {})):
        assert _primary_fast_path_option_dest("--missing") is None

    with patch(
        "cja_auto_sdr.__main__._fast_path_option_spec",
        return_value=(frozenset(), {"--version": _OptionSpec(dest="version", min_arity=0, accepts_inline_value=False)}),
    ):
        assert _fast_path_allowed_option_dests("--version") == frozenset({"version"})

    with patch("cja_auto_sdr.__main__._fast_path_allowed_option_dests", return_value=frozenset()):
        assert _fast_path_options_fit_policy(("--exit-codes",), "--exit-codes") is False

    scan = _OptionScanResult(options=(_COMPLETION_OPTION,), has_parse_error=False)
    assert _resolve_non_version_fast_path_request(scan, None) is None

    namespace = SimpleNamespace(explain_exit_code=None, exit_codes=False, completion="bash", data_views=[])
    with patch("cja_auto_sdr.__main__._fast_path_options_fit_policy", return_value=False):
        assert _resolve_non_version_fast_path_request(scan, namespace) is None


def test_main_module_invocation_executes_main_guard(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["cja_auto_sdr", "--version"])

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        with pytest.raises(SystemExit) as exc_info:
            runpy.run_module("cja_auto_sdr.__main__", run_name="__main__")

    assert exc_info.value.code == 0
    assert "cja_auto_sdr" in capsys.readouterr().out


def test_help_termination_matches_full_entry_point(monkeypatch, capsys):
    from cja_auto_sdr.__main__ import main as entry_main

    cases = [
        ["--help"],
        ["-h"],
        ["--hel"],
        ["-qh"],
        ["--help", "--version"],
        ["--version", "--help"],
        ["--unknown", "--help"],
        ["--help", "--format", "invalid"],
        ["--format", "invalid", "--help"],
        ["--help=bad"],
        ["--format", "--help"],
        ["--help", "--out"],
        ["--", "--help"],
        ["-hV"],
        ["-Vh"],
        ["--help", "--run-summary-json", "-"],
    ]
    monkeypatch.delenv("_ARGCOMPLETE", raising=False)
    monkeypatch.setattr(sys.modules["__main__"], "__spec__", None)
    for args in cases:
        monkeypatch.setattr(sys, "argv", ["cja_auto_sdr", *args])
        monkeypatch.setattr(sys, "orig_argv", ["cja_auto_sdr", *args])
        with pytest.raises(SystemExit) as full_exit:
            main()
        full_output = capsys.readouterr()
        with pytest.raises(SystemExit) as entry_exit:
            entry_main()
        entry_output = capsys.readouterr()
        assert entry_exit.value.code == full_exit.value.code, args
        # Run summaries include timestamps and durations; their contract is
        # covered separately. Help itself must remain byte-for-byte identical.
        if "--run-summary-json" not in args:
            assert entry_output == full_output, args
        else:
            assert entry_output.err == full_output.err, args
            assert json.loads(entry_output.out)["exit_code"] == json.loads(full_output.out)["exit_code"]

    monkeypatch.setattr(sys, "argv", ["cja_auto_sdr", "--help"])
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    with patch("cja_auto_sdr.generator.main") as generator_main:
        entry_main()
    generator_main.assert_called_once_with()


def test_help_avoids_heavy_imports_in_fresh_process():
    script = """
import sys
from cja_auto_sdr.__main__ import main
sys.argv = ["cja_auto_sdr", "--help"]
try:
    main()
except SystemExit as exc:
    assert exc.code == 0
assert not {"cja_auto_sdr.generator", "pandas", "numpy", "cjapy", "tqdm"}.intersection(sys.modules)
"""
    env = os.environ.copy()
    env.pop("_ARGCOMPLETE", None)
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("usage: cja_auto_sdr ")
    assert result.stderr == ""


class TestDiffFamilyOutputIgnoredWarning:
    """Diff-family modes write files via --diff-output; --output FILE only warns."""

    @staticmethod
    def _run(argv_tail: list[str]) -> int:
        with patch.object(sys, "argv", ["cja_auto_sdr", *argv_tail]):
            with pytest.raises(SystemExit) as exc_info:
                _main_impl()
        return int(exc_info.value.code)

    @pytest.mark.parametrize(("output", "warned"), [("diff.json", True), ("-", False)])
    def test_cross_data_view_diff(self, capsys, output, warned):
        with (
            patch(
                "cja_auto_sdr.generator.resolve_data_view_names",
                side_effect=[(["dv_source"], {}), (["dv_target"], {})],
            ),
            patch("cja_auto_sdr.generator.handle_diff_command", return_value=(True, False, None)),
        ):
            exit_code = self._run(["--diff", "dv_source", "dv_target", "--format", "json", "--output", output])

        assert exit_code == 0
        err = capsys.readouterr().err
        assert ("Warning: --output is ignored with --diff;" in err) is warned

    def test_compare_snapshots(self, capsys, tmp_path):
        a, b = tmp_path / "a.json", tmp_path / "b.json"
        with patch("cja_auto_sdr.generator.handle_compare_snapshots_command", return_value=(True, False, None)):
            exit_code = self._run(["--compare-snapshots", str(a), str(b), "--output", "diff.txt"])

        assert exit_code == 0
        assert "Warning: --output is ignored with --compare-snapshots;" in capsys.readouterr().err

    def test_diff_snapshot(self, capsys, tmp_path):
        with (
            patch("cja_auto_sdr.generator.resolve_data_view_names", return_value=(["dv_1"], {})),
            patch("cja_auto_sdr.generator.handle_diff_snapshot_command", return_value=(True, False, None)),
        ):
            exit_code = self._run(["dv_1", "--diff-snapshot", str(tmp_path / "base.json"), "--output", "diff.txt"])

        assert exit_code == 0
        assert "Warning: --output is ignored with --diff-snapshot;" in capsys.readouterr().err

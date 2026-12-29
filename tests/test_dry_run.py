"""Tests for dry-run mode functionality"""

import json
import logging
import os
import sys
from unittest.mock import patch

import pandas as pd
import pytest

import cja_auto_sdr.pipeline.dry_run as pipeline_dry_run

# Import the functions we're testing
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cja_auto_sdr.core.exceptions import APIError, ConfigurationError
from cja_auto_sdr.generator import run_dry_run, validate_config_file
from tests.cja_mock import make_cja_mock


class TestDryRunMode:
    """Test dry-run mode functionality"""

    @pytest.fixture
    def logger(self):
        """Create a test logger"""
        return logging.getLogger("test_dry_run")

    @pytest.fixture
    def valid_config_file(self, tmp_path):
        """Create a valid config file for testing"""
        config = {
            "org_id": "test_org",
            "client_id": "test_client",
            "secret": "test_secret",
            "scopes": "openid, AdobeID, additional_info.projectedProductContext",
        }
        config_path = tmp_path / "test_config.json"
        with open(config_path, "w") as f:
            json.dump(config, f)
        return str(config_path)

    @pytest.fixture
    def invalid_config_file(self, tmp_path):
        """Create an invalid config file for testing"""
        config_path = tmp_path / "invalid_config.json"
        with open(config_path, "w") as f:
            f.write("not valid json {{{")
        return str(config_path)

    def test_dry_run_with_missing_config(self, logger):
        """Test dry-run fails gracefully with missing config file"""
        result = run_dry_run(data_views=["dv_12345"], config_file="nonexistent_config.json", logger=logger)
        assert result is False

    def test_dry_run_with_invalid_json_config(self, invalid_config_file, logger):
        """Test dry-run fails with invalid JSON config"""
        result = run_dry_run(data_views=["dv_12345"], config_file=invalid_config_file, logger=logger)
        assert result is False

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_with_api_connection_failure(self, mock_cjapy, valid_config_file, logger):
        """Test dry-run handles API connection failures"""
        # Mock CJA to raise an exception
        mock_cjapy.CJA.side_effect = ConfigurationError("API connection failed")

        result = run_dry_run(data_views=["dv_12345"], config_file=valid_config_file, logger=logger)
        assert result is False

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_key_error_content_shows_friendly_summary(self, mock_cjapy, valid_config_file, logger, capsys):
        """KeyError('content') in dry-run API probe must show friendly summary, not \"'content'\"."""
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance
        mock_cja_instance.getDataViews.side_effect = KeyError("content")

        result = run_dry_run(data_views=["dv_12345"], config_file=valid_config_file, logger=logger)

        assert result is False
        captured = capsys.readouterr()
        assert "API connection failed: empty or malformed API response" in captured.out
        assert "'content'" not in captured.out

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_success_with_valid_data_views(self, mock_cjapy, valid_config_file, logger):
        """Test dry-run succeeds with valid configuration and data views"""
        # Mock CJA instance
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance

        # Mock getDataViews to return list of available views
        mock_cja_instance.getDataViews.return_value = [
            {"id": "dv_12345", "name": "Test Data View 1"},
            {"id": "dv_67890", "name": "Test Data View 2"},
        ]

        # Mock getDataView to return valid data view info
        mock_cja_instance.getDataView.return_value = {"id": "dv_12345", "name": "Test Data View 1"}

        result = run_dry_run(data_views=["dv_12345"], config_file=valid_config_file, logger=logger)
        assert result is True

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_counts_more_than_one_hundred_data_views(self, mock_cjapy, valid_config_file, logger, capsys):
        """cjapy returns only the first 100 data views with its default limit."""
        listing = [{"id": f"dv_{n}", "name": f"View {n}"} for n in range(150)]
        cja = mock_cjapy.CJA.return_value
        cja.getDataViews.side_effect = lambda limit=100: pd.DataFrame(listing[:limit])
        cja.getDataView.return_value = {"id": "dv_1", "name": "View 1"}

        assert run_dry_run(data_views=["dv_1"], config_file=valid_config_file, logger=logger) is True
        assert "Found 150 accessible data view(s)" in capsys.readouterr().out

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_fails_with_invalid_data_view(self, mock_cjapy, valid_config_file, logger):
        """Test dry-run fails when data view is not accessible"""
        # Mock CJA instance
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance

        # Mock getDataViews
        mock_cja_instance.getDataViews.return_value = []

        # Mock getDataView to return None (not found)
        mock_cja_instance.getDataView.return_value = None

        result = run_dry_run(data_views=["dv_nonexistent"], config_file=valid_config_file, logger=logger)
        assert result is False

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_fails_for_lookup_failure_placeholder(self, mock_cjapy, valid_config_file, logger):
        """Error-shaped lookup placeholders must fail dry-run validation."""
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance
        mock_cja_instance.getDataViews.return_value = []
        mock_cja_instance.getDataView.return_value = {
            "id": "dv_12345",
            "name": "Unknown",
            "lookup_failed": True,
            "lookup_failure_reason": "exception",
        }

        result = run_dry_run(data_views=["dv_12345"], config_file=valid_config_file, logger=logger)
        assert result is False
        mock_cja_instance.getMetrics.assert_not_called()
        mock_cja_instance.getDimensions.assert_not_called()

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_fails_for_id_plus_error_lookup_payload(self, mock_cjapy, valid_config_file, logger):
        """id+error lookup payloads must fail dry-run validation."""
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance
        mock_cja_instance.getDataViews.return_value = []
        mock_cja_instance.getDataView.return_value = {"id": "dv_12345", "error": "not found"}

        result = run_dry_run(data_views=["dv_12345"], config_file=valid_config_file, logger=logger)
        assert result is False
        mock_cja_instance.getMetrics.assert_not_called()
        mock_cja_instance.getDimensions.assert_not_called()

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_partial_success(self, mock_cjapy, valid_config_file, logger):
        """Test dry-run reports partial success when some data views fail"""
        # Mock CJA instance
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance

        # Mock getDataViews
        mock_cja_instance.getDataViews.return_value = [{"id": "dv_12345", "name": "Test Data View 1"}]

        # Mock getDataView to succeed for one, fail for another
        def mock_get_data_view(dv_id):
            if dv_id == "dv_12345":
                return {"id": "dv_12345", "name": "Test Data View 1"}
            return None

        mock_cja_instance.getDataView.side_effect = mock_get_data_view

        result = run_dry_run(data_views=["dv_12345", "dv_invalid"], config_file=valid_config_file, logger=logger)
        # Should fail because not all data views are valid
        assert result is False

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_handles_api_exception_for_data_view(self, mock_cjapy, valid_config_file, logger):
        """Test dry-run handles exceptions when checking individual data views"""
        # Mock CJA instance
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance

        # Mock getDataViews
        mock_cja_instance.getDataViews.return_value = []

        # Mock getDataView to raise exception
        mock_cja_instance.getDataView.side_effect = APIError("API error")

        result = run_dry_run(data_views=["dv_12345"], config_file=valid_config_file, logger=logger)
        assert result is False

    @patch("cja_auto_sdr.generator.cjapy")
    def test_dry_run_with_none_data_views_response(self, mock_cjapy, valid_config_file, logger):
        """Test dry-run handles None response from getDataViews"""
        # Mock CJA instance
        mock_cja_instance = make_cja_mock(magic=True)
        mock_cjapy.CJA.return_value = mock_cja_instance

        # Mock getDataViews to return None
        mock_cja_instance.getDataViews.return_value = None

        # Mock getDataView to return valid data
        mock_cja_instance.getDataView.return_value = {"id": "dv_12345", "name": "Test Data View"}

        result = run_dry_run(data_views=["dv_12345"], config_file=valid_config_file, logger=logger)
        assert result is True


class TestValidateConfigFile:
    """Test config file validation"""

    @pytest.fixture
    def logger(self):
        """Create a test logger"""
        return logging.getLogger("test_config")

    def test_validate_missing_config_file(self, logger):
        """Test validation fails for missing config file"""
        result = validate_config_file("nonexistent.json", logger)
        assert result is False

    def test_validate_invalid_json(self, tmp_path, logger):
        """Test validation fails for invalid JSON"""
        config_path = tmp_path / "invalid.json"
        with open(config_path, "w") as f:
            f.write("not json")
        result = validate_config_file(str(config_path), logger)
        assert result is False

    def test_validate_valid_config(self, tmp_path, logger):
        """Test validation succeeds for valid config"""
        config = {"org_id": "test", "client_id": "test", "secret": "test", "scopes": "openid, AdobeID"}
        config_path = tmp_path / "valid.json"
        with open(config_path, "w") as f:
            json.dump(config, f)
        result = validate_config_file(str(config_path), logger)
        assert result is True

    def test_validate_config_with_missing_fields(self, tmp_path, logger):
        """Test validation fails for config with missing required fields"""
        config = {"org_id": "test"}  # Missing other required fields
        config_path = tmp_path / "partial.json"
        with open(config_path, "w") as f:
            json.dump(config, f)
        # Should fail when required fields are missing
        result = validate_config_file(str(config_path), logger)
        assert result is False


# ---------------------------------------------------------------------------
# Coverage gap tests (moved from test_small_gap_coverage.py)
# ---------------------------------------------------------------------------


def test_pipeline_dry_run_wrapper_uses_real_generator_module() -> None:
    logger = logging.getLogger("test_pipeline_dry_run_wrapper")

    with patch("cja_auto_sdr.generator.run_dry_run", return_value=True) as mock_run:
        result = pipeline_dry_run.run_dry_run(["dv_1"], "config.json", logger, profile="team-a")

    assert result is True
    mock_run.assert_called_once_with(["dv_1"], "config.json", logger, profile="team-a")


class TestDryRunCredentialResolution:
    """CFG-5/PIPE-1: dry-run step 1 uses the same resolver as real runs."""

    @staticmethod
    def _clean_env(monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        for key in ("ORG_ID", "CLIENT_ID", "SECRET", "SCOPES", "SANDBOX", "CJA_PROFILE"):
            monkeypatch.delenv(key, raising=False)

    @staticmethod
    def _run(capsys):
        logger = logging.getLogger("test_dry_run_resolution")
        with (
            patch("cja_auto_sdr.generator.configure_cjapy", return_value=(True, "x", {})),
            patch("cja_auto_sdr.generator.cjapy") as mock_cjapy,
            patch("cja_auto_sdr.generator.make_api_call_with_retry") as mock_retry,
        ):
            mock_cjapy.CJA.return_value = make_cja_mock(magic=True)
            mock_retry.side_effect = [
                [{"id": "dv_1", "name": "X"}],
                {"name": "X", "id": "dv_1"},
                [],
                [],
            ]
            run_dry_run(["dv_1"], "config.json", logger, profile=None)
        return capsys.readouterr().out

    def test_dry_run_accepts_env_credentials(self, tmp_path, monkeypatch, capsys):
        self._clean_env(monkeypatch, tmp_path)
        monkeypatch.setenv("ORG_ID", "ABCDEF0123456789ABCDEF01@AdobeOrg")
        monkeypatch.setenv("CLIENT_ID", "0123456789abcdef0123456789abcdef")
        monkeypatch.setenv("SECRET", "test-secret-not-real-0123456789ab")
        monkeypatch.setenv("SCOPES", "openid, AdobeID, additional_info.projectedProductContext")
        out = self._run(capsys)
        step1 = out.split("[2/3]")[0]
        assert "✓" in step1
        assert "Environment variables" in step1
        assert "[2/3]" in out
        assert "DRY-RUN FAILED - Fix configuration issues" not in out

    def test_dry_run_accepts_cja_profile_env(self, tmp_path, monkeypatch, capsys):
        self._clean_env(monkeypatch, tmp_path)
        pdir = tmp_path / ".cja" / "orgs" / "envprof"
        pdir.mkdir(parents=True)
        (pdir / "config.json").write_text(
            json.dumps(
                {
                    "org_id": "ABCDEF0123456789ABCDEF01@AdobeOrg",
                    "client_id": "0123456789abcdef0123456789abcdef",
                    "secret": "test-secret-not-real-0123456789ab",
                    "scopes": "openid, AdobeID, additional_info.projectedProductContext",
                },
            ),
        )
        monkeypatch.setenv("CJA_PROFILE", "envprof")
        out = self._run(capsys)
        step1 = out.split("[2/3]")[0]
        assert "✓" in step1
        assert "envprof" in step1
        assert "DRY-RUN FAILED - Fix configuration issues" not in out

    def test_dry_run_missing_profile_uses_real_resolver_wording(self, tmp_path, monkeypatch, capsys):
        self._clean_env(monkeypatch, tmp_path)
        monkeypatch.setenv("CJA_HOME", str(tmp_path / "cjahome"))
        result = run_dry_run(["dv_1"], "config.json", logging.getLogger("test_dry_run_ghost"), profile="ghost")
        assert result is False
        assert "✗ Profile 'ghost' not found" in capsys.readouterr().out

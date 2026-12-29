"""Tests for cja_auto_sdr.api.client — targeting uncovered lines.

Covers:
- .env read as its own source: it is never loaded into the environment
- _config_from_env direct configure + stale cleanup paths
- configure_cjapy default logger creation (lines 96-97)
- configure_cjapy unknown source format fallback (line 132)
- configure_cjapy ProfileNotFoundError/ProfileConfigError handling (lines 139-141)
- initialize_cja CredentialSourceError with details (line 194)
- initialize_cja FileNotFoundError handler (lines 240-246)
- initialize_cja generic Exception handler (lines 273-287)
"""

import json
import logging
import os
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cja_auto_sdr.api.client as _client_module
from cja_auto_sdr.api.client import (
    _cleanup_stale_temp_configs,
    _config_from_env,
    _describe_unexpected_probe_payload,
    _normalize_dataview_listing_payload,
    _normalize_dataview_listing_payload_or_raise,
    configure_cjapy,
    initialize_cja,
)
from cja_auto_sdr.core.exceptions import (
    APIError,
    CredentialSourceError,
    ProfileConfigError,
    ProfileNotFoundError,
)
from tests.cja_mock import make_cja_mock


@pytest.fixture(autouse=True)
def _reset_temp_cleanup_guard():
    """Reset temp-cleanup scheduling state between tests."""
    _client_module._temp_cleanup_next_check_monotonic = 0.0


@pytest.fixture
def mock_logger():
    """Create a mock logger."""
    logger = Mock(spec=logging.Logger)
    logger.info = Mock()
    logger.debug = Mock()
    logger.warning = Mock()
    logger.error = Mock()
    logger.critical = Mock()
    logger.exception = Mock()
    return logger


@pytest.fixture
def mock_config_file(tmp_path):
    """Create a temporary valid config file."""
    config_data = {
        "org_id": "test_org@AdobeOrg",
        "client_id": "test_client_id",
        "secret": "test_secret",
        "scopes": "openid, AdobeID",
    }
    config_file = tmp_path / "test_config.json"
    config_file.write_text(json.dumps(config_data))
    return str(config_file)


# ==================== .env as a source of its own ====================


class TestDotenvIsNotLoaded:
    """configure_cjapy reads .env as a source and never puts its values into the environment."""

    @pytest.fixture
    def work(self, tmp_path, monkeypatch, clean_env):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.chdir(tmp_path)
        return tmp_path

    def test_a_dotenv_credential_is_used_and_not_loaded(self, work, mock_logger):
        (work / ".env").write_text(
            f"ORG_ID=env@AdobeOrg\nCLIENT_ID={'a' * 32}\nSECRET={'b' * 32}\nSCOPES=openid\nLOG_LEVEL=DEBUG\n"
        )
        with patch.object(_client_module.cjapy, "configure"):
            success, source, credentials = configure_cjapy(logger=mock_logger)

        assert success is True
        assert source == f".env file: {(work / '.env').resolve()}"
        assert credentials["org_id"] == "env@AdobeOrg"
        for name in ("ORG_ID", "SECRET", "LOG_LEVEL"):
            assert name not in os.environ

    def test_python_dotenv_not_installed_skips_the_file(self, work, mock_logger):
        (work / ".env").write_text("ORG_ID=env@AdobeOrg\n")
        (work / "config.json").write_text(
            json.dumps({"org_id": "cfg@AdobeOrg", "client_id": "a" * 32, "secret": "b" * 32, "scopes": "openid"})
        )
        with patch.dict("sys.modules", {"dotenv": None}), patch.object(_client_module.cjapy, "configure"):
            success, source, _credentials = configure_cjapy(logger=mock_logger)

        assert success is True
        assert source.startswith("Config file: ")

    @pytest.mark.parametrize("error", [OSError("Permission denied"), RuntimeError("internal dotenv failure")])
    def test_a_failure_of_python_dotenv_is_not_fatal(self, work, error):
        from cja_auto_sdr.core.credentials import read_dotenv_source

        (work / ".env").write_text("ORG_ID=env@AdobeOrg\n")
        with patch("dotenv.dotenv_values", side_effect=error):
            found = read_dotenv_source(work / ".env")

        assert found.credentials == {}
        assert found.error.startswith("cannot be read (")


class TestDataviewListingPayloadHelpers:
    """Helpers should normalize real listings and describe error dicts coherently."""

    def test_normalize_dataview_listing_payload_converts_tuple(self):
        assert _normalize_dataview_listing_payload(({"id": "dv_1"}, {"id": "dv_2"})) == [
            {"id": "dv_1"},
            {"id": "dv_2"},
        ]

    def test_normalize_dataview_listing_payload_treats_none_as_empty(self):
        """A None payload (no data views returned) normalizes to an empty list, not None."""
        assert _normalize_dataview_listing_payload(None) == []

    def test_normalize_dataview_listing_payload_rejects_error_dict(self):
        assert _normalize_dataview_listing_payload({"statusCode": 500, "message": "backend timeout"}) is None

    def test_normalize_dataview_listing_payload_or_raise_surfaces_api_error(self):
        with pytest.raises(APIError, match="Unexpected getDataViews\\(\\) payload"):
            _normalize_dataview_listing_payload_or_raise(
                {"statusCode": 503, "message": "backend timeout"},
                operation="getDataViews (test)",
            )

    def test_describe_unexpected_probe_payload_reads_nested_error_status(self):
        detail = _describe_unexpected_probe_payload({"error": {"statusCode": 500, "message": "backend timeout"}})
        assert "statusCode=500" in detail
        assert "backend timeout" in detail


# ==================== _config_from_env direct configure + stale cleanup ====================


class TestConfigFromEnvCleanup:
    """Tests for in-memory configuration and stale temp-file cleanup."""

    @patch("cja_auto_sdr.api.client.cjapy")
    def test_configures_cjapy_directly(self, mock_cjapy, mock_logger):
        """Direct configuration should normalize spaced scopes before cjapy.configure."""
        credentials = {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y", "scopes": "openid, AdobeID"}
        expected_secret = credentials["secret"]
        _config_from_env(credentials, mock_logger)

        mock_cjapy.configure.assert_called_once_with(
            org_id="test@AdobeOrg",
            client_id="x",
            secret=expected_secret,
            scopes="openid,AdobeID",
        )

    @patch("cja_auto_sdr.api.client.cjapy")
    def test_configures_cjapy_with_list_valued_scopes(self, mock_cjapy, mock_logger):
        """List-valued scopes from profile/config JSON should be adapted for cjapy.configure."""
        credentials = {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y", "scopes": ["openid", "AdobeID"]}
        expected_secret = credentials["secret"]

        _config_from_env(credentials, mock_logger)

        mock_cjapy.configure.assert_called_once_with(
            org_id="test@AdobeOrg",
            client_id="x",
            secret=expected_secret,
            scopes="openid,AdobeID",
        )

    @patch("cja_auto_sdr.api.client.cjapy")
    @patch("cja_auto_sdr.api.client.tempfile.gettempdir")
    def test_stale_temp_configs_removed_during_config(self, mock_gettempdir, mock_cjapy, mock_logger, tmp_path):
        """Old temp credential files from prior versions should be cleaned up."""
        mock_gettempdir.return_value = str(tmp_path)
        credentials = {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"}
        stale_file = tmp_path / "cja_env_config_stale.json"
        stale_file.write_text("{}", encoding="utf-8")
        os.utime(stale_file, (time.time() - 7200, time.time() - 7200))

        _config_from_env(credentials, mock_logger)

        assert not stale_file.exists()
        mock_logger.debug.assert_any_call("Removed %s stale temp credential file(s) from previous runs", 1)

    @patch("cja_auto_sdr.api.client.cjapy")
    @patch("cja_auto_sdr.api.client.tempfile.gettempdir")
    def test_legacy_profile_temp_configs_removed_during_config(
        self,
        mock_gettempdir,
        mock_cjapy,
        mock_logger,
        tmp_path,
    ):
        """Profile-test temp files left behind by older releases should also be cleaned up."""
        mock_gettempdir.return_value = str(tmp_path)
        credentials = {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"}
        stale_file = tmp_path / "cja_profile_test_stale.json"
        stale_file.write_text("{}", encoding="utf-8")
        os.utime(stale_file, (time.time() - 7200, time.time() - 7200))

        _config_from_env(credentials, mock_logger)

        assert not stale_file.exists()
        mock_logger.debug.assert_any_call("Removed %s stale temp credential file(s) from previous runs", 1)

    @patch("cja_auto_sdr.api.client.cjapy")
    @patch("cja_auto_sdr.api.client.tempfile.gettempdir")
    def test_recent_temp_configs_are_kept(self, mock_gettempdir, mock_cjapy, mock_logger, tmp_path):
        """Recent temp files should be left untouched to avoid racing live older processes."""
        mock_gettempdir.return_value = str(tmp_path)
        credentials = {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"}
        recent_file = tmp_path / "cja_env_config_recent.json"
        recent_file.write_text("{}", encoding="utf-8")

        _config_from_env(credentials, mock_logger)

        assert recent_file.exists()

    @patch("cja_auto_sdr.api.client.cjapy")
    @patch("cja_auto_sdr.api.client._cleanup_stale_temp_configs")
    def test_stale_cleanup_is_throttled_until_due(self, mock_cleanup, mock_cjapy, mock_logger):
        """The temp-directory scan should only rerun once the scheduled recheck time arrives."""
        credentials = {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"}
        mock_cleanup.side_effect = [30.0, 30.0]

        with patch("cja_auto_sdr.api.client.time.monotonic", side_effect=[100.0, 110.0, 131.0]):
            _config_from_env(credentials, mock_logger)
            _config_from_env(credentials, mock_logger)
            _config_from_env(credentials, mock_logger)

        assert mock_cjapy.configure.call_count == 3
        assert mock_cleanup.call_count == 2
        mock_cleanup.assert_any_call(mock_logger)

    @patch("cja_auto_sdr.api.client.cjapy")
    @patch("cja_auto_sdr.api.client.tempfile.gettempdir")
    def test_recent_temp_configs_are_removed_after_scheduled_recheck(
        self,
        mock_gettempdir,
        mock_cjapy,
        mock_logger,
        tmp_path,
    ):
        """Legacy temp files skipped while recent should be deleted once they later become stale."""
        mock_gettempdir.return_value = str(tmp_path)
        credentials = {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"}
        recent_file = tmp_path / "cja_env_config_recent.json"
        current_times = {"wall": 10_000.0, "mono": 100.0}
        recent_file.write_text("{}", encoding="utf-8")
        os.utime(
            recent_file,
            (
                current_times["wall"] - (_client_module._LEGACY_TEMP_CONFIG_MAX_AGE_SECONDS - 10.0),
                current_times["wall"] - (_client_module._LEGACY_TEMP_CONFIG_MAX_AGE_SECONDS - 10.0),
            ),
        )

        with (
            patch("cja_auto_sdr.api.client.time.time", side_effect=lambda: current_times["wall"]),
            patch("cja_auto_sdr.api.client.time.monotonic", side_effect=lambda: current_times["mono"]),
        ):
            _config_from_env(credentials, mock_logger)
            assert recent_file.exists()

            current_times["wall"] += 5.0
            current_times["mono"] += 5.0
            _config_from_env(credentials, mock_logger)
            assert recent_file.exists()

            current_times["wall"] += 6.0
            current_times["mono"] += 6.0
            _config_from_env(credentials, mock_logger)

        assert not recent_file.exists()
        assert mock_cjapy.configure.call_count == 3

    @patch("cja_auto_sdr.api.client.tempfile.gettempdir")
    def test_cleanup_returns_immediately_when_glob_raises_oserror(self, mock_gettempdir, mock_logger, tmp_path):
        """A failed temp-directory scan logs and reschedules an immediate recheck (0.0)."""
        mock_gettempdir.return_value = str(tmp_path)

        with patch("cja_auto_sdr.api.client.Path.glob", side_effect=OSError("scan failed")):
            next_scan_in = _cleanup_stale_temp_configs(mock_logger)

        assert next_scan_in == 0.0
        calls = [str(c) for c in mock_logger.debug.call_args_list]
        assert any("Failed to scan temp directory for stale config files" in c for c in calls)

    @patch("cja_auto_sdr.api.client.tempfile.gettempdir")
    def test_cleanup_skips_candidate_when_stat_raises_oserror(self, mock_gettempdir, mock_logger, tmp_path):
        """A candidate whose stat() fails is skipped without aborting the scan."""
        mock_gettempdir.return_value = str(tmp_path)
        candidate = tmp_path / "cja_env_config_stat_fail.json"
        candidate.write_text("{}", encoding="utf-8")

        real_stat = Path.stat

        def stat_failing_for_candidate(self, *args, **kwargs):
            # Fail only for the candidate; the temp-directory scan itself needs a real stat().
            if self == candidate:
                raise OSError("stat failed")
            return real_stat(self, *args, **kwargs)

        with patch("cja_auto_sdr.api.client.Path.stat", autospec=True, side_effect=stat_failing_for_candidate):
            next_scan_in = _cleanup_stale_temp_configs(mock_logger)

        # No file removed (stat failed), and the candidate is left in place.
        assert candidate.exists()
        # Falls through to the default full-interval schedule.
        assert next_scan_in == _client_module._LEGACY_TEMP_CONFIG_MAX_AGE_SECONDS

    @patch("cja_auto_sdr.api.client.tempfile.gettempdir")
    def test_cleanup_reschedules_immediate_when_unlink_raises_oserror(self, mock_gettempdir, mock_logger, tmp_path):
        """A stale file that cannot be unlinked triggers an immediate recheck (retry path)."""
        mock_gettempdir.return_value = str(tmp_path)
        stale_file = tmp_path / "cja_env_config_unlink_fail.json"
        stale_file.write_text("{}", encoding="utf-8")
        os.utime(stale_file, (time.time() - 7200, time.time() - 7200))

        with patch("cja_auto_sdr.api.client.Path.unlink", side_effect=OSError("unlink failed")):
            next_scan_in = _cleanup_stale_temp_configs(mock_logger)

        # File still present because unlink failed, and retry is scheduled immediately.
        assert stale_file.exists()
        assert next_scan_in == 0.0


# ==================== configure_cjapy default logger (lines 96-97) ====================


class TestConfigureCjapyDefaultLogger:
    """Tests for configure_cjapy when no logger is provided."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    def test_creates_default_logger_when_none(self, mock_cjapy, mock_resolver_class):
        """configure_cjapy with logger=None should create its own logger."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "config:test.json",
        )
        mock_resolver_class.return_value = mock_resolver

        # Call without providing a logger
        success, _source, creds = configure_cjapy(logger=None, config_file="test.json")

        assert success is True
        assert creds is not None


# ==================== configure_cjapy unknown source format (line 132) ====================


class TestConfigureCjapyUnknownSource:
    """Tests for configure_cjapy when source has an unrecognized format."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    def test_unknown_source_format_used_as_is(self, mock_cjapy, mock_resolver_class, mock_logger):
        """When source is not profile:*, environment, or config:*, use raw string."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "custom_source_unknown",
        )
        mock_resolver_class.return_value = mock_resolver

        # "custom_source_unknown" does not start with "profile:", "config:", or equal "environment"
        # so the generic else branch still configures via _config_from_env, and display_source falls through to line 132
        success, display_source, _creds = configure_cjapy(logger=mock_logger)

        assert success is True
        assert display_source == "custom_source_unknown"


# ==================== configure_cjapy ProfileNotFoundError / ProfileConfigError (lines 139-141) ====================


class TestConfigureCjapyProfileErrors:
    """Tests for configure_cjapy handling of profile-specific exceptions."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    def test_profile_not_found_error(self, mock_resolver_class, mock_logger):
        """ProfileNotFoundError is caught and returns failure tuple."""
        mock_resolver = Mock()
        mock_resolver.resolve.side_effect = ProfileNotFoundError("Profile 'missing' not found", profile_name="missing")
        mock_resolver_class.return_value = mock_resolver

        success, source, creds = configure_cjapy(profile="missing", logger=mock_logger)

        assert success is False
        assert "Profile error" in source
        assert creds is None
        mock_logger.error.assert_called()

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    def test_profile_config_error(self, mock_resolver_class, mock_logger):
        """ProfileConfigError is caught and returns failure tuple."""
        mock_resolver = Mock()
        mock_resolver.resolve.side_effect = ProfileConfigError("Invalid JSON in profile config", profile_name="broken")
        mock_resolver_class.return_value = mock_resolver

        success, source, creds = configure_cjapy(profile="broken", logger=mock_logger)

        assert success is False
        assert "Profile error" in source
        assert creds is None
        mock_logger.error.assert_called()

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    def test_credential_source_error(self, mock_resolver_class, mock_logger):
        """CredentialSourceError is caught and returns failure tuple."""
        mock_resolver = Mock()
        mock_resolver.resolve.side_effect = CredentialSourceError(
            "No valid credentials found",
            source="all",
            reason="All sources failed",
        )
        mock_resolver_class.return_value = mock_resolver

        success, _source, creds = configure_cjapy(logger=mock_logger)

        assert success is False
        assert creds is None
        # The resolver prints "Error [code]: ..." and the caller reports the text, so this is a debug record.
        mock_logger.debug.assert_called()
        mock_logger.error.assert_not_called()


# ==================== initialize_cja CredentialSourceError with details (line 194) ====================


class TestInitializeCjaCredentialDetails:
    """Tests for initialize_cja when CredentialSourceError has details."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    def test_credential_error_with_details_logs_details(self, mock_resolver_class, mock_logger, mock_config_file):
        """When CredentialSourceError has .details, it should be logged (line 194)."""
        mock_resolver = Mock()
        error = CredentialSourceError(
            "No valid credentials found",
            source="all",
            reason="Config validation failed",
            details="Hint: Try setting ORG_ID, CLIENT_ID, SECRET, SCOPES environment variables",
        )
        mock_resolver.resolve.side_effect = error
        mock_resolver_class.return_value = mock_resolver

        result = initialize_cja(mock_config_file, mock_logger)

        assert result is None
        # Check that the details string was logged via critical
        critical_calls = [str(c) for c in mock_logger.critical.call_args_list]
        assert any("Hint: Try setting" in c for c in critical_calls), f"Expected details logged, got: {critical_calls}"

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    def test_credential_error_without_details_skips_details_line(
        self,
        mock_resolver_class,
        mock_logger,
        mock_config_file,
    ):
        """When CredentialSourceError has no .details, the details line is skipped."""
        mock_resolver = Mock()
        error = CredentialSourceError(
            "No credentials",
            source="all",
            reason="Nothing found",
            # details=None by default
        )
        mock_resolver.resolve.side_effect = error
        mock_resolver_class.return_value = mock_resolver

        result = initialize_cja(mock_config_file, mock_logger)

        assert result is None
        # The details attribute should be None/falsy, so the if e.details branch (line 194) is skipped
        assert error.details is None


# ==================== initialize_cja FileNotFoundError (lines 240-246) ====================


class TestInitializeCjaFileNotFound:
    """Tests for initialize_cja FileNotFoundError handler."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    def test_file_not_found_during_import_config(self, mock_cjapy, mock_resolver_class, mock_logger, mock_config_file):
        """FileNotFoundError from cjapy.importConfigFile triggers lines 240-246."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            f"config:{Path(mock_config_file).name}",
        )
        mock_resolver_class.return_value = mock_resolver

        mock_cjapy.configure.side_effect = FileNotFoundError("No such file: config.json")

        result = initialize_cja(mock_config_file, mock_logger)

        assert result is None
        critical_calls = [str(c) for c in mock_logger.critical.call_args_list]
        assert any("CONFIGURATION FILE ERROR" in c for c in critical_calls)
        assert any("Config file not found" in c for c in critical_calls)
        assert any("Current working directory" in c for c in critical_calls)

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    def test_file_not_found_during_cja_creation(self, mock_cjapy, mock_resolver_class, mock_logger, mock_config_file):
        """FileNotFoundError from CJA() also triggers the handler."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            f"config:{Path(mock_config_file).name}",
        )
        mock_resolver_class.return_value = mock_resolver

        mock_cjapy.CJA.side_effect = FileNotFoundError("Missing dependency file")

        result = initialize_cja(mock_config_file, mock_logger)

        assert result is None
        critical_calls = [str(c) for c in mock_logger.critical.call_args_list]
        assert any("CONFIGURATION FILE ERROR" in c for c in critical_calls)


# ==================== initialize_cja generic Exception (lines 273-287) ====================


class TestInitializeCjaGenericException:
    """Tests for initialize_cja catching unexpected Exception types."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    def test_unexpected_runtime_error(self, mock_cjapy, mock_resolver_class, mock_logger, mock_config_file):
        """RuntimeError triggers the generic Exception handler (lines 273-287)."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            f"config:{Path(mock_config_file).name}",
        )
        mock_resolver_class.return_value = mock_resolver

        mock_cjapy.importConfigFile.return_value = None
        mock_cjapy.CJA.side_effect = RuntimeError("Unexpected internal error")

        result = initialize_cja(mock_config_file, mock_logger)

        assert result is None
        critical_calls = [str(c) for c in mock_logger.critical.call_args_list]
        assert any("CJA INITIALIZATION FAILED" in c for c in critical_calls)
        assert any("Unexpected error" in c for c in critical_calls)
        assert any("RuntimeError" in c for c in critical_calls)
        # Should also log troubleshooting steps
        assert any("Troubleshooting steps" in c for c in critical_calls)
        assert any("Verify your configuration" in c for c in critical_calls)
        assert any("cjapy library is up to date" in c for c in critical_calls)
        # logger.exception should be called for the full traceback
        mock_logger.exception.assert_called_once()

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    def test_unexpected_value_error(self, mock_cjapy, mock_resolver_class, mock_logger, mock_config_file):
        """ValueError triggers the generic Exception handler."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "environment",
        )
        mock_resolver_class.return_value = mock_resolver

        mock_cjapy.CJA.side_effect = ValueError("Bad credential format")

        result = initialize_cja(mock_config_file, mock_logger)

        assert result is None
        critical_calls = [str(c) for c in mock_logger.critical.call_args_list]
        assert any("CJA INITIALIZATION FAILED" in c for c in critical_calls)
        assert any("ValueError" in c for c in critical_calls)

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    @patch("cja_auto_sdr.api.client.make_api_call_with_retry")
    def test_unexpected_error_during_api_test(
        self,
        mock_api_call,
        mock_cjapy,
        mock_resolver_class,
        mock_logger,
        mock_config_file,
    ):
        """Generic exception during post-CJA-creation flow triggers handler."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            f"config:{Path(mock_config_file).name}",
        )
        mock_resolver_class.return_value = mock_resolver

        mock_cjapy.CJA.return_value = make_cja_mock()
        # make_api_call_with_retry raises a TypeError — not caught by inner try/except
        # because it IS caught by inner except Exception. So let's make CJA() succeed
        # but the next step outside the inner try fails.
        # Actually, looking at the code: the inner try (line 221) catches Exception,
        # so to reach line 273, we need an error OUTSIDE that inner try.
        # Let's raise an error from cjapy.importConfigFile that is not
        # FileNotFoundError, ImportError, AttributeError, or PermissionError.
        mock_cjapy.configure.side_effect = ConnectionError("Network down")

        result = initialize_cja(mock_config_file, mock_logger)

        assert result is None
        critical_calls = [str(c) for c in mock_logger.critical.call_args_list]
        assert any("CJA INITIALIZATION FAILED" in c for c in critical_calls)
        assert any("ConnectionError" in c for c in critical_calls)


# ==================== configure_cjapy profile source display ====================


class TestConfigureCjapySourceDisplay:
    """Tests for configure_cjapy source formatting in display_source."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client._config_from_env")
    def test_profile_source_display(self, mock_config_env, mock_resolver_class, mock_logger):
        """Profile source is formatted as 'Profile: <name>'."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "profile:production",
        )
        mock_resolver_class.return_value = mock_resolver

        success, display_source, _ = configure_cjapy(profile="production", logger=mock_logger)

        assert success is True
        assert display_source == "Profile: production"

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client.cjapy")
    def test_config_file_source_display(self, mock_cjapy, mock_resolver_class, mock_logger, tmp_path):
        """Config file source shows resolved path."""
        config_path = tmp_path / "my_config.json"
        config_path.write_text(json.dumps({"org_id": "x", "client_id": "y", "secret": "z"}))

        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "x", "client_id": "y", "secret": "z"},
            "config:my_config.json",
        )
        mock_resolver_class.return_value = mock_resolver

        success, display_source, _ = configure_cjapy(config_file=str(config_path), logger=mock_logger)

        assert success is True
        assert display_source.startswith("Config file: ")
        # Should contain the resolved path
        assert "my_config.json" in display_source

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client._config_from_env")
    def test_environment_source_display(self, mock_config_env, mock_resolver_class, mock_logger):
        """Environment source is formatted as 'Environment variables'."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "environment",
        )
        mock_resolver_class.return_value = mock_resolver

        success, display_source, _ = configure_cjapy(logger=mock_logger)

        assert success is True
        assert display_source == "Environment variables"


# ==================== configure_cjapy CJA_PROFILE from env ====================


class TestConfigureCjapyEnvProfileResolution:
    """Tests for configure_cjapy resolving CJA_PROFILE from environment."""

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client._config_from_env")
    def test_whitespace_only_profile_ignored(self, mock_config_env, mock_resolver_class, mock_logger):
        """A profile argument of only whitespace is treated as None."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "environment",
        )
        mock_resolver_class.return_value = mock_resolver

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CJA_PROFILE", None)
            success, _, _ = configure_cjapy(profile="   ", logger=mock_logger)

        assert success is True
        # profile should resolve to None since it's whitespace-only
        mock_resolver.resolve.assert_called_once_with(profile=None, config_file="config.json")

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client._config_from_env")
    def test_cja_profile_env_var_whitespace_ignored(
        self,
        mock_config_env,
        mock_resolver_class,
        mock_logger,
    ):
        """CJA_PROFILE env var with only whitespace is treated as not set."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "environment",
        )
        mock_resolver_class.return_value = mock_resolver

        with patch.dict(os.environ, {"CJA_PROFILE": "   "}, clear=False):
            success, _, _ = configure_cjapy(profile=None, logger=mock_logger)

        assert success is True
        mock_resolver.resolve.assert_called_once_with(profile=None, config_file="config.json")

    @patch("cja_auto_sdr.api.client.CredentialResolver")
    @patch("cja_auto_sdr.api.client._config_from_env")
    def test_cja_profile_env_var_used_when_no_cli_profile(
        self,
        mock_config_env,
        mock_resolver_class,
        mock_logger,
    ):
        """CJA_PROFILE env var is used when profile argument is None."""
        mock_resolver = Mock()
        mock_resolver.resolve.return_value = (
            {"org_id": "test@AdobeOrg", "client_id": "x", "secret": "y"},
            "profile:env-profile",
        )
        mock_resolver_class.return_value = mock_resolver

        with patch.dict(os.environ, {"CJA_PROFILE": "env-profile"}, clear=False):
            success, display_source, _ = configure_cjapy(profile=None, logger=mock_logger)

        assert success is True
        assert display_source == "Profile: env-profile"
        mock_resolver.resolve.assert_called_once_with(profile="env-profile", config_file="config.json")


class TestListDataViews:
    """list_data_views() asks for large pages, and cjapy reads all of them."""

    def test_requests_one_large_page_and_returns_payload_unchanged(self):
        from cja_auto_sdr.api.dataview_listing import list_data_views
        from cja_auto_sdr.core.constants import DATA_VIEW_LIST_LIMIT

        cja = make_cja_mock()
        rows = [{"id": "dv_1"}, {"id": "dv_2"}]
        cja.getDataViews.return_value = rows

        assert list_data_views(cja) is rows
        cja.getDataViews.assert_called_once_with(limit=DATA_VIEW_LIST_LIMIT)

    def test_reads_every_page(self):
        """The installed cjapy must read further pages, because the tool has no warning for a cut list."""
        import cjapy

        pages = [
            {"content": [{"id": "dv_1"}], "lastPage": False, "last": False, "totalPages": 2},
            {"content": [{"id": "dv_2"}], "lastPage": True, "last": True, "totalPages": 2},
        ]
        from cja_auto_sdr.api.dataview_listing import list_data_views

        cja = object.__new__(cjapy.CJA)
        cja.connector = MagicMock()
        cja.connector.getData.side_effect = pages
        cja.endpoint = "https://api.invalid"
        cja.loggingEnabled = False

        assert list(list_data_views(cja)["id"]) == ["dv_1", "dv_2"]

    def test_source_lists_data_views_only_through_the_helper(self):
        """Every getDataViews() call in src/ must pass limit, or a large organization needs many requests."""
        import ast

        src_root = Path(__file__).resolve().parents[1] / "src" / "cja_auto_sdr"
        offenders = []
        for path in sorted(src_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "getDataViews"
                    and not any(keyword.arg == "limit" for keyword in node.keywords)
                ):
                    offenders.append(f"{path.relative_to(src_root)}:{node.lineno}")
        assert offenders == []


class TestTimeLimits:
    """cjapy sets no timeout, so an answer that never comes would hang the run."""

    @pytest.fixture(autouse=True)
    def _limited(self, monkeypatch):
        import cjapy
        import requests

        from cja_auto_sdr.api.time_limits import limit_cjapy_requests

        monkeypatch.setattr(cjapy.connector, "requests", requests)
        limit_cjapy_requests()
        self.connector = cjapy.connector

    def test_the_session_of_cjapy_has_a_limit(self, monkeypatch):
        import requests

        seen = []
        monkeypatch.setattr(
            requests.Session, "send", lambda _self, _request, **options: seen.append(options["timeout"])
        )
        session = self.connector.requests.Session()
        request = requests.Request("GET", "https://api.invalid").prepare()

        session.send(request)
        session.send(request, timeout=None)
        session.send(request, timeout=3)

        assert seen == [(30.0, 120.0), (30.0, 120.0), 3]

    def test_the_token_request_has_a_limit(self, monkeypatch):
        import requests

        post = Mock()
        monkeypatch.setattr(requests, "post", post)

        self.connector.requests.post("https://ims.invalid", data={})

        assert post.call_args.kwargs["timeout"] == (30.0, 120.0)

    def test_a_second_call_changes_nothing(self):
        from cja_auto_sdr.api.time_limits import limit_cjapy_requests

        before = self.connector.requests
        limit_cjapy_requests()

        assert self.connector.requests is before

    def test_the_installed_cjapy_builds_its_session_from_this_name(self):
        connector = object.__new__(self.connector.AdobeRequest)
        connector.header, connector.proxies = {}, None

        session = connector._build_session(3)

        assert isinstance(session, self.connector.requests.Session)

    def test_every_configuration_sets_the_limit(self, monkeypatch):
        """cjapy.configure() has one caller, and that caller sets the limit first."""
        calls = []
        monkeypatch.setattr(_client_module, "limit_cjapy_requests", lambda: calls.append("limit"))
        monkeypatch.setattr(_client_module.cjapy, "configure", lambda **_kwargs: calls.append("configure"))

        _client_module._config_from_env(
            {"org_id": "x@AdobeOrg", "client_id": "a", "secret": "b", "scopes": "openid"}, logging.getLogger("t")
        )

        assert calls == ["limit", "configure"]

"""CJA client initialization for CJA Auto SDR."""

from __future__ import annotations

import logging
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

import cjapy

from cja_auto_sdr.api.resilience import _extract_http_status_code_from_result, make_api_call_with_retry
from cja_auto_sdr.api.time_limits import limit_cjapy_requests
from cja_auto_sdr.core.constants import BANNER_WIDTH
from cja_auto_sdr.core.credentials import (
    CredentialResolver,
    normalize_credential_value,
    normalize_scopes_value,
)
from cja_auto_sdr.core.error_policies import RECOVERABLE_CONNECTION_TEST_EXCEPTIONS
from cja_auto_sdr.core.exceptions import (
    APIError,
    CredentialSourceError,
    ProfileConfigError,
    ProfileNotFoundError,
    error_text,
)

if TYPE_CHECKING:
    from cja_auto_sdr.core.api_types import DataViewPayload
    from cja_auto_sdr.core.logging import AnyLogger

_LEGACY_TEMP_CONFIG_PREFIXES = ("cja_env_config_", "cja_profile_test_")
_LEGACY_TEMP_CONFIG_SUFFIX = ".json"
_LEGACY_TEMP_CONFIG_MAX_AGE_SECONDS = 3600.0
_temp_cleanup_next_check_monotonic = 0.0
CredentialConfigValue = str | Sequence[str] | None


def _cleanup_stale_temp_configs(logger: AnyLogger) -> float:
    """Remove leftover temp credential files from older releases.

    Returns the number of seconds to wait before the next cleanup scan.
    """
    temp_dir = Path(tempfile.gettempdir())
    now = time.time()  # noqa: TID251 - compared with a file time
    next_scan_in = _LEGACY_TEMP_CONFIG_MAX_AGE_SECONDS
    retry_immediately = False

    try:
        candidates: set[Path] = set()
        for prefix in _LEGACY_TEMP_CONFIG_PREFIXES:
            candidates.update(temp_dir.glob(f"{prefix}*{_LEGACY_TEMP_CONFIG_SUFFIX}"))
    except OSError as e:
        logger.debug("Failed to scan temp directory for stale config files: %s", e)
        return 0.0

    removed = 0
    for candidate in sorted(candidates):
        try:
            age_seconds = now - candidate.stat().st_mtime
        except OSError:  # noqa: S112 - the file is gone, so there is nothing to clean
            continue
        if age_seconds < _LEGACY_TEMP_CONFIG_MAX_AGE_SECONDS:
            next_scan_in = min(next_scan_in, _LEGACY_TEMP_CONFIG_MAX_AGE_SECONDS - age_seconds)
            continue
        try:
            candidate.unlink()
        except OSError:
            retry_immediately = True
            continue
        removed += 1

    if removed:
        logger.debug("Removed %s stale temp credential file(s) from previous runs", removed)
    if retry_immediately:
        return 0.0
    return max(0.0, next_scan_in)


def _build_cjapy_config_kwargs(credentials: Mapping[str, CredentialConfigValue]) -> dict[str, str | None]:
    """Normalize credential payloads to the string contract expected by ``cjapy.configure``."""
    scopes = normalize_scopes_value(credentials.get("scopes"), compact=True)
    return {
        "org_id": normalize_credential_value(credentials.get("org_id")) or None,
        "client_id": normalize_credential_value(credentials.get("client_id")) or None,
        "secret": normalize_credential_value(credentials.get("secret")) or None,
        "scopes": scopes or None,
    }


def _temp_cleanup_due(now: float) -> bool:
    """Return True when the next scan for stale temp config files is due."""
    return now >= _temp_cleanup_next_check_monotonic


def _config_from_env(credentials: dict[str, str], logger: AnyLogger) -> None:
    """
    Configure cjapy directly from in-memory OAuth credentials.

    Older releases wrote environment/profile credentials to temporary JSON
    files for ``cjapy.importConfigFile``. ``cjapy`` also supports direct
    programmatic configuration, so use that path instead and opportunistically
    clean up stale temp files left behind by previous versions.

    Args:
        credentials: Dictionary of credentials from environment
        logger: Logger instance
    """
    global _temp_cleanup_next_check_monotonic  # noqa: PLW0603
    now = time.monotonic()
    if _temp_cleanup_due(now):
        next_scan_in = _cleanup_stale_temp_configs(logger)
        _temp_cleanup_next_check_monotonic = now + max(0.0, next_scan_in)
    limit_cjapy_requests()
    cjapy.configure(**_build_cjapy_config_kwargs(credentials))
    logger.debug("Configured cjapy directly from in-memory credentials")


def configure_cjapy(
    profile: str | None = None,
    config_file: str = "config.json",
    logger: AnyLogger | None = None,
) -> tuple[bool, str, dict[str, str] | None]:
    """
    Configure cjapy with the credential that the lookup finds.

    The order is --profile or --config-file, then CJA_PROFILE, then the environment
    variables, then .env in the working folder, then the default config file.

    This is a lightweight configuration function that sets up cjapy credentials
    without creating a CJA instance. Use this for commands that need credential
    configuration but manage their own CJA lifecycle.

    Uses CredentialResolver internally to resolve credentials following the
    standard priority order.

    Args:
        profile: Optional profile name to use for credentials
        config_file: Path to fallback config file
        logger: Optional logger instance

    Returns:
        Tuple of (success, source_description, credentials_dict)
        - success: True if cjapy was configured successfully
        - source_description: Description of credential source used
        - credentials_dict: The credentials that were used (for display purposes)
    """
    if logger is None:
        logger = logging.getLogger(__name__)
        logger.setLevel(logging.WARNING)

    try:
        # Imported lazily: core.profiles imports this module at load time.
        from cja_auto_sdr.core.profiles import resolve_active_profile

        active_profile = resolve_active_profile(profile)

        # Use CredentialResolver for unified credential resolution
        resolver = CredentialResolver(logger)
        credentials, source = resolver.resolve(profile=active_profile, config_file=config_file)

        # Configure cjapy with the resolved credentials
        # Source format from resolver: "profile:name", "environment", "dotenv", "config:filename"
        # Every source goes through the direct
        # in-memory path so cjapy receives the same normalized values the resolver validated.
        _config_from_env(credentials, logger)

        # Format source for display (convert resolver format to user-friendly format)
        if source.startswith("profile:"):
            display_source = f"Profile: {source.split(':', 1)[1]}"
        elif source == "environment":
            display_source = "Environment variables"
        elif source == "dotenv":
            display_source = f".env file: {Path('.env').resolve()}"
        elif source.startswith("config:"):
            display_source = f"Config file: {Path(config_file).resolve()}"
        else:
            display_source = source

        return True, display_source, credentials

    except CredentialSourceError as e:
        # The resolver already printed the line "Error [code]: message" on stderr, and the
        # caller reports the returned text. A debug record keeps the detail for the log file.
        logger.debug("Credential error: %s", e)
        return False, str(e), None
    except (ProfileNotFoundError, ProfileConfigError) as e:
        logger.error("Profile error: %s", e)
        return False, f"Profile error: {e}", None


def _looks_like_dataview_listing(payload: object) -> bool:
    """Return True when a getDataViews() payload is plausibly a data-view list.

    cjapy (0.3.1 and later) returns parsed JSON, so a dict like ``{"statusCode": 500, ...}``
    would previously be treated as a successful connection. A real listing is
    either a list/tuple of rows or a pandas DataFrame.
    """
    if payload is None:
        return False

    # Avoid importing pandas eagerly; check by duck-typing instead.
    if type(payload).__name__ == "DataFrame":
        return True

    return isinstance(payload, (list, tuple))


def _describe_unexpected_probe_payload(payload: object) -> str:
    """Summarize an error-shaped probe payload for logging."""
    status = _extract_http_status_code_from_result(payload)
    if isinstance(payload, dict):
        message = payload.get("message") or payload.get("error")
        if isinstance(message, dict):
            message = message.get("message") or message.get("description") or message.get("error")
        parts: list[str] = []
        if status is not None:
            parts.append(f"statusCode={status}")
        if message is not None:
            parts.append(f"message={message!r}")
        if parts:
            return ", ".join(parts)
    return f"type={type(payload).__name__}"


def _normalize_dataview_listing_payload(payload: object) -> list[DataViewPayload] | None:
    """Normalize a getDataViews() payload into rows, or return None when invalid."""
    if payload is None:
        return []

    if type(payload).__name__ == "DataFrame" and hasattr(payload, "to_dict"):
        records: list[DataViewPayload] = payload.to_dict("records")
        return records

    if isinstance(payload, list):
        return payload

    if isinstance(payload, tuple):
        return list(payload)

    return None


def _raise_unexpected_dataview_listing_payload(
    payload: object,
    *,
    operation: str = "getDataViews",
) -> NoReturn:
    """Raise a structured APIError for an invalid getDataViews() payload."""
    detail = _describe_unexpected_probe_payload(payload)
    raise APIError(
        "Unexpected getDataViews() payload",
        status_code=_extract_http_status_code_from_result(payload),
        operation=operation,
        details=detail,
    )


def _normalize_dataview_listing_payload_or_raise(
    payload: object,
    *,
    operation: str = "getDataViews",
) -> list[DataViewPayload]:
    """Normalize a getDataViews() payload or raise when the shape is invalid."""
    normalized = _normalize_dataview_listing_payload(payload)
    if normalized is None:
        _raise_unexpected_dataview_listing_payload(payload, operation=operation)
    return normalized


def initialize_cja(
    config_file: str | Path = "config.json",
    logger: AnyLogger | None = None,
    profile: str | None = None,
    *,
    verify_connection: bool = True,
) -> cjapy.CJA | None:
    """Initialize CJA connection with comprehensive error handling.

    Uses CredentialResolver for the credential lookup, in this order:
        1. --profile or --config-file (both together are an error)
        2. The CJA_PROFILE variable
        3. Environment variables (ORG_ID, CLIENT_ID, SECRET, SCOPES)
        4. .env in the working folder
        5. The default configuration file (config.json)

    Args:
        config_file: Path to CJA configuration file
        logger: Logger instance (uses module logger if None)
        profile: Profile name to load credentials from (optional)
        verify_connection: Run a getDataViews connection test after building the client.
            Callers that already verified the connection or fetch data right away can pass False.

    Returns:
        Initialized CJA instance, or None if initialization fails. Failures
        (missing or invalid credentials, connection errors) are logged, not raised.
    """
    # Import here to avoid a circular dependency. The helper lives in core/profiles.py; it is
    # reached through generator's wrapper on purpose, because tests patch
    # cja_auto_sdr.generator.resolve_active_profile.
    from cja_auto_sdr.generator import resolve_active_profile

    logger = logger or logging.getLogger(__name__)
    try:
        logger.info("=" * BANNER_WIDTH)
        logger.info("INITIALIZING CJA CONNECTION")
        logger.info("=" * BANNER_WIDTH)

        # Resolve active profile (--profile > CJA_PROFILE > None)
        active_profile = resolve_active_profile(profile)

        # Use CredentialResolver for unified credential loading
        resolver = CredentialResolver(logger)
        try:
            credentials, source = resolver.resolve(profile=active_profile, config_file=config_file)
            logger.info("Credentials loaded from: %s", source)
        except CredentialSourceError as e:
            logger.critical("=" * BANNER_WIDTH)
            logger.critical("CREDENTIAL LOADING FAILED")
            logger.critical("=" * BANNER_WIDTH)
            logger.critical(str(e))
            if e.reason:
                logger.critical("Reason: %s", e.reason)
            if e.details:
                logger.critical(e.details)
            logger.critical("")
            logger.critical("Options to provide credentials:")
            logger.critical("  1. Profile:   cja_auto_sdr --profile <name> ...")
            logger.critical("  2. Env vars:  export ORG_ID=... CLIENT_ID=... SECRET=... SCOPES=...")
            logger.critical("  3. .env:      Create .env in the working folder with the same four names")
            logger.critical("  4. Config:    Create config.json with credentials")
            logger.critical("See what the lookup finds with: cja_auto_sdr --show-config")
            return None

        # Configure cjapy with resolved credentials
        # All sources go through direct in-memory configuration with normalized values.
        if source.startswith("config:"):
            logger.info("Loading CJA configuration from %s...", config_file)
        else:
            logger.info("Loading CJA configuration from %s...", source)
        _config_from_env(credentials, logger)

        logger.info("Configuration loaded successfully")

        # Attempt to create CJA instance
        logger.info("Creating CJA instance...")
        cja = cjapy.CJA()
        logger.info("CJA instance created successfully")

        if verify_connection:
            # Test connection with a simple API call (with retry)
            logger.info("Testing API connection...")
            try:
                # Attempt to list data views to verify connection with retry
                test_call = make_api_call_with_retry(
                    cja.getDataViews,  # type: ignore[deprecated]  # one page is enough for a connection test
                    logger=logger,
                    operation_name="getDataViews (connection test)",
                )
                if _looks_like_dataview_listing(test_call):
                    count = len(test_call) if hasattr(test_call, "__len__") else "multiple"
                    logger.info("\u2713 API connection successful! Found %s data view(s)", count)
                elif test_call is None:
                    logger.warning("API connection test returned None - connection may be unstable")
                else:
                    # Error-shaped payload (e.g. {"statusCode": 500, "message": ...}) reached
                    # the probe because the status was non-retryable or retries were exhausted.
                    detail = _describe_unexpected_probe_payload(test_call)
                    logger.warning("API connection test returned unexpected payload: %s", detail)
                    logger.warning("Proceeding anyway - errors may occur during data fetching")
            except RECOVERABLE_CONNECTION_TEST_EXCEPTIONS as test_error:
                logger.warning("Could not verify connection with test call: %s", error_text(test_error))
                logger.warning("Proceeding anyway - errors may occur during data fetching")
        else:
            logger.debug("Skipping API connection test (verified by caller)")

        logger.info("CJA initialization complete")
        return cja

    except FileNotFoundError:
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("CONFIGURATION FILE ERROR")
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("Config file not found: %s", config_file)
        logger.critical("Current working directory: %s", Path.cwd())
        logger.critical("Please ensure the configuration file exists in the correct location")
        return None

    except ImportError as e:
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("DEPENDENCY ERROR")
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("Failed to import cjapy module: %s", e)
        logger.critical("Please ensure cjapy is installed: pip install cjapy")
        return None

    # cja-rule: allow CJA017 cjapy raises it for a bad credential, and the text is logged
    except AttributeError as e:
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("CJA CONFIGURATION ERROR")
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("Configuration error: %s", error_text(e))
        logger.critical("This usually indicates an issue with the authentication credentials")
        logger.critical("Please verify all fields in your configuration file are correct")
        return None

    except PermissionError as e:
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("PERMISSION ERROR")
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("Cannot read configuration file: %s", e)
        logger.critical("Please check file permissions")
        return None

    except Exception as e:  # Intentional: Top-level init boundary; credentials, config, and API subsystems can all fail with heterogeneous errors
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("CJA INITIALIZATION FAILED")
        logger.critical("=" * BANNER_WIDTH)
        logger.critical("Unexpected error: %s", error_text(e))
        logger.critical("Error type: %s", type(e).__name__)
        logger.exception("Full error details:")
        logger.critical("")
        logger.critical("Troubleshooting steps:")
        logger.critical("1. Verify your configuration file exists and is valid JSON")
        logger.critical("2. Check that all authentication credentials are correct")
        logger.critical("3. Ensure your API credentials have the necessary permissions")
        logger.critical("4. Verify you have network connectivity to Adobe services")
        logger.critical("5. Check if cjapy library is up to date: pip install --upgrade cjapy")
        return None

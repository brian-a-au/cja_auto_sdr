"""Custom exceptions for CJA Auto SDR.

All exception classes are designed to provide clear, actionable error messages
with context about what went wrong and how to fix it.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import TracebackType


class CJASDRError(Exception):
    """Base exception for all CJA SDR errors."""

    def __init__(self, message: str, details: str | None = None):
        self.message = message
        self.details = details
        super().__init__(self.message)

    def __str__(self) -> str:
        if self.details:
            return f"{self.message}: {self.details}"
        return self.message


class ConfigurationError(CJASDRError):
    """Exception raised for configuration-related errors.

    Examples:
        - Missing config file
        - Invalid JSON in config file
        - Missing required credentials
        - Invalid credential format
    """

    def __init__(
        self,
        message: str,
        config_file: str | None = None,
        field: str | None = None,
        details: str | None = None,
    ):
        self.config_file = config_file
        self.field = field
        super().__init__(message, details)


class APIError(CJASDRError):
    """Exception raised for API communication failures.

    Wraps HTTP errors and network failures with context about
    the operation that failed.
    """

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        operation: str | None = None,
        details: str | None = None,
        original_error: Exception | None = None,
    ):
        self.status_code = status_code
        self.operation = operation
        self.original_error = original_error
        super().__init__(message, details)

    def __str__(self) -> str:
        parts = [self.message]
        if self.status_code:
            parts.append(f"HTTP {self.status_code}")
        if self.operation:
            parts.append(f"during {self.operation}")
        if self.details:
            parts.append(self.details)
        return " - ".join(parts)


class ValidationError(CJASDRError):
    """Exception raised for data quality validation failures.

    Used when validation encounters critical issues that prevent
    further processing.
    """

    def __init__(self, message: str, item_type: str | None = None, issue_count: int = 0, details: str | None = None):
        self.item_type = item_type
        self.issue_count = issue_count
        super().__init__(message, details)


class OutputError(CJASDRError):
    """Exception raised for file writing failures.

    Examples:
        - Permission denied
        - Disk full
        - Invalid path
        - Serialization error
    """

    def __init__(
        self,
        message: str,
        output_path: str | None = None,
        output_format: str | None = None,
        details: str | None = None,
        original_error: Exception | None = None,
    ):
        self.output_path = output_path
        self.output_format = output_format
        self.original_error = original_error
        super().__init__(message, details)


class ProfileError(CJASDRError):
    """Base exception for profile-related errors.

    Used when operations involving credential profiles fail.
    """

    def __init__(
        self,
        message: str,
        profile_name: str | None = None,
        details: str | None = None,
        *,
        code: str | None = None,
    ):
        self.profile_name = profile_name
        # The error code of the Adobe credentials standard, e.g. ``file_unreadable``, when one applies.
        self.code = code
        super().__init__(message, details)


class ProfileNotFoundError(ProfileError):
    """Raised when a profile directory doesn't exist.

    Examples:
        - Profile directory not found in ~/.cja/orgs/
        - Neither config.json nor .env exists in profile directory
    """


class ProfileConfigError(ProfileError):
    """Raised when a profile has invalid configuration.

    Examples:
        - Invalid JSON in config.json
        - Missing required credentials
        - Invalid profile name format
    """


class CredentialSourceError(CJASDRError):
    """Exception raised when credential loading fails from any source.

    Provides consistent error handling across all credential sources
    (profiles, environment variables, config files).

    Attributes:
        source: Name of the credential source (e.g., "profile", "env", "config_file")
        reason: Why the credential loading failed
    """

    def __init__(
        self,
        message: str,
        source: str,
        reason: str | None = None,
        details: str | None = None,
        *,
        code: str | None = None,
        missing: list[str] | None = None,
    ):
        self.source = source
        self.reason = reason
        # The error code of the Adobe credentials standard, e.g. ``partial_source``, when one applies.
        self.code = code
        # The fields that a partial source lacks.
        self.missing = list(missing or [])
        super().__init__(message, details)

    def __str__(self) -> str:
        parts = [f"[{self.source}] {self.message}"]
        if self.reason:
            parts.append(f"Reason: {self.reason}")
        if self.details:
            parts.append(self.details)
        return " - ".join(parts)


class CircuitBreakerOpen(Exception):
    """Exception raised when circuit breaker is open and request is rejected."""

    def __init__(self, message: str = "Circuit breaker is open", time_until_retry: float = 0):
        self.message = message
        self.time_until_retry = time_until_retry
        super().__init__(self.message)


class RetryableHTTPError(Exception):
    """Exception raised when API returns a retryable HTTP status code."""

    def __init__(self, status_code: int, message: str = ""):
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}: {message}" if message else f"HTTP {status_code}")


class ConcurrentOrgReportError(CJASDRError):
    """Exception raised when another org-report is already running for the same org.

    Prevents wasted API calls and rate limit issues from concurrent runs.

    Attributes:
        org_id: Organization ID that is locked
        lock_holder_pid: PID of the process holding the lock
        started_at: When the other run started
        lock_holder_owner: Owner identifier from lock metadata (additive, optional)
        lock_backend: Lock backend name from lock metadata (additive, optional)
    """

    def __init__(
        self,
        org_id: str,
        lock_holder_pid: int | None = None,
        started_at: str | None = None,
        lock_holder_owner: str | None = None,
        lock_backend: str | None = None,
    ):
        self.org_id = org_id
        self.lock_holder_pid = lock_holder_pid
        self.started_at = started_at
        self.lock_holder_owner = lock_holder_owner
        self.lock_backend = lock_backend

        message = f"Another --org-report is already running for org '{org_id}'"
        details_parts = []
        if lock_holder_pid:
            details_parts.append(f"PID {lock_holder_pid}")
        if lock_holder_owner:
            details_parts.append(f"owner {lock_holder_owner}")
        if lock_backend:
            details_parts.append(f"backend {lock_backend}")
        if started_at:
            details_parts.append(f"started at {started_at}")

        details = ", ".join(details_parts) if details_parts else None
        super().__init__(message, details)


class LockOwnershipLostError(CJASDRError):
    """Exception raised when a previously acquired lock can no longer be maintained."""

    def __init__(
        self,
        lock_path: str,
        *,
        reason: str | None = None,
    ):
        self.lock_path = lock_path
        self.reason = reason
        message = f"Lock ownership was lost for '{lock_path}'"
        super().__init__(message, reason)


class MemoryLimitExceeded(CJASDRError):
    """Exception raised when component index memory exceeds the configured hard limit.

    This protects against out-of-memory conditions for very large organizations.

    Attributes:
        estimated_mb: Estimated memory usage in megabytes
        limit_mb: Configured memory limit in megabytes
    """

    def __init__(self, estimated_mb: float, limit_mb: int):
        self.estimated_mb = estimated_mb
        self.limit_mb = limit_mb

        message = (
            f"Component index memory ({estimated_mb:.1f}MB) exceeds limit ({limit_mb}MB). "
            "Use --sample, --limit, or --filter to reduce data view count, "
            "or increase --memory-limit."
        )
        super().__init__(message)


_API_CONNECTION_HINT_HTTP_STATUSES = frozenset({401, 403})
_API_CONNECTION_HINT_MESSAGE_MARKERS = ("http", "unauthorized", "forbidden")
_DATAVIEW_LOOKUP_HINT_CONTEXT = "data_view_lookup"
_API_CONNECTION_HINT_CONTEXT_ATTR = "_cja_api_hint_context"


def _normalize_api_connection_hint_context(context: str | None) -> str | None:
    """Normalize hint context names so callers can use readable variants."""
    if context is None:
        return None
    normalized = context.casefold().strip().replace("-", "_").replace(" ", "_")
    return normalized or None


def attach_api_connection_hint_context(exc: Exception, *, context: str | None) -> Exception:
    """Attach API-hint context metadata to *exc* and return the same exception."""
    if context is not None:
        setattr(exc, _API_CONNECTION_HINT_CONTEXT_ATTR, context)
    return exc


def _exception_api_connection_hint_context(exc: Exception) -> str | None:
    """Return an API-hint context attached to *exc*, when present."""
    context = getattr(exc, _API_CONNECTION_HINT_CONTEXT_ATTR, None)
    return context if isinstance(context, str) else None


def _api_connection_hint_status_from_message(message: str) -> int | None:
    """Return 401/403 when *message* clearly looks like an auth failure."""
    normalized = message.casefold().strip()
    if not normalized or not any(marker in normalized for marker in _API_CONNECTION_HINT_MESSAGE_MARKERS):
        return None

    from cja_auto_sdr.core.discovery_exceptions import coerce_http_status_code

    status = coerce_http_status_code(message)
    if status in _API_CONNECTION_HINT_HTTP_STATUSES:
        return status
    if "unauthorized" in normalized:
        return 401
    if "forbidden" in normalized:
        return 403
    return None


def _client_answer(exc: BaseException) -> tuple[bool, Mapping[str, object] | None]:
    """Return whether *exc* comes from the code of cjapy, and the error body that cjapy could not read.

    cjapy reads ``answer["content"]`` with no check. For an error body this raises ``KeyError('content')``,
    and only the variables of that function still hold what Adobe answered.
    """
    in_client = False
    step: TracebackType | None = exc.__traceback__
    answer = None
    while step is not None:
        if str(step.tb_frame.f_globals.get("__name__", "")).partition(".")[0] == "cjapy":
            in_client = True
            for value in step.tb_frame.f_locals.values():
                if isinstance(value, dict) and value.keys() & {"error", "errorCode", "statusCode", "message"}:
                    answer = value
        step = step.tb_next
    return in_client, answer


def error_text(exc: BaseException) -> str:
    """Return the text of *exc* for a message that a user reads. Use it in place of ``str(exc)``.

    ``str()`` of a ``KeyError`` is only the key in quotes, and an error inside cjapy speaks about Python
    types. Both mean that Adobe sent an answer without the expected data, so this says what the answer was.
    """
    if not isinstance(exc, (LookupError, TypeError, AttributeError)) or isinstance(exc, CJASDRError):
        return str(exc) or type(exc).__name__
    in_client, answer = _client_answer(exc)
    if answer is not None:
        from cja_auto_sdr.core.discovery_exceptions import extract_http_status_codes
        from cja_auto_sdr.core.logging import redact_text

        status = min(extract_http_status_codes(answer), default=None)
        message = next((answer[key] for key in ("message", "error", "errorCode") if answer.get(key)), "no message")
        message = redact_text(str(message))  # An error body can quote the request with its token.
        return f"Adobe answered with HTTP {status}: {message}" if status else f"Adobe answered with an error: {message}"
    if in_client or (isinstance(exc, KeyError) and exc.args == ("content",)):
        return "Adobe sent an answer without the expected data"
    if isinstance(exc, KeyError):
        return f"the expected key {exc} is missing"
    return str(exc) or type(exc).__name__


def _api_connection_hint_status(exc: Exception) -> int | None:
    """Extract a 401/403 status from structured error metadata or message text."""
    from cja_auto_sdr.core.discovery_exceptions import extract_http_status_codes

    for status in extract_http_status_codes(exc):
        if status in _API_CONNECTION_HINT_HTTP_STATUSES:
            return status
    return _api_connection_hint_status_from_message(str(exc))


def api_connection_hint(exc: Exception, *, context: str | None = None) -> str | None:
    """Return an actionable hint for common API connection failures.

    Keep this intentionally conservative because many CLI command boundaries
    catch broad runtime exceptions. Only emit hints for well-known API/auth
    signatures so local parsing bugs do not masquerade as credential problems.

    Recognized *context* values:
      - ``"data_view_lookup"``: tailor HTTP 403 guidance for specific
        getDataView / single-data-view fetch failures that commonly mean
        "not found" or "no access" in this codebase.
    """
    if isinstance(exc, KeyError):
        key = str(exc).strip("'\"")
        if key != "content":
            return None
        _, answer = _client_answer(exc)
        if answer is not None:
            # Adobe did answer, so the advice for an empty answer does not fit.
            status_text = error_text(exc).partition(":")[0].removeprefix("Adobe answered with ")
            return api_connection_hint(RuntimeError(status_text), context=context)
        return (
            "Hint: This usually means the API returned an empty or malformed response.\n"
            "      Verify that both the CJA API and AEP API are added to your Adobe\n"
            "      Developer Console project, and that the service account is granted\n"
            "      access to the correct product profiles."
        )

    status = _api_connection_hint_status(exc)
    normalized_context = _normalize_api_connection_hint_context(
        context if context is not None else _exception_api_connection_hint_context(exc),
    )

    if status == 401:
        return (
            "Hint: Received HTTP 401 — authentication failed.\n"
            "      Verify your client_id, client_secret, and OAuth scopes match the\n"
            "      Developer Console configuration."
        )
    if status == 403 and normalized_context == _DATAVIEW_LOOKUP_HINT_CONTEXT:
        return (
            "Hint: Received HTTP 403 while accessing this data view.\n"
            "      In CJA this often means the data view does not exist or you do not\n"
            "      have access to it. Verify the data view ID and confirm this account\n"
            "      is granted access through the appropriate product profile.\n"
            "      If other API calls also fail with 403, then re-check your client_id,\n"
            "      client_secret, and OAuth scopes."
        )
    if status == 403:
        return (
            "Hint: Received HTTP 403 — authentication or authorization failed, or the\n"
            "      requested resource is not accessible.\n"
            "      Verify your client_id, client_secret, and OAuth scopes match the\n"
            "      Developer Console configuration. For specific data-view lookups,\n"
            "      also verify that the data view exists and that this account can\n"
            "      access it."
        )
    return None


def api_connection_error_summary(exc: Exception, *, context: str | None = None) -> str | None:
    """Return a short human-readable summary for the error-line display.

    Complements :func:`api_connection_hint`: when a hint is available, this
    returns a one-liner suitable for the ``✗ … : <summary>`` part of a failure
    message so callers do not display the raw exception repr.

    Returns ``None`` when no known summary applies — callers should fall back
    to ``str(exc)`` in that case.
    """
    if isinstance(exc, KeyError):
        if str(exc).strip("'\"") != "content":
            return None
        return error_text(exc) if _client_answer(exc)[1] is not None else "empty or malformed API response"

    status = _api_connection_hint_status(exc)
    normalized_context = _normalize_api_connection_hint_context(
        context if context is not None else _exception_api_connection_hint_context(exc),
    )

    if status == 401:
        return "HTTP 401 — authentication failed"
    if status == 403 and normalized_context == _DATAVIEW_LOOKUP_HINT_CONTEXT:
        return "HTTP 403 — data view not accessible"
    if status == 403:
        return "HTTP 403 — authorization failed or resource not accessible"
    return None

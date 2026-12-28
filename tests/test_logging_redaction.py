"""Tests for logging redaction, JSON formatting, and logging setup.

Validates that sensitive data is properly redacted in log messages,
extra fields, and exception info. Also covers the JSON formatter,
context logger adapter, and logging setup helpers.
"""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cja_auto_sdr.core.logging import (
    _CORE_DEPENDENCIES,
    _LOG_FORMAT_ERROR,
    _LOG_REDACTION_ERROR,
    ContextLoggerAdapter,
    JSONFormatter,
    SensitiveDataFilter,
    _cached_startup_dependency_versions,
    _collect_dependency_versions,
    _format_diagnostic_text_value,
    _infer_run_mode,
    _is_reserved_or_private_record_key,
    _is_sensitive_field,
    _mark_record_redacted,
    _normalize_field_name,
    _redact_captured_value,
    _redact_message,
    _redact_value,
    _safe_format_exception,
    _safe_json_dumps,
    _safe_record_message,
    _safe_redact_extra_fields,
    _safe_redact_message,
    _safe_redact_value,
    _safe_str,
    _unwrap_logger,
    flush_logging_handlers,
    with_log_context,
)


# ---------------------------------------------------------------------------
# _normalize_field_name
# ---------------------------------------------------------------------------
class TestNormalizeFieldName:
    def test_camel_case(self):
        assert _normalize_field_name("clientSecret") == "client_secret"

    def test_pascal_case(self):
        assert _normalize_field_name("ClientSecret") == "client_secret"

    def test_snake_case_passthrough(self):
        assert _normalize_field_name("client_secret") == "client_secret"

    def test_kebab_case(self):
        assert _normalize_field_name("client-secret") == "client_secret"

    def test_spaces(self):
        assert _normalize_field_name("client secret") == "client_secret"

    def test_mixed_separators(self):
        assert _normalize_field_name("My-API_key") == "my_api_key"

    def test_leading_trailing_whitespace(self):
        assert _normalize_field_name("  accessToken  ") == "access_token"

    def test_consecutive_uppercase(self):
        assert _normalize_field_name("HTTPHeader") == "http_header"

    def test_all_uppercase(self):
        assert _normalize_field_name("PASSWORD") == "password"

    def test_empty_string(self):
        assert _normalize_field_name("") == ""

    def test_single_word_lowercase(self):
        assert _normalize_field_name("token") == "token"

    def test_non_alnum_stripped(self):
        assert _normalize_field_name("api***key") == "api_key"


# ---------------------------------------------------------------------------
# _safe_str
# ---------------------------------------------------------------------------
class TestSafeStr:
    def test_normal_string(self):
        assert _safe_str("hello") == "hello"

    def test_integer(self):
        assert _safe_str(42) == "42"

    def test_none(self):
        assert _safe_str(None) == "None"

    def test_unprintable_object(self):
        class Bad:
            def __str__(self):
                raise TypeError("boom")

        assert _safe_str(Bad()) == "<unprintable>"

    def test_unprintable_object_value_error(self):
        class Bad:
            def __str__(self):
                raise ValueError("boom")

        assert _safe_str(Bad()) == "<unprintable>"

    def test_unprintable_object_runtime_error(self):
        class Bad:
            def __str__(self):
                raise RuntimeError("boom")

        assert _safe_str(Bad()) == "<unprintable>"


# ---------------------------------------------------------------------------
# _safe_record_message
# ---------------------------------------------------------------------------
class TestSafeRecordMessage:
    def test_missing_mapping_placeholder_key_falls_back(self):
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="%(user)s logged in",
            args=({"id": "u123"},),
            exc_info=None,
        )

        message = _safe_record_message(record)

        assert message.endswith("[log-message-format-error]")
        assert "%(user)s logged in" in message

    def test_runtime_error_from_get_message_falls_back(self):
        record = MagicMock(spec=logging.LogRecord)
        record.getMessage.side_effect = RuntimeError("boom")
        record.msg = "token=%s"

        message = _safe_record_message(record)

        assert message.endswith("[log-message-format-error]")


# ---------------------------------------------------------------------------
# _is_sensitive_field
# ---------------------------------------------------------------------------
class TestIsSensitiveField:
    @pytest.mark.parametrize(
        "name",
        [
            "password",
            "passwd",
            "pwd",
            "secret",
            "client_secret",
            "token",
            "access_token",
            "refresh_token",
            "bearer_token",
            "api_key",
            "apikey",
            "authorization",
            "auth_header",
            "private_key",
        ],
    )
    def test_direct_sensitive_names(self, name):
        assert _is_sensitive_field(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "clientSecret",
            "accessToken",
            "refreshToken",
            "bearerToken",
            "apiKey",
            "authHeader",
            "privateKey",
        ],
    )
    def test_camel_case_sensitive_names(self, name):
        assert _is_sensitive_field(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "ClientSecret",
            "AccessToken",
            "RefreshToken",
            "BearerToken",
            "ApiKey",
            "AuthHeader",
            "PrivateKey",
        ],
    )
    def test_pascal_case_sensitive_names(self, name):
        assert _is_sensitive_field(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "my_api_key",
            "old_password",
            "db_secret",
            "jwt_token",
            "x_authorization",
        ],
    )
    def test_compound_sensitive_names(self, name):
        assert _is_sensitive_field(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "username",
            "email",
            "data_view_id",
            "name",
            "description",
            "count",
            "format",
            "level",
            "module",
        ],
    )
    def test_non_sensitive_names(self, name):
        assert _is_sensitive_field(name) is False

    def test_empty_string_is_not_sensitive(self):
        assert _is_sensitive_field("") is False

    def test_password_upper_case(self):
        assert _is_sensitive_field("PASSWORD") is True

    def test_mixed_case_api_key(self):
        assert _is_sensitive_field("API_KEY") is True


# ---------------------------------------------------------------------------
# _redact_captured_value
# ---------------------------------------------------------------------------
class TestRedactCapturedValue:
    def test_double_quoted_string(self):
        assert _redact_captured_value('"my_secret_value"') == '"[REDACTED]"'

    def test_single_quoted_string(self):
        assert _redact_captured_value("'my_secret_value'") == "'[REDACTED]'"

    def test_unquoted_string(self):
        assert _redact_captured_value("my_secret_value") == "[REDACTED]"

    def test_empty_quoted_string(self):
        assert _redact_captured_value('""') == '"[REDACTED]"'

    def test_single_char_not_treated_as_quoted(self):
        assert _redact_captured_value("x") == "[REDACTED]"


# ---------------------------------------------------------------------------
# _redact_message
# ---------------------------------------------------------------------------
class TestRedactMessage:
    def test_password_equals_value(self):
        result = _redact_message("password=foo123")
        assert "foo123" not in result
        assert "[REDACTED]" in result

    def test_bearer_token(self):
        result = _redact_message("Bearer eyJhbGciOiJIUzI1NiJ9.abc.def")
        assert "eyJhbGciOiJIUzI1NiJ9" not in result
        assert "Bearer [REDACTED]" in result

    def test_bearer_case_insensitive(self):
        result = _redact_message("bearer mytoken123")
        assert "mytoken123" not in result

    def test_quoted_key_value_single_quotes(self):
        result = _redact_message("'secret': 'myval'")
        assert "myval" not in result
        assert "[REDACTED]" in result

    def test_quoted_key_value_double_quotes(self):
        result = _redact_message('"password": "super_secret"')
        assert "super_secret" not in result

    def test_unquoted_key_equals_value(self):
        result = _redact_message("token=abc123def")
        assert "abc123def" not in result

    def test_authorization_with_scheme(self):
        result = _redact_message("authorization: Basic dXNlcjpwYXNz")
        assert "dXNlcjpwYXNz" not in result
        assert "Basic" in result

    def test_no_sensitive_content_unchanged(self):
        msg = "Processing data view dv_12345 with 100 metrics"
        assert _redact_message(msg) == msg

    def test_api_key_redacted(self):
        result = _redact_message("api_key=ABCDEF123456")
        assert "ABCDEF123456" not in result

    def test_client_secret_in_json_like_string(self):
        result = _redact_message('{"client_secret": "s3cr3t_value"}')
        assert "s3cr3t_value" not in result

    def test_multiple_sensitive_fields_in_one_message(self):
        result = _redact_message("password=abc token=xyz")
        assert "abc" not in result
        assert "xyz" not in result
        assert result.count("[REDACTED]") >= 2


# ---------------------------------------------------------------------------
# _redact_value (recursive)
# ---------------------------------------------------------------------------
class TestRedactValue:
    def test_dict_sensitive_key_redacted(self):
        result = _redact_value({"password": "secret123", "name": "test"})
        assert result["password"] == "[REDACTED]"
        assert result["name"] == "test"

    def test_nested_dict(self):
        result = _redact_value({"config": {"api_key": "key123", "timeout": 30}})
        assert result["config"]["api_key"] == "[REDACTED]"
        assert result["config"]["timeout"] == 30

    def test_list_with_sensitive_dicts(self):
        result = _redact_value([{"token": "tok_abc"}, {"name": "safe"}])
        assert result[0]["token"] == "[REDACTED]"
        assert result[1]["name"] == "safe"

    def test_tuple_preserved_as_tuple(self):
        result = _redact_value(({"secret": "s"}, "hello"))
        assert isinstance(result, tuple)
        assert result[0]["secret"] == "[REDACTED]"
        assert result[1] == "hello"

    def test_string_with_sensitive_content(self):
        result = _redact_value("password=foo")
        assert isinstance(result, str)
        assert "foo" not in result

    def test_non_sensitive_string_unchanged(self):
        assert _redact_value("just a normal message") == "just a normal message"

    def test_integer_passthrough(self):
        assert _redact_value(42) == 42

    def test_none_passthrough(self):
        assert _redact_value(None) is None

    def test_bool_passthrough(self):
        assert _redact_value(True) is True

    def test_deeply_nested_structure(self):
        data = {"level1": {"level2": {"level3": {"private_key": "deep_secret"}}}}
        result = _redact_value(data)
        assert result["level1"]["level2"]["level3"]["private_key"] == "[REDACTED]"

    def test_empty_dict(self):
        assert _redact_value({}) == {}

    def test_empty_list(self):
        assert _redact_value([]) == []


# ---------------------------------------------------------------------------
# SensitiveDataFilter
# ---------------------------------------------------------------------------
class TestSensitiveDataFilter:
    def _make_record(self, msg="test", args=(), level=logging.INFO, **kwargs):
        record = logging.LogRecord(
            name="test.logger",
            level=level,
            pathname="test.py",
            lineno=1,
            msg=msg,
            args=args,
            exc_info=None,
        )
        for k, v in kwargs.items():
            setattr(record, k, v)
        return record

    def test_sensitive_message_is_redacted(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="password=hunter2")
        f.filter(record)
        assert "hunter2" not in record.msg
        assert "[REDACTED]" in record.msg

    def test_args_cleared_after_filtering(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="user=%s", args=("admin",))
        f.filter(record)
        assert record.args == ()

    def test_filter_always_returns_true(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="password=secret")
        assert f.filter(record) is True

    def test_idempotent_already_redacted_skips(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="token=abc123")
        f.filter(record)
        first_pass_msg = record.msg
        f.filter(record)
        assert record.msg == first_pass_msg

    def test_exc_info_redaction(self):
        f = SensitiveDataFilter()
        try:
            raise ValueError("password=s3cret in traceback")
        except ValueError:
            exc_info = sys.exc_info()
        record = self._make_record(msg="Error occurred")
        record.exc_info = exc_info
        f.filter(record)
        assert record.exc_text is not None
        assert "s3cret" not in record.exc_text
        assert "[REDACTED]" in record.exc_text

    def test_extra_fields_redaction(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="request info")
        record.extra_fields = {"api_key": "key_abc", "endpoint": "/v1/data"}
        f.filter(record)
        assert record.extra_fields["api_key"] == "[REDACTED]"
        assert record.extra_fields["endpoint"] == "/v1/data"

    def test_custom_attrs_with_sensitive_name_redacted(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="hello")
        record.__dict__["client_secret"] = "my_secret_value"
        f.filter(record)
        assert record.__dict__["client_secret"] == "[REDACTED]"

    def test_non_sensitive_custom_attr_with_sensitive_content_redacted(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="hello")
        record.__dict__["request_headers"] = "authorization: Bearer tok_abc"
        f.filter(record)
        assert "tok_abc" not in str(record.__dict__["request_headers"])

    def test_mapping_placeholder_key_error_does_not_raise(self):
        f = SensitiveDataFilter()
        record = self._make_record(msg="%(user)s token=%(token)s", args=({"token": "abc123"},))

        assert f.filter(record) is True
        assert record.args == ()
        assert "[log-message-format-error]" in record.msg

    def test_value_error_during_message_stringify_does_not_raise(self):
        class _BadStr:
            def __str__(self):
                raise ValueError("boom")

        f = SensitiveDataFilter()
        record = self._make_record(msg=_BadStr())

        assert f.filter(record) is True
        assert record.args == ()
        assert "<unprintable>" in record.msg
        assert "[log-message-format-error]" in record.msg


# ---------------------------------------------------------------------------
# JSONFormatter
# ---------------------------------------------------------------------------
class TestJSONFormatter:
    def _make_record(self, msg="test", level=logging.INFO, **kwargs):
        record = logging.LogRecord(
            name="test.logger",
            level=level,
            pathname="test.py",
            lineno=1,
            msg=msg,
            args=(),
            exc_info=None,
        )
        for k, v in kwargs.items():
            setattr(record, k, v)
        return record

    def test_produces_valid_json(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello world")
        output = fmt.format(record)
        parsed = json.loads(output)
        assert isinstance(parsed, dict)

    def test_contains_expected_fields(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello world")
        parsed = json.loads(fmt.format(record))
        for field in ("timestamp", "level", "logger", "message", "module", "function", "line"):
            assert field in parsed

    def test_level_matches(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="warn", level=logging.WARNING)
        parsed = json.loads(fmt.format(record))
        assert parsed["level"] == "WARNING"

    def test_sensitive_message_redacted(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="password=hunter2")
        parsed = json.loads(fmt.format(record))
        assert "hunter2" not in parsed["message"]
        assert "[REDACTED]" in parsed["message"]

    def test_extra_fields_included(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello")
        record.extra_fields = {"data_view": "dv_123", "count": 5}
        parsed = json.loads(fmt.format(record))
        assert parsed["data_view"] == "dv_123"
        assert parsed["count"] == 5

    def test_sensitive_extra_fields_redacted(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello")
        record.extra_fields = {"token": "secret_tok", "name": "safe"}
        parsed = json.loads(fmt.format(record))
        assert parsed["token"] == "[REDACTED]"
        assert parsed["name"] == "safe"

    def test_exc_info_included(self):
        fmt = JSONFormatter()
        try:
            raise RuntimeError("test error")
        except RuntimeError:
            exc_info = sys.exc_info()
        record = self._make_record(msg="fail")
        record.exc_info = exc_info
        parsed = json.loads(fmt.format(record))
        assert "exception" in parsed
        assert "RuntimeError" in parsed["exception"]

    def test_exc_info_with_sensitive_data_redacted(self):
        fmt = JSONFormatter()
        try:
            raise RuntimeError("token=ABCDEF")
        except RuntimeError:
            exc_info = sys.exc_info()
        record = self._make_record(msg="fail")
        record.exc_info = exc_info
        parsed = json.loads(fmt.format(record))
        assert "ABCDEF" not in parsed["exception"]

    def test_already_redacted_record_not_double_redacted(self):
        filt = SensitiveDataFilter()
        fmt = JSONFormatter()
        record = self._make_record(msg="password=hunter2")
        filt.filter(record)
        parsed = json.loads(fmt.format(record))
        assert "hunter2" not in parsed["message"]
        assert "[REDACTED]" in parsed["message"]

    def test_custom_record_attrs_in_json(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello")
        record.__dict__["custom_field"] = "custom_value"
        parsed = json.loads(fmt.format(record))
        assert parsed.get("custom_field") == "custom_value"

    def test_message_runtime_error_is_non_fatal(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello")
        record.getMessage = MagicMock(side_effect=RuntimeError("boom"))

        parsed = json.loads(fmt.format(record))
        assert "[log-message-format-error]" in parsed["message"]

    def test_non_string_extra_key_is_normalized(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello")
        record.extra_fields = {("tuple", "key"): "value"}

        parsed = json.loads(fmt.format(record))
        assert "('tuple', 'key')" in parsed
        assert parsed["('tuple', 'key')"] == "value"

    def test_formatter_fallback_entry_on_unexpected_error(self):
        fmt = JSONFormatter()
        record = self._make_record(msg="hello")
        record.created = "bad-timestamp"

        parsed = json.loads(fmt.format(record))
        assert parsed["message"] == "[log-format-error]"


# ---------------------------------------------------------------------------
# _infer_run_mode
# ---------------------------------------------------------------------------
class TestInferRunMode:
    def test_batch_mode(self):
        assert _infer_run_mode(data_view_id="dv_123", batch_mode=True) == "batch"

    def test_batch_mode_without_data_view(self):
        assert _infer_run_mode(data_view_id=None, batch_mode=True) == "batch"

    def test_single_mode(self):
        assert _infer_run_mode(data_view_id="dv_123", batch_mode=False) == "single"

    def test_discovery_mode(self):
        assert _infer_run_mode(data_view_id=None, batch_mode=False) == "discovery"

    def test_empty_string_data_view_is_discovery(self):
        assert _infer_run_mode(data_view_id="", batch_mode=False) == "discovery"


# ---------------------------------------------------------------------------
# with_log_context / ContextLoggerAdapter
# ---------------------------------------------------------------------------
class TestWithLogContext:
    def test_logger_returns_context_adapter(self):
        base = logging.getLogger("test.context.base")
        adapter = with_log_context(base, request_id="req_123")
        assert isinstance(adapter, ContextLoggerAdapter)
        assert adapter.extra["request_id"] == "req_123"

    def test_mock_object_returned_as_is(self):
        mock_logger = MagicMock()
        result = with_log_context(mock_logger, foo="bar")
        assert result is mock_logger

    def test_existing_adapter_context_merged(self):
        base = logging.getLogger("test.context.merge")
        adapter1 = with_log_context(base, key1="val1")
        adapter2 = with_log_context(adapter1, key2="val2")
        assert isinstance(adapter2, ContextLoggerAdapter)
        assert adapter2.extra["key1"] == "val1"
        assert adapter2.extra["key2"] == "val2"

    def test_none_values_excluded(self):
        base = logging.getLogger("test.context.none")
        adapter = with_log_context(base, keep="yes", drop=None)
        assert "keep" in adapter.extra
        assert "drop" not in adapter.extra

    def test_context_overrides_existing(self):
        base = logging.getLogger("test.context.override")
        adapter1 = with_log_context(base, key="old")
        adapter2 = with_log_context(adapter1, key="new")
        assert adapter2.extra["key"] == "new"


class TestContextLoggerAdapterProcess:
    def test_process_merges_extra(self):
        base = logging.getLogger("test.adapter.process")
        adapter = ContextLoggerAdapter(base, {"ctx_key": "ctx_val"})
        msg, kwargs = adapter.process("hello", {"extra": {"call_key": "call_val"}})
        assert msg == "hello"
        assert kwargs["extra"]["ctx_key"] == "ctx_val"
        assert kwargs["extra"]["call_key"] == "call_val"

    def test_process_no_extra_in_kwargs(self):
        base = logging.getLogger("test.adapter.noextra")
        adapter = ContextLoggerAdapter(base, {"ctx_key": "ctx_val"})
        _msg, kwargs = adapter.process("hello", {})
        assert kwargs["extra"]["ctx_key"] == "ctx_val"

    def test_call_extra_overrides_context(self):
        base = logging.getLogger("test.adapter.override")
        adapter = ContextLoggerAdapter(base, {"key": "from_context"})
        _msg, kwargs = adapter.process("hello", {"extra": {"key": "from_call"}})
        assert kwargs["extra"]["key"] == "from_call"


# ---------------------------------------------------------------------------
# _unwrap_logger
# ---------------------------------------------------------------------------
class TestUnwrapLogger:
    def test_plain_logger(self):
        base = logging.getLogger("test.unwrap.plain")
        assert _unwrap_logger(base) is base

    def test_adapter_unwrapped(self):
        base = logging.getLogger("test.unwrap.adapter")
        adapter = logging.LoggerAdapter(base, {})
        assert _unwrap_logger(adapter) is base

    def test_nested_adapters_unwrapped(self):
        base = logging.getLogger("test.unwrap.nested")
        a1 = logging.LoggerAdapter(base, {})
        a2 = logging.LoggerAdapter(a1, {})
        assert _unwrap_logger(a2) is base

    def test_none_returns_none(self):
        assert _unwrap_logger(None) is None

    def test_non_logger_returns_none(self):
        assert _unwrap_logger("not a logger") is None


# ---------------------------------------------------------------------------
# _is_reserved_or_private_record_key
# ---------------------------------------------------------------------------
class TestIsReservedOrPrivateRecordKey:
    def test_standard_log_record_keys_are_reserved(self):
        for key in ("name", "msg", "args", "levelname", "levelno", "pathname", "lineno"):
            assert _is_reserved_or_private_record_key(key) is True

    def test_message_and_asctime_reserved(self):
        assert _is_reserved_or_private_record_key("message") is True
        assert _is_reserved_or_private_record_key("asctime") is True

    def test_extra_fields_key_reserved(self):
        assert _is_reserved_or_private_record_key("extra_fields") is True

    def test_private_underscore_keys(self):
        assert _is_reserved_or_private_record_key("_cja_redacted") is True
        assert _is_reserved_or_private_record_key("_internal") is True

    def test_non_string_key_is_reserved(self):
        assert _is_reserved_or_private_record_key(42) is True
        assert _is_reserved_or_private_record_key(None) is True

    def test_custom_key_not_reserved(self):
        assert _is_reserved_or_private_record_key("data_view_id") is False
        assert _is_reserved_or_private_record_key("sdr_version") is False


# ---------------------------------------------------------------------------
# flush_logging_handlers
# ---------------------------------------------------------------------------
class TestFlushLoggingHandlers:
    def test_flush_with_no_arguments(self):
        assert flush_logging_handlers() is None

    def test_flush_with_none(self):
        assert flush_logging_handlers(None) is None

    def test_flush_with_logger(self):
        logger = logging.getLogger("test.flush.logger")
        handler = logging.StreamHandler()
        handler.flush = MagicMock()
        logger.addHandler(handler)
        try:
            flush_logging_handlers(logger)
        finally:
            logger.removeHandler(handler)
        handler.flush.assert_called_once_with()

    def test_flush_with_adapter(self):
        logger = logging.getLogger("test.flush.adapter")
        handler = logging.StreamHandler()
        handler.flush = MagicMock()
        logger.addHandler(handler)
        adapter = logging.LoggerAdapter(logger, {})
        try:
            flush_logging_handlers(adapter)
        finally:
            logger.removeHandler(handler)
        handler.flush.assert_called_once_with()

    def test_flush_handler_exception_suppressed(self):
        logger = logging.getLogger("test.flush.error")
        bad_handler = MagicMock(spec=logging.Handler)
        bad_handler.flush.side_effect = OSError("disk full")
        logger.addHandler(bad_handler)
        logger.propagate = False
        try:
            flush_logging_handlers(logger)
        finally:
            logger.removeHandler(bad_handler)
            logger.propagate = True
        bad_handler.flush.assert_called_once_with()

    def test_deduplicates_shared_handler_across_propagation_chain(self):
        shared_handler = logging.StreamHandler()
        shared_handler.flush = MagicMock()

        parent = logging.getLogger("test.flush.parent")
        child = logging.getLogger("test.flush.parent.child")
        original_parent_handlers = list(parent.handlers)
        original_child_handlers = list(child.handlers)
        original_parent_propagate = parent.propagate
        original_child_propagate = child.propagate

        parent.handlers = [shared_handler]
        parent.propagate = False
        child.handlers = [shared_handler]
        child.propagate = True

        try:
            flush_logging_handlers(child)
        finally:
            child.handlers = original_child_handlers
            parent.handlers = original_parent_handlers
            child.propagate = original_child_propagate
            parent.propagate = original_parent_propagate

        shared_handler.flush.assert_called_once()

    def test_flushes_distinct_handlers_across_propagation_chain(self):
        parent_handler = logging.StreamHandler()
        child_handler = logging.StreamHandler()
        parent_handler.flush = MagicMock()
        child_handler.flush = MagicMock()

        parent = logging.getLogger("test.flush.distinct.parent")
        child = logging.getLogger("test.flush.distinct.parent.child")
        original_parent_handlers = list(parent.handlers)
        original_child_handlers = list(child.handlers)
        original_parent_propagate = parent.propagate
        original_child_propagate = child.propagate

        parent.handlers = [parent_handler]
        parent.propagate = False
        child.handlers = [child_handler]
        child.propagate = True

        try:
            flush_logging_handlers(child)
        finally:
            child.handlers = original_child_handlers
            parent.handlers = original_parent_handlers
            child.propagate = original_child_propagate
            parent.propagate = original_parent_propagate

        parent_handler.flush.assert_called_once()
        child_handler.flush.assert_called_once()


# ---------------------------------------------------------------------------
# _collect_dependency_versions
# ---------------------------------------------------------------------------
class TestCollectDependencyVersions:
    """Tests for the dependency version collection helper."""

    def test_returns_all_core_dependencies(self):
        """Result dict has an entry for every package in _CORE_DEPENDENCIES."""
        versions = _collect_dependency_versions()
        assert set(versions.keys()) == set(_CORE_DEPENDENCIES)

    def test_installed_packages_return_version_strings(self):
        """Packages that are installed should return non-empty version strings (not '?')."""
        versions = _collect_dependency_versions()
        # pandas and numpy are always installed in our test environment
        for pkg in ("pandas", "numpy"):
            assert versions[pkg] != "?", f"{pkg} should be installed"
            assert versions[pkg], f"{pkg} version should not be empty"

    def test_missing_package_returns_question_mark(self):
        """A package that is not installed should map to '?'."""
        import importlib.metadata

        with patch(
            "cja_auto_sdr.core.logging.importlib.metadata.version",
            side_effect=importlib.metadata.PackageNotFoundError("no-such-pkg"),
        ):
            versions = _collect_dependency_versions()
        for pkg in _CORE_DEPENDENCIES:
            assert versions[pkg] == "?"

    def test_partial_failure_only_affects_missing(self):
        """If one package is missing, others should still report real versions."""
        import importlib.metadata

        real_version = importlib.metadata.version

        def selective_fail(name: str) -> str:
            if name == "xlsxwriter":
                raise importlib.metadata.PackageNotFoundError(name)
            return real_version(name)

        with patch("cja_auto_sdr.core.logging.importlib.metadata.version", side_effect=selective_fail):
            versions = _collect_dependency_versions()
        assert versions["xlsxwriter"] == "?"
        assert versions["pandas"] != "?"

    def test_preserves_dependency_order(self):
        """Keys should match the order of _CORE_DEPENDENCIES."""
        versions = _collect_dependency_versions()
        assert list(versions.keys()) == list(_CORE_DEPENDENCIES)

    def test_non_package_not_found_error_returns_question_mark(self):
        """Non-PackageNotFoundError exceptions should map to '?' (not propagate)."""

        def metadata_bomb(name: str) -> str:
            raise ValueError(f"malformed metadata for {name}")

        with patch("cja_auto_sdr.core.logging.importlib.metadata.version", side_effect=metadata_bomb):
            versions = _collect_dependency_versions()
        for pkg in _CORE_DEPENDENCIES:
            assert versions[pkg] == "?", f"{pkg} should be '?' on ValueError"

    def test_oserror_during_metadata_lookup_returns_question_mark(self):
        """OSError (e.g. corrupt dist-info) should be caught and map to '?'."""

        def corrupt_metadata(name: str) -> str:
            raise OSError(f"cannot read metadata for {name}")

        with patch("cja_auto_sdr.core.logging.importlib.metadata.version", side_effect=corrupt_metadata):
            versions = _collect_dependency_versions()
        for pkg in _CORE_DEPENDENCIES:
            assert versions[pkg] == "?"

    def test_mixed_exception_types_only_affect_failing_packages(self):
        """Different exception types per package should each be caught individually."""
        import importlib.metadata

        real_version = importlib.metadata.version

        def mixed_failures(name: str) -> str:
            if name == "cjapy":
                raise ValueError("bad metadata")
            if name == "tqdm":
                raise OSError("cannot read")
            if name == "xlsxwriter":
                raise importlib.metadata.PackageNotFoundError(name)
            return real_version(name)

        with patch("cja_auto_sdr.core.logging.importlib.metadata.version", side_effect=mixed_failures):
            versions = _collect_dependency_versions()
        assert versions["cjapy"] == "?"
        assert versions["tqdm"] == "?"
        assert versions["xlsxwriter"] == "?"
        assert versions["pandas"] != "?"
        assert versions["numpy"] != "?"

    def test_startup_log_contains_dependency_line(self, capsys):
        """setup_logging should emit a 'Dependencies:' INFO line."""
        from cja_auto_sdr.core.logging import setup_logging

        setup_logging("test_dv", batch_mode=False, log_level="INFO")
        captured = capsys.readouterr().out

        dep_lines = [line for line in captured.splitlines() if "Dependencies:" in line]
        assert len(dep_lines) == 1
        msg = dep_lines[0]
        # Should mention every core dependency
        for pkg in _CORE_DEPENDENCIES:
            assert f"{pkg}=" in msg

    def test_startup_log_json_includes_dependency_versions(self, capsys):
        """JSON log format should include dependency_versions as a structured field."""
        import json as _json

        from cja_auto_sdr.core.logging import setup_logging

        setup_logging("test_dv", batch_mode=False, log_level="INFO", log_format="json")
        captured = capsys.readouterr().out

        dep_entries = []
        for line in captured.splitlines():
            try:
                entry = _json.loads(line)
            except _json.JSONDecodeError:
                continue
            if "Dependencies:" in entry.get("message", ""):
                dep_entries.append(entry)

        assert len(dep_entries) == 1
        dep_field = dep_entries[0].get("dependency_versions")
        assert isinstance(dep_field, dict)
        assert set(dep_field.keys()) == set(_CORE_DEPENDENCIES)

    def test_startup_logging_skips_dependency_lookup_when_info_disabled(self):
        """setup_logging should avoid dependency lookup work when INFO logs are disabled."""
        from cja_auto_sdr.core.logging import setup_logging

        _cached_startup_dependency_versions.cache_clear()
        try:
            with patch(
                "cja_auto_sdr.core.logging._collect_dependency_versions",
                side_effect=AssertionError("dependency lookup should not run"),
            ) as lookup:
                setup_logging("test_dv", batch_mode=False, log_level="WARNING")
            lookup.assert_not_called()
        finally:
            _cached_startup_dependency_versions.cache_clear()

    def test_startup_logging_reuses_cached_dependency_lookup_across_invocations(self):
        """Repeated setup_logging(INFO) calls should reuse cached startup dependency versions."""
        from cja_auto_sdr.core.logging import setup_logging

        _cached_startup_dependency_versions.cache_clear()
        call_count = {"count": 0}

        def _fake_collect() -> dict[str, str]:
            call_count["count"] += 1
            return {pkg: f"v{index}" for index, pkg in enumerate(_CORE_DEPENDENCIES)}

        try:
            with patch("cja_auto_sdr.core.logging._collect_dependency_versions", side_effect=_fake_collect):
                setup_logging("test_dv_1", batch_mode=False, log_level="INFO")
                setup_logging("test_dv_2", batch_mode=False, log_level="INFO")
        finally:
            _cached_startup_dependency_versions.cache_clear()

        assert call_count["count"] == 1

    def test_startup_logging_dependency_lookup_failure_falls_back_to_unknown(self, capsys):
        """Unexpected startup dependency lookup errors should not break logging setup."""
        from cja_auto_sdr.core.logging import setup_logging

        _cached_startup_dependency_versions.cache_clear()
        try:
            with patch(
                "cja_auto_sdr.core.logging._startup_dependency_versions_for_logging",
                side_effect=RuntimeError("metadata backend unavailable"),
            ):
                setup_logging("test_dv", batch_mode=False, log_level="INFO")
        finally:
            _cached_startup_dependency_versions.cache_clear()

        captured = capsys.readouterr().out
        dep_lines = [line for line in captured.splitlines() if "Dependencies:" in line]
        assert len(dep_lines) == 1
        dep_line = dep_lines[0]
        for pkg in _CORE_DEPENDENCIES:
            assert f"{pkg}=?" in dep_line


class TestSetupLoggingConsoleOnly:
    """Covers the console-only setup path when no log file is active."""

    def test_logging_console_only_init(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import cja_auto_sdr.core.logging as log_mod

        monkeypatch.chdir(tmp_path)

        logger = log_mod.setup_logging(data_view_id=None, batch_mode=True, log_level="INFO")
        assert logger is not None
        assert isinstance(logger, logging.Logger)


# ---------------------------------------------------------------------------
# v3.4.5 coverage gap tests (moved from test_v345_coverage_gaps.py)
# ---------------------------------------------------------------------------


class TestSetupLoggingConsoleOnlyPermissionDenied:
    """Line 673: 'Console output only' logged when log_dir.mkdir fails."""

    def test_console_only_when_permission_denied(self) -> None:
        from cja_auto_sdr.core.logging import setup_logging

        with patch("pathlib.Path.mkdir", side_effect=PermissionError("denied")):
            logger = setup_logging(data_view_id="test_dv")

        assert logger is not None

        # Clean up handlers added by setup_logging
        for handler in logging.root.handlers[:]:
            handler.close()
            logging.root.removeHandler(handler)


# ---------------------------------------------------------------------------
# Coverage gap tests (moved from test_small_module_coverage.py)
# ---------------------------------------------------------------------------


class TestSafeFormatException:
    """Cover lines 132-134: exception handler and unavailable fallback."""

    def test_format_exception_error_returns_error_marker(self):
        """Line 132-133: formatException raises internally."""
        bad_exc_info = (ValueError, ValueError("boom"), None)
        with patch.object(logging.Formatter, "formatException", side_effect=TypeError("fmt error")):
            result = _safe_format_exception(bad_exc_info)
        assert result == "<exception-format-error>"

    def test_non_tuple_returns_unavailable(self):
        """Line 134: not a valid exc_info tuple."""
        assert _safe_format_exception("not a tuple") == "<exception-unavailable>"

    def test_wrong_length_tuple_returns_unavailable(self):
        """Line 134: tuple with wrong length."""
        assert _safe_format_exception((ValueError, ValueError("x"))) == "<exception-unavailable>"


class TestIsSensitiveFieldEmptyParts:
    """Cover line 168: empty parts after normalization."""

    def test_empty_parts_returns_false(self):
        """Line 168: all parts empty after split."""
        assert _is_sensitive_field("___") is False

    def test_single_underscore(self):
        assert _is_sensitive_field("_") is False


class TestRedactAuthorizationValueMatch:
    """Cover line 204: _redact_authorization_value_match via _redact_message."""

    def test_authorization_bare_value_redacted(self):
        """Line 204: authorization key with a plain value (not scheme+credential)."""
        msg = "authorization=some_plain_token_value"
        result = _redact_message(msg)
        assert "[REDACTED]" in result


class TestJSONFormatterExcInfoAlreadyRedacted:
    """Cover line 314: JSONFormatter formats exc_info on already-redacted record."""

    def test_already_redacted_record_with_exc_info(self):
        """Line 314: record already redacted, has exc_info but no marked exception text."""
        formatter = JSONFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname="test.py",
            lineno=1,
            msg="error occurred",
            args=(),
            exc_info=(ValueError, ValueError("secret=abc123"), None),
        )
        _mark_record_redacted(record)
        result = formatter.format(record)
        parsed = json.loads(result)
        assert "exception" in parsed
        assert "abc123" not in parsed["exception"]


class TestWithLogContextUnwrapNone:
    """Cover line 375: _unwrap_logger returns None."""

    def test_unwrap_returns_none_for_bad_adapter(self):
        """Line 375: an adapter whose .logger is not a Logger."""
        adapter = logging.LoggerAdapter(logging.getLogger("test_unwrap"), {})
        adapter.logger = "not_a_logger"
        result = with_log_context(adapter, key="value")
        assert result is adapter


class TestFlushLoggingHandlersDuplicate:
    """Cover line 407: handler_id already in seen set."""

    def test_duplicate_handler_skipped(self):
        """Line 407: same handler appears twice in handler list."""
        logger = logging.getLogger("test_flush_dup")
        logger.handlers.clear()
        handler = logging.StreamHandler()
        handler.flush = MagicMock()
        logger.handlers[:] = [handler, handler]  # addHandler() would drop the second one
        logger.propagate = False
        flush_logging_handlers(logger)
        logger.handlers.clear()
        handler.flush.assert_called_once_with()


class TestSetupLoggingPermissionError:
    """Cover lines 449-454, 465, 493, 520: setup_logging edge cases."""

    def test_permission_error_logs_to_console_only(self, capsys):
        """Lines 449-451, 465, 520: PermissionError creating logs dir."""
        with patch("cja_auto_sdr.core.logging.Path.mkdir", side_effect=PermissionError("denied")):
            from cja_auto_sdr.core.logging import setup_logging

            setup_logging(log_level="WARNING")
        captured = capsys.readouterr()
        assert "permission denied" in captured.err.lower() or "Console output only" in captured.err

    def test_oserror_logs_to_console_only(self, capsys):
        """Lines 452-454: OSError creating logs dir."""
        with patch("cja_auto_sdr.core.logging.Path.mkdir", side_effect=OSError("disk full")):
            from cja_auto_sdr.core.logging import setup_logging

            setup_logging(log_level="WARNING")
        captured = capsys.readouterr()
        assert "disk full" in captured.err

    def test_json_log_format(self, tmp_path, monkeypatch):
        """Line 493: log_format='json' branch."""
        monkeypatch.chdir(tmp_path)
        from cja_auto_sdr.core.logging import setup_logging

        logger = setup_logging(log_format="json", log_level="INFO")
        assert logger is not None
        has_json = any(isinstance(h.formatter, JSONFormatter) for h in logging.root.handlers)
        assert has_json


class TestSetupLoggingLogFile:
    """The log file must never stop a run, and must hold every character."""

    @pytest.mark.skipif(
        os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
        reason="needs a folder this user cannot write",
    )
    @pytest.mark.parametrize("batch_mode", [False, True])
    def test_unwritable_logs_folder_logs_to_console_only(self, batch_mode, tmp_path, monkeypatch, capsys):
        from cja_auto_sdr.core.logging import setup_logging

        monkeypatch.chdir(tmp_path)
        logs = tmp_path / "logs"
        logs.mkdir()
        logs.chmod(0o555)
        try:
            logger = setup_logging("dv_abc", batch_mode=batch_mode, log_level="INFO")
        finally:
            logs.chmod(0o755)

        logger.info("still logging")
        captured = capsys.readouterr()
        assert "Warning: Cannot open the log file" in captured.err
        assert "Logging to console only." in captured.err
        assert "Console output only." in captured.out
        assert "still logging" in captured.out
        assert list(logs.iterdir()) == []

    def test_data_view_id_with_a_slash_gives_a_safe_file_name(self, tmp_path, monkeypatch, capsys):
        from cja_auto_sdr.core.logging import setup_logging

        monkeypatch.chdir(tmp_path)
        setup_logging("dv_abc/../x y", log_level="INFO")

        names = [path.name for path in (tmp_path / "logs").iterdir()]
        assert len(names) == 1
        assert names[0].startswith("SDR_Generation_dv_abc_.._x_y_")
        assert "Warning" not in capsys.readouterr().err

    def test_ordinary_data_view_id_is_unchanged_in_the_file_name(self, tmp_path, monkeypatch):
        from cja_auto_sdr.core.logging import setup_logging

        monkeypatch.chdir(tmp_path)
        setup_logging("dv_62ba17d5-A.b", log_level="INFO")

        (path,) = (tmp_path / "logs").iterdir()
        assert path.name.startswith("SDR_Generation_dv_62ba17d5-A.b_")

    def test_log_file_is_utf8_when_the_locale_is_not(self, tmp_path):
        code = (
            "import sys\n"
            "from cja_auto_sdr.core.logging import setup_logging\n"
            "logger = setup_logging('dv_abc', log_level='INFO', stream=open(sys.argv[1], 'w', encoding='utf-8'))\n"
            "logger.info('\\u2713 fetch completed for \\u58f2\\u4e0a')\n"
        )
        env = {
            key: value for key, value in os.environ.items() if not key.startswith(("LC_", "LANG", "PYTHONIOENCODING"))
        }
        env.update(LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")

        result = subprocess.run(
            [sys.executable, "-c", code, str(tmp_path / "console.txt")],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert "--- Logging error ---" not in result.stderr
        (log_file,) = (tmp_path / "logs").iterdir()
        assert "\u2713 fetch completed for \u58f2\u4e0a" in log_file.read_text(encoding="utf-8")


class TestLoggingMiscBranches:
    """Cover specific uncovered branches in core/logging.py."""

    def test_is_sensitive_field_empty_parts(self):
        """Line 168: field name that normalizes to empty parts returns False."""
        assert _is_sensitive_field("___") is False


# ---------------------------------------------------------------------------
# Coverage gap tests (moved from test_small_gap_coverage.py)
# ---------------------------------------------------------------------------


def test_safe_redaction_helpers_return_fallbacks_on_recoverable_errors() -> None:
    with patch("cja_auto_sdr.core.logging._redact_message", side_effect=RuntimeError("boom")):
        assert _safe_redact_message("secret=value") == _LOG_REDACTION_ERROR

    with patch("cja_auto_sdr.core.logging._redact_value", side_effect=RuntimeError("boom")):
        assert _safe_redact_value({"secret": "value"}) == _LOG_REDACTION_ERROR
        assert _safe_redact_value({"secret": "value"}, fallback={"safe": True}) == {"safe": True}

    with patch("cja_auto_sdr.core.logging._redact_extra_fields", side_effect=RuntimeError("boom")):
        assert _safe_redact_extra_fields({"api_key": "secret", "endpoint": "/v1"}) == {
            "api_key": "[REDACTED]",
            "endpoint": _LOG_REDACTION_ERROR,
        }


def test_safe_json_dumps_falls_back_to_format_error_payload() -> None:
    calls = {"count": 0}

    def flaky_json_dumps(payload, default=None, **_options):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("boom")
        return '{"message":"[log-format-error]"}'

    with patch("cja_auto_sdr.core.json_io.json.dumps", side_effect=flaky_json_dumps):
        assert _safe_json_dumps({"value": "boom"}) == '{"message":"[log-format-error]"}'


def test_sensitive_data_filter_recovers_from_redaction_failures() -> None:
    record = logging.LogRecord(
        name="test.logger",
        level=logging.INFO,
        pathname="test.py",
        lineno=1,
        msg="password=secret",
        args=(),
        exc_info=None,
    )

    with patch("cja_auto_sdr.core.logging._safe_redact_message", side_effect=RuntimeError("boom")):
        assert SensitiveDataFilter().filter(record) is True

    assert record.msg == _LOG_REDACTION_ERROR
    assert record.args == ()


def test_format_diagnostic_text_value_falls_back_to_safe_str_for_unserializable_values() -> None:
    with patch("cja_auto_sdr.core.json_io.json.dumps", side_effect=RuntimeError("boom")):
        assert _format_diagnostic_text_value({"alpha": 1}) == "{'alpha': 1}"


def test_safe_json_dumps_fallback_payload_is_valid_json() -> None:
    calls = {"count": 0}

    def flaky_json_dumps(payload, default=None, **_options):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("boom")
        return '{"message":"[log-format-error]","level":"ERROR"}'

    with patch("cja_auto_sdr.core.json_io.json.dumps", side_effect=flaky_json_dumps):
        assert _LOG_FORMAT_ERROR in _safe_json_dumps({"value": "boom"})

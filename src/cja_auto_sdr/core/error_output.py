"""Report the error that ends a command: one JSON line for machines, or plain text for people.

``AGENTS.md`` promises that a failed command writes ``{"error": ..., "error_type": ...}`` on
stderr when the caller asked for machine output. The command handlers do not know what the
command line asked for, so ``generator._main_impl`` sets it here once per run.
"""

# ruff: noqa: T201

from __future__ import annotations

import functools
import logging
import os
import sys
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, ParamSpec, TextIO, TypeVar

from cja_auto_sdr.core.colors import ConsoleColors
from cja_auto_sdr.core.exceptions import api_connection_hint
from cja_auto_sdr.core.json_io import dumps_json
from cja_auto_sdr.core.logging import JSONFormatter, redact_text

if TYPE_CHECKING:
    from cja_auto_sdr.pipeline.models import ProcessingResult

_ERRORS_AS_JSON: ContextVar[bool] = ContextVar("cja_auto_sdr_errors_as_json", default=False)
_NAME_FILES: ContextVar[bool] = ContextVar("cja_auto_sdr_name_files", default=False)
_P = ParamSpec("_P")
_R = TypeVar("_R")


def scoped_error_output(function: Callable[_P, _R]) -> Callable[_P, _R]:
    """Undo ``set_errors_as_json`` and ``set_name_files`` when *function* ends, so that one run never changes the next one."""

    @functools.wraps(function)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        token = _ERRORS_AS_JSON.set(False)
        files_token = _NAME_FILES.set(False)
        last_resort = logging.lastResort
        try:
            return function(*args, **kwargs)
        finally:
            _ERRORS_AS_JSON.reset(token)
            _NAME_FILES.reset(files_token)
            logging.lastResort = last_resort

    return wrapper


class _MessageFormatter(logging.Formatter):
    """Only the message of a record, without its traceback."""

    def format(self, record: logging.LogRecord) -> str:
        return record.getMessage()


class _LastResortHandler(logging.Handler):
    """Write to the stderr of the moment of the record, as ``logging.lastResort`` does."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            print(self.format(record), file=sys.stderr)
        except Exception:  # noqa: BLE001 - a logging handler must never stop the run
            self.handleError(record)


def discard_stdout() -> None:
    """Send the rest of stdout nowhere, because the reader, e.g. ``head``, has closed the pipe.

    The text that is still in the buffer then raises no second error at exit.
    """
    null_device = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null_device, sys.stdout.fileno())
    os.close(null_device)


def print_document(text: str, end: str = "\n") -> None:
    """Print a document to stdout, and exit 1 with no message when the reader has closed the pipe."""
    try:
        print(text, end=end)
        # Without the flush, a short text would only fail when the interpreter exits.
        sys.stdout.flush()
    except BrokenPipeError:
        discard_stdout()
        # cja-rule: allow CJA018 only the main process prints, and there is no reader to report to
        raise SystemExit(1) from None


def set_errors_as_json(enabled: bool) -> None:
    """Set whether the errors of this run are JSON lines on stderr.

    This also sets ``logging.lastResort``, the handler of the loggers that have no other one.
    Python lets it print plain text with the traceback, next to the error line of the run.
    """
    _ERRORS_AS_JSON.set(enabled)
    handler = _LastResortHandler(logging.WARNING)
    handler.setFormatter(JSONFormatter() if enabled else _MessageFormatter())
    logging.lastResort = handler


def errors_as_json() -> bool:
    """Return True when the errors of this run are JSON lines on stderr."""
    return _ERRORS_AS_JSON.get()


def set_name_files(enabled: bool) -> None:
    """Set whether ``name_output_files`` prints. The caller asked for the report on stdout, so it knows no file name."""
    _NAME_FILES.set(enabled)


def name_output_files(paths: Iterable[str | os.PathLike[str]]) -> None:
    """Name on stderr the files that a run wrote, because its report could not go to stdout."""
    if not _NAME_FILES.get():
        return
    for path in dict.fromkeys(str(path) for path in paths):
        if path != "<stdout>":
            print(dumps_json({"output_file": path}) if errors_as_json() else f"Output: {path}", file=sys.stderr)


def report_error(
    message: str,
    *,
    error_type: str,
    cause: Exception | None = None,
    label: str = "ERROR",
    file: TextIO | None = None,
    **fields: Any,
) -> None:
    """Report one error of the run.

    ``file`` and ``label`` apply to the plain text only; JSON always goes to stderr. ``cause``
    adds the API guidance for that exception to the JSON line, because a separate hint line
    would not be JSON. The remaining keywords become extra keys of the JSON line.

    A closed stdout pipe is not an error of the run: the reader, e.g. ``head``, wants no more.
    """
    if isinstance(sys.exc_info()[1], BrokenPipeError):
        try:
            print(flush=True)  # This fails again if the closed pipe is stdout, and not e.g. a socket.
        except BrokenPipeError:
            discard_stdout()
            # cja-rule: allow CJA018 only the main process prints, and there is no reader to report to
            raise SystemExit(1) from None
    message = redact_text(message)  # The text of an exception can hold a secret or a token.
    if errors_as_json():
        payload: dict[str, Any] = {"error": message, "error_type": error_type, **fields}
        hint = api_connection_hint(cause) if cause is not None else None
        if hint:
            payload["hint"] = hint
        print(dumps_json(payload, default=str), file=sys.stderr)
        return
    print(ConsoleColors.error(f"{label}: {message}"), file=file or sys.stderr)


_ERROR_TYPE_OF_FAILURE_CODE = {
    "CJA_INIT_FAILED": "connectivity_error",
    "DATAVIEW_LOOKUP_INVALID": "data_view_lookup_error",
    "COMPONENT_FETCH_FAILED": "connectivity_error",
    "OUTPUT_PERMISSION_DENIED": "output_error",
    "OUTPUT_WRITE_FAILED": "output_error",
}


def report_failed_result(
    result: ProcessingResult, *, label: str = "FAILED", with_id: bool = False, file: TextIO | None = None
) -> None:
    """Report the failure of one data view in SDR mode. *result* is a ``ProcessingResult``."""
    message = redact_text(str(result.error_message))
    if errors_as_json() and file not in (None, sys.stderr):
        # The progress text for people goes to this stream, so it also needs the outcome.
        print(ConsoleColors.error(f"{label}: {message}"), file=file)
    if with_id or errors_as_json():
        message = f"{result.data_view_id} - {message}"
    code = str(getattr(result, "failure_code", "") or "UNCLASSIFIED_FAILURE")
    report_error(
        message,
        error_type=_ERROR_TYPE_OF_FAILURE_CODE.get(code, "processing_error"),
        label=label,
        file=file,
        failure_code=code,
        data_view_id=result.data_view_id,
    )

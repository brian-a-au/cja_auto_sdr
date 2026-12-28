"""Report the error that ends a command: one JSON line for machines, or plain text for people.

``AGENTS.md`` promises that a failed command writes ``{"error": ..., "error_type": ...}`` on
stderr when the caller asked for machine output. The command handlers do not know what the
command line asked for, so ``generator._main_impl`` sets it here once per run.
"""

# ruff: noqa: T201

from __future__ import annotations

import functools
import json
import os
import sys
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any, ParamSpec, TextIO, TypeVar

from cja_auto_sdr.core.colors import ConsoleColors
from cja_auto_sdr.core.exceptions import api_connection_hint

_ERRORS_AS_JSON: ContextVar[bool] = ContextVar("cja_auto_sdr_errors_as_json", default=False)
_P = ParamSpec("_P")
_R = TypeVar("_R")


def scoped_error_output(function: Callable[_P, _R]) -> Callable[_P, _R]:
    """Undo ``set_errors_as_json`` when *function* ends, so that one run never changes the next one."""

    @functools.wraps(function)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        token = _ERRORS_AS_JSON.set(False)
        try:
            return function(*args, **kwargs)
        finally:
            _ERRORS_AS_JSON.reset(token)

    return wrapper


def discard_stdout() -> None:
    """Send the rest of stdout nowhere, because the reader, e.g. ``head``, has closed the pipe.

    The text that is still in the buffer then raises no second error at exit.
    """
    null_device = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null_device, sys.stdout.fileno())
    os.close(null_device)


def set_errors_as_json(enabled: bool) -> None:
    """Set whether the errors of this run are JSON lines on stderr."""
    _ERRORS_AS_JSON.set(enabled)


def errors_as_json() -> bool:
    """Return True when the errors of this run are JSON lines on stderr."""
    return _ERRORS_AS_JSON.get()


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
    """
    if errors_as_json():
        payload: dict[str, Any] = {"error": message, "error_type": error_type, **fields}
        hint = api_connection_hint(cause) if cause is not None else None
        if hint:
            payload["hint"] = hint
        print(json.dumps(payload, default=str), file=sys.stderr)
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
    result: Any, *, label: str = "FAILED", with_id: bool = False, file: TextIO | None = None
) -> None:
    """Report the failure of one data view in SDR mode. *result* is a ``ProcessingResult``."""
    message = str(result.error_message)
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

"""Shared helpers for the Adobe credentials standard, version 1.

This module holds the one client ID mask, the notice and warning lines, the
file mode checks, and the reader of other settings in ``.env``.
It imports only the standard library, ``core.constants`` and
``core.error_policies``, so any module can use it without joining an import
cycle.

A notice or a warning is one line on stderr. It never goes to stdout, so it
cannot break JSON output, and it never changes the exit code. The line is plain
text, e.g. ``Notice [code]: ...``. When the log output of the run is JSON
(``--log-format json``, which ``--agent-mode`` sets), the line is a JSON log
record instead, so a script can read every line of stderr as JSON.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from cja_auto_sdr.core.constants import CREDENTIAL_FIELDS, ENV_VAR_MAPPING, HIDDEN_VALUE_DISPLAY
from cja_auto_sdr.core.error_policies import RECOVERABLE_DOTENV_BOOTSTRAP_EXCEPTIONS
from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.core.json_io import dumps_json, parse_json

if TYPE_CHECKING:
    from cja_auto_sdr.core.logging import AnyLogger

__all__ = [
    "CONFIG_CHECK_SCHEMA",
    "LIVE_TEST_SCHEMA",
    "NOTION_DOTENV_NAMES",
    "PRODUCT",
    "STANDARD_FIELDS",
    "TOOL_NAME",
    "dotenv_disabled",
    "emit_error",
    "emit_notice",
    "emit_warning",
    "forget_shown_messages",
    "lookup_flags",
    "make_private_dirs",
    "mask_client_id",
    "note_file_keys",
    "notion_setting",
    "read_dotenv_settings",
    "readable_by_others",
    "reset_credential_notice_state",
    "set_json_log_lines",
    "set_lookup_flags",
    "stderr_debug_logger",
    "variable_names",
    "warn_if_readable_by_others",
]

# Names used in the JSON shapes of the standard.
CONFIG_CHECK_SCHEMA = "adobe-credentials/v1/config-check"
LIVE_TEST_SCHEMA = "adobe-credentials/v1/live-test"
TOOL_NAME = "cja_auto_sdr"
PRODUCT = "cja"

# The four credential fields of the standard, in the order they are reported.
STANDARD_FIELDS: tuple[str, ...] = ("org_id", "client_id", "secret", "scopes")

# A run can use several processes, e.g. batch workers. Each line is shown once
# for the whole run, so the lines already shown are kept in this variable, which
# child processes inherit.
SHOWN_MESSAGES_VARIABLE = "_CJA_AUTO_SDR_SHOWN_MESSAGES"

# "json" when the notice and warning lines are JSON log records, "text" when they are
# plain lines. main() sets it once the options are read. It is an environment variable
# for the same reason as the one above: worker processes inherit it.
LINE_FORMAT_VARIABLE = "_CJA_AUTO_SDR_NOTICE_FORMAT"

# Whether --profile and --config-file were given, as JSON. main() sets it once the
# options are read, because the lookup order depends on them. Worker processes
# inherit it. It is not set when the tool is used as a library.
LOOKUP_FLAGS_VARIABLE = "_CJA_AUTO_SDR_LOOKUP_FLAGS"
NOTICE_LOGGER_NAME = "cja_auto_sdr.credentials"

_CLIENT_ID_VISIBLE_CHARS = 4
_GROUP_OR_OTHER_READ = 0o044
_PRIVATE_DIR_MODE = 0o700


def mask_client_id(client_id: object) -> str:
    """Return the client ID as its first 4 characters, ``****``, and its last 4.

    A client ID of 8 characters or fewer is shown as ``****``. Every place that
    shows a client ID calls this function.
    """
    text = client_id if isinstance(client_id, str) else ""
    if len(text) <= _CLIENT_ID_VISIBLE_CHARS * 2:
        return HIDDEN_VALUE_DISPLAY
    # cja-rule: allow CJA012 this is the mask of the client ID
    return f"{text[:_CLIENT_ID_VISIBLE_CHARS]}{HIDDEN_VALUE_DISPLAY}{text[-_CLIENT_ID_VISIBLE_CHARS:]}"


def variable_names(fields: Iterable[str]) -> str:
    """Return the environment variable names for *fields*, e.g. ``SECRET, SCOPES``."""
    return ", ".join(ENV_VAR_MAPPING.get(name, name.upper()) for name in fields)


# ==================== NOTICE AND WARNING LINES ====================


def _message_token(code: str, dedupe_key: str) -> str:
    return hashlib.sha256(f"{code}|{dedupe_key}".encode()).hexdigest()[:16]


def set_json_log_lines(enabled: bool) -> None:
    """Say whether the lines of this run are JSON log records or plain text."""
    os.environ[LINE_FORMAT_VARIABLE] = "json" if enabled else "text"


def _command_line_asks_for_json_logs() -> bool:
    """Read the log format from the command line and LOG_FORMAT, for a line that comes early."""
    words = sys.argv[1:]
    chosen = os.environ.get("LOG_FORMAT", "")
    agent_mode = False
    for index, word in enumerate(words):
        # cja-rule: allow CJA010 a line before the options are read; main() sets the format later
        if word == "--agent-mode":
            agent_mode = True
        # cja-rule: allow CJA010 a line before the options are read; main() sets the format later
        elif word == "--log-format" and index + 1 < len(words):
            chosen = words[index + 1]
        elif word.startswith("--log-format="):
            chosen = word.split("=", 1)[1]
    # cja-rule: allow CJA010 a line before the options are read; main() sets the format later
    explicit = any(word == "--log-format" or word.startswith("--log-format=") for word in words)
    if agent_mode and not explicit:
        return True
    return chosen.strip().lower() == "json"


def _json_log_lines() -> bool:
    chosen = os.environ.get(LINE_FORMAT_VARIABLE)
    if chosen in ("json", "text"):
        return chosen == "json"
    # No one has said yet, e.g. a line that comes before main() has read the options.
    return _command_line_asks_for_json_logs()


class _CurrentStderrHandler(logging.StreamHandler[TextIO]):
    """A handler that writes to whatever ``sys.stderr`` is when the record comes."""

    def __init__(self) -> None:
        logging.Handler.__init__(self)

    @property
    def stream(self) -> TextIO:
        return sys.stderr

    @stream.setter
    def stream(self, _value: object) -> None:
        """Ignore the stream that ``StreamHandler`` wants to keep."""


def _notice_logger() -> logging.Logger:
    """Return the logger of the JSON records: the repo's JSON formatter and filter, on stderr.

    The logger has its own handler and does not pass records on. The lines therefore
    go to stderr in every command, also in one that sends its other log records to
    stdout or that never sets up logging, and stdout stays free for the output.
    """
    logger = logging.getLogger(NOTICE_LOGGER_NAME)
    if not any(isinstance(handler, _CurrentStderrHandler) for handler in logger.handlers):
        from cja_auto_sdr.core.logging import JSONFormatter, SensitiveDataFilter

        handler = _CurrentStderrHandler()
        handler.setFormatter(JSONFormatter())
        handler.addFilter(SensitiveDataFilter())
        logger.addHandler(handler)
        logger.propagate = False
    # A notice is never hidden by --log-level, as the plain line is not.
    logger.setLevel(logging.WARNING)
    logger.disabled = False
    return logger


def stderr_debug_logger(name: str) -> logging.Logger:
    """Return a logger that writes every record, also a debug line, to stderr.

    It is for a command that never sets up logging, e.g. ``--show-config``, when the
    person asks for ``--log-level DEBUG``. The lines follow the log format of the run,
    and they never go to stdout.
    """
    logger = logging.getLogger(name)
    for handler in [item for item in logger.handlers if isinstance(item, _CurrentStderrHandler)]:
        logger.removeHandler(handler)
    from cja_auto_sdr.core.logging import JSONFormatter, SensitiveDataFilter

    handler = _CurrentStderrHandler()
    handler.setFormatter(
        JSONFormatter() if _json_log_lines() else logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    )
    handler.addFilter(SensitiveDataFilter())
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.disabled = False
    return logger


def _emit_once(
    label: str,
    code: str,
    message: str,
    dedupe_key: str | None,
    missing: list[str] | None = None,
    *,
    level: int = logging.WARNING,
) -> bool:
    token = _message_token(code, dedupe_key if dedupe_key is not None else message)
    shown = [item for item in os.environ.get(SHOWN_MESSAGES_VARIABLE, "").split(",") if item]
    if token in shown:
        return False
    shown.append(token)
    os.environ[SHOWN_MESSAGES_VARIABLE] = ",".join(shown)
    if _json_log_lines():
        extra: dict[str, Any] = {"code": code, "kind": label.lower()}
        if missing:
            extra["missing"] = list(missing)
        _notice_logger().log(level, "%s", message, extra=extra)
    else:
        sys.stderr.write(f"{label} [{code}]: {message}\n")
    return True


def emit_notice(
    code: str,
    message: str,
    *,
    dedupe_key: str | None = None,
    missing: list[str] | None = None,
) -> bool:
    """Print one notice line on stderr, once per run. Returns True when it was printed.

    A notice says something about the lookup that changes no result. *code* is a notice
    code of the standard. *missing* names the fields of a partial source. The
    message names them too, and a JSON log record also has them in ``missing``.
    """
    return _emit_once("Notice", code, message, dedupe_key, missing)


def emit_warning(code: str, message: str, *, dedupe_key: str | None = None) -> bool:
    """Print one warning line on stderr, once per run. Returns True when it was printed.

    *code* is ``file_readable_by_others`` or ``unknown_key`` from the standard, or a
    code of this tool: ``upper_case_key``, ``profile_dotenv_not_read``, ``dotenv_unreadable``,
    ``dotenv_name_not_read`` and ``dotenv_value_read_as_written``. The standard does not
    list the codes of this tool.
    """
    return _emit_once("Warning", code, message, dedupe_key)


def emit_error(code: str, message: str, *, missing: list[str] | None = None) -> bool:
    """Print one error line on stderr, once per run: ``Error [code]: message``. Returns True when printed.

    The line is for an error that stops a credential lookup. *code* is an error code of
    the standard, e.g. ``partial_source``. A tool that runs this one as a child process
    can pass the line through by its fixed start. With JSON log lines it is a JSON log
    record at the level ``ERROR``, with ``code``, ``kind`` set to ``error``, and
    ``missing`` for a partial source. The message never holds any part of a secret.
    """
    return _emit_once("Error", code, message, None, missing, level=logging.ERROR)


def set_lookup_flags(*, profile_from_flag: bool, config_file_given: bool) -> None:
    """Say whether ``--profile`` and ``--config-file`` were given in this run."""
    os.environ[LOOKUP_FLAGS_VARIABLE] = dumps_json(
        {"profile_from_flag": bool(profile_from_flag), "config_file_given": bool(config_file_given)}
    )


def lookup_flags() -> tuple[bool, bool] | None:
    """Return ``(profile_from_flag, config_file_given)``, or None when main() did not set them."""
    try:
        flags = parse_json(os.environ.get(LOOKUP_FLAGS_VARIABLE, ""))
    except ValueError:
        return None
    if not isinstance(flags, dict):
        return None
    profile_from_flag, config_file_given = flags.get("profile_from_flag"), flags.get("config_file_given")
    if not isinstance(profile_from_flag, bool) or not isinstance(config_file_given, bool):
        return None
    return profile_from_flag, config_file_given


def forget_shown_messages() -> None:
    """Forget the lines already shown.

    ``main()`` calls this when a run starts, so a record that the run inherited
    from another run of the tool cannot hide a line. Worker processes do not
    call it, so they keep the lines that the main process already showed. The
    format of the lines is forgotten too, and ``main()`` sets it again.
    """
    os.environ.pop(SHOWN_MESSAGES_VARIABLE, None)
    os.environ.pop(LINE_FORMAT_VARIABLE, None)
    os.environ.pop(LOOKUP_FLAGS_VARIABLE, None)


def reset_credential_notice_state() -> None:
    """Forget the lines already shown and the options of the lookup. Tests call this."""
    forget_shown_messages()


# ==================== FILE AND FOLDER MODES ====================


def _file_modes_apply() -> bool:
    """Return False on Windows, where the mode bits do not describe access."""
    return os.name != "nt"


def readable_by_others(path: str | Path) -> bool:
    """Return True when the group or other users can read the file at *path*.

    The mode of a symlink's target is the one that counts. The check is skipped
    on Windows, where the mode bits do not describe access.
    """
    if not _file_modes_apply():
        return False
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return bool(mode & _GROUP_OR_OTHER_READ)


def warn_if_readable_by_others(path: str | Path) -> bool:
    """Warn once per run when the credential file at *path* can be read by others."""
    if not readable_by_others(path):
        return False
    shown_path = os.path.abspath(path)
    emit_warning(
        "file_readable_by_others",
        f"Other users of this computer can read the credential file {shown_path}. Run: chmod 600 {shown_path}",
        dedupe_key=shown_path,
    )
    return True


def make_private_dirs(path: Path) -> None:
    """Create *path* and its missing parents. Each folder that is created gets mode 0700.

    A folder that already exists keeps its mode. The mode is not set on Windows.
    """
    missing: list[Path] = []
    current = path
    while not os.path.exists(current):
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    for part in reversed(missing):
        # Each folder gets its mode when it is created, so it is never open to other
        # users, also not for a moment. A folder that another process made first is
        # left as it is.
        try:
            if _file_modes_apply():
                part.mkdir(mode=_PRIVATE_DIR_MODE)
            else:
                # cja-rule: allow CJA035 this is the Windows branch of make_private_dirs()
                part.mkdir()
        except FileExistsError:  # noqa: S112 - the folder exists, which is the goal
            continue
        if _file_modes_apply():
            # The mode given to mkdir is cut by the umask, so set the exact mode too.
            os.chmod(part, _PRIVATE_DIR_MODE)  # noqa: TID251 - mkdir gave the mode, and the umask can cut it
    if not os.path.isdir(path):
        raise FileExistsError(f"{path} exists and is not a folder")


# ==================== FILE KEYS ====================


def note_file_keys(payload: Mapping[str, Any], path: str | Path, logger: AnyLogger) -> None:
    """Report the keys of a credential file that the tool does not read.

    A key the tool does not know gives one debug line that names the key. A
    credential key in upper case, e.g. ``ORG_ID``, also gives a warning, because
    file keys are lower case and the key was not read. ``upper_case_key`` is a
    code of this tool. Version 1 of the standard no longer lists it.
    """
    known = CREDENTIAL_FIELDS["all"]
    for key in payload:
        if key in known:
            continue
        logger.debug("Ignoring unknown key '%s' in %s", key, path)
        if isinstance(key, str) and key != key.lower() and key.lower() in known:
            shown_path = os.path.abspath(path)
            emit_warning(
                "upper_case_key",
                f"{shown_path} holds the key {key}. File keys are lower case, so this key was not read. "
                f"Rename it to {key.lower()}.",
                dedupe_key=f"{shown_path}|{key}",
            )


# ==================== OTHER SETTINGS IN .ENV ====================


def dotenv_disabled() -> bool:
    """Return True when ``PYTHON_DOTENV_DISABLED`` is set to a true value. The tool then reads no ``.env`` file."""
    return os.environ.get("PYTHON_DOTENV_DISABLED", "").casefold() in {"1", "true", "t", "yes", "y"}


# The Notion settings that ``.env`` in the working folder can give.
NOTION_DOTENV_NAMES: tuple[str, ...] = (
    "NOTION_TOKEN",
    "NOTION_PARENT_PAGE_ID",
    "NOTION_DATABASE_ID",
    "NOTION_DATABASE_TITLE",
)


def notion_setting(name: str) -> str | None:
    """Return a Notion setting: the environment variable *name*, else its value in ``.env``.

    ``.env`` is read in the working folder only, and its value is never put into the
    environment (rule L3.1 of the Adobe credentials standard). A variable that is set
    in the environment comes first. *name* must be one of ``NOTION_DOTENV_NAMES``.
    """
    if name not in NOTION_DOTENV_NAMES:
        raise ValueError(f"{name} is not a Notion setting")
    return os.environ.get(name) or read_dotenv_settings([name]).get(name)


_DOTENV_READ_EXCEPTIONS: tuple[type[Exception], ...] = (ImportError, *RECOVERABLE_DOTENV_BOOTSTRAP_EXCEPTIONS)


def read_dotenv_settings(names: Iterable[str]) -> dict[str, str]:
    """Return the values that ``.env`` in the working folder gives for *names*. Never raises.

    This is for settings that are not credential fields, e.g. the Notion variables.
    The file is not loaded into the environment, parent folders are not searched,
    and each value is read as written. The credential lookup reads the file on its
    own, in ``core.credentials``. A credential name in *names* is left out, so this
    function can never hand a credential field to the environment.
    """
    if dotenv_disabled():
        return {}
    path = os.path.join(os.getcwd(), ".env")
    if not os.path.isfile(path):
        return {}
    try:
        from dotenv import dotenv_values

        written = dotenv_values(path, interpolate=False, encoding="utf-8-sig")
    except _DOTENV_READ_EXCEPTIONS as e:
        logging.getLogger(__name__).debug("Cannot read %s for other settings: %s", path, error_text(e))
        return {}
    blocked = {*ENV_VAR_MAPPING.values(), "CJA_PROFILE"}
    wanted = set(names) - blocked
    return {name: value for name, value in written.items() if name in wanted and isinstance(value, str) and value}

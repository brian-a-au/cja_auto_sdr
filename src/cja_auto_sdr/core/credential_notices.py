"""Shared helpers for the Adobe credentials standard, version 1.

This module holds the one client ID mask, the notice and warning lines, the
file mode checks, and the ``.env`` bootstrap with the record of what it loaded.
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
import json
import logging
import os
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cja_auto_sdr.core.constants import CREDENTIAL_FIELDS, ENV_VAR_MAPPING, HIDDEN_VALUE_DISPLAY
from cja_auto_sdr.core.error_policies import RECOVERABLE_DOTENV_BOOTSTRAP_EXCEPTIONS

__all__ = [
    "CONFIG_CHECK_SCHEMA",
    "LIVE_TEST_SCHEMA",
    "PRODUCT",
    "STANDARD_FIELDS",
    "STRICT_LOOKUP_RELEASE",
    "TOOL_NAME",
    "DotenvSnapshot",
    "bootstrap_dotenv",
    "dotenv_replaced_names",
    "dotenv_snapshot",
    "dotenv_value_replaced_message",
    "emit_notice",
    "emit_warning",
    "environment_field_origins",
    "forget_shown_messages",
    "lookup_flags",
    "make_private_dirs",
    "mask_client_id",
    "note_file_keys",
    "notice_dotenv_values_replaced",
    "record_dotenv_load",
    "reset_credential_notice_state",
    "set_json_log_lines",
    "set_lookup_flags",
    "stderr_debug_logger",
    "variable_names",
    "warn_if_dotenv_readable_by_others",
    "warn_if_readable_by_others",
]

# Names used in the JSON shapes of the standard.
CONFIG_CHECK_SCHEMA = "adobe-credentials/v1/config-check"
LIVE_TEST_SCHEMA = "adobe-credentials/v1/live-test"
TOOL_NAME = "cja_auto_sdr"
PRODUCT = "cja"

# The release that applies the strict lookup rules of the Adobe credentials standard.
STRICT_LOOKUP_RELEASE = "3.15"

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

# The .env file that the main process loaded and the names of the variables that it
# set, as JSON. Worker processes inherit it, see record_dotenv_load().
DOTENV_RECORD_VARIABLE = "_CJA_AUTO_SDR_DOTENV_RECORD"

# Whether --profile and --config-file were given, as JSON. main() sets it once the
# options are read, so the lookup can say what release 3.15 will do. Worker processes
# inherit it. It is not set when the tool is used as a library.
LOOKUP_FLAGS_VARIABLE = "_CJA_AUTO_SDR_LOOKUP_FLAGS"
NOTICE_LOGGER_NAME = "cja_auto_sdr.credentials"

_CLIENT_ID_VISIBLE_CHARS = 4
_GROUP_OR_OTHER_READ = 0o044
_PRIVATE_DIR_MODE = 0o700


def mask_client_id(client_id: Any) -> str:
    """Return the client ID as its first 4 characters, ``****``, and its last 4.

    A client ID of 8 characters or fewer is shown as ``****``. Every place that
    shows a client ID calls this function.
    """
    text = client_id if isinstance(client_id, str) else ""
    if len(text) <= _CLIENT_ID_VISIBLE_CHARS * 2:
        return HIDDEN_VALUE_DISPLAY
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
        if word == "--agent-mode":
            agent_mode = True
        elif word == "--log-format" and index + 1 < len(words):
            chosen = words[index + 1]
        elif word.startswith("--log-format="):
            chosen = word.split("=", 1)[1]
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


class _CurrentStderrHandler(logging.StreamHandler):
    """A handler that writes to whatever ``sys.stderr`` is when the record comes."""

    def __init__(self) -> None:
        logging.Handler.__init__(self)

    @property
    def stream(self) -> Any:
        return sys.stderr

    @stream.setter
    def stream(self, _value: Any) -> None:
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
        _notice_logger().warning("%s", message, extra=extra)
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

    A notice says that a later release will act differently. *code* is a notice
    code of the standard, or a code of this tool: ``config_file_not_read``,
    ``dotenv_in_parent_folder`` and ``dotenv_sets_profile_variable``. The code
    ``variable_name_case`` is for a later version of the standard's codes file. *missing* names the fields of a partial source. The
    message names them too, and a JSON log record also has them in ``missing``.
    """
    return _emit_once("Notice", code, message, dedupe_key, missing)


def emit_warning(code: str, message: str, *, dedupe_key: str | None = None) -> bool:
    """Print one warning line on stderr, once per run. Returns True when it was printed.

    *code* is ``file_readable_by_others`` or ``unknown_key`` from the standard, or a
    code of this tool: ``upper_case_key`` and ``profile_config_not_read``. The
    standard does not list the codes of this tool.
    """
    return _emit_once("Warning", code, message, dedupe_key)


def set_lookup_flags(*, profile_from_flag: bool, config_file_given: bool) -> None:
    """Say whether ``--profile`` and ``--config-file`` were given in this run."""
    os.environ[LOOKUP_FLAGS_VARIABLE] = json.dumps(
        {"profile_from_flag": bool(profile_from_flag), "config_file_given": bool(config_file_given)}
    )


def lookup_flags() -> tuple[bool, bool] | None:
    """Return ``(profile_from_flag, config_file_given)``, or None when main() did not set them."""
    try:
        flags = json.loads(os.environ.get(LOOKUP_FLAGS_VARIABLE, ""))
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
    format of the lines is forgotten too, and ``main()`` sets it again. The same
    goes for the ``.env`` record, which the bootstrap of this run writes again.
    """
    os.environ.pop(SHOWN_MESSAGES_VARIABLE, None)
    os.environ.pop(LINE_FORMAT_VARIABLE, None)
    os.environ.pop(DOTENV_RECORD_VARIABLE, None)
    os.environ.pop(LOOKUP_FLAGS_VARIABLE, None)


def reset_credential_notice_state() -> None:
    """Forget the lines already shown and the ``.env`` record. Tests call this."""
    global _dotenv_record  # noqa: PLW0603
    forget_shown_messages()
    _dotenv_record = None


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
                part.mkdir()
        except FileExistsError:
            continue
        if _file_modes_apply():
            # The mode given to mkdir is cut by the umask, so set the exact mode too.
            os.chmod(part, _PRIVATE_DIR_MODE)
    if not os.path.isdir(path):
        raise FileExistsError(f"{path} exists and is not a folder")


# ==================== FILE KEYS ====================


def note_file_keys(payload: Mapping[str, Any], path: str | Path, logger: logging.Logger) -> None:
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


# ==================== THE .ENV RECORD ====================

# The path of the .env file that the bootstrap loaded, and the names of the
# variables that it set. None when the bootstrap did not run in this process.
_dotenv_record: tuple[str, frozenset[str]] | None = None


@dataclass(frozen=True)
class DotenvSnapshot:
    """What is known about the ``.env`` file of this run."""

    path: str | None = None
    values: dict[str, str] = field(default_factory=dict)
    # The names of the variables that the file set in this process. None when that
    # is not known, e.g. in a worker process that inherited its environment.
    loaded_names: frozenset[str] | None = None

    def credential_fields(self) -> list[str]:
        """Return the credential fields that the file holds a value for."""
        return [name for name, variable in ENV_VAR_MAPPING.items() if (self.values.get(variable) or "").strip()]

    def supplied(self, variable: str) -> bool:
        """Return True when the value of *variable* in the environment came from the file."""
        value = os.environ.get(variable)
        if value is None:
            return False
        if self.loaded_names is not None:
            return variable in self.loaded_names
        return self.values.get(variable) == value


def _inherited_dotenv_record() -> tuple[str, frozenset[str]] | None:
    """Return the record that the main process of this run left for its worker processes."""
    try:
        path, names = json.loads(os.environ.get(DOTENV_RECORD_VARIABLE, ""))
    except (TypeError, ValueError):
        return None
    if not isinstance(path, str) or not isinstance(names, list):
        return None
    return path, frozenset(name for name in names if isinstance(name, str))


def record_dotenv_load(path: str, loaded_names: Iterable[str]) -> None:
    """Remember the ``.env`` file that was loaded and the variables that it set.

    The record is also kept in the environment. A worker process inherits the
    variables that the file set, so its own load of the file sets nothing. With
    the inherited record it still knows which variables came from the file.
    """
    global _dotenv_record  # noqa: PLW0603
    names = frozenset(loaded_names)
    earlier = _dotenv_record if _dotenv_record is not None else _inherited_dotenv_record()
    if earlier is not None and earlier[0] == path:
        names |= earlier[1]
    _dotenv_record = (path, names)
    os.environ[DOTENV_RECORD_VARIABLE] = json.dumps([path, sorted(names)])


def bootstrap_dotenv(logger: logging.Logger) -> None:
    """Load .env variables into the environment. Variables that are already set are kept."""
    try:
        from dotenv import find_dotenv, load_dotenv
    except ImportError:
        logger.debug("python-dotenv not installed (.env files will not be auto-loaded)")
        return
    except RECOVERABLE_DOTENV_BOOTSTRAP_EXCEPTIONS as e:
        logger.debug("Failed to import python-dotenv for .env auto-loading: %s", e)
        return

    if _dotenv_disabled():
        # python-dotenv loads nothing in this case, so the file is not looked for either.
        logger.debug(".env file not read, because PYTHON_DOTENV_DISABLED is set")
        return

    try:
        dotenv_path = find_dotenv(usecwd=True)
        names_before = set(os.environ)
        dotenv_loaded = load_dotenv(dotenv_path)
        if isinstance(dotenv_path, str) and dotenv_path:
            # Remember which variables came from the file, so the config check can name it.
            record_dotenv_load(dotenv_path, set(os.environ) - names_before)
        if dotenv_loaded:
            logger.debug(".env file found and loaded")
        else:
            logger.debug(".env file not found (python-dotenv available but no .env file)")
    except RECOVERABLE_DOTENV_BOOTSTRAP_EXCEPTIONS as e:
        logger.debug("Failed to load .env via python-dotenv: %s", e)


def _dotenv_disabled() -> bool:
    # python-dotenv skips every load when this variable is set to a true value.
    return os.environ.get("PYTHON_DOTENV_DISABLED", "").casefold() in {"1", "true", "t", "yes", "y"}


def dotenv_snapshot() -> DotenvSnapshot:
    """Return the ``.env`` file of this run, with its values. Never raises."""
    try:
        from dotenv import dotenv_values, find_dotenv
    except ImportError:
        return DotenvSnapshot()

    if _dotenv_disabled():
        # The run reads no .env file, so there is none to report.
        return DotenvSnapshot()

    try:
        if _dotenv_record is not None:
            path, loaded_names = _dotenv_record
        else:
            # The bootstrap did not run in this process. Look where it would look.
            path, loaded_names = find_dotenv(usecwd=True), None
        if not isinstance(path, str) or not path:
            return DotenvSnapshot()
        values = {key: value for key, value in dotenv_values(path).items() if isinstance(value, str)}
    except (OSError, ValueError):
        return DotenvSnapshot()
    return DotenvSnapshot(path=path, values=values, loaded_names=loaded_names)


def environment_field_origins(snapshot: DotenvSnapshot | None = None) -> dict[str, str]:
    """Return where each credential variable that is set came from.

    The result maps a field name to ``"dotenv"`` when the ``.env`` file set the
    variable, and to ``"environment"`` when the variable was already set.
    """
    snapshot = snapshot if snapshot is not None else dotenv_snapshot()
    origins: dict[str, str] = {}
    for name, variable in ENV_VAR_MAPPING.items():
        value = os.environ.get(variable)
        if not value or not value.strip():
            continue
        origins[name] = "dotenv" if snapshot.supplied(variable) else "environment"
    return origins


def dotenv_replaced_names(snapshot: DotenvSnapshot | None = None) -> list[str]:
    """Return the variables whose value python-dotenv changed when it loaded the ``.env`` file.

    python-dotenv replaces ``${NAME}`` in a value with the value of a variable, or
    with empty text when the variable is not set. A variable counts when the file
    set it and its value in the environment differs from the value as written.
    """
    snapshot = snapshot if snapshot is not None else dotenv_snapshot()
    if not snapshot.path:
        return []
    try:
        from dotenv import dotenv_values

        written = dotenv_values(snapshot.path, interpolate=False)
    except (ImportError, OSError, ValueError):
        return []
    return sorted(
        name
        for name, value in written.items()
        if isinstance(value, str) and snapshot.supplied(name) and os.environ.get(name) != value
    )


def dotenv_value_replaced_message(path: str, names: Iterable[str]) -> str:
    """Return the notice text for values in ``.env`` that this release fills in. It names no value."""
    return (
        f"{path} holds ${{NAME}} in the value of {', '.join(names)}. This run replaces it with the value "
        "of a variable, or with empty text when the variable is not set. "
        f"Release {STRICT_LOOKUP_RELEASE} will read each value in .env as written."
    )


def notice_dotenv_values_replaced(snapshot: DotenvSnapshot | None = None) -> bool:
    """Print the ``dotenv_value_replaced`` notice when the ``.env`` load filled in a value."""
    snapshot = snapshot if snapshot is not None else dotenv_snapshot()
    names = dotenv_replaced_names(snapshot)
    if not names or not snapshot.path:
        return False
    return emit_notice(
        "dotenv_value_replaced",
        dotenv_value_replaced_message(snapshot.path, names),
        dedupe_key=f"{snapshot.path}|{','.join(names)}",
    )


def warn_if_dotenv_readable_by_others(snapshot: DotenvSnapshot | None = None) -> bool:
    """Warn when the ``.env`` file gave a credential variable and others can read the file.

    A command calls this when it uses the credential of the environment variables.
    """
    snapshot = snapshot if snapshot is not None else dotenv_snapshot()
    if not snapshot.path or "dotenv" not in environment_field_origins(snapshot).values():
        return False
    return warn_if_readable_by_others(snapshot.path)

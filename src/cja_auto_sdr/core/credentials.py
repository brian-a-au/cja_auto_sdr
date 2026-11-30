"""Credential loading and resolution helpers for CJA Auto SDR."""

from __future__ import annotations

import json
import logging
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cja_auto_sdr.core.config_validation import validate_credentials
from cja_auto_sdr.core.constants import (
    BANNER_WIDTH,
    CREDENTIAL_FIELDS,
    ENV_VAR_MAPPING,
)
from cja_auto_sdr.core.credential_notices import (
    STANDARD_FIELDS,
    STRICT_LOOKUP_RELEASE,
    DotenvSnapshot,
    dotenv_snapshot,
    emit_notice,
    environment_field_origins,
    lookup_flags,
    note_file_keys,
    variable_names,
    warn_if_dotenv_readable_by_others,
    warn_if_readable_by_others,
)
from cja_auto_sdr.core.exceptions import (
    CredentialSourceError,
    ProfileConfigError,
    ProfileNotFoundError,
)


def normalize_credential_value(value: Any) -> str:
    """Normalize a credential value consistently across all sources.

    Handles stripping whitespace and quotes from values.

    Args:
        value: The value to normalize (can be any type)

    Returns:
        Normalized string value
    """
    if value is None:
        return ""
    s = str(value).strip()
    # Remove surrounding quotes (common in .env files)
    if len(s) >= 2 and ((s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'"))):
        s = s[1:-1]
    return s


_SCOPES_TOKEN_SPLIT_RE = re.compile(r"[\s,]+")


def _normalize_scope_tokens(value: Any) -> list[str]:
    """Return normalized scope tokens from string or iterable inputs."""
    if value is None:
        return []

    if isinstance(value, str):
        normalized = normalize_credential_value(value)
        return [token for token in _SCOPES_TOKEN_SPLIT_RE.split(normalized) if token]

    if isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray, dict)):
        tokens: list[str] = []
        for item in value:
            tokens.extend(_normalize_scope_tokens(item))
        return tokens

    normalized = normalize_credential_value(value)
    return [normalized] if normalized else []


def normalize_scopes_value(value: Any, *, compact: bool = False) -> str:
    """Normalize the scopes field while preserving legacy string formatting by default."""
    if isinstance(value, str) and not compact:
        return normalize_credential_value(value)
    return ",".join(_normalize_scope_tokens(value))


def normalize_credential_field(name: str, value: Any) -> str:
    """Normalize a credential field according to its expected cjapy contract."""
    if name == "scopes":
        return normalize_scopes_value(value)
    if name == "secret" and isinstance(value, (list, tuple)):
        # cjapy.importConfigFile used secret[0] for list-valued secrets
        for item in value:
            if isinstance(item, str) and item.strip():
                return normalize_credential_value(item)
        return ""
    return normalize_credential_value(value)


def filter_credentials(credentials: dict[str, Any]) -> dict[str, str]:
    """Filter and normalize credentials to known fields only.

    Args:
        credentials: Raw credentials dictionary

    Returns:
        Filtered dictionary with only known credential fields, normalized values
    """
    normalized: dict[str, str] = {}
    for key, value in credentials.items():
        if key not in CREDENTIAL_FIELDS["all"] or not value:
            continue
        normalized_value = normalize_credential_field(key, value)
        if normalized_value:
            normalized[key] = normalized_value
    return normalized


# ==================== CREDENTIAL LOADERS ====================


class CredentialLoader(ABC):
    """Abstract base class for loading credentials from different sources.

    Provides consistent interface and error handling for all credential sources.
    """

    @property
    @abstractmethod
    def source_name(self) -> str:
        """Return the name of this credential source."""

    def load(self, logger: logging.Logger) -> dict[str, str] | None:
        """Load credentials, handling errors gracefully.

        Args:
            logger: Logger instance

        Returns:
            Dictionary of credentials if successful, None otherwise
        """
        try:
            creds = self._load_impl(logger)
            if creds:
                return filter_credentials(creds)
            return None
        except (OSError, json.JSONDecodeError) as e:
            logger.debug("Failed to load credentials from %s: %s", self.source_name, e)
            return None

    @abstractmethod
    def _load_impl(self, logger: logging.Logger) -> dict[str, Any] | None:
        """Implementation-specific loading logic.

        Args:
            logger: Logger instance

        Returns:
            Raw credentials dictionary, or None if not available
        """


class JsonFileCredentialLoader(CredentialLoader):
    """Load credentials from a JSON file."""

    def __init__(self, file_path: Path):
        self.file_path = file_path

    @property
    def source_name(self) -> str:
        return f"json:{self.file_path.name}"

    def _load_impl(self, logger: logging.Logger) -> dict[str, Any] | None:
        if not os.path.exists(self.file_path):
            return None

        warn_if_readable_by_others(self.file_path)
        with open(self.file_path, encoding="utf-8") as f:
            config = json.load(f)

        if isinstance(config, dict):
            note_file_keys(config, self.file_path, logger)
            return config
        return None


class DotenvCredentialLoader(CredentialLoader):
    """Load credentials from a .env file."""

    def __init__(self, file_path: Path):
        self.file_path = file_path

    @property
    def source_name(self) -> str:
        return f"dotenv:{self.file_path.name}"

    def _load_impl(self, _logger: logging.Logger) -> dict[str, Any] | None:
        if not os.path.exists(self.file_path):
            return None

        credentials = {}
        with open(self.file_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, _, value = line.partition("=")
                    key = key.strip().lower()
                    value = value.strip()
                    # Remove quotes
                    if (
                        value
                        and len(value) >= 2
                        and (
                            (value.startswith('"') and value.endswith('"'))
                            or (value.startswith("'") and value.endswith("'"))
                        )
                    ):
                        value = value[1:-1]
                    if key and value:
                        credentials[key] = value

        return credentials or None


class EnvironmentCredentialLoader(CredentialLoader):
    """Load credentials from environment variables."""

    @property
    def source_name(self) -> str:
        return "environment"

    def _load_impl(self, _logger: logging.Logger) -> dict[str, Any] | None:
        credentials = {}
        for config_key, env_var in ENV_VAR_MAPPING.items():
            value = os.environ.get(env_var)
            if value and value.strip():
                credentials[config_key] = value.strip()

        return credentials or None


# ==================== LEVEL 3 NOTICES ====================


def missing_standard_fields(credentials: dict[str, Any] | None) -> list[str]:
    """Return the fields of the four credential fields that *credentials* lacks."""
    present = credentials or {}
    return [name for name in STANDARD_FIELDS if not present.get(name)]


def credential_file_problem(path: str | Path) -> str | None:
    """Say why a JSON credential file cannot be used, or return None when it holds one JSON object.

    The text completes a sentence that starts with the path, e.g. "is not valid JSON".
    The standard reports such a file with the code ``file_unreadable``.
    """
    try:
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
    except FileNotFoundError:
        return "does not exist"
    except IsADirectoryError:
        return "is a folder and not a file"
    except OSError as e:
        return f"cannot be read ({e.strerror or type(e).__name__})"
    except ValueError:
        # json.JSONDecodeError and UnicodeDecodeError are both a ValueError.
        return "is not valid JSON"
    if not isinstance(payload, dict):
        return "does not hold one JSON object"
    return None


def file_unreadable_message(path: str | Path, problem: str) -> str:
    """Return the message of the ``file_unreadable`` error for *path*."""
    return f"The file {path} {problem}. Fix the file, or give the credential in another way."


def no_scopes_message(
    field: str,
    where: str,
    later: StrictLookupResult | None = None,
    today_key: str | None = None,
) -> str:
    """Return the notice text for a source that has the other three fields and no scopes.

    Until the release that applies rule L3.2, the tool still uses such a source.
    *field* is how the source names the field, e.g. ``SCOPES`` for a variable.
    *later* is what release 3.15 will do, and *today_key* names the source that this
    run uses in the same way as ``later.key``. When release 3.15 reports the same
    source as a partial source that lacks only this field, or when *later* is not
    known, the last sentence is the one of release 3.14.0.
    """
    text = f"{field} is missing in {where}. This run uses the credential without {field}, so sign-in cannot start. "
    if later is None or (later.error is None and later.key == today_key and later.missing == (field,)):
        return text + f"Release {STRICT_LOOKUP_RELEASE} will report this as a partial source that lacks {field}."
    return text + f"Release {STRICT_LOOKUP_RELEASE} will {_strict_lookup_clause(later, today_key)}."


def read_config_credentials_quietly(config_path: Path) -> dict[str, str]:
    """Read the credential fields of a config file, with no log line and no warning."""
    try:
        with open(config_path, encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return {}
    return filter_credentials(payload) if isinstance(payload, dict) else {}


def _comparable_credential(credentials: dict[str, str]) -> dict[str, str]:
    comparable = {name: credentials.get(name, "") for name in STANDARD_FIELDS}
    comparable["scopes"] = normalize_scopes_value(comparable["scopes"], compact=True)
    return comparable


def dotenv_and_config_differ(config_file: str | Path) -> tuple[bool, str | None]:
    """Report whether the ``.env`` file and the config file hold different credentials.

    Returns ``(True, path of the .env file)`` when each file holds every field
    that this release needs (org_id, client_id and secret), and one of the four
    credential fields differs. The standard names this notice for two files in
    one folder. This release also reads a ``.env`` file in a parent folder, so
    the check covers that file too.
    """
    snapshot = dotenv_snapshot()
    config_path = Path(config_file)
    if not snapshot.path or not os.path.isfile(config_path):
        return False, None

    from_dotenv = filter_credentials(
        {name: snapshot.values.get(variable) for name, variable in ENV_VAR_MAPPING.items()}
    )
    from_config = read_config_credentials_quietly(config_path)
    required = CREDENTIAL_FIELDS["required"]
    if not all(from_dotenv.get(name) for name in required) or not all(from_config.get(name) for name in required):
        return False, None
    return _comparable_credential(from_dotenv) != _comparable_credential(from_config), snapshot.path


def mixed_environment_message(origins: dict[str, str], dotenv_path: str | None) -> str | None:
    """Return the notice text when the four fields mix the environment and ``.env``, else None."""
    from_environment = [name for name in STANDARD_FIELDS if origins.get(name) == "environment"]
    from_dotenv = [name for name in STANDARD_FIELDS if origins.get(name) == "dotenv"]
    if not from_environment or not from_dotenv:
        return None
    return (
        f"The credential mixes the environment variables ({variable_names(from_environment)}) "
        f"with {dotenv_path or '.env'} ({variable_names(from_dotenv)}). This run uses them together. "
        f"Release {STRICT_LOOKUP_RELEASE} will take all four fields from one source."
    )


def partial_environment_message(
    missing: list[str],
    *,
    next_source: str,
    later: StrictLookupResult | None = None,
    environment_keys: Iterable[str] = (),
    next_key: str | None = None,
) -> str:
    """Return the notice text for a partial set of environment variables that is skipped.

    *later* is what release 3.15 will do. When it reads these variables, from the
    environment or from ``.env`` in the working folder (*environment_keys*), it stops
    with an error, and the last sentence is the one of release 3.14.0. *next_key*
    names the source that this run reads next, in the same way as ``later.key``.
    """
    text = (
        f"The environment variables hold part of a credential. Missing: {variable_names(missing)}. "
        f"This run skips them and {next_source}. "
    )
    if later is None or later.key in set(environment_keys):
        return text + f"Release {STRICT_LOOKUP_RELEASE} will stop with an error instead."
    return (
        text
        + f"Release {STRICT_LOOKUP_RELEASE} will not use them, and it will {_strict_lookup_clause(later, next_key)}."
    )


def dotenv_and_config_message(dotenv_path: str, config_file: str | Path, used: str) -> str:
    """Return the notice text for ``.env`` and a config file that hold different credentials."""
    message = (
        f"{dotenv_path} and {Path(config_file).resolve()} hold different credentials. This run uses {used}. "
        "Keep the credential in one of the two files, so that a later release cannot pick the other one."
    )
    if os.path.realpath(os.path.dirname(os.path.abspath(dotenv_path))) != os.path.realpath(os.getcwd()):
        message += f" Release {STRICT_LOOKUP_RELEASE} will read a .env file in the working folder only."
    return message


def dotenv_and_config_key(dotenv_path: str, config_file: str | Path) -> str:
    """Return the key that shows the ``dotenv_and_config_differ`` notice once per run for two files."""
    return f"{dotenv_path}|{Path(config_file).resolve()}"


def describe_environment_source(origins: dict[str, str], dotenv_path: str | None) -> str:
    """Name the source of a credential that was read from the environment."""
    kinds = {origins.get(name) for name in STANDARD_FIELDS if name in origins}
    if kinds == {"dotenv"}:
        return f"the .env file ({dotenv_path})"
    if "dotenv" in kinds:
        return f"the environment variables together with the .env file ({dotenv_path})"
    return "the environment variables"


# ==================== NOTICES ABOUT THE LOOKUP ORDER OF RULE L3.1 ====================


def _quiet_logger() -> logging.Logger:
    """A logger for the validation helpers, whose warning lines these checks do not show."""
    quiet = logging.getLogger(f"{__name__}.quiet")
    quiet.setLevel(logging.CRITICAL)
    return quiet


def _has_credential_field(credentials: dict[str, str]) -> bool:
    return any(credentials.get(name) for name in STANDARD_FIELDS)


def _same_credential(first: dict[str, str] | None, second: dict[str, str] | None) -> bool:
    return bool(first) and bool(second) and _comparable_credential(first) == _comparable_credential(second)


def _in_working_folder(path: str) -> bool:
    return os.path.realpath(os.path.dirname(os.path.abspath(path))) == os.path.realpath(os.getcwd())


@dataclass(frozen=True)
class StrictLookupResult:
    """What release 3.15 will do in a setup. It holds names and paths, never a value of a field.

    ``key`` names the source in a way that can be compared, e.g. ``environment``,
    ``dotenv:<path>``, ``config:<path>`` or ``profile:<name>``. ``source`` is its text
    for a message. ``missing`` lists the fields that the source lacks, as the source
    names them. ``error`` is set when release 3.15 stops with an error, e.g.
    ``profile_and_config_both_given``.
    """

    key: str | None = None
    source: str | None = None
    missing: tuple[str, ...] = ()
    error: str | None = None


def environment_keys(snapshot: DotenvSnapshot) -> tuple[str, ...]:
    """Return the keys of the sources that release 3.15 reads for the environment step."""
    keys = ["environment"]
    if snapshot.path and _in_working_folder(snapshot.path):
        keys.append(f"dotenv:{snapshot.path}")
    return tuple(keys)


def config_source_key(config_file: str | Path) -> str:
    """Return the key of a config file, as ``StrictLookupResult.key`` names it."""
    return f"config:{Path(config_file).resolve()}"


def environment_source_key(snapshot: DotenvSnapshot) -> str:
    """Return the key of the credential that this run reads from the environment.

    The key is ``dotenv:<path>`` when every field came from ``.env`` in the working
    folder, ``dotenv_parent:<path>`` when every field came from ``.env`` in a parent
    folder, and ``environment`` otherwise.
    """
    origins = environment_field_origins(snapshot)
    kinds = {origins[name] for name in STANDARD_FIELDS if name in origins}
    if kinds == {"dotenv"} and snapshot.path:
        return f"dotenv:{snapshot.path}" if _in_working_folder(snapshot.path) else f"dotenv_parent:{snapshot.path}"
    return "environment"


def _strict_config_result(config_file: str | Path) -> tuple[StrictLookupResult, dict[str, str]]:
    config_path = Path(config_file)
    key, source = config_source_key(config_path), f"the config file ({config_path.resolve()})"
    if credential_file_problem(config_path):
        return StrictLookupResult(key, source, error="file_unreadable"), {}
    found = read_config_credentials_quietly(config_path)
    if not _has_credential_field(found):
        return StrictLookupResult(key, source, error="no_credential"), {}
    return StrictLookupResult(key, source, tuple(missing_standard_fields(found))), found


def _strict_below_profile(
    config_file: str | Path, snapshot: DotenvSnapshot
) -> tuple[StrictLookupResult, dict[str, str]]:
    """Follow the lookup of release 3.15 after the profile step. Nothing is printed or logged.

    Release 3.15 reads the environment variables that were set before the run, then
    ``.env`` in the working folder as a source of its own, then the default config
    file. It uses the first source that holds one of the four fields, and it stops
    with an error when that source lacks one of them.
    """
    before_run = filter_credentials(
        {
            name: os.environ.get(variable)
            for name, variable in ENV_VAR_MAPPING.items()
            if not snapshot.supplied(variable)
        }
    )
    if _has_credential_field(before_run):
        missing = tuple(ENV_VAR_MAPPING[name] for name in missing_standard_fields(before_run))
        return StrictLookupResult("environment", "the environment variables", missing), before_run
    if snapshot.path and _in_working_folder(snapshot.path):
        found = filter_credentials({name: snapshot.values.get(variable) for name, variable in ENV_VAR_MAPPING.items()})
        if _has_credential_field(found):
            missing = tuple(ENV_VAR_MAPPING[name] for name in missing_standard_fields(found))
            return StrictLookupResult(f"dotenv:{snapshot.path}", f"the .env file ({snapshot.path})", missing), found
    if os.path.exists(config_file):
        return _strict_config_result(config_file)
    return StrictLookupResult(error="no_credential"), {}


def strict_lookup_below_profile(
    config_file: str | Path, snapshot: DotenvSnapshot
) -> tuple[dict[str, str] | None, str | None]:
    """Return the credential that release 3.15 finds after the profile step, and the name of its source.

    The result is ``(None, None)`` when release 3.15 would find no complete credential.
    """
    result, found = _strict_below_profile(config_file, snapshot)
    if result.error or result.missing:
        return None, None
    return found, result.source


def strict_lookup_result(
    *,
    profile: str | None,
    profile_from_flag: bool,
    config_file: str | Path,
    config_file_given: bool,
    snapshot: DotenvSnapshot | None = None,
) -> StrictLookupResult:
    """Return what release 3.15 will do in this setup, following the order of rule L3.1.

    ``--profile`` or ``--config-file`` comes first, and both together are an error.
    Then ``CJA_PROFILE``, which ``.env`` can no longer set. Then the steps of
    ``_strict_below_profile``. Nothing is printed or logged.
    """
    snapshot = snapshot if snapshot is not None else dotenv_snapshot()
    profile_counts = bool(profile) and (profile_from_flag or not snapshot.supplied("CJA_PROFILE"))
    if profile and profile_from_flag and config_file_given:
        return StrictLookupResult(error="profile_and_config_both_given")
    if config_file_given and not (profile and profile_from_flag):
        return _strict_config_result(config_file)[0]
    if profile and profile_counts:
        from cja_auto_sdr.core.profiles import read_profile_credentials_quietly

        key, source = f"profile:{profile}", f"the profile {profile}"
        found = read_profile_credentials_quietly(profile)
        if not found:
            return StrictLookupResult(key, source, error="profile")
        return StrictLookupResult(key, source, tuple(missing_standard_fields(found)))
    return _strict_below_profile(config_file, snapshot)[0]


def _strict_lookup_clause(later: StrictLookupResult, today_key: str | None) -> str:
    """Return what release 3.15 will do, as words that follow "Release 3.15 will"."""
    same = later.key is not None and later.key == today_key
    if later.error == "profile_and_config_both_given":
        return "stop with an error, because --profile and --config-file are both given"
    if later.error and later.source:
        reason = ", because the file cannot be used" if later.error == "file_unreadable" else ""
        return f"read {later.source} instead and stop with an error{reason}"
    if later.error:
        return "find no credential and stop with an error"
    if later.missing:
        lacks = f"a partial source that lacks {', '.join(later.missing)}"
        return f"report {later.source} as {lacks}" if same else f"read {later.source} instead and report it as {lacks}"
    return f"also use {later.source}" if same else f"use {later.source} instead"


def _later_result(later_source: str | None) -> str:
    if later_source:
        return f"it will use {later_source} instead."
    return "it will not find a complete credential."


def config_file_not_read_message(config_file: str | Path, used: str, problem: str | None, missing: list[str]) -> str:
    """Return the notice text for a config file that was given and that the environment variables beat."""
    path = Path(config_file).resolve()
    message = (
        f"--config-file names {path}, but this run uses {used} and does not read that file. "
        f"Release {STRICT_LOOKUP_RELEASE} will use the config file instead."
    )
    if problem:
        message += f" The file {problem}, so release {STRICT_LOOKUP_RELEASE} will stop with an error."
    elif missing:
        message += f" The file lacks {', '.join(missing)}, so release {STRICT_LOOKUP_RELEASE} will stop with an error."
    return message


def dotenv_in_parent_folder_message(dotenv_path: str, *, with_environment: bool, later_source: str | None) -> str:
    """Return the notice text for a credential that comes from a ``.env`` file in a parent folder."""
    used = f"the environment variables together with {dotenv_path}" if with_environment else dotenv_path
    return (
        f"This run uses {used}, which is in a parent folder of the working folder. "
        f"Release {STRICT_LOOKUP_RELEASE} will read a .env file in the working folder only, so "
        + _later_result(later_source)
    )


def dotenv_sets_profile_variable_message(dotenv_path: str | None, profile: str, later_source: str | None) -> str:
    """Return the notice text for a ``.env`` file that sets CJA_PROFILE."""
    return (
        f"{dotenv_path or '.env'} sets CJA_PROFILE, so this run uses the profile {profile}. "
        f"Release {STRICT_LOOKUP_RELEASE} will not load .env into the environment, so .env cannot choose a profile, and "
        + _later_result(later_source)
    )


def lookup_order_notices(
    *,
    profile: str | None,
    profile_from_flag: bool,
    config_file: str | Path,
    config_file_given: bool,
    snapshot: DotenvSnapshot | None = None,
) -> list[tuple[str, str]]:
    """Return the notices of rule L3.1 for this setup, as ``(code, message)`` pairs.

    Each notice names a setup where release 3.15 will use another credential, or none:

    - ``config_file_not_read``: ``--config-file`` names a file, and the environment
      variables win, also when ``.env`` set them.
    - ``dotenv_in_parent_folder``: the credential comes from a ``.env`` file in a parent
      folder of the working folder.
    - ``dotenv_sets_profile_variable``: ``.env`` sets CJA_PROFILE, and the profile wins.

    No notice is given when release 3.15 would use the same credential, or when another
    notice already covers the setup: ``profile_and_config_both_given`` for a profile with
    ``--config-file``, and ``dotenv_and_config_differ``. Nothing is printed or logged here.
    """
    snapshot = snapshot if snapshot is not None else dotenv_snapshot()
    if profile:
        if profile_from_flag or config_file_given or not snapshot.supplied("CJA_PROFILE"):
            return []
        from cja_auto_sdr.core.profiles import read_profile_credentials_quietly

        later, later_source = strict_lookup_below_profile(config_file, snapshot)
        if _same_credential(read_profile_credentials_quietly(profile), later):
            return []
        message = dotenv_sets_profile_variable_message(snapshot.path, profile, later_source)
        return [("dotenv_sets_profile_variable", message)]

    today = load_credentials_from_env()
    if not today or not validate_env_credentials(today, _quiet_logger()):
        return []
    origins = environment_field_origins(snapshot)
    if config_file_given:
        problem = credential_file_problem(config_file)
        from_file = {} if problem else read_config_credentials_quietly(Path(config_file))
        if _same_credential(today, from_file):
            return []
        missing = [] if problem else missing_standard_fields(from_file)
        used = describe_environment_source(origins, snapshot.path)
        return [("config_file_not_read", config_file_not_read_message(config_file, used, problem, missing))]

    from_parent_dotenv = snapshot.path and not _in_working_folder(snapshot.path)
    if not from_parent_dotenv or not any(origins.get(name) == "dotenv" for name in STANDARD_FIELDS):
        return []
    if dotenv_and_config_differ(config_file)[0]:
        # The dotenv_and_config_differ notice already says that release 3.15 reads the working folder only.
        return []
    later, later_source = strict_lookup_below_profile(config_file, snapshot)
    if _same_credential(today, later):
        return []
    message = dotenv_in_parent_folder_message(
        str(snapshot.path),
        with_environment=any(origins.get(name) == "environment" for name in STANDARD_FIELDS),
        later_source=later_source,
    )
    return [("dotenv_in_parent_folder", message)]


def dotenv_and_config_notice(profile: str | None, config_file: str | Path) -> tuple[str, str] | None:
    """Return the ``dotenv_and_config_differ`` notice as ``(message, key)``, or None.

    The lookup of ``CredentialResolver`` prints this notice. Some commands do not run
    that lookup, e.g. ``--config-status``, so ``main()`` prints the notice too, with the
    same key, and the notice is shown once. The source that the run uses is found
    the same way, with no line printed or logged. None when the lookup would fail.
    """
    differ, dotenv_path = dotenv_and_config_differ(config_file)
    if not differ or dotenv_path is None:
        return None
    if profile:
        from cja_auto_sdr.core.profiles import read_profile_credentials_quietly

        from_profile = read_profile_credentials_quietly(profile) or {}
        if not all(from_profile.get(name) for name in CREDENTIAL_FIELDS["required"]):
            return None
        used = f"the profile {profile}"
    else:
        today = load_credentials_from_env()
        if today and validate_env_credentials(today, _quiet_logger()):
            used = describe_environment_source(environment_field_origins(), dotenv_path)
        else:
            # The two files differ, so the config file holds every required field.
            used = f"the config file ({Path(config_file).resolve()})"
    message = dotenv_and_config_message(dotenv_path, config_file, used)
    return message, dotenv_and_config_key(dotenv_path, config_file)


# ==================== CREDENTIAL RESOLVER ====================


_INCOMPLETE_PROFILE_HINT = "Fix the profile with --profile-show / --profile-add, or omit --profile / unset CJA_PROFILE"


class CredentialResolver:
    """Resolves credentials using priority-based strategy.

    Priority order:
    1. Profile credentials (if --profile or CJA_PROFILE specified)
    2. Environment variables
    3. Configuration file

    This class consolidates the credential loading logic that was previously
    scattered throughout initialize_cja().
    """

    def __init__(self, logger: logging.Logger):
        self.logger = logger

    def resolve(
        self,
        profile: str | None = None,
        config_file: str | Path = "config.json",
    ) -> tuple[dict[str, str], str]:
        """Resolve credentials following priority order.

        Args:
            profile: Profile name to load (optional)
            config_file: Path to config file (fallback)

        Returns:
            Tuple of (credentials, source_name)

        Raises:
            CredentialSourceError: If no valid credentials found
        """
        self._config_file = config_file
        self._profile = profile
        credentials, source = self._resolve(profile, config_file)
        self._notice_dotenv_and_config(config_file, source)
        return credentials, source

    def _later(self) -> StrictLookupResult | None:
        """Return what release 3.15 will do, or None when main() did not record the options."""
        flags = lookup_flags()
        if flags is None:
            return None
        profile_from_flag, config_file_given = flags
        return strict_lookup_result(
            profile=getattr(self, "_profile", None),
            profile_from_flag=profile_from_flag,
            config_file=getattr(self, "_config_file", "config.json"),
            config_file_given=config_file_given,
        )

    def _notice_dotenv_and_config(self, config_file: str | Path, source: str) -> None:
        """Print a notice when .env and the config file in one folder hold different credentials."""
        differ, dotenv_path = dotenv_and_config_differ(config_file)
        if not differ or dotenv_path is None:
            return
        if source.startswith("profile:"):
            used = f"the profile {source.split(':', 1)[1]}"
        elif source == "environment":
            used = describe_environment_source(environment_field_origins(), dotenv_path)
        else:
            used = f"the config file ({Path(config_file).resolve()})"
        emit_notice(
            "dotenv_and_config_differ",
            dotenv_and_config_message(dotenv_path, config_file, used),
            dedupe_key=dotenv_and_config_key(dotenv_path, config_file),
        )

    def _resolve(
        self,
        profile: str | None = None,
        config_file: str | Path = "config.json",
    ) -> tuple[dict[str, str], str]:
        """Find the credential. This is the lookup itself, with no notice."""
        # 1. Try profile credentials (highest priority)
        if profile:
            creds, source = self._try_profile(profile)
            if creds:
                return creds, source

        # 2. Try environment variables
        creds, source = self._try_environment()
        if creds:
            # Warn if config file also exists
            config_path = Path(config_file)
            if os.path.exists(config_path):
                self._warn_multiple_sources(config_path)
            return creds, source

        # 3. Try config file (lowest priority)
        creds, source = self._try_config_file(config_file)
        if creds:
            return creds, source

        # No valid credentials found
        reason = "Checked profile, environment variables, and config file"
        if str(config_file) != "config.json" and not os.path.exists(config_file):
            # Only an explicit, non-default path is worth naming; the default is just "absent".
            reason += f". Config file not found: {config_file}"
        raise CredentialSourceError(
            "No valid credentials found",
            source="all",
            reason=reason,
            details="Set credentials via --profile, environment variables, or config.json",
        )

    def _try_profile(self, profile_name: str) -> tuple[dict[str, str] | None, str]:
        """Try to load credentials from a profile.

        Args:
            profile_name: Name of the profile

        Returns:
            Tuple of (credentials, source_name). Credentials are never None;
            a missing or incomplete profile raises instead.

        Raises:
            CredentialSourceError: If the profile cannot be loaded, has no
                credential fields, or is missing required fields
        """
        # Import here to avoid a circular dependency. The function lives in core/profiles.py;
        # it is reached through generator's wrapper on purpose, because tests patch
        # cja_auto_sdr.generator.load_profile_credentials.
        from cja_auto_sdr.generator import load_profile_credentials

        self.logger.info("Loading credentials from profile '%s'...", profile_name)
        try:
            creds = load_profile_credentials(profile_name, self.logger)
            if not creds:
                raise CredentialSourceError(
                    f"Profile '{profile_name}' credentials are incomplete",
                    source=f"profile:{profile_name}",
                    reason="Profile has no credential fields",
                    details=_INCOMPLETE_PROFILE_HINT,
                )
            is_valid, issues = validate_credentials(
                creds,
                self.logger,
                strict=False,
                source=f"profile:{profile_name}",
            )
            if is_valid:
                self.logger.info("Using credentials from profile '%s'", profile_name)
                if not creds.get("scopes"):
                    emit_notice(
                        "partial_source_skipped",
                        no_scopes_message(
                            "scopes", f"the profile {profile_name}", self._later(), f"profile:{profile_name}"
                        ),
                        missing=["scopes"],
                    )
                return creds, f"profile:{profile_name}"
            raise CredentialSourceError(
                f"Profile '{profile_name}' credentials are incomplete",
                source=f"profile:{profile_name}",
                reason="; ".join(issues[:3]),
                details=_INCOMPLETE_PROFILE_HINT,
            )
        except ProfileNotFoundError as e:
            raise CredentialSourceError(
                str(e),
                source=f"profile:{profile_name}",
                reason="Profile directory not found",
                details=e.details,
            ) from e
        except ProfileConfigError as e:
            raise CredentialSourceError(
                str(e),
                source=f"profile:{profile_name}",
                reason="Invalid profile configuration",
                details=e.details,
            ) from e

    def _try_environment(self) -> tuple[dict[str, str] | None, str]:
        """Try to load credentials from environment variables.

        Returns:
            Tuple of (credentials or None, source_name)
        """
        loader = EnvironmentCredentialLoader()
        creds = loader.load(self.logger)

        if creds:
            is_valid, _ = validate_credentials(creds, self.logger, strict=True, source="environment")
            if is_valid:
                self.logger.info("Using credentials from environment variables")
                snapshot = dotenv_snapshot()
                warn_if_dotenv_readable_by_others(snapshot)
                mixed = mixed_environment_message(environment_field_origins(snapshot), snapshot.path)
                if mixed:
                    emit_notice("mixed_sources", mixed)
                if not creds.get("scopes"):
                    emit_notice(
                        "partial_source_skipped",
                        no_scopes_message(
                            "SCOPES", "the environment variables", self._later(), environment_source_key(snapshot)
                        ),
                        missing=["scopes"],
                    )
                return creds, "environment"
            self.logger.debug("Environment credentials invalid, trying next source")
            missing = missing_standard_fields(creds)
            if len(missing) < len(STANDARD_FIELDS) and any(name in CREDENTIAL_FIELDS["required"] for name in missing):
                # Some of the four fields are set and a required one is not: a partial source.
                snapshot = dotenv_snapshot()
                config_file = getattr(self, "_config_file", "config.json")
                emit_notice(
                    "partial_source_skipped",
                    partial_environment_message(
                        missing,
                        next_source="reads the config file",
                        later=self._later(),
                        environment_keys=environment_keys(snapshot),
                        next_key=config_source_key(config_file),
                    ),
                    missing=missing,
                )

        return None, ""

    def _try_config_file(self, config_file: str | Path) -> tuple[dict[str, str] | None, str]:
        """Try to load credentials from config file.

        Args:
            config_file: Path to config file

        Returns:
            Tuple of (credentials or None, source_name)

        Raises:
            CredentialSourceError: If config file has critical errors
        """
        config_path = Path(config_file)

        if not os.path.exists(config_path):
            self.logger.debug("Config file not found: %s", config_path)
            return None, ""

        problem = credential_file_problem(config_path)
        if problem:
            # The lookup stops here. It is the last source, so nothing is skipped.
            raise CredentialSourceError(
                f"Config file '{config_file}' cannot be used",
                source=f"config:{config_path.name}",
                reason=f"{config_path.resolve()} {problem}",
                details="Fix the file, or give the credential in another way",
            )

        loader = JsonFileCredentialLoader(config_path)
        creds = loader.load(self.logger)

        if creds:
            is_valid, issues = validate_credentials(
                creds,
                self.logger,
                strict=False,
                source=f"config:{config_path.name}",
            )
            if is_valid:
                self.logger.info("Using credentials from %s", config_file)
                if not creds.get("scopes"):
                    emit_notice(
                        "partial_source_skipped",
                        no_scopes_message(
                            "scopes",
                            f"the config file {config_path.resolve()}",
                            self._later(),
                            config_source_key(config_path),
                        ),
                        missing=["scopes"],
                    )
                return creds, f"config:{config_path.name}"
            # Config file exists but has issues
            raise CredentialSourceError(
                f"Config file '{config_file}' has validation errors",
                source=f"config:{config_path.name}",
                reason="; ".join(issues[:3]),  # Show first 3 issues
                details="Fix the issues or use environment variables instead",
            )

        return None, ""

    def _warn_multiple_sources(self, config_path: Path) -> None:
        """Warn user when multiple credential sources exist."""
        self.logger.warning("=" * BANNER_WIDTH)
        self.logger.warning("NOTICE: Both environment variables AND config file detected")
        self.logger.warning("  Environment variables: ORG_ID, CLIENT_ID, SECRET, etc.")
        self.logger.warning("  Config file: %s", config_path)
        self.logger.warning("  Using: ENVIRONMENT VARIABLES (takes precedence)")
        self.logger.warning("")
        self.logger.warning("To avoid confusion:")
        self.logger.warning("  - Remove config.json if using environment variables")
        self.logger.warning("  - Or unset env vars: unset ORG_ID CLIENT_ID SECRET SCOPES")
        self.logger.warning("=" * BANNER_WIDTH)


def load_credentials_from_env() -> dict[str, str] | None:
    """
    Load Adobe API credentials from environment variables.

    Environment variables:
        ORG_ID: Adobe Organization ID
        CLIENT_ID: OAuth Client ID
        SECRET: Client Secret
        SCOPES: OAuth scopes
        SANDBOX: Sandbox name (optional)

    Returns:
        Dictionary with credentials if any env vars are set, None otherwise
    """
    credentials: dict[str, str] = {}
    for config_key, env_var in ENV_VAR_MAPPING.items():
        value = os.environ.get(env_var)
        if value and value.strip():
            credentials[config_key] = value.strip()

    # Return None if no CJA environment variables are set
    if not credentials:
        return None

    return filter_credentials(credentials) or None


def validate_env_credentials(credentials: dict[str, str], logger: logging.Logger) -> bool:
    """
    Validate that environment credentials have minimum required fields for OAuth.

    Uses CREDENTIAL_FIELDS (single source of truth) and validate_credentials for
    consistent validation across all credential sources.

    Args:
        credentials: Dictionary of credentials from environment
        logger: Logger instance

    Returns:
        True if credentials have minimum required fields
    """
    # Use CREDENTIAL_FIELDS for required fields (single source of truth)
    for field in CREDENTIAL_FIELDS["required"]:
        if field not in credentials or not credentials[field].strip():
            logger.debug("Missing required environment variable: %s", ENV_VAR_MAPPING.get(field, field))
            return False

    # Use unified validation function
    is_valid, _issues = validate_credentials(credentials, logger, strict=True, source="environment")

    return is_valid

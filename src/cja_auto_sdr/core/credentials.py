"""Credential loading and resolution helpers for CJA Auto SDR."""

from __future__ import annotations

import logging
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.config_validation import validate_credentials
from cja_auto_sdr.core.constants import (
    CREDENTIAL_FIELDS,
    ENV_VAR_MAPPING,
)
from cja_auto_sdr.core.credential_notices import (
    STANDARD_FIELDS,
    dotenv_disabled,
    emit_error,
    emit_notice,
    emit_warning,
    lookup_flags,
    note_file_keys,
    readable_by_others,
    variable_names,
    warn_if_readable_by_others,
)
from cja_auto_sdr.core.error_policies import RECOVERABLE_DOTENV_BOOTSTRAP_EXCEPTIONS
from cja_auto_sdr.core.exceptions import (
    CredentialSourceError,
    ProfileConfigError,
    ProfileNotFoundError,
)
from cja_auto_sdr.core.json_io import load_json

if TYPE_CHECKING:
    from cja_auto_sdr.core.logging import AnyLogger


def normalize_credential_value(value: object) -> str:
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


def _normalize_scope_tokens(value: object) -> list[str]:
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


def normalize_scopes_value(value: object, *, compact: bool = False) -> str:
    """Normalize the scopes field while preserving legacy string formatting by default."""
    if isinstance(value, str) and not compact:
        return normalize_credential_value(value)
    return ",".join(_normalize_scope_tokens(value))


def normalize_credential_field(name: str, value: object) -> str:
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

    def load(self, logger: AnyLogger) -> dict[str, str] | None:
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
        except (OSError, ValueError) as e:  # ValueError covers invalid JSON and invalid UTF-8
            logger.debug("Failed to load credentials from %s: %s", self.source_name, e)
            return None

    @abstractmethod
    def _load_impl(self, logger: AnyLogger) -> dict[str, Any] | None:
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

    def _load_impl(self, logger: AnyLogger) -> dict[str, Any] | None:
        if not os.path.exists(self.file_path):
            return None

        warn_if_readable_by_others(self.file_path)
        with open(self.file_path, encoding="utf-8-sig") as f:
            config = load_json(f)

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

    def _load_impl(self, _logger: AnyLogger) -> dict[str, Any] | None:
        if not os.path.exists(self.file_path):
            return None

        credentials = {}
        with open(self.file_path, encoding="utf-8-sig") as f:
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

    def _load_impl(self, _logger: AnyLogger) -> dict[str, Any] | None:
        credentials = {}
        for config_key, env_var in ENV_VAR_MAPPING.items():
            value = os.environ.get(env_var)
            if value and value.strip():
                credentials[config_key] = value.strip()

        return credentials or None


# ==================== HELPERS OF THE LOOKUP ====================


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
        with open(path, encoding="utf-8-sig") as f:
            payload = load_json(f)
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


def read_config_credentials_quietly(config_path: Path) -> dict[str, str]:
    """Read the credential fields of a config file, with no log line and no warning."""
    try:
        with open(config_path, encoding="utf-8-sig") as f:
            payload = load_json(f)
    # cja-rule: allow CJA033 the caller asks for a quiet read, and another reader reports the file
    except (OSError, ValueError):
        return {}
    return filter_credentials(payload) if isinstance(payload, dict) else {}


def _comparable_credential(credentials: dict[str, str]) -> dict[str, str]:
    comparable = {name: credentials.get(name, "") for name in STANDARD_FIELDS}
    comparable["scopes"] = normalize_scopes_value(comparable["scopes"], compact=True)
    return comparable


def _has_credential_field(credentials: dict[str, str] | None) -> bool:
    return any((credentials or {}).get(name) for name in STANDARD_FIELDS)


def _same_credential(first: dict[str, str] | None, second: dict[str, str] | None) -> bool:
    if not first or not second:
        return False
    return _comparable_credential(first) == _comparable_credential(second)


# ==================== THE .ENV FILE OF THE WORKING FOLDER ====================

DOTENV_FILE_NAME = ".env"


@dataclass(frozen=True)
class DotenvSource:
    """The ``.env`` file of the working folder, read as a source of its own (rules L3.1 and L3.4).

    ``credentials`` holds the fields that the upper-case names give, each value as
    written. ``other_case`` lists the credential names that are not upper case, as the
    file writes them. The tool does not read those. ``as_written`` lists the upper-case
    names whose value holds ``${``, which the tool does not fill in. ``error`` says why
    the file cannot be read. Nothing here is a value, except ``credentials``.
    """

    path: str
    credentials: dict[str, str] = field(default_factory=dict)
    other_case: tuple[str, ...] = ()
    as_written: tuple[str, ...] = ()
    error: str | None = None


def working_folder_dotenv_path() -> str | None:
    """Return the path of ``.env`` in the working folder, or None when there is no such file.

    Parent folders are not searched. No file is read when ``PYTHON_DOTENV_DISABLED``
    is set to a true value, as in earlier releases.
    """
    if dotenv_disabled():
        return None
    path = os.path.join(os.getcwd(), DOTENV_FILE_NAME)
    return path if os.path.isfile(path) else None


def read_dotenv_source(path: str | Path) -> DotenvSource:
    """Read a ``.env`` file as a credential source. Nothing is put into the environment. Never raises."""
    shown = str(path)
    try:
        from dotenv import dotenv_values

        # interpolate=False: a value is read as written, so ${NAME} is not filled in.
        written = dotenv_values(path, interpolate=False, encoding="utf-8-sig")
    except ImportError:
        return DotenvSource(shown, error="cannot be read, because python-dotenv is not installed")
    except OSError as e:
        return DotenvSource(shown, error=f"cannot be read ({e.strerror or type(e).__name__})")
    except ValueError:
        return DotenvSource(shown, error="is not valid UTF-8")
    except RECOVERABLE_DOTENV_BOOTSTRAP_EXCEPTIONS as e:
        # A broken python-dotenv install must not stop the lookup. The file is skipped with a warning.
        return DotenvSource(shown, error=f"cannot be read ({type(e).__name__})")

    variables = set(ENV_VAR_MAPPING.values())
    values = {name: value for name, value in written.items() if isinstance(value, str)}
    credentials = filter_credentials(
        {field_name: values.get(variable) for field_name, variable in ENV_VAR_MAPPING.items()}
    )
    other_case = tuple(name for name in values if name not in variables and name.upper() in variables)
    as_written = tuple(
        variable for field_name, variable in ENV_VAR_MAPPING.items() if "${" in credentials.get(field_name, "")
    )
    return DotenvSource(shown, credentials, other_case, as_written)


def dotenv_name_not_read_message(path: str, names: Iterable[str]) -> str:
    """Return the warning text for credential names in ``.env`` that are not upper case. It names no value."""
    names = list(names)
    many = len(names) > 1
    return (
        f"{path} sets {', '.join(names)}, which {'are' if many else 'is'} not upper case, so the tool does not "
        f"read {'them' if many else 'it'}. The tool reads only the names {variable_names(STANDARD_FIELDS)} "
        "and SANDBOX in .env. Write the names in upper case."
    )


def dotenv_value_read_as_written_message(path: str, names: Iterable[str]) -> str:
    """Return the warning text for credential values in ``.env`` that hold ``${``. It names no value."""
    return (
        f"{path} sets {', '.join(names)} with ${{NAME}} in the value. The tool reads the value as written "
        "and does not fill in the variable. Write the full value in the file."
    )


def dotenv_and_config_message(dotenv_path: str, config_file: str | Path) -> str:
    """Return the notice text for ``.env`` and a config file that hold different credentials."""
    return (
        f"{dotenv_path} and {Path(config_file).resolve()} hold different credentials. This run uses the .env file, "
        "because it comes before the config file in the lookup. Keep the credential in one of the two files."
    )


# ==================== THE LOOKUP ====================

_ALL_FIELDS: tuple[str, ...] = (*STANDARD_FIELDS, "sandbox")
WAYS_TO_GIVE_A_CREDENTIAL = (
    "Give a credential in one of these ways: a profile (cja_auto_sdr --profile-add <name>), "
    "the variables ORG_ID, CLIENT_ID, SECRET and SCOPES, a .env file in the working folder, "
    "or a config.json file (cja_auto_sdr --sample-config)."
)
_PARTIAL_SOURCE_FIX = "Set the missing fields in that source, or remove the fields that it sets."


def _fields_of(credentials: dict[str, Any] | None) -> list[str]:
    return [name for name in _ALL_FIELDS if (credentials or {}).get(name)]


def _source_entry(kind: str, name: str, path: str | None, fields: list[str]) -> dict[str, Any]:
    return {"kind": kind, "name": name, "path": path, "used": False, "fields": fields, "skipped": None}


@dataclass
class Lookup:
    """The result of the credential lookup, in the terms of the config check of the standard.

    ``sources`` lists every source that holds a value, highest first. ``winner`` is
    the entry of the source that gives the credential, or None when the lookup
    stopped with an error. ``credential`` holds the fields of the source where the
    lookup stopped, also when that source is partial. ``source`` names the winner
    for callers, as ``profile:<name>``, ``environment``, ``dotenv`` or
    ``config:<file name>``. ``error`` is the error of the first problem.
    """

    profile: str | None = None
    profile_kind: str = "flag_profile"
    sources: list[dict[str, Any]] = field(default_factory=list)
    problems: list[dict[str, Any]] = field(default_factory=list)
    notices: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    credential: dict[str, str] = field(default_factory=dict)
    winner: dict[str, Any] | None = None
    source: str = ""
    used_text: str = ""
    error: CredentialSourceError | None = None
    # The fields of a JSON file whose value is not text, e.g. a number for the secret. The
    # lookup still reads such a value as text. --validate-config reports the type.
    wrong_types: list[str] = field(default_factory=list)
    # True once a source gave the credential or stopped the lookup. The sources below it are only listed.
    decided: bool = False

    @property
    def ok(self) -> bool:
        return self.winner is not None and not self.problems


class _LookupRun:
    """One run of the lookup. It follows rule L3.1 and stops at the first source that holds a credential field."""

    def __init__(self, *, config_file: str | Path, config_file_given: bool, logger: AnyLogger) -> None:
        self.config_file = config_file
        self.config_file_given = config_file_given
        self.logger = logger
        self.out = Lookup()

    # ---------- shared steps ----------

    def _fail(
        self,
        code: str,
        message: str,
        *,
        source: str,
        details: str | None = None,
        **extra: Any,
    ) -> None:
        """Record the problem that stops the lookup."""
        out = self.out
        out.problems.append({"code": code, "message": f"{message} {details}" if details else message, **extra})
        if out.error is None:
            out.error = CredentialSourceError(
                message, source=source, details=details, code=code, missing=extra.get("missing")
            )
        out.decided = True

    def _warn(self, code: str, message: str, *, path: str | None = None, dedupe_key: str | None = None) -> None:
        emit_warning(code, message, dedupe_key=dedupe_key)
        entry: dict[str, Any] = {"code": code, "message": message}
        if path:
            entry["path"] = path
        self.out.warnings.append(entry)

    def _note_file_mode(self, path: str | Path) -> None:
        """Warn when others can read a credential file, and record the warning."""
        if readable_by_others(path):
            warn_if_readable_by_others(path)
            shown = os.path.abspath(path)
            self.out.warnings.append(
                {
                    "code": "file_readable_by_others",
                    "message": f"Other users of this computer can read {shown}.",
                    "path": shown,
                }
            )

    def _settle(
        self,
        entry: dict[str, Any],
        credentials: dict[str, str],
        *,
        label: str,
        source: str,
        used_text: str,
        names_as_variables: bool = False,
    ) -> None:
        """The first source that holds a credential field gives the credential whole, or stops the lookup."""
        out = self.out
        out.credential = credentials
        missing = missing_standard_fields(credentials)
        if missing:
            entry["skipped"], entry["missing"] = "partial", missing
            shown = variable_names(missing) if names_as_variables else ", ".join(missing)
            self._fail(
                "partial_source",
                f"{label} is missing: {shown}. A credential needs org_id, client_id, secret and scopes, and all "
                "four come from one source. The lookup stops here and does not use a lower source.",
                source=source,
                details=_PARTIAL_SOURCE_FIX,
                missing=missing,
            )
            return
        entry["used"] = True
        out.winner, out.source, out.used_text, out.decided = entry, source, used_text, True

    def _read_json_file(self, path: Path) -> dict[str, str]:
        """Read the credential fields of a JSON file that ``credential_file_problem`` found usable."""
        try:
            with open(path, encoding="utf-8-sig") as f:
                payload = load_json(f)
        except (OSError, ValueError) as e:
            self.logger.debug("Cannot read %s: %s", path, e)
            return {}
        if not isinstance(payload, dict):
            return {}
        note_file_keys(payload, path, self.logger)
        for name in ("org_id", "client_id", "secret"):
            raw = payload.get(name)
            is_text = isinstance(raw, str) or (name == "secret" and isinstance(raw, (list, tuple)))
            if raw and not is_text and name not in self.out.wrong_types:
                self.out.wrong_types.append(name)
        return filter_credentials(payload)

    # ---------- the sources ----------

    def both_flags(self, profile: str) -> None:
        """``--profile`` and ``--config-file`` together are an error (rule L3.1)."""
        self.out.profile, self.out.profile_kind = profile, "flag_profile"
        self._fail(
            "profile_and_config_both_given",
            "--profile and --config-file were both given. Each of them names the credential to use, "
            "so the tool cannot use both.",
            source=f"profile:{profile}",
            details="Give one of the two.",
        )

    def profile(self, profile: str, kind: str) -> None:
        """A profile never falls back to a lower source. It is read from its ``config.json``."""
        out = self.out
        listing_only = out.decided
        if not listing_only:
            out.profile, out.profile_kind = profile, kind
        # The loader is reached through generator's wrapper on purpose, because tests patch
        # cja_auto_sdr.generator.load_profile_credentials.
        from cja_auto_sdr import generator
        from cja_auto_sdr.core import profiles

        name, source = f"profile {profile}", f"profile:{profile}"
        is_valid = profiles.validate_profile_name(profile)[0]
        folder = profiles.get_profile_path(profile) if is_valid else None
        config_path = folder / "config.json" if folder is not None else None

        if listing_only:
            # A higher source decided. The profile is only listed, so its problems are not reported.
            found = profiles.read_profile_credentials_quietly(profile) if is_valid else None
            if found:
                entry = _source_entry(kind, f"{name} config.json", str(config_path), _fields_of(found))
                entry["skipped"] = "lower_priority"
                self._tag_profile_variable(entry, kind)
                out.sources.append(entry)
            return

        if config_path is not None and os.path.exists(config_path):
            self._note_file_mode(config_path)
        try:
            credentials = generator.load_profile_credentials(profile, self.logger) or {}
        except (ProfileNotFoundError, ProfileConfigError) as e:
            code = getattr(e, "code", None) or (
                "profile_not_found" if isinstance(e, ProfileNotFoundError) else "no_credential"
            )
            extra = {"path": str(config_path)} if code == "file_unreadable" and config_path is not None else {}
            self._fail(code, e.message, source=source, details=e.details, **extra)
            return

        if folder is not None:
            dotenv_names = profiles.profile_dotenv_fields(folder)
            if dotenv_names:
                # The loader printed the warning. The record is for the config check.
                out.warnings.append(
                    {
                        "code": "profile_dotenv_not_read",
                        "message": profiles.profile_dotenv_not_read_message(folder, dotenv_names),
                        "path": str(folder / ".env"),
                    }
                )
        entry = _source_entry(
            kind, f"{name} config.json", str(config_path) if config_path else None, _fields_of(credentials)
        )
        self._tag_profile_variable(entry, kind)
        out.sources.append(entry)
        if not _has_credential_field(credentials):
            self._fail(
                "no_credential",
                f"Profile '{profile}' holds no credential field that the tool can read.",
                source=source,
                details="Fix the profile with --profile-add or --profile-import.",
            )
            return
        self._settle(entry, credentials, label=f"The profile {profile}", source=source, used_text=f"the {name}")

    @staticmethod
    def _tag_profile_variable(entry: dict[str, Any], kind: str) -> None:
        if kind == "profile_variable":
            entry["variable"] = PROFILE_VARIABLE

    def given_config_file(self) -> None:
        """A file given with ``--config-file`` is read, or the lookup stops (rules L3.1 and L2.4)."""
        path = Path(self.config_file)
        source = f"config:{path.name}"
        exists = os.path.exists(path)
        if exists:
            self._note_file_mode(path)
        problem = credential_file_problem(path)
        if problem:
            shown = path.resolve() if exists else path
            self._fail(
                "file_unreadable",
                f"The file {shown} {problem}.",
                source=source,
                details="Fix the file, or give the credential in another way.",
                path=str(shown),
            )
            return
        credentials = self._read_json_file(path)
        entry = _source_entry("flag_config", f"config file {path.name}", str(path.resolve()), _fields_of(credentials))
        self.out.sources.append(entry)
        if not _has_credential_field(credentials):
            self._fail(
                "no_credential",
                f"The config file {path.resolve()} holds no credential field that the tool can read.",
                source=source,
                details=WAYS_TO_GIVE_A_CREDENTIAL,
            )
            return
        self._settle(
            entry,
            credentials,
            label=f"The config file {path.resolve()}",
            source=source,
            used_text=f"the config file ({path.resolve()})",
        )

    def environment(self) -> None:
        """The environment variables, with the upper-case names only (rule L2.2)."""
        credentials = load_credentials_from_env() or {}
        if not credentials:
            return
        entry = _source_entry("environment", "environment variables", None, _fields_of(credentials))
        self.out.sources.append(entry)
        if self.out.decided:
            entry["skipped"] = "lower_priority"
            return
        if not _has_credential_field(credentials):
            # Only SANDBOX is set. It is not one of the four fields, so the lookup goes on.
            return
        self._settle(
            entry,
            credentials,
            label="The credential in the environment variables",
            source="environment",
            used_text="the environment variables",
            names_as_variables=True,
        )

    def dotenv(self) -> dict[str, str]:
        """``.env`` in the working folder, as a source of its own. Returns the fields it holds."""
        path = working_folder_dotenv_path()
        if path is None:
            return {}
        read = read_dotenv_source(path)
        quiet = self.out.decided
        if read.error:
            if not quiet:
                self._warn(
                    "dotenv_unreadable", f"{path} {read.error}. The file was skipped.", path=path, dedupe_key=path
                )
            return {}
        if not quiet:
            if read.other_case:
                self._warn(
                    "dotenv_name_not_read",
                    dotenv_name_not_read_message(path, read.other_case),
                    path=path,
                    dedupe_key=f"{path}|{','.join(read.other_case)}",
                )
            if read.as_written:
                self._warn(
                    "dotenv_value_read_as_written",
                    dotenv_value_read_as_written_message(path, read.as_written),
                    path=path,
                    dedupe_key=f"{path}|{','.join(read.as_written)}",
                )
        credentials = read.credentials
        if not credentials:
            return {}
        entry = _source_entry("dotenv", ".env file", path, _fields_of(credentials))
        self.out.sources.append(entry)
        if quiet or not _has_credential_field(credentials):
            entry["skipped"] = "lower_priority"
            return credentials
        self._note_file_mode(path)
        self._settle(
            entry,
            credentials,
            label=f"The .env file {path}",
            source="dotenv",
            used_text=f"the .env file ({path})",
            names_as_variables=True,
        )
        return credentials

    def default_config_file(self, path: Path, *, dotenv_credentials: dict[str, str]) -> None:
        """The default config file, the last source."""
        out = self.out
        source = f"config:{path.name}"
        if not os.path.exists(path):
            return
        problem = credential_file_problem(path)
        if problem:
            if not out.decided:
                self._note_file_mode(path)
                # The lookup stops at a file that it cannot use.
                self._fail(
                    "file_unreadable",
                    f"The file {path.resolve()} {problem}.",
                    source=source,
                    details="Fix the file, or give the credential in another way.",
                    path=str(path.resolve()),
                )
            return
        if out.decided:
            credentials = read_config_credentials_quietly(path)
        else:
            self._note_file_mode(path)
            credentials = self._read_json_file(path)
        if not credentials:
            if not out.decided:
                self._fail(
                    "no_credential",
                    f"The config file {path.resolve()} holds no credential field that the tool can read.",
                    source=source,
                    details=WAYS_TO_GIVE_A_CREDENTIAL,
                )
            return
        entry = _source_entry(
            "default_config", f"config file {path.name}", str(path.resolve()), _fields_of(credentials)
        )
        out.sources.append(entry)
        if out.decided:
            entry["skipped"] = "lower_priority"
            if (
                out.winner is not None
                and out.winner["kind"] == "dotenv"
                and not missing_standard_fields(credentials)
                and not _same_credential(dotenv_credentials, credentials)
            ):
                out.notices.append(
                    {
                        "code": "dotenv_and_config_differ",
                        "message": dotenv_and_config_message(str(out.winner["path"]), path),
                    }
                )
            return
        if not _has_credential_field(credentials):
            entry["skipped"] = "lower_priority"
            self._fail(
                "no_credential",
                f"The config file {path.resolve()} holds no credential field that the tool can read.",
                source=source,
                details=WAYS_TO_GIVE_A_CREDENTIAL,
            )
            return
        self._settle(
            entry,
            credentials,
            label=f"The config file {path.resolve()}",
            source=source,
            used_text=f"the config file ({path.resolve()})",
        )


PROFILE_VARIABLE = "CJA_PROFILE"
DEFAULT_CONFIG_FILE = "config.json"


def lookup_credential(
    *,
    profile_flag: str | None = None,
    config_file: str | Path = DEFAULT_CONFIG_FILE,
    config_file_given: bool = False,
    logger: AnyLogger | None = None,
) -> Lookup:
    """Find the credential in the one order of rule L3.1. Makes no network call and never raises.

    1. ``--profile`` or ``--config-file``. Both together are an error.
    2. The ``CJA_PROFILE`` variable.
    3. The environment variables.
    4. ``.env`` in the working folder, as a source of its own. It is not loaded into
       the environment, parent folders are not searched, and each value is read as written.
    5. The default config file.

    The first source that holds one of the four credential fields gives the credential
    whole. When that source lacks a field, the lookup stops with ``partial_source`` and
    does not use a lower source (rule L3.2). A file that the lookup reads and cannot
    use stops it with ``file_unreadable`` (rule L2.4). The sources below the one that
    decided are still listed, so the config check can show them.

    Args:
        profile_flag: The value of ``--profile`` when the flag was given, else None.
            ``CJA_PROFILE`` is read here.
        config_file: The config file path, from ``--config-file`` or the default.
        config_file_given: True when ``--config-file`` or ``--config`` was given.
        logger: Receives the debug line for each unknown key of a file.
    """
    logger = logger or logging.getLogger(__name__)
    run = _LookupRun(config_file=config_file, config_file_given=config_file_given, logger=logger)
    flag = profile_flag.strip() if isinstance(profile_flag, str) else ""
    variable = (os.environ.get(PROFILE_VARIABLE) or "").strip()

    if flag and config_file_given:
        run.both_flags(flag)
    elif flag:
        run.profile(flag, "flag_profile")
    elif config_file_given:
        run.given_config_file()
    if variable and (variable != flag or config_file_given):
        # Without a flag this is step 2 of the order. Below a flag, the profile is only listed.
        run.profile(variable, "profile_variable")
    run.environment()
    dotenv_credentials = run.dotenv()
    default_path = Path(DEFAULT_CONFIG_FILE if config_file_given else config_file)
    if not config_file_given or os.path.realpath(default_path) != os.path.realpath(config_file):
        run.default_config_file(default_path, dotenv_credentials=dotenv_credentials)

    out = run.out
    if not out.decided:
        run._fail("no_credential", "No source gave a credential.", source="all", details=WAYS_TO_GIVE_A_CREDENTIAL)
    return out


def lookup_options(profile: str | None, config_file: str | Path) -> tuple[str | None, bool]:
    """Return ``(profile_flag, config_file_given)`` for a caller that holds only the active profile.

    ``main()`` records whether ``--profile`` and ``--config-file`` were given, and worker
    processes inherit the record. Without it, e.g. when the tool is used as a library, a
    profile that differs from ``CJA_PROFILE`` counts as given, and so does a config file
    path that is not the default.
    """
    name = profile.strip() if isinstance(profile, str) else ""
    variable = (os.environ.get(PROFILE_VARIABLE) or "").strip()
    flags = lookup_flags()
    if flags is None:
        profile_from_flag = bool(name) and name != variable
        config_file_given = str(config_file) != DEFAULT_CONFIG_FILE
    else:
        profile_from_flag, config_file_given = flags
        # A caller can pass a profile or a path that the command line did not give.
        profile_from_flag = bool(name) and (profile_from_flag or name != variable)
        config_file_given = config_file_given or str(config_file) != DEFAULT_CONFIG_FILE
    return (name if profile_from_flag else None), config_file_given


# ==================== CREDENTIAL RESOLVER ====================


class CredentialResolver:
    """Resolves the credential with ``lookup_credential``, and raises when the lookup stops with an error.

    The order is the one of rule L3.1 of the Adobe credentials standard:
    ``--profile`` or ``--config-file``, then ``CJA_PROFILE``, then the environment
    variables, then ``.env`` in the working folder, then the default config file.
    """

    def __init__(self, logger: AnyLogger):
        self.logger = logger

    def resolve(
        self,
        profile: str | None = None,
        config_file: str | Path = DEFAULT_CONFIG_FILE,
    ) -> tuple[dict[str, str], str]:
        """Resolve the credential.

        Args:
            profile: The active profile, from ``--profile`` or ``CJA_PROFILE`` (optional)
            config_file: The config file path, from ``--config-file`` or the default

        Returns:
            Tuple of (credentials, source_name). The source name is ``profile:<name>``,
            ``environment``, ``dotenv`` or ``config:<file name>``.

        Raises:
            CredentialSourceError: If the lookup stops with an error. ``code`` holds the
                error code of the standard, e.g. ``partial_source``.
        """
        profile_flag, config_file_given = lookup_options(profile, config_file)
        found = lookup_credential(
            profile_flag=profile_flag,
            config_file=config_file,
            config_file_given=config_file_given,
            logger=self.logger,
        )
        if found.error is not None or found.winner is None:
            error = found.error or CredentialSourceError("No valid credentials found", source="all")
            # One line with the code of the standard, so that a tool that runs this one as a
            # child process and hides its stderr can still show why the lookup stopped.
            problem: dict[str, Any] = found.problems[0] if found.problems else {"code": error.code or "no_credential"}
            emit_error(problem["code"], problem.get("message") or error.message, missing=problem.get("missing"))
            raise error
        for notice in found.notices:
            emit_notice(notice["code"], notice["message"])
        credentials = found.credential
        # The values are checked for their form. A problem is logged and does not change the source.
        validate_credentials(credentials, self.logger, strict=False, source=found.source)
        self.logger.info("Using credentials from %s", found.used_text)
        return credentials, found.source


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


def validate_env_credentials(credentials: dict[str, str], logger: AnyLogger) -> bool:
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
    for name in CREDENTIAL_FIELDS["required"]:
        if name not in credentials or not credentials[name].strip():
            logger.debug("Missing required environment variable: %s", ENV_VAR_MAPPING.get(name, name))
            return False

    # Use unified validation function
    is_valid, _issues = validate_credentials(credentials, logger, strict=True, source="environment")

    return is_valid

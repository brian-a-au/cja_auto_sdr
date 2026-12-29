"""Profile management helpers extracted from generator.py."""

# ruff: noqa: T201

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import sys
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

import requests

from cja_auto_sdr.api import sign_in as sign_in_module
from cja_auto_sdr.api.client import _normalize_dataview_listing_payload_or_raise
from cja_auto_sdr.api.dataview_listing import list_data_views
from cja_auto_sdr.api.quality_policy import _canonical_quality_policy_key
from cja_auto_sdr.api.sign_in import MESSAGE_LIMIT, NO_PRODUCT_ACCESS_MESSAGE
from cja_auto_sdr.core.colors import ConsoleColors
from cja_auto_sdr.core.constants import (
    BANNER_WIDTH,
    CREDENTIAL_FIELDS,
    ENV_VAR_MAPPING,
    HIDDEN_VALUE_DISPLAY,
)
from cja_auto_sdr.core.credential_notices import (
    LIVE_TEST_SCHEMA,
    PRODUCT,
    STANDARD_FIELDS,
    TOOL_NAME,
    emit_warning,
    make_private_dirs,
    mask_client_id,
    note_file_keys,
    warn_if_readable_by_others,
)
from cja_auto_sdr.core.credentials import (
    credential_file_problem,
    file_unreadable_message,
    filter_credentials,
    missing_standard_fields,
    normalize_credential_field,
    read_config_credentials_quietly,
)
from cja_auto_sdr.core.discovery_exceptions import extract_http_status_codes
from cja_auto_sdr.core.exceptions import (
    ProfileConfigError,
    ProfileNotFoundError,
    api_connection_error_summary,
    api_connection_hint,
    error_text,
)
from cja_auto_sdr.core.json_io import dumps_json, load_json, write_json_atomic
from cja_auto_sdr.core.lazy import LazyModule
from cja_auto_sdr.core.logging import redact_text
from cja_auto_sdr.core.version import __version__

__all__ = [
    "_normalize_import_credentials",
    "_parse_env_credentials_content",
    "_read_profile_org_id",
    "add_profile_interactive",
    "get_cja_home",
    "get_profile_path",
    "get_profiles_dir",
    "import_profile_non_interactive",
    "list_profiles",
    "load_profile_config_json",
    "load_profile_credentials",
    "load_profile_dotenv",
    "load_profile_import_source",
    "mask_sensitive_value",
    "resolve_active_profile",
    "show_profile",
    "test_profile",
    "validate_profile_name",
]


def _generator_module() -> ModuleType:
    """Return the generator module. Tests replace this function to put a stand-in there."""
    from cja_auto_sdr import generator as _generator

    return _generator


if TYPE_CHECKING:
    import cjapy

    from cja_auto_sdr import generator
    from cja_auto_sdr.core.logging import AnyLogger
else:
    generator = LazyModule(__name__, "_generator_module")


def get_cja_home() -> Path:
    """Get CJA home directory (~/.cja or $CJA_HOME)."""
    cja_home = os.environ.get("CJA_HOME")
    if cja_home:
        return Path(cja_home).expanduser()
    return Path.home() / ".cja"


def get_profiles_dir() -> Path:
    """Get profiles directory (~/.cja/orgs/)."""
    return generator.get_cja_home() / "orgs"


def get_profile_path(profile_name: str) -> Path:
    """Get the path to a specific profile directory."""
    return generator.get_profiles_dir() / profile_name


def validate_profile_name(name: str) -> tuple[bool, str | None]:
    """Validate profile name characters and length."""
    if not name:
        return False, "Profile name cannot be empty"

    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name):
        return False, (
            f"Profile name '{name}' is invalid. "
            "Must start with alphanumeric and contain only letters, numbers, dots, dashes, and underscores."
        )

    if len(name) > 64:
        return False, f"Profile name '{name}' is too long (max 64 characters)"

    return True, None


_PROFILE_NAME_MAX = 64


def _is_one_folder_name(name: str) -> bool:
    """True when *name* is one plain folder name, so a path built from it stays in the profiles folder."""
    if name in ("", ".", "..") or "/" in name or "\\" in name or "\x00" in name:
        return False
    built = Path("orgs") / name
    return built.parent == Path("orgs") and built.name == name


def suggest_profile_name(name: str, profiles_dir: Path) -> str:
    """Return a name that keeps the name rule, made from *name*, with no folder of that name yet.

    Each run of characters that a name cannot hold becomes one hyphen. The characters
    before the first letter or digit are dropped, and the name is cut to 64 characters.
    When a folder of that name exists, ``-2``, ``-3`` and so on is added.
    """
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", name)
    stem = re.sub(r"^[^A-Za-z0-9]+", "", stem)
    # cja-rule: allow CJA012 a profile name, which has no place for a mark
    stem = re.sub(r"-+\Z", "", stem[:_PROFILE_NAME_MAX]) or "profile"
    candidate, number = stem, 1
    while os.path.lexists(profiles_dir / candidate):
        number += 1
        suffix = f"-{number}"
        candidate = stem[: _PROFILE_NAME_MAX - len(suffix)] + suffix
    return candidate


def profile_rename_hint(name: str) -> str | None:
    """Return the sentences that tell how to rename a profile folder whose name breaks the rule.

    An older release could make a profile folder with such a name. The tool does not
    read it, and this hint gives the command that renames it. It returns None when the
    name keeps the rule, when no such folder exists, or when the name is not one plain
    folder name, e.g., a name with a path separator, so that no path is built from it.
    """
    if validate_profile_name(name)[0] or not _is_one_folder_name(name):
        return None
    profiles_dir = generator.get_profiles_dir()
    old_path = profiles_dir / name
    if not os.path.isdir(old_path):
        return None
    new = suggest_profile_name(name, profiles_dir)
    old_text, new_text = str(old_path), str(profiles_dir / new)
    if os.name == "nt":

        def quote(text: str) -> str:
            return "'" + text.replace("'", "''") + "'"

        command = f"Move-Item -LiteralPath {quote(old_text)} -Destination {quote(new_text)}"
    elif any(char in old_text + new_text for char in '"$`\\!'):
        # A character that the shell reads inside double quotes gets shell quoting.
        command = f"mv {shlex.quote(old_text)} {shlex.quote(new_text)}"
    else:
        command = f'mv "{old_text}" "{new_text}"'
    return (
        "A profile folder with this name exists, and the tool does not read it. "
        f"Renaming the folder keeps the credential, and you then use the profile name '{new}'. "
        f"To rename it, run: {command}"
    )


def load_profile_config_json(profile_path: Path) -> dict[str, str] | None:
    """Load credentials from profile ``config.json`` when present."""
    config_file = profile_path / "config.json"
    if not os.path.exists(config_file):
        return None

    warn_if_readable_by_others(config_file)
    try:
        with open(config_file, encoding="utf-8-sig") as f:
            config = load_json(f)
        if isinstance(config, dict):
            note_file_keys(config, config_file, logging.getLogger(__name__))
            return filter_credentials(config)
        return None
    except (OSError, ValueError):
        return None


_DOUBLE_QUOTE_ESCAPES = {
    "\\": "\\",
    "'": "'",
    '"': '"',
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
}
_SINGLE_QUOTE_ESCAPES = {"\\": "\\", "'": "'"}


def _decode_quoted_dotenv_value(value: str) -> str:
    """Decode a quoted ``.env`` value: find the closing unescaped quote and decode escapes.

    Double quotes decode ``\\``, ``\'``, ``\"`` and ``\a \b \f \n \r \t \v``; single quotes decode ``\\`` and ``\'`` only
    (python-dotenv semantics). Unknown escapes keep their backslash. An unterminated quote
    keeps the rest of the line verbatim.
    """
    quote = value[0]
    escapes = _DOUBLE_QUOTE_ESCAPES if quote == '"' else _SINGLE_QUOTE_ESCAPES
    out: list[str] = []
    i = 1
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value) and value[i + 1] in escapes:
            out.append(escapes[value[i + 1]])
            i += 2
            continue
        if ch == quote:
            return "".join(out)
        out.append(ch)
        i += 1
    return value[1:]


def _parse_dotenv_line(raw_line: str) -> tuple[str, str] | None:
    """Parse one ``.env`` line the way python-dotenv does.

    Returns ``(key, value)`` for an assignment and ``None`` for a blank or comment line.
    Handles a leading ``export``, quoted values (``#`` kept inside quotes), and unquoted
    inline comments (`` #`` onward is dropped). A line without ``=`` yields the whole
    line as the key and an empty value; callers that care must check for ``=`` first.
    """
    line = raw_line.strip()
    if not line or line.startswith("#"):
        return None
    if line.lower().startswith("export ") or line.lower().startswith("export\t"):
        line = line[7:].strip()
    key, _, value = line.partition("=")
    key = key.strip()
    value = value.strip()
    if value[:1] in ('"', "'"):
        value = _decode_quoted_dotenv_value(value)
    else:
        match = re.search(r"\s#", value)
        if match:
            value = value[: match.start()]
        value = value.strip()
    return key, value


def load_profile_dotenv(profile_path: Path) -> dict[str, str] | None:
    """Load credentials from a profile ``.env`` file when present."""
    env_file = profile_path / ".env"
    if not os.path.exists(env_file):
        return None

    warn_if_readable_by_others(env_file)
    return _read_profile_dotenv_file(env_file)


def _profile_dotenv_assignments(env_file: Path) -> list[tuple[str, str]] | None:
    """Return the credential assignments of a profile ``.env`` file, with each name as written."""
    assignments: list[tuple[str, str]] = []
    try:
        with open(env_file, encoding="utf-8-sig") as f:
            for raw_line in f:
                if "=" not in raw_line:
                    continue
                parsed = _parse_dotenv_line(raw_line)
                if parsed is None:
                    continue
                key, value = parsed
                if key and value and key.lower() in CREDENTIAL_FIELDS["all"]:
                    assignments.append((key, value))
    except OSError:
        return None
    except UnicodeDecodeError:
        return None
    return assignments


def _profile_dotenv_credentials(assignments: list[tuple[str, str]], *, upper_case_only: bool = False) -> dict[str, str]:
    # A .env file is read here only as the source of --profile-import. The lookup reads no
    # .env file of a profile. With upper_case_only, only the names of rule L2.2 count, e.g. ORG_ID.
    credentials = {key.lower(): value for key, value in assignments if not upper_case_only or key == key.upper()}
    return filter_credentials(credentials)


def _read_profile_dotenv_file(env_file: Path) -> dict[str, str] | None:
    """Read the credential fields of a profile ``.env`` file, with no warning."""
    assignments = _profile_dotenv_assignments(env_file)
    if assignments is None:
        return None
    return _profile_dotenv_credentials(assignments) or None


def profile_config_problem(profile_path: Path) -> str | None:
    """Say why the profile's ``config.json`` cannot be used, or None when it is absent or usable."""
    config_file = profile_path / "config.json"
    if not os.path.lexists(config_file):
        return None
    return credential_file_problem(config_file)


def profile_dotenv_fields(profile_path: Path) -> list[str]:
    """Return the credential names that a ``.env`` file in a profile folder sets, as written.

    The tool does not read that file. A profile is its ``config.json``. The names
    are for the warning and the error that say so, and they are never values.
    """
    env_file = profile_path / ".env"
    if not os.path.isfile(env_file):
        return []
    return [key for key, _value in _profile_dotenv_assignments(env_file) or []]


def profile_import_command(profile_name: str, profile_path: Path) -> str:
    """Return the command that writes the ``.env`` file of a profile folder as its ``config.json``."""
    return f"cja_auto_sdr --profile-import {profile_name} {profile_path / '.env'} --profile-overwrite"


def profile_dotenv_only_message(profile_name: str, profile_path: Path) -> str:
    """Return the fix for a profile folder that holds ``.env`` and no ``config.json``."""
    return (
        f"The profile folder {profile_path} holds .env and no config.json. A profile is read from config.json only, "
        f"so the .env file is not read. To write it as config.json, run: "
        f"{profile_import_command(profile_name, profile_path)}"
    )


def profile_dotenv_not_read_message(profile_path: Path, names: list[str]) -> str:
    """Return the warning text for a ``.env`` file beside the ``config.json`` of a profile. It names no value."""
    return (
        f"{profile_path / '.env'} sets {', '.join(names)}, and the tool does not read it. "
        f"A profile is read from config.json only ({profile_path / 'config.json'}). "
        "Keep the credential in config.json and remove the .env file."
    )


def warn_profile_dotenv_not_read(profile_path: Path) -> str | None:
    """Warn once per run about a ``.env`` file beside a profile's ``config.json``. Returns the message."""
    names = profile_dotenv_fields(profile_path)
    if not names:
        return None
    message = profile_dotenv_not_read_message(profile_path, names)
    emit_warning("profile_dotenv_not_read", message, dedupe_key=str(profile_path / ".env"))
    return message


def read_profile_credentials_quietly(profile_name: str) -> dict[str, str] | None:
    """Return the credential that the lookup reads from a profile, with no warning and no log line.

    The result is None when the lookup would stop at the profile with an error, e.g.
    when the profile does not exist or its ``config.json`` cannot be used.
    """
    is_valid, _error = validate_profile_name(profile_name)
    if not is_valid:
        return None
    folder = get_profile_path(profile_name)
    if not os.path.isdir(folder) or profile_config_problem(folder):
        return None
    return read_config_credentials_quietly(folder / "config.json") or None


def load_profile_credentials(profile_name: str, logger: AnyLogger) -> dict[str, str]:
    """Load the credential of a profile from its ``config.json``.

    A profile is one source, so it is one file. A ``.env`` file in the profile
    folder is not read: beside ``config.json`` it gives a warning, and alone it
    is an error that gives the command that writes it as ``config.json``.
    """
    is_valid, error_msg = generator.validate_profile_name(profile_name)
    if not is_valid:
        hint = profile_rename_hint(profile_name)
        message = f"{error_msg} {hint}" if hint else str(error_msg)
        raise ProfileConfigError(message, profile_name=profile_name, code="invalid_profile_name")

    profile_path = generator.get_profile_path(profile_name)

    if not os.path.exists(profile_path):
        raise ProfileNotFoundError(
            f"Profile '{profile_name}' not found",
            profile_name=profile_name,
            details=f"Expected directory: {profile_path}",
            code="profile_not_found",
        )

    if not os.path.isdir(profile_path):
        raise ProfileConfigError(
            "Profile path is not a directory",
            profile_name=profile_name,
            details=str(profile_path),
            code="profile_not_found",
        )

    config_file = profile_path / "config.json"
    if not os.path.lexists(config_file):
        if os.path.exists(profile_path / ".env"):
            raise ProfileConfigError(
                f"Profile '{profile_name}' has no config.json",
                profile_name=profile_name,
                details=profile_dotenv_only_message(profile_name, profile_path),
                code="no_credential",
            )
        raise ProfileConfigError(
            f"Profile '{profile_name}' has no configuration",
            profile_name=profile_name,
            details=f"Expected config.json in {profile_path}",
            code="no_credential",
        )

    config_problem = profile_config_problem(profile_path)
    if config_problem:
        raise ProfileConfigError(
            f"Profile '{profile_name}' cannot be used",
            profile_name=profile_name,
            details=file_unreadable_message(config_file, config_problem),
            code="file_unreadable",
        )

    credentials = generator.load_profile_config_json(profile_path) or {}
    warn_profile_dotenv_not_read(profile_path)
    if not credentials:
        raise ProfileConfigError(
            f"Profile '{profile_name}' has no configuration",
            profile_name=profile_name,
            details=f"{config_file} holds no credential field that the tool can read",
            code="no_credential",
        )

    logger.debug("Profile '%s': loaded from config.json", profile_name)
    return credentials


def resolve_active_profile(cli_profile: str | None = None) -> str | None:
    """Resolve active profile: ``--profile`` > ``CJA_PROFILE`` > ``None``."""
    if isinstance(cli_profile, str) and cli_profile.strip():
        return cli_profile.strip()
    env_profile = os.environ.get("CJA_PROFILE")
    if env_profile and env_profile.strip():
        return env_profile.strip()
    return None


def _read_profile_org_id(profile_path: Path) -> str | None:
    """Read ``org_id`` from the ``config.json`` of a profile folder."""
    config_file = profile_path / "config.json"
    if not os.path.exists(config_file):
        return None
    try:
        with open(config_file, encoding="utf-8-sig") as f:
            data = load_json(f)
    except (OSError, ValueError):
        # json.JSONDecodeError is a ValueError. A config.json that cannot be read gives no org_id.
        return None
    value = data.get("org_id") if isinstance(data, dict) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def list_profiles(output_format: str = "table") -> bool:
    """List all configured profiles."""
    profiles_dir = generator.get_profiles_dir()

    if not os.path.exists(profiles_dir):
        if output_format == "json":
            print(dumps_json({"profiles": [], "count": 0}, indent=2))
        else:
            print()
            print("No profiles directory found.")
            print(f"Expected: {profiles_dir}")
            print()
            print("To create profiles, run:")
            print("  cja_auto_sdr --profile-add <profile-name>")
            print()
        return True

    profiles: list[dict[str, Any]] = []
    active_profile = resolve_active_profile(None)

    for item in sorted(profiles_dir.iterdir()):
        if not os.path.isdir(item):
            continue

        profile_name = item.name
        has_config_json = os.path.exists(item / "config.json")
        has_env = os.path.exists(item / ".env")
        is_active = profile_name == active_profile

        if has_config_json or has_env:
            config_source = []
            if has_config_json:
                config_source.append("config.json")
            if has_env:
                # The file is listed so that a person can see it. The lookup does not read it.
                config_source.append(".env")

            try:
                org_id = generator._read_profile_org_id(item)
            except Exception as e:  # noqa: BLE001 - one unreadable profile must not hide the others
                logging.getLogger(__name__).warning(
                    "Failed to read org_id from profile '%s': %s", profile_name, error_text(e)
                )
                org_id = None

            profiles.append(
                {
                    "name": profile_name,
                    "active": is_active,
                    "sources": config_source,
                    "path": str(item),
                    "org_id": org_id,
                }
            )

    if output_format == "json":
        print(dumps_json({"profiles": profiles, "count": len(profiles), "active": active_profile}, indent=2))
        return True

    print()
    print("=" * BANNER_WIDTH)
    print("AVAILABLE PROFILES")
    print("=" * BANNER_WIDTH)
    print()

    if not profiles:
        print("No profiles found.")
        print()
        print("To create a profile, run:")
        print("  cja_auto_sdr --profile-add <profile-name>")
        print()
        return True

    max_org_width = 30
    print(f"  {'Profile':<23} {'Org ID':<{max_org_width}}  {'Sources':<20} {'Status'}")
    print("  " + "-" * 60)
    for profile in profiles:
        status = "[active]" if profile["active"] else ""
        sources = ", ".join(profile["sources"])
        marker = "\u25cf" if profile["active"] else " "
        org_display = profile["org_id"] or "\u2014"
        if len(org_display) > max_org_width:
            org_display = org_display[: max_org_width - 1] + "\u2026"
        print(f"{marker} {profile['name']:<23} {org_display:<{max_org_width}}  {sources:<20} {status}")

    print()
    print(f"Total: {len(profiles)} profile(s)")
    print()
    print("Usage:")
    print("  cja_auto_sdr --profile <name> --list-dataviews")
    print("  export CJA_PROFILE=<name>")
    print()
    return True


def read_secret(prompt: str) -> str:
    """Read a secret from the terminal, and raise ``getpass.GetPassWarning`` when it would be shown.

    Without a terminal, ``getpass`` only warns and then shows the typed text. Here the warning is an error,
    so nothing is read.
    """
    import getpass
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt)  # noqa: TID251 - this is the helper


def add_profile_interactive(profile_name: str) -> bool:
    """Interactively create a new profile."""
    is_valid, error_msg = generator.validate_profile_name(profile_name)
    if not is_valid:
        print(ConsoleColors.error(f"Error: {error_msg}"), file=sys.stderr)
        return False

    profile_path = generator.get_profile_path(profile_name)

    if os.path.exists(profile_path):
        print(f"Profile '{profile_name}' already exists at: {profile_path}")
        print()
        try:
            response = input("Overwrite? [y/N]: ").strip().lower()
        except EOFError:
            print("\nAborted.")
            return False
        if response != "y":
            print("Aborted.")
            return False

    try:
        make_private_dirs(profile_path)
    except OSError as e:
        print(ConsoleColors.error(f"Error creating profile directory: {e}"), file=sys.stderr)
        return False

    print()
    print("=" * BANNER_WIDTH)
    print(f"CREATING PROFILE: {profile_name}")
    print("=" * BANNER_WIDTH)
    print()
    print("Enter your Adobe OAuth credentials.")
    print("(Get these from Adobe Developer Console → Project → Credentials)")
    print()

    try:
        org_id = input("Organization ID (ends with @AdobeOrg): ").strip()
        if not org_id:
            print(ConsoleColors.error("Error: Organization ID is required"), file=sys.stderr)
            return False

        client_id = input("Client ID: ").strip()
        if not client_id:
            print(ConsoleColors.error("Error: Client ID is required"), file=sys.stderr)
            return False

        import getpass

        try:
            secret = read_secret("Client Secret: ").strip()
        except getpass.GetPassWarning:
            print(
                ConsoleColors.error(
                    "Error: Cannot securely read secret (no TTY available). Use --profile-import instead."
                ),
                file=sys.stderr,
            )
            return False

        if not secret:
            print(ConsoleColors.error("Error: Client Secret is required"), file=sys.stderr)
            return False

        scopes = input("OAuth Scopes (from Developer Console): ").strip()
        if not scopes:
            print(ConsoleColors.error("Error: OAuth Scopes are required"), file=sys.stderr)
            return False
    except KeyboardInterrupt:
        print("\nAborted.")
        return False
    except EOFError:
        print("\nAborted.")
        return False

    config = {"org_id": org_id, "client_id": client_id, "secret": secret, "scopes": scopes}

    config_file = profile_path / "config.json"
    try:
        write_json_atomic(config_file, config, indent=2, file_mode=0o600)
    except OSError as e:
        print(ConsoleColors.error(f"Error writing config file: {e}"), file=sys.stderr)
        return False

    print()
    print(f"Profile '{profile_name}' created successfully!")
    print(f"  Location: {profile_path}")
    print()
    print("Test your profile:")
    print(f"  cja_auto_sdr --profile-test {profile_name}")
    print()
    print("Use your profile:")
    print(f"  cja_auto_sdr --profile {profile_name} --list-dataviews")
    print()
    return True


def _normalize_import_credentials(raw_credentials: dict[str, Any]) -> dict[str, str]:
    """Normalize imported credential keys to canonical config field names."""
    env_to_config_key = {env_name.lower(): config_key for config_key, env_name in ENV_VAR_MAPPING.items()}
    alias_map = {
        "organization_id": "org_id",
        "orgid": "org_id",
        "clientid": "client_id",
        "client_secret": "secret",
        "clientsecret": "secret",
    }

    normalized: dict[str, str] = {}
    for raw_key, raw_value in raw_credentials.items():
        if raw_value is None:
            continue
        key = _canonical_quality_policy_key(raw_key)
        key = env_to_config_key.get(key, key)
        key = alias_map.get(key, key)
        if key not in CREDENTIAL_FIELDS["all"]:
            continue
        # Same list handling as config.json: first secret, comma-joined scopes.
        text = normalize_credential_field(key, raw_value) if isinstance(raw_value, (list, tuple)) else str(raw_value)
        value = text.strip().strip('"').strip("'")
        if value:
            normalized[key] = value

    return normalized


def _parse_env_credentials_content(content: str) -> dict[str, str]:
    """Parse ``.env``-formatted credential content."""
    credentials: dict[str, str] = {}
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        parsed = _parse_dotenv_line(raw_line)
        if parsed is None:
            continue
        if "=" not in raw_line:
            raise ValueError(f"Invalid .env content at line {line_number}: expected KEY=VALUE")
        key, value = parsed
        if not key:
            raise ValueError(f"Invalid .env content at line {line_number}: empty key")
        credentials.update(_normalize_import_credentials({key: value}))

    return credentials


def load_profile_import_source(source_file: str | Path) -> dict[str, str]:
    """Load credentials from JSON, ``.env``, or a profile directory."""
    source_path = Path(source_file).expanduser()
    if not os.path.exists(source_path):
        raise FileNotFoundError(f"Source not found: {source_path}")

    if os.path.isdir(source_path):
        config_json_path = source_path / "config.json"
        dotenv_path = source_path / ".env"
        merged_credentials: dict[str, str] = {}

        if os.path.exists(config_json_path):
            with open(config_json_path, encoding="utf-8-sig") as f:
                config_payload = load_json(f)
            if not isinstance(config_payload, dict):
                raise ValueError(f"Invalid profile config in {config_json_path}: expected JSON object")
            nested_payload = config_payload.get("credentials")
            if isinstance(nested_payload, dict):
                config_payload = nested_payload
            merged_credentials.update(_normalize_import_credentials(config_payload))

        if os.path.exists(dotenv_path):
            merged_credentials.update(_parse_env_credentials_content(dotenv_path.read_text(encoding="utf-8-sig")))

        if not merged_credentials:
            raise ValueError(f"No credentials found in directory: {source_path}")
        return merged_credentials

    if source_path.suffix.lower() == ".json":
        with open(source_path, encoding="utf-8-sig") as f:
            payload = load_json(f)
        if not isinstance(payload, dict):
            raise ValueError("Profile import JSON must be an object")
        nested = payload.get("credentials")
        if isinstance(nested, dict):
            payload = nested
        credentials = _normalize_import_credentials(payload)
    else:
        credentials = _parse_env_credentials_content(source_path.read_text(encoding="utf-8-sig"))

    if not credentials:
        raise ValueError("No supported credential fields were found in import source")
    return credentials


def import_profile_non_interactive(profile_name: str, source_file: str | Path, overwrite: bool = False) -> bool:
    """Import a profile from JSON or ``.env`` without prompts."""
    is_valid_name, error_msg = generator.validate_profile_name(profile_name)
    if not is_valid_name:
        print(ConsoleColors.error(f"Error: {error_msg}"), file=sys.stderr)
        return False

    profile_path = generator.get_profile_path(profile_name)
    profile_exists = os.path.exists(profile_path)
    if profile_exists and not overwrite:
        print(
            ConsoleColors.error(f"Error: Profile '{profile_name}' already exists at: {profile_path}"), file=sys.stderr
        )
        print("Use --profile-overwrite with --profile-import to replace it.", file=sys.stderr)
        return False

    try:
        credentials = load_profile_import_source(source_file)
    except OSError as e:
        print(ConsoleColors.error(f"Error loading profile import source '{source_file}': {e}"), file=sys.stderr)
        return False
    except json.JSONDecodeError as e:
        print(ConsoleColors.error(f"Error loading profile import source '{source_file}': {e}"), file=sys.stderr)
        return False
    except ValueError as e:
        print(ConsoleColors.error(f"Error loading profile import source '{source_file}': {e}"), file=sys.stderr)
        return False

    validation_logger = logging.getLogger("profile_import")
    validation_logger.setLevel(logging.WARNING)
    is_usable, issues = generator.validate_credentials(
        credentials,
        validation_logger,
        strict=True,
        source=f"profile import ({source_file})",
    )
    if "scopes" in missing_standard_fields(credentials):
        # validate_credentials() only warns about it, but no command can use a profile without scopes.
        is_usable = False
        issues = [*issues, "Missing required field: 'scopes'"]
    if not is_usable:
        generator._print_error_list_to_stderr("Error: Imported credentials failed validation:", issues)
        return False

    config_payload = {
        key: value for key in ("org_id", "client_id", "secret", "scopes", "sandbox") if (value := credentials.get(key))
    }

    try:
        make_private_dirs(profile_path)
        config_path = profile_path / "config.json"
        write_json_atomic(config_path, config_payload, indent=2, file_mode=0o600, trailing_newline=True)
    except OSError as e:
        print(ConsoleColors.error(f"Error writing profile config: {e}"), file=sys.stderr)
        return False

    if profile_exists and os.path.exists(profile_path / ".env"):
        print(
            "Note: The .env file in the profile folder was kept. The tool reads config.json only, so you can remove it.",
        )

    print()
    print(f"Profile '{profile_name}' imported successfully.")
    print(f"  Source: {Path(source_file).expanduser()}")
    print(f"  Location: {profile_path}")
    print()
    print("Next steps:")
    print(f"  cja_auto_sdr --profile-test {profile_name}")
    print(f"  cja_auto_sdr --profile {profile_name} --list-dataviews")
    print()
    return True


def mask_sensitive_value(value: str, show_chars: int = 4) -> str:
    """Mask sensitive values for display.

    Kept for callers outside this package. The tool itself shows a client ID
    with ``mask_client_id`` and a secret as ``****``.
    """
    if not value:
        return "(empty)"

    if len(value) <= show_chars * 2:
        return "*" * len(value)

    # cja-rule: allow CJA012 this is a mask
    return f"{value[:show_chars]}{'*' * (len(value) - show_chars * 2)}{value[-show_chars:]}"


def show_profile(profile_name: str) -> bool:
    """Display profile configuration with masked sensitive values."""
    try:
        logger = logging.getLogger("profile_show")
        logger.setLevel(logging.WARNING)
        credentials = generator.load_profile_credentials(profile_name, logger)
    except ProfileNotFoundError as e:
        print(ConsoleColors.error(f"Error: {e}"), file=sys.stderr)
        return False
    except ProfileConfigError as e:
        print(ConsoleColors.error(f"Error: {e}"), file=sys.stderr)
        return False

    profile_path = generator.get_profile_path(profile_name)

    print()
    print("=" * BANNER_WIDTH)
    print(f"PROFILE: {profile_name}")
    print("=" * BANNER_WIDTH)
    print()
    print(f"Location: {profile_path}")
    print()

    sources = []
    if os.path.exists(profile_path / "config.json"):
        sources.append("config.json")
    if os.path.exists(profile_path / ".env"):
        sources.append(".env (not read)")
    print(f"Sources: {', '.join(sources)}")
    print()

    print("Credentials:")
    print("-" * 40)

    for key in ["org_id", "client_id", "secret", "scopes", "sandbox"]:
        if key in credentials:
            value = credentials[key]
            if key == "secret":
                # No part of the secret is shown. A profile with an empty secret has no
                # secret key here, because the loader drops empty values.
                display_value = HIDDEN_VALUE_DISPLAY
            elif key == "client_id":
                display_value = mask_client_id(value)
            else:
                display_value = value
            print(f"  {key}: {display_value}")

    print()
    return True


# The operation name of the payload check in the live test. An error with this name
# means that the product answered with something that is not a data view listing.
_PROFILE_TEST_OPERATION = "getDataViews (profile test)"
_NO_ACCESS_STATUSES = frozenset({401, 403})


@dataclass
class _ProductAnswer:
    """The last HTTP answer that the data views call got, as a response hook saw it."""

    status: int | None = None
    # For the token request of cjapy only: whether the answer held a token. The token
    # itself is never kept. None when it is not known.
    token_received: bool | None = None


def _watch_product_answers(cja: cjapy.CJA) -> _ProductAnswer:
    """Record the HTTP status of each answer that the cjapy client gets.

    cjapy reads every answer as JSON and then reads its ``content`` key. A 403, a
    429 that is still there after its retries and a body that is not JSON therefore
    all end in the same ``KeyError``. The status of the last answer tells them apart.
    The hook runs after the retries, so it sees the answer that cjapy reads.
    """
    answer = _ProductAnswer()
    hooks = getattr(getattr(getattr(cja, "connector", None), "session", None), "hooks", None)
    if not isinstance(hooks, dict):
        return answer

    def _record(response: object, *_args: Any, **_kwargs: Any) -> None:
        answer.status = getattr(response, "status_code", None)

    hooks.setdefault("response", []).append(_record)
    return answer


def _http_status_of(exc: Exception, answer: _ProductAnswer | None) -> int | None:
    """Return the HTTP status of the product's answer, or None when it is not known."""
    if answer is not None and answer.status is not None:
        return answer.status
    statuses = extract_http_status_codes(exc)
    return min(statuses) if statuses else None


def _product_check_failed_message(status: int | None) -> str:
    if status is not None and status >= 400:
        answered = f"Customer Journey Analytics answered the data views call with HTTP {status}"
    else:
        answered = "Customer Journey Analytics answered the data views call, but the tool could not read the answer"
    return (
        f"{answered}. This answer shows neither access nor missing access. "
        "Wait a few minutes and try again. If the problem stays, check Adobe's status page."
    )


# cjapy raises a plain Exception with this text when the sign-in service gives no token.
_CJAPY_MISSING_FIELDS_TEXT = "OAuth response missing required fields. Response: "
_SIGN_IN_AGAIN_FAILED = "Sign-in worked, but the tool could not sign in again for the data views call"


def _answer_holds_a_token(response: requests.Response) -> bool:
    """Return True when *response* is JSON with a token. The token itself is not kept."""
    try:
        body = response.json()
    except ValueError:
        return False
    if not isinstance(body, dict):
        return False
    granted = body.get("access_token")
    return isinstance(granted, str) and bool(granted)


class _RequestsWithRecordedPost:
    """The ``requests`` module as cjapy's connector sees it, with a ``post`` that records the answer."""

    def __init__(self, post: object, original: object) -> None:
        self.post = post
        self._original = original

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401  # any attribute of any object
        return getattr(self._original, name)


@contextmanager
def _record_sign_in_again_status(answer: _ProductAnswer) -> Iterator[None]:
    """Record the answer to the token request that cjapy sends while it creates its client.

    cjapy sends that request with ``requests.post`` and does not give the status of
    the answer when it finds no token in it. The status, and whether the answer held
    a token, tell an answer that did not come from Adobe (HTTP 200 with no token)
    from an error answer of Adobe. The record never holds the token.

    Only the name ``requests`` inside ``cjapy.connector`` is replaced, and only for
    this block. ``requests.post`` itself does not change, so other code is not
    affected. ``--profile-test`` runs in one thread, and it starts no other thread
    before this point. If another thread still creates a cjapy client during the
    block, its request goes through unchanged, because the wrapper passes every call
    on and records only the calls of the thread that opened the block.
    """
    import cjapy.connector as cjapy_connector

    own_thread = threading.get_ident()
    original = cjapy_connector.requests

    def _post(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401  # the same signature as requests
        response = original.post(*args, **kwargs)
        if threading.get_ident() == own_thread:
            answer.status = getattr(response, "status_code", None)
            answer.token_received = _answer_holds_a_token(response) if answer.status == 200 else None
        return response

    cjapy_connector.requests = _RequestsWithRecordedPost(_post, original)
    try:
        yield
    finally:
        cjapy_connector.requests = original


def _sign_in_again_failure(
    exc: Exception, credentials: Mapping[str, Any], answer: _ProductAnswer | None
) -> tuple[str, str]:
    """Return the code and the message when cjapy's own sign-in fails in the product step.

    cjapy asks the sign-in service for a token of its own when the tool creates the
    client. The first sign-in worked, so a failed second one does not show that
    access is missing. ``unreachable`` means what it means at sign-in: no answer
    came, or the answer was HTTP 200 with no token, so it did not come from Adobe.
    Every other failure is ``product_check_failed``. *answer* is what
    ``_record_sign_in_again_status`` saw of the token request. The message gives Adobe's answer as
    cjapy saw it.
    """
    if isinstance(exc, (requests.RequestException, OSError)) and not isinstance(exc, ValueError):
        detail = _without_credential_values(error_text(exc), credentials)[:MESSAGE_LIMIT]
        return "unreachable", (
            f"{_SIGN_IN_AGAIN_FAILED}, because no answer came from Adobe's sign-in service ({detail}). "
            "Check the network and the proxy, then try again."
        )
    if answer is not None and answer.status == 200 and answer.token_received is False:
        # Adobe's sign-in service answers 200 only with a token, as at sign-in.
        return "unreachable", (
            f"{_SIGN_IN_AGAIN_FAILED}, because the answer was HTTP 200 with no token, so it did not come from "
            "Adobe's sign-in service. Check the network and the proxy, then try again."
        )
    if isinstance(exc, ValueError):
        # requests raises a ValueError when the answer is not JSON.
        reason = "Adobe's sign-in service gave an answer that the tool could not read."
    else:
        text = error_text(exc)
        text = text.removeprefix(_CJAPY_MISSING_FIELDS_TEXT)
        adobe = _without_credential_values(text, credentials)[:MESSAGE_LIMIT]
        reason = f"Adobe's sign-in service gave no token. Its answer: {adobe}"
    return "product_check_failed", f"{_SIGN_IN_AGAIN_FAILED}. {reason} Wait a few minutes and try again."


def _product_access_failure(
    exc: Exception,
    credentials: Mapping[str, Any] | None = None,
    answer: _ProductAnswer | None = None,
    *,
    sign_in_again: bool = False,
) -> tuple[str, str]:
    """Return the code and the message for a failed product call of the live test.

    HTTP 401 and 403 mean that the credential has no access. Any other answer
    that shows neither access nor missing access is ``product_check_failed``:
    another HTTP error, or an answer that the tool cannot read. ``unreachable``
    means that no answer came. *answer* is what the response hook saw.

    The message can hold the text of an exception, so the secret, tokens and the
    full client ID are taken out of it before it is cut to the limit.
    With *sign_in_again*, the error came while cjapy signed in again.
    """
    if sign_in_again:
        return _sign_in_again_failure(exc, credentials or {}, answer)
    status = _http_status_of(exc, answer)
    if status in _NO_ACCESS_STATUSES:
        return "no_product_access", NO_PRODUCT_ACCESS_MESSAGE
    if status is not None:
        return "product_check_failed", _product_check_failed_message(status)
    if not isinstance(exc, KeyError) and api_connection_hint(exc) is not None:
        # The text of the error names HTTP 401 or 403.
        return "no_product_access", NO_PRODUCT_ACCESS_MESSAGE
    if isinstance(exc, (KeyError, json.JSONDecodeError)) or getattr(exc, "operation", None) == _PROFILE_TEST_OPERATION:
        # cjapy found no "content" in the answer, or the answer is not a data view listing.
        return "product_check_failed", _product_check_failed_message(None)
    summary = api_connection_error_summary(exc) or error_text(exc)
    summary = _without_credential_values(summary, credentials or {})
    # cja-rule: allow CJA012 the credentials standard sets this limit for all tools
    return "unreachable", f"The Customer Journey Analytics call failed: {summary[:MESSAGE_LIMIT]}"


def _without_credential_values(text: str, credentials: Mapping[str, Any]) -> str:
    """Return *text* with no secret, no token and no full client ID."""
    client_credential = str(credentials.get("secret") or "")
    client_id = str(credentials.get("client_id") or "")
    if client_credential:
        text = text.replace(client_credential, HIDDEN_VALUE_DISPLAY)
    if client_id:
        text = text.replace(client_id, mask_client_id(client_id))
    return redact_text(text)


def _profile_load_problem_code(profile_name: str, exc: Exception) -> str:
    """Return the standard's error code for a profile that could not be loaded."""
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return code
    if isinstance(exc, ProfileNotFoundError):
        return "profile_not_found"
    if not validate_profile_name(profile_name)[0]:
        return "invalid_profile_name"
    if profile_config_problem(get_profile_path(profile_name)):
        return "file_unreadable"
    return "no_credential"


def test_profile(profile_name: str, output_format: str = "table") -> bool:  # noqa: PT028
    """Test a profile against Adobe and report sign-in and product access separately.

    Sign-in is one token request to Adobe's sign-in service. Product access is
    one ``getDataViews`` call, which runs only when sign-in worked. With
    ``output_format="json"`` the result is printed as JSON in the live test
    shape of the Adobe credentials standard, and nothing else goes to stdout.
    """
    as_json = output_format == "json"

    def say(line: str = "") -> None:
        if not as_json:
            print(line)

    result: dict[str, Any] = {
        "schema": LIVE_TEST_SCHEMA,
        "tool": TOOL_NAME,
        "tool_version": __version__,
        "product": PRODUCT,
        "ok": False,
        "source": {"kind": "flag_profile", "name": f"profile {profile_name}"},
        "sign_in": {"ok": None, "code": None, "message": None},
        "product_access": {"ok": None, "code": None, "message": None},
    }

    def finish(passed: bool) -> bool:
        result["ok"] = passed
        if as_json:
            print(dumps_json(result, indent=2))
        return passed

    say()
    say("=" * BANNER_WIDTH)
    say(f"TESTING PROFILE: {profile_name}")
    say("=" * BANNER_WIDTH)
    say()

    try:
        logger = logging.getLogger("profile_test")
        logger.setLevel(logging.WARNING)
        credentials = generator.load_profile_credentials(profile_name, logger)
    except (ProfileNotFoundError, ProfileConfigError) as e:
        print(ConsoleColors.error(f"ERROR: {e}"), file=sys.stderr)
        result["problems"] = [{"code": _profile_load_problem_code(profile_name, e), "message": str(e)}]
        return finish(False)

    say("1. Profile found and loaded")

    issues = generator.ConfigValidator.validate_all(credentials, logger)
    if issues:
        say("2. Credential validation: WARNINGS")
        for issue in issues:
            say(f"   - {issue}")
    else:
        say("2. Credential validation: OK")

    missing = [name for name in STANDARD_FIELDS if not credentials.get(name)]
    if missing:
        message = f"The profile is missing: {', '.join(missing)}. Sign-in needs all four fields."
        result["problems"] = [{"code": "partial_source", "message": message, "missing": missing}]
        print(ConsoleColors.error(f"3. Sign-in: NOT RUN. {message}"), file=sys.stderr)
        print(ConsoleColors.error("Profile test: FAILED"), file=sys.stderr)
        return finish(False)

    say("3. Signing in to Adobe...")
    # Sign in with the values that cjapy gets, e.g. scopes without spaces.
    signed_in = sign_in_module.request_token(generator._build_cjapy_config_kwargs(credentials))
    result["sign_in"] = signed_in.as_dict()
    if not signed_in.ok:
        print(ConsoleColors.error(f"   Sign-in: FAILED ({signed_in.code})"), file=sys.stderr)
        print(ConsoleColors.error(f"   {signed_in.message}"), file=sys.stderr)
        print(ConsoleColors.error("4. Data views (getDataViews): NOT RUN, because sign-in failed"), file=sys.stderr)
        print(file=sys.stderr)
        print(ConsoleColors.error("Profile test: FAILED"), file=sys.stderr)
        print(file=sys.stderr)
        return finish(False)
    say("   Sign-in: OK")

    say("4. Asking Customer Journey Analytics for the data views (getDataViews)...")

    answer = _ProductAnswer()
    # True while cjapy creates its client, because cjapy then signs in again on its own.
    signing_in_again = False

    def _print_profile_test_failure(exc: Exception) -> bool:
        """Render a controlled product-call failure with optional remediation hint."""
        code, message = _product_access_failure(exc, credentials, answer, sign_in_again=signing_in_again)
        result["product_access"] = {"ok": False, "code": code, "message": message}
        print(ConsoleColors.error(f"   Data views: FAILED ({code})"), file=sys.stderr)
        print(ConsoleColors.error(f"   {message}"), file=sys.stderr)
        print(file=sys.stderr)
        print(ConsoleColors.error("Profile test: FAILED"), file=sys.stderr)
        print(file=sys.stderr)
        if code == "product_check_failed" or signing_in_again:
            # The answer says nothing about access, so the hints about access do not apply.
            return finish(False)

        hint = api_connection_hint(exc)
        if hint:
            for line in hint.splitlines():
                say(ConsoleColors.warning(f"  {line}"))
            say()
        say("Common issues:")
        say("  - API project not provisioned for CJA")
        say("  - Missing AEP API in Developer Console project")
        say("  - Service account not granted product profile access")
        say()
        return finish(False)

    try:
        generator._config_from_env(credentials, logger)
        signing_in_again = True
        with _record_sign_in_again_status(answer):
            cja = generator.cjapy.CJA()
        signing_in_again = False
        answer = _watch_product_answers(cja)
        dataviews = list_data_views(cja)
        normalized_dataviews = (
            []
            if dataviews is None
            else _normalize_dataview_listing_payload_or_raise(
                dataviews,
                operation=_PROFILE_TEST_OPERATION,
            )
        )
    except generator.RECOVERABLE_CONFIG_API_EXCEPTIONS as e:
        return _print_profile_test_failure(e)
    except Exception as e:
        if isinstance(e, SystemError):
            raise
        logger.debug("Unexpected profile-test connectivity error", exc_info=True)
        return _print_profile_test_failure(e)

    count = len(normalized_dataviews)
    result["product_access"] = {"ok": True, "code": None, "message": None, "data_views": count}
    if dataviews is not None:
        say("   Data views: OK")
        say(f"   Data views accessible: {count}")
    else:
        say("   Data views: OK (no data views found)")
    say()
    say("Profile test: PASSED")
    say()
    return finish(True)

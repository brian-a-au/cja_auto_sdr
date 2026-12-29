"""Configuration-related CLI helpers extracted from generator.py."""

# ruff: noqa: T201

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.config_validation import ConfigValidator
from cja_auto_sdr.core.constants import HIDDEN_VALUE_DISPLAY, MIN_PYTHON_VERSION
from cja_auto_sdr.core.credential_notices import (
    mask_client_id,
    note_file_keys,
    warn_if_readable_by_others,
)
from cja_auto_sdr.core.exceptions import error_text
from cja_auto_sdr.core.json_io import dumps_json, load_json, write_json_atomic_compatible
from cja_auto_sdr.core.lazy import LazyModule
from cja_auto_sdr.core.logging import redact_text

__all__ = [
    "_check_output_dir_access",
    "_read_config_status_file",
    "_resolve_output_dir_path",
    "generate_sample_config",
    "show_config_status",
    "validate_config_only",
]


def _generator_module() -> ModuleType:
    """Return the generator module. Tests replace this function to put a stand-in there."""
    from cja_auto_sdr import generator as _generator

    return _generator


if TYPE_CHECKING:
    from cja_auto_sdr import generator
    from cja_auto_sdr.core.logging import AnyLogger
else:
    generator = LazyModule(__name__, "_generator_module")


def _api_connection_hint(exc: Exception, *, context: str | None = None) -> str | None:
    """Return an actionable hint for common API connection failures.

    Thin wrapper around :func:`core.exceptions.api_connection_hint` so that
    existing tests and call-sites in this module keep working unchanged.
    """
    from cja_auto_sdr.core.exceptions import api_connection_hint

    return api_connection_hint(exc, context=context)


def _print_api_connection_failure(
    generator: ModuleType,
    exc: Exception,
    *,
    unexpected: bool = False,
) -> None:
    """Render validate-config API failures with consistent hint handling."""
    from cja_auto_sdr.core.exceptions import api_connection_error_summary

    hint = _api_connection_hint(exc)
    label = "API connection failed (unexpected)" if unexpected and hint is None else "API connection failed"
    summary = api_connection_error_summary(exc) or redact_text(error_text(exc))
    print(generator.ConsoleColors.error(f"  \u2717 {label}: {summary}"))
    if hint:
        print()
        for line in hint.splitlines():
            print(generator.ConsoleColors.warning(f"    {line}"))


def generate_sample_config(output_path: str = "config.sample.json") -> bool:
    """Generate a sample configuration file."""
    sample_config = {
        "org_id": "YOUR_ORG_ID@AdobeOrg",
        "client_id": "your_client_id_here",
        "secret": "your_client_secret_here",
        "scopes": "your_scopes_from_developer_console",
    }

    print()
    print("=" * generator.BANNER_WIDTH)
    print("GENERATING SAMPLE CONFIGURATION FILE")
    print("=" * generator.BANNER_WIDTH)
    print()

    try:
        # The user copies this file and puts the secret into the copy, and `cp` keeps the mode.
        write_json_atomic_compatible(output_path, sample_config, indent=2, trailing_newline=False, file_mode=0o600)

        print(f"✓ Sample configuration file created: {output_path}")
        print()
        print("Next steps:")
        print("  1. Copy the sample file to 'config.json':")
        print(f"     cp {output_path} config.json")
        print()
        print("  2. Edit config.json with your Adobe Developer Console credentials")
        print()
        print("  3. Test your configuration:")
        print("     cja_auto_sdr --list-dataviews")
        print()
        print("=" * generator.BANNER_WIDTH)
        return True
    except (PermissionError, OSError) as e:
        # cja-rule: allow CJA021 the report of this command is on stdout, also in JSON
        print(generator.ConsoleColors.error(f"ERROR: Failed to create sample config: {e!s}"))
        return False


def _read_config_status_file(config_file: str, logger: AnyLogger) -> tuple[dict[str, Any] | None, str | None]:
    """Read config JSON for --config-status and return a controlled error message on failure."""
    try:
        with open(config_file, encoding="utf-8-sig") as f:
            payload = load_json(f)
    except json.JSONDecodeError:
        return None, f"{config_file} is not valid JSON"
    except (UnicodeDecodeError, generator.ConfigurationError, OSError) as e:
        return None, f"Cannot read {config_file}: {e}"
    except (TypeError, ValueError) as e:
        logger.debug("Unexpected error reading config file in --config-status", exc_info=True)
        return None, f"Cannot read {config_file}: {error_text(e)}"

    if not isinstance(payload, dict):
        return None, f"{config_file} must contain a JSON object"

    _note_config_file(payload, config_file, logger)
    return payload, None


def _note_config_file(payload: dict[str, Any], config_file: str, logger: AnyLogger) -> None:
    """Print the warnings that a real run prints for this config file."""
    warn_if_readable_by_others(config_file)
    note_file_keys(payload, config_file, logger)


def _look_up(profile: str | None, config_file: str | Path, logger: AnyLogger) -> tuple[Any, dict[str, Any] | None]:
    """Run the credential lookup of every command. Returns the result and the source where it stopped.

    The source is the one that gives the credential, or the partial source that
    stops the lookup. It is None when the lookup stopped before it read a source,
    e.g. at a profile that does not exist.
    """
    from cja_auto_sdr.core.credentials import lookup_credential, lookup_options

    profile_flag, config_file_given = lookup_options(profile, config_file)
    found = lookup_credential(
        profile_flag=profile_flag,
        config_file=config_file,
        config_file_given=config_file_given,
        logger=logger,
    )
    # A command that looks up a credential prints the notices of that lookup on stderr.
    from cja_auto_sdr.core.credential_notices import emit_notice

    for notice in found.notices:
        emit_notice(notice["code"], notice["message"])
    decider = found.winner
    if decider is None:
        decider = next((entry for entry in found.sources if entry.get("skipped") == "partial"), None)
    return found, decider


def _source_label(entry: dict[str, Any], *, profile: str | None, config_file: str | Path) -> tuple[str, str]:
    """Return the text and the type of a source, as ``--config-status`` has always named them."""
    kind = entry["kind"]
    if kind in ("flag_profile", "profile_variable"):
        return f"Profile: {profile}", "profile"
    if kind == "environment":
        return "Environment variables", "environment"
    if kind == "dotenv":
        return f".env file: {entry['path']}", "dotenv"
    return f"Config file: {entry.get('path') or Path(config_file).resolve()}", "file"


def show_config_status(config_file: str = "config.json", profile: str | None = None, output_json: bool = False) -> bool:
    """Show configuration status without connecting to API."""
    if not output_json:
        print()
        print("=" * generator.BANNER_WIDTH)
        print("CONFIGURATION STATUS")
        print("=" * generator.BANNER_WIDTH)
        print()

    logger = logging.getLogger(__name__)

    def _emit_config_status_error(message: str, *, include_help: bool = False) -> bool:
        if output_json:
            print(dumps_json({"error": message, "valid": False}, indent=2))
        else:
            # cja-rule: allow CJA021 the report of this command is on stdout, also in JSON
            print(generator.ConsoleColors.error(f"ERROR: {message}"))
            if include_help:
                print()
                print("Options:")
                print(f"  1. Create config file: {config_file}")
                print("  2. Set environment variables: ORG_ID, CLIENT_ID, SECRET, SCOPES")
                print("  3. Create a profile: cja_auto_sdr --profile-add <name>")
                print()
                print("Generate a sample config with:")
                print("  cja_auto_sdr --sample-config")
        return False

    found, decider = _look_up(profile, config_file, logger)
    if decider is None:
        problem = found.problems[0] if found.problems else {"code": "no_credential", "message": ""}
        if problem["code"] == "no_credential" and not found.sources:
            return _emit_config_status_error("No configuration found", include_help=True)
        return _emit_config_status_error(problem["message"])
    config_source, config_source_type = _source_label(decider, profile=found.profile, config_file=config_file)
    config_data = dict(found.credential)

    fields = [
        ("org_id", "ORG_ID", True, False),
        ("client_id", "CLIENT_ID", True, True),
        ("secret", "SECRET", True, True),
        ("scopes", "SCOPES", True, False),
        ("sandbox", "SANDBOX", False, False),
    ]

    all_required_set = True
    credentials_info = {}
    for key, _display_name, required, sensitive in fields:
        value = config_data.get(key, "")
        if value:
            if key == "secret":
                # No part of the secret is shown, in the text or in the JSON.
                display_value = HIDDEN_VALUE_DISPLAY
            elif sensitive:
                display_value = mask_client_id(value)
            else:
                display_value = value
            credentials_info[key] = {"value": display_value, "set": True, "required": required}
        else:
            credentials_info[key] = {"value": None, "set": False, "required": required}
            if required:
                all_required_set = False

    if output_json:
        result = {
            "source": config_source,
            "source_type": config_source_type,
            "profile": found.profile,
            "config_file": str(Path(config_file).resolve()) if config_source_type == "file" else None,
            "credentials": credentials_info,
            "valid": all_required_set,
        }
        if found.problems:
            result["error"] = found.problems[0]["message"]
        print(dumps_json(result, indent=2))
    else:
        print(f"Source: {config_source}")
        print()
        print("Credentials:")
        for key, display_name, required, _sensitive in fields:
            info = credentials_info[key]
            if info["set"]:
                status = generator.ConsoleColors.success("✓")
                print(f"  {status} {display_name}: {info['value']}")
            elif required:
                status = generator.ConsoleColors.error("✗")
                print(f"  {status} {display_name}: not set (required)")
            else:
                print(f"  - {display_name}: not set (optional)")

        print()
        if all_required_set:
            print(generator.ConsoleColors.success("Configuration is complete."))
            print()
            print("To verify API connectivity, run:")
            print("  cja_auto_sdr --validate-config")
        else:
            print(generator.ConsoleColors.error("Configuration is incomplete."))
            if found.problems:
                print(found.problems[0]["message"])
            print()
            print("See documentation:")
            print("  https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/CONFIGURATION.md")
        print()

    return all_required_set


def _resolve_output_dir_path(output_dir: str | Path) -> Path:
    """Resolve output directory for permission checks without requiring it to exist."""
    output_path = Path(output_dir).expanduser()
    try:
        return output_path.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return Path(os.path.abspath(str(output_path)))


def _check_output_dir_access(output_dir: str | Path) -> tuple[bool, Path, str, Path | None]:
    """Check whether an output directory is writable now or creatable later."""
    resolved_dir = _resolve_output_dir_path(output_dir)

    # os.path checks return False instead of raising PermissionError when a
    # parent directory cannot be searched (Path.exists() raises before 3.14).
    if os.path.exists(resolved_dir):
        if not os.path.isdir(resolved_dir):
            return False, resolved_dir, "not_directory", None
        if os.access(resolved_dir, os.W_OK | os.X_OK):
            return True, resolved_dir, "writable", None
        return False, resolved_dir, "not_writable", None

    for candidate in resolved_dir.parents:
        if not os.path.exists(candidate):
            continue
        if not os.path.isdir(candidate):
            return False, resolved_dir, "parent_not_directory", candidate
        if os.access(candidate, os.W_OK | os.X_OK):
            return True, resolved_dir, "creatable", candidate
        return False, resolved_dir, "parent_not_writable", candidate

    return False, resolved_dir, "no_existing_parent", None


def validate_config_only(
    config_file: str = "config.json",
    profile: str | None = None,
    output_dir: str = ".",
) -> bool:
    """Validate configuration and API connectivity without processing data views."""
    print()
    print("=" * generator.BANNER_WIDTH)
    print("CONFIGURATION VALIDATION")
    print("=" * generator.BANNER_WIDTH)
    print()

    all_passed = True
    active_credentials = None
    logger = logging.getLogger(__name__)

    def display_credentials(creds: dict[str, str], source_name: str) -> bool:
        required_fields = ["org_id", "client_id", "secret", "scopes"]
        optional_fields = ["sandbox"]
        missing = []

        print()
        print("  Credential status:")
        for field_name in required_fields:
            if creds.get(field_name) is not None and not isinstance(creds[field_name], str):
                print(generator.ConsoleColors.error(f"    \u2717 {field_name}: must be a string"))
                missing.append(field_name)
            elif creds.get(field_name):
                value = creds[field_name]
                if field_name == "secret":
                    masked = HIDDEN_VALUE_DISPLAY
                elif field_name == "client_id":
                    masked = mask_client_id(value)
                else:
                    masked = value
                print(generator.ConsoleColors.success(f"    \u2713 {field_name}: {masked}"))
            else:
                print(generator.ConsoleColors.error(f"    \u2717 {field_name}: not set (required)"))
                missing.append(field_name)

        for field_name in optional_fields:
            if creds.get(field_name):
                print(generator.ConsoleColors.success(f"    \u2713 {field_name}: {creds[field_name]}"))
            else:
                print(generator.ConsoleColors.info(f"    - {field_name}: not set (optional)"))

        print()
        if missing:
            print(generator.ConsoleColors.error(f"  \u2717 Missing required fields: {', '.join(missing)}"))
            return False
        print(generator.ConsoleColors.success("  \u2713 All required fields present"))
        print(generator.ConsoleColors.info(f"  \u2192 Using: {source_name}"))
        return True

    print("[1/5] Checking environment...")
    vi = generator.sys.version_info
    python_version = f"{vi.major}.{vi.minor}.{vi.micro}"
    min_python = ".".join(map(str, MIN_PYTHON_VERSION))
    if vi >= MIN_PYTHON_VERSION:
        print(generator.ConsoleColors.success(f"  \u2713 Python {python_version} (minimum: {min_python})"))
    else:
        print(generator.ConsoleColors.error(f"  \u2717 Python {python_version} (minimum: {min_python})"))
        all_passed = False
    platform_system = generator.platform.system()
    platform_release = generator.platform.release()
    platform_label = generator.sys.platform
    if platform_system == "Darwin":
        mac_ver = generator.platform.mac_ver()[0]
        platform_label += f" (macOS {mac_ver})" if mac_ver else f" ({platform_system} {platform_release})"
    elif platform_system:
        platform_label += f" ({platform_system} {platform_release})"
    print(generator.ConsoleColors.success(f"  \u2713 Platform: {platform_label}"))

    print()
    print("[2/5] Checking dependencies...")
    # python-dotenv is required too. It is not in _CORE_DEPENDENCIES, which also names
    # the packages of the run summary, so that the run summary keeps its keys.
    for pkg in (*generator._CORE_DEPENDENCIES, "python-dotenv"):
        try:
            ver = importlib.metadata.version(pkg)
            print(generator.ConsoleColors.success(f"  \u2713 {pkg} {ver}"))
        except importlib.metadata.PackageNotFoundError:
            print(generator.ConsoleColors.error(f"  \u2717 {pkg} (not installed)"))
            all_passed = False
        except (OSError, ValueError) as exc:
            print(generator.ConsoleColors.error(f"  \u2717 {pkg} (metadata error: {exc})"))
            all_passed = False

    for pkg, purpose in (
        ("scipy", "for --org-report clustering"),
        ("argcomplete", "for shell tab-completion"),
    ):
        try:
            ver = importlib.metadata.version(pkg)
            print(f"  - {pkg} {ver} (optional, {purpose})")
        except importlib.metadata.PackageNotFoundError:
            print(f"  - {pkg} not installed (optional, {purpose})")
        except (OSError, ValueError) as exc:
            print(f"  - {pkg} metadata error: {exc} (optional, {purpose})")

    if not all_passed:
        print()
        print("=" * generator.BANNER_WIDTH)
        print(generator.ConsoleColors.error("VALIDATION FAILED - Fix issues above"))
        print("=" * generator.BANNER_WIDTH)
        return False

    print()
    print("[3/5] Checking credentials...")

    found, decider = _look_up(profile, config_file, logger)
    if decider is None:
        for problem in found.problems:
            print(generator.ConsoleColors.error(f"  \u2717 {problem['message']}"))
        all_passed = False
    else:
        source_name, _source_type = _source_label(decider, profile=found.profile, config_file=config_file)
        print(generator.ConsoleColors.success(f"  \u2713 Credential found in: {source_name}"))
        complete = display_credentials(found.credential, source_name)
        for name in found.wrong_types:
            print(generator.ConsoleColors.error(f"    \u2717 {name}: must be a string"))
        for problem in found.problems:
            print(generator.ConsoleColors.error(f"  \u2717 {problem['message']}"))
        if complete and found.ok and not found.wrong_types:
            active_credentials = dict(found.credential)
            for issue in ConfigValidator.form_issues(active_credentials):
                print(generator.ConsoleColors.warning(f"  ! {issue}"))
        else:
            all_passed = False
    print()
    print("  To see every source that the lookup reads, run: cja_auto_sdr --show-config")

    if not all_passed or active_credentials is None:
        print()
        print("=" * generator.BANNER_WIDTH)
        print(generator.ConsoleColors.error("VALIDATION FAILED - Fix issues above"))
        print("=" * generator.BANNER_WIDTH)
        return False

    print()
    print("[4/5] Testing API connection...")
    try:
        generator._config_from_env(generator.filter_credentials(active_credentials), logger)

        cja = generator.cjapy.CJA()
        print(generator.ConsoleColors.success("  \u2713 CJA client initialized"))

        from cja_auto_sdr.api.dataview_listing import list_data_views

        available_dvs = list_data_views(cja)
        if available_dvs is not None:
            normalized_dvs = generator._normalize_dataview_listing_payload_or_raise(
                available_dvs,
                operation="getDataViews (validate-config)",
            )
            dv_count = len(normalized_dvs)
            print(generator.ConsoleColors.success("  \u2713 API connection successful"))
            print(generator.ConsoleColors.success(f"  \u2713 Found {dv_count} accessible data view(s)"))
        else:
            print(generator.ConsoleColors.warning("  \u26a0 API returned empty response - connection may be unstable"))
    except (KeyboardInterrupt, SystemExit):
        print()
        print(generator.ConsoleColors.warning("Validation cancelled."))
        raise
    except generator.RECOVERABLE_CONFIG_API_EXCEPTIONS as e:
        _print_api_connection_failure(generator, e)
        all_passed = False
    except Exception as e:
        if isinstance(e, SystemError):
            raise
        _print_api_connection_failure(generator, e, unexpected=True)
        logging.getLogger(__name__).debug("Unexpected validate-config error", exc_info=True)
        all_passed = False

    if all_passed:
        print()
        print("[5/5] Checking output permissions...")
        output_access_ok, resolved_dir, access_reason, parent_dir = _check_output_dir_access(output_dir)
        if output_access_ok and access_reason == "creatable" and parent_dir is not None:
            print(
                generator.ConsoleColors.success(
                    f"  \u2713 Output directory creatable: {resolved_dir} (parent writable: {parent_dir})"
                )
            )
        elif output_access_ok:
            print(generator.ConsoleColors.success(f"  \u2713 Output directory writable: {resolved_dir}"))
        else:
            if access_reason == "not_directory":
                print(generator.ConsoleColors.error(f"  \u2717 Output path is not a directory: {resolved_dir}"))
            elif access_reason == "parent_not_directory" and parent_dir is not None:
                print(
                    generator.ConsoleColors.error(
                        "  \u2717 Cannot create output directory: "
                        f"{resolved_dir} (path component is not a directory: {parent_dir})"
                    )
                )
            elif access_reason == "parent_not_writable" and parent_dir is not None:
                print(
                    generator.ConsoleColors.error(
                        f"  \u2717 Cannot create output directory: {resolved_dir} (parent not writable: {parent_dir})"
                    )
                )
            elif access_reason == "no_existing_parent":
                print(
                    generator.ConsoleColors.error(
                        f"  \u2717 Cannot determine writable parent for output directory: {resolved_dir}"
                    )
                )
            else:
                print(generator.ConsoleColors.error(f"  \u2717 Output directory not writable: {resolved_dir}"))
            all_passed = False

    print()
    print("=" * generator.BANNER_WIDTH)
    if all_passed:
        print(generator.ConsoleColors.success("VALIDATION PASSED - Configuration is valid!"))
        print()
        print("Next steps — run with a data view to generate SDR reports:")
        print("  cja_auto_sdr <DATA_VIEW_ID>")
        print()
        print("Or list available data views:")
        print("  cja_auto_sdr --list-dataviews")
        print("=" * generator.BANNER_WIDTH)
    else:
        print(generator.ConsoleColors.error("VALIDATION FAILED - Check errors above"))
        print("=" * generator.BANNER_WIDTH)

    return all_passed

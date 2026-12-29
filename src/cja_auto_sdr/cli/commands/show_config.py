"""The config check of the Adobe credentials standard: ``--show-config``.

The check reports how the tool finds the credential, without a network call.
It runs the lookup of ``core.credentials.lookup_credential``, the one that every
command uses, and names every source that holds a value, with the path of each file.
The JSON output has the config check shape of the standard, version 1.
"""

# ruff: noqa: T201

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cja_auto_sdr.core.config_validation import ConfigValidator
from cja_auto_sdr.core.constants import BANNER_WIDTH, HIDDEN_VALUE_DISPLAY
from cja_auto_sdr.core.credential_notices import (
    CONFIG_CHECK_SCHEMA,
    PRODUCT,
    TOOL_NAME,
    mask_client_id,
    stderr_debug_logger,
    variable_names,
)
from cja_auto_sdr.core.credentials import Lookup, lookup_credential
from cja_auto_sdr.core.json_io import dumps_json
from cja_auto_sdr.core.version import __version__

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cja_auto_sdr.core.logging import AnyLogger

__all__ = ["build_config_check", "config_check_report", "render_config_check", "show_config"]


def config_check_report(found: Lookup) -> dict[str, Any]:
    """Return the result of the lookup as a dict in the config check shape of the standard."""
    credential = found.credential
    return {
        "schema": CONFIG_CHECK_SCHEMA,
        "tool": TOOL_NAME,
        "tool_version": __version__,
        "product": PRODUCT,
        "ok": found.ok,
        "profile": found.profile,
        "source": (
            {key: found.winner.get(key) for key in ("kind", "name", "path")} if found.winner is not None else None
        ),
        "sources": found.sources,
        "credential": {
            "org_id": credential.get("org_id") or None,
            "client_id": mask_client_id(credential["client_id"]) if credential.get("client_id") else None,
            "secret_set": bool(credential.get("secret")),
            "scopes": credential.get("scopes") or None,
            "sandbox": credential.get("sandbox") or None,
        },
        "problems": found.problems,
        "notices": found.notices,
        "warnings": found.warnings,
    }


def build_config_check(
    *,
    profile_flag: str | None = None,
    config_file: str | Path = "config.json",
    config_file_given: bool = False,
    logger: AnyLogger | None = None,
) -> dict[str, Any]:
    """Return the config check as a dict in the shape of the standard. Makes no network call.

    The check runs the lookup that every command uses, ``core.credentials.lookup_credential``,
    so it reports the source that a real run would use.

    Args:
        profile_flag: The value of ``--profile`` when the flag was given, else None.
            ``CJA_PROFILE`` is read here.
        config_file: The config file path, from ``--config-file`` or the default.
        config_file_given: True when ``--config-file`` or ``--config`` was given.
        logger: Receives the debug line for each unknown key of a file.
    """
    found = lookup_credential(
        profile_flag=profile_flag,
        config_file=config_file,
        config_file_given=config_file_given,
        logger=logger or logging.getLogger(__name__),
    )
    return config_check_report(found)


def _source_status(entry: dict[str, Any]) -> str:
    if entry["used"]:
        return "used"
    if entry.get("skipped") == "partial":
        return f"incomplete, the lookup stops here, missing {', '.join(entry.get('missing', []))}"
    if entry.get("skipped") == "lower_priority":
        return "not used, a higher source comes first"
    return "not used"


def render_config_check(report: dict[str, Any], form_issues: Sequence[str] = ()) -> str:
    """Return the config check as text for a person.

    *form_issues* are in the text only. The standard fixes the shape of the JSON report.
    """
    credential = report["credential"]
    lines = ["", "=" * BANNER_WIDTH, "CREDENTIAL CONFIGURATION", "=" * BANNER_WIDTH, ""]
    lines.append(f"Result: {'ready' if report['ok'] else 'not ready'}")
    lines.append(f"Profile: {report['profile'] or '(none)'}")
    lines.append("")
    lines.append("Sources, highest first:")
    if not report["sources"]:
        lines.append("  (no source holds a value)")
    for entry in report["sources"]:
        lines.append(f"  - {entry['name']} ({_source_status(entry)})")
        if entry.get("path"):
            lines.append(f"      file: {entry['path']}")
        elif entry["kind"] == "environment":
            lines.append(f"      variables: {variable_names(entry['fields'])}")
        if entry.get("variable"):
            lines.append(f"      named by the variable: {entry['variable']}")
        lines.append(f"      fields: {', '.join(entry['fields'])}")
        if entry.get("reason"):
            lines.append(f"      {entry['reason']}")
    lines.append("")
    lines.append("Credential:")
    lines.append(f"  org_id: {credential['org_id'] or 'not set'}")
    lines.append(f"  client_id: {credential['client_id'] or 'not set'}")
    lines.append(f"  secret: {HIDDEN_VALUE_DISPLAY if credential['secret_set'] else 'not set'}")
    lines.append(f"  scopes: {credential['scopes'] or 'not set'}")
    lines.append(f"  sandbox: {credential['sandbox'] or 'not set (optional)'}")
    # Warnings are printed on stderr when a file is read, so they are not repeated here.
    for title, key in (("Problems", "problems"), ("Notices", "notices")):
        if report[key]:
            lines.append("")
            lines.append(f"{title}:")
            lines.extend(f"  - [{item['code']}] {item['message']}" for item in report[key])
    if form_issues:
        lines.append("")
        lines.append("Values that may be wrong:")
        lines.extend(f"  - {issue}" for issue in form_issues)
    lines.append("")
    if report["ok"]:
        lines.append("To test the credential against Adobe, run:")
        lines.append("  cja_auto_sdr --validate-config")
        lines.append("")
    return "\n".join(lines)


def show_config(
    config_file: str | Path = "config.json",
    *,
    profile_flag: str | None = None,
    config_file_given: bool = False,
    output_json: bool = False,
    debug_lines: bool = False,
) -> bool:
    """Print the config check. Returns True when the credential is ready to use.

    With *debug_lines*, which ``--log-level DEBUG`` sets, the debug lines of the
    check go to stderr, e.g. the line that names an unknown key of a file.
    """
    found = lookup_credential(
        profile_flag=profile_flag,
        config_file=config_file,
        config_file_given=config_file_given,
        logger=stderr_debug_logger(f"{__name__}.debug") if debug_lines else logging.getLogger(__name__),
    )
    report = config_check_report(found)
    if output_json:
        print(dumps_json(report, indent=2))
    else:
        print(render_config_check(report, ConfigValidator.form_issues(found.credential)))
    return bool(report["ok"])

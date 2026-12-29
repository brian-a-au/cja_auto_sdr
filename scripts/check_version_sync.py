"""
Verify that version strings are consistent across the project.

Usage:
  uv run python scripts/check_version_sync.py          # check and report
  uv run python scripts/check_version_sync.py --require-tag
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Canonical version source
VERSION_FILE = ROOT / "src" / "cja_auto_sdr" / "core" / "version.py"


def get_canonical_version() -> str:
    """Read the canonical version from version.py."""
    rel_version_file = VERSION_FILE.relative_to(ROOT)
    try:
        content = VERSION_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"FAIL: Could not read {rel_version_file}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise SystemExit(f"FAIL: Could not decode {rel_version_file} as UTF-8: {exc}") from exc
    match = re.search(r'__version__\s*=\s*"([^"]+)"', content)
    if not match:
        raise SystemExit(f"FAIL: Could not parse version from {rel_version_file}")
    return match.group(1)


# Each entry: (relative_path, regex_pattern_with_one_capture_group, description)
VERSION_LOCATIONS: list[tuple[str, str, str]] = [
    (
        "CHANGELOG.md",
        r"^## \[(\d+\.\d+\.\d+)\]",
        "CHANGELOG.md latest release entry",
    ),
    (
        "docs/QUICK_REFERENCE.md",
        r"cheat sheet for CJA SDR Generator v(\d+\.\d+\.\d+)",
        "Quick Reference version",
    ),
    (
        "docs/QUICKSTART_GUIDE.md",
        r"cja_auto_sdr\s+(\d+\.\d+\.\d+)",
        "Quickstart Guide version output",
    ),
    (
        "docs/CONFIGURATION.md",
        r'(?:CJA SDR Generator version: |"tool_version": ")(\d+\.\d+\.\d+)',
        "Configuration samples of the log and of the JSON output",
    ),
    (
        "CLAUDE.md",
        r"Current version:\s*v(\d+\.\d+\.\d+)",
        "Claude project notes current version",
    ),
    (
        "tests/test_ux_features.py",
        r'assert __version__ == "(\d+\.\d+\.\d+)"',
        "UX features version assertion",
    ),
    (
        "tests/test_output_content_validation.py",
        r'"Tool Version":\s*"(\d+\.\d+\.\d+)"',
        "Output content validation version fixture",
    ),
    (
        "known-differences.json",
        r'"tool_version":\s*"(\d+\.\d+\.\d+)"',
        "Credentials standard adapter version",
    ),
]

# Files where the current version can stand for something else: older entries of a history,
# versions of other packages, and output that was generated once.
VERSION_HISTORY = ("CHANGELOG.md", "uv.lock", "sample_outputs/", "tests/fixtures/", "tests/standard_cases/")


def check_all(canonical: str) -> list[str]:
    """Check all version locations against canonical. Return list of errors."""
    errors = []

    for rel_path, pattern, description in VERSION_LOCATIONS:
        filepath = ROOT / rel_path
        if not filepath.exists():
            errors.append(f"  {rel_path}: file not found")
            continue

        try:
            content = filepath.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"  {rel_path}: could not read file ({exc})")
            continue
        except UnicodeDecodeError as exc:
            errors.append(f"  {rel_path}: not valid UTF-8 ({exc})")
            continue
        matches = re.findall(pattern, content, re.MULTILINE)

        if not matches:
            errors.append(f"  {rel_path}: no version match found ({description})")
            continue

        # Older versions are correct in the changelog, where the first match is the latest entry.
        # Everywhere else each match is a copy of the current version.
        copies = matches[:1] if rel_path == "CHANGELOG.md" else matches
        errors.extend(
            f"  {rel_path}: expected {canonical}, found {found} ({description})"
            for found in dict.fromkeys(copies)
            if found != canonical
        )

    return errors


def check_unlisted_copies(canonical: str) -> list[str]:
    """Return an error for each tracked file that repeats the version and is not in VERSION_LOCATIONS.

    Such a file is correct today, and the next release forgets it.
    """
    # 1.2.3 and v1.2.3, and 1_2_3 as in the name of a function
    pattern = "(v|.*_)?" + re.escape(canonical).replace(r"\.", "[._]")
    try:
        found = subprocess.run(
            ["git", "grep", "--untracked", "-lIwE", "-e", pattern],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError as exc:
        return [f"  could not search for copies of the version: {exc}"]
    if found.returncode not in (0, 1):
        return [f"  could not search for copies of the version: {found.stderr.strip()}"]
    listed = {rel_path for rel_path, _, _ in VERSION_LOCATIONS} | {VERSION_FILE.relative_to(ROOT).as_posix()}
    return [
        f"  {name}: repeats {canonical}. Remove it there, or add the file to VERSION_LOCATIONS in {Path(__file__).name}"
        for name in found.stdout.splitlines()
        if name not in listed and not name.startswith(VERSION_HISTORY)
    ]


def check_release_tag(canonical: str) -> str | None:
    """Return an error message when v<canonical> tag is missing, else None."""
    tag_name = f"v{canonical}"
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", f"refs/tags/{tag_name}"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return f"Unable to verify release tag {tag_name}: {exc}"

    if result.returncode != 0:
        stderr = (result.stderr or "").strip().lower()
        if "not a git repository" in stderr:
            return f"Unable to verify release tag {tag_name}: {ROOT} is not a git repository"
        return (
            f"Missing required release tag: {tag_name}. "
            f"Create it with: git tag {tag_name}. "
            "If it already exists remotely, run: git fetch --tags"
        )
    return None


def check_ci_tag_ref_match(canonical: str, *, github_ref: str | None = None) -> str | None:
    """Return an error if CI tag ref doesn't exactly match v<canonical>; otherwise None.

    Applies only when running under a tag ref (`refs/tags/...`). For branch refs
    or missing refs, this check is a no-op.
    """
    ref = github_ref if github_ref is not None else os.environ.get("GITHUB_REF")
    if not ref or not ref.startswith("refs/tags/"):
        return None

    expected_ref = f"refs/tags/v{canonical}"
    if ref != expected_ref:
        return f"GITHUB_REF tag mismatch: expected {expected_ref}, found {ref}"
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify version/docs/changelog sync.")
    parser.add_argument(
        "--require-tag",
        action="store_true",
        help="Require git tag v<canonical version> to exist.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    canonical = get_canonical_version()
    errors = check_all(canonical) + check_unlisted_copies(canonical)

    if args.require_tag:
        tag_error = check_release_tag(canonical)
        if tag_error is not None:
            errors.append(f"  {tag_error}")
        ref_error = check_ci_tag_ref_match(canonical)
        if ref_error is not None:
            errors.append(f"  {ref_error}")

    if errors:
        lines = [f"Version sync check FAILED (canonical: {canonical})", ""]
        lines.extend(errors)
        lines.append("")
        lines.append(f"Canonical source: {VERSION_FILE.relative_to(ROOT)}")
        sys.stdout.write("\n".join(lines) + "\n")
        raise SystemExit(1)

    sys.stdout.write(f"Version sync OK: all references match {canonical}\n")


if __name__ == "__main__":
    main()

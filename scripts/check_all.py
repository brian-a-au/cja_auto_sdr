"""Run every static check of CI at the same time, with one command.

Usage:
  uv run python scripts/check_all.py                 # check, change nothing
  uv run python scripts/check_all.py --fix           # first repair what a tool can repair: lint, format, test counts
  uv run python scripts/check_all.py --only ruff,format
  uv run python scripts/check_all.py --list

``tests/test_contract_workflows.py`` compares CHECKS with the commands of the static workflows. A check that is
added to CI must be added here too, and the other way round, so this command and CI cannot differ.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Check:
    """One static check. The commands are written as in the workflows, without ``uv run`` and its options."""

    command: str
    fix: str | None = None  # a command that repairs what the check finds


CHECKS: dict[str, Check] = {
    "ruff": Check(
        "ruff check src/ tests/ scripts/ examples/",
        fix="ruff check --fix src/ tests/ scripts/ examples/",
    ),
    "format": Check(
        "ruff format --check src/ tests/ scripts/ examples/",
        fix="ruff format src/ tests/ scripts/ examples/",
    ),
    "code-rules": Check("python scripts/check_code_rules.py"),
    "mypy": Check("mypy"),
    "mypy-windows": Check("mypy --platform win32 --cache-dir .mypy_cache/win32"),
    "actionlint": Check("python scripts/lint_tools.py actionlint"),
    "shellcheck": Check("python scripts/lint_tools.py shellcheck"),
    "lockfile": Check("uv lock --check"),
    "version-sync": Check("python scripts/check_version_sync.py"),
    "readme-links": Check("python scripts/check_pypi_readme_links.py README.md"),
    "test-counts": Check(
        "python scripts/update_test_counts.py --check",
        fix="python scripts/update_test_counts.py",
    ),
}


def _run(command: str) -> tuple[int, str, float]:
    """Run one command in the repository root with the Python of this process."""
    program, *arguments = command.split()
    if program == "python":
        words = [sys.executable, *arguments]
    elif program == "uv":
        words = [program, *arguments]
    else:
        words = [sys.executable, "-m", program, *arguments]
    start = time.monotonic()
    try:
        done = subprocess.run(
            words, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", check=False
        )
    except OSError as exc:
        return 127, str(exc), time.monotonic() - start
    return done.returncode, done.stdout, time.monotonic() - start


def _parse_args(arguments: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run every static check of CI at the same time.")
    parser.add_argument("--fix", action="store_true", help="first repair what a tool can repair")
    parser.add_argument("--only", metavar="NAMES", help="comma-separated names of the checks to run")
    parser.add_argument("--list", action="store_true", help="print the names and commands, and run nothing")
    args = parser.parse_args(arguments)
    args.names = args.only.split(",") if args.only else list(CHECKS)
    if unknown := [name for name in args.names if name not in CHECKS]:
        parser.error(f"unknown check: {', '.join(unknown)} (known: {', '.join(CHECKS)})")
    return args


def main(arguments: list[str] | None = None) -> int:
    args = _parse_args(arguments)
    if args.list:
        sys.stdout.writelines(f"{name:14}{CHECKS[name].command}\n" for name in args.names)
        return 0
    if args.fix:
        # One after the other: two of them write the same files. What stays wrong is reported below.
        for name in args.names:
            if fix := CHECKS[name].fix:
                sys.stdout.write(f"fix   {name}: {fix}\n")
                _run(fix)
    failed: list[str] = []
    with ThreadPoolExecutor(max_workers=len(args.names)) as pool:
        for name, (code, output, seconds) in zip(
            args.names, pool.map(lambda name: _run(CHECKS[name].command), args.names), strict=True
        ):
            sys.stdout.write(f"{'ok   ' if code == 0 else 'FAIL '} {name} ({seconds:.1f} s)\n")
            if code:
                failed.append(name)
                sys.stdout.write(f"{output.rstrip()}\n\n")
    if failed:
        repairable = [name for name in failed if CHECKS[name].fix]
        sys.stdout.write(f"{len(failed)} of {len(args.names)} checks failed: {', '.join(failed)}\n")
        if repairable and not args.fix:
            sys.stdout.write("Run it again with --fix to repair what a tool can repair.\n")
        return 1
    sys.stdout.write(f"All {len(args.names)} checks passed.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

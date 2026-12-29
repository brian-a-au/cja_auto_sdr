"""Fail when uv.lock holds a release that its author has withdrawn from PyPI ("yanked").

A release is yanked because it is broken or unsafe. ``uv lock --check`` does not look at that, because the
lockfile is still valid, and nothing else in this repository changes on the day of the withdrawal. So this
check runs once a week (yanked-packages.yml), and for every change of uv.lock. It uses only the standard library.

Exit codes: 0 no yanked release, 1 at least one, 2 PyPI did not answer.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PYPI = "https://pypi.org/pypi/{name}/{version}/json"
TRIES = 3


def locked_releases(lockfile: Path) -> list[tuple[str, str]]:
    """Return the name and version of each package that uv.lock takes from PyPI."""
    packages = tomllib.loads(lockfile.read_text(encoding="utf-8"))["package"]
    return sorted((item["name"], item["version"]) for item in packages if "registry" in item["source"])


def fetch_release(name: str, version: str) -> dict[str, Any]:
    """Return what PyPI says about one release."""
    request = urllib.request.Request(  # noqa: S310  # the URL is a constant with https
        PYPI.format(name=name, version=version), headers={"User-Agent": "check-yanked-packages"}
    )
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return json.load(response)["info"]  # noqa: TID251 - mypy does not check scripts
        except urllib.error.HTTPError as error:
            if error.code == 404 or attempt == TRIES:
                raise
        except OSError:
            if attempt == TRIES:
                raise
        time.sleep(2 * attempt)
    raise AssertionError("not reached")


def yanked_releases(
    releases: list[tuple[str, str]], fetch: Callable[[str, str], dict[str, Any]] = fetch_release
) -> list[str]:
    """Return one line for each yanked release, with the reason of its author."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(lambda release: fetch(*release), releases))
    return [
        f"{name} {version} is yanked: {info.get('yanked_reason') or 'no reason given'}"
        for (name, version), info in zip(releases, answers, strict=True)
        if info.get("yanked")
    ]


def main(argv: list[str] | None = None) -> int:
    """Check the lockfile and print the result."""
    parser = argparse.ArgumentParser(description="Fail when uv.lock holds a yanked release.")
    parser.add_argument("--lockfile", type=Path, default=ROOT / "uv.lock")
    lockfile = parser.parse_args(argv).lockfile
    releases = locked_releases(lockfile)
    try:
        yanked = yanked_releases(releases)
    except OSError as error:
        sys.stderr.write(f"PyPI did not answer: {error}" + "\n")
        return 2
    if yanked:
        sys.stdout.write("\n".join(yanked) + "\n")
        sys.stdout.write(
            "Run 'uv lock --upgrade-package NAME', and exclude the release in pyproject.toml, e.g. NAME!=VERSION.\n"
        )
        return 1
    sys.stdout.write(f"None of the {len(releases)} locked releases is yanked." + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

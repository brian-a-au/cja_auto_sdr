"""A long line of text stands in one page of the documentation, and other pages link to it.

Copies drift apart: when a behavior changes, one copy is corrected and the others stay wrong.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIN_WORDS = 12
"""Shorter lines, e.g. a command or a table header, may stand in several pages."""

NOT_GUIDES = ("CHANGELOG.md", "CLAUDE.md", "sample_outputs/", "tests/", ".github/")
ALLOWED: dict[str, str] = {}
"""Start of a line that may stand in several pages -> the reason."""


def _plain(line: str) -> str:
    """The words of a line, without list marks, table bars, link targets and markup."""
    text = re.sub(r"\]\([^)]*\)", "]", line)
    return " ".join(re.findall(r"[\w./-]*\w", text.lower()))


def repeated_lines(pages: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Return each long line that stands in two or more of the pages, with the names of the pages."""
    places: dict[str, set[str]] = {}
    for name, lines in pages.items():
        for line in lines:
            text = _plain(line)
            if len(text.split()) >= MIN_WORDS:
                places.setdefault(text, set()).add(name)
    return {text: sorted(names) for text, names in places.items() if len(names) > 1}


def _guides() -> dict[str, list[str]]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    names = [name for name in listed if not name.startswith(NOT_GUIDES) and (ROOT / name).is_file()]
    return {name: (ROOT / name).read_text(encoding="utf-8").splitlines() for name in names}


def test_no_long_line_stands_in_two_pages():
    pages = _guides()
    assert len(pages) > 10, "The list of pages is not complete."
    found = {text: names for text, names in repeated_lines(pages).items() if not text.startswith(tuple(ALLOWED))}
    report = "\n".join(f"  {', '.join(names)}: {text[:150]}" for text, names in sorted(found.items()))
    assert not found, f"Keep each text in one page and link to it from the others:\n{report}"


@pytest.mark.parametrize(
    ("one", "other", "repeated"),
    [
        ("- The tool " + "word " * 12, "| the **tool** " + "word " * 12 + "|", True),
        ("See [the guide](A.md) " + "word " * 12, "See [the guide](docs/B.md#c) " + "word " * 12, True),
        ("word " * 11, "word " * 11, False),
        ("one " + "word " * 12, "two " + "word " * 12, False),
    ],
    ids=["other markup", "other link target", "short", "different"],
)
def test_the_check_finds_a_copy(one, other, repeated):
    assert bool(repeated_lines({"a.md": [one], "b.md": [other]})) is repeated


def test_a_line_that_stands_twice_in_one_page_is_not_reported():
    assert not repeated_lines({"a.md": ["word " * 12] * 2})

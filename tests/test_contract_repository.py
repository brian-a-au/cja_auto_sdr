"""Facts about the repository that a person would otherwise have to remember."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

import cja_auto_sdr
from cja_auto_sdr.core import credentials
from cja_auto_sdr.output import notion_registry
from tests.category_rules import auto_test_markers_for_file

ROOT = Path(__file__).resolve().parents[1]


def _git(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, encoding="utf-8", check=False)


def _tracked(*patterns: str) -> list[str]:
    listed = _git("ls-files", "-z", *patterns)
    if listed.returncode:
        pytest.skip("not a git checkout")
    return [name for name in listed.stdout.split("\0") if name]


# Ignored on purpose, but tracked: the maintainer keeps it in the repository.
TRACKED_ALTHOUGH_IGNORED = {"CLAUDE.md"}


def test_no_ignored_file_is_tracked():
    """Git keeps a tracked file after an ignore rule is added. Two real Excel exports stayed public that way."""
    assert set(_tracked("--cached", "--ignored", "--exclude-standard")) == TRACKED_ALTHOUGH_IGNORED, (
        "Remove the file from git with `git rm --cached`, or change the rule in .gitignore."
    )


def test_git_ignores_what_the_tool_writes_and_what_holds_a_secret():
    registry = Path(notion_registry.REGISTRY_FILENAME)
    names = [
        credentials.DOTENV_FILE_NAME,
        f"{credentials.DOTENV_FILE_NAME}.production",
        credentials.DEFAULT_CONFIG_FILE,
        str(registry),
        str(notion_registry._lock_path_for(registry)),
        f"{registry}.corrupt",
        "logs/run.log",
        "CJA_DataView_Example.xlsx",
    ]
    ignored = _git("check-ignore", "--no-index", *names)
    if ignored.returncode == 128:
        pytest.skip("not a git checkout")
    missing = sorted(set(names) - set(ignored.stdout.splitlines()))
    assert not missing, f"Add these names to .gitignore, so that nobody commits them: {missing}"


def _unknown_versions(changelog: str) -> set[str]:
    released = set(re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE))
    # A version of another tool has the name of the tool before it, and a link to a standard has a slash.
    ours = re.sub(r"\baa_auto_sdr`? v?[\d.]+(?: to v?[\d.]+)?", "", changelog)
    return set(re.findall(r"(?<![\w./=-])v(\d+\.\d+\.\d+)\b", ours)) - released


def test_the_changelog_names_only_versions_that_exist():
    unknown = _unknown_versions((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    assert not unknown, f"CHANGELOG.md names versions that have no `## [x.y.z]` heading there: {sorted(unknown)}"


def test_the_changelog_check_finds_a_typing_error():
    assert _unknown_versions("## [3.2.4]\n- Backport of v2.3.4, as in aa_auto_sdr v1.0.0 to v1.1.0\n") == {"2.3.4"}


# The past stays as it was, and docs/performance/ holds records of single measurements. scripts/update_test_counts.py writes and checks the numbers in the other two files.
MAY_COUNT = {"CHANGELOG.md", "README.md", "tests/README.md"}
TYPED_COUNT = re.compile(
    r"\b\d[\d,.]*[kK]?\+?\s+(?:(?:comprehensive|detailed|unit|tracked)\s+)?(?:tests|lines\b(?=[,)])|guides|files covering)"
    r"|\bacross \d+ files\b|\ball \d+ files\b"
)


def test_no_document_counts_files_tests_or_lines_by_hand():
    found = [
        f"{name}:{number}: {match.group()}"
        for name in _tracked("*.md")
        if name not in MAY_COUNT and not name.startswith("docs/performance/")
        for number, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1)
        for match in TYPED_COUNT.finditer(line)
    ]
    found += [
        f"README.md: {match.group()}"
        for match in TYPED_COUNT.finditer((ROOT / "README.md").read_text(encoding="utf-8"))
        if not match.group().endswith("tests")
    ]
    assert not found, "Leave the number out. Nobody updates it, and it becomes wrong:\n" + "\n".join(found)


@pytest.mark.parametrize(
    "text", ["Tests: 6,031 tests", "(20+ guides)", "(~553 lines)", "5 detailed guides", "23 files covering: x"]
)
def test_the_count_check_finds_a_typed_number(text):
    assert TYPED_COUNT.search(text)


# The coverage job leaves slow tests out, so a file must not become slow only because of its name.
SLOW_FILES: set[str] = set()


def test_every_slow_file_is_slow_on_purpose():
    slow = {path.name for path in ROOT.glob("tests/test_*.py") if "slow" in auto_test_markers_for_file(path.name)}
    assert slow == SLOW_FILES, (
        "tests/category_rules.py marks a file as slow because of a word in its name. The coverage job then skips it. "
        "Rename the file, or add it to SLOW_FILES when it is slow."
    )


def test_the_package_under_test_is_the_one_in_this_checkout():
    """A second checkout or an installed wheel would make every result here meaningless."""
    assert Path(cja_auto_sdr.__file__).is_relative_to(ROOT / "src")

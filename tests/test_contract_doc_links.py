"""Every link, anchor and repository file name in the documentation must lead somewhere.

Files are moved and headings are reworded, and nothing else notices the links that pointed at them. The check
is offline: it covers links inside the repository, also those written as a GitHub URL, and the file names that
the documentation and the messages of the tool mention.
"""

from __future__ import annotations

import ast
import functools
import itertools
import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import pytest

pytest.importorskip("markdown_it")

from scripts.check_pypi_readme_links import MARKDOWN, _html_targets, _inline_targets

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_URL = re.compile(r"^https?://github\.com/([^/]+)/cja_auto_sdr(?:/(?:blob|tree)/main/([^?]*))?$")
OWNER = "brian-a-au"

# Names of removed files are correct in a history.
HISTORY = {"CHANGELOG.md"}

# "file: name" -> why the documentation names a file that is not in the repository.
MISSING_ON_PURPOSE = {
    "docs/DATA_VIEW_NAMES.md: .github/workflows/sdr-generation.yml": "The reader makes this file in a repository of their own.",
}


@functools.cache
def _tracked() -> frozenset[str]:
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    # A file that is new and not yet added counts too, so that the check does not depend on `git add`.
    new = subprocess.run(
        ["git", "ls-files", "-z", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return frozenset(name for name in (listed + new).split("\0") if name and (ROOT / name).exists())


@functools.cache
def _folders() -> frozenset[str]:
    return frozenset(str(parent) for name in _tracked() for parent in PurePosixPath(name).parents)


def _documents() -> list[str]:
    return sorted(name for name in _tracked() if name.endswith(".md") and not name.startswith("tests/standard_cases/"))


def _exists(name: str) -> bool:
    name = name.rstrip("/") or "."
    return name in _tracked() or name in _folders()


@functools.cache
def _tokens(document: str) -> tuple[list, dict]:
    env: dict = {}
    return MARKDOWN.parse((ROOT / document).read_text(encoding="utf-8"), env), env


@functools.cache
def _anchors(document: str) -> frozenset[str]:
    """Return the anchors that GitHub makes for the headings, and those set in HTML."""
    tokens, _ = _tokens(document)
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    for heading, inline in itertools.pairwise(tokens):
        if heading.type != "heading_open":
            continue
        text = "".join(
            child.content for child in inline.children or [] if child.type in ("text", "code_inline", "image")
        )
        slug = re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-")
        number = seen.get(slug, 0)
        seen[slug] = number + 1
        anchors.add(f"{slug}-{number}" if number else slug)
    html = re.findall(r"<[^>]+\b(?:id|name)=[\"']([^\"']+)[\"']", (ROOT / document).read_text(encoding="utf-8"))
    return frozenset(anchors | set(html))


def _links(document: str) -> list[tuple[int, str]]:
    tokens, env = _tokens(document)
    links = [(reference["map"][0] + 1, reference["href"]) for reference in env.get("references", {}).values()]
    for token in tokens:
        if not token.map:
            continue
        line = token.map[0] + 1
        if token.type == "html_block":
            links.extend((line + offset - 1, value) for offset, value in _html_targets(token.content))
        elif token.type == "inline" and token.children:
            links.extend(_inline_targets(token.children, line))
    return links


def _broken(document: str, target: str) -> str | None:
    """Return what is wrong with a link, or None."""
    link, _, anchor = target.partition("#")
    if own := REPOSITORY_URL.match(link):
        owner, path = own.groups()
        if owner != OWNER:
            return f"names the repository of {owner!r}, not of {OWNER!r}"
        if path is None:
            return None
        resolved = unquote(path)
    elif urlsplit(link).scheme or link.startswith("//"):
        return None
    elif not link:
        resolved = document
    else:
        # GitHub shows the pages of the repository itself (issues, actions) at ../../<page>.
        if re.match(r"^(\.\./)+(issues|actions|releases|security|pulls)\b", link):
            return None
        parts: list[str] = []
        for part in [*PurePosixPath(document).parent.parts, *unquote(link.split("?")[0]).split("/")]:
            if part == ".." and parts:
                parts.pop()
            elif part not in ("", ".", ".."):
                parts.append(part)
        resolved = "/".join(parts)
    if not _exists(resolved):
        return f"no file or folder {resolved!r} in the repository"
    if anchor and resolved.endswith(".md") and not re.match(r"L\d+", anchor):
        if unquote(anchor) not in _anchors(resolved):
            return f"{resolved} has no heading with the anchor #{anchor}"
    return None


def test_every_link_in_the_documentation_leads_somewhere():
    broken = [
        f"{document}:{line}: {target}: {problem}"
        for document in _documents()
        for line, target in _links(document)
        if (problem := _broken(document, target))
    ]
    assert not broken, "Fix the link, or restore what it points at:\n" + "\n".join(broken)


def _repository_names(text: str) -> set[str]:
    """Return the names in a text that can only mean a file of this repository, e.g., docs/CLI_REFERENCE.md."""
    top = "|".join(sorted(re.escape(name) for name in _folders() if name != "." and "/" not in name))
    found = re.findall(rf"(?<![\w./~-])((?:{top})/[\w./-]*\.(?:md|py|sh|json|ya?ml|toml|txt))\b(?![*<{{])", text)
    guides = re.findall(r"(?<![\w./~<{*-])([A-Z][A-Z0-9_]{3,}\.md)\b", text)
    return {*found, *guides}


def _knows(name: str) -> bool:
    return _exists(name) if "/" in name else any(PurePosixPath(known).name == name for known in _tracked())


def _named_files() -> dict[str, set[str]]:
    named = {
        document: _repository_names((ROOT / document).read_text(encoding="utf-8"))
        for document in _documents()
        if document not in HISTORY
    }
    for source in sorted(name for name in _tracked() if name.startswith("src/") and name.endswith(".py")):
        tree = ast.parse((ROOT / source).read_text(encoding="utf-8"))
        texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        named[source] = set().union(*map(_repository_names, texts))
    return named


def test_every_repository_file_named_in_the_docs_and_messages_exists():
    missing = {f"{place}: {name}" for place, names in _named_files().items() for name in names if not _knows(name)}
    new = missing - MISSING_ON_PURPOSE.keys()
    assert not new, "These name a file that is not in the repository. Correct the name:\n" + "\n".join(sorted(new))
    stale = MISSING_ON_PURPOSE.keys() - missing
    assert not stale, f"Remove these from MISSING_ON_PURPOSE, they are no longer needed: {sorted(stale)}"

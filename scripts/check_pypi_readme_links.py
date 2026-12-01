"""Reject repository-relative links in PyPI long descriptions.

PyPI renders the distribution metadata without a repository base URL, so links
such as ``docs/INSTALLATION.md`` point back into pypi.org instead of GitHub.

Usage:
  uv run python scripts/check_pypi_readme_links.py dist/*
"""

from __future__ import annotations

import argparse
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from email import policy
from email.parser import Parser
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token

# PyPI renders a Markdown long description as GitHub Flavored Markdown.
MARKDOWN = MarkdownIt("commonmark", {"store_labels": True}).enable("table").enable("strikethrough")
# A browser strips leading and trailing ASCII whitespace from a URL attribute.
ASCII_WHITESPACE = " \t\n\f\r"


@dataclass(frozen=True)
class LinkIssue:
    """One unsupported link in a rendered long description.

    ``line`` is the line of a reference definition or of a tag in an HTML block.
    For a target inside a paragraph or a table cell, it is the first line of
    that block.
    """

    line: int
    target: str


class _HTMLDestinationParser(HTMLParser):
    """Collect ``(line in the fragment, value)`` for each ``href`` and ``src``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.targets: list[tuple[int, str]] = []

    def _record_attributes(self, attrs: list[tuple[str, str | None]]) -> None:
        line, _ = self.getpos()
        for name, value in attrs:
            if name.lower() in {"href", "src"}:
                self.targets.append((line, (value or "").strip(ASCII_WHITESPACE)))

    def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._record_attributes(attrs)

    def handle_startendtag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._record_attributes(attrs)


def _html_targets(html: str) -> list[tuple[int, str]]:
    parser = _HTMLDestinationParser()
    parser.feed(html)
    parser.close()
    return parser.targets


def _is_unsupported_relative_target(target: str) -> bool:
    return not (target.startswith(("#", "//")) or urlsplit(target).scheme)


def _inline_targets(children: list[Token], first_line: int) -> list[tuple[int, str]]:
    """Return ``(first line of the block, target)`` for the links, images and inline HTML of one inline token.

    markdown-it-py gives no line for a token inside a paragraph or a table cell,
    so each target here is reported at the first line of the block that holds it.
    A link or image that came from a reference carries the reference label in its
    ``meta``. It is left out, because its target is reported at the definition.
    """
    targets: list[tuple[int, str]] = []
    for child in children:
        if child.type in {"link_open", "image"} and "label" not in child.meta:
            attribute = "href" if child.type == "link_open" else "src"
            targets.append((first_line, MARKDOWN.normalizeLinkText(str(child.attrGet(attribute) or ""))))
        elif child.type == "html_inline":
            targets.extend((first_line, value) for _offset, value in _html_targets(child.content))
        if child.children:
            targets.extend(_inline_targets(child.children, first_line))
    return targets


def find_unsupported_relative_links(markdown: str) -> list[LinkIssue]:
    """Return repository-relative Markdown and HTML destinations.

    markdown-it-py reads the text as CommonMark, so code blocks, code spans and
    escaped brackets hold no link. Link, image and reference definition targets
    come from its tokens, and ``href`` and ``src`` come from its HTML tokens.
    A reference definition and a tag in an HTML block are reported at their own
    line. A target inside a paragraph or a table cell is reported at the first
    line of that block, because markdown-it-py gives no exact line for it.
    """
    env: dict = {}
    tokens = MARKDOWN.parse(markdown, env)
    targets: list[tuple[int, str]] = [
        (reference["map"][0] + 1, MARKDOWN.normalizeLinkText(reference["href"]))
        for reference in env.get("references", {}).values()
    ]
    for token in tokens:
        if not token.map:
            continue
        first_line = token.map[0] + 1
        if token.type == "html_block":
            targets.extend((first_line + offset - 1, value) for offset, value in _html_targets(token.content))
        elif token.type == "inline" and token.children:
            targets.extend(_inline_targets(token.children, first_line))

    return [
        LinkIssue(line=line, target=target)
        for line, target in sorted(targets, key=lambda item: item[0])
        if target and _is_unsupported_relative_target(target)
    ]


def _metadata_payload(data: bytes, *, source: Path) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{source}: metadata is not UTF-8 ({exc})") from exc
    message = Parser(policy=policy.default).parsestr(text)
    payload = message.get_payload()
    if not isinstance(payload, str):
        raise ValueError(f"{source}: metadata long description is not text")
    return payload


def read_long_description(path: Path) -> str:
    """Read a README or the long description embedded in a wheel/sdist."""
    if path.suffix.lower() in {".md", ".markdown"}:
        return path.read_text(encoding="utf-8")

    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as archive:
            candidates = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
            if len(candidates) != 1:
                raise ValueError(f"{path}: expected one wheel METADATA file, found {len(candidates)}")
            return _metadata_payload(archive.read(candidates[0]), source=path)

    if path.name.endswith(".tar.gz"):
        with tarfile.open(path, mode="r:gz") as archive:
            candidates = [
                member
                for member in archive.getmembers()
                if member.name.count("/") == 1 and member.name.endswith("/PKG-INFO")
            ]
            if len(candidates) != 1:
                raise ValueError(f"{path}: expected one sdist PKG-INFO file, found {len(candidates)}")
            extracted = archive.extractfile(candidates[0])
            if extracted is None:
                raise ValueError(f"{path}: could not read sdist PKG-INFO")
            return _metadata_payload(extracted.read(), source=path)

    raise ValueError(f"{path}: expected a Markdown file, wheel, or .tar.gz sdist")


def check_paths(paths: list[Path]) -> list[str]:
    """Return validation errors for all supplied artifacts."""
    errors: list[str] = []
    for path in paths:
        try:
            description = read_long_description(path)
        except (OSError, UnicodeDecodeError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
            errors.append(str(exc))
            continue

        errors.extend(
            f"{path}:{issue.line}: unsupported relative PyPI README link: {issue.target}"
            for issue in find_unsupported_relative_links(description)
        )
    return errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate PyPI README links in built distributions.")
    parser.add_argument("paths", nargs="+", type=Path, help="Markdown, wheel, or sdist paths to validate")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    errors = check_paths(args.paths)
    if errors:
        sys.stdout.write("PyPI README link check FAILED\n\n")
        sys.stdout.write("\n".join(f"  {error}" for error in errors) + "\n")
        sys.stdout.write("\nA link inside a paragraph or a table cell is reported at the first line of that block.\n")
        raise SystemExit(1)

    sys.stdout.write(f"PyPI README link check OK: {len(args.paths)} artifact(s) validated\n")


if __name__ == "__main__":
    main()

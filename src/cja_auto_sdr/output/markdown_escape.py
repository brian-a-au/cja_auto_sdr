"""Shared Markdown table cell escaping (dependency-free)."""

from __future__ import annotations

import re

# "&amp;" and "&#60;" in a name are plain text for the user, but Markdown turns them into one character.
_CHARACTER_REFERENCE = re.compile(r"&(?=#?\w+;)")


def escape_markdown_inline(value: object) -> str:
    """Escape the characters that would change or hide the text of *value*.

    Markdown removes an unknown HTML tag such as ``<Page Name>`` from the page, and
    turns ``[text](target)`` into a link. The text of a name must stay as it is.
    """
    # cja-rule: allow CJA011 this is the shared helper
    text = str(value).replace("\\", "\\\\").replace("|", "\\|").replace("`", "\\`")
    # cja-rule: allow CJA011 this is the shared helper
    text = text.replace("<", "\\<").replace("](", "]\\(")
    return _CHARACTER_REFERENCE.sub("&amp;", text)


def escape_markdown_table_cell(value: object) -> str:
    """Escape Markdown table cell content without changing readable text."""
    return escape_markdown_inline(value).replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")


def markdown_code(value: object) -> str:
    """Return *value* as a code span that is safe in a table cell.

    Markdown shows a backslash escape inside a code span as it is, so only the pipe is
    escaped, and a value with backticks gets a longer fence.
    """
    # cja-rule: allow CJA011 this is the shared helper
    text = re.sub(r"\s*[\r\n]+\s*", " ", str(value)).replace("|", "\\|")
    if not text.strip():
        return ""
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    padding = " " if "`" in (text[0], text[-1]) else ""
    return f"{fence}{padding}{text}{padding}{fence}"

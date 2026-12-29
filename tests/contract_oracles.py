"""Read the files and the streams that the CLI writes, and judge them without knowing what they should say.

Every reader turns one artifact into a ``Document``: the text of its cells, and a list of
problems that are wrong in any output, whatever the data is. A CSV file with a row that
is too short, a formula made of a name, a ``nan`` in a table and a Markdown table that a
pipe character broke are such problems.

``READERS`` maps a file suffix to its reader. An output with a new suffix fails with a
message that asks for a reader, so that no file is left out in silence.
"""

from __future__ import annotations

import copy
import csv
import io
import itertools
import json
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd
from markdown_it import MarkdownIt
from markdown_it.rules_block.table import escapedSplit

# A missing value that was turned into text. The CJA API has no such values, so they come
# from Python, pandas, numpy or JavaScript.
LEAKED_VALUE = re.compile(
    r"(?<![\w.'/\-])(nan|NaN|None|NaT|<NA>|undefined|\[object \w+\]|(?:np|numpy)\.\w+\(|<\w+(?:\.\w+)* object at 0x)(?![\w'/\-])"
)
ANSI_CODE = re.compile(r"\x1b\[(?:[0-9;]*[A-Za-z])?")
TRACEBACK = "Traceback (most recent call last)"
CUT_MARKS = ("..", "\u2026")
EXCEL_CELL_LIMIT = 32767
_LEAKED_CELL = {"nan", "NaN", "None", "none", "NaT", "nat", "<NA>", "<na>", "null", "undefined"}
_VOID_TAGS = frozenset("area base br col embed hr img input link meta source track wbr".split())
_WINDOWS_NAMES = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)")


@dataclass
class Document:
    """One artifact as text. ``cells`` holds one entry for each cell, leaf or line."""

    name: str
    cells: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    data: Any = None

    @property
    def text(self) -> str:
        """All cells, one on each line, with every run of white space as one space."""
        return "\n".join(" ".join(cell.split()) for cell in self.cells)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def json_leaves(value: Any) -> Iterator[str]:
    """Every string in a JSON value, keys included."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from json_leaves(item)
    elif isinstance(value, list):
        for item in value:
            yield from json_leaves(item)
    elif isinstance(value, str):
        yield value


def read_json(name: str, text: str) -> Document:
    document = Document(name)
    try:
        document.data = json.loads(text, parse_constant=_reject_constant)
    except ValueError as error:
        document.problems.append(f"is not strict JSON: {error}")
        return document
    document.cells = list(json_leaves(document.data))
    return document


def read_csv(name: str, text: str) -> Document:
    document = Document(name)
    rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    document.data = rows
    if not rows or not any(rows[0]):
        document.problems.append("has no header row, so a reader cannot tell an empty table from a broken file")
        return document
    if wrong := sorted({len(row) for row in rows} - {len(rows[0])}):
        document.problems.append(f"has rows with {wrong} columns under a header with {len(rows[0])}")
    # pandas turns a column of whole numbers with one empty cell into 3.0. Build such a table with dtype=object.
    counts = [
        index for index, title in enumerate(rows[0]) if re.search(r"\b(count|occurrences)$", title, re.IGNORECASE)
    ]
    if broken := {row[index] for row in rows[1:] for index in counts if index < len(row) and "." in row[index]}:
        document.problems.append(f"shows a count with a decimal point: {sorted(broken)[:4]}")
    try:
        pd.read_csv(io.StringIO(text))
    except ValueError as error:
        document.problems.append(f"cannot be read with pandas: {error}")
    document.cells = [cell for row in rows for cell in row]
    return document


class _HtmlText(HTMLParser):
    """Collects the text of each element and reports tags that do not match."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.open: list[str] = []
        self.tags: list[tuple[str, tuple[str, ...]]] = []
        self.cells: list[str] = [""]
        self.problems: list[str] = []
        self.row: tuple[str, int] | None = None

    def _check_row(self) -> None:
        """The class of a row names its severity, so the row must have a cell with that severity."""
        severity, start = self.row or ("", 0)
        words = {cell.strip().upper() for cell in self.cells[start:]}
        if severity and severity not in words:
            self.problems.append(f"colors a row as {severity}, and the row says {sorted(words - {''})[:4]}")
        self.row = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            classes = dict(attrs).get("class") or ""
            self.row = (next(iter(re.findall(r"severity-(\w+)", classes)), "").upper(), len(self.cells))
        self.tags.append((tag, tuple(key for key, _ in attrs)))
        self.cells.extend(value for key, value in attrs if value and key in ("title", "alt"))
        if tag == "br":
            self.cells[-1] += " "
        if tag not in _VOID_TAGS:
            self.open.append(tag)
            if tag not in ("b", "strong", "em", "i", "code", "span", "small"):
                self.cells.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        if not self.open or self.open[-1] != tag:
            self.problems.append(f"has </{tag}> inside {self.open[-3:]} at line {self.getpos()[0]}")
            if tag not in self.open:
                return
            while self.open[-1] != tag:
                self.open.pop()
        self.open.pop()
        if tag == "tr":
            self._check_row()
        if tag not in ("b", "strong", "em", "i", "code", "span", "small"):
            self.cells.append("")

    def handle_data(self, data: str) -> None:
        if not self.open or self.open[-1] not in ("style", "script"):
            self.cells[-1] += data


def read_html(name: str, text: str) -> Document:
    parser = _HtmlText()
    parser.feed(text)
    parser.close()
    problems = parser.problems + ([f"does not close {parser.open}"] if parser.open else [])
    return Document(name, [cell.strip() for cell in parser.cells if cell.strip()], problems, data=parser.tags)


_MARKDOWN = MarkdownIt("commonmark").enable("table")


def _inline_text(token: Any) -> tuple[str, list[str]]:
    text, foreign = "", []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            text += child.content
        elif child.type in ("softbreak", "hardbreak"):
            text += " "
        elif child.type == "html_inline":
            if re.fullmatch(r"<br\s*/?>|</?(sub|sup|details|summary|b|strong)>", child.content):
                text += " "
            else:
                foreign.append(child.content)
    return text, foreign


def read_markdown(name: str, text: str) -> Document:
    document = Document(name)
    lines = text.splitlines()
    in_table: set[int] = set()
    for token in _MARKDOWN.parse(text):
        if token.type == "table_open":
            start, end = token.map
            in_table.update(range(start, end))
            widths = [
                len(escapedSplit(lines[number].strip().removeprefix("|").removesuffix("|")))
                for number in range(start, end)
            ]
            for number, width in zip(range(start, end), widths, strict=True):
                if width != widths[0]:
                    document.problems.append(
                        f"line {number + 1} has {width} table cells under a header with {widths[0]}: {lines[number][:160]}"
                    )
        elif token.type == "inline":
            cell, foreign = _inline_text(token)
            document.cells.append(cell)
            document.problems.extend(f"has raw HTML from the data: {tag}" for tag in foreign)
        elif token.type in ("fence", "code_block"):
            document.cells.extend(token.content.splitlines())
            in_table.update(range(*token.map))
        elif token.type == "html_block" and not re.match(r"\s*</?(details|summary|br|sub|sup|!--)", token.content):
            document.problems.append(f"has a raw HTML block: {token.content[:160]}")
        elif token.type == "html_block":
            document.cells.append(re.sub(r"<[^>]*>", " ", token.content))
    for number, line in enumerate(lines):
        if line.lstrip().startswith("|") and number not in in_table:
            document.problems.append(f"line {number + 1} starts like a table row but is not in a table: {line[:160]}")
    return document


def read_excel(path: Path) -> Document:
    document = Document(path.name, data={})
    book = openpyxl.load_workbook(path)
    for sheet in book:
        rows = []
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    document.problems.append(
                        f"{sheet.title}!{cell.coordinate} is a formula made of data: {cell.value!r}"
                    )
                if cell.data_type == "e":
                    document.problems.append(f"{sheet.title}!{cell.coordinate} is an error value: {cell.value!r}")
                if cell.hyperlink is not None:
                    document.problems.append(f"{sheet.title}!{cell.coordinate} is a link made of data: {cell.value!r}")
                if isinstance(cell.value, str):
                    document.cells.append(cell.value)
                    if len(cell.value) == EXCEL_CELL_LIMIT and not any(mark in cell.value[-20:] for mark in CUT_MARKS):
                        place = f"{sheet.title}!{cell.coordinate}"
                        document.problems.append(f"{place} is cut at the limit of Excel without a sign of the cut")
            rows.append([cell.value for cell in row])
        document.data[sheet.title] = rows
        document.problems.extend(_percent_columns(sheet))
        document.problems.extend(_cells_without_their_row_format(sheet))
    return document


def _cells_without_their_row_format(sheet: Any) -> Iterator[str]:
    """A table has colored rows or white ones below its header. A white cell or row in between has lost its format."""
    colored = False
    for row in reversed(list(sheet.iter_rows())):
        values = [cell for cell in row if cell.value is not None]
        plain = [cell for cell in values if not cell.has_style]
        filled = len(plain) < len(values) and any(cell.fill.fill_type for cell in values)
        if plain and (filled or colored) and row[0].row > 1:
            yield f"{sheet.title}!{plain[0].coordinate} has no format, although its row or the next one has a color"
            return
        colored = filled


def _percent_columns(sheet: Any) -> Iterator[str]:
    """A column that is named after a percentage and holds fractions needs a percent format."""
    for column in sheet.iter_cols():
        header = None
        for cell in column:
            if isinstance(cell.value, str):
                header = cell.value if "%" in cell.value else None
            elif header and isinstance(cell.value, float) and 0 < cell.value < 1 and "%" not in cell.number_format:
                yield f"{sheet.title}!{cell.coordinate} shows {cell.value} under the header {header!r}"
                break


def read_text(name: str, text: str) -> Document:
    return Document(name, text.splitlines())


def _utf8(reader: Callable[[str, str], Document]) -> Callable[[Path], Document]:
    def read(path: Path) -> Document:
        return reader(path.name, path.read_bytes().decode("utf-8-sig"))

    return read


READERS: dict[str, Callable[[Path], Document]] = {
    ".json": _utf8(read_json),
    ".csv": _utf8(read_csv),
    ".html": _utf8(read_html),
    ".md": _utf8(read_markdown),
    ".xlsx": read_excel,
    ".log": _utf8(read_text),
    ".lock": _utf8(read_text),
}


def read_document(path: Path) -> Document:
    """Read one written file with the reader of its suffix, and add the problems of its name."""
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise AssertionError(f"No reader for {path.name}. Add one for {path.suffix!r} to READERS in {__file__}.")
    try:
        document = reader(path)
    except (UnicodeDecodeError, csv.Error) as error:
        document = Document(path.name, problems=[f"cannot be read: {error}"])
    document.problems.extend(file_name_problems(path.name))
    return document


def file_name_problems(name: str) -> list[str]:
    """Reasons why a file name does not work on one of the supported systems."""
    problems = []
    if bad := sorted(set(re.findall(r'[<>:"/\\|?*\x00-\x1f]', name))):
        problems.append(f"has a name with the characters {bad}, which Windows does not allow")
    if name.endswith((" ", ".")) or name.startswith(" "):
        problems.append("has a name that starts or ends with a space or a dot")
    if _WINDOWS_NAMES.match(name):
        problems.append("has a name that Windows reserves for a device")
    if len(name.encode("utf-8")) > 255:
        problems.append("has a name of more than 255 bytes")
    if doubled := re.search(r"(?:^|_)([A-Za-z]{2,}_)\1", name):
        problems.append(f"has the part {doubled[1]!r} twice, because the template adds what the value already has")
    return problems


def text_problems(document: Document, *, allowed: Iterable[str] = ()) -> list[str]:
    """Problems in the text of any document: leaked missing values and terminal codes.

    *allowed* names the real values of the data that look like a missing value.
    """
    allowed = set(allowed)
    problems = []
    for cell in document.cells:
        stripped = cell.strip()
        if ANSI_CODE.search(cell):
            problems.append(f"holds terminal color codes: {cell[:80]!r}")
        elif stripped not in allowed and (stripped in _LEAKED_CELL or LEAKED_VALUE.search(cell)):
            match = LEAKED_VALUE.search(cell)
            start = max(0, match.start() - 60) if match else 0
            problems.append(f"shows a missing value as text: {cell[start : start + 140]!r}")
    return problems


# ---------------------------------------------------------------------------
# One run of the CLI as documents
# ---------------------------------------------------------------------------


def output_formats() -> list[str]:
    """Every value of ``--format``, read from the parser, so that a new format is tested without an edit."""
    from cja_auto_sdr.cli.parser import parse_arguments

    parser = parse_arguments(return_parser=True)
    return next(list(action.choices) for action in parser._actions if "--format" in action.option_strings)


def single_formats() -> list[str]:
    """The formats that are not a shorthand for several others."""
    from cja_auto_sdr.core.constants import FORMAT_ALIASES

    return [name for name in output_formats() if name != "all" and name not in FORMAT_ALIASES]


def is_log(name: str) -> bool:
    return name.split("/")[0] == "logs"


def written_documents(result: Any) -> list[Document]:
    """Every file of the run except the logs."""
    return [read_document(path) for name, path in result.written.items() if not is_log(name)]


def stream_document(result: Any, output_format: str) -> Document | None:
    """Standard output as the requested machine format, when the run wrote no file."""
    reader = {"json": read_json, "csv": read_csv}.get(output_format)
    if reader is None or any(not is_log(name) for name in result.written):
        return None
    return reader("standard output", result.stdout)


def crash_problems(result: Any) -> list[str]:
    """A traceback in any place where a user or a log collector can see it."""
    if result.escaped is not None:
        return [f"ended with a traceback: {result.escaped!r}"]
    places = {"standard output": result.stdout, "standard error": result.stderr}
    places.update((name, path.read_text(encoding="utf-8")) for name, path in result.written.items() if is_log(name))
    return [
        f"shows a traceback in {name}: {text[text.index(TRACEBACK) :][-300:]}"
        for name, text in places.items()
        if TRACEBACK in text
    ]


# ---------------------------------------------------------------------------
# Markers: which value of the data reaches which output
# ---------------------------------------------------------------------------

MARKER = re.compile(r"Zq\d{4}x|\b7\d{5}\b")


class Markers:
    """Replaces the values of a data structure by unique markers, and remembers where each one was.

    A text becomes ``Zq0001x`` and a number becomes ``700001``. ``places`` maps each marker
    to the paths of the values that it replaced, for example ``metric_diffs[added].name``.
    Equal texts for which *shared* is true get the same marker, so that IDs still refer to
    each other.
    """

    def __init__(self, tail: str = "", *, shared: Callable[[str], bool] = lambda _text: False) -> None:
        self.tail = tail
        self.shared = shared
        self.places: dict[str, set[str]] = {}
        self._texts: dict[Any, str] = {}

    def text(self, value: str, place: str) -> str:
        marker = self._texts.setdefault(value if self.shared(value) else (value, place), f"Zq{len(self._texts):04d}x")
        self.places.setdefault(marker, set()).add(place)
        return marker + self.tail

    def number(self, place: str) -> int:
        number = 700001 + sum(marker.isdigit() for marker in self.places)
        self.places[str(number)] = {place}
        return number

    def mark(self, node: Any, place: str = "", keep: Callable[[str, Any], bool] = lambda _place, _value: False) -> Any:
        """Return a copy of *node* with markers. *keep* names the values that must stay as they are."""
        if keep(place, node) or node is None or isinstance(node, (bool, Enum)):
            return node
        if is_dataclass(node):
            values = {item.name: getattr(node, item.name) for item in fields(node)}
            marked = {key: self.mark(value, f"{place}.{key}".lstrip("."), keep) for key, value in values.items()}
            copied = copy.copy(node)
            for key, value in marked.items():
                object.__setattr__(copied, key, value)
            return copied
        if isinstance(node, dict):
            keyed_by_data = place in self.maps
            return {
                (self.text(key, f"{place}[key]") if keyed_by_data else key): self.mark(
                    value, f"{place}[]" if keyed_by_data else f"{place}.{key}", keep
                )
                for key, value in node.items()
            }
        if isinstance(node, (list, tuple, set)):
            items = [self.mark(item, f"{place}[{getattr(item, 'change_type', _NO_KIND).value}]", keep) for item in node]
            return type(node)(items)
        if isinstance(node, str):
            return self.text(node, place) if node else node
        return self.number(place) if isinstance(node, int) else node

    maps: frozenset[str] = frozenset()
    """Paths of dictionaries whose keys are data, such as an index by component ID."""

    def missing(self, texts: dict[str, str], *, every_item: bool = True) -> dict[str, set[str]]:
        """Compare outputs that show the same data. Return output -> places that only the others show.

        Without *every_item*, a list that is shown in part counts as shown.
        """
        plain = {name: re.sub(r"\b(7\d\d),(\d{3})\b", r"\1\2", text) for name, text in texts.items()}
        shown = {name: set(MARKER.findall(text)) & set(self.places) for name, text in plain.items()}
        if not every_item:
            places = {name: set().union(*(self.places[marker] for marker in own)) for name, own in shown.items()}
            return {name: set().union(*places.values()) - own for name, own in places.items()}
        every = set().union(*shown.values())
        return {name: set().union(*(self.places[marker] for marker in every - own)) for name, own in shown.items()}


class _NoKind:
    value = ""


_NO_KIND = _NoKind()


def unexplained(missing: dict[str, set[str]], exceptions: dict[tuple[str, str], str]) -> tuple[list[str], list[tuple]]:
    """Split the result of ``Markers.missing``: gaps without an exception, and exceptions that match no gap.

    A key of *exceptions* has two regular expressions, for the output and for the place.
    Both must match in full.
    """
    unused = set(exceptions)
    gaps = []
    for output, places in missing.items():
        for place in sorted(places):
            used = {key for key in exceptions if re.fullmatch(key[0], output) and re.fullmatch(key[1], place)}
            unused -= used
            if not used:
                gaps.append(f"{output} does not show {place}")
    return gaps, sorted(unused)


def cut_problems(text: str, tail: str) -> list[str]:
    """Texts that begin with a marker, and stop before the end of *tail* without a sign of the cut.

    White space is ignored, because a console table may break a line. A text inside a JSON
    cell has JSON escapes.
    """
    text = re.sub(r"\s", "", text)
    forms = [
        re.sub(r"\s", "", form) for form in (tail, json.dumps(tail)[1:-1], json.dumps(json.dumps(tail)[1:-1])[1:-1])
    ]
    problems = []
    for match in re.finditer(r"Zq\d{4}x", text):
        rest = text[match.end() : match.end() + 3 * len(tail) + 8]
        if any(rest.startswith(form) for form in forms):
            continue
        shared = max(next((i for i, (a, b) in enumerate(zip(rest, form, strict=False)) if a != b), 0) for form in forms)
        if not rest[max(0, shared - 1) :].startswith(CUT_MARKS) and not rest[shared:].startswith(CUT_MARKS):
            problems.append(text[max(0, match.start() - 20) : match.end() + len(tail) + 10])
    return problems


# ---------------------------------------------------------------------------
# Tables on the console
# ---------------------------------------------------------------------------

_LOG_LINE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ - .*\n?", re.MULTILINE)


def printed_text(stdout: str) -> str:
    """What a command printed for a person, without color codes and log lines."""
    return _LOG_LINE.sub("", ANSI_CODE.sub("", stdout))


_CELL = re.compile(r"\S+(?: \S+)*")
_RULE = re.compile(r"[\s=\-\u2500\u2550+|]*")


def _cells(line: str) -> list[tuple[int, int]]:
    """The first and the last column of each part of the line that has at least two spaces around it."""
    return [match.span() for match in _CELL.finditer(line)]


def table_problems(text: str) -> list[str]:
    """Lines of a table in which two columns touch each other, although another line has them apart.

    The first line of a block that has two parts holds the titles. Where a line has a gap
    between two columns, the titles need a space at the end of the first column (numbers) or
    before the start of the second one (texts). The same is true the other way round.
    """
    text = re.sub(r"\(( +)", r"\1(", text)  # "(  5.0%)" is one value.
    problems = []
    for block in re.split(r"\n[ \t]*\n|^[=\u2550]+$", text, flags=re.MULTILINE):
        lines = [line for line in block.splitlines() if not _RULE.fullmatch(line)]
        first_row = next((index for index, line in enumerate(lines) if len(_cells(line)) > 1), 0)
        if first_row and lines[first_row - 1].startswith(" " * 8):
            first_row -= 1  # Titles without a gap between them. The first column has no title.
        lines = [line for index, line in enumerate(lines) if len(_cells(line)) > 1 or index == first_row]
        for title, line in zip(lines[:1] * len(lines), lines[1:], strict=False):
            for first, second in ((title, line), (line, title)):
                padded = second.ljust(len(first) + 1)
                problems += [
                    f"two columns touch at character {start} of {second!r}"
                    for (_, end), (start, _) in itertools.pairwise(_cells(first))
                    if padded[end] != " " and padded[start - 1] != " "
                ]
    return problems


def word_problems(text: str, words: Iterable[str], columns: int) -> list[str]:
    """Words like ``Qz001kkkZz`` in *text* that are not whole and have no sign of a cut.

    A table may break a long value over two lines, but only when the value begins inside the
    *columns* of the terminal. After them, the break helps nobody.
    """
    known = set(words)
    joined = re.sub(r"[ \t]*\n[ \t]*", "", text)
    problems = []
    for line in text.splitlines():
        for part in line.split():
            word = part.strip("\"'`(),:;[]|\u2502")
            if not re.search(r"Qz\d{3}|kk|kZz", word) or word in known or re.search(r"\.\w{2,5}$", word):
                continue  # A file name holds a cut name on purpose.
            if word.endswith(CUT_MARKS) and any(full.startswith(word.rstrip(".\u2026")) for full in known):
                continue
            if any(word in full and full in joined for full in known) and line.index(part) < columns:
                continue
            problems.append(f"{word!r} is not a whole value, in the line {line.strip()[:160]!r}")
    return problems

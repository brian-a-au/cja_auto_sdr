"""The docs, the examples, the tool manifests and the messages of the CLI agree with the real parser.

Every ``cja_auto_sdr`` command line that a user can copy is parsed and validated by the
real CLI, and it must not hold an option that has no effect. The option tables of
``docs/CLI_REFERENCE.md`` must have the names, the choices and the defaults of the parser.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import re
import shlex
from functools import cache
from pathlib import Path

import pytest

from tests.cli_lab import ACTIONS, PARSER, option_flag, sample, validate

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "dv_placeholder"

_HISTORY = {"CHANGELOG.md"}
"""It describes old versions, whose options may be gone."""

DOCUMENTS = sorted(
    path
    for pattern in ("*.md", ".github/*.md", "docs/**/*.md", "tools/*.md", "sample_outputs/**/*.md")
    for path in ROOT.glob(pattern)
    if path.name not in _HISTORY and not {"superpowers", ".venv"} & set(path.parts)
)
SCRIPTS = sorted([*ROOT.glob("examples/**/*.sh"), *ROOT.glob("examples/**/*.yml")])
MANIFESTS = sorted(ROOT.glob("tools/*.json"))
SOURCES = sorted((ROOT / "src").rglob("*.py"))

_PROGRAM = re.compile(r"(?:^|(?<=[\s;&|($\"'`]))(?:cja_auto_sdr|cja-auto-sdr)(?=\s)")
_SYNOPSIS = re.compile(r"\[(OPTIONS|TAB)|<TAB>|\.\.\.")
"""A line that shows the form of a command, or a key to press, is not a command."""

_NOT_A_CLI_COMMAND = re.compile(r"^\s*(#|\[?/)|(?:^|\s)(uv|pip|pipx)(\s+\w+)*\s+(install|add|sync|tool)\b|uvx? --")


# ---------------------------------------------------------------------------
# Command lines in text
# ---------------------------------------------------------------------------


def _fenced_lines(text: str) -> list[tuple[int, str]]:
    lines, inside = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if re.match(r"\s*(>\s*)?```", line):
            inside = not inside
        elif inside:
            lines.append((number, re.sub(r"^\s*>\s?", "", line)))
    return lines


def _joined(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Join the lines that end with a backslash, or with a backtick as in PowerShell."""
    result, buffer, start = [], "", 0
    for number, line in lines:
        start = start if buffer else number
        if line.rstrip().endswith(("\\", " `")):
            buffer += line.rstrip()[:-1] + " "
            continue
        result.append((start, buffer + line))
        buffer = ""
    return result


def _fill_in(tokens: list[str]) -> list[str]:
    """Give each placeholder and each shell variable a value that fits the option before it."""
    result: list[str] = []
    for token in tokens:
        action = PARSER._option_string_actions.get(result[-1]) if result else None
        if PLACEHOLDER in token and action is not None and action.nargs != 0:
            value = next((item for item in sample(action)[1:] if not item.startswith("{")), token)
            result.append(token if action.type in (None, str) and not action.choices and action.nargs else value)
        else:
            result.append(token)
    return result


def commands_in(line: str) -> list[list[str]]:
    """Return the arguments of every ``cja_auto_sdr`` command in one shell line or one text."""
    if _NOT_A_CLI_COMMAND.search(line.split("cja")[0]) or _SYNOPSIS.search(line):
        return []
    line = re.sub(r"\$\{\{.*?\}\}|<[A-Za-z][^<>|]*>|\$\{?\w+(\[@\])?(:-[^}]*)?\}?|\$\?", PLACEHOLDER, line)
    line = line.strip(" │")
    line = re.sub(r"(?<!\w)\[(-[^\]]*)\]", r"\1", line)
    commands = []
    for match in _PROGRAM.finditer(line):
        lexer = shlex.shlex(line[match.end() :], posix=True, punctuation_chars="|&;<>()")
        lexer.whitespace_split = True
        tokens: list[str] = []
        try:
            for token in lexer:
                if set(token) <= set("|&;<>()"):
                    if set(token) & set("<>") and tokens and tokens[-1] in ("1", "2"):
                        tokens.pop()
                    break
                tokens.append(token)
        except ValueError:
            # A sentence with an apostrophe. A command that a user can copy has closed quotes.
            continue
        commands.append(_fill_in(tokens))
    return commands


def _document_commands(path: Path) -> list[tuple[int, list[str]]]:
    text = path.read_text(encoding="utf-8")
    lines = _fenced_lines(text) if path.suffix == ".md" else list(enumerate(text.splitlines(), 1))
    commands, wrong = [], False
    for number, line in _joined(lines):
        if line.lstrip().startswith("#") or not line.strip():
            # A comment such as "# Wrong: ..." marks an example of what not to do.
            wrong = bool(re.match(r"\s*#\s*(wrong|incorrect|do not|don't)\b", line, re.IGNORECASE))
        elif not wrong:
            commands += [(number, argv) for argv in commands_in(line)]
    return commands


@cache
def _complaint(argv: tuple[str, ...]) -> str | None:
    """Return why the CLI does not run *argv* as it is written, or ``None``."""
    verdict = validate(argv)
    if verdict.rejected:
        lines = [line for line in verdict.stderr.splitlines() if "error" in line.lower()]
        return (lines or verdict.stderr.splitlines() or ["no message"])[-1]
    for line in verdict.stderr.splitlines():
        if "no effect" in line or "ignored" in line:
            return line
    return None


KNOWN_COMMANDS_WITH_AN_ERROR: dict[str, str] = {}
"""Command line -> why the docs show a command that the CLI rejects or warns about."""


def _check(commands: list[tuple[str, list[str]]]) -> None:
    problems = []
    for place, argv in commands:
        complaint = _complaint(tuple(argv))
        if complaint and " ".join(argv) not in KNOWN_COMMANDS_WITH_AN_ERROR:
            problems.append(f"{place}: cja_auto_sdr {' '.join(argv)}\n    {complaint.strip()}")
    assert not problems, (
        f"{len(problems)} command(s) do not work as written. A user who copies one gets this error or warning. "
        "Correct the text, or the parser when the text is right.\n" + "\n".join(problems)
    )


def test_the_documents_are_found():
    """A moved folder must not turn the checks of this module into checks of nothing."""
    assert len(DOCUMENTS) > 30
    assert len(SCRIPTS) > 5
    assert sum(len(_document_commands(path)) for path in DOCUMENTS) > 1000


@pytest.mark.parametrize("path", [*DOCUMENTS, *SCRIPTS], ids=lambda path: str(path.relative_to(ROOT)))
def test_every_command_in_the_docs_and_examples_works(path):
    """G041, C278: nobody runs the examples by hand after a change of the parser."""
    _check([(f"{path.relative_to(ROOT)}:{number}", argv) for number, argv in _document_commands(path)])


def _texts_of(path: Path) -> list[tuple[int, str]]:
    """Every string in a Python file except docstrings. A formatted value becomes a placeholder."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skipped.add(id(first.value))
        if isinstance(node, ast.JoinedStr):
            skipped.update(id(part) for part in node.values)
    texts = []
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            texts.append((node.lineno, node.value))
        elif isinstance(node, ast.JoinedStr):
            # A formatted value stands for one word, but {flags} stands for any number of options.
            parts = [
                part.value if isinstance(part, ast.Constant) else "" if "flag" in ast.unparse(part) else PLACEHOLDER
                for part in node.values
            ]
            texts.append((node.lineno, "".join(str(part) for part in parts)))
    return texts


def _message_commands(text: str) -> list[list[str]]:
    """Commands in a message. One in quotes ends at the quote, one on its own line at the end of the line."""
    commands = []
    for line in text.splitlines():
        for match in re.finditer(r"""(['`])((?:uv run )?cja[_-]auto[_-]sdr\s[^'`]*)\1""", line):
            commands += commands_in(match[2])
        plain = re.search(r"^\s*(?:•\s*)?(?:[A-Z][\w ,()-]*:\s*)?((?:uv run )?cja[_-]auto[_-]sdr\s.*)$", line)
        if plain:
            commands += commands_in(re.sub(r"\s{2,}\S.*$", "", plain[1]) if "#" not in line else plain[1])
    return commands


def test_every_command_in_a_message_works():
    """C105, C412, G062: a hint that the CLI prints must name options that exist and that have an effect."""
    commands = [
        (f"{path.relative_to(ROOT)}:{number}", argv)
        for path in SOURCES
        for number, text in _texts_of(path)
        for argv in _message_commands(text)
    ]
    assert len(commands) > 40, "The commands in the strings of src are not found any more."
    _check(commands)


# ---------------------------------------------------------------------------
# Option names
# ---------------------------------------------------------------------------

_FLAG = re.compile(r"(?<![\w/.-])--[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?![\w-])")

_ABBREVIATIONS_IN_TEXT = {"--fo": "docs/SHELL_COMPLETION.md shows what completion does with it"}

_OPTIONS_OF_OTHER_TOOLS = {"--auto": "gh pr merge", "--extra-input": "sdr-grader, see docs/OUTPUT_FORMATS.md"}


@cache
def _options_of_this_repository() -> frozenset[str]:
    """Options of the scripts, the tools and the workflows of this repository, taken from their files."""
    files = [*ROOT.glob("scripts/*.py"), *ROOT.glob(".github/workflows/*.yml"), ROOT / "pyproject.toml"]
    return frozenset(flag for path in files for flag in _FLAG.findall(path.read_text(encoding="utf-8")))


def _unknown_flags(text: str) -> set[str]:
    """Return the options in *text* that the CLI does not have. Options of another program on the line are left out."""
    unknown = set()
    for line in text.splitlines():
        for match in _FLAG.finditer(line):
            command = re.findall(
                r"(?:^|[\s(`'\"])(pip|git|uv|uvx|gh|register-python-argcomplete|cja[_-]auto[_-]sdr)\s",
                line[: match.start()],
            )
            of_another = command and not command[-1].startswith("cja")
            css = line[match.end() :].startswith(":") or line[: match.start()].endswith("var(")
            if match[0] not in PARSER._option_string_actions and not of_another and not css:
                unknown.add(match[0])
    return unknown


def test_every_option_in_a_string_of_src_exists():
    """C412: a message must not name an option that the parser does not have."""
    problems = [
        f"{path.relative_to(ROOT)}:{number}: {flag} in {text.strip()[:90]!r}"
        for path in SOURCES
        for number, text in _texts_of(path)
        # A string without a space is one argument of a subprocess call.
        if " " in text.strip()
        for flag in sorted(_unknown_flags(text))
    ]
    assert not problems, "These strings name options that the CLI does not have:\n" + "\n".join(problems)


@pytest.mark.parametrize("path", MANIFESTS, ids=lambda path: path.name)
def test_every_option_in_a_tool_manifest_exists(path):
    text = path.read_text(encoding="utf-8")
    json.loads(text)
    assert not _unknown_flags(text), f"{path.name} names options that the CLI does not have: {_unknown_flags(text)}"


@pytest.mark.parametrize("path", DOCUMENTS, ids=lambda path: str(path.relative_to(ROOT)))
def test_every_option_in_the_prose_of_a_user_guide_exists(path):
    """An option in the text or in a table, outside a code block, must exist too."""
    prose = re.sub(r"(?ms)^\s*(>\s*)?```.*?^\s*(>\s*)?```", "", path.read_text(encoding="utf-8"))
    problems = []
    for number, line in enumerate(prose.splitlines(), 1):
        for span in re.findall(r"`([^`]+)`", line):
            other = re.match(r"(?:\$ )?([a-z][\w.-]*)\s", span)
            if other and other[1] not in ("cja_auto_sdr", "cja-auto-sdr"):
                continue
            others = {*_options_of_this_repository(), *_ABBREVIATIONS_IN_TEXT, *_OPTIONS_OF_OTHER_TOOLS}
            problems += [f"line {number}: {flag} in {span!r}" for flag in sorted(_unknown_flags(span) - others)]
    assert not problems, f"{path.relative_to(ROOT)} names options that the CLI does not have:\n" + "\n".join(problems)


# ---------------------------------------------------------------------------
# docs/CLI_REFERENCE.md
# ---------------------------------------------------------------------------

REFERENCE = ROOT / "docs" / "CLI_REFERENCE.md"


def _reference_rows() -> list[tuple[int, str, str | None]]:
    """Return (line, first cell, default cell) for every row of an option table."""
    rows, header = [], []
    for number, line in enumerate(REFERENCE.read_text(encoding="utf-8").splitlines(), 1):
        if not line.startswith("|"):
            header = []
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
        if not header:
            header = cells
        elif cells[0].startswith("`-"):
            default = cells[header.index("Default")] if "Default" in header else None
            rows.append((number, cells[0], default))
    return rows


def test_every_option_is_in_the_reference():
    """G045, C430: a new option without a row in the reference is an option that nobody finds."""
    documented = {flag for _, cell, _ in _reference_rows() for flag in re.findall(r"(?<![\w-])--?[a-zA-Z][\w-]*", cell)}
    missing = sorted(
        option_flag(action)
        for action in ACTIONS.values()
        if action.option_strings and not set(action.option_strings) <= documented
    )
    assert not missing, f"No row of a table in docs/CLI_REFERENCE.md has every name of {missing}."


def _documented_default(cell: str) -> str:
    return re.sub(r"[`$]", "", cell).split(" (")[0].strip()


def test_the_defaults_and_choices_in_the_reference_are_right():
    """G044, C279: a default or a list of choices that was copied by hand goes out of date."""
    problems = []
    for number, cell, default in _reference_rows():
        flags = re.findall(r"(?<![\w-])--[a-z][\w-]*", cell)
        action = PARSER._option_string_actions.get(flags[0]) if flags else None
        if action is None:
            problems.append(f"line {number}: {cell} is not an option of the CLI")
            continue
        choices = re.search(r"\{([^}]+)\}", cell)
        if choices and action.choices and set(re.split(r"[,|]", choices[1])) != set(map(str, action.choices)):
            problems.append(f"line {number}: {cell}: the parser has the choices {sorted(action.choices)}")
        if default is None or action.dest in _REFERENCE_DEFAULTS_IN_WORDS:
            continue
        expected = action.default
        text = _documented_default(default)
        if expected is None or expected is False or expected == argparse.SUPPRESS:
            wrong = text not in ("-", "False", "None", "")
        else:
            wrong = text != str(expected) and not _same_number(text, expected)
        if wrong:
            problems.append(f"line {number}: {cell}: the text says {default!r}, the parser has {expected!r}")
    assert not problems, "docs/CLI_REFERENCE.md differs from the parser:\n" + "\n".join(problems)


def _same_number(text: str, value: object) -> bool:
    with contextlib.suppress(ValueError):
        return isinstance(value, (int, float)) and float(text.split()[0]) == float(value)
    return False


_REFERENCE_DEFAULTS_IN_WORDS = {
    "diff_labels": "None, and the comparison then chooses the labels",
    "format": "None, and every command then chooses its own format",
    "notion_database_title": "None, and the title is then CJA SDR Registry",
    "output_dir": "the current directory, or OUTPUT_DIR",
    "profile": "the variable CJA_PROFILE",
    "show_only": "None, which shows all types",
}
"""Options whose default the reference explains in words -> what the parser has."""


def test_the_choices_of_every_option_are_in_the_reference():
    """A choice that the text of the row does not name is one that nobody finds."""
    lines = REFERENCE.read_text(encoding="utf-8")
    problems = []
    for action in ACTIONS.values():
        if not action.choices:
            continue
        missing = [
            str(choice) for choice in action.choices if not re.search(rf"(?<!\w){re.escape(str(choice))}(?!\w)", lines)
        ]
        if missing:
            problems.append(f"{option_flag(action)}: {missing}")
    assert not problems, "docs/CLI_REFERENCE.md does not name these choices:\n" + "\n".join(problems)


def test_every_exit_code_is_in_the_help():
    """C306: the list at the end of --help was written by hand and missed exit code 3."""
    from cja_auto_sdr.core.exit_codes import print_exit_codes

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        print_exit_codes(banner_width=80)
    codes = set(re.findall(r"^\s*(\d+)\s", out.getvalue(), re.MULTILINE))
    assert codes, "print_exit_codes() prints no table any more"
    listed = set(re.findall(r"^\s*(\d+) - ", PARSER.epilog or "", re.MULTILINE))
    assert codes <= listed, f"The end of --help does not explain the exit codes {sorted(codes - listed)}."


# ---------------------------------------------------------------------------
# Environment variables
# ---------------------------------------------------------------------------

_VARIABLE = r"[A-Z][A-Z0-9_]{2,}"
_SETS_VARIABLE = re.compile(
    rf"(?:^|\s)(?:export |set |\$env:)?(?P<shell>{_VARIABLE})=|^\s+(?P<yaml>{_VARIABLE}):\s|^\| `(?P<table>{_VARIABLE})` \|"
)
_VARIABLES_OF_OTHERS = {
    "GH_TOKEN": "the gh command",
    "PYTHONHASHSEED": "Python",
    "PYTHONPATH": "Python",
    "UV_CACHE_DIR": "uv",
    "VAR": "a placeholder in the table of shell syntax",
}
_INTERNAL_VARIABLES = {
    "CJA_AUTO_SDR_WATCH_TEST_MODE": "a switch for the tests",
    "PAGER": "a standard variable of the terminal",
    "TERM": "a standard variable of the terminal",
}
"""Variables that the code reads and that the docs do not explain -> why."""


@cache
def _names_in_the_source() -> frozenset[str]:
    """Return every upper-case name inside a string of the source: variables, credential fields and codes."""
    return frozenset(name for path in SOURCES for _, text in _texts_of(path) for name in re.findall(_VARIABLE, text))


@pytest.mark.parametrize("path", DOCUMENTS, ids=lambda path: str(path.relative_to(ROOT)))
def test_every_variable_that_a_document_sets_is_read(path):
    """G042: the docs told the user to set names that the code had not read since a rename."""
    text = path.read_text(encoding="utf-8")
    rows = [(number, line) for number, line in enumerate(text.splitlines(), 1) if line.startswith("|")]
    problems = []
    for number, line in [*_fenced_lines(text), *rows]:
        for match in _SETS_VARIABLE.finditer(line):
            name = match["shell"] or match["yaml"] or match["table"]
            used_here = re.search(rf"\$\{{?{name}\b|env\.{name}\b|%{name}%|\$env:{name}\b(?!=)", text)
            if name not in _names_in_the_source() and name not in _VARIABLES_OF_OTHERS and not used_here:
                problems.append(f"line {number}: {name}")
    assert not problems, f"{path.name} sets variables that neither the CLI nor the example reads: {problems}"


def test_every_variable_that_the_code_reads_is_in_the_docs():
    read = {
        match[1]
        for path in SOURCES
        for match in re.finditer(
            rf"(?:os\.environ(?:\.get|\.pop)?|os\.getenv|_safe_env_number)[(\[]\"({_VARIABLE})\"",
            path.read_text(encoding="utf-8"),
        )
    }
    assert {"LOG_LEVEL", "MAX_RETRIES"} <= read, "The pattern of this test no longer finds the variables."
    docs = "\n".join(path.read_text(encoding="utf-8") for path in DOCUMENTS)
    missing = sorted(name for name in read - set(_INTERNAL_VARIABLES) if not re.search(rf"\b{name}\b", docs))
    assert not missing, f"Explain these variables in docs/CONFIGURATION.md: {missing}"
    assert set(_INTERNAL_VARIABLES) <= read, f"Not read any more: {sorted(set(_INTERNAL_VARIABLES) - read)}"

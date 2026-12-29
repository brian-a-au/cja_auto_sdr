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
import sys
import tomllib
from fnmatch import fnmatch
from functools import cache
from pathlib import Path

import pytest

from cja_auto_sdr.cli.option_scope import active_command
from tests.cli_lab import ACTIONS, MODES, PARSER, command_of, option_flag, sample, validate
from tests.contract_harness import DV_ID, Workspace, run_cli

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

_PROGRAM = re.compile(r"(?:^|(?<=[\s;&|($\"'`]))(?:cja_auto_sdr|cja-auto-sdr)(?=\s|$)")
_COMMAND_STARTS = re.compile(r"(?:^|&&|;|\brun)\s*$")
"""Without arguments the name can also be a folder, as in "cd cja_auto_sdr", so its place decides."""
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
        if tokens or _COMMAND_STARTS.search(line[: match.start()]):
            commands.append(_fill_in(tokens))
    return commands


def _document_commands(path: Path) -> list[tuple[int, list[str]]]:
    text = path.read_text(encoding="utf-8")
    lines = _fenced_lines(text) if path.suffix == ".md" else list(enumerate(text.splitlines(), 1))
    commands, wrong = [], False
    for number, line in _joined(lines):
        if line.lstrip().startswith("#") or not line.strip():
            # A comment such as "# Wrong: ..." marks an example of what not to do.
            wrong = bool(re.match(r"\s*#\s*(wrong|incorrect|do not|don't|old way)\b", line, re.IGNORECASE))
        elif not wrong:
            commands += [(number, argv) for argv in commands_in(line)]
    return commands


@cache
def _commands_for_a_data_view() -> frozenset[str]:
    """Return the commands that every call must give a data view. The code checks this after the validation."""
    return frozenset(command_of(mode) for mode in MODES if PARSER.parse_args(list(mode.argv)).data_views)


@cache
def _complaint(argv: tuple[str, ...]) -> str | None:
    """Return why the CLI does not run *argv* as it is written, or ``None``."""
    verdict = validate(argv)
    if verdict.rejected:
        lines = [line for line in verdict.stderr.splitlines() if "error" in line.lower()]
        return (lines or verdict.stderr.splitlines() or ["no message"])[-1]
    # An informational option such as --help ends the run before the mode is known.
    if verdict.run_mode is not None:
        args = PARSER.parse_args(list(argv))
        if (
            not args.data_views
            and not args.interactive
            and active_command(args, verdict.run_mode) in _commands_for_a_data_view()
        ):
            return "a data view is missing"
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


# ---------------------------------------------------------------------------
# Facts that the docs copy from the code
# ---------------------------------------------------------------------------


@cache
def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


@cache
def _strings_of(path: Path) -> list[tuple[int, str]]:
    """Return the text of a document, or the strings of a module without its docstrings, with line numbers."""
    if path.suffix != ".py":
        return list(enumerate(path.read_text(encoding="utf-8").splitlines(), 1))
    tree = _tree(path)
    alone = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in alone
    ]


_OLDEST_PYTHON = re.compile(
    r"(?:Python|python|minimum:?|requires?)[ >=*`]*3\.(\d+)(?:\.x)?[`*]*(?:\+| or (?:higher|later|newer|above))"
    r"|(?:minimum|at least)[^.\n]{0,20} 3\.(\d+)"
)


def test_every_text_about_the_oldest_python_agrees_with_pyproject():
    """C201: the floor moved to 3.11, and --validate-config and --help still asked for 3.14."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    oldest = int(re.fullmatch(r">=3\.(\d+)", project["requires-python"])[1])
    found, problems = 0, []
    for path in [*DOCUMENTS, *SOURCES]:
        for number, text in _strings_of(path):
            for match in _OLDEST_PYTHON.finditer(text):
                found += 1
                if int(match[1] or match[2]) != oldest:
                    problems.append(f"{path.relative_to(ROOT)}:{number}: {match[0]}")
    for path in SOURCES:
        for node in ast.walk(_tree(path)):
            if re.fullmatch(r"\(3, \d+(, \d+)?\)", ast.unparse(node)) and isinstance(node, ast.Tuple):
                if (path.name, ast.unparse(node)) != ("constants.py", f"(3, {oldest})"):
                    problems.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node)}")
    assert found > 5, "The pattern finds no text about the oldest Python version any more."
    assert not problems, (
        f"requires-python in pyproject.toml is >=3.{oldest}. Correct the texts, and compare sys.version_info only with "
        "MIN_PYTHON_VERSION from core/constants.py:\n" + "\n".join(problems)
    )


def test_every_command_name_in_a_message_exists():
    """G062: messages named ``python cja_sdr_generator.py`` after the command had another name."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    problems = []
    for path in [*SOURCES, *DOCUMENTS]:
        for number, text in _strings_of(path):
            scripts = re.findall(r"\bpython3? ((?:scripts/|src/)?\w+\.py)\b", text) if path.suffix == ".py" else []
            problems += [
                f"{path.relative_to(ROOT)}:{number}: {name}" for name in scripts if not (ROOT / name).is_file()
            ]
            problems += [
                f"{path.relative_to(ROOT)}:{number}: {name}"
                for name in re.findall(r"(?:^|[\s`'\"(])(cja[\w-]*(?:\.py)?) --[a-z]", text)
                if name not in project["scripts"]
            ]
    assert not problems, f"The commands are {sorted(project['scripts'])}:\n" + "\n".join(problems)


@pytest.fixture(scope="module")
def written_names(tmp_path_factory) -> list[str]:
    """The files that the reports of one data view have, for every format."""
    result = run_cli((DV_ID, "--format", "all"), Workspace.create(tmp_path_factory.mktemp("names")))
    assert result.exit_code == 0, result.describe()
    return sorted({name.split("/")[0] for name in result.written if "SDR" in name and not name.startswith("logs")})


def test_the_file_names_in_the_docs_are_the_real_ones(written_names):
    """C331: the docs named ``SDR_<name>_<date>.xlsx``, which the tool never wrote."""
    extensions = "|".join(sorted({re.split(r"_SDR", name)[1].lstrip("._") for name in written_names}))
    token = re.compile(rf"[\w<>{{}}\[\]*-]*SDR[\w<>{{}}\[\]*]*?(?:\.(?:{extensions})\b|_csv/)")
    # The parts between the fixed words are the name and the ID of the data view.
    real = [re.escape(name).replace(re.escape("Contract One_dv_contract_one"), r"\S+") for name in written_names]
    found, problems = 0, []
    for path in [*DOCUMENTS, *SCRIPTS, *MANIFESTS]:
        for number, text in _strings_of(path):
            for name in [word.rstrip("/") for word in token.findall(text)]:
                found += 1
                if "*" in name:
                    right = any(fnmatch(one, name) for one in written_names)
                else:
                    right = any(re.fullmatch(one, name) for one in real)
                if not right:
                    problems.append(f"{path.relative_to(ROOT)}:{number}: {name}")
    assert found > 10, "The pattern finds no file names in the docs any more."
    assert not problems, f"The tool writes {written_names}. Correct:\n" + "\n".join(problems)


@cache
def _tables_of_the_code() -> dict[str, dict[str, str]]:
    """Return every constant of ``src`` that is a dict from text to text."""
    found = {}
    for path in SOURCES:
        for node in ast.walk(_tree(path)):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Dict):
                with contextlib.suppress(ValueError, TypeError):
                    table = ast.literal_eval(node.value)
                    if len(table) > 4 and all(isinstance(item, str) for pair in table.items() for item in pair):
                        target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                        found[f"{path.relative_to(ROOT)}:{ast.unparse(target)}"] = table
    return found


def _tables_in(path: Path) -> list[tuple[int, dict[str, str]]]:
    """Return the first two columns of every table of a document."""
    tables: list[tuple[int, dict[str, str]]] = []
    before = 0
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        cells = [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]
        if not line.strip().startswith("|") or len(cells) < 2:
            continue
        if number != before + 1:
            tables.append((number, {}))
        before = number
        tables[-1][1][cells[0]] = cells[1]
    return tables


def test_the_tables_in_the_docs_have_the_names_of_the_code():
    """G044: the table of display names had seven names that the code did not use.

    A table is a copy of the constant that shares most rows with it, when it has the keys and many of the values.
    """
    problems, copies = [], 0
    for path in DOCUMENTS:
        for number, table in _tables_in(path):
            rows = table.items()
            name, code = max(_tables_of_the_code().items(), key=lambda item: len(rows & item[1].items()))
            shared = table.keys() & code.keys()
            right = {key for key, _ in rows & code.items()}
            if len(shared) < max(5, 0.6 * len(table)) or len(right) < 0.4 * len(shared):
                continue
            copies += 1
            problems += [
                f"{path.relative_to(ROOT)}:{number}: {key} is {code[key]!r} in the code and not {table[key]!r} ({name})"
                for key in sorted(shared - right)
            ]
    assert copies, "No table of the docs is a copy of a constant any more."
    assert not problems, "\n".join(problems)


def test_the_texts_about_exit_codes_name_every_cause():
    """C125: the texts explained code 2 only as a found difference, but a wrong option also exits 2."""
    from cja_auto_sdr.core.exit_codes import explain_exit_code, print_exit_codes

    causes = {"a wrong option": (validate(("--not-an-option",)).exit_code, r"(?i)usage|(unknown|wrong|invalid) option")}
    problems = []
    for cause, (code, words) in causes.items():
        texts = {}
        for name, show in {
            "--exit-codes": lambda: print_exit_codes(banner_width=80),
            f"--explain-exit-code {code}": lambda code=code: explain_exit_code(code, file=sys.stdout),
        }.items():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                show()
            texts[name] = out.getvalue()
        texts["--help"] = PARSER.epilog or ""
        for name, text in texts.items():
            row = (
                text
                if "explain" in name
                else "\n".join(re.findall(rf"^\s*{code}\s.*(?:\n\s{{6,}}.*)*", text, re.MULTILINE))
            )
            if not re.search(words, row):
                problems.append(f"{name} does not say that {cause} exits {code}: {row!r}")
    assert not problems, "\n".join(problems)

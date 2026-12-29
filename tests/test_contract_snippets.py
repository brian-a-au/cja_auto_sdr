"""Snippets in the docs that repeat a file of this repository say the same as the file.

A copy of ``pyproject.toml`` or of a workflow in the docs is right on the day it is written. Nobody changes it
together with the file. A snippet may leave keys out, but every key that it shows must have the value of the file.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
PARSERS = {"toml": tomllib.loads, "yaml": yaml.safe_load, "yml": yaml.safe_load, "json": json.loads}


def _tracked(*patterns: str) -> list[str]:
    command = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *patterns]
    listed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [name for name in listed.splitlines() if (ROOT / name).exists()]


DOCS = [name for name in _tracked("*.md") if name != "CHANGELOG.md"]
"""The changelog describes the past, so its commands and versions are allowed to be old."""


def _parse(text: str, language: str) -> Any:
    """The data of a snippet or a file, or None for a fragment that is no complete document."""
    if language == "json":
        text = re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)
    try:
        return PARSERS[language](text)
    except (ValueError, yaml.YAMLError):
        return None


FILES = {
    name: data
    for name in _tracked("*.toml", "*.yml", "*.yaml", "*.json")
    if not name.startswith(("tests/", "sample_outputs/"))
    and isinstance(data := _parse((ROOT / name).read_text(encoding="utf-8"), name.rpartition(".")[2]), dict)
}


def repeated_file(snippet: Any, language: str, context: str) -> str | None:
    """The file that a snippet repeats: its path is in the text just above, or it has the same identity."""
    if not isinstance(snippet, dict):
        return None
    for name in FILES:
        if re.search(rf"(?<![\w/-]){re.escape(name)}(?![\w/-])", context) and FILES[name].keys() & snippet.keys():
            return name
    if language == "toml" and PROJECT.keys() & snippet.keys():
        return "pyproject.toml"
    for name, data in FILES.items():
        same_kind = name.endswith(".json") if language == "json" else name.endswith((".yml", ".yaml"))
        if same_kind and isinstance(snippet.get("name"), str) and data.get("name") == snippet["name"]:
            return name
    return None


def disagreements(shown: Any, real: Any, place: str = "") -> Iterator[str]:
    """Each key of *shown* that has another value in *real*. Keys that are left out are fine."""
    if isinstance(shown, dict) and isinstance(real, dict):
        for key, value in shown.items():
            if key in real:
                yield from disagreements(value, real[key], f"{place}.{key}".lstrip("."))
            else:
                yield f"{place}.{key}".lstrip(".") + " is not in the file"
    elif shown != real:
        yield f"{place} is {shown!r} in the docs and {real!r} in the file"


def _snippets(text: str) -> Iterator[tuple[int, str, str, str]]:
    """Line, language, content and the text just above of every fenced block."""
    for block in re.finditer(r"^( *)```(toml|ya?ml|json)\b[^\n]*\n(.*?)^ *```", text, re.MULTILINE | re.DOTALL):
        above = "\n".join(text[: block.start()].splitlines()[-3:])
        first_line = block[3].partition("\n")[0]
        content = re.sub(rf"^{block[1]}", "", block[3], flags=re.MULTILINE)
        yield text[: block.start()].count("\n") + 1, block[2], content, f"{above}\n{first_line}"


def snippet_problems(text: str) -> tuple[list[str], int]:
    """The disagreements of all snippets of one document, and the number of snippets that repeat a file."""
    problems, repeated = [], 0
    for line, language, content, context in _snippets(text):
        snippet = _parse(content, language)
        name = repeated_file(snippet, language, context)
        if name is not None:
            repeated += 1
            problems += [f"line {line}, {name}: {problem}" for problem in disagreements(snippet, FILES[name])]
    return problems, repeated


def test_a_snippet_agrees_with_the_file_that_it_repeats():
    problems, snippets = [], 0
    for name in DOCS:
        text = (ROOT / name).read_text(encoding="utf-8")
        problems += [f"{name}, {problem}" for problem in snippet_problems(text)[0]]
        snippets += sum(1 for _ in _snippets(text))
    # It is fine when no snippet repeats a file. The next test shows that a copy would be found.
    assert snippets, "No snippet was read, so this test checks nothing."
    assert not problems, "Copy the values from the file, or leave the key out:\n" + "\n".join(problems)


@pytest.mark.parametrize("name", sorted(FILES))
def test_the_comparison_sees_one_wrong_value_in_every_file(name):
    """The check works for each TOML, YAML and JSON file here, also for those that no document shows today."""
    language = name.rpartition(".")[2]
    key, value = next((key, value) for key, value in FILES[name].items() if isinstance(key, str))
    if language == "toml":
        document = f'From `{name}`:\n\n```toml\n[project]\nname = "another"\n```\n'
    else:
        document = f"From `{name}`:\n\n```{language}\n{json.dumps({key: ['wrong', value]}, default=str)}\n```\n"
    problems, repeated = snippet_problems(document)
    assert repeated == 1
    assert len(problems) == 1, problems


# ---------------------------------------------------------------------------
# The same facts in commands and in prose
# ---------------------------------------------------------------------------


def test_the_docs_use_extras_and_groups_that_exist():
    """``uv sync --extra dev`` fails when ``dev`` is a dependency group and not an extra."""
    extras, groups = set(PROJECT["project"]["optional-dependencies"]), set(PROJECT["dependency-groups"])
    wrong = []
    for name in DOCS:
        text = (ROOT / name).read_text(encoding="utf-8")
        used = set(re.findall(r"--extra[ =]([\w-]+)", text))
        for listed in re.findall(r"\bcja[-_]auto[-_]sdr\[([\w, -]+)\]", text):
            used |= {part.strip() for part in listed.split(",")}
        wrong += [f"{name}: there is no extra {extra}" for extra in used - extras]
        used = set(re.findall(r"--(?:only-|no-)?group[ =]([\w-]+)", text))
        wrong += [f"{name}: there is no dependency group {group}" for group in used - groups]
    assert not wrong, "\n".join(wrong)


def test_the_docs_name_the_lowest_python_version():
    """ "Python 3.x+" and "Python 3.x or later" in the docs are the ``requires-python`` of pyproject.toml."""
    floor = re.search(r"3\.\d+", PROJECT["project"]["requires-python"])[0]
    wrong = []
    for name in DOCS:
        for number, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
            for version in re.findall(r"\bPython\W{0,4}(3\.\d+)(?:\+| or (?:later|higher|newer|above))", line):
                if version != floor:
                    wrong.append(f"{name}:{number}: Python {version}, pyproject.toml says {floor}")
    assert not wrong, "\n".join(wrong)

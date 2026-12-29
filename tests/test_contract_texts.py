"""Text that people read about the code: docstrings, messages, the changelog and the examples in the docs.

A sentence can be wrong in ways that no test finds. The names in it can be checked, and most wrong sentences
of the past held a name that did not exist or that belonged to something else.
"""

from __future__ import annotations

import ast
import itertools
import re
import subprocess
from collections.abc import Iterator
from functools import cache
from pathlib import Path

from cja_auto_sdr.cli.parser import parse_arguments

ROOT = Path(__file__).resolve().parents[1]
SOURCES = sorted((ROOT / "src").rglob("*.py"))


@cache
def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


@cache
def _tracked(pattern: str) -> tuple[str, ...]:
    command = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", pattern]
    listed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return tuple(name for name in listed.splitlines() if (ROOT / name).exists())


def _docstrings(path: Path) -> list[tuple[str, ast.AST, str]]:
    found = []
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            text = ast.get_docstring(node)
            if text:
                found.append((f"{path.relative_to(ROOT)}:{getattr(node, 'lineno', 1)}", node, text))
    return found


# ---------------------------------------------------------------------------
# Docstrings
# ---------------------------------------------------------------------------


def test_the_args_of_a_docstring_are_the_parameters():
    """A renamed or removed parameter stays in the docstring, where it looks like a promise."""
    wrong = []
    for place, node, text in itertools.chain.from_iterable(map(_docstrings, SOURCES)):
        section = re.search(r"^Args:\n((?:[ \t]+.*\n?|\n)+)", text, re.MULTILINE)
        if not section or isinstance(node, ast.Module):
            continue
        functions = (
            [node]
            if not isinstance(node, ast.ClassDef)
            else [item for item in node.body if isinstance(item, ast.FunctionDef) and item.name == "__init__"]
        )
        if not functions:
            continue
        spec = functions[0].args
        real = {arg.arg for arg in (*spec.posonlyargs, *spec.args, *spec.kwonlyargs, spec.vararg, spec.kwarg) if arg}
        indent = re.match(r"[ \t]+", section[1])[0]
        named = re.findall(rf"^{indent}\*{{0,2}}(\w+)(?: \([^)]*\))?:", section[1], re.MULTILINE)
        wrong += [
            f"{place}: Args names {name}, the parameters are {sorted(real)}" for name in named if name not in real
        ]
    assert not wrong, "Correct the names in these docstrings:\n" + "\n".join(wrong)


def _members() -> dict[str, set[str]]:
    """Class name -> the names of its methods, fields and attributes, with those of its bases."""
    found: dict[str, set[str]] = {}
    bases: dict[str, set[str]] = {}
    for path in SOURCES:
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.ClassDef):
                names = found.setdefault(node.name, set())
                bases.setdefault(node.name, set()).update(
                    base.id if isinstance(base, ast.Name) else getattr(base, "attr", "") for base in node.bases
                )
                for item in ast.walk(node):
                    if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                        names.add(item.name)
                    elif isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
                        names.add(item.id)
                    elif isinstance(item, ast.Attribute) and isinstance(item.ctx, ast.Store):
                        names.add(item.attr)
    for name in found:
        todo = list(bases[name])
        while todo:
            base = todo.pop()
            if base in found:
                found[name] |= found[base]
                todo += bases[base]
            elif base:
                found[name].add("*")  # A base from another package: its members are not known here.
    return found


@cache
def _used_names(path: Path) -> frozenset[str]:
    """Every name in the code of a file, without its texts and comments."""
    nodes = list(ast.walk(_tree(path)))
    names = {node.id for node in nodes if isinstance(node, ast.Name)}
    names |= {node.attr for node in nodes if isinstance(node, ast.Attribute)}
    return frozenset(names | {node.name.rpartition(".")[2] for node in nodes if isinstance(node, ast.alias)})


def test_the_names_in_docstrings_and_comments_exist():
    """``Class.method`` and ``module.py`` in a docstring or a comment must exist."""
    members = _members()
    files = {Path(name).name for name in _tracked("*.py")}
    wrong = []
    for path in SOURCES:
        text = path.read_text(encoding="utf-8")
        prose = [(place, words) for place, _node, words in _docstrings(path)]
        prose += [
            (f"{path.relative_to(ROOT)}:{number}", line)
            for number, line in enumerate(text.splitlines(), 1)
            if line.lstrip().startswith("#")
        ]
        for place, words in prose:
            for owner, member in re.findall(r"(?<![\w.])_?([A-Z]\w*[a-z]\w*)\.([a-z_]\w+)", words):
                known = members.get(owner)
                if member == "py":
                    continue
                if known is None and owner in _used_names(path):
                    continue  # Imported from another package, e.g. Path.exists.
                if known is None or not known & {member, "*"}:
                    wrong.append(f"{place}: there is no {owner}.{member}")
            for name in re.findall(r"(?<![\w/.<*-])((?:\w+/)*\w+\.py)\b", words):
                if Path(name).name not in files or not any(entry.endswith(name) for entry in _tracked("*.py")):
                    wrong.append(f"{place}: there is no file {name}")
    assert not wrong, "Correct these texts:\n" + "\n".join(sorted(set(wrong)))


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

FILLER = frozenset(
    """a an and are at be by can combine consider enabled feature for from in is it least more not of on only opt or
    required run running sdr than that the this to try unless use used when with your""".split()
)


def _words(text: str) -> set[str]:
    """The words that carry the meaning, cut to four letters so that retry and retries are the same."""
    return {word[:4] for word in re.findall(r"[a-z]{3,}", text.lower()) if word not in FILLER}


def test_a_message_that_names_an_option_says_what_the_option_does():
    """A hint such as "Increase the timeout with --retry-max-delay" sends the user to the wrong option.

    The words of the hint must share one with the name of the option or with its help text.
    """
    actions = {}
    for group in parse_arguments(return_parser=True)._action_groups:
        for action in group._group_actions:
            for option in action.option_strings:
                actions[option] = f"{option} {action.help or ''}"
    wrong = []
    for path in SOURCES:
        for node in ast.walk(_tree(path)):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            for sentence in re.split(r"(?<=[.!?;])\s|\n", node.value):
                for claim, option in re.findall(r"([^.;:(]*?)\s(?:with|using|via)\s`{0,2}(--[a-z][\w-]+)", sentence):
                    is_hint = claim.strip()[:1].isupper() and "--" not in claim and len(_words(claim)) > 1
                    if is_hint and option in actions and not _words(claim) & _words(actions[option]):
                        wrong.append(f"{path.relative_to(ROOT)}:{node.lineno}: {claim.strip()!r} with {option}")
    assert not wrong, "These options do something else (see --help):\n" + "\n".join(wrong)


def test_the_help_does_not_promise_what_the_worker_count_ignores():
    """Two past sentences. The number of components is unknown when the workers are chosen, and several data views
    always run in parallel."""
    parser = parse_arguments(return_parser=True)
    workers = next(action.help for action in parser._actions if "--workers" in action.option_strings)
    assert not re.search(r"component|memory|large data view", workers)
    assert not re.search(r"sequential|one after another", parser.format_help())


# ---------------------------------------------------------------------------
# Changelog and docs
# ---------------------------------------------------------------------------


def test_the_new_changelog_entries_name_files_that_exist():
    """The two newest sections. Older ones may name files that are gone since."""
    sections = re.split(r"^(?=## \[)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), flags=re.MULTILINE)[1:3]
    names = {name for section in sections for name in re.findall(r"`([\w./-]+\.(?:py|sh|md|yml|toml))`", section)}
    listed = _tracked("*")
    missing = sorted(name for name in names if not any(f"/{entry}".endswith(f"/{name}") for entry in listed))
    assert not missing, f"CHANGELOG.md names files that do not exist: {missing}. Write it from the diff."


def _examples() -> Iterator[tuple[str, str]]:
    for name in _tracked("*.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for block in re.finditer(r"^( *)```ya?ml\n(.*?)^\1```", text, re.MULTILINE | re.DOTALL):
            yield f"{name}:{text[: block.start()].count(chr(10)) + 1}", block[2]
    for name in (*_tracked("*.yml"), *_tracked("*.yaml")):
        yield name, (ROOT / name).read_text(encoding="utf-8")


def _artifact(step: str) -> str:
    found = re.search(r"^\s*(?:name|pattern):\s*(.+?)\s*(?:#.*)?$", step.partition("with:")[2], re.MULTILINE)
    return found[1] if found else ""


def test_a_downloaded_artifact_was_uploaded_in_the_same_run():
    """``actions/download-artifact`` reads the artifacts of its own run, unless it gets a ``run-id``.

    An example that downloads the report of the last run that way never finds one, and ``continue-on-error``
    hides it. Use ``gh run download`` with the ID of the earlier run.
    """
    wrong = []
    for place, text in _examples():
        uploaded: list[str] = []
        for step in re.split(r"^\s*- (?=name:|uses:|run:|id:|if:)", text, flags=re.MULTILINE):
            if "actions/upload-artifact@" in step:
                uploaded.append(re.sub(r"\$\{\{.*?\}\}", "*", _artifact(step)))
            elif "actions/download-artifact@" in step and "run-id:" not in step:
                wanted = re.sub(r"\$\{\{.*?\}\}", "*", _artifact(step))
                if not uploaded or (
                    wanted and not any(wanted.split("*")[0] == name.split("*")[0] for name in uploaded)
                ):
                    wrong.append(f"{place}: no earlier step uploads the artifact {wanted or '(all)'}")
    assert not wrong, "\n".join(wrong)


def test_images_keep_their_shape_and_say_what_they_show():
    """A fixed height squeezes an image on a narrow screen. ``alt="image"`` tells a screen reader nothing."""
    wrong = []
    for name in _tracked("*.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for tag in re.findall(r"<img\s[^>]*>", text):
            alt = re.search(r'\balt="([^"]*)"', tag)
            if re.search(r"\bheight=", tag) and re.search(r"\bwidth=", tag):
                wrong.append(f"{name}: leave out height: {tag[:120]}")
            if not alt or len(alt[1].split()) < 2:
                wrong.append(f"{name}: write a real alt text: {tag[:120]}")
        wrong += [f"{name}: write a real alt text: {shown}" for shown in re.findall(r"!\[(?:image|)\]\([^)]*\)", text)]
    assert not wrong, "\n".join(wrong)

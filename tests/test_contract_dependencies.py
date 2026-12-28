"""Every import must come from a package that pyproject.toml declares.

An import can work by luck, because another package brings the module along. It stops working when that package
changes, or for a user who installs only the tool.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from functools import cache
from importlib.metadata import packages_distributions
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
OWN = {"cja_auto_sdr", "tests", "scripts", "sitecustomize"}


def _names(requirements: list[str]) -> set[str]:
    return {
        re.split(r"[\s<>=!~;\[]", requirement, maxsplit=1)[0].lower().replace("_", "-") for requirement in requirements
    }


RUNTIME = _names(PYPROJECT["project"]["dependencies"])
OPTIONAL = _names([entry for extra in PYPROJECT["project"]["optional-dependencies"].values() for entry in extra])
DEVELOPMENT = _names([entry for group in PYPROJECT["dependency-groups"].values() for entry in group])


@cache
def _distributions() -> dict[str, list[str]]:
    return dict(packages_distributions())


def _imports(path: Path) -> dict[str, int]:
    found: dict[str, int] = {}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        for name in names:
            found.setdefault(name.partition(".")[0], node.lineno)
    return found


@pytest.mark.parametrize(
    ("folder", "declared"),
    [
        ("src", RUNTIME | OPTIONAL),
        ("tests", RUNTIME | OPTIONAL | DEVELOPMENT),
        ("scripts", RUNTIME | OPTIONAL | DEVELOPMENT),
        ("examples", RUNTIME | OPTIONAL),
    ],
)
def test_every_import_is_a_declared_dependency(folder, declared):
    undeclared = []
    for path in sorted((ROOT / folder).rglob("*.py")):
        siblings = {entry.stem for entry in path.parent.iterdir()}
        for module, line in _imports(path).items():
            if module in sys.stdlib_module_names or module in OWN or module in siblings:
                continue
            packages = {name.lower().replace("_", "-") for name in _distributions().get(module, [module])}
            if not packages & declared:
                undeclared.append(f"{path.relative_to(ROOT)}:{line}: import {module} (package {sorted(packages)})")
    assert not undeclared, "Add the package to pyproject.toml, or do not import it:\n" + "\n".join(undeclared)

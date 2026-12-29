"""Checks of the source that need a view of a whole class or program, next to scripts/check_code_rules.py."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from textwrap import dedent

import pytest
from scripts.check_code_rules import DEFAULT_PATHS, ERROR_TEXT, ROOT, Module, literal_text, load, name_of


def errors_printed_by_hand(module: Module) -> Iterator[tuple[int, str]]:
    """``print("ERROR: ...")`` has no color, can show a secret, and stays plain text when JSON errors are on."""
    for call in module.calls():
        if name_of(call.func) == "print" and call.args and ERROR_TEXT.match(literal_text(call.args[0])):
            yield call.lineno, "error printed by hand. Use report_error() from core/error_output.py"


def writes_without_the_lock(module: Module) -> Iterator[tuple[int, str]]:
    """An attribute that is written under a lock in one place is written under it everywhere.

    One write without it is enough for another thread to see a half-changed object. ``__init__`` is free, because no
    other thread has the object yet. A method that runs with the lock held has a name that ends in ``_locked``.
    """
    for owner in module.nodes(ast.ClassDef):
        writes: list[tuple[str, int, set[str]]] = []
        for node in ast.walk(owner):
            if isinstance(node, ast.Assign):
                targets = [part for target in node.targets for part in getattr(target, "elts", [target])]
            elif isinstance(node, ast.AugAssign | ast.AnnAssign):
                targets = [node.target]
            else:
                continue
            around = list(module.ancestors(node))
            function = next((item for item in around if isinstance(item, ast.FunctionDef)), None)
            if function is None or function.name == "__init__" or function.name.endswith("_locked"):
                continue
            names = {
                name_of(item.context_expr) for outer in around if isinstance(outer, ast.With) for item in outer.items
            }
            held = {name for name in names if re.fullmatch(r"self\.\w*lock", name)}
            writes += [(name, node.lineno, held) for name in map(name_of, targets) if re.fullmatch(r"self\.\w+", name)]
        locks = {name: held for name, _line, held in writes if held}
        for name, line, held in writes:
            if name in locks and not held & locks[name]:
                yield line, f"{name} is written without {min(locks[name])}, which protects it elsewhere"


CHECKS = {
    errors_printed_by_hand: ("print(f'ERROR: {exc}', file=sys.stderr)", "report_error(str(exc), error_type='x')"),
    writes_without_the_lock: (
        """
        class Manager:
            def acquire(self):
                self.backend = Lease()
            def release(self):
                with self._state_lock:
                    self.backend = None
        """,
        """
        class Manager:
            def __init__(self):
                self.backend = None
            def acquire(self):
                self.tries = 1
                with self._state_lock:
                    self.backend = Lease()
            def _reset_locked(self):
                self.backend = None
        """,
    ),
}


@pytest.mark.parametrize("check", CHECKS, ids=lambda check: check.__name__)
def test_the_source_follows_the_check(check):
    found = [
        f"{module.path.removeprefix(f'{ROOT}/')}:{line}: {text}"
        for module in load(DEFAULT_PATHS)
        for line, text in check(module)
    ]
    assert not found, f"{check.__doc__}\n" + "\n".join(found)


@pytest.mark.parametrize("check", CHECKS, ids=lambda check: check.__name__)
def test_the_check_finds_the_mistake_and_not_the_correct_form(check):
    bad, good = (Module("sample.py", dedent(text)) for text in CHECKS[check])
    assert list(check(bad))
    assert not list(check(good))

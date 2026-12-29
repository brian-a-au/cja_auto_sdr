"""Fail when no test runs the body of an ``except`` clause in src/.

A handler is written for the day when something goes wrong, and a mistake in it shows on that day. A test
that means to run a handler can also miss it, for example because it raises an error of another class. The
percentage of all lines does not show that.

``tests/uncovered_handlers.txt`` holds the handlers that no test ran when this check was added. The list may only
get shorter. Run the unit tests with ``--cov=cja_auto_sdr`` first, then this script. It reads ``.coverage``.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "cja_auto_sdr"
BASELINE = ROOT / "tests" / "uncovered_handlers.txt"
HEADER = (
    "# Handlers that no unit test runs. Written by scripts/check_handler_coverage.py --update. Only remove lines.\n"
)


def handlers(path: Path) -> Iterator[tuple[str, range]]:
    """Yield a name that does not depend on line numbers, and the lines of the body, for each handler."""
    seen: Counter[str] = Counter()

    def visit(node: ast.AST, scope: tuple[str, ...]) -> Iterator[tuple[str, range]]:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            scope = (*scope, node.name)
        if isinstance(node, ast.ExceptHandler):
            caught = ast.unparse(node.type) if node.type else "everything"
            name = f"{path.relative_to(SOURCE).as_posix()}::{'.'.join(scope) or '<module>'} except {caught}"
            seen[name] += 1
            last = node.body[-1].end_lineno or node.body[-1].lineno
            yield f"{name} #{seen[name]}", range(node.body[0].lineno, last + 1)
        for child in ast.iter_child_nodes(node):
            yield from visit(child, scope)

    yield from visit(ast.parse(path.read_text(encoding="utf-8")), ())


def without_coverage_mark(path: Path, lines: range) -> bool:
    """A handler with ``pragma: no cover`` on its ``except`` line, or in its body, is left out on purpose."""
    text = path.read_text(encoding="utf-8").splitlines()
    return not any("pragma: no cover" in line for line in text[max(lines.start - 3, 0) : lines.stop - 1])


def uncovered(data_file: Path) -> set[str]:
    """Return the names of the handlers with no executed line in their body."""
    from coverage import CoverageData

    data = CoverageData(str(data_file))
    data.read()
    found = set()
    measured = {Path(name).resolve(): name for name in data.measured_files()}
    for path in sorted(SOURCE.rglob("*.py")):
        executed = set(data.lines(measured.get(path.resolve(), "")) or ())
        for name, lines in handlers(path):
            if executed.isdisjoint(lines) and without_coverage_mark(path, lines):
                found.add(name)
    return found


def read_baseline() -> set[str]:
    """Return the handlers that are allowed to have no test."""
    return {line for line in BASELINE.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")}


def main(argv: list[str] | None = None) -> int:
    """Compare the coverage data with the baseline."""
    parser = argparse.ArgumentParser(description="Fail when no test runs the body of an except clause.")
    parser.add_argument("--data-file", type=Path, default=ROOT / ".coverage")
    parser.add_argument("--update", action="store_true", help="Remove the lines of handlers that have a test now.")
    args = parser.parse_args(argv)
    if not args.data_file.is_file():
        sys.stderr.write(f"{args.data_file} does not exist. Run the tests with --cov=cja_auto_sdr first." + "\n")
        return 2
    found, known = uncovered(args.data_file), read_baseline()
    if args.update:
        BASELINE.write_text(HEADER + "".join(f"{name}\n" for name in sorted(known & found)), encoding="utf-8")
    if new := sorted(found - known):
        sys.stdout.write("No test runs these error handlers:\n" + "\n".join(f"  {name}" for name in new) + "\n")
        sys.stdout.write(
            "Raise an error of the named class where the code meets it, and assert what the handler does." + "\n"
        )
        return 1
    sys.stdout.write(
        f"{len(found)} handlers without a test, all known. {len(known - found)} lines of the list can go (--update).\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

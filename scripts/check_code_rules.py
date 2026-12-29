"""
Check the project's own code rules: mistakes that caused past bugs and that ruff cannot see.

Each rule is one small function with a code (CJA001, CJA002, ...). The docstring of the
function gives the reason for the rule and the correct alternative. Print them with --list.

Usage:
  uv run python scripts/check_code_rules.py                 # check src/
  uv run python scripts/check_code_rules.py src/cja_auto_sdr/org
  uv run python scripts/check_code_rules.py --list          # explain every rule

A justified exception needs a comment with a reason, on the reported line or alone on the
line above it:

  # cja-rule: allow CJA002 the registry file is a lock, it never holds data

A suppression without a reason, or one that no longer suppresses anything, is an error (CJA000).
"""

from __future__ import annotations

import argparse
import ast
import inspect
import io
import re
import sys
import tokenize
import tomllib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATHS = (ROOT / "src",)
PACKAGE = "cja_auto_sdr"
SUPPRESSION = re.compile(r"#\s*cja-rule:\s*(.*)$")
ALLOW = re.compile(r"allow\s+(CJA\d{3})\b\s*(.*)$")

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
Hit = tuple[ast.AST, str]


@dataclass(frozen=True, order=True)
class Finding:
    """One broken rule at one place."""

    path: str
    line: int
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.code} {self.message}"


@dataclass(eq=False)
class Module:
    """One parsed source file, with the lookups that the rules share."""

    path: str
    source: str
    tree: ast.Module = field(init=False)

    def __post_init__(self) -> None:
        self.tree = ast.parse(self.source, filename=self.path)

    @cached_property
    def rel(self) -> str:
        """Path below the package folder, for example ``core/json_io.py``."""
        parts = Path(self.path).as_posix().split("/")
        if PACKAGE in parts:
            return "/".join(parts[len(parts) - parts[::-1].index(PACKAGE) :])
        return parts[-1]

    @cached_property
    def _by_type(self) -> dict[type, list[ast.AST]]:
        index: dict[type, list[ast.AST]] = defaultdict(list)
        for node in ast.walk(self.tree):
            index[type(node)].append(node)
        return index

    def nodes(self, *types: type) -> Iterator[ast.AST]:
        for node_type in types:
            yield from self._by_type.get(node_type, ())

    def calls(self) -> Iterator[ast.Call]:
        yield from self.nodes(ast.Call)  # type: ignore[misc]

    def functions(self) -> Iterator[FunctionNode]:
        yield from self.nodes(ast.FunctionDef, ast.AsyncFunctionDef)  # type: ignore[misc]

    @cached_property
    def _parents(self) -> dict[ast.AST, ast.AST]:
        return {child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}

    def parent(self, node: ast.AST) -> ast.AST | None:
        return self._parents.get(node)

    def ancestors(self, node: ast.AST) -> Iterator[ast.AST]:
        while (parent := self._parents.get(node)) is not None:
            yield parent
            node = parent

    def function_of(self, node: ast.AST) -> FunctionNode | None:
        """Return the innermost function that holds *node*."""
        return next((a for a in self.ancestors(node) if isinstance(a, FunctionNode)), None)

    def enclosing_tries(self, node: ast.AST) -> Iterator[ast.Try]:
        """Yield each ``try`` of the same function whose body (not a handler) holds *node*."""
        child = node
        for ancestor in self.ancestors(node):
            if isinstance(ancestor, FunctionNode | ast.Lambda):
                return
            if isinstance(ancestor, ast.Try) and child in ancestor.body:
                yield ancestor
            child = ancestor

    @cached_property
    def suppressions(self) -> list[tuple[int, str]]:
        """Return (line, text after ``cja-rule:``) for each suppression comment."""
        tokens = tokenize.generate_tokens(io.StringIO(self.source).readline)
        return [
            (token.start[0], match.group(1).strip())
            for token in tokens
            if token.type == tokenize.COMMENT and (match := SUPPRESSION.search(token.string))
        ]


@dataclass(eq=False)
class Project:
    """All checked modules together, for the rules that need more than one file."""

    modules: list[Module]
    dependencies: frozenset[str] = frozenset()

    @cached_property
    def dataclass_fields(self) -> dict[str, set[str]]:
        """Return each dataclass field name with every annotation it has in the project."""
        fields: dict[str, set[str]] = defaultdict(set)
        for module in self.modules:
            for node in module.nodes(ast.ClassDef):
                if any("dataclass" in ast.unparse(d) for d in node.decorator_list):  # type: ignore[attr-defined]
                    for item in node.body:  # type: ignore[attr-defined]
                        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                            fields[item.target.id].add(ast.unparse(item.annotation))
        return fields

    @cached_property
    def none_tested_fields(self) -> set[str]:
        """Return the collection fields and the ``error`` fields for which some code tests ``is None``.

        ``if self.field is None: self.field = ...`` does not count: it removes None from the field.
        """
        nullable = re.compile(r"(list|dict|set|tuple)\b.* \| None")
        fields = {n for n, types in self.dataclass_fields.items() if any(nullable.fullmatch(t) for t in types)}
        if any("str | None" in types for name, types in self.dataclass_fields.items() if name == "error"):
            fields.add("error")
        for module in self.modules:
            for node in module.nodes(ast.If):
                first = node.body[0]
                if (
                    isinstance(first, ast.Assign)
                    and ast.unparse(node.test) == f"{ast.unparse(first.targets[0])} is None"
                ):
                    fields.discard(last_name(first.targets[0]))
        tested = set()
        for module in self.modules:
            for node in module.nodes(ast.Compare):
                if isinstance(node.ops[0], ast.Is | ast.IsNot) and isinstance(node.left, ast.Attribute):
                    tested.add(node.left.attr)
        return fields & tested

    @cached_property
    def exiting_functions(self) -> set[str]:
        """Return the names of the ``NoReturn`` functions that call ``sys.exit``."""
        return {
            function.name
            for module in self.modules
            for function in module.functions()
            if function.returns is not None and ast.unparse(function.returns) == "NoReturn"
            if any(isinstance(n, ast.Call) and name_of(n.func) == "sys.exit" for n in ast.walk(function))
        }

    @cached_property
    def _option_calls(self) -> list[ast.Call]:
        return [c for m in self.modules for c in m.calls() if last_name(c.func) == "add_argument"]

    @cached_property
    def options(self) -> set[str]:
        """Return every option string of the parser."""
        declared = {text for c in self._option_calls for a in c.args if (text := string(a)) and text.startswith("-")}
        return declared | {"--help"} if declared else set()

    @cached_property
    def option_dests(self) -> set[str]:
        """Return every attribute that the parser, or later code, sets on ``args``."""
        dests = set()
        for call in self._option_calls:
            names = [text for a in call.args if (text := string(a))]
            name = next((n for n in names if n.startswith("--")), names[0] if names else "")
            dests.add(string(keyword(call, "dest")) or name.lstrip("-").replace("-", "_"))
        for module in self.modules:
            for node in module.nodes(ast.Attribute):
                if isinstance(node.ctx, ast.Store) and last_name(node.value) in {"args", "namespace"}:
                    dests.add(node.attr)
            for call in module.calls():
                if last_name(call.func) == "set_defaults":
                    dests.update(k.arg for k in call.keywords if k.arg)
                elif name_of(call.func) == "setattr" and len(call.args) == 3 and string(call.args[1]):
                    dests.add(string(call.args[1]))
        return dests

    @cached_property
    def reads(self) -> Counter[str]:
        """Count how often each name is read, also as an attribute, in an import or in ``__all__``."""
        reads: Counter[str] = Counter()
        for module in self.modules:
            reads.update(n.id for n in module.nodes(ast.Name) if isinstance(n.ctx, ast.Load))
            reads.update(n.attr for n in module.nodes(ast.Attribute))
            reads.update(n.name for n in module.nodes(ast.alias))
            reads.update(n.value for n in module.nodes(ast.Constant) if isinstance(n.value, str))
        return reads

    @cached_property
    def definitions(self) -> dict[str, set[str]]:
        """Return each top-level name with the modules that implement it, forwarders left out."""
        homes: dict[str, set[str]] = defaultdict(set)
        for module in self.modules:
            for node in module.tree.body:
                if isinstance(node, FunctionNode | ast.ClassDef) and node.name not in {
                    "__getattr__",
                    "__dir__",
                    "main",
                }:
                    body = [
                        s for s in node.body if not isinstance(s, ast.Import | ast.ImportFrom) and not is_docstring(s)
                    ]
                    if sum(isinstance(inner, ast.stmt) for s in body for inner in ast.walk(s)) > FORWARDER_STATEMENTS:
                        homes[node.name].add(module.rel)
        return homes

    @cached_property
    def module_names(self) -> set[str]:
        names = set()
        for module in self.modules:
            dotted = module.rel.removesuffix(".py").replace("/", ".")
            names.add(f"{PACKAGE}.{dotted}".removesuffix(".__init__"))
        return names


Rule = Callable[[Module, Project], Iterable[Hit]]
RULES: dict[str, Rule] = {}


def rule(code: str) -> Callable[[Rule], Rule]:
    """Register one rule under its code."""

    def register(function: Rule) -> Rule:
        if code in RULES:
            raise ValueError(f"{code} is registered twice")
        RULES[code] = function
        return function

    return register


# ---------------------------------------------------------------------------
# Small AST helpers
# ---------------------------------------------------------------------------


def name_of(node: ast.AST) -> str:
    """Return the dotted text of a name or attribute, or an empty string for other nodes."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = name_of(node.value)
        return f"{base}.{node.attr}" if base else f"?.{node.attr}"
    return ""


def last_name(node: ast.AST) -> str:
    return name_of(node).rpartition(".")[2]


def string(node: ast.AST | None) -> str | None:
    """Return the value of a string constant, or None."""
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def literal_text(node: ast.AST) -> str:
    """Return the constant text of a string or f-string, without the inserted values."""
    if isinstance(node, ast.JoinedStr):
        return "".join(string(part) or "" for part in node.values)
    return string(node) or ""


def is_docstring(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and string(node.value) is not None


def exception_names(handler: ast.ExceptHandler) -> set[str]:
    if handler.type is None:
        return {"BaseException"}
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return {last_name(t) for t in types}


def test_parts(node: ast.AST) -> Iterator[ast.expr]:
    """Yield each expression whose truth value decides *node*, through and/or/not."""
    if isinstance(node, ast.If | ast.IfExp | ast.While):
        roots = [node.test]
    elif isinstance(node, ast.comprehension):
        roots = list(node.ifs)
    elif isinstance(node, ast.Call) and name_of(node.func) in {"any", "all"} and node.args:
        roots = list(node.args[0].elts) if isinstance(node.args[0], ast.List | ast.Tuple | ast.Set) else []
    elif isinstance(node, ast.BoolOp):
        roots = list(node.values)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        roots = [node.operand]
    else:
        roots = []
    for root in roots:
        if not isinstance(root, ast.BoolOp | ast.UnaryOp):
            yield root


CONDITION_NODES = (ast.If, ast.IfExp, ast.While, ast.comprehension, ast.Call, ast.BoolOp, ast.UnaryOp)


def conditions(module: Module) -> Iterator[ast.expr]:
    """Yield every expression of the module that is used for its truth value, once."""
    seen: set[int] = set()
    for node in module.nodes(*CONDITION_NODES):
        for part in test_parts(node):
            if id(part) not in seen:
                seen.add(id(part))
                yield part


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------

SDK_OWNERS = re.compile(r"(^|_)(cja|connector)$")
RETRY_WRAPPERS = {"make_api_call_with_retry", "_timed_api_call"}


@rule("CJA001")
def raw_sdk_call(module: Module, _project: Project) -> Iterator[Hit]:
    """Call Adobe only through the shared wrappers.

    A direct ``cja.getX()`` call has no project retry and no circuit breaker. Use
    ``make_api_call_with_retry(cja.getX, ...)``. mypy reports ``cja.getDataViews``, ``getMetrics`` and
    ``getDimensions`` in every form, because ``typings/cjapy`` marks them as deprecated.
    """
    retried = {
        name_of(arg)
        for call in module.calls()
        if last_name(call.func) in RETRY_WRAPPERS
        for arg in (*call.args, *(k.value for k in call.keywords))
    }
    called = {id(call.func) for call in module.calls()}
    for node in module.nodes(ast.Attribute):
        if not node.attr.startswith("get") or not SDK_OWNERS.search(last_name(node.value)):
            continue
        if node.attr != "getDataViews" and id(node) in called:
            function = module.function_of(node)
            if function is None or function.name not in retried:
                yield node, f"direct {name_of(node)}() call. Use make_api_call_with_retry({name_of(node)}, ...)"


WRITE_MODE = re.compile(r"[wax]")


@rule("CJA002")
def raw_file_write(module: Module, _project: Project) -> Iterator[Hit]:
    """Write files only through the shared atomic writers.

    A plain ``open(path, "w")`` empties the old file first, so an error or Ctrl+C leaves a broken file,
    and it does not create a missing parent folder. ``Path.replace``/``Path.rename``, ``chmod`` after
    the write and ``to_csv(path)`` have the same class of faults. Use ``write_text_atomic_compatible``,
    ``write_json_atomic_compatible``, ``write_json_atomic``, ``publish_csv_bundle`` or
    ``staged_excel_writer``.
    """
    fix = "Use a writer from core/json_io.py or output/"
    for call in module.calls():
        name = last_name(call.func)
        is_method = isinstance(call.func, ast.Attribute)
        if name in {"open", "fdopen"}:
            index = 0 if is_method and not name_of(call.func).startswith(("os.", "io.", "codecs.")) else 1
            mode = string(keyword(call, "mode")) or (string(call.args[index]) if len(call.args) > index else None)
            if mode and len(mode) <= 3 and WRITE_MODE.search(mode):
                yield call, f"file opened for writing with mode {mode!r}. {fix}"
        elif is_method and name in {"write_text", "write_bytes"}:
            yield call, f".{name}() is not atomic. {fix}"
        elif is_method and name == "chmod" and name_of(call.func) != "os.chmod":
            yield call, f"mode changed after the file was made. {fix}, with file_mode="
        elif is_method and name in {"replace", "rename"} and len(call.args) == 1 and not call.keywords:
            yield call, f"Path.{name}() outside the atomic writers. {fix}"
        elif is_method and name == "to_csv" and call.args and not name_of(call.args[0]).startswith("sys."):
            yield call, f".to_csv(path) is not atomic. {fix}"


@rule("CJA003")
def narrow_json_handler(module: Module, _project: Project) -> Iterator[Hit]:
    """A handler for a bad JSON file must also catch bad text.

    ``json.load`` raises ``UnicodeDecodeError`` for a file that is not UTF-8 and a plain ``ValueError`` for
    a very long number. ``JSONDecodeError`` covers neither. Catch ``ValueError``, the parent of all three.
    """
    for node in module.nodes(ast.Try):
        caught = set().union(*(exception_names(h) for h in node.handlers)) if node.handlers else set()
        if "JSONDecodeError" not in caught or caught & {"ValueError", "Exception", "BaseException"}:
            continue
        reads = [
            call
            for statement in node.body
            for call in ast.walk(statement)
            if isinstance(call, ast.Call) and last_name(call.func) in {"load", "read_text", "open", "load_json_cached"}
        ]
        if reads:
            handler = next(h for h in node.handlers if "JSONDecodeError" in exception_names(h))
            yield handler, "JSONDecodeError does not cover a file that is not UTF-8. Catch ValueError"


@rule("CJA004")
def prompt_without_eof(module: Module, _project: Project) -> Iterator[Hit]:
    """A prompt must handle the end of the input, and must not show a secret.

    ``input()`` raises ``EOFError`` when stdin is closed or a pipe ends, which gives a traceback. Put the
    call in a ``try`` that catches ``EOFError``. Read a secret with ``read_secret()``: ``input()`` shows it.
    """
    for call in module.calls():
        if name_of(call.func) != "input":
            continue
        if re.search(r"secret|password|token", literal_text(call.args[0]) if call.args else "", re.IGNORECASE):
            yield call, "input() shows the secret on the screen. Use read_secret()"
        caught = {n for t in module.enclosing_tries(call) for h in t.handlers for n in exception_names(h)}
        if not caught & {"EOFError", "Exception", "BaseException"}:
            yield call, "input() without an EOFError handler gives a traceback when stdin is closed"


API_ROW_KEYS = {"name", "title", "description", "owner", "ownerFullName", "dataViewName"}
NORMALIZER = re.compile(r"_?(normalize|coerce|extract|display|format|clean|is_missing)_")


@rule("CJA005")
def default_for_nullable_key(module: Module, _project: Project) -> Iterator[Hit]:
    """A ``.get(key, default)`` default is not used when the value is null.

    Adobe sends ``"name": null``. ``row.get("name", "Unknown")`` then returns None, and the next string call
    fails or prints "None". Pass the raw value to a shared normalizer (``normalize_display_text(row.get("name"),
    default="Unknown")``, ``extract_owner``), or write ``row.get("name") or "Unknown"``.
    """
    for call in module.calls():
        if not isinstance(call.func, ast.Attribute) or call.func.attr != "get" or len(call.args) != 2:
            continue
        key, default = call.args
        if string(key) not in API_ROW_KEYS or (isinstance(default, ast.Constant) and default.value is None):
            continue
        value: ast.AST = call
        while isinstance(module.parent(value), ast.IfExp | ast.BoolOp):
            value = module.parent(value)
        consumer = module.parent(value)
        if isinstance(consumer, ast.Call) and value in consumer.args and NORMALIZER.match(last_name(consumer.func)):
            continue
        yield call, f'.get("{string(key)}", default) returns None for a null value'


@rule("CJA006")
def truthiness_of_nullable_field(module: Module, project: Project) -> Iterator[Hit]:
    """Test a nullable dataclass field in one way: with ``is None``.

    When one place tests ``x.field is None``, None has its own meaning: "not asked for" next to an empty
    list, "no error" next to an empty error text. Another place that writes ``if x.field`` mixes the two.
    ``x.field or []`` is allowed, because both cases then give the same empty list.
    """
    for part in conditions(module):
        whole = module.parent(part)
        if isinstance(whole, ast.BoolOp) and ast.unparse(whole.values[-1]) in {"[]", "{}", "()", "set()"}:
            continue
        if (
            isinstance(part, ast.Attribute)
            and part.attr in project.none_tested_fields
            and name_of(part.value) != "args"
        ):
            yield part, f"truth value of .{part.attr}, where None has its own meaning. Write 'is None' or 'is not None'"


@rule("CJA007")
def isna_as_bool(module: Module, _project: Project) -> Iterator[Hit]:
    """``pd.isna(x)`` returns an array when *x* is a list, and an array has no truth value.

    Use ``is_missing_value(x)`` from core/discovery_normalization.py. Without it, test
    ``pd.api.types.is_scalar(x)`` first, or catch ``ValueError``.
    """
    for part in conditions(module):
        if isinstance(part, ast.Call) and name_of(part.func) in {"pd.isna", "pd.isnull", "pd.notna", "pd.notnull"}:
            caught = {n for t in module.enclosing_tries(part) for h in t.handlers for n in exception_names(h)}
            tests = [a for a in module.ancestors(part) if isinstance(a, ast.BoolOp)]
            if "ValueError" not in caught and not any("is_scalar(" in ast.unparse(t) for t in tests):
                yield part, f"{name_of(part.func)}() used as a bool fails for a list value. Use is_missing_value()"


@rule("CJA008")
def dollar_with_match(module: Module, _project: Project) -> Iterator[Hit]:
    """``$`` also matches before a final newline, so a check with ``match`` accepts "name\\n".

    Use ``fullmatch`` (without ``$``), or end the pattern with ``\\Z``.
    """
    anchored = set()
    for call in module.calls():
        pattern = literal_text(call.args[0]) if call.args else ""
        if not pattern.endswith("$") or pattern.endswith(r"\$"):
            continue
        if name_of(call.func) in {"re.match", "re.search"}:
            yield call, "a pattern with a final $ accepts a trailing newline. Use fullmatch"
        elif name_of(call.func) == "re.compile":
            parent = module.parent(call)
            targets = parent.targets if isinstance(parent, ast.Assign) else [getattr(parent, "target", None)]
            anchored |= {last_name(t) for t in targets if t is not None}
    for call in module.calls():
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr == "match"
            and last_name(call.func.value) in anchored
        ):
            yield call, "a pattern with a final $ accepts a trailing newline. Use fullmatch"


@rule("CJA009")
def truncated_float(module: Module, _project: Project) -> Iterator[Hit]:
    """``int(0.57 * 100)`` is 56, and ``math.ceil(0.07 * 100)`` is 8.

    A product of floats is not exact, so cut it only after ``round()``. Use the shared percent helpers.
    """
    for call in module.calls():
        if name_of(call.func) in {"int", "math.ceil", "math.floor", "math.trunc"} and len(call.args) == 1:
            product = call.args[0]
            if isinstance(product, ast.BinOp) and isinstance(product.op, ast.Mult):
                yield call, f"{name_of(call.func)}() on a product cuts an inexact float. Round it first"


@rule("CJA010")
def literal_option_token(module: Module, _project: Project) -> Iterator[Hit]:
    """Do not compare command line tokens with a literal option.

    ``token == "--quiet"`` misses ``--qui`` and ``--quiet=1``, which argparse accepts. Read the parsed
    ``args``, or use the resolver in cli/option_resolution.py.
    """
    if module.rel == "cli/option_resolution.py":
        return
    for node in module.nodes(ast.Compare):
        sides = (node.left, *node.comparators)
        option = next((string(s) for s in sides if re.match(r"--[a-z]", string(s) or "")), None)
        # An attribute such as request.flag holds an option that was resolved before.
        if option and not any(isinstance(s, ast.Attribute) and name_of(s) != "sys.argv" for s in sides):
            yield node, f"token compared with the literal {option}. Use cli/option_resolution.py"
    for call in module.calls():
        if isinstance(call.func, ast.Attribute) and call.func.attr == "startswith":
            if re.match(r"--[a-z]", string(call.func.value) or ""):
                yield call, "option prefix compared by hand. Use cli/option_resolution.py"


ESCAPED_CHARACTERS = {"&", "<", ">", "|", '"'}


@rule("CJA011")
def escape_by_hand(module: Module, _project: Project) -> Iterator[Hit]:
    """Escape text for HTML, Markdown and CSV only with the shared helpers.

    Each escape written by hand missed a character (``&``, a quote, a backslash). Use ``html.escape``,
    ``escape_markdown`` and ``csv.writer``, and keep the pandas default ``escape=True``.
    """
    for call in module.calls():
        if isinstance(call.func, ast.Attribute) and call.func.attr == "replace" and len(call.args) == 2:
            if string(call.args[0]) in ESCAPED_CHARACTERS:
                yield call, f"{string(call.args[0])!r} escaped by hand. Use html.escape, escape_markdown or csv.writer"
        escape = keyword(call, "escape")
        if isinstance(escape, ast.Constant) and escape.value is False:
            yield call, "escape=False writes API text as markup. Escape the values first"


@rule("CJA012")
def silent_truncation(module: Module, _project: Project) -> Iterator[Hit]:
    """Text that is cut must show that it was cut.

    ``text[:500]`` drops the rest with no sign, and two long names can become equal. Use ``cut_text(text, 500)``
    from core/text.py, which ends a cut text with a mark.
    """
    for node in module.nodes(ast.Subscript):
        cut = node.slice
        if not isinstance(cut, ast.Slice) or cut.lower or cut.step or not isinstance(node.ctx, ast.Load):
            continue
        # A date has 10 characters and a short hash 8, so a lower limit is not a cut of free text.
        long = isinstance(cut.upper, ast.Name) or (isinstance(cut.upper, ast.Constant) and cut.upper.value > 19)
        parent = module.parent(node)
        marked = isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Add)
        if long and not marked and (isinstance(parent, ast.FormattedValue) or is_text(module, node.value)):
            yield node, "text cut without a mark. Use cut_text()"


TEXT_CALLS = {"str", "strip", "join", "dumps", "replace", "format", "escape", "sub"}


def is_text(module: Module, node: ast.AST) -> bool:
    """Say whether *node* is certainly a string: a text call, or a local name that holds one."""
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.Call):
        return last_name(node.func) in TEXT_CALLS
    function = module.function_of(node)
    if not isinstance(node, ast.Name) or function is None:
        return False
    values = [
        a.value
        for a in ast.walk(function)
        if isinstance(a, ast.Assign) and any(last_name(t) == node.id for t in a.targets)
    ]
    return any(isinstance(v, ast.Call | ast.JoinedStr) and is_text(module, v) for v in values)


ORDER_FREE = {"sorted", "set", "frozenset", "sum", "len", "min", "max", "any", "all", "Counter", "update", "bool"}
SET_METHODS = {"union", "intersection", "difference", "symmetric_difference"}


@rule("CJA013")
def unordered_iteration(module: Module, project: Project) -> Iterator[Hit]:
    """The order of a set changes from run to run, so do not let it reach an output.

    ``list(set(x))``, ``", ".join(a_set)`` and a loop over a set give another order on each run. Write
    ``sorted(...)``, or ``dict.fromkeys(...)`` to keep the first order.
    """
    set_fields = {
        name
        for name, annotations in project.dataclass_fields.items()
        if all(re.match(r"(set|frozenset)\b", a) for a in annotations)
    }

    def local_sets(function: ast.AST) -> set[str]:
        kinds: dict[str, set[bool]] = defaultdict(set)
        for node in ast.walk(function):
            if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        kinds[target.id].add(is_set(node.value, frozenset()))
        return {name for name, seen in kinds.items() if seen == {True}}

    def is_set(node: ast.AST, names: Iterable[str]) -> bool:
        if isinstance(node, ast.Set | ast.SetComp):
            return True
        if isinstance(node, ast.Name):
            return node.id in names
        if isinstance(node, ast.Attribute):
            return node.attr in set_fields
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr | ast.BitAnd | ast.Sub | ast.BitXor):
            return is_set(node.left, names) or is_set(node.right, names)
        if isinstance(node, ast.Call):
            return name_of(node.func) in {"set", "frozenset"} or (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in SET_METHODS
                and is_set(node.func.value, names)
            )
        return False

    cache: dict[ast.AST, set[str]] = {}

    def names_at(node: ast.AST) -> set[str]:
        scope = module.function_of(node) or module.tree
        if scope not in cache:
            cache[scope] = local_sets(scope)
        return cache[scope]

    message = "the order of a set reaches the result. Use sorted(...)"
    for call in module.calls():
        consumer = name_of(call.func) in {"list", "tuple", "enumerate"} or (
            isinstance(call.func, ast.Attribute) and call.func.attr in {"join", "extend"}
        )
        if consumer and call.args and is_set(call.args[0], names_at(call)):
            outer = module.parent(call)
            if not (isinstance(outer, ast.Call) and last_name(outer.func) in ORDER_FREE):
                yield call, message
    for node in module.nodes(ast.ListComp, ast.DictComp, ast.GeneratorExp):
        outer = module.parent(node)
        if isinstance(outer, ast.Call) and last_name(outer.func) in ORDER_FREE:
            continue
        if is_set(node.generators[0].iter, names_at(node)):
            yield node, message
    for node in module.nodes(ast.For):
        only_removes = all(
            isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and last_name(s.value.func) in {"pop", "discard"}
            for s in node.body
        )
        if is_set(node.iter, names_at(node)) and not only_removes:
            yield node, message


@rule("CJA014")
def constant_condition(module: Module, _project: Project) -> Iterator[Hit]:
    """A condition that is a constant is a leftover: one of its branches can never run.

    Write the real condition, or remove the dead branch. ``while True`` is allowed.
    """
    for part in conditions(module):
        parent = module.parent(part)
        if isinstance(part, ast.Constant) and not isinstance(parent, ast.While | ast.BoolOp):
            yield part, f"the condition is always {bool(part.value)}"


PURE_METHODS = {
    *("get", "strip", "lstrip", "rstrip", "replace", "lower", "upper", "format", "split", "items", "keys", "values"),
    *("copy", "removeprefix", "removesuffix", "astype", "fillna", "dropna", "sort_values", "reset_index"),
}


@rule("CJA015")
def discarded_result(module: Module, _project: Project) -> Iterator[Hit]:
    """Do not throw away a result that carries the outcome.

    A bare ``text.strip()`` or ``row.get("x")`` does nothing, so a part of the statement is missing. A bare
    ``subprocess.run(...)`` without ``check=True`` hides a failure. Use the result, or test it.
    """
    for node in module.nodes(ast.Expr):
        call = node.value
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        name = call.func.attr
        if name_of(call.func) == "subprocess.run":
            check = keyword(call, "check")
            if not (isinstance(check, ast.Constant) and check.value is True):
                yield node, "the exit status of subprocess.run is not tested. Use check=True or test returncode"
        elif name in PURE_METHODS and not name_of(call.func).startswith("os.") and not keyword(call, "inplace"):
            yield node, f"the result of .{name}() is not used"


@rule("CJA016")
def assignment_to_sys(module: Module, _project: Project) -> Iterator[Hit]:
    """Do not replace ``sys.stdout``, ``sys.exit`` or another ``sys`` attribute.

    The change is for the whole process, other threads included, and stays after an error. Use
    ``contextlib.redirect_stdout``, or pass the stream as an argument.
    """
    for node in module.nodes(ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete):
        targets = getattr(node, "targets", None) or [node.target]
        for target in targets:
            if isinstance(target, ast.Attribute) and name_of(target.value) in {"sys", "_sys"}:
                yield node, f"assignment to {name_of(target)} changes the whole process"


@rule("CJA017")
def attribute_error_as_control_flow(module: Module, _project: Project) -> Iterator[Hit]:
    """``except AttributeError`` around a call also hides typing mistakes inside the called code.

    Ask first with ``getattr(obj, "name", None)`` or ``isinstance``, then call without the handler.
    """
    for node in module.nodes(ast.Try):
        if not any(isinstance(n, ast.Call) for s in node.body for n in ast.walk(s)):
            continue
        for handler in node.handlers:
            if exception_names(handler) == {"AttributeError"}:
                yield handler, "except AttributeError around a call hides mistakes in the called code"


EXIT_LAYERS = ("cli/", "__main__.py", "generator.py", "diff/cli.py", "diff/commands.py")


@rule("CJA018")
def exit_in_library(module: Module, project: Project) -> Iterator[Hit]:
    """Only the command line layer may end the process.

    ``sys.exit`` in a library function skips the JSON error envelope, and in a pool worker it kills the worker
    and the whole batch. Raise an exception, or return a failed result.
    """
    never_return = project.exiting_functions
    submitted = {last_name(c.args[0]) for c in module.calls() if last_name(c.func) == "submit" and c.args}
    in_exit_layer = module.rel.startswith(EXIT_LAYERS)
    exits: list[ast.AST] = [
        c for c in module.calls() if name_of(c.func) in {"sys.exit", "exit", "quit", "os._exit", *never_return}
    ]
    exits += [r for r in module.nodes(ast.Raise) if r.exc is not None and "SystemExit" in ast.unparse(r.exc)]
    for node in exits:
        function = module.function_of(node)
        returns = ast.unparse(function.returns) if function is not None and function.returns else ""
        worker = function is not None and (returns.startswith("ProcessingResult") or function.name in submitted)
        if worker or not in_exit_layer:
            yield node, "library or worker code ends the process. Raise an exception or return a failed result"


@rule("CJA019")
def pathlib_predicate(module: Module, _project: Project) -> Iterator[Hit]:
    """Before Python 3.14 the ``pathlib`` tests raise ``PermissionError`` below a folder that cannot be searched.

    Use ``os.path.exists``, ``isdir``, ``isfile`` and ``islink``. They return False.
    """
    for call in module.calls():
        if isinstance(call.func, ast.Attribute) and not call.args and not call.keywords:
            if call.func.attr in {"exists", "is_dir", "is_file", "is_symlink"}:
                yield call, f".{call.func.attr}() can raise PermissionError on Python 3.13 and older. Use os.path"


@rule("CJA020")
def store_access_outside_lock(module: Module, _project: Project) -> Iterator[Hit]:
    """In a module that has a file lock, load and save the store only while the lock is held.

    A read without the lock can see a file that another process is replacing, and a load, change and save
    without it loses the change of the other process.
    """
    managers = [f for f in module.functions() if any("contextmanager" in ast.unparse(d) for d in f.decorator_list)]
    locks = {f.name for f in managers if "lock" in f.name}
    if not locks:
        return
    for call in module.calls():
        # A name that ends in _locked says that the function takes the lock itself.
        if not isinstance(call.func, ast.Name) or not re.match(r"_?(load|save)_(?!\w*_locked$)", call.func.id):
            continue
        function = module.function_of(call)
        if function is None or re.match(r"_?(load|save)_", function.name):
            continue
        held = any(
            isinstance(a, ast.With) and any(last_name(getattr(i.context_expr, "func", a)) in locks for i in a.items)
            for a in module.ancestors(call)
        )
        if not held:
            yield call, f"{call.func.id}() without the lock of this module"


ERROR_TEXT = re.compile(r"\s*(ERROR|Error|FAILED|FATAL)\b.*:")


@rule("CJA021")
def error_on_stdout(module: Module, _project: Project) -> Iterator[Hit]:
    """Print an error to stderr.

    Stdout is for the result, which may be JSON or CSV in a pipe. Add ``file=sys.stderr``.
    """
    for call in module.calls():
        if name_of(call.func) != "print" or not call.args or keyword(call, "file") is not None:
            continue
        text = call.args[0]
        if isinstance(text, ast.Call) and name_of(text.func).endswith("ConsoleColors.error") and text.args:
            text = text.args[0]
        if ERROR_TEXT.match(literal_text(text)):
            yield call, "error text on stdout. Add file=sys.stderr"


@rule("CJA022")
def duplicate_definition(module: Module, project: Project) -> Iterator[Hit]:
    """One name, one implementation.

    Two copies of a function or class drift apart: a fix reaches one of them only. Keep one and import it.
    A forwarder of one or two statements is allowed.
    """
    for node in module.tree.body:
        if isinstance(node, FunctionNode | ast.ClassDef) and node.name in project.definitions:
            others = project.definitions[node.name] - {module.rel}
            if module.rel in project.definitions[node.name] and others:
                yield node, f"{node.name} is also defined in {', '.join(sorted(others))}. Keep one and import it"


FORWARDER_STATEMENTS = 2


IMPORT_NAMES = {"dotenv": "python-dotenv", "ossie": "apache-ossie"}


@rule("CJA023")
def unresolved_import(module: Module, project: Project) -> Iterator[Hit]:
    """An import must name the standard library, a module of this package or a declared dependency.

    An import inside a function fails only when the function runs, and a test that puts a fake in
    ``sys.modules`` hides it. Correct the name, or declare the dependency in pyproject.toml.
    """
    for node in module.nodes(ast.Import, ast.ImportFrom):
        if isinstance(node, ast.ImportFrom) and node.level:
            continue
        for dotted in [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]:
            top = dotted.partition(".")[0]
            if top == PACKAGE:
                if dotted != PACKAGE and dotted not in project.module_names:
                    yield node, f"module {dotted} does not exist"
            elif top not in sys.stdlib_module_names:
                distribution = IMPORT_NAMES.get(top, top.replace("_", "-")).lower()
                if distribution not in project.dependencies:
                    yield node, f"{top} is not in the standard library and not a dependency in pyproject.toml"


@rule("CJA024")
def progress_without_tty_check(module: Module, _project: Project) -> Iterator[Hit]:
    """A progress line with a carriage return belongs on a terminal only.

    In a log file or a pipe each update becomes garbage. Print it only when ``stream.isatty()`` is true.
    """
    for call in module.calls():
        if name_of(call.func) != "print":
            continue
        texts = [*call.args, *(k.value for k in call.keywords if k.arg == "end")]
        if any("\r" in literal_text(t) for t in texts):
            guards = [ast.unparse(a.test) for a in module.ancestors(call) if isinstance(a, ast.If)]
            if not any("tty" in g for g in guards):
                yield call, "carriage return printed without an isatty() test"


@rule("CJA025")
def number_from_environment(module: Module, _project: Project) -> Iterator[Hit]:
    """Do not convert an environment variable with a bare ``int()`` or ``float()``.

    A bad value gives a traceback at import or parse time, and a negative one passes. Use the env helper that
    checks the bounds and names the variable in the error.
    """
    for call in module.calls():
        if name_of(call.func) in {"int", "float"} and call.args:
            if re.search(r"\bos\.(environ|getenv)\b", ast.unparse(call.args[0])):
                yield call, f"{name_of(call.func)}() on an environment variable. Use the checked env helper"


@rule("CJA026")
def time_compared_as_text(module: Module, _project: Project) -> Iterator[Hit]:
    """Compare times as ``datetime`` values, and take the time zone from ``zoneinfo``.

    ISO texts with different offsets sort wrongly. ``datetime.now().astimezone().tzinfo`` is a fixed offset, so
    dates on the other side of a clock change are one hour off.
    """
    for node in module.nodes(ast.Compare):
        if any(isinstance(op, ast.Lt | ast.LtE | ast.Gt | ast.GtE) for op in node.ops):
            for side in (node.left, *node.comparators):
                if isinstance(side, ast.Call) and last_name(side.func) == "isoformat":
                    yield node, "ISO text compared with < or >. Compare datetime values"
    iso_names = {
        last_name(t)
        for node in module.nodes(ast.Assign)
        if isinstance(node.value, ast.Call) and last_name(node.value.func) == "isoformat"
        for t in node.targets
    } - {""}
    for node in module.nodes(ast.Compare):
        if any(isinstance(op, ast.Lt | ast.LtE | ast.Gt | ast.GtE) for op in node.ops):
            if any(isinstance(s, ast.Name) and s.id in iso_names for s in (node.left, *node.comparators)):
                yield node, "ISO text compared with < or >. Compare datetime values"
    for node in module.nodes(ast.Attribute):
        if node.attr == "tzinfo" and isinstance(node.value, ast.Call):
            if last_name(node.value.func) == "astimezone" and not node.value.args:
                yield node, "a fixed offset is not a time zone. Use zoneinfo.ZoneInfo"


@rule("CJA027")
def foreign_log_handlers(module: Module, _project: Project) -> Iterator[Hit]:
    """Only core/logging.py may touch the handlers of a logger, and each file handler names its encoding.

    The handlers are on the root logger, so ``logger.handlers`` is empty for a named logger and a flush loop
    over it does nothing. Without ``encoding="utf-8"`` a log handler uses the encoding of the system.
    """
    for node in module.nodes(ast.For):
        if last_name(node.iter) == "handlers" and module.rel != "core/logging.py":
            yield node, "loop over the handlers of one logger, which can be empty. Use the helpers in core/logging.py"
    for call in module.calls():
        if last_name(call.func) in {"FileHandler", "RotatingFileHandler", "TimedRotatingFileHandler"}:
            if keyword(call, "encoding") is None:
                yield call, 'log file without encoding="utf-8"'


@rule("CJA028")
def lock_in_signal_module(module: Module, _project: Project) -> Iterator[Hit]:
    """A module that installs a signal handler must not use ``threading`` primitives.

    The handler runs in the main thread. ``Event.set()`` needs a lock that ``wait()`` may hold in the same
    thread, and the program hangs. Set a plain attribute in the handler and poll it.
    """
    if any(name_of(c.func) == "signal.signal" for c in module.calls()):
        for call in module.calls():
            if re.fullmatch(r"(threading\.)?(Event|Lock|RLock|Condition)", name_of(call.func)):
                yield call, f"{name_of(call.func)}() in a module with a signal handler can hang. Use a plain flag"


@rule("CJA029")
def partial_severity_table(module: Module, project: Project) -> Iterator[Hit]:
    """A table keyed by quality severity must have every severity.

    A missing key falls back to a silent default. Add all names of ``QUALITY_SEVERITY_ORDER``.
    """
    order = next(
        (
            {string(e) for e in node.value.elts}  # type: ignore[attr-defined]
            for other in project.modules
            for node in other.nodes(ast.Assign, ast.AnnAssign)
            if any(
                last_name(t) == "QUALITY_SEVERITY_ORDER"
                for t in getattr(node, "targets", [getattr(node, "target", None)])
                if t
            )
            and isinstance(node.value, ast.Tuple | ast.List)  # type: ignore[attr-defined]
        ),
        set(),
    )
    for node in module.nodes(ast.Dict):
        keys = {string(k) for k in node.keys if k is not None}
        if len(keys & order) >= 2 and not order <= keys:
            yield node, f"severity table without {', '.join(sorted(str(k) for k in order - keys))}"


@rule("CJA030")
def unread_constant(module: Module, project: Project) -> Iterator[Hit]:
    """A module constant that nothing reads is a rule that is not applied.

    ``RETRYABLE_STATUS_CODES`` was once defined and never used, so nothing was retried. Use it or remove it.
    """
    for node in module.tree.body:
        targets = (
            node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        for target in targets:
            if isinstance(target, ast.Name) and re.fullmatch(r"_?[A-Z][A-Z0-9_]+", target.id):
                if not project.reads[target.id]:
                    yield node, f"constant {target.id} is never read"


@rule("CJA031")
def git_without_pathspec(module: Module, _project: Project) -> Iterator[Hit]:
    """``git add``, ``git commit`` and ``git diff --cached`` need ``--`` and a list of paths.

    Without it the command takes everything in the work tree or the index, files of the user included.
    """
    for node in module.nodes(ast.List):
        words = [string(e) for e in node.elts]
        if words[:1] == ["git"] and ({"add", "commit"} & set(words) or {"diff", "--cached"} <= set(words)):
            if "--" not in words:
                yield node, "git command without '--' and paths takes files of the user too"


@rule("CJA032")
def literal_stdout_alias(module: Module, _project: Project) -> Iterator[Hit]:
    """Do not compare an output option with "-" by hand.

    ``--output stdout`` means the same as ``--output -``. Use ``is_stdout_path()`` from cli/agent_output.py.
    """
    for node in module.nodes(ast.Compare):
        sides = (node.left, *node.comparators)
        if any(string(s) == "-" for s in sides) and any("output" in ast.unparse(s) for s in sides):
            yield node, "compared with '-' only, but 'stdout' means the same. Use is_stdout_path()"


@rule("CJA033")
def silent_empty_return(module: Module, _project: Project) -> Iterator[Hit]:
    """A loader must not turn an error into an empty result without a word.

    ``except OSError: return {}`` makes a damaged file look like a new one, and the next save destroys it.
    Log the error, raise it, or return a value that says "unreadable".
    """
    for node in module.nodes(ast.ExceptHandler):
        if len(node.body) == 1 and isinstance(node.body[0], ast.Return):
            value = node.body[0].value
            empty = isinstance(value, ast.Dict | ast.List) and not ast.unparse(value).strip("{}[]")
            if empty and exception_names(node) & {"OSError", "ValueError", "JSONDecodeError", "Exception"}:
                yield node, "error turned into an empty result without a log line"


@rule("CJA034")
def secret_fragment(module: Module, _project: Project) -> Iterator[Hit]:
    """Do not show a part of a credential.

    The first or last characters of a secret help an attacker. Use the shared mask helper.
    """
    for node in module.nodes(ast.Subscript):
        if isinstance(node.slice, ast.Slice) and re.search(
            r"secret|client_id|token$|password", ast.unparse(node.value)
        ):
            yield node, "a part of a credential is cut out. Use the shared mask helper"


@rule("CJA035")
def shared_folder_mode(module: Module, _project: Project) -> Iterator[Hit]:
    """Make a credential folder with ``make_private_dirs``.

    ``mkdir(parents=True)`` uses the umask, so other users of the computer can open the folder.
    """
    if re.search(r"profile|credential", module.rel):
        for call in module.calls():
            if last_name(call.func) in {"mkdir", "makedirs"} and keyword(call, "mode") is None:
                yield call, "credential folder made with the umask. Use make_private_dirs()"


@rule("CJA036")
def pool_without_cancel(module: Module, _project: Project) -> Iterator[Hit]:
    """Start a worker pool only as ``with cancel_on_error(ThreadPoolExecutor(...)) as pool``.

    A bare ``with ThreadPoolExecutor(...)`` waits for all queued work when an error or Ctrl+C leaves the
    block. ``cancel_on_error`` from core/pools.py cancels the queue first.
    """
    for call in module.calls():
        if last_name(call.func) in {"ThreadPoolExecutor", "ProcessPoolExecutor"}:
            wrapper = module.parent(call)
            function = module.function_of(call)
            if function is not None and "cancel_futures=" in ast.unparse(function):
                continue
            if not (isinstance(wrapper, ast.Call) and last_name(wrapper.func) == "cancel_on_error"):
                yield call, "an error or Ctrl+C waits for all queued work. Wrap the pool in cancel_on_error(...)"


@rule("CJA037")
def unlink_of_lock_file(module: Module, _project: Project) -> Iterator[Hit]:
    """Remove a lock file only in the helper that checks the owner first.

    Between a failed write and the removal another process can take the lock. An ``unlink`` by path then
    removes the lock of the other process. A temporary file (``tmp`` in the name) is safe.
    """
    if "lock" in module.rel:
        for call in module.calls():
            if last_name(call.func) in {"unlink", "remove"} and isinstance(call.func, ast.Attribute):
                if "tmp" not in ast.unparse(call):
                    yield call, "lock file removed by path, without a check of its owner"


@rule("CJA038")
def unknown_option(module: Module, project: Project) -> Iterator[Hit]:
    """An option in a message, and an attribute of ``args``, must exist in the parser.

    ``getattr(args, "compare_org_report", None)`` with a wrong name gives None for ever, and a hint with an
    option that does not exist sends the user into an error. Use the name in cli/parser.py.
    """
    if not project.options:
        return
    for call in module.calls():
        if name_of(call.func) in {"getattr", "hasattr"} and len(call.args) >= 2 and name_of(call.args[0]) == "args":
            if string(call.args[1]) is not None and string(call.args[1]) not in project.option_dests:
                yield call, f"no option of the parser sets args.{string(call.args[1])}"
    for node in module.nodes(ast.Constant):
        parent = module.parent(node)
        of_git = isinstance(parent, ast.List | ast.Tuple) and "git" in {string(e) for e in parent.elts}
        text = string(node)
        if not text or of_git or isinstance(parent, ast.Expr) or re.search(r"\b(git|uv|pip)\b", text):
            continue
        # "--name:" and "var(--name)" are CSS.
        for option in re.findall(r"(?<![\w(-])--[a-z][a-z0-9-]+(?![\w-]*[:<{*])", text):
            if option not in project.options:
                yield node, f"the parser has no option {option}"


@rule("CJA039")
def blank_test_by_equality(module: Module, _project: Project) -> Iterator[Hit]:
    """``column == ""`` finds neither a null nor a value of spaces only.

    Use the shared mask helper (``_missing_description_mask``) or ``is_missing_value(x, treat_blank_string=True)``.
    """
    for node in module.nodes(ast.Compare):
        if isinstance(node.left, ast.Subscript) and any(string(c) == "" for c in node.comparators):
            yield node, "test for an empty text that misses null and spaces"


@rule("CJA040")
def changed_module_setting(module: Module, _project: Project) -> Iterator[Hit]:
    """Do not change a module constant from a function.

    A pool worker is another process and does not see the change. Pass the setting as an argument or in the
    environment.
    """
    for node in module.nodes(ast.Assign, ast.AugAssign):
        for target in getattr(node, "targets", None) or [node.target]:
            if isinstance(target, ast.Subscript) and re.fullmatch(r"_?[A-Z][A-Z0-9_]+", last_name(target.value)):
                if module.function_of(node) is not None:
                    yield node, f"{last_name(target.value)} is changed at run time, which a worker process does not see"


@rule("CJA041")
def raw_text_of_broad_exception(module: Module, _project: Project) -> Iterator[Hit]:
    """Write ``error_text(e)`` of ``core/exceptions.py`` in a message, not ``str(e)``, ``{e}`` or ``%s`` with ``e``.

    ``str()`` of a ``KeyError`` is only the key, so a user read "Failed to list data views: 'content'". The
    rule holds where the caught types can include one that cjapy raises for an answer that it did not expect,
    and for a parameter of the type ``Exception``.
    """
    if module.rel == "core/exceptions.py":  # The home of error_text() reads the raw texts.
        return
    broad = {"KeyError", "LookupError", "AttributeError", "TypeError", "Exception", "BaseException"}
    scopes: list[tuple[str, Sequence[ast.AST]]] = [
        (handler.name, handler.body)
        for handler in module.nodes(ast.ExceptHandler)
        if handler.name and any(n in broad or n.endswith("_EXCEPTIONS") for n in exception_names(handler))
    ]
    for function in module.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        arguments = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
        scopes.extend(
            (argument.arg, function.body)
            for argument in arguments
            if argument.annotation is not None
            and any(last_name(part) in broad for part in ast.walk(argument.annotation))
        )
    seen: set[int] = set()
    for name, body in scopes:
        for node in (inner for statement in body for inner in ast.walk(statement)):
            shown: list[ast.expr] = []
            if isinstance(node, ast.FormattedValue) and node.conversion != ord("r"):
                shown = [node.value]
            elif isinstance(node, ast.Call):
                if last_name(node.func) in {"str", "print", "debug", "info", "warning", "error", "critical"}:
                    shown = node.args
            for value in shown:
                if name_of(value) == name and id(value) not in seen:
                    seen.add(id(value))
                    yield value, f"text of an exception that can be a bare key. Write error_text({name})"


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


def declared_dependencies(pyproject: Path) -> frozenset[str]:
    """Return the names of all dependencies, optional extras included, that pyproject.toml declares."""
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    declared = [*project.get("dependencies", ()), *(d for e in project["optional-dependencies"].values() for d in e)]
    names = (re.match(r"[A-Za-z0-9._-]+", requirement) for requirement in declared)
    return frozenset(name.group().lower().replace("_", "-") for name in names if name)


def check(
    modules: Sequence[Module],
    dependencies: frozenset[str],
    codes: Iterable[str] = (),
    context: Sequence[Module] = (),
) -> list[Finding]:
    """Run the rules over *modules* and return what is left after the suppressions.

    *context* holds the other files of the project. They are not checked, but the rules can look into them.
    """
    known = {module.path for module in modules}
    project = Project([*modules, *(m for m in context if m.path not in known)], dependencies)
    selected = {code: RULES[code] for code in codes} or RULES
    findings: set[Finding] = set()
    for module in modules:
        found = {
            Finding(module.path, getattr(node, "lineno", 1), code, message)
            for code, function in selected.items()
            for node, message in function(module, project)
        }
        findings |= apply_suppressions(module, found, set(selected))
    return sorted(findings)


def apply_suppressions(module: Module, found: set[Finding], selected: set[str]) -> set[Finding]:
    """Remove the allowed findings, and add an error for each bad or unused suppression."""
    lines = module.source.splitlines()
    result = set(found)
    for line, text in module.suppressions:
        match = ALLOW.match(text)
        if match is None or match.group(1) not in RULES or not match.group(2):
            wanted = "'# cja-rule: allow CJA0NN <reason>' with a known code and a reason"
            result.add(Finding(module.path, line, "CJA000", f"write the suppression as {wanted}"))
            continue
        code = match.group(1)
        if code not in selected:
            continue
        target = line
        while target <= len(lines) and lines[target - 1].lstrip().startswith("#"):
            target += 1
        allowed = {f for f in found if f.code == code and f.line == target}
        if not allowed:
            result.add(Finding(module.path, line, "CJA000", f"{code} does not fire here any more. Remove the comment"))
        result -= allowed
    return result


def collect_files(paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.rglob("*.py")) if path.is_dir() else [path])
    return files


def load(paths: Iterable[Path]) -> list[Module]:
    return [Module(str(path), path.read_text(encoding="utf-8")) for path in collect_files(paths)]


def table() -> list[str]:
    """Return the rows of the table in CLAUDE.md: the code, the name and the first line of the docstring."""
    rows = []
    for code, function in sorted(RULES.items()):
        summary = (inspect.getdoc(function) or "").splitlines()[0].replace("``", "`").replace("|", "\\|")
        rows.append(f"| {code} | `{function.__name__}` | {summary} |")
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the code rules of this project (CJA001 and up).")
    parser.add_argument("paths", nargs="*", type=Path, help="Files or folders. Default: src/.")
    parser.add_argument("--select", nargs="+", default=[], choices=sorted(RULES), metavar="CODE")
    parser.add_argument("--list", action="store_true", help="Print every rule with its reason, then stop.")
    parser.add_argument("--table", action="store_true", help="Print the rows of the table in CLAUDE.md, then stop.")
    args = parser.parse_args(argv)
    if args.table:
        print("\n".join(table()))
        return 0
    if args.list:
        for code, function in sorted(RULES.items()):
            print(f"{code} {function.__name__}\n{inspect.getdoc(function)}\n")
        return 0
    paths = [path.resolve() for path in args.paths] or list(DEFAULT_PATHS)
    context = load(DEFAULT_PATHS) if any(path.is_relative_to(ROOT / "src") for path in paths) else []
    findings = check(load(paths), declared_dependencies(ROOT / "pyproject.toml"), args.select, context)
    for finding in findings:
        print(str(finding).removeprefix(f"{ROOT}/"))
    if findings:
        print(f"{len(findings)} findings. 'scripts/check_code_rules.py --list' explains each rule.", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())

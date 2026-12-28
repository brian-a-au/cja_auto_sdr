"""Guards for the type check (``uv run mypy``, configured in ``[tool.mypy]`` of pyproject.toml).

mypy can only find a wrong call when it knows the real types. These tests fail when a change
would make mypy blind without a word: a cjapy stub that no longer fits the installed cjapy, a
lazy module that hides its names from mypy, or a setting that turns the check off for much code.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import tomllib
from pathlib import Path

import cjapy
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
STUBS = REPO_ROOT / "typings"
PYPROJECT = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _is_type_checking_block(node: ast.stmt, *, negated: bool = False) -> bool:
    return isinstance(node, ast.If) and ast.unparse(node.test) == ("not TYPE_CHECKING" if negated else "TYPE_CHECKING")


# ==================== The cjapy stub ====================


def _stub_callables() -> list[tuple[str, str | None, ast.FunctionDef]]:
    """Return (module, class name or None, function) for each function in the stub folder."""
    found = []
    for path in sorted(STUBS.rglob("*.pyi")):
        parts = path.relative_to(STUBS).with_suffix("").parts
        module = ".".join(part for part in parts if part != "__init__")
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef):
                found.append((module, None, node))
            elif isinstance(node, ast.ClassDef):
                found.extend((module, node.name, item) for item in node.body if isinstance(item, ast.FunctionDef))
    return found


def _stub_id(case: tuple[str, str | None, ast.FunctionDef]) -> str:
    module, class_name, function = case
    return ".".join(filter(None, (module, class_name, function.name))) + f":{function.lineno}"


def test_the_stub_folder_is_found():
    assert any(module == "cjapy" and class_name == "CJA" for module, class_name, _ in _stub_callables())


@pytest.mark.parametrize("case", _stub_callables(), ids=_stub_id)
def test_the_stub_fits_the_installed_cjapy(case):
    module, class_name, function = case
    label = ".".join(filter(None, (module, class_name, function.name)))
    advice = (
        f"The types in {STUBS.relative_to(REPO_ROOT)}/ must describe the installed cjapy ({cjapy.__version__}), "
        "because mypy checks every call in src/ against them and not against cjapy itself. "
        "Read the new cjapy code, correct the .pyi file, then run `uv run mypy` and fix the calls it reports."
    )

    owner = importlib.import_module(module)
    if class_name is not None:
        owner = getattr(owner, class_name, None)
        assert owner is not None, f"cjapy has no class {class_name}. {advice}"
    installed = getattr(owner, function.name, None)
    assert callable(installed), f"cjapy has no {label}. {advice}"

    parameters = inspect.signature(installed).parameters
    named = [
        name
        for name, parameter in parameters.items()
        if parameter.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
    ]
    positional = [arg.arg for arg in (*function.args.posonlyargs, *function.args.args)]
    assert named[: len(positional)] == positional, (
        f"The parameters of {label} are {named} in cjapy, but the stub starts with {positional}. {advice}"
    )
    unknown = [arg.arg for arg in function.args.kwonlyargs if arg.arg not in named]
    assert not unknown, f"cjapy's {label} has no parameter {unknown}. {advice}"

    needed = [name for name in positional if parameters[name].default is inspect.Parameter.empty]
    optional_in_stub = positional[len(positional) - len(function.args.defaults) :]
    wrongly_optional = [name for name in needed if name in optional_in_stub]
    assert not wrongly_optional, f"cjapy's {label} needs {wrongly_optional}, but the stub makes it optional. {advice}"

    assert function.args.kwarg is None and function.args.vararg is None, (
        f"{label} takes *args or **kwargs in the stub. cjapy ignores a keyword it does not know, so a "
        "misspelled one gives wrong data and no error. Name each parameter that src/ uses instead."
    )


def _functions_in_src() -> list[tuple[Path, ast.FunctionDef | ast.AsyncFunctionDef]]:
    return [
        (path, node)
        for path in sorted(SRC.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def test_every_cja_parameter_has_the_type_of_the_client():
    found = [
        (path, function, arg)
        for path, function in _functions_in_src()
        for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
        if arg.arg == "cja"
    ]
    assert found, "The search for `cja` parameters finds nothing, so this test checks nothing."
    # `object` is safe too: mypy allows no call on it.
    untyped = [
        f"{path.relative_to(REPO_ROOT)}:{arg.lineno} {function.name}()"
        for path, function, arg in found
        if arg.annotation is None or ast.unparse(arg.annotation) not in {"cjapy.CJA", "cjapy.CJA | None", "object"}
    ]
    assert not untyped, (
        f"Annotate `cja` as `cjapy.CJA` in {untyped}. With `Any` mypy accepts a method that the client does not "
        "have. A past release called `cja.dataviews`, which does not exist, and the tests did not see it "
        "because a mock answers every name."
    )


def test_the_component_fetch_specs_fit_the_client():
    from cja_auto_sdr.cli.commands import discovery

    specs = {name: value for name, value in vars(discovery).items() if isinstance(value, discovery._ComponentFetchSpec)}
    assert specs, "discovery.py has no fetch spec any more. Remove this test."
    for name, spec in specs.items():
        accepted = inspect.signature(getattr(cjapy.CJA, spec.method_name)).parameters
        used = {*spec.kwargs, *filter(None, [spec.data_view_arg_name])}
        assert used <= accepted.keys(), (
            f"{name} passes {sorted(used - accepted.keys())} to cjapy's {spec.method_name}, which has no such "
            "parameter. cjapy ignores an unknown keyword, so the call would return the data of every data view."
        )


# ==================== Lazy modules ====================


def _module_name(path: Path) -> str:
    parts = path.relative_to(SRC).with_suffix("").parts
    return ".".join(part for part in parts if part != "__init__")


def _defines_getattr(node: ast.stmt) -> bool:
    if isinstance(node, ast.FunctionDef):
        return node.name == "__getattr__"
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(isinstance(target, ast.Name) and target.id == "__getattr__" for target in targets)
    return False


def _lazy_modules() -> list[Path]:
    """Return each module that answers for unknown names with a module-level ``__getattr__``."""
    found = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        nested = [child for node in tree.body if isinstance(node, (ast.If, ast.Try)) for child in ast.walk(node)]
        if any(_defines_getattr(node) for node in (*tree.body, *nested) if isinstance(node, ast.stmt)):
            found.append(path)
    return found


@pytest.mark.parametrize("path", _lazy_modules(), ids=_module_name)
def test_a_lazy_module_names_its_targets_for_mypy(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    blocks = [node for node in tree.body if _is_type_checking_block(node)]
    unseen = [node for block in blocks for node in block.orelse]
    unseen += [node for block in tree.body if _is_type_checking_block(block, negated=True) for node in block.body]
    hidden = [node for node in unseen if _defines_getattr(node)]
    where = path.relative_to(REPO_ROOT)
    assert hidden, (
        f"{where} has a module-level __getattr__ that mypy can see. mypy then accepts EVERY name from this "
        "module, so a misspelled function or a wrong argument is not reported. Put the __getattr__ in the "
        "`else:` of an `if TYPE_CHECKING:` block, and import the real names in the `if` part. "
        "See src/cja_auto_sdr/inventory/summary.py for the shape."
    )

    module = importlib.import_module(_module_name(path))
    typed = {
        alias.asname or alias.name: (node.module, alias.name)
        for block in blocks
        for node in block.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    for name in getattr(module, "__all__", ()):
        real = inspect.getattr_static(module, name, None)
        if real is not None:
            continue  # an ordinary name of the module
        assert name in typed, (
            f"{where} gives out {name!r} only through __getattr__, so mypy does not know it. "
            "Import it in the `if TYPE_CHECKING:` block."
        )
        target_module, target_name = typed[name]
        target = getattr(importlib.import_module(target_module), target_name)
        assert getattr(module, name) is target, (
            f"{where} tells mypy that {name!r} is {target_module}.{target_name}, but its __getattr__ gives "
            "another object. Make both name the same module."
        )


def test_a_function_that_returns_a_module_is_used_through_lazy_module():
    problems = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        loaders = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.returns is not None
            and "ModuleType" == ast.unparse(node.returns)
        }
        problems += [
            f"{path.relative_to(REPO_ROOT)}:{node.lineno} {node.func.id}()"
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in loaders
        ]
    assert not problems, (
        f"Direct calls of a function that returns a module: {problems}. mypy knows nothing about the attributes of "
        "a `ModuleType`, so a misspelled name or a wrong argument is not reported. Import the module under "
        "`if TYPE_CHECKING:` and bind the same name to `LazyModule` in the `else:` block, as "
        "src/cja_auto_sdr/pipeline/dry_run.py does."
    )


def test_there_are_lazy_modules():
    assert _lazy_modules(), "The search for lazy modules finds nothing, so the test above checks nothing."


# ==================== The settings ====================

REQUIRED_SETTINGS = {
    "check_untyped_defs": "mypy skips the body of a function that has no annotations",
    "disallow_untyped_defs": "a new function without annotations hides its result from every caller",
    "disallow_incomplete_defs": "a parameter without a type accepts any value",
    "disallow_any_generics": "a bare `dict` or `list` holds unchecked values",
    "strict_equality": "a comparison that can never be true is not reported",
    "warn_return_any": "a function can return an unchecked value under a precise type",
    "warn_unused_ignores": "old ignore comments stay and hide new errors",
}
LOOSENING_SETTINGS = {"ignore_errors", "ignore_missing_imports", "follow_imports", "exclude", "disable_error_code"}


def test_the_type_check_stays_strict_for_the_whole_package():
    config = PYPROJECT["tool"]["mypy"]
    assert config["files"] == ["src/cja_auto_sdr"], "mypy must check the whole package, not a part of it."
    for name, reason in REQUIRED_SETTINGS.items():
        assert config.get(name) is True, f"[tool.mypy] needs `{name} = true`. Without it, {reason}."
    loosened = LOOSENING_SETTINGS & config.keys()
    assert not loosened, (
        f"[tool.mypy] sets {sorted(loosened)} for all modules. That hides errors in code that nobody has looked at. "
        "Fix the error, or add one `# type: ignore[code]` with a reason at the line."
    )
    assert "ignore-without-code" in config["enable_error_code"], (
        "Keep `ignore-without-code` on. A bare `# type: ignore` hides every kind of error on its line."
    )


def test_only_named_libraries_may_miss_their_types():
    for override in PYPROJECT["tool"]["mypy"].get("overrides", []):
        modules = [override["module"]] if isinstance(override["module"], str) else override["module"]
        extra = override.keys() - {"module", "ignore_missing_imports"}
        assert not extra, f"The mypy override for {modules} sets {sorted(extra)}. Overrides may not loosen the check."
        for pattern in modules:
            root = pattern.split(".")[0]
            assert root not in {"*", "cja_auto_sdr", "cjapy"}, (
                f"The mypy override {pattern!r} is too wide. `ignore_missing_imports` makes every name of a missing "
                "module valid, so name only a library that ships no types."
            )
            used = any(
                (isinstance(node, ast.Import) and any(alias.name.split(".")[0] == root for alias in node.names))
                or (isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] == root)
                for path in SRC.rglob("*.py")
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            )
            assert used, f"src/ no longer imports {root}. Remove it from [[tool.mypy.overrides]] in pyproject.toml."

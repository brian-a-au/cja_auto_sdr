"""Check the built wheel and source package: their contents, and the behaviour of the installed tool.

Usage:
  python scripts/check_dist.py contents dist/*.whl dist/*.tar.gz
  python scripts/check_dist.py smoke /path/to/venv/bin/python

``contents`` compares each file list with what git tracks, so a forgotten module or data file, a test, a local
file or a secret in a package fails. There is no list of files to keep.

``smoke`` runs the installed tool the way a user does: from an empty folder outside the checkout, with a ``.env``
file, a ``config.json`` file or a profile. Tests in the checkout cannot see a tool that looks beside its own files
instead of in the working folder. The script uses only the standard library, and nothing goes to the network.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "cja_auto_sdr"
# Written by the build backend itself.
SDIST_EXTRA = {"PKG-INFO", ".gitignore"}
WHEEL_METADATA = {"METADATA", "WHEEL", "RECORD", "entry_points.txt", "licenses/LICENSE"}

CREDENTIALS = {
    "org_id": "0123456789ABCDEF01234567@AdobeOrg",
    "client_id": "0123456789abcdef0123456789abcdef",
    "secret": "p8e-not-a-real-secret",
    "scopes": "openid,AdobeID,read_organizations",
}


# The script runs without the package, so it cannot use core/json_io.py.
CONFIG_JSON = json.dumps(CREDENTIALS)  # noqa: TID251 - fixed text, no NaN


def _tracked(*paths: str) -> set[str]:
    listed = subprocess.run(
        ["git", "ls-files", "-z", *paths], cwd=ROOT, capture_output=True, encoding="utf-8", check=True
    )
    return {name for name in listed.stdout.split("\0") if name}


def _version() -> str:
    text = (ROOT / "src" / PACKAGE / "core" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if match is None:
        raise SystemExit("no __version__ in version.py")
    return match.group(1)


def _compare(where: str, found: set[str], expected: set[str]) -> list[str]:
    errors = [f"{where}: {name} is missing" for name in sorted(expected - found)]
    return errors + [f"{where}: {name} must not be in the package" for name in sorted(found - expected)]


def _entry_points(text: str) -> dict[str, str]:
    section = text.partition("[console_scripts]")[2].partition("\n[")[0]
    return {
        name.strip(): target.strip()
        for name, _, target in (line.partition("=") for line in section.splitlines())
        if target
    }


def check_wheel(path: Path) -> list[str]:
    """Return what is wrong with a wheel."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    info = f"{PACKAGE}-{_version()}.dist-info/"
    with zipfile.ZipFile(path) as archive:
        found = set(archive.namelist())
        expected = {name.removeprefix("src/") for name in _tracked(f"src/{PACKAGE}")}
        errors = _compare(path.name, found, expected | {info + name for name in WHEEL_METADATA})
        if info + "entry_points.txt" in found:
            entries = _entry_points(archive.read(info + "entry_points.txt").decode("utf-8"))
            if entries != project["scripts"]:
                errors.append(f"{path.name}: the commands are {entries}, but pyproject.toml has {project['scripts']}")
    return errors


def check_sdist(path: Path) -> list[str]:
    """Return what is wrong with a source package."""
    top = f"{PACKAGE}-{_version()}/"
    with tarfile.open(path, mode="r:gz") as archive:
        found = {member.name.removeprefix(top) for member in archive.getmembers() if not member.isdir()}
    expected = _tracked("src", "pyproject.toml", "README.md", "LICENSE") | SDIST_EXTRA
    return _compare(path.name, found, expected)


def check_contents(paths: list[Path]) -> list[str]:
    errors = []
    for path in paths:
        if path.suffix == ".whl":
            errors += check_wheel(path)
        elif path.name.endswith(".tar.gz"):
            errors += check_sdist(path)
        else:
            errors.append(f"{path}: not a wheel and not a source package")
    if {path.suffix for path in paths} != {".whl", ".gz"}:
        errors.append("give one wheel and one source package")
    return errors


# Imports every module, so an import that needs a development package or a missing file fails.
IMPORT_EVERYTHING = f"""
import importlib, pkgutil, sys, {PACKAGE}
assert "site-packages" in {PACKAGE}.__file__, "not the installed package: " + {PACKAGE}.__file__
for module in pkgutil.walk_packages({PACKAGE}.__path__, "{PACKAGE}."):
    if not module.name.endswith("__main__"):
        importlib.import_module(module.name)
"""


def check_installed(python: str) -> list[str]:
    """Return what is wrong with the installed tool."""
    errors: list[str] = []
    scripts = Path(python).parent
    with tempfile.TemporaryDirectory() as scratch:
        home = Path(scratch) / "home"
        profile = home / ".cja" / "orgs" / "client"
        profile.mkdir(parents=True)
        (profile / "config.json").write_text(CONFIG_JSON, encoding="utf-8")
        environment = {name: value for name, value in os.environ.items() if name.lower() not in CREDENTIALS}
        for name in ("PYTHONPATH", "CJA_HOME", "CJA_PROFILE"):
            environment.pop(name, None)
        environment |= {"HOME": str(home), "USERPROFILE": str(home)}

        def run(folder: Path, *command: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                command, cwd=folder, env=environment, capture_output=True, encoding="utf-8", timeout=300, check=False
            )

        empty = Path(scratch) / "empty"
        empty.mkdir()
        imported = run(empty, python, "-c", IMPORT_EVERYTHING)
        if imported.returncode:
            errors.append(f"a module cannot be imported:\n{imported.stderr}")
        for command in ("cja_auto_sdr", "cja-auto-sdr"):
            shown = run(empty, str(scripts / command), "--version")
            if shown.returncode or _version() not in shown.stdout:
                errors.append(f"{command} --version printed {shown.stdout!r}, expected {_version()}\n{shown.stderr}")

        dotenv = "".join(f"{name.upper()}={value}\n" for name, value in CREDENTIALS.items())
        cases: dict[str, tuple[dict[str, str], tuple[str, ...]]] = {
            "a .env file": ({".env": dotenv}, ()),
            "a config.json file": ({"config.json": CONFIG_JSON}, ()),
            "a profile": ({}, ("--profile", "client")),
        }
        for number, (source, (files, options)) in enumerate(cases.items()):
            folder = Path(scratch) / f"work{number}"
            folder.mkdir()
            for name, text in files.items():
                (folder / name).write_text(text, encoding="utf-8")
            result = run(folder, str(scripts / "cja_auto_sdr"), "--config-status", "--config-json", *options)
            if result.returncode or CREDENTIALS["org_id"] not in result.stdout:
                errors.append(
                    f"the installed tool does not find the credentials in {source} "
                    f"(exit {result.returncode}):\n{result.stdout}{result.stderr}"
                )
            if CREDENTIALS["secret"] in result.stdout + result.stderr:
                errors.append(f"--config-status prints the secret from {source}")
    return errors


def main(arguments: list[str]) -> int:
    match arguments:
        case ["contents", *paths] if paths:
            errors = check_contents([Path(path) for path in paths])
        case ["smoke", python]:
            errors = check_installed(os.path.abspath(python))
        case _:
            raise SystemExit("usage: check_dist.py contents WHEEL SDIST | check_dist.py smoke PYTHON")
    sys.stdout.write("\n".join(errors) + "\n" if errors else f"check_dist {arguments[0]}: OK\n")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

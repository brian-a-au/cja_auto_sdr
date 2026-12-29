"""Every command finds the same credential in the same place.

``SOURCES`` puts the credential in each place, ``*_shapes`` write it in many ways, and every lower
source holds another, complete credential. The tests look at the credential that reaches Adobe.
A command with a lookup of its own, or a source that is read by another parser, gives another
value than the rest and fails here.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import string
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from cja_auto_sdr.api.client import configure_cjapy
from cja_auto_sdr.core import credentials as lookup
from cja_auto_sdr.core.profiles import validate_profile_name
from tests.contract_harness import CREDENTIALS, DV_ID, MODES, CliResult, Mode, Workspace, _environment, run_cli

DECOY = {
    "org_id": "FFFFFFFFFFFFFFFFFFFFFFFF@AdobeOrg",
    "client_id": "f" * 32,
    "secret": "p8e-decoy-from-a-lower-source",
    "scopes": "openid,AdobeID,decoy",
}
UPPER = {name.upper(): name for name in CREDENTIALS}


# ---------------------------------------------------------------------------
# The ways to write a credential
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Shape:
    """One way to write a credential. ``good`` says whether the tool must use it or stop with an error."""

    name: str
    text: bytes
    good: bool = True


def _changed(change: Callable[[str], Any]) -> dict[str, Any]:
    return {name: change(value) for name, value in CREDENTIALS.items()}


def _json(values: Any) -> bytes:
    return json.dumps(values, indent=1).encode()


def _without(name: str) -> dict[str, Any]:
    return {key: value for key, value in CREDENTIALS.items() if key != name}


def _value_shapes() -> list[Shape]:
    """The shapes that only change the values, so that they fit the environment too."""
    return [
        Shape("complete", _json(CREDENTIALS)),
        *(Shape(f"no {name}", _json(_without(name)), good=False) for name in CREDENTIALS),
        *(Shape(f"{name} is blank", _json(_without(name) | {name: "  "}), good=False) for name in CREDENTIALS),
        Shape("spaces around the values", _json(_changed(lambda value: f"  {value}\n"))),
        Shape("quotes in the values", _json(_changed(lambda value: f'"{value}"'))),
        Shape("single quotes in the values", _json(_changed(lambda value: f"'{value}'"))),
        Shape("scopes with spaces", _json(CREDENTIALS | {"scopes": CREDENTIALS["scopes"].replace(",", ", ")})),
    ]


def _json_shapes() -> list[Shape]:
    plain = _json(CREDENTIALS)
    return [
        *_value_shapes(),
        *(Shape(f"{name} is null", _json(_without(name) | {name: None}), good=False) for name in CREDENTIALS),
        Shape("secret as a list", _json(CREDENTIALS | {"secret": [CREDENTIALS["secret"]]})),
        Shape("scopes as a list", _json(CREDENTIALS | {"scopes": CREDENTIALS["scopes"].split(",")})),
        Shape("an unknown key", _json(CREDENTIALS | {"tech_acct": "x"})),
        Shape("Windows line ends", plain.replace(b"\n", b"\r\n")),
        Shape("byte order mark", b"\xef\xbb\xbf" + plain, good=False),
        Shape("not UTF-8", plain.replace(b"{", b'{"note": "\xff",', 1), good=False),
        Shape("not JSON", plain[:-3], good=False),
        Shape("a list", _json([CREDENTIALS]), good=False),
        Shape("empty", b"", good=False),
    ]


def _lines(form: str, names: dict[str, str] = CREDENTIALS) -> bytes:
    return "".join(form.format(name=name.upper(), value=value) + "\n" for name, value in names.items()).encode()


def _dotenv_shapes() -> list[Shape]:
    plain = _lines("{name}={value}")
    return [
        Shape("complete", plain),
        *(Shape(f"no {name}", _lines("{name}={value}", _without(name)), good=False) for name in CREDENTIALS),
        *(
            Shape(f"{name} is blank", _lines("{name}={value}", _without(name) | {name: ""}), good=False)
            for name in CREDENTIALS
        ),
        Shape("double quotes", _lines('{name}="{value}"')),
        Shape("single quotes", _lines("{name}='{value}'")),
        Shape("spaces around the equals sign", _lines("  {name} = {value}  ")),
        Shape("spaces in the quotes", _lines('{name}=" {value} "')),
        Shape("export in front", _lines("export {name}={value}")),
        Shape("comments", b"# first\n\n" + _lines("{name}={value} # note\n# {name}=old")),
        Shape("comment after quotes", _lines('{name}="{value}" # note')),
        Shape("escaped line end", _lines('{name}="{value}\\n"')),
        Shape("Windows line ends", plain.replace(b"\n", b"\r\n")),
        Shape("byte order mark", b"\xef\xbb\xbf" + plain),
        Shape("other variables", b"PATH_X=/tmp\n" + plain + b"NAME\n"),
        Shape("a name twice", b"SECRET=old\n" + plain),
    ]


# ---------------------------------------------------------------------------
# The places for a credential
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """One place for a credential. ``put`` writes it and returns the options and the variables of the run."""

    kind: str
    """The name of the source in ``--show-config --format json``."""
    put: Callable[[Workspace, bytes], tuple[list[str], dict[str, str]]]
    shapes: tuple[Shape, ...]


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(0o600)


def _in_profile(workspace: Workspace, content: bytes) -> None:
    folder = workspace.home / ".cja" / "orgs" / "given"
    _write(folder / "config.json", content)
    # A profile is its config.json. Blank values in a file beside it must not replace anything.
    _write(folder / ".env", _lines("{name}=", CREDENTIALS))


def _by_flag_profile(workspace: Workspace, content: bytes) -> tuple[list[str], dict[str, str]]:
    _in_profile(workspace, content)
    return ["--profile", "given"], {}


def _by_flag_config(workspace: Workspace, content: bytes) -> tuple[list[str], dict[str, str]]:
    _write(workspace.root / "given.json", content)
    return ["--config-file", "given.json"], {}


def _by_profile_variable(workspace: Workspace, content: bytes) -> tuple[list[str], dict[str, str]]:
    _in_profile(workspace, content)
    return [], {"CJA_PROFILE": "given"}


def _by_environment(_workspace: Workspace, content: bytes) -> tuple[list[str], dict[str, str]]:
    return [], {name.upper(): value for name, value in json.loads(content).items()}


def _by_dotenv(workspace: Workspace, content: bytes) -> tuple[list[str], dict[str, str]]:
    _write(workspace.root / ".env", content)
    return [], {}


def _by_default_config(workspace: Workspace, content: bytes) -> tuple[list[str], dict[str, str]]:
    _write(workspace.root / "config.json", content)
    return [], {}


SOURCES = (
    Source("flag_profile", _by_flag_profile, tuple(_json_shapes())),
    Source("flag_config", _by_flag_config, tuple(_json_shapes())),
    Source("profile_variable", _by_profile_variable, tuple(_json_shapes())),
    Source("environment", _by_environment, tuple(_value_shapes())),
    Source("dotenv", _by_dotenv, tuple(_dotenv_shapes())),
    Source("default_config", _by_default_config, tuple(_json_shapes())),
)
"""Highest first, in the order of the documented lookup."""


def _workspace(tmp_path: Path, source: Source, *, alone: bool = False) -> tuple[Workspace, dict[str, str]]:
    """A folder in which every source below ``source`` holds the decoy, or none with ``alone``.

    Returns the folder and the variables to set.
    """
    workspace = Workspace.create(tmp_path)
    (workspace.root / "config.json").unlink()
    env: dict[str, str] = {}
    below = [] if alone else [other.kind for other in SOURCES[SOURCES.index(source) + 1 :]]
    if "environment" in below:
        env = {name.upper(): value for name, value in DECOY.items()}
    if "dotenv" in below:
        _write(workspace.root / ".env", _lines("{name}={value}", DECOY))
    if "default_config" in below:
        _write(workspace.root / "config.json", _json(DECOY))
    return workspace, env


# ---------------------------------------------------------------------------
# The commands
# ---------------------------------------------------------------------------

NETWORK_MODES = {
    mode.name: mode
    for mode in MODES
    if mode.network and not mode.subprocess_only and "--profile-test" not in mode.argv and "notion" not in mode.name
}
"""Every mode that signs in to Adobe with the credential of the run."""


def _problems_of_run(result: CliResult, good: bool, *, mode: str = "") -> Iterator[str]:
    """Compare the credential that Adobe got with the one in the source."""
    used = [one | {"scopes": re.sub(r"[\s,]+", ",", one["scopes"])} for one in result.credentials]
    if result.escaped is not None:
        yield f"it ends with a traceback: {result.escaped!r}"
    if good:
        if used != [CREDENTIALS]:
            yield f"Adobe got {used} and not the credential of the source"
        if result.exit_code != (2 if mode == "diff" else 0):
            yield f"exit code {result.exit_code} with a usable credential"
    else:
        if used or result.requests:
            yield f"Adobe got {used}, although the source is not usable"
        if result.exit_code == 0:
            yield "exit code 0, although the source is not usable"


def _problems_of_checks(run: Callable[[list[str]], CliResult], source: Source, good: bool) -> Iterator[str]:
    """Compare the offline commands with what a run does."""
    shown = run(["--show-config", "--format", "json"])
    report = json.loads(shown.stdout)
    if report["ok"] is not good or (shown.exit_code == 0) is not good:
        yield f"--show-config says ok={report['ok']}, exit code {shown.exit_code}"
    elif not good and not report["problems"]:
        yield "--show-config names no problem"
    elif good and report["source"]["kind"] != source.kind:
        yield f"--show-config names the source {report['source']['kind']}"
    elif good and report["credential"]["org_id"] != CREDENTIALS["org_id"]:
        yield "--show-config shows the credential of another source"
    status = run(["--config-json"])
    data = json.loads(status.stdout or status.stderr)
    if bool(data.get("valid")) is not good or (status.exit_code == 0) is not good:
        yield f"--config-json says valid={data.get('valid')}, exit code {status.exit_code}"
    elif good and data["credentials"]["org_id"]["value"] != CREDENTIALS["org_id"]:
        yield "--config-json shows the credential of another source"
    if (run(["--config-status"]).exit_code == 0) is not good:
        yield "--config-status has the other result"


def _codes(result: CliResult) -> frozenset[str]:
    """The codes of the notices and warnings about the credential that the user sees."""
    if "--show-config" in result.argv:
        report = json.loads(result.stdout)
        return frozenset(entry["code"] for entry in [*report["notices"], *report["warnings"]])
    return frozenset(re.findall(r"^(?:Notice|Warning) \[([a-z_]+)\]", result.stderr, re.MULTILINE))


def _argv(mode: Mode, tmp_path: Path) -> list[str]:
    """The arguments of a mode. Its input files come from a folder with a plain credential."""
    folder = tmp_path / "inputs"
    prepared = Workspace(folder / "work", folder / "contract_home") if folder.exists() else Workspace.create(folder)
    return prepared.expand(mode.argv)


def test_the_sources_are_those_of_the_lookup():
    """A new source of the lookup needs an entry in SOURCES."""
    text = Path(lookup.__file__).read_text(encoding="utf-8")
    kinds = set(re.findall(r"_source_entry\(\s*\"([a-z_]+)\"", text)) | {"flag_profile", "profile_variable"}
    assert kinds == {source.kind for source in SOURCES}


@pytest.mark.parametrize("source", SOURCES, ids=lambda source: source.kind)
def test_every_command_reads_each_form_of_the_credential(source, tmp_path):
    """Each form goes through the offline checks, --validate-config and one more command, in turn."""
    wrong = []
    others = itertools.cycle(name for name in NETWORK_MODES if name != "validate_config")
    for number, shape in enumerate(source.shapes):
        workspace, env = _workspace(tmp_path / str(number), source)
        options, variables = source.put(workspace, shape.text)

        codes: dict[frozenset[str], list[str]] = {}

        def run(argv: list[str], *, here=workspace, options=options, env=env | variables, codes=codes) -> CliResult:
            result = run_cli([*argv, *options], here, env=env)
            codes.setdefault(_codes(result), []).append(argv[0])
            return result

        found = list(_problems_of_checks(run, source, shape.good))
        for name in ("validate_config", next(others)):
            result = run(_argv(NETWORK_MODES[name], tmp_path))
            found += [f"{name}: {problem}" for problem in _problems_of_run(result, shape.good, mode=name)]
        if shape.good and len(codes) > 1:
            found.append(f"the commands do not print the same warnings: {codes}")
        wrong += [f"{shape.name}: {problem}" for problem in found]
    assert not wrong, (
        f"The credential in the source {source.kind} is not read the same way by every command. Use "
        "lookup_credential() from core/credentials.py for the lookup, and no parser or check of your own.\n"
        + "\n".join(wrong)
    )


@pytest.mark.parametrize("source", SOURCES, ids=lambda source: source.kind)
def test_no_command_has_a_lookup_of_its_own(source, tmp_path):
    """Every mode that calls Adobe uses the source, and stops when one field is missing there."""
    wrong = []
    for good, alone in ((True, False), (True, True), (False, False)):
        content = next(shape.text for shape in source.shapes if shape.name == ("complete" if good else "no secret"))
        workspace, env = _workspace(tmp_path / f"{good}_{alone}", source, alone=alone)
        options, variables = source.put(workspace, content)
        for name, mode in NETWORK_MODES.items():
            result = run_cli([*_argv(mode, tmp_path), *options], workspace, env=env | variables)
            where = f"{name}, no other source" if alone else name
            wrong += [f"{where}: {problem}" for problem in _problems_of_run(result, good, mode=name)]
    assert not wrong, (
        f"With a credential in the source {source.kind}, these modes do something else than the lookup says. "
        "Start the API client with initialize_cja(), which uses lookup_credential().\n" + "\n".join(wrong)
    )


ODD_VALUES = {
    "org_id": (CREDENTIALS["org_id"].removesuffix("@AdobeOrg"), False),
    "client_id": ("0123", False),
    "secret": ("abc", False),
    "scopes": ("openid", True),
}
"""Field -> a value with a form that Adobe does not give out, and whether --profile-import takes it."""


@pytest.mark.parametrize("field", ODD_VALUES)
def test_an_odd_value_is_judged_the_same_way_everywhere(field, tmp_path):
    """The source does not matter, and a check before the run gives the answer of the run."""
    value, importable = ODD_VALUES[field]
    content = CREDENTIALS | {field: value}
    accepted: dict[bool, list[str]] = {}
    commands = {
        "run": ["--list-dataviews"],
        "check": ["--config-json"],
        "status": ["--config-status"],
        "validate": ["--validate-config"],
    }
    for source in SOURCES:
        workspace, env = _workspace(tmp_path / source.kind, source, alone=True)
        text = _lines("{name}={value}", content) if source.kind == "dotenv" else _json(content)
        options, variables = source.put(workspace, text)
        for name, argv in commands.items():
            result = run_cli([*argv, *options], workspace, env=env | variables)
            accepted.setdefault(result.exit_code == 0, []).append(f"{source.kind} {name}")
    assert len(accepted) == 1, (
        f"{field}={value!r} is accepted in some places and refused in others. Judge the form of a value in one "
        f"function that every source and command calls.\naccepted: {accepted[True]}\nrefused: {accepted[False]}"
    )
    # An import writes a new profile, so a likely typing error stops it before it is saved.
    for file_name, text in (("odd.json", _json(content)), ("odd.env", _lines("{name}={value}", content))):
        workspace = Workspace.create(tmp_path / file_name)
        _write(workspace.root / file_name, text)
        done = run_cli(["--profile-import", "made", file_name], workspace)
        written = (workspace.home / ".cja" / "orgs" / "made" / "config.json").exists()
        assert (done.exit_code == 0, written) == (importable, importable), done.describe()
        if not importable:
            shown = (done.stdout + done.stderr).lower()
            assert field in shown, f"No message names {field}.\n{done.describe()}"


@pytest.mark.parametrize("option", ["--config-file", "--profile"])
def test_a_source_that_does_not_exist_is_named(option, tmp_path):
    """The user gave the name, so no other source is used, and the message says which name is wrong."""
    wrong = []
    for (name, mode), alone in itertools.product(NETWORK_MODES.items(), (False, True)):
        workspace, env = _workspace(tmp_path / f"{name}_{alone}", SOURCES[0], alone=alone)
        result = run_cli([*_argv(mode, tmp_path), option, "not_there"], workspace, env=env)
        where = f"{name}, no other source" if alone else name
        wrong += [f"{where}: {problem}" for problem in _problems_of_run(result, good=False)]
        if "not_there" not in result.stdout + result.stderr:
            wrong.append(f"{where}: no message names it")
    assert not wrong, f"With {option} not_there:\n" + "\n".join(wrong)


@pytest.mark.parametrize(
    "content", [b"\xff\xfe\x00", b"SECRET='open\n", b"\0=\n"], ids=["not UTF-8", "open quote", "NUL"]
)
def test_a_damaged_dotenv_stops_no_command_with_a_traceback(content, tmp_path):
    """Every command that looks for a setting opens the .env file of the folder, also for Notion."""
    workspace = Workspace.create(tmp_path)
    _write(workspace.root / ".env", content)
    wrong = []
    for mode in MODES:
        if not mode.subprocess_only:
            result = run_cli(_argv(mode, tmp_path), workspace)
            if result.escaped is not None or "Traceback" in result.stderr:
                wrong.append(f"{mode.name}: {result.escaped!r}")
    assert not wrong, "Read .env with the functions in core/credentials.py:\n" + "\n".join(wrong)


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------


IMPORT_DIFFERS = {
    ("source.json", "byte order mark"): (True, "the import writes a new file, so it can accept the mark"),
    ("source.env", "other variables"): (False, "a line with no equals sign stops the import and names the line"),
}
"""(file, shape) -> (does the import accept it, why that is not the answer of the lookup)."""


@pytest.mark.parametrize(
    ("file_name", "shapes"), [("source.env", _dotenv_shapes()), ("source.json", _json_shapes())], ids=["env", "json"]
)
def test_an_imported_file_gives_the_same_credential(file_name, shapes, tmp_path):
    """--profile-import reads a file as the lookup would, and --profile-test uses what it wrote."""
    wrong = []
    for number, shape in enumerate(shapes):
        workspace = Workspace.create(tmp_path / str(number))
        _write(workspace.root / file_name, shape.text)
        done = run_cli(["--profile-import", "made", file_name], workspace)
        written = (workspace.home / ".cja" / "orgs" / "made" / "config.json").exists()
        good, _reason = IMPORT_DIFFERS.get((file_name, shape.name), (shape.good, ""))
        if done.escaped is not None or (done.exit_code == 0) is not good or written is not good:
            wrong.append(f"{shape.name}: exit code {done.exit_code}, profile written: {written}, {done.escaped!r}")
        elif good:
            tested = run_cli(["--profile-test", "made"], workspace)
            wrong += [f"{shape.name}: --profile-test: {text}" for text in _problems_of_run(tested, good=True)]
    known = {(file_name, shape.name) for shape in shapes}
    stale = {key for key, (good, _) in IMPORT_DIFFERS.items() if key[0] == file_name} - known
    assert not stale, f"IMPORT_DIFFERS names shapes that do not exist: {stale}"
    assert not wrong, "--profile-import reads these files in another way than the lookup:\n" + "\n".join(wrong)


PROFILE_NAMES = {
    "given": True,
    " given ": True,
    "given\n": True,
    "../given": False,
    "given/x": False,
    "missing": False,
    "gi ven": False,
}


def test_every_option_reads_a_profile_name_the_same_way(tmp_path):
    """A name with spaces around it, or one that is not allowed, has one meaning."""
    commands: dict[str, Callable[[str], tuple[list[str], dict[str, str]]]] = {
        "--profile": lambda name: (["--list-dataviews", "--profile", name], {}),
        "CJA_PROFILE": lambda name: (["--list-dataviews"], {"CJA_PROFILE": name}),
        "--profile-test": lambda name: (["--profile-test", name], {}),
        "--profile-show": lambda name: (["--profile-show", name], {}),
    }
    workspace = Workspace.create(tmp_path)
    (workspace.root / "config.json").unlink()
    _in_profile(workspace, _json(CREDENTIALS))
    wrong = []
    for name, good in PROFILE_NAMES.items():
        for option, command in commands.items():
            argv, env = command(name)
            result = run_cli(argv, workspace, env=env)
            if result.escaped is not None or (result.exit_code == 0) is not good:
                wrong.append(f"{option} {name!r}: exit code {result.exit_code}, {result.escaped!r}")
    assert not wrong, "These options read a profile name in their own way:\n" + "\n".join(wrong)


def test_a_profile_name_is_a_plain_folder_name():
    """No blank, line end, path separator or control character, at any place in the name."""
    odd = [*string.whitespace, *"/\\:*?\"'<>|$~", "\0", "\x1b", "\u2028", "\x85"]
    allowed = {repr(name) for one in odd for name in (one, f"{one}ab", f"a{one}b", f"ab{one}") if _is_name(name)}
    assert not allowed, f"validate_profile_name() allows {allowed}. Use re.fullmatch(), because $ allows a line end."
    assert all(_is_name(name) for name in ("a", "client-a", "Client_1.prod"))


def _is_name(text: str) -> bool:
    return validate_profile_name(text)[0]


# ---------------------------------------------------------------------------
# What the lookup leaves behind
# ---------------------------------------------------------------------------


def test_an_unknown_key_is_named_in_the_log(tmp_path):
    """A typo in a key is hard to find when the tool drops the key without a word."""
    workspace = Workspace.create(tmp_path)
    _write(workspace.root / "config.json", _json(CREDENTIALS | {"organisation_id": "x"}))
    result = run_cli([DV_ID, "--log-level", "DEBUG"], workspace)
    logs = "".join(path.read_text(encoding="utf-8") for path in result.written.values() if path.suffix == ".log")
    assert "organisation_id" in result.stderr + logs, result.describe()


SETTINGS = {
    "LOG_LEVEL": "DEBUG",
    "LOG_FORMAT": "json",
    "OUTPUT_DIR": "from_variable",
    "CJA_PROFILE": "given",
}
"""Variables that are no credential, with a value that changes a run."""


def _effect(result: CliResult) -> object:
    """What a variable of SETTINGS changes: the credential, the folders, and the form and level of the log."""
    logs = "".join(path.read_text(encoding="utf-8") for path in result.written.values() if path.suffix == ".log")
    folders = sorted({str(Path(name).parent) for name in result.written})
    return result.exit_code, result.credentials, folders, "DEBUG" in logs, logs.startswith("{")


def _library_credential(workspace: Workspace, env: dict[str, str]) -> dict[str, str] | None:
    """The credential that a caller of the library gets when it names no profile."""
    with patch.dict(os.environ, _environment(workspace, env), clear=True), contextlib.chdir(workspace.root):
        return configure_cjapy()[2]


def test_the_example_dotenv_file_tells_the_truth(tmp_path):
    """A line ``NAME=value`` in .env.example, also in a comment, says that the tool reads NAME from .env."""
    text = (Path(__file__).parents[1] / ".env.example").read_text(encoding="utf-8")
    offered = set(re.findall(r"^(?:# *)?([A-Z_]+)=", text, re.MULTILINE))
    named = set(re.findall(r"\b[A-Z]+(?:_[A-Z]+)+\b", text))
    wrong = []
    for name, value in SETTINGS.items():
        seen = {}
        for place in ("nowhere", "environment", ".env"):
            workspace = Workspace.create(tmp_path / f"{name}_{place}")
            _in_profile(workspace, _json(DECOY))
            if place == ".env":
                _write(workspace.root / ".env", f"{name}={value}\n".encode())
            env = {name: value} if place == "environment" else {}
            result = run_cli([DV_ID, "--format", "json"], workspace, env=env)
            seen[place] = _effect(result)
            library = _library_credential(workspace, env)
            if result.credentials != [{key: value for key, value in (library or {}).items() if key != "sandbox"}]:
                wrong.append(f"{name} from {place}: configure_cjapy() uses another credential than the command line")
        if seen["environment"] == seen["nowhere"]:
            wrong.append(f"{name}={value} in the environment changes nothing that _effect() can see")
        if name in offered and seen[".env"] != seen["environment"]:
            wrong.append(f"{name} is offered as a line, but only the environment sets it")
        if name not in offered and seen[".env"] != seen["nowhere"]:
            wrong.append(f"{name} works in .env, but the file does not offer it")
        if name not in named:
            wrong.append(f"{name} is not named, so a user does not know whether it works in .env")
    assert not wrong, f"Correct .env.example, or the place where the tool reads the variable: {wrong}"


def test_dotenv_never_reaches_the_environment(tmp_path):
    """The values of .env stay in the lookup. A child process and a later run in this process do not see them."""
    workspace = Workspace.create(tmp_path)
    _write(workspace.root / ".env", _dotenv_shapes()[0].text + b"CONTRACT_CANARY=1\n")
    added: set[str] = set()

    class Look:
        def start(self) -> None:
            self.before = set(os.environ)

        def stop(self) -> None:
            added.update(set(os.environ) - self.before)

    run_cli(["--list-dataviews"], workspace, patches=[Look])
    assert not added & {*UPPER, "CONTRACT_CANARY"}, f"The run put values of .env into the environment: {sorted(added)}"

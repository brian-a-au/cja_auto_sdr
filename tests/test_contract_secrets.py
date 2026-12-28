"""The secret and the access token never leave the credential files.

Each mode runs with full logging, once healthy and once for each way in which an error text can
carry the credential. Then every place that a run can write to is searched: the terminal, the
log, the output files, the state in the home folder, and the files that were deleted again.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import stat
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from cja_auto_sdr.core.credential_notices import mask_client_id
from tests.contract_harness import (
    ACCESS_TOKEN,
    CREDENTIALS,
    DV_ID,
    DV_ID_2,
    MODES,
    FakeOrg,
    Workspace,
    healthy_org,
    run_cli,
)

SECRETS = {"secret": CREDENTIALS["secret"], "access token": ACCESS_TOKEN}
FULL_CLIENT_ID = {"full client ID": CREDENTIALS["client_id"]}

ECHO = (
    f"POST failed, headers={{'Authorization': 'Bearer {ACCESS_TOKEN}'}}, "
    f"data={{'client_id': 'x', 'client_secret': '{CREDENTIALS['secret']}'}}, "
    f"url=https://example.test/token?client_secret={CREDENTIALS['secret']}&access_token={ACCESS_TOKEN}"
)
"""An error text of an HTTP library that quotes the request."""

API = r"^(?!/ims/)"
"""Every request except the sign-in."""

FAULTS: dict[str, Callable[[FakeOrg], FakeOrg]] = {
    "healthy": lambda org: org,
    "error quotes the request": lambda org: org.fail(API, **{"raise": "ConnectionError", "text": ECHO}),
    "answer quotes the request": lambda org: org.fail(API, status=500, body={"errorCode": "x", "message": ECHO}),
    "sign-in quotes the request": lambda org: org.fail(
        r"/ims/token", status=400, body={"error": "invalid_client", "error_description": ECHO}
    ),
}
RUNS = [
    (fault, mode)
    for fault in FAULTS
    for mode in MODES
    if not mode.subprocess_only and (mode.network or fault == "healthy")
]
NO_WAIT = {"MAX_RETRIES": "1", "RETRY_BASE_DELAY": "0", "RETRY_MAX_DELAY": "0"}


@pytest.fixture
def deleted(monkeypatch) -> dict[str, bytes]:
    """The content of each file that a run deletes, e.g. a temporary file."""
    contents: dict[str, bytes] = {}
    for name in ("unlink", "remove"):
        real = getattr(os, name)

        def delete(path: Any, *args: Any, real=real, **kwargs: Any) -> None:
            if not kwargs and os.path.isfile(path) and not os.path.islink(path):
                contents[os.fspath(path)] = Path(path).read_bytes()
            real(path, *args, **kwargs)

        monkeypatch.setattr(os, name, delete)
    return contents


def _files(workspace: Workspace) -> Iterator[Path]:
    for folder in (workspace.root, workspace.home):
        yield from (path for path in folder.rglob("*") if path.is_file())


def _is_credential_file(path: Path, workspace: Workspace) -> bool:
    return path.is_relative_to(workspace.home / ".cja" / "orgs") or path == workspace.root / "config.json"


@pytest.mark.parametrize("log_format", ["text", "json"])
@pytest.mark.parametrize("fault", FAULTS)
def test_no_output_holds_a_credential(fault, log_format, deleted, tmp_path):
    wrong = []
    for number, mode in enumerate(mode for name, mode in RUNS if name == fault):
        workspace = Workspace.create(tmp_path / str(number))
        argv = [*workspace.expand(mode.argv), "--log-level", "DEBUG", "--log-format", log_format]
        if "--batch" in argv:
            # The harness runs the workers as threads. Two of them would replace the log handlers of each other,
            # which two processes cannot do.
            argv += ["--workers", "1"]
        deleted.clear()
        result = run_cli(argv, workspace, org=FAULTS[fault](healthy_org()), env=NO_WAIT)
        places = {"stdout": result.stdout, "stderr": result.stderr}
        places |= {
            str(path.relative_to(tmp_path)): path.read_bytes().decode("utf-8", "replace")
            for path in _files(workspace)
            if not _is_credential_file(path, workspace)
        }
        places |= {f"deleted {path}": content.decode("utf-8", "replace") for path, content in deleted.items()}
        for place, text in places.items():
            looked_for = SECRETS | FULL_CLIENT_ID if place != "stdout" or "--sample-config" not in argv else SECRETS
            wrong += [f"{mode.name}: {name} in {place}" for name, value in looked_for.items() if value in text]
    assert not wrong, (
        "A credential left the credential files. Pass text through redact_text() from core/logging.py, show a client ID "
        "with mask_client_id(), and hand credentials to cjapy in memory and not in a file:\n" + "\n".join(wrong)
    )


def test_the_masked_values_say_little():
    """A mask must not show a part of the secret, and only a few characters of the client ID."""
    masked = mask_client_id(CREDENTIALS["client_id"])
    assert sum(1 for char in masked if char != "*") <= 8


ODD_CREDENTIALS = {
    "usual lengths": {"client_id": "zq7xv9kw3jr5mt1bh8cy2dg6fn4pl0sw", "secret": "Vx8Lk3Rq9Tz2Hw7Nc5Jd1Mf6"},
    "client ID too short": {"client_id": "zq7xv9kw3j", "secret": "Vx8Lk3Rq9Tz2Hw7Nc5Jd1Mf6"},
    "secret too short": {"client_id": "zq7xv9kw3jr5mt1bh8cy2dg6fn4pl0sw", "secret": "Vx8Lk3Rq"},
}
"""Values with no word in them, so that a part of them in an output is no accident."""


def _parts(text: str, length: int) -> set[str]:
    return {text[start : start + length] for start in range(len(text) - length + 1)}


def test_no_part_of_a_credential_is_shown(tmp_path):
    """No 4 characters of the secret in a row, and no 5 of the client ID. A short value is not quoted either."""
    wrong = []
    number = itertools.count()
    for name, values in ODD_CREDENTIALS.items():
        parts = {part: "secret" for part in _parts(values["secret"], 4)}
        parts |= {part: "client ID" for part in _parts(values["client_id"], 5)}
        for mode in (mode for fault, mode in RUNS if fault == "healthy"):
            if name != "usual lengths" and not re.search("config|profile", " ".join(mode.argv)):
                continue
            workspace = Workspace.create(tmp_path / str(next(number)))
            argv = workspace.expand(mode.argv)
            for path in [workspace.root / "config.json", *workspace.home.rglob("config.json")]:
                if path.exists():
                    path.write_text(json.dumps(CREDENTIALS | values), encoding="utf-8")
            result = run_cli(argv, workspace)
            shown = {kind for part, kind in parts.items() if part in result.stdout + result.stderr}
            wrong += [f"{name}, {mode.name}: a part of the {kind}" for kind in sorted(shown)]
    assert not wrong, (
        "Show a secret as HIDDEN_VALUE_DISPLAY and a client ID with mask_client_id(), and give only the length of a "
        "value that is too short:\n" + "\n".join(wrong)
    )


STATE_RUNS = [
    *(mode.argv for fault, mode in RUNS if fault == "healthy"),
    ("--org-report", "--use-cache"),
    ("--diff", DV_ID, DV_ID_2, "--auto-snapshot"),
]
"""Every mode, and the options that make the tool keep state."""


def _is_state(path: Path, workspace: Workspace) -> bool:
    """Files in the home folder, and data view snapshots in any folder."""
    return path.is_relative_to(workspace.home) or b'"snapshot_version"' in path.read_bytes()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no file modes")
def test_state_and_credentials_are_private(tmp_path):
    """With the usual umask, nobody else can read a stored credential, a cache or a snapshot, or list the profiles."""
    old = os.umask(0o022)
    try:
        wrong, kept = [], 0
        for number, argv in enumerate(STATE_RUNS):
            workspace = Workspace.create(tmp_path / str(number))
            prepared = workspace.expand(argv)
            before = set(tmp_path.rglob("*"))
            run_cli(prepared, workspace)
            new = set(tmp_path.rglob("*")) - before
            private = [path for path in new if path.is_file() and _is_state(path, workspace)]
            private += [path for path in new if path.is_dir() and path.is_relative_to(workspace.home / ".cja")]
            kept += len(private)
            wrong += [
                f"{' '.join(argv)}: {path.relative_to(tmp_path)} has mode {stat.S_IMODE(path.stat().st_mode):04o}"
                for path in private
                if path.stat().st_mode & 0o077
            ]
    finally:
        os.umask(old)
    assert kept > 5, "The runs left almost no state. Look at STATE_RUNS."
    assert not wrong, "Other users can read this state. Use write_json_atomic() and make_private_dirs():\n" + "\n".join(
        wrong
    )

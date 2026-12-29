"""Checks of the contract harness itself: it covers every run mode, and its fake API behaves like the real one."""

from __future__ import annotations

import os
import subprocess

import dotenv
import pytest

from cja_auto_sdr.generator import RunMode
from tests.contract_harness import (
    DV_ID,
    MODES,
    FakeAdobe,
    Workspace,
    data_view,
    healthy_org,
    mode_ids,
    run_cli,
    run_cli_subprocess,
)
from tests.logging_isolation import snapshot_logging_state


def test_every_run_mode_has_a_command_line():
    """A new run mode is only covered by the contract tests when MODES has a command line for it."""
    missing = {mode.value for mode in RunMode} - {mode.run_mode for mode in MODES}
    unknown = {mode.run_mode for mode in MODES} - {mode.value for mode in RunMode}
    assert not missing, f"Add a Mode to MODES in tests/contract_harness.py for: {sorted(missing)}"
    assert not unknown, f"MODES names run modes that the CLI does not have: {sorted(unknown)}"


@pytest.mark.parametrize("mode", MODES, ids=mode_ids(MODES))
def test_mode_is_classified_as_declared(mode, tmp_path):
    """The command line of each entry really selects the run mode that the entry names."""
    from cja_auto_sdr.cli.parser import parse_arguments
    from cja_auto_sdr.generator import _infer_run_mode_enum

    argv = [argument if not argument.startswith("{") else "file.json" for argument in mode.argv]
    assert _infer_run_mode_enum(parse_arguments(argv, enable_autocomplete=False)).value == mode.run_mode


def test_fake_listing_pages_like_the_real_api():
    """The real API answers one page with ``lastPage``. cjapy looks for ``last``, so it sees only page one."""
    org = healthy_org()
    org.data_views = [data_view(f"dv_{number}", f"View {number}") for number in range(150)]
    fake = FakeAdobe(org)
    first = fake.request("GET", "https://cja.adobe.io/data/dataviews", {"limit": 100, "page": 0}).json()
    assert (len(first["content"]), first["lastPage"], first["totalElements"]) == (100, False, 150)
    assert "last" not in first


def test_run_cli_reports_exit_code_streams_and_files(tmp_path):
    result = run_cli((DV_ID, "--format", "json", "--output", "out.json"), Workspace.create(tmp_path))
    assert result.exit_code == 0, result.describe()
    assert "out.json" in result.written
    assert ("GET", f"/data/dataviews/{DV_ID}") in result.requests


def test_run_cli_subprocess_uses_the_fake_api(tmp_path):
    workspace = Workspace.create(tmp_path)
    result = run_cli_subprocess(("--list-dataviews", "--format", "json", "--output", "-"), workspace)
    assert result.exit_code == 0, result.describe()
    assert DV_ID in result.stdout


def test_run_cli_looks_like_a_process_of_its_own(tmp_path):
    """``find_dotenv()`` starts at the source file for a user. In pytest-xdist and with a tracer it would not."""
    workspace = Workspace.create(tmp_path)
    (workspace.root / ".env").write_text("ORG_ID=x\n", encoding="utf-8")
    found = []

    class Look:
        def start(self) -> None:
            found.append(dotenv.find_dotenv())

        def stop(self) -> None:
            pass

    run_cli(["--exit-codes"], workspace, patches=[Look])
    assert len(found) == 1
    assert found != [str(workspace.root / ".env")], "A guard for the lookup of .env proves nothing when this happens."


def test_git_does_not_work_on_after_a_command(tmp_path):
    """Its background maintenance creates and deletes files while a test looks at the folder."""
    found = []

    class Look:
        def start(self) -> None:
            found.append(dict(os.environ))

        def stop(self) -> None:
            pass

    run_cli(["--exit-codes"], Workspace.create(tmp_path), patches=[Look])
    for environment in (dict(os.environ), *found):
        for name, value in (("gc.auto", "0"), ("maintenance.auto", "false")):
            shown = subprocess.run(
                ["git", "config", "--get", name], env=environment, capture_output=True, text=True, check=False
            )
            assert shown.stdout.strip() == value
    assert len(found) == 1


def test_a_run_leaves_the_logging_state_as_it_was(tmp_path):
    """A lab that a module shares is made before conftest.py saves the state, so a level that stays reaches other tests."""
    before = snapshot_logging_state()
    run_cli((DV_ID, "--quiet", "--log-level", "ERROR", "--format", "json"), Workspace.create(tmp_path))
    after = snapshot_logging_state()
    assert after.disable_level == before.disable_level
    changed = {name for name, state in before.loggers.items() if after.loggers[name] != state}
    assert not changed, f"The run changed the loggers {sorted(map(str, changed))}."
    levels = {name: state.level for name, state in after.loggers.items() if name not in before.loggers and state.level}
    assert not levels, f"The run left a level on the new loggers {levels}."

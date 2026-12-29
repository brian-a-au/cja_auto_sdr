"""A dry run deletes nothing, and its preview names the files that the same command deletes without ``--dry-run``."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from cja_auto_sdr.cli.option_scope import OPTION_COMMANDS
from tests.cli_lab import command_of
from tests.contract_harness import MODES, Workspace, mode_ids, run_cli

IN_PROCESS = [mode for mode in MODES if not mode.subprocess_only]
[PRUNE] = [mode for mode in IN_PROCESS if "--prune-snapshots" in mode.argv]
DIFFS = [mode for mode in IN_PROCESS if command_of(mode) in OPTION_COMMANDS["auto_snapshot"]]


def _workspace(folder: Path) -> Workspace:
    """A workspace with three data view snapshots and three org report snapshots, so each prune command has work."""
    workspace = Workspace.create(folder)
    workspace.make_snapshot_dir()
    # Only a report with a trend saves a snapshot of itself.
    run_cli(("--org-report", "--trending-window", "2", "--quiet"), workspace)
    [first] = (workspace.home / ".cja_auto_sdr" / "cache" / "org_report_snapshots").rglob("*.json")
    report = json.loads(first.read_text(encoding="utf-8"))
    for year in ("2024", "2025"):
        report["generated_at"] = year + report["generated_at"][4:]
        report["_snapshot_meta"] |= {"snapshot_id": year, "content_hash": year}
        first.with_name(f"{first.stem}_{year}.json").write_text(json.dumps(report), encoding="utf-8")
    return workspace


def _files(workspace: Workspace) -> set[Path]:
    # Files such as a lock come and go, so only the files that hold data count.
    return {path.resolve() for top in (workspace.root, workspace.home) for path in top.rglob("*.json")}


@pytest.mark.parametrize("mode", IN_PROCESS, ids=mode_ids(IN_PROCESS))
def test_no_command_deletes_a_file_in_a_dry_run(mode, tmp_path):
    workspace = _workspace(tmp_path)
    workspace.expand(mode.argv)
    before = _files(workspace)
    result = run_cli((*mode.argv, "--dry-run"), workspace)
    gone = sorted(str(path) for path in before - _files(workspace))
    assert not gone, f"Pass dry_run to the code that deletes, and list the files instead: {gone}\n{result.describe()}"


def test_the_preview_names_the_files_that_the_command_deletes(tmp_path):
    workspace = _workspace(tmp_path)
    before = _files(workspace)

    preview = json.loads(run_cli((*PRUNE.argv, "--dry-run", "--format", "json", "--output", "-"), workspace).stdout)
    table = run_cli((*PRUNE.argv, "--dry-run"), workspace)
    rows = run_cli((*PRUNE.argv, "--dry-run", "--format", "csv", "--output", "-"), workspace).stdout
    assert _files(workspace) == before
    assert "no effect" not in table.stderr

    deleted = json.loads(run_cli((*PRUNE.argv, "--format", "json", "--output", "-"), workspace).stdout)
    gone = before - _files(workspace)
    assert len(gone) == 2
    assert {Path(path).resolve() for path in preview["would_delete_files"]} == gone
    assert {Path(row["would_delete_filepath"]).resolve() for row in csv.DictReader(io.StringIO(rows))} == gone
    assert all(path.name in table.stdout for path in gone)
    assert "Dry run: no file was deleted" in table.stdout
    assert "Deleted files" not in table.stdout
    assert (preview["dry_run"], preview["would_delete_count"]) == (True, 2)
    assert (preview["deleted_count"], preview["deleted_files"]) == (0, [])
    assert {Path(path).resolve() for path in deleted["deleted_files"]} == gone
    assert "dry_run" not in deleted


@pytest.mark.parametrize("retention", [("--keep-last", "1"), ("--keep-since", "1d"), ("--auto-prune",)], ids=" ".join)
@pytest.mark.parametrize("mode", DIFFS, ids=mode_ids(DIFFS))
def test_a_diff_that_deletes_snapshots_rejects_a_dry_run(mode, retention, tmp_path):
    workspace = _workspace(tmp_path)
    argv = (*mode.argv, "--snapshot-dir", str(workspace.make_snapshot_dir()), "--auto-snapshot", *retention)
    workspace.expand(argv)
    before = _files(workspace)
    result = run_cli((*argv, "--dry-run"), workspace)
    assert result.exit_code == 1, result.describe()
    assert "--prune-snapshots --dry-run" in result.stderr
    assert not result.requests
    assert _files(workspace) == before


def test_every_command_with_a_retention_option_is_checked_here():
    """A new command that deletes snapshots needs a preview or must reject ``--dry-run``."""
    checked = {command_of(mode) for mode in (*DIFFS, PRUNE)}
    assert OPTION_COMMANDS["keep_last"] | OPTION_COMMANDS["keep_since"] | OPTION_COMMANDS["auto_prune"] == checked

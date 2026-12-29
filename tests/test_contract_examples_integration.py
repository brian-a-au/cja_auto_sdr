"""The example scripts work with the real CLI, and every file that they announce exists.

``tests/test_agent_workflows.py`` runs the scripts with a stub, which cannot show that a report was never written.
Here the ``uv`` of the scripts starts the real CLI with the fake API of ``tests/contract_harness.py``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.contract_harness import CREDENTIALS, DV_ID, Workspace, healthy_org, subprocess_environment

SCRIPTS = sorted(
    path
    for path in (Path(__file__).resolve().parent.parent / "examples" / "agent-workflows").glob("*.sh")
    if not path.name.startswith("_")
)
_ANNOUNCED = re.compile(r"(?:written|saved) to: (.+)$", re.MULTILINE)


@pytest.mark.skipif(sys.platform == "win32", reason="the examples are shell scripts")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda path: path.stem)
def test_every_announced_file_exists(script, tmp_path):
    """C052: onboard_dataview.sh said that it wrote the SDR to the report folder, and it wrote none."""
    workspace = Workspace.create(tmp_path)
    # The scripts go to the folder of their project, so the copy keeps every file in the workspace.
    examples = workspace.root / "examples" / script.parent.name
    shutil.copytree(script.parent, examples)
    programs = tmp_path / "bin"
    programs.mkdir()
    uv = programs / "uv"
    uv.write_text(f'#!/usr/bin/env bash\nshift 2\nexec "{sys.executable}" -m cja_auto_sdr "$@"\n', encoding="utf-8")
    uv.chmod(0o755)
    environment = subprocess_environment(
        workspace,
        healthy_org(),
        {
            **{name.upper(): value for name, value in CREDENTIALS.items()},
            "DATA_VIEW_ID": DV_ID,
            "REPORT_DIR": str(workspace.root / "reports"),
            "SNAPSHOT_DIR": str(workspace.root / "snapshots"),
        },
    )
    environment["PATH"] = f"{programs}{os.pathsep}{environment['PATH']}"
    done = subprocess.run(
        ["bash", str(examples / script.name)],
        cwd=workspace.root,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    output = f"exit {done.returncode}\n{done.stdout[-3000:]}\n{done.stderr[-3000:]}"
    assert done.returncode in (0, 2), output
    named = [Path(name.strip()) for name in _ANNOUNCED.findall(done.stdout)]
    assert named, f"The script announces no file.\n{output}"
    for path in named:
        found = [path] if path.is_file() else [item for item in path.rglob("*") if item.is_file() and item not in named]
        assert any(item.stat().st_size for item in found), f"The script says that it wrote {path}.\n{output}"

"""The example shell scripts, run with the real CLI and the fake API.

A stub of the CLI repeats the wrong idea of the author of the script, so there is none here.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.contract_harness import DV_ID, Workspace, healthy_org, subprocess_environment

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the examples are Bash scripts")

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = sorted(path for path in (ROOT / "examples").glob("*/*.sh") if not path.name.startswith("_"))

FAKE_UV = """#!/bin/sh
# "uv run cja_auto_sdr ARGUMENTS" with the fake API of the tests.
shift 2
exec "$REAL_PYTHON" -m cja_auto_sdr "$@"
"""


def _files(root: Path) -> set[str]:
    return {path.name for path in root.rglob("*")}


@pytest.mark.parametrize("script", EXAMPLES, ids=lambda path: path.name)
def test_an_example_script_writes_what_it_says(script, tmp_path):
    """Run the script twice with the real CLI: the first run makes the baseline, the second one compares.

    A script that names a file in its output has written it, and it calls the CLI only in ways that the CLI knows.
    """
    workspace = Workspace.create(tmp_path)
    shutil.copytree(ROOT / "examples", workspace.root / "examples")
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "uv").write_text(FAKE_UV, encoding="utf-8")
    (tools / "uv").chmod(0o755)
    env = subprocess_environment(workspace, healthy_org()) | {
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "REAL_PYTHON": sys.executable,
        "DATA_VIEW_ID": DV_ID,
        "QUALITY_GATE": "CRITICAL",
    }
    for run in ("first", "second"):
        done = subprocess.run(
            ["bash", str(workspace.root / script.relative_to(ROOT))],
            env=env,
            cwd=workspace.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
            timeout=240,
        )
        said = f"{script.name}, {run} run, exit {done.returncode}\n{done.stdout[-3000:]}\n{done.stderr[-3000:]}"
        assert done.returncode in (0, 2, 3), f"The script fails with a healthy organization.\n{said}"
        assert "usage:" not in done.stderr, f"The script calls the CLI in a way that it does not know.\n{said}"
        own_lines = [line for line in done.stdout.splitlines() if re.match(r"\[\d{4}-\d\d-\d\d ", line)]
        named = {name for line in own_lines for name in re.findall(r"[\w.-]+\.(?:json|xlsx|md|csv|html)\b", line)}
        missing = named - _files(workspace.root)
        for folder in re.findall(r"(?:written|saved|exported) to:? (/\S+)$", "\n".join(own_lines), re.MULTILINE):
            # A folder is a claim too: something is in it that no other line of the output names.
            if os.path.isdir(folder) and not {path.name for path in Path(folder).rglob("*.*")} - named:
                missing.add(folder)
        assert not missing, (
            f"The script names files or folders that it did not write to: {sorted(missing)}. With --agent-mode or --output - the "
            f"document goes to stdout, so the script must save it.\n{said}"
        )

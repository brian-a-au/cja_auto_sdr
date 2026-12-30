"""``scripts/orchestrator.py`` against the real CLI.

The wrapper reads what the CLI prints. A test with made-up output repeats the wrong idea of the wrapper.
"""

from __future__ import annotations

import re
import shutil

import pytest
from scripts import make_showcase, orchestrator

from tests.contract_harness import MODES, Workspace, mode_ids, run_cli

ONLINE = [mode for mode in MODES if mode.network and not mode.subprocess_only]


@pytest.mark.parametrize("mode", ONLINE, ids=mode_ids(ONLINE))
def test_the_orchestrator_finds_the_reason_of_a_failure(mode, tmp_path):
    """Every command says why it failed, on stderr or on stdout. The wrapper must pass that text on."""
    workspace = Workspace.create(tmp_path)
    arguments = workspace.expand(mode.argv)  # Makes the input files while the credentials are still there.
    (workspace.root / "config.json").write_text("{}", encoding="utf-8")
    shutil.rmtree(workspace.home / ".cja")
    result = run_cli(arguments, workspace)
    if result.exit_code == 0:
        pytest.skip("this command works without credentials")
    reported = orchestrator._extract_error_text(
        {"exit_code": result.exit_code, "stdout": result.stdout, "stderr": result.stderr}
    )
    nothing = orchestrator._extract_error_text({"exit_code": 1, "stdout": "", "stderr": ""})
    assert reported != nothing, f"The orchestrator reports {nothing!r}, but the CLI did say why.\n{result.describe()}"
    assert re.search(r"credential|config|profile|notion", reported, re.IGNORECASE), (
        f"The orchestrator leaves out the reason. It reports: {reported}\n{result.describe()}"
    )


def test_the_readme_slideshow_still_finds_its_content(tmp_path):
    """Nothing else runs make_showcase.py, so a new heading or flag could break it with no test that fails."""
    slides = make_showcase.make_slides(tmp_path)
    steps = list(dict.fromkeys(slide.step for slide in slides))
    assert steps == ["Generate", "Review", "Extract", "Logic", "Quality", "Compare", "Drift"]
    assert all(slide.page for slide in slides)

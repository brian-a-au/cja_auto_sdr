"""Check the repo against version 1 of the Dependabot standard.

The review script is a copy of the shared script in bau-claude-skills. The copy
is checked against the SHA-256 that scripts/dependabot_review.SOURCE.json
records. The config and the two workflows are checked as text, because PyYAML
is not a dependency.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
CONFIG = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
POLICY = (WORKFLOWS / "dependabot-policy.yml").read_text(encoding="utf-8")
AUTO_MERGE = (WORKFLOWS / "dependabot-auto-merge.yml").read_text(encoding="utf-8")
TRUSTED = ["ruff", "pytest", "pytest-cov", "pytest-xdist"]
REQUIRED_CHECKS = [
    "build",
    "ruff",
    "actionlint",
    "shellcheck",
    "lockfile",
    "version-sync",
    "ci-gate",
    "dependency-review",
    "dependabot-policy",
    "analyze (python, none)",
    "analyze (actions, none)",
    "mypy",
    "test-counts",
]


def _ecosystem(name: str) -> str:
    """Return the text of one `updates` entry of dependabot.yml."""
    parts = re.split(r"(?m)^  - package-ecosystem: ", CONFIG)
    for part in parts[1:]:
        if part.startswith(name + "\n"):
            return part
    raise AssertionError(f"no entry for {name}")


def _args(text: str, flag: str) -> list[str]:
    return re.findall(rf'--{flag} "([^"]+)"', text)


def test_review_script_matches_the_standard():
    script = ROOT / "scripts" / "dependabot_review.py"
    recorded = json.loads((ROOT / "scripts" / "dependabot_review.SOURCE.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(script.read_bytes()).hexdigest() == recorded["sha256"]


def test_review_script_is_excluded_from_ruff():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'extend-exclude = ["scripts/dependabot_review.py"]' in pyproject
    assert '"scripts/dependabot_review.py" =' not in pyproject


@pytest.mark.parametrize(
    ("ecosystem", "day", "days", "prefix"),
    [("uv", "monday", 4, "build"), ("github-actions", "wednesday", 7, "ci"), ("pip", "friday", 4, "build")],
)
def test_schedule_cooldown_and_prefix(ecosystem, day, days, prefix):
    block = _ecosystem(ecosystem)
    assert f"day: {day}" in block
    assert re.findall(r"(?m)^\s+(default-days|semver-\w+-days): (\d+)$", block) == [("default-days", str(days))]
    assert f"prefix: {prefix}" in block


def test_uv_groups_come_in_order_and_name_the_trusted_tools():
    block = _ecosystem("uv")
    assert re.findall(r"(?m)^      ([a-z-]+):$", block) == ["dev-minor-and-patch", "runtime-minor-and-patch"]
    dev = block.split("dev-minor-and-patch:")[1].split("update-types:")[0]
    assert re.findall(r"(?m)^          - (\S+)$", dev) == TRUSTED
    for group in ("dev", "runtime"):
        body = block.split(f"{group}-minor-and-patch:")[1].split("\n      runtime-minor-and-patch:")[0]
        assert re.findall(r"(?m)^        update-types:\n((?:          - \w+\n?)+)", body)[0].split() == [
            "-",
            "minor",
            "-",
            "patch",
        ]
    assert "applies-to" not in CONFIG


def test_actions_and_pip_groups():
    actions = _ecosystem("github-actions")
    assert "actions-minor-and-patch:" in actions
    assert "major" not in actions
    assert "major" not in _ecosystem("pip")
    pip = _ecosystem("pip")
    assert "directory: /requirements" in pip
    assert "release-tools-minor-and-patch:" in pip


@pytest.mark.parametrize("text", [POLICY, AUTO_MERGE], ids=["policy", "auto-merge"])
def test_both_workflows_pass_the_same_names(text):
    assert _args(text, "trusted") == TRUSTED
    assert _args(text, "required-check") == REQUIRED_CHECKS
    assert _args(text, "package") == ["cja-auto-sdr"]
    assert "version: 0.13.6" in text
    assert "enable-cache: false" in text
    assert "gh pr review" not in text
    assert "--approve" not in text


def test_auto_merge_listens_to_every_workflow_that_makes_a_required_check():
    match = re.search(r"workflows: \[([^\]]+)\]", AUTO_MERGE)
    assert match
    listed = [w.strip() for w in match.group(1).split(",")]
    assert set(listed) == {
        "dependabot-policy",
        "tests",
        "lint",
        "version-sync",
        "dependency-review",
        "codeql",
        "test-counts",
    }
    for name in listed:
        assert re.search(rf"(?m)^name: {name}$", (WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def test_auto_merge_filters_branches_and_puts_concurrency_on_the_job():
    assert 'branches: ["dependabot/uv/**"]' in AUTO_MERGE
    assert "startsWith(github.event.workflow_run.head_branch, 'dependabot/uv/')" in AUTO_MERGE
    workflow_level, job_level = AUTO_MERGE.split("\njobs:\n")
    assert "concurrency:" not in workflow_level
    assert "    concurrency:\n      group: dependabot-auto-merge-" in job_level
    assert "cancel-in-progress: false" in job_level
    assert "ref: main" in AUTO_MERGE
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in AUTO_MERGE
    assert "github.event.workflow_run.event == 'pull_request'" in AUTO_MERGE
    assert "github.event.workflow_run.conclusion == 'success'" in AUTO_MERGE
    assert "persist-credentials: false" in AUTO_MERGE
    assert "--apply" in AUTO_MERGE
    assert "--apply" not in POLICY


def test_policy_reads_the_base_and_is_read_only():
    assert "ref: ${{ github.event.pull_request.base.sha }}" in POLICY
    assert "persist-credentials: false" in POLICY
    assert "contents: write" not in POLICY
    assert "pull-requests: write" not in POLICY

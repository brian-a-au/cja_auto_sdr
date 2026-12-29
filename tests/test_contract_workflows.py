"""Rules for the CI workflows and the tool settings, so that a new file, job or check is not left out.

PyYAML is not a dependency. The helpers of test_release_workflow.py split a workflow into blocks by indentation.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from scripts import check_all, dependabot_review, lint_tools

from tests.test_release_workflow import _blocks, _scalar, _steps

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
STATIC_WORKFLOWS = ("lint.yml", "version-sync.yml", "test-counts.yml")
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

# Jobs of tests.yml that ci-gate does not wait for, each with the reason.
NOT_GATED = {
    "release-gate-change-detect": "It only decides whether the next job runs.",
    "release-gate-focused-tests": "It repeats some tests of test-unit early, and it is skipped for most changes.",
}


def _jobs(name: str) -> dict[str, list[str]]:
    path = ROOT / ".github" / "workflows" / name
    return _blocks(_blocks(path.read_text(encoding="utf-8").splitlines(), 0)["jobs"], 2)


def _tracked(*patterns: str) -> list[str]:
    # New files count before `git add` too.
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *patterns],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [name for name in listed.stdout.splitlines() if (ROOT / name).exists()]


def _script_lines(run: str) -> list[str]:
    """Return the commands of a run block, one per line, with folded lines joined."""
    text = re.sub(r"^\s*[|>][-+]?\s*\n", "", run)
    text = re.sub(r"\\\n\s*", " ", text)
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def _normal(command: str) -> str:
    """Write a CI command as in scripts/check_all.py."""
    command = re.sub(r"^uv run(?: --(?:locked|no-project|no-sync))*\s+", "", command)
    return re.sub(r"\s+--write-summary-markdown\s+\S+", "", command)


# ---------------------------------------------------------------------------
# One command runs what CI runs
# ---------------------------------------------------------------------------

SETUP_COMMANDS = ("uv sync", "uv python", "echo ", "git fetch")
SETUP_ACTIONS = ("actions/checkout@", "astral-sh/setup-uv@", "actions/cache@")


def test_check_all_and_the_static_workflows_run_the_same_checks():
    in_ci: dict[str, str] = {}
    for workflow in STATIC_WORKFLOWS:
        for job, block in _jobs(workflow).items():
            for step in _steps(block):
                action = step.get("uses", "")
                assert not action or action.startswith(SETUP_ACTIONS), (
                    f"{workflow}, job {job}: {action} is a check that nobody can run before the push. "
                    "Run a command instead, and add the command to CHECKS in scripts/check_all.py."
                )
                for command in _script_lines(step.get("run", "")):
                    if not command.startswith(SETUP_COMMANDS):
                        in_ci[_normal(command)] = f"{workflow}, job {job}"
    local = {check.command for check in check_all.CHECKS.values()}
    missing = {command: place for command, place in in_ci.items() if command not in local}
    assert not missing, f"Add these to CHECKS in scripts/check_all.py, so that they run before a push: {missing}"
    extra = local - in_ci.keys()
    assert not extra, f"scripts/check_all.py runs checks that no static workflow runs: {sorted(extra)}"


def test_the_release_workflow_lints_with_the_same_commands():
    commands = {
        _normal(command)
        for step in _steps(_jobs("release.yml")["checks"])
        for command in _script_lines(step.get("run", ""))
        if _normal(command).startswith(
            ("ruff ", "mypy", "python scripts/check_code_rules.py", "python scripts/update_test_counts.py")
        )
    }
    assert commands, "the release workflow has no lint step"
    assert commands <= {check.command for check in check_all.CHECKS.values()}


def test_check_all_reports_a_failed_check(monkeypatch, capsys):
    monkeypatch.setattr(
        check_all,
        "CHECKS",
        {"good": check_all.Check("python -c pass"), "bad": check_all.Check("python -c exit(3)", fix="python -c pass")},
    )
    assert check_all.main([]) == 1
    output = capsys.readouterr().out
    assert "ok    good" in output
    assert "FAIL  bad" in output
    assert "--fix" in output
    assert check_all.main(["--only", "good"]) == 0


# ---------------------------------------------------------------------------
# Nothing is left out
# ---------------------------------------------------------------------------


def test_ci_gate_covers_every_job_of_the_tests_workflow():
    """Branch protection requires ci-gate only, so a job that ci-gate does not name can fail and nobody is stopped."""
    jobs = _jobs("tests.yml")
    gate = "\n".join(jobs["ci-gate"])
    needs = set(re.findall(r"[\w-]+", _scalar(jobs["ci-gate"], "needs", 4) or ""))
    expected = jobs.keys() - {"ci-gate"} - NOT_GATED.keys()
    assert needs == expected, f"Set `needs` of ci-gate to {sorted(expected)}, or explain the job in NOT_GATED."
    unread = {job for job in expected if f"needs.{job}.result" not in gate}
    assert not unread, f"ci-gate waits for {sorted(unread)}, but it does not look at the result."
    assert jobs.keys() >= NOT_GATED.keys(), "NOT_GATED names a job that does not exist any more."


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_every_job_has_a_time_limit(workflow):
    """Without a limit, a job that hangs runs for six hours."""
    without = [name for name, job in _jobs(workflow.name).items() if _scalar(job, "timeout-minutes", 4) is None]
    assert not without, f"{workflow.name}: add timeout-minutes to {without}"


def test_ruff_checks_every_python_file():
    folders = check_all.CHECKS["ruff"].command.split()[2:]
    assert check_all.CHECKS["format"].command.split()[3:] == folders
    excluded = PYPROJECT["tool"]["ruff"]["extend-exclude"]
    missed = [
        name
        for name in _tracked("*.py")
        if not name.startswith(tuple(folders)) and not any(fnmatch.fnmatch(name, pattern) for pattern in excluded)
    ]
    assert not missed, f"CI does not lint these files. Add their folder to the ruff commands: {missed}"


def test_the_python_versions_agree():
    """The floor, the ruff target, the classifiers and the versions that CI tests are one decision."""
    project = PYPROJECT["project"]
    floor = re.fullmatch(r">=(3\.\d+)", project["requires-python"])
    assert floor, "requires-python has a new form. Update this test."
    assert PYPROJECT["tool"]["ruff"]["target-version"] == "py" + floor[1].replace(".", "")
    prefix = "Programming Language :: Python :: "
    supported = [name.removeprefix(prefix) for name in project["classifiers"] if name.startswith(f"{prefix}3.")]
    matrix = re.search(r"python-version: \[(.*)\]", "\n".join(_jobs("tests.yml")["test-unit"]))
    assert matrix
    assert re.findall(r"3\.\d+", matrix[1]) == supported
    assert supported[0] == floor[1]


def test_no_lint_rule_family_is_switched_off_for_a_source_file():
    """One entry like "F" hides a whole family. "F" on generator.py hid functions that were defined twice (F811)."""
    ignores = PYPROJECT["tool"]["ruff"]["lint"]["per-file-ignores"]
    families = {
        pattern: broad
        for pattern, codes in ignores.items()
        if pattern.startswith("src/") and (broad := [code for code in codes if not re.fullmatch(r"[A-Z]+\d{3,}", code)])
    }
    assert not families, f"Name the exact rules, e.g., F401: {families}"


# ---------------------------------------------------------------------------
# Shell traps
# ---------------------------------------------------------------------------


def _shell_texts() -> dict[str, str]:
    texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in _tracked("*.sh")}
    for workflow in WORKFLOWS:
        for job, block in _jobs(workflow.name).items():
            for number, step in enumerate(_steps(block)):
                if "run" in step:
                    texts[f"{workflow.name}, job {job}, step {step.get('name', number)}"] = step["run"]
    return texts


def test_no_pipe_into_a_reader_that_stops_early():
    """``head`` and ``grep -q`` close the pipe before the writer is done.

    The writer then dies of SIGPIPE, and with pipefail the step fails, but only when the text is long enough or
    the machine slow enough. GitHub sets pipefail for every step with ``shell: bash``.
    """
    early = re.compile(r"\|\s*(?:head\b|grep\s+(?:-\w+\s+)*-\w*q|sed\s+(?:-n\s+)?['\"]?\d*q)")
    found = [
        f"{place}: {line}"
        for place, text in _shell_texts().items()
        for line in _script_lines(text)
        if early.search(line)
    ]
    assert not found, (
        'Read the text into a variable first, then use head or grep on it: text="$(command)"; grep -q x <<<"$text"\n'
        + "\n".join(found)
    )


def test_every_script_option_in_a_workflow_exists():
    """A renamed option of a script fails only when the workflow runs, e.g., in the middle of a release."""
    wrong = []
    for place, text in _shell_texts().items():
        for line in _script_lines(text):
            call = re.search(r"python3? (scripts/[\w./-]+\.py)(.*)", line)
            if not call:
                continue
            script = ROOT / call[1]
            if not script.is_file():
                wrong.append(f"{place}: there is no {call[1]}")
                continue
            arguments = call[2]
            if '"${args[@]}"' in arguments:
                arguments += " ".join(entry for entry in _script_lines(text) if entry.startswith("--"))
            source = script.read_text(encoding="utf-8")
            options = set(re.findall(r"(?<=\s)--[a-z][a-z-]*", f" {arguments}"))
            wrong += [f"{place}: {call[1]} has no option {name}" for name in options if f'"{name}"' not in source]
    assert not wrong, "\n".join(wrong)


def test_the_job_that_merges_dependabot_updates_may_read_what_its_script_reads():
    """A permission that a job does not name is "none", and gh then fails. ``gh pr checks`` reads the check runs and
    the names of their workflows."""
    needed = {
        "gh pr checks": ("checks: read", "actions: read"),
        "gh pr merge": ("contents: write", "pull-requests: write"),
    }
    source = re.sub(r'",\s*"', " ", Path(dependabot_review.__file__).read_text(encoding="utf-8"))
    (job,) = _jobs("dependabot-auto-merge.yml").values()
    given = {line.strip() for line in _blocks(job, 4)["permissions"]}
    for command, permissions in needed.items():
        assert command in source, f"the script does not use {command} any more, so change this test"
        assert not set(permissions) - given, f"{command} needs {permissions}, and the job has {sorted(given)}"


@pytest.mark.parametrize("tool", ["ruff", "pytest"])
def test_a_plain_update_of_a_trusted_tool_in_our_lockfile_may_merge(tool):
    """Our lockfile has two versions of some packages. The review once refused every update because of them."""
    text = (ROOT / "uv.lock").read_text(encoding="utf-8")
    before, after = tomllib.loads(text), tomllib.loads(text)
    (package,) = [item for item in after["package"] if item["name"] == tool]
    major, minor, patch = package["version"].split(".")
    new = f"{major}.{minor}.{int(patch) + 1}"
    for artifact in (package["sdist"], *package["wheels"]):
        artifact["url"] = artifact["url"].replace(package["version"], new)
    package["version"] = new
    policy = dependabot_review.Policy("cja-auto-sdr", frozenset({tool}), frozenset())
    assert dependabot_review.review_locks(before, after, policy)[0], "a valid update needs a person"


@pytest.mark.skipif(sys.platform == "win32", reason="the gate is a Bash script")
@pytest.mark.parametrize(
    ("macos", "intel", "passes"),
    [
        ("success", "skipped", True),
        ("abandoned", "success", True),  # GitHub had no arm64 runner, and the Intel job ran the same tests.
        ("abandoned", "failure", False),
        ("failure", "skipped", False),
    ],
)
def test_ci_gate_accepts_the_intel_runner_when_no_arm64_runner_was_free(macos, intel, passes):
    """Runs the macOS part of the gate. The part before it needs a newer Bash than macOS has."""
    (step,) = [step for step in _steps(_jobs("tests.yml")["ci-gate"]) if "MACOS_RESULT" in step.get("run", "")]
    script = "failed=0\n" + step["run"][step["run"].index('if [[ "$MACOS_RESULT"') :]
    env = {**os.environ, "MACOS_RESULT": macos, "MACOS_INTEL_RESULT": intel}
    done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, check=False)
    assert (done.returncode == 0) == passes, done.stdout + done.stderr


def _on_main(name: str) -> str | None:
    """The text of a file on ``origin/main``, or None when there is no such ref or no such file."""
    shown = subprocess.run(["git", "show", f"origin/main:{name}"], cwd=ROOT, capture_output=True, check=False)
    return shown.stdout.decode("utf-8") if shown.returncode == 0 else None


def test_a_job_that_runs_the_scripts_of_main_uses_only_their_options():
    """A job that checks out the base gets the scripts of ``main``, and the workflow file of the pull request.

    A new option in both files works after the merge and fails in the pull request itself. Merge the script first,
    and change the workflow in the next pull request. The unit job in tests.yml fetches ``main`` for this test.
    """
    if _on_main("pyproject.toml") is None:
        pytest.skip("origin/main is not here. Run: git fetch origin main")
    wrong, found = [], 0
    for workflow in WORKFLOWS:
        for job, block in _jobs(workflow.name).items():
            text = "\n".join(block)
            if not re.search(r"^\s*ref:\s*(main\b|.*\bbase\b)", text, re.MULTILINE):
                continue
            for name in set(re.findall(r"scripts/[\w./-]+\.py", text)):
                found += 1
                source = _on_main(name)
                if source is None:
                    continue
                options = set(re.findall(r"^\s+(--[a-z][a-z-]*)(?= )", text, re.MULTILINE))
                wrong += [
                    f"{workflow.name}, job {job}: {name} on main has no option {option}"
                    for option in options
                    if f'"{option}"' not in source
                ]
    assert found, "No job checks out the base any more. Remove this test."
    assert not wrong, "\n".join(wrong)


NARROW_SYNC = ("--no-dev", "--no-default-groups", "--only-group", "--no-group", "--no-install-project")


def test_a_job_that_installs_less_does_not_install_the_rest_later():
    """``uv run`` syncs the environment again, with the default groups, unless it is told not to.

    After ``uv sync --no-dev`` a plain ``uv run`` therefore installs the dev group, and a job that checks what
    happens without it checks nothing. Use ``uv run --no-sync`` or ``--no-project``, or a separate environment.
    """
    wrong = []
    for workflow in WORKFLOWS:
        for job, block in _jobs(workflow.name).items():
            narrow = False
            for step in _steps(block):
                for line in _script_lines(step.get("run", "")):
                    narrow = narrow or ("uv sync" in line and any(option in line for option in NARROW_SYNC))
                    call = re.search(r"\buv run\b(?P<options>(?: --[\w-]+(?: [\w.]+)?)*)", line)
                    if narrow and call and not re.search(r"--no-(sync|project)", call["options"]):
                        wrong.append(f"{workflow.name}, job {job}: {line}")
    assert not wrong, "These calls install the default groups again:\n" + "\n".join(wrong)


# ---------------------------------------------------------------------------
# Versions in the documentation
# ---------------------------------------------------------------------------


def test_the_docs_use_the_action_versions_of_our_workflows():
    """Dependabot updates the workflows and does not read Markdown, so the examples would stay behind."""
    ours: dict[str, int] = {}
    for workflow in WORKFLOWS:
        for action, major in re.findall(r"uses:\s*([\w./-]+)@[0-9a-f]{40}\s*#\s*v(\d+)", workflow.read_text("utf-8")):
            ours[action] = max(ours.get(action, 0), int(major))
    old = []
    for name in _tracked("*.md", "examples/*.yml", "examples/*.yaml"):
        if name == "CHANGELOG.md":
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        old += [
            f"{name}: {action}@v{major}, our workflows use v{ours[action]}"
            for action, major in re.findall(r"uses:\s*([\w./-]+)@v(\d+)", text)
            if action in ours and int(major) != ours[action]
        ]
    assert not old, "Update these examples:\n" + "\n".join(old)


# ---------------------------------------------------------------------------
# Pinned lint tools
# ---------------------------------------------------------------------------


def test_the_pinned_tools_cover_ci_and_check_the_digest(monkeypatch, tmp_path):
    for name, tool in lint_tools.TOOLS.items():
        assert ("linux", "x86_64") in tool.archives, name
        assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for _, digest in tool.archives.values()), name

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"another file"

    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setattr(lint_tools, "_platform", lambda: ("linux", "x86_64"))
    monkeypatch.setattr(lint_tools.urllib.request, "urlopen", lambda *_a, **_k: _Response())
    with pytest.raises(SystemExit, match="but the pin is"):
        lint_tools.install("shellcheck")


def test_check_all_lists_its_checks():
    listed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_all.py"), "--list"], capture_output=True, text=True, check=True
    ).stdout
    assert [line.split()[0] for line in listed.splitlines()] == list(check_all.CHECKS)


def test_the_unit_job_reports_a_missing_encoding_and_mixes_the_order():
    """Without the variable, the EncodingWarning filter of pytest.ini has nothing to report."""
    text = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "PYTHONWARNDEFAULTENCODING" in _blocks(text.splitlines(), 0)["env"][-1]
    unit = "\n".join(_jobs("tests.yml")["test-unit"])
    assert '--order-seed "$ORDER_SEED"' in unit
    # The same order for each run of a pull request, or a second run could hide what the first one found.
    assert "ORDER_SEED: ${{ github.event.pull_request.number || 'random' }}" in unit
    assert "> config.json" in unit
    assert "> .env" in unit


def test_the_contract_tests_run_in_parallel():
    """One after the other they need about nine minutes on a fast machine, and a job has a time limit."""
    commands = [
        line.strip()
        for workflow in WORKFLOWS
        for line in workflow.read_text(encoding="utf-8").splitlines()
        if "pytest" in line and re.search(r"-m .*\bcontract\b", line)
    ]
    assert commands
    assert [command for command in commands if "-n auto" not in command] == []

"""Contract tests for .github/workflows/release.yml, codeql.yml, and action pins.

The PyPI trusted publisher is registered for the file name release.yml and
the environment pypi, so these tests pin both names, the tag trigger, and the
rule that only a tag push can publish. PyYAML is not a dependency, so the
workflow is split into blocks by indentation. That is enough for the flat
layout these files use.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
RELEASE = WORKFLOWS / "release.yml"
CODEQL = WORKFLOWS / "codeql.yml"
PUBLISH_NEEDS = "[build, check-dist]"
TAG_PUSH_ONLY = "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"


def _blocks(lines: list[str], indent: int) -> dict[str, list[str]]:
    """Split lines into ``key -> body lines`` at one indent level."""
    pattern = re.compile(rf"^ {{{indent}}}([A-Za-z][\w-]*):(.*)$")
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        match = pattern.match(line)
        if match:
            current = match.group(1)
            blocks[current] = [match.group(2).strip()] if match.group(2).strip() else []
        elif current is not None and line.strip() and not line.lstrip().startswith("#"):
            blocks[current].append(line)
    return blocks


def _scalar(block: list[str], key: str, indent: int) -> str | None:
    for line in block:
        match = re.match(rf"^ {{{indent}}}{re.escape(key)}:\s*(.*)$", line)
        if match:
            return match.group(1).strip()
    return None


def _mapping(block: list[str], key: str, indent: int) -> dict[str, str]:
    inner = _blocks(block, indent)
    return {
        name: _scalar([f"{' ' * (indent + 2)}{line.strip()}"], name, indent + 2) or ""
        for line in inner.get(key, [])
        if (name := line.strip().split(":", 1)[0])
    }


def _steps(job: list[str]) -> list[dict[str, str]]:
    """Return the steps of a job, each as ``key -> value``. A block value keeps its lines."""
    lines = _blocks(job, 4).get("steps", [])
    steps: list[list[str]] = []
    for line in lines:
        if re.match(r"^ {6}- ", line):
            steps.append([re.sub(r"^ {6}- ", " " * 8, line)])
        elif steps:
            steps[-1].append(line)
    parsed = []
    for step in steps:
        parsed.append({key: "\n".join(body) for key, body in _blocks(step, 8).items()})
    return parsed


def _step(job: list[str], name: str) -> dict[str, str]:
    matches = [step for step in _steps(job) if step.get("name") == name]
    assert len(matches) == 1, name
    return matches[0]


def _fails_when(run: str, condition: str) -> bool:
    """True when *run* has ``if <condition>; then`` followed within two lines by ``exit 1``."""
    lines = run.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == f"if {condition}; then":
            return any(later.strip() == "exit 1" for later in lines[index + 1 : index + 3])
    return False


@pytest.fixture(scope="module")
def release() -> dict[str, list[str]]:
    return _blocks(RELEASE.read_text(encoding="utf-8").splitlines(), 0)


@pytest.fixture(scope="module")
def jobs(release) -> dict[str, list[str]]:
    return _blocks(release["jobs"], 2)


def test_trusted_publisher_file_name_is_release_yml() -> None:
    assert RELEASE.is_file()


def test_trigger_is_a_version_tag_push_or_a_manual_dry_run(release) -> None:
    triggers = _blocks(release["on"], 2)

    assert set(triggers) == {"push", "workflow_dispatch"}
    push = _blocks(triggers["push"], 4)
    assert set(push) == {"tags"}
    assert [line.strip() for line in push["tags"]] == ["- 'v*.*.*'"]
    assert triggers["workflow_dispatch"] == []


def test_workflow_default_permissions_are_read_only(release) -> None:
    assert [line.strip() for line in release["permissions"]] == ["contents: read"]


def test_jobs_are_checks_build_check_dist_publish_github_release_and_verify_release(jobs) -> None:
    assert list(jobs) == ["checks", "build", "check-dist", "publish", "github-release", "verify-release"]


def test_checks_build_and_check_dist_run_for_every_trigger_with_read_only_contents(jobs) -> None:
    for name in ("checks", "build", "check-dist"):
        assert _scalar(jobs[name], "if", 4) is None, name
        assert _mapping(jobs[name], "permissions", 4) == {"contents": "read"}, name


def test_build_waits_for_the_checks_and_check_dist_for_both(jobs) -> None:
    assert _scalar(jobs["build"], "needs", 4) == "checks"
    assert _scalar(jobs["check-dist"], "needs", 4) == "[checks, build]"


def test_publish_uses_the_pypi_environment_and_oidc_only_on_a_tag_push(jobs) -> None:
    publish = jobs["publish"]

    assert _scalar(publish, "needs", 4) == PUBLISH_NEEDS
    assert _scalar(publish, "if", 4) == TAG_PUSH_ONLY
    assert _scalar(publish, "environment", 4) == "pypi"
    assert _mapping(publish, "permissions", 4) == {"id-token": "write"}


def test_github_release_runs_after_publish_only_on_a_tag_push(jobs) -> None:
    github_release = jobs["github-release"]

    assert _scalar(github_release, "needs", 4) == "[build, publish]"
    assert _scalar(github_release, "if", 4) == TAG_PUSH_ONLY
    assert _mapping(github_release, "permissions", 4) == {"contents": "write"}
    assert _scalar(github_release, "environment", 4) is None


def test_verify_release_runs_after_the_github_release_only_on_a_tag_push(jobs) -> None:
    verify = jobs["verify-release"]

    assert _scalar(verify, "needs", 4) == "github-release"
    assert _scalar(verify, "if", 4) == TAG_PUSH_ONLY
    assert _mapping(verify, "permissions", 4) == {"contents": "read"}
    assert _scalar(verify, "environment", 4) is None


def test_verify_release_checks_pypi_digests_provenance_and_release_assets(jobs) -> None:
    verify = "\n".join(jobs["verify-release"])

    assert "https://pypi.org/pypi/cja-auto-sdr/$version/json" in verify
    assert "cmp -s built.sums pypi.sums" in verify
    assert "/provenance" in verify
    assert "diff -u built.sums release.sums" in verify
    assert "grep -qx SHA256SUMS" in verify


def test_the_upload_needs_every_gate_and_cannot_skip_one(jobs) -> None:
    """The upload job depends on build, which holds every gate, and runs only when build passed."""
    publish = jobs["publish"]
    build = "\n".join(jobs["checks"] + jobs["build"] + jobs["check-dist"])

    assert _scalar(publish, "needs", 4) == PUBLISH_NEEDS
    condition = _scalar(publish, "if", 4) or ""
    for escape in ("always()", "failure()", "cancelled()", "!cancelled()"):
        assert escape not in condition
    assert "continue-on-error" not in build
    gates = {
        "tag on main": 'git merge-base --is-ancestor "$GITHUB_SHA" origin/main',
        "signed annotated tag": "verification.verified",
        "tag matches version": '"$GITHUB_REF_NAME" != "v$PKG_VERSION"',
        "changelog section": "scripts/release_notes.py",
        "lint": "ruff check src/ tests/ scripts/ examples/",
        "unit tests": "--cov-fail-under=95",
        "other tests": '-m "integration or e2e or slow or smoke"',
        "one build": "uv build --no-build-isolation --out-dir dist/packages",
        "distribution hashes": "sha256sum -c ../SHA256SUMS",
        "twine check": 'bin/twine" check dist/packages/*',
        "installed-wheel smoke test": '"$smoke/bin/cja_auto_sdr" --version',
    }
    missing = [name for name, text in gates.items() if text not in build]
    assert missing == []


PUSH_ONLY = "github.event_name == 'push'"
TAG_GATE = "Verify the tag is a signed annotated tag on a commit of main"


def test_every_job_and_step_stops_the_run_when_it_fails(jobs) -> None:
    for name, job in jobs.items():
        assert _scalar(job, "continue-on-error", 4) is None, name
        for step in _steps(job):
            assert "continue-on-error" not in step, (name, step.get("name"))


def test_no_build_step_is_switched_off(jobs) -> None:
    """Only the two tag gates run on a tag push alone. Every other build step always runs."""
    conditions = {step.get("name"): step.get("if") for step in _steps(jobs["checks"])}

    tag_only = {TAG_GATE, "Verify tag matches package version"}

    assert {name: conditions.get(name) for name in tag_only} == dict.fromkeys(tag_only, PUSH_ONLY)
    switched = {
        name: condition for name, condition in conditions.items() if condition is not None and name not in tag_only
    }
    assert switched == {}


def test_the_tag_gate_checks_main_the_annotation_the_target_and_the_signature(jobs) -> None:
    run = _step(jobs["checks"], TAG_GATE)["run"]

    assert _fails_when(run, '! git merge-base --is-ancestor "$GITHUB_SHA" origin/main')
    assert _fails_when(run, '[ "$(jq -r .object.type <<<"$ref_json")" != "tag" ]')
    assert _fails_when(run, '[ "$(jq -r .object.sha <<<"$tag_json")" != "$GITHUB_SHA" ]')
    assert _fails_when(run, '[ "$(jq -r .verification.verified <<<"$tag_json")" != "true" ]')


def test_the_tag_matches_the_package_version(jobs) -> None:
    run = _step(jobs["checks"], "Verify tag matches package version")["run"]

    assert _fails_when(run, '[ "$GITHUB_REF_NAME" != "v$PKG_VERSION" ]')


def test_lint_runs_ruff_check_and_ruff_format_check(jobs) -> None:
    run = [line.strip() for line in _step(jobs["checks"], "Lint")["run"].splitlines() if line.strip() != "|"]

    assert run == [
        "uv run --locked ruff check src/ tests/ scripts/ examples/",
        "uv run --locked ruff format --check src/ tests/ scripts/ examples/",
        "uv run --locked python scripts/check_code_rules.py",
    ]


def test_the_smoke_test_fails_on_a_wrong_version(jobs) -> None:
    run = _step(jobs["check-dist"], "Smoke installed wheel")["run"]

    assert '"$smoke/bin/cja_auto_sdr" --help > help.txt' in run
    assert _fails_when(run, '! grep -qF "$PKG_VERSION" <<<"$version_output"')


def test_only_build_builds_and_later_jobs_use_its_files(jobs) -> None:
    for name in ("checks", "check-dist", "publish", "github-release", "verify-release"):
        text = "\n".join("\n".join(step.values()) for step in _steps(jobs[name]))
        for command in ("uv build", "python -m build", "pip wheel", "hatch build", "setup.py"):
            assert command not in text, (name, command)
    for name in ("publish", "github-release", "verify-release"):
        steps = _steps(jobs[name])
        text = "\n".join("\n".join(step.values()) for step in steps)
        assert "actions/checkout" not in text, name
        for command in ("uv build", "python -m build", "pip wheel", "hatch build", "setup.py", "uv pip install"):
            assert command not in text, (name, command)
        fetch = steps[0]
        assert fetch.get("uses", "").startswith("actions/download-artifact@"), name
        assert "name: dist" in fetch.get("with", ""), name


def test_verify_release_requires_a_provenance_and_every_listed_file(jobs) -> None:
    run = _step(jobs["verify-release"], "Verify PyPI digests and provenance")["run"]

    assert "&& [ \"$(jq '.attestation_bundles | length' provenance.json)\" -ge 1 ]; then" in run
    assert "for attempt in $(seq 1 20); do" in run
    assert 'curl -fsS --max-time 20 "$url" -o pypi.json' in run
    assert _fails_when(run, "[ -s mismatch.txt ]")
    assert _fails_when(run, '[ "$listed" != "true" ]')
    assert _fails_when(run, '[ "$found" != "true" ]')


PYPI_STEP = "Verify PyPI digests and provenance"
WHEEL = "cja_auto_sdr-1.0.0-py3-none-any.whl"
SDIST = "cja_auto_sdr-1.0.0.tar.gz"
BUILT = {WHEEL: "a" * 64, SDIST: "b" * 64}


def _pypi_listing(files: dict[str, str]) -> str:
    urls = [{"filename": name, "digests": {"sha256": digest}} for name, digest in files.items()]
    return json.dumps({"urls": urls})


@pytest.mark.skipif(any(shutil.which(tool) is None for tool in ("bash", "jq", "awk")), reason="needs bash, jq and awk")
@pytest.mark.parametrize(
    ("listings", "returncode", "fetches", "message"),
    [
        pytest.param([{WHEEL: BUILT[WHEEL]}, BUILT], 0, 2, "PyPI holds the built files", id="listed-later"),
        pytest.param(
            [{**BUILT, "cja_auto_sdr-1.0.0-py2-none-any.whl": "c" * 64}],
            1,
            1,
            "::error::PyPI lists cja_auto_sdr-1.0.0-py2-none-any.whl, which was not built",
            id="extra-file",
        ),
        pytest.param(
            [{WHEEL: BUILT[WHEEL], SDIST: "c" * 64}],
            1,
            1,
            f"::error::PyPI lists {SDIST} with digest {'c' * 64}, but the built file has {'b' * 64}",
            id="wrong-digest",
        ),
        pytest.param(
            [{SDIST: "c" * 64}, BUILT],
            1,
            1,
            f"::error::PyPI lists {SDIST} with digest {'c' * 64}, but the built file has {'b' * 64}",
            id="wrong-digest-while-a-file-is-missing",
        ),
        pytest.param(
            [{WHEEL: BUILT[WHEEL]}],
            1,
            20,
            "::error::PyPI did not list every built file of 1.0.0 in time",
            id="never-listed",
        ),
    ],
)
def test_the_pypi_wait_waits_only_for_a_missing_built_file(
    jobs, tmp_path, listings, returncode, fetches, message
) -> None:
    """Run the step with a stand-in curl that serves one PyPI listing per fetch."""
    block = _step(jobs["verify-release"], PYPI_STEP)["run"].splitlines()
    assert block[0] == "|"
    run = textwrap.dedent("\n".join(block[1:]))
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "SHA256SUMS").write_text(
        "".join(f"{digest}  {name}\n" for name, digest in BUILT.items()), encoding="utf-8"
    )
    for number, listing in enumerate(listings, start=1):
        (tmp_path / f"listing{number}.json").write_text(_pypi_listing(listing), encoding="utf-8")
    script = f"""
sleep() {{ :; }}
curl() {{
  local out="" url=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      -o) out="$2"; shift 2 ;;
      -H|--max-time) shift 2 ;;
      -*) shift ;;
      *) url="$1"; shift ;;
    esac
  done
  case "$url" in
    */provenance) printf '%s' '{{"attestation_bundles": [{{}}]}}' > "$out" ;;
    https://pypi.org/pypi/cja-auto-sdr/1.0.0/json)
      echo x >> fetches
      local number
      number="$(wc -l < fetches | tr -d ' ')"
      if [ "$number" -gt {len(listings)} ]; then number={len(listings)}; fi
      cp "listing$number.json" "$out" ;;
    *) echo "unexpected url $url" >&2; return 22 ;;
  esac
}}
{run}
"""
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "GITHUB_REF_NAME": "v1.0.0"},
    )

    assert result.returncode == returncode, result.stderr
    assert message in result.stdout + result.stderr
    assert (tmp_path / "fetches").read_text().count("x") == fetches


RELEASE_ASSETS = "Verify the GitHub release assets"


def test_verify_release_fails_when_the_github_release_assets_differ(jobs) -> None:
    run = _step(jobs["verify-release"], RELEASE_ASSETS)["run"]

    assert _fails_when(run, "! diff -u built.sums release.sums")
    assert "names=\"$(assets '.assets[].name')\"" in run
    assert _fails_when(run, '! grep -qx SHA256SUMS <<<"$names"')


def _shell_function(run: str, name: str) -> str:
    """Return the text of the shell function *name* defined in *run*."""
    lines = run.splitlines()
    start = next(index for index, line in enumerate(lines) if line.strip() == f"{name}() {{")
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = next(index for index in range(start + 1, len(lines)) if lines[index] == " " * indent + "}")
    return textwrap.dedent("\n".join(lines[start : end + 1]))


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize(
    ("job", "step", "helper"),
    [("checks", TAG_GATE, "api"), ("verify-release", RELEASE_ASSETS, "assets")],
)
def test_a_retry_helper_prints_only_the_try_that_succeeded(jobs, tmp_path, job, step, helper) -> None:
    """A failed try can print an error body or a cut answer; none of it may reach the caller."""
    function = _shell_function(_step(jobs[job], step)["run"], helper)
    calls = tmp_path / "calls"
    script = f"""
sleep() {{ :; }}
timeout() {{ shift; "$@"; }}
gh() {{
  echo x >> {calls}
  if [ "$(wc -l < {calls})" -lt 3 ]; then
    printf '{{"message": "Server Error"'
    return 1
  fi
  printf '%s\\n' '{{"good": true}}'
}}
{function}
{helper} argument
"""
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
    assert result.stdout == '{"good": true}\n'
    assert calls.read_text().count("x") == 3


def test_the_retry_helpers_keep_their_bounds(jobs) -> None:
    for job, step, helper in (("checks", TAG_GATE, "api"), ("verify-release", RELEASE_ASSETS, "assets")):
        function = _shell_function(_step(jobs[job], step)["run"], helper)
        assert "for attempt in 1 2 3 4 5; do" in function, helper
        assert 'out="$(timeout 30 gh ' in function, helper
        assert "sleep 10" in function, helper


def test_every_network_call_after_the_upload_has_a_time_limit(jobs) -> None:
    text = "\n".join(jobs["verify-release"])
    for line in text.splitlines():
        if "curl " in line:
            assert "--max-time" in line, line
        if re.search(r"\bgh (api|release)\b", line):
            assert "timeout 30 gh" in line, line
    build_gate = _step(jobs["checks"], TAG_GATE)["run"]
    calls = [line for line in build_gate.splitlines() if re.search(r"\bgh api\b", line)]
    assert calls
    assert all("timeout 30 gh api" in line for line in calls)


def test_verify_release_has_time_for_its_waits(jobs) -> None:
    assert int(_scalar(jobs["verify-release"], "timeout-minutes", 4) or 0) >= 31


def test_the_checks_fetch_main_for_the_ancestry_check(jobs) -> None:
    assert "fetch-depth: 0" in "\n".join(jobs["checks"])


def test_no_job_waits_for_a_person(release, jobs) -> None:
    text = RELEASE.read_text(encoding="utf-8")

    assert "workflow_dispatch" in text
    assert "inputs:" not in text
    assert [name for name, block in jobs.items() if _scalar(block, "environment", 4)] == ["publish"]


def test_docs_do_not_tell_anyone_to_approve_a_deployment() -> None:
    root = WORKFLOWS.parents[1]
    for name in ("RELEASING.md", "AGENTS.md", "CONTRIBUTING.md", "CLAUDE.md"):
        text = (root / name).read_text(encoding="utf-8").lower()
        assert "pending_deployments" not in text, name
        assert "review deployments" not in text, name
        assert not re.search(r"approv\w*( of)? the `?pypi`? (deployment|environment)", text), name


def test_only_publish_requests_an_id_token(jobs) -> None:
    holders = [name for name, block in jobs.items() if "id-token" in _mapping(block, "permissions", 4)]

    assert holders == ["publish"]


def test_release_checks_the_tag_changelog_and_installed_wheel(jobs) -> None:
    build = "\n".join(jobs["checks"] + jobs["build"] + jobs["check-dist"])

    assert "check_version_sync.py --require-tag" in build
    assert '"$GITHUB_REF_NAME" != "v$PKG_VERSION"' in build
    assert "scripts/release_notes.py" in build
    assert "update_test_counts.py --check" in build
    assert "check_pypi_readme_links.py README.md" in build
    assert "check_pypi_readme_links.py dist/packages/*" in build
    assert 'bin/twine" check dist/packages/*' in build
    assert "--cov-fail-under=95" in build
    assert "uv build --no-build-isolation --out-dir dist/packages" in build
    assert "--help" in build
    assert "sha256sum -- *.whl *.tar.gz > ../SHA256SUMS" in build


def test_downstream_jobs_verify_digests_before_use(jobs) -> None:
    for name in ("check-dist", "publish", "github-release"):
        assert "sha256sum -c ../SHA256SUMS" in "\n".join(jobs[name]), name


def test_publish_uploads_the_packages_dir(jobs) -> None:
    publish = "\n".join(jobs["publish"])

    assert "uses: pypa/gh-action-pypi-publish@" in publish
    assert "packages-dir: dist/packages/" in publish


def test_github_release_attaches_packages_sums_and_changelog_notes(jobs) -> None:
    github_release = "\n".join(jobs["github-release"])

    assert "uses: softprops/action-gh-release@" in github_release
    assert "body_path: dist/RELEASE_NOTES.md" in github_release
    for asset in ("dist/packages/*.whl", "dist/packages/*.tar.gz", "dist/SHA256SUMS"):
        assert asset in github_release


@pytest.mark.parametrize("workflow", sorted(WORKFLOWS.glob("*.yml")), ids=lambda path: path.name)
def test_every_action_is_pinned_to_a_commit(workflow: Path) -> None:
    uses = re.findall(r"uses:\s*(\S+)", workflow.read_text(encoding="utf-8"))

    assert uses
    unpinned = [ref for ref in uses if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref)]
    assert unpinned == []
    # Dependabot keeps the version comment in step with the SHA; a pin without one is hard to review.
    uncommented = re.findall(r"uses:\s*\S+@[0-9a-f]{40}[ \t]*$", workflow.read_text(encoding="utf-8"), re.MULTILINE)
    assert uncommented == []


def test_codeql_analyzes_python_and_actions_with_security_and_quality() -> None:
    codeql = CODEQL.read_text(encoding="utf-8")

    assert re.findall(r"- language: (\S+)", codeql) == ["python", "actions"]
    assert "security-events: write" in codeql
    assert "queries: security-and-quality" in codeql


BUILD_JOB_FORBIDDEN = ("--dev", "--all-extras", "--extra", "uvx", "--group dev", "twine")


def test_build_job_installs_no_development_package(jobs) -> None:
    run = "\n".join(step.get("run", "") for step in _steps(jobs["build"]))
    uses = "\n".join(step.get("uses", "") + step.get("with", "") for step in _steps(jobs["build"]))

    for forbidden in BUILD_JOB_FORBIDDEN:
        assert forbidden not in run, forbidden
    assert "uv sync --locked --only-group build --no-install-project" in run
    assert "uv build --no-build-isolation --out-dir dist/packages" in run
    assert "uv run" not in run.replace("uv run --no-project", "")
    assert "astral-sh/setup-uv@" in uses


BUILD_UV_COMMANDS = [
    'uv python install "$UV_PYTHON"',
    "uv sync --locked --only-group build --no-install-project",
    'uv run --no-project python scripts/release_notes.py "$PKG_VERSION" --output dist/RELEASE_NOTES.md',
    "uv build --no-build-isolation --out-dir dist/packages",
]


def test_build_job_runs_only_the_listed_uv_commands(jobs) -> None:
    """No other uv or uvx command, and no extra option, can add a package to the build job."""
    run = "\n".join(step.get("run", "") for step in _steps(jobs["build"]))
    commands = [line.strip() for line in run.splitlines() if re.search(r"(^|[\s;&|($`])uvx?(\s|$)", line.strip())]

    assert commands == BUILD_UV_COMMANDS
    for forbidden in ("pip install", "--all-groups", "--with"):
        assert forbidden not in run, forbidden


@pytest.mark.parametrize("workflow", sorted(WORKFLOWS.glob("*.yml")), ids=lambda path: path.name)
def test_every_setup_uv_step_pins_uv(workflow: Path) -> None:
    text = workflow.read_text(encoding="utf-8")
    steps = re.split(r"^\s*- (?=uses:|name:)", text, flags=re.MULTILINE)
    for step in steps:
        if "astral-sh/setup-uv@" in step:
            assert re.search(r"^\s+version: 0\.13\.6$", step, re.MULTILINE), workflow.name


def test_build_job_does_not_use_the_uv_cache_and_pins_uv(jobs) -> None:
    install = _step(jobs["build"], "Install uv")["with"]

    assert "enable-cache: false" in install
    assert "version: 0.13.6" in install
    for name in ("checks", "check-dist"):
        assert "version: 0.13.6" in _step(jobs[name], "Install uv")["with"], name


def test_nothing_runs_in_build_after_uv_build_except_the_hashes_and_the_upload(jobs) -> None:
    names = [step.get("name") for step in _steps(jobs["build"])]
    after = names[names.index("Build distributions") + 1 :]

    assert after == ["Generate SHA256SUMS", "Store verified distributions"]


def test_check_dist_checks_the_hashes_before_anything_else_runs_from_the_files(jobs) -> None:
    steps = _steps(jobs["check-dist"])
    names = [step.get("name") for step in steps]

    assert any(step.get("uses", "").startswith("actions/download-artifact@") for step in steps)
    assert names.index("Fetch distributions") < names.index("Verify distribution digests")
    assert (
        _step(jobs["check-dist"], "Verify distribution digests")["run"].strip()
        == "cd dist/packages && sha256sum -c ../SHA256SUMS"
    )
    assert names.index("Verify distribution digests") < names.index("Validate distribution metadata")
    assert names.index("Verify distribution digests") < names.index("Smoke installed wheel")


def test_twine_comes_from_a_hash_list_and_no_job_uses_uvx(jobs) -> None:
    run = _step(jobs["check-dist"], "Install twine from the hash list")["run"]

    assert "uv pip install" in run
    assert "--require-hashes -r requirements/release-check.txt" in run
    assert (
        _step(jobs["check-dist"], "Validate distribution metadata")["run"].strip()
        == "'\"$RUNNER_TEMP/twine-env/bin/twine\" check dist/packages/*'"
    )
    assert "uvx" not in RELEASE.read_text(encoding="utf-8").replace("`uvx`", "")
    listing = (WORKFLOWS.parents[1] / "requirements" / "release-check.txt").read_text(encoding="utf-8")
    assert "twine==7.0.0" in listing
    assert "--hash=sha256:" in listing


def test_every_steps_reference_has_a_step_with_that_id_in_the_same_job(jobs) -> None:
    for name, job in jobs.items():
        text = "\n".join(job)
        ids = set(re.findall(r"^\s+id:\s*(\S+)\s*$", text, re.MULTILINE))
        used = set(re.findall(r"\bsteps\.([\w-]+)\.", text))
        assert used <= ids, (name, used - ids)


def test_the_release_groups_are_in_pyproject_and_not_installed_by_default() -> None:
    import tomllib

    root = tomllib.loads((WORKFLOWS.parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    groups = root["dependency-groups"]

    assert groups["build"] == ["hatchling"]
    assert groups["readme-check"] == ["markdown-it-py>=4.0"]
    assert "release-check" not in groups
    assert root.get("tool", {}).get("uv", {}).get("default-groups") is None


def test_the_upload_jobs_compare_sha256sums_with_the_build_output_first(jobs) -> None:
    assert "sums_sha256: ${{ steps.sums.outputs.sums_sha256 }}" in "\n".join(jobs["build"])
    for name in ("publish", "github-release"):
        steps = _steps(jobs[name])
        names = [step.get("name") for step in steps]
        check = _step(jobs[name], "Verify SHA256SUMS against the build job")
        assert "EXPECTED_SUMS_SHA256: ${{ needs.build.outputs.sums_sha256 }}" in check["env"]
        assert _fails_when(check["run"], '[ -z "$EXPECTED_SUMS_SHA256" ] || [ "$actual" != "$EXPECTED_SUMS_SHA256" ]')
        assert "sha256sum dist/SHA256SUMS" in check["run"]
        assert _fails_when(check["run"], '[ "$listed" != "$present" ]')
        assert "build" in (_scalar(jobs[name], "needs", 4) or "")
        assert names.index("Verify SHA256SUMS against the build job") < names.index("Verify distribution digests")


def test_check_dist_installs_only_the_readme_checker_group(jobs) -> None:
    run = "\n".join(step.get("run", "") for step in _steps(jobs["check-dist"]))

    assert "uv sync --locked --only-group readme-check --no-install-project" in run
    assert "--dev" not in run
    assert "--extra" not in run


def test_jobs_that_run_development_packages_have_only_read_access(jobs) -> None:
    for name in ("checks", "check-dist"):
        assert _mapping(jobs[name], "permissions", 4) == {"contents": "read"}, name


def test_no_step_of_build_or_check_dist_is_switched_off(jobs) -> None:
    for name in ("build", "check-dist"):
        assert [step.get("name") for step in _steps(jobs[name]) if "if" in step] == [], name


def test_github_release_checks_the_release_notes_against_the_build_output(jobs) -> None:
    check = _step(jobs["github-release"], "Verify the release notes against the build job")

    assert "EXPECTED_NOTES_SHA256: ${{ needs.build.outputs.release_notes_sha256 }}" in check["env"]
    assert _fails_when(check["run"], '[ -z "$EXPECTED_NOTES_SHA256" ] || [ "$actual" != "$EXPECTED_NOTES_SHA256" ]')
    names = [step.get("name") for step in _steps(jobs["github-release"])]
    assert names.index("Verify the release notes against the build job") < names.index("Create GitHub release")


def test_the_extra_file_check_sees_every_entry_under_dist_packages(jobs) -> None:
    for name in ("publish", "github-release"):
        run = _step(jobs[name], "Verify SHA256SUMS against the build job")["run"]
        assert "find . -mindepth 1" in run, name

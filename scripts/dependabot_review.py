#!/usr/bin/env python3
"""Decide whether a Dependabot pull request may merge with no person.

Version 1 of the Dependabot standard. Each repository copies this file
unchanged and passes its own values as arguments. The script reads lockfiles
as data and never installs or runs code from the pull request. Run it from
the default branch. Only --apply merges, and only after the required checks
pass. Uses the Python standard library only.

Exit 0: eligible, or manual merge required. Exit 1: integrity error, or a
GitHub, PyPI or parse error. Exit 2: bad arguments.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

# A release this new could still be yanked or found compromised, so it
# waits for a manual merge.
MIN_RELEASE_AGE = timedelta(days=3)
DEPENDABOT_ID = 49699333
DEPENDABOT_LOGIN = "dependabot[bot]"
COMMITTER_LOGIN = "web-flow"


@dataclass(frozen=True)
class Policy:
    package: str
    trusted: frozenset[str]
    required_checks: frozenset[str]


def normalize(name: str) -> str:
    """Return the PEP 503 form of a package name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def gh_json(endpoint: str) -> Any:
    """Read-only GitHub API call. The script never writes through the API."""
    result = subprocess.run(
        ["gh", "api", endpoint],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout)


def pr_identity(pr: dict[str, Any], repo: str) -> bool:
    user = pr["user"] or {}
    return (
        user.get("id") == DEPENDABOT_ID
        and user.get("login") == DEPENDABOT_LOGIN
        and user.get("type") == "Bot"
        and pr["state"] == "open"
        and not pr["draft"]
        and pr["base"]["ref"] == "main"
        and pr["base"]["repo"]["full_name"] == repo
        and pr["head"].get("repo") is not None
        and pr["head"]["repo"]["full_name"] == repo
        and pr["head"]["ref"].startswith("dependabot/uv/")
    )


def commits_by_dependabot(commits: list[dict[str, Any]], expected_count: int) -> bool:
    """True only when Dependabot made every commit and none is missing."""
    return len(commits) == expected_count > 0 and all(
        (commit.get("author") or {}).get("id") == DEPENDABOT_ID
        and (commit.get("author") or {}).get("login") == DEPENDABOT_LOGIN
        and (commit.get("committer") or {}).get("login") == COMMITTER_LOGIN
        and ((commit.get("commit") or {}).get("verification") or {}).get("verified") is True
        and len(commit.get("parents") or []) == 1
        for commit in commits
    )


def read_commits(repo: str, number: int) -> list[dict[str, Any]]:
    result = subprocess.run(
        ["gh", "api", "--paginate", f"repos/{repo}/pulls/{number}/commits?per_page=100"],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    # With --paginate, gh prints one JSON array for each page, one after another.
    decoder = json.JSONDecoder()
    text, position, commits = result.stdout, 0, []
    while position < len(text):
        if text[position].isspace():
            position += 1
            continue
        page, position = decoder.raw_decode(text, position)
        commits.extend(page)
    return commits


def _packages(lock: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    packages: dict[str, list[dict[str, Any]]] = {}
    for package in lock["package"]:
        packages.setdefault(normalize(package["name"]), []).append(package)
    for resolutions in packages.values():
        resolutions.sort(key=lambda package: json.dumps(package, sort_keys=True))
        if len({json.dumps(package, sort_keys=True) for package in resolutions}) != len(
            resolutions
        ):
            raise ValueError("Duplicate package resolution")
    return packages


def _root(packages: dict[str, list[dict[str, Any]]], policy: Policy) -> dict[str, Any]:
    roots = packages.get(normalize(policy.package), [])
    if len(roots) != 1:
        raise ValueError("Project is missing or has multiple resolutions")
    return roots[0]


def _protected_packages(root: dict[str, Any], packages: dict[str, list[dict[str, Any]]]) -> set[str]:
    """Every package on a path from a runtime dependency, an optional extra or
    a dependency group other than `dev`, e.g., the `build` group that the
    release build installs. A trusted tool on such a path could change what
    users install or what the release publishes."""
    dependencies = list(root.get("dependencies", []))
    for optional in root.get("optional-dependencies", {}).values():
        dependencies.extend(optional)
    for group, members in root.get("dev-dependencies", {}).items():
        if normalize(group) != "dev":
            dependencies.extend(members)
    pending = [normalize(dependency["name"]) for dependency in dependencies]
    visited: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in visited:
            visited.add(name)
            # Conservatively consider every platform/Python resolution.
            for package in packages[name]:
                pending.extend(
                    normalize(dependency["name"]) for dependency in package.get("dependencies", [])
                )
                for optional in package.get("optional-dependencies", {}).values():
                    pending.extend(normalize(dependency["name"]) for dependency in optional)
    return visited


def _valid_artifact(artifact: dict[str, Any], name: str, version: str, *, wheel: bool) -> bool:
    url = urlsplit(artifact["url"])
    filename = unquote(url.path.rsplit("/", 1)[-1])
    prefix = f"{name.replace('-', '_')}-{version}"
    valid_filename = (
        filename.startswith(f"{prefix}-") and filename.endswith(".whl")
        if wheel
        else filename in {f"{prefix}.tar.gz", f"{prefix}.zip", f"{name}-{version}.tar.gz"}
    )
    return (
        url.scheme == "https"
        and url.netloc == "files.pythonhosted.org"
        and not url.query
        and not url.fragment
        and valid_filename
        and re.fullmatch(r"sha256:[a-f0-9]{64}", artifact["hash"]) is not None
        and type(artifact["size"]) is int
        and artifact["size"] > 0
    )


def review_locks(before: dict[str, Any], after: dict[str, Any], policy: Policy) -> tuple[bool, str]:
    """Approve only trusted direct dev tools with a forward minor or patch update."""
    old, new = _packages(before), _packages(after)
    root = _root(old, policy)  # a wrong --package must fail, not give "manual"
    if {key: value for key, value in before.items() if key != "package"} != {
        key: value for key, value in after.items() if key != "package"
    }:
        return False, "Lockfile settings changed"
    if old.keys() != new.keys():
        return False, "Packages were added or removed"
    trusted = {normalize(name) for name in policy.trusted}
    changed = sorted(name for name in old if old[name] != new[name])
    if not changed or not set(changed) <= trusted:
        return False, "Changes are outside the list of trusted tools"
    dev = {
        normalize(item["name"])
        for group, members in root.get("dev-dependencies", {}).items()
        if normalize(group) == "dev"
        for item in members
    }
    protected = _protected_packages(root, old)
    updates = []
    for name in changed:
        if len(old[name]) != 1 or len(new[name]) != 1:
            return False, f"{name} has multiple resolutions; manual review required"
        previous, updated = old[name][0], new[name][0]
        if name not in dev or name in protected:
            return False, f"{name} is not exclusively a direct development dependency"
        versions = [
            re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", package["version"], re.ASCII)
            for package in (previous, updated)
        ]
        if any(match is None for match in versions):
            return False, f"{name} has a prerelease, postrelease, or nonstandard version"
        old_version, new_version = [
            tuple(map(int, match.groups())) for match in versions if match is not None
        ]
        if old_version[0] != new_version[0] or new_version <= old_version:
            return False, f"{name} is not a forward minor or patch update"
        # A trusted tool that does not look like PyPI data is an integrity
        # error, not a manual merge.
        if updated.get("source") != {"registry": "https://pypi.org/simple"}:
            raise ValueError(f"{name} is not from PyPI")
        allowed_fields = {"version", "sdist", "wheels"}
        if {key: value for key, value in previous.items() if key not in allowed_fields} != {
            key: value for key, value in updated.items() if key not in allowed_fields
        }:
            return False, f"{name} dependency metadata changed"
        if "sdist" not in updated or not updated.get("wheels"):
            return False, f"{name} is missing distribution artifacts"
        if not _valid_artifact(updated["sdist"], name, updated["version"], wheel=False) or not all(
            _valid_artifact(artifact, name, updated["version"], wheel=True)
            for artifact in updated["wheels"]
        ):
            raise ValueError(f"{name} has unexpected artifact URLs or hashes")
        updates.append(f"{name} {previous['version']} -> {updated['version']}")
    return True, "; ".join(updates)


def read_lock(repo: str, sha: str) -> dict[str, Any]:
    content = gh_json(f"repos/{repo}/contents/uv.lock?ref={sha}")
    if content["type"] != "file" or content["encoding"] != "base64" or content["size"] > 1_000_000:
        raise ValueError("Unsupported lockfile size or encoding")
    return tomllib.loads(base64.b64decode(content["content"]).decode("utf-8"))


def verify_pypi_artifacts(
    before: dict[str, Any], after: dict[str, Any], *, now: datetime | None = None
) -> str | None:
    """Compare every changed artifact with the registry's published metadata.

    Mismatched or yanked artifacts raise. A release younger than
    MIN_RELEASE_AGE returns the reason it must wait for a manual merge.
    """
    now = now or datetime.now(UTC)
    too_new = []
    old, new = _packages(before), _packages(after)
    for name, resolutions in new.items():
        if resolutions == old[name]:
            continue
        package = resolutions[0]
        # Called only after review_locks: the name is trusted and the version
        # is numeric, so PR data cannot select another host or endpoint.
        with urlopen(
            f"https://pypi.org/pypi/{name}/{package['version']}/json", timeout=30
        ) as response:
            published = json.load(response)
        artifacts = {item["url"]: item for item in published["urls"]}
        for artifact in [package["sdist"], *package["wheels"]]:
            match = artifacts.get(artifact["url"])
            if (
                match is None
                or match["yanked"]
                or artifact["hash"] != f"sha256:{match['digests']['sha256']}"
                or artifact["size"] != match["size"]
            ):
                raise ValueError("Artifact differs from PyPI metadata or has been yanked")
            uploaded = datetime.fromisoformat(match["upload_time_iso_8601"])
            if uploaded.tzinfo is None:
                raise ValueError("PyPI upload time has no timezone")
            if now - uploaded < MIN_RELEASE_AGE:
                too_new.append(name)
    if too_new:
        days = MIN_RELEASE_AGE.days
        return f"{', '.join(sorted(set(too_new)))} was released less than {days} days ago"
    return None


def evaluate_pr(repo: str, pr: dict[str, Any], policy: Policy) -> tuple[bool, str]:
    if not pr_identity(pr, repo):
        return False, "PR identity or branch is outside the automated policy"
    commits = read_commits(repo, pr["number"])
    if not commits_by_dependabot(commits, pr["commits"]) or (
        commits[-1]["sha"] != pr["head"]["sha"]
    ):
        return False, "Not every commit on the branch is a verified Dependabot commit"
    # A single-file response cannot be truncated by GitHub's file-list limit.
    if pr["changed_files"] != 1:
        return False, "Only uv.lock may change"
    files = gh_json(f"repos/{repo}/pulls/{pr['number']}/files")
    if len(files) != 1 or files[0]["filename"] != "uv.lock" or files[0]["status"] != "modified":
        return False, "Only an existing uv.lock may be modified"
    before, after = read_lock(repo, pr["base"]["sha"]), read_lock(repo, pr["head"]["sha"])
    eligible, reason = review_locks(before, after, policy)
    if eligible and (wait := verify_pypi_artifacts(before, after)):
        return False, wait
    return eligible, reason


def checks_ready(repo: str, number: int, required: frozenset[str]) -> bool:
    result = subprocess.run(
        ["gh", "pr", "checks", str(number), "--repo", repo, "--required", "--json", "name,state"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    # gh returns 1 for failing checks and 8 for pending checks. Invalid API
    # responses still raise; missing required check names never count as ready.
    if not result.stdout.strip():
        if result.returncode == 1 and "no required checks reported" in result.stderr:
            return False  # nothing has reported yet; a later completion retries
        raise subprocess.CalledProcessError(
            result.returncode, result.args, result.stdout, result.stderr
        )
    checks = json.loads(result.stdout)
    return (
        result.returncode == 0
        and {check["name"] for check in checks} >= required
        and all(check["state"] == "SUCCESS" for check in checks)
    )


def merge(repo: str, pr: dict[str, Any]) -> None:
    """Squash-merge the reviewed commit. Never approves the PR."""
    current = gh_json(f"repos/{repo}/pulls/{pr['number']}")
    if current["head"]["sha"] != pr["head"]["sha"] or current["base"]["sha"] != pr["base"]["sha"]:
        raise ValueError("PR changed during review; wait for a fresh policy run")
    if not pr_identity(current, repo):
        raise ValueError("PR identity changed during review")
    # Compare with the current main, not the base commit the PR recorded.
    comparison = gh_json(f"repos/{repo}/compare/main...{pr['head']['sha']}")
    if (
        comparison["behind_by"] != 0
        or comparison["status"] != "ahead"
        or comparison["merge_base_commit"]["sha"] != pr["base"]["sha"]
    ):
        print("PR does not contain current main; wait for a branch update and fresh CI")
        return
    subprocess.run(
        [
            "gh",
            "pr",
            "merge",
            str(pr["number"]),
            "--repo",
            repo,
            "--squash",
            "--match-head-commit",
            pr["head"]["sha"],
        ],
        check=True,
        timeout=60,
    )


def resolve_pr(repo: str, event: dict[str, Any]) -> tuple[int | None, str | None]:
    if "workflow_run" in event:
        run = event["workflow_run"]
        if (
            run["event"] != "pull_request"
            or run["conclusion"] != "success"
            or (run["head_repository"] or {}).get("full_name") != repo
        ):
            return None, None
        sha = run["head_sha"]
        matches = [
            pr
            for pr in gh_json(f"repos/{repo}/commits/{sha}/pulls?per_page=100")
            if pr["state"] == "open"
            and pr["head"]["sha"] == sha
            and pr["base"]["ref"] == "main"
            and (pr["head"].get("repo") or {}).get("full_name") == repo
        ]
        return (matches[0]["number"], sha) if len(matches) == 1 else (None, None)
    if "pull_request" in event:
        return event["pull_request"]["number"], event["pull_request"]["head"]["sha"]
    return None, None


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--package", required=True, help="name of the project in uv.lock")
    parser.add_argument("--trusted", action="append", required=True, metavar="NAME")
    parser.add_argument("--required-check", action="append", required=True, metavar="NAME")
    parser.add_argument("--pr", type=int)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", args.repo):
        parser.error("--repo must look like OWNER/NAME")
    if args.pr is not None and args.pr < 1:
        parser.error("--pr must be a positive number")
    if args.pr is None and not os.environ.get("GITHUB_EVENT_PATH"):
        parser.error("without --pr, GITHUB_EVENT_PATH must be set")
    for value in [args.package, *args.trusted]:
        if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?", value):
            parser.error("--package and --trusted need exact package names")
    if not all(value.strip() for value in args.required_check):
        parser.error("--required-check must not be empty")
    environment_repo = os.environ.get("GITHUB_REPOSITORY")
    if environment_repo and environment_repo.lower() != args.repo.lower():
        parser.error(f"--repo {args.repo} differs from GITHUB_REPOSITORY {environment_repo}")
    return args


def run(args: argparse.Namespace) -> int:
    policy = Policy(
        package=args.package,
        trusted=frozenset(normalize(name) for name in args.trusted),
        required_checks=frozenset(args.required_check),
    )
    number = args.pr
    expected_sha = None
    if number is None:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        number, expected_sha = resolve_pr(args.repo, event)
    if number is None:
        print("No current PR matches this event; no action")
        return 0
    pr = gh_json(f"repos/{args.repo}/pulls/{number}")
    if expected_sha is not None and pr["head"]["sha"] != expected_sha:
        print("Stale event; wait for a fresh policy run")
        return 0
    eligible, reason = evaluate_pr(args.repo, pr, policy)
    result = {"pr": number, "head_sha": pr["head"]["sha"], "eligible": eligible, "reason": reason}
    print(json.dumps(result))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        verdict = "eligible for auto-merge" if eligible else "manual merge required"
        with Path(summary).open("a") as stream:
            stream.write(f"### Dependabot policy review\n\nPR #{number}: {verdict}.\n\n{reason}\n")
    if eligible and args.apply:
        if checks_ready(args.repo, number, policy.required_checks):
            merge(args.repo, pr)
        else:
            print("Required CI checks are not all successful; a later completion will retry")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)  # bad arguments exit 2
    try:
        return run(args)
    except (
        LookupError,
        AttributeError,
        ValueError,
        TypeError,
        OSError,
        http.client.HTTPException,
        subprocess.SubprocessError,
    ) as error:
        # API and parse errors fail closed rather than silently falling back.
        print(f"Dependabot review failed: {type(error).__name__}: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError):
            # Commands contain endpoints and public SHAs, never the token.
            print(
                f"Failed command: {' '.join(error.cmd[:3])} (exit {error.returncode})",
                file=sys.stderr,
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())

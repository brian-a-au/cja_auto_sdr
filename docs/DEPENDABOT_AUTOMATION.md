# Dependabot review and auto-merge

This repository follows version 1 of the
[Dependabot standard](https://github.com/brian-a-au/bau-claude-skills/blob/main/standards/dependabot-v1.md).
The standard says which updates merge with no person and which wait for the owner. This page
says how the repository does it.

## What merges with no person

Only a minor or patch update of a trusted tool can merge with no person. The trusted tools are
`ruff`, `pytest`, `pytest-cov` and `pytest-xdist`. Every other update waits for the owner:
runtime dependencies, GitHub Actions, major updates and every update to `requirements/`.

## The config

`.github/dependabot.yml` has three ecosystems.

| Ecosystem | Day | Wait after a release | Groups | Prefix |
|---|---|---|---|---|
| `uv` | Monday | 4 days | `dev-minor-and-patch` (the trusted tools), then `runtime-minor-and-patch` | `build` |
| `github-actions` | Wednesday | 7 days | `actions-minor-and-patch` | `ci` |
| `pip`, folder `/requirements` | Friday | 4 days | `release-tools-minor-and-patch` | `build` |

A major update is in no group, so it gets its own pull request. The `pip` entry keeps the hashed
`twine` pin in `requirements/release-check.txt` current. A release tool is never a trusted tool,
so the owner merges these updates. The lockfile groups `build` and `readme-check` are not trusted
tools either.

## The review script

`scripts/dependabot_review.py` is a copy of the shared script in bau-claude-skills. Do not edit
it here. `scripts/dependabot_review.SOURCE.json` records the commit and the SHA-256 of the copy,
and `test_review_script_matches_the_standard` checks the copy against that hash. To update the
copy, run `python3 standards/sync_dependabot.py <this folder>` in bau-claude-skills, then commit
both files. `ruff` skips the file on purpose.

The script reads the lockfile of `main` and the lockfile of the pull request as data. It never
installs a package from the pull request. It allows a merge with no person only when every rule
of the standard holds, and it does not approve the pull request. When a rule about the kind of
update does not hold, the check passes with "manual merge required". When a file does not match
PyPI, or the script cannot read an API, the check fails.

## The workflows

`dependabot-policy.yml` runs the script on every pull request, with read-only permissions and the
script of the base commit.

`dependabot-auto-merge.yml` starts when one of the workflows that make a required check
completes, for a branch that starts with `dependabot/uv/`. It runs the script of `main` and
merges with `gh pr merge --squash --match-head-commit` only when every required check passed on
the current head and the branch is not behind `main`. It uses no `--auto` and only the built-in
`GITHUB_TOKEN`. To review an older pull request again, run:

```bash
gh workflow run dependabot-auto-merge.yml --ref main -f pr=<number>
```

The required checks are listed with `--required-check` in both workflows. When the required
checks of `main` change, change both lists and the list of workflows in `on.workflow_run`.

## Keeping pull requests up to date

`main` requires an up-to-date branch. When an update is behind `main`, comment
`@dependabot rebase` on it. Do not use the "Update branch" button or `gh pr update-branch`. Such
a push adds a commit that Dependabot did not make, and the update then needs a manual merge.

## Repository settings

The settings are in the standard, section "Repository settings". `dependabot-policy` and
`dependency-review` are required checks, and GitHub Actions cannot approve pull requests.

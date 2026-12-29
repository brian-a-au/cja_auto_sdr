# Releasing

How to cut a release of `cja-auto-sdr` and publish it to [PyPI](https://pypi.org/project/cja-auto-sdr/).

> The tag is the release decision. Pushing a signed tag `v<version>` publishes the release to PyPI and creates the GitHub release, with no further approval. The maintainer's go for the exact merge commit therefore comes before the tag. The maintainer pushes the tag, or asks a coding agent in the session to push it. Unattended runs never publish, e.g. scheduled jobs, CI, or `--agent-mode` runs. See [AGENTS.md](AGENTS.md#releasing).

## How publishing works

`.github/workflows/release.yml` runs when a tag that matches `v*.*.*` is pushed. It has six jobs, and no job waits for a person.

1. `checks` runs on every trigger. It is the only job that installs the development packages. It does these checks:
   - Checks that the tagged commit is on `main`, and that the tag is an annotated tag whose signature GitHub verifies. GitHub rulesets cannot require a signed tag, so the workflow checks it.
   - Checks that the tag is `v` plus the version in `src/cja_auto_sdr/core/version.py`.
   - Runs `scripts/check_version_sync.py --require-tag`. This checks every version reference, checks that the tag exists, and checks that the tag ref matches the version.
   - Runs `scripts/update_test_counts.py --check` and `scripts/check_pypi_readme_links.py README.md`.
   - Runs Ruff, the unit tests with the 95% coverage gate, and the integration, end-to-end, slow, and smoke tests.
2. `build` runs after `checks`. It installs only the build backend, `hatchling`, from the lockfile group `build`, and it does not use the `setup-uv` cache. It runs `scripts/release_notes.py`, which fails when `CHANGELOG.md` has no section, or an empty section, for the version. The section becomes the GitHub release notes. Then it builds the wheel and the source package with `uv build --no-build-isolation`, writes `SHA256SUMS`, and stores the packages, the sums, and the release notes as the `dist` artifact. Nothing else runs after the build.
3. `check-dist` runs after `build`. It checks the sums first. Then it runs `twine check` (installed from `requirements/release-check.txt`, which has a hash for each package) and the README link check on the built files, checks that the built file names match the version, compares the contents of the packages with the files in git (`scripts/check_dist.py contents`), and installs the wheel into a new environment. There it runs `cja_auto_sdr --help` and `--version`, and it checks that the installed tool finds credentials in the working folder and in a profile (`scripts/check_dist.py smoke`).
4. `publish` runs only for a tag push, and only when `build` and `check-dist` passed. It uses the `pypi` environment, which allows only release tags and has no required reviewer. It checks that `SHA256SUMS` has the hash that `build` gave as an output, checks the sums, and uploads the packages with Trusted Publishing (OIDC).
5. `github-release` runs after `publish`. It checks the `SHA256SUMS` hash and the sums again and creates the GitHub release. The release has the `CHANGELOG.md` section as its body, and the wheel, the source package, and `SHA256SUMS` as its files.
6. `verify-release` runs after `github-release`. It checks that the digests on PyPI equal the built files, that PyPI has a provenance for each file, and that the GitHub release holds the same files and `SHA256SUMS`. PyPI can take a short time to list a new file, so the job reads the PyPI listing up to 20 times while a built file is not listed yet. It fails at once when PyPI lists a file that was not built, or a file whose digest differs from the built file.

There are no stored API tokens. GitHub Actions makes a short-lived OIDC token, and PyPI checks it against the registered trusted publisher. The publisher is registered for owner `brian-a-au`, repository `cja_auto_sdr`, workflow `release.yml`, and environment `pypi`. Do not rename the workflow file or the environment, or PyPI rejects the upload.

## Runbook

### 1. Open a PR with the version bump

Update `src/cja_auto_sdr/core/version.py` and add a `CHANGELOG.md` section for the version. Then update the other version references. The full list is the [Version Bump Checklist](CLAUDE.md#version-bump-checklist), and `scripts/check_version_sync.py` checks all of them. Run these checks before you open the PR:

```bash
uv run python scripts/check_version_sync.py
uv run python scripts/release_notes.py
uv run python scripts/update_test_counts.py --check
uv build
uvx --from twine==7.0.0 twine check dist/*
uv run python scripts/check_pypi_readme_links.py dist/*
```

### 2. Merge the PR

`main` is protected, so merge through the PR once all required checks pass:

```bash
gh pr merge <number> --squash
```

The repository allows only squash merges. The merge makes one commit on `main`, and that commit is the merge commit that the next steps tag.

### 3. Optional dry run

In GitHub, open Actions, pick the `release` workflow, and click "Run workflow" on `main`. The dry run does every check in `checks`, `build` and `check-dist`, including the build and the installed-wheel smoke test. It skips the tag checks, `publish`, `github-release`, and `verify-release`, so it uploads nothing.

```bash
gh workflow run release.yml --ref main
```

### 4. Tag the merged commit

Push the tag only after the maintainer's go for this merge commit. The tag push publishes the release.

```bash
git switch main && git pull
git tag -s v<version> <merge commit> -m "Release v<version>"   # e.g. git tag -s v3.14.1 44f7f24 -m "Release v3.14.1"
git tag -v v<version>
git push origin v<version>
```

Pushing the tag starts `release.yml`. The tag must be signed and annotated, or `build` fails and nothing is uploaded.

### 5. Watch the run

`publish` starts as soon as `build` passes, and `github-release` and `verify-release` follow. Watch the run from the terminal:

```bash
gh run watch --workflow release.yml
```

### 6. Check PyPI and the GitHub release

- Check that the new version is on <https://pypi.org/project/cja-auto-sdr/>.
- Check that `gh release view v<version>` shows the CHANGELOG notes, the wheel, the source package, and `SHA256SUMS`.

## Releasing with a coding agent

A coding agent can do steps 4 to 6 when the maintainer asks for that release in the session. The agent uses the maintainer's `gh` login and signing key. The agent must have the maintainer's go for the version and the merge commit before it pushes the tag, because the tag push publishes the release. It must never push a release tag on its own.

After the tag is pushed, the agent finds the run and watches it to its end:

```bash
run_id="$(gh run list --workflow release.yml --branch v<version> --limit 1 --json databaseId --jq '.[0].databaseId')"
gh run watch "$run_id" --exit-status
```

## Notes

- **No tokens.** Publishing uses OIDC Trusted Publishing. There are no PyPI API tokens in the repository or in Actions secrets.
- **Protected tags.** Two rulesets guard the `v*` tags. The "Protect release tags" ruleset blocks deleting, force pushing, and updating a `v*` tag, and it has no bypass. The "Restrict release tag creation to owner" ruleset lets only the maintainer's account create a `v*` tag.
- **Tag and version guard.** The `build` job fails when the tag does not match the version in `version.py`, so a wrong tag cannot publish.
- **PyPI is immutable.** You can never upload a version again or overwrite it, and you cannot reuse a deleted version number. Bump the version for every publish, and never move an existing tag.
- **A failed run.** If `build` fails, nothing is uploaded. Fix the problem in a new PR with a new version, because the old tag cannot move. If `github-release` or `verify-release` fails after `publish` passed, the version is already on PyPI. Read the log first, then rerun the failed job from the run page. No real release of this repository has needed such a rerun yet.
- **Docs and CI-only changes need no release.** Changes that do not affect the published package, e.g. a workflow change, ship by merging to `main` with no version bump, tag, or publish.

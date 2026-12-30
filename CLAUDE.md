# Project Notes for Claude

> For agent and automation tool contracts, see [AGENTS.md](AGENTS.md).

## Python Version

This project supports **Python 3.11+** (`requires-python = ">=3.11"`). CI runs the full unit suite on 3.11, 3.12, 3.13, 3.14, and 3.15; the 95% coverage gate runs on 3.14.

Do not use syntax or stdlib APIs newer than 3.11 in `src/`, `tests/`, or `scripts/`. That rules out PEP 758 bare `except A, B:` (write `except (A, B):`), PEP 695 type parameters and `type` aliases (use `TypeVar`, `ParamSpec`, `TypeAlias`), and APIs such as `itertools.batched`, `typing.override`, `Path.walk`, `copy.replace`, and `warnings.deprecated`. Every module under `src/` starts with `from __future__ import annotations`. For existence checks on user-chosen paths, use `os.path.exists`/`isdir`/`isfile`/`islink`; before 3.14, the `pathlib` versions raise `PermissionError` under a directory the user cannot search.

> **Note:** Ruff's `target-version` is set to `py311` in `pyproject.toml`, matching the runtime floor, so it rejects newer syntax.

## Project Overview

CJA SDR Generator — a CLI tool for generating Solution Design Reference (SDR) documentation from Adobe Customer Journey Analytics data views. Supports single data view SDR generation, batch processing, org-wide analysis, diff comparison, inventory extraction, and discovery commands.

## Key Details

- Package manager: **uv**
- Build system: **hatchling** (dynamic version from `src/cja_auto_sdr/core/version.py`)
- Entry points: `cja_auto_sdr` and `cja-auto-sdr` (both via `__main__:main`)
- Current version: v3.19.1
- Tests: a **95% coverage gate**. The current test count is in `tests/README.md`, which `scripts/update_test_counts.py` keeps up to date
- Dependencies: cjapy, numpy, pandas, xlsxwriter, tqdm, python-dotenv, requests
- Optional deps: scipy (clustering), argcomplete (completion), notion-client (notion). The `env` extra still lists python-dotenv so that `cja-auto-sdr[env]` installs
- Credentials standard: the tool meets Levels 1, 2 and 3 of the Adobe credentials standard v1. `known-differences.json` lists the one difference it keeps on purpose (L1.1, the `--config-json` shape), and `tests/standard_cases/` holds the shared cases (copied with `sync_cases.py`, do not edit by hand)

---

## Source Architecture

### Package Layout

```
src/cja_auto_sdr/
├── __init__.py              # Lazy forwarding (__version__, main → generator)
├── __main__.py              # Fast-path entry point
├── generator.py             # Main orchestrator (monolithic workhorse)
│
├── api/                     # API client, resilience & caching
│   ├── client.py            # CJA API wrapper
│   ├── sign_in.py           # Token request of the live test (--profile-test), with the standard's codes
│   ├── time_limits.py       # Time limit for the requests of cjapy
│   ├── dataview_listing.py  # list_data_views(): one page size for the whole package
│   ├── resilience.py        # Circuit breaker, retry with jitter, batching
│   ├── cache.py             # Response caching with TTL + size limits
│   ├── fetch.py             # Parallel fetching with worker optimization
│   ├── quality.py           # Core data quality validation engine
│   ├── quality_policy.py    # Quality policy metadata
│   ├── tuning.py            # API worker auto-tuning
│   └── validation.py        # API response validation helpers
│
├── cli/                     # Argument parsing & command dispatch
│   ├── agent_output.py      # Centralized agent-mode output contract resolver
│   ├── parser.py            # Complete argparse configuration
│   ├── execution.py         # CLI execution path coordination
│   ├── interactive.py       # Interactive profile/discovery helpers
│   ├── option_resolution.py # Long-option resolution (fast-path)
│   ├── standalone_policy.py # Prevalidation for fast-path flags
│   ├── mode_scoped_options.py # Mode-scoped option validation
│   ├── main.py              # Thin dispatcher
│   └── commands/
│       ├── discovery.py     # Central discovery extraction (canonical source)
│       ├── list.py          # List commands (backwards-compat re-exports)
│       ├── config.py        # --config-status, --validate-config, --sample-config
│       ├── show_config.py   # --show-config: the config check of the credentials standard
│       └── stats.py         # Stats and diagnostics
│
├── core/                    # Utilities, constants & configuration
│   ├── version.py           # __version__ (single source of truth)
│   ├── constants.py         # CLI defaults (BANNER_WIDTH=80, worker limits, cache TTL)
│   ├── config.py            # SDR generation config dataclass
│   ├── config_validation.py # Config validation helpers
│   ├── colors.py            # Console color formatting
│   ├── credentials.py       # The credential lookup of rule L3.1 (lookup_credential, CredentialResolver)
│   ├── credential_notices.py # Client ID mask, notice/warning lines, file modes, the Notion settings from .env
│   ├── exit_codes.py        # Exit code definitions + explainer
│   ├── exceptions.py        # Custom exception hierarchy
│   ├── advisories.py        # Advisory system for actionable warnings
│   ├── advisory_builders.py # Advisory builder helpers
│   ├── discovery_exceptions.py  # Discovery-specific exceptions
│   ├── discovery_payloads.py    # Discovery payload classification
│   ├── discovery_normalization.py # Normalization helpers
│   ├── error_policies.py    # Error handling policies
│   ├── json_io.py           # Atomic JSON read/write
│   ├── text.py              # cut_text(): cut a text with a visible mark
│   ├── pools.py             # cancel_on_error(): worker pool that drops queued work on an error
│   ├── lazy.py              # make_getattr() factory for lazy forwarding
│   ├── logging.py           # Structured logging with emit_diagnostic()
│   ├── perf.py              # Performance timing utilities
│   ├── profiles.py          # Multi-org profile management
│   └── locks/               # Concurrent org-report locking
│       ├── manager.py       # Lock manager
│       └── backends.py      # File/process lock backends
│
├── diff/                    # Snapshot comparison
│   ├── cli.py               # Diff CLI argument handling
│   ├── commands.py          # Diff command orchestration
│   ├── comparator.py        # Component-level diff engine
│   ├── models.py            # Diff result models
│   ├── snapshot.py          # Snapshot CRUD
│   ├── git.py               # Git integration for snapshots
│   └── writers.py           # Thin delegator → output.diff
│
├── inventory/               # Component inventory extraction
│   ├── calculated_metrics.py # CM extraction & complexity scoring
│   ├── derived_fields.py    # DF extraction with logic summary
│   ├── segments.py          # Segment extraction with complexity
│   ├── utils.py             # Shared inventory utilities
│   ├── vocabulary.py        # Names of the CJA functions, shared by the three parsers
│   └── summary.py           # Delegator
│
├── org/                     # Organization-wide analysis
│   ├── analyzer.py          # Core org report engine
│   ├── models.py            # Org report data models
│   ├── cache.py             # Org report caching
│   ├── snapshot_utils.py    # Org snapshot helpers
│   ├── trending.py          # Drift detection & window queries
│   ├── identifiers.py       # Component ID helpers
│   └── writers/             # Org report renderers
│       ├── __init__.py      # Re-export layer (backwards compat)
│       ├── compat.py        # Override stacking & legacy compat routing
│       ├── common.py        # Shared writer helpers
│       ├── trending.py      # Trending/drift renderers
│       ├── console.py       # Console output writer
│       ├── json.py          # JSON output writer
│       ├── excel.py         # Excel output writer
│       ├── markdown.py      # Markdown output writer
│       ├── html.py          # HTML output writer
│       └── csv.py           # CSV output writer
│
├── output/                  # Output generation
│   ├── protocols.py         # Writer protocol definitions
│   ├── registry.py          # Format registry
│   ├── run_summary.py       # Run summary output helpers
│   ├── excel.py             # Shared Excel formatting utilities
│   ├── notion_registry.py   # Notion page registry (tracks published pages)
│   ├── notion_database.py   # Notion database integration helpers
│   ├── notion_org_publisher.py # Org-report Notion publisher
│   ├── writers/             # Format writers (csv, excel, json, html, markdown, notion)
│   ├── sdr/                 # SDR document generators
│   ├── ossie/               # Apache Ossie model and portability report (--format ossie)
│   ├── diff/                # Diff renderers (console, grouped, csv, json, html, excel, markdown, pr_comment)
│   └── inventory/           # Inventory summary display
│
└── pipeline/                # Batch processing
    ├── batch.py             # Worker pool coordination
    ├── single.py            # Single data view wrapper
    ├── dry_run.py           # Dry-run mode
    ├── models.py            # Pipeline result models
    └── workers.py           # Worker pool management
```

### Key Architectural Patterns

**Fast-path entry (`__main__.py`):** Handles lightweight flags (`--version`, `--help`, `--exit-codes`, `--completion`, `--explain-exit-code`) in <100ms without importing heavy dependencies (pandas, cjapy, tqdm). Uses `_scan_option_tokens()` to detect flags before full argparse. Falls through to `generator.main()` for everything else.

**Lazy forwarding (`core/lazy.py`):** `make_getattr()` factory creates `__getattr__` handlers for subpackage `__init__.py` files. Avoids import cycles by deferring imports until attribute access. Used throughout all subpackages.

**Discovery system:** Centralized in `cli/commands/discovery.py` (canonical source). `cli/commands/list.py` re-exports for backwards compatibility. Discovery commands (`--list-dataviews`, `--list-connections`, `--list-datasets`) are mutually exclusive via `add_mutually_exclusive_group()`.

**CLI dispatch:** `main()` in generator.py uses a dict loop for discovery dispatch: `_discovery_commands = {'list_dataviews': list_dataviews, ...}`. All discovery/list commands share `_run_list_command()` boilerplate.

**Output routing:** `_emit_output()` handles file, stdout pipe, or console. Machine-readable errors go to stderr as JSON.

### CLI Modes

| Mode | Flag | Description |
|------|------|-------------|
| Single | `cja_auto_sdr <dv_id>` | Generate SDR for one data view |
| Batch | `--batch <ids...>` | Process multiple data views in parallel |
| Org-wide | `--org-report` | Analyze all data views in organization |
| Diff | `--diff <source> <target>` | Compare snapshots |
| Trending | `--trending-window N` | Drift detection over time window |
| Watch | `--watch <dv_ids...> --interval N` | Continuous monitoring loop |
| Discovery | `--list-dataviews` etc. | List available resources |
| Config | `--show-config`, `--config-status`, `--validate-config`, `--profile-*` | Profile/config management |
| Stats | `--stats` | Diagnostics and statistics |

Fast-path flags (no heavy imports): `--version`/`-V`, `--help`/`-h`, `--exit-codes`, `--explain-exit-code CODE`, `--completion {bash,zsh,fish}`

---

## CI & Quality

### Commands

```bash
uv run python scripts/check_all.py      # Every static CI check, in parallel (--fix repairs what it can)
uv run pytest tests/                    # Full test suite
uv run pytest tests/ -x -q              # Quick fail-fast run
uv run ruff check src/ tests/ scripts/ examples/           # Lint, same paths as CI
uv run ruff format --check src/ tests/ scripts/ examples/  # Format check (drop --check to rewrite files)
uv run python scripts/check_code_rules.py  # Project code rules CJA001 and up, see below
uv run mypy                             # Type check of src/, zero errors, no baseline file
uv run mypy --platform win32            # The same check for the Windows code paths
uv run pytest tests/ --order-seed random  # Run the tests in another order; the seed is printed
uv run pytest tests/ --collect-only -q  # Get accurate test count
```

### CI Workflows (`.github/workflows/`)

| Workflow | Purpose |
|----------|---------|
| `tests.yml` | Unit tests (95% coverage gate, `-n auto` xdist), integration/e2e/slow/Linux smoke tests, macOS/Windows smoke tests (3.14 on PRs, 3.11+3.14 on main), package build + no-extras + pip-on-3.11 install checks |
| `lint.yml` | Ruff check + format, project code rules (`scripts/check_code_rules.py`), mypy (also with `--platform win32`), README links, actionlint and shellcheck (pinned by `scripts/lint_tools.py`), lockfile check (`uv lock --check`) |
| `dependency-review.yml` | Blocks pull requests that introduce moderate-or-higher vulnerable dependencies |
| `dependabot-policy.yml` | Runs `scripts/dependabot_review.py` on pull requests to review the author and the actual lockfile changes |
| `dependabot-auto-merge.yml` | After the checks finish, runs the same review with `--apply` and merges, with no approval, the Dependabot PRs that pass the policy (see `docs/DEPENDABOT_AUTOMATION.md`) |
| `version-sync.yml` | `scripts/check_version_sync.py` — single source of truth for version consistency |
| `test-counts.yml` | Validates README test count inventory is current |
| `update-badges.yml` | Refreshes README coverage/test-count badges from the main `tests` run's `test-metrics` artifact (no re-run) |
| `release.yml` | Runs on a pushed `v*.*.*` tag. `checks` runs the release checks (signed annotated tag on a `main` commit, tag, version sync, test counts, README links), lint and the full test suite. `build` installs only `hatchling` (lockfile group `build`) and runs `uv build --no-build-isolation`. `check-dist` checks the hashes, runs `twine check` (from `requirements/release-check.txt`), the README link check on the built files and an installed-wheel smoke test. `publish` then uploads to PyPI over Trusted Publishing (OIDC) with no approval step. `github-release` creates the release with the CHANGELOG notes, and `verify-release` checks the PyPI digests, the provenance and the release assets. "Run workflow" is a dry run of `checks`, `build` and `check-dist` only |
| `codeql.yml` | CodeQL advanced setup for `python` and `actions` with `security-and-quality` queries, on PRs, pushes to `main`, and weekly. Default setup must stay off |

### Test Organization

- **Rules for tests:** `tests/hermetic.py` refuses network access and writes outside temporary folders. `tests/suite_rules.py` rejects sleeps, clock comparisons, tests without an assertion and mock clients without a spec. See `tests/README.md`
- **Markers:** `unit` (default, auto-applied), `integration`, `e2e`, `slow`, `smoke`, `run_summary_contract`
- **Auto-classification:** `conftest.py` applies markers from `category_rules.py` to all tests automatically
- **Parallelism:** Unit CI slice uses `pytest-xdist` (`-n auto`); no global xdist in `pytest.ini`
- **Coverage:** 95% gate on unit slice (`--cov-fail-under=95`)

### Test Conventions

- The mock of the CJA client is `make_cja_mock()` from `tests/cja_mock.py`, which has only the methods of the real client
- Mock pattern: `@patch('cja_auto_sdr.generator.cjapy')`, `@patch('cja_auto_sdr.generator.configure_cjapy')`
- Output capture: `capsys` (pytest built-in) for stdout/stderr
- File tests: `tmp_path` fixture for temporary directories
- Org fixtures: `rich_org_report_result()` in `conftest.py` for renderer/CLI tests

---

## Patch Release Gate (Recommended)

Run this verification sequence before tagging:

```bash
uv run pytest tests/ --collect-only -q                                            # 1. Verify test collection
uv run pytest -q tests/test_generator_mock_contract.py tests/test_backwards_compat.py tests/test_lazy_forwarding.py  # 2. Contract tests
uv run pytest tests/ -x -q                                                        # 3. Full suite
uv run ruff check src/ tests/ scripts/ examples/                                   # 4. Lint clean
uv run python scripts/check_code_rules.py                                          #    Code rules clean
uv run mypy && uv run mypy --platform win32                                        # 5. Types clean
```

---

## Version Bump Checklist

Canonical source: `src/cja_auto_sdr/core/version.py`

All of these files must be updated (validated by `scripts/check_version_sync.py` in CI):

1. `src/cja_auto_sdr/core/version.py` — `__version__` string
2. `tests/test_ux_features.py` — `test_version_is_the_release` assertion
3. `tests/test_output_content_validation.py` — version references in test fixtures
4. `CLAUDE.md` — "Current version" above
5. `docs/QUICK_REFERENCE.md` — version string in header
6. `docs/QUICKSTART_GUIDE.md` — version string in output example
7. `docs/CONFIGURATION.md` — version in the log sample and the JSON samples
8. `CHANGELOG.md` — new version entry (first `## [x.y.z]` heading)
9. `known-differences.json` — `tool_version`

### Release Process

> **Full runbook (source of truth):** [`RELEASING.md`](RELEASING.md).

1. Open a PR with the version bump and the `CHANGELOG.md` section.
2. Merge it with `gh pr merge <number> --squash`. `main` is protected.
3. Optionally, do a dry run: "Run workflow" on the `release` workflow, or `gh workflow run release.yml --ref main`. It uploads nothing.
4. Get the maintainer's go for the exact merge commit. Then tag it with a signed, annotated tag: `git tag -s v<version> <merge commit> -m "Release v<version>"`, check it with `git tag -v v<version>`, and run `git push origin v<version>`. The tag push starts `release.yml` and publishes to PyPI with no further approval. A plain or unsigned tag stops the run.
5. Watch the run to its end.
6. Check PyPI and the GitHub release (`gh release view v<version>`).

`release.yml` creates the GitHub release itself, so do not run `gh release create`.

---

## Releasing

Releasing publishes `cja-auto-sdr` to PyPI. The full runbook is [`RELEASING.md`](RELEASING.md).

- **Trigger:** pushing a `v*.*.*` tag starts `.github/workflows/release.yml`. It builds and checks the packages, uploads to PyPI with **Trusted Publishing (OIDC)**, and creates the GitHub release. There are no API tokens.
- **Names:** the PyPI trusted publisher is registered for workflow `release.yml` and environment `pypi`. Do not rename either.
- **Maintainer-approved:** the maintainer's go for the exact commit comes before the tag, because the tag push publishes. The maintainer pushes the tag, or asks an agent to do it in the session. An agent never pushes a release tag without that request, and unattended runs never publish (see [AGENTS.md](AGENTS.md#releasing) and [RELEASING.md](RELEASING.md#releasing-with-a-coding-agent)).
- **Docs/CI-only changes need no release** — merge to `main` with no version bump, tag, or publish.

---

## Test Count Tracking

Test counts appear in **2 places** and are validated by `test_update_test_counts.py` and CI workflow `test-counts.yml`:

1. `tests/README.md` — "Total: N comprehensive tests" line
2. `tests/README.md` — test count breakdown table total row

Always run `uv run pytest tests/ --collect-only -q` to get the accurate count before updating. The script `scripts/update_test_counts.py` can automate this (use `--check` for validation only).

---

## Documentation Sync Checklist

When adding new CLI flags, update these docs:

- `docs/CLI_REFERENCE.md` — a row in the options table of its topic (a test requires it)
- The guide of the feature (e.g. `DATA_QUALITY.md`, `DIFF_COMPARISON.md`, `CONFIGURATION.md`)
- `docs/QUICK_REFERENCE.md` — an example, only if many users need the option
- `tests/README.md` — tree listing and test count table (if new test files added)
- `tools/*.json` — tool manifests, if agents need the option
- `docs/agent-playbooks/*.md`, `examples/agent-workflows/*.sh`, `docs/AGENT_AUTOMATION.md` — only if a task there changes

### Rules for the Documentation

- Each topic has one main page, and the others link to it: options, environment variables and exit codes in `CLI_REFERENCE`; credentials and profiles in `CONFIGURATION`; Adobe Console steps in `QUICKSTART_GUIDE`; name matching in `DATA_VIEW_NAMES`; files and format aliases in `OUTPUT_FORMATS`; diff rules and the snapshot format in `DIFF_COMPARISON`; rule IDs in `DATA_QUALITY`; inventory columns, scores and summaries in `INVENTORY_OVERVIEW`; error texts in `TROUBLESHOOTING`; the agent contract in `AGENTS.md`.
- `tests/test_docs_repeated_text.py` fails when a long line stands in two pages.
- The first line of a page says what the page is for. Sample output is real output. Guides have no version history, except for a changed behavior that people may still meet.
- The order of the pages and of their sections follows the sister project `aa_auto_sdr` where the products are alike. Heading names may differ.

### Documentation Inventory (`docs/`)

The guides cover: quickstart, CLI reference, quick reference, configuration, installation, use cases, agent automation, org-wide analysis, diff comparison, data quality, batch processing, output formats, performance, git integration, shell completion, troubleshooting, failure codes, data view names, inventory overview (the pages for calculated metrics, derived fields and segments only link to it), Apache Ossie, notion setup, dependabot automation, resilience layering. Subfolders: `agent-playbooks/` and `performance/` (benchmarks, for developers).

---

## Scripts (`scripts/`)

| Script | Purpose |
|--------|---------|
| `mypy_api_text.py` | mypy plugin, on in `[tool.mypy]`: reports a raw API text (can be null or NaN) in an f-string |
| `check_version_sync.py` | Validates version consistency against the canonical source, and reports a file with the version that is not in its list |
| `check_all.py` | Runs every static CI check in parallel with the commands that CI uses. `--fix` repairs what a tool can repair |
| `lint_tools.py` | Downloads the pinned shellcheck and actionlint, checks their SHA-256 and runs them |
| `check_dist.py` | Compares the wheel and the source package with the files in git, and tests the installed tool from an empty folder |
| `update_test_counts.py` | Updates/validates the test counts in `tests/README.md` (`--check` for CI) |
| `orchestrator.py` | Subprocess orchestration for programmatic automation |
| `github_actions_audit.py` | Helpers for the example GitHub Actions SDR audit workflow in `examples/` |
| `create_sample_outputs.py` | Generate the SDR and agent samples in `sample_outputs/` with the real tool over the fake API of the tests |
| `make_showcase.py` | Makes the README slideshow `docs/showcase.gif` with the real tool over the fake API of the tests (needs Google Chrome and FFmpeg) |
| `stress_test.py` | Load/performance testing utilities |
| `benchmark_workloads.py` | Deterministic offline workload baselines (`docs/performance/README.md`) |
| `benchmark_pairwise_jaccard.py` | Compares the Jaccard helper with its version at a git ref (`docs/performance/README.md`) |
| `check_code_rules.py` | Checks the project code rules on `src/` (`--list` explains them, `--table` prints the table below) |
| `check_pypi_readme_links.py` | Rejects repository-relative links in the PyPI long description |
| `release_notes.py` | Prints the `CHANGELOG.md` section for one version (used by `release.yml`) |
| `dependabot_review.py` | Reviews Dependabot lockfile updates for the dependabot workflows |

---

## Ruff Configuration

- **Active rule sets** include: pycodestyle, pyflakes, isort, pyupgrade, bugbear, simplify, bandit (security), pytest-style, pandas-vet, numpy, perflint, and more
- **Line length:** 120
- **Key ignores:** E501 (formatter handles), S101 (assert ok), PT011/PT012 (pytest flexibility), COM812 (formatter conflict)
- **Per-file ignores:** Extensive — see `pyproject.toml [tool.ruff.lint.per-file-ignores]`
  - `generator.py`: F401 (re-exports), T201 (CLI output), RUF001/3 (Unicode symbols)
  - `tests/**`: Relaxed B, SIM, PERF, security, and print rules

### Code Rules

Each rule comes from a past bug. `scripts/check_code_rules.py --list` prints the reason and what to use instead. An exception is a comment `# cja-rule: allow CJA0NN <reason>` on the line or on the line above. A comment without a reason, or one that is no longer needed, is an error. `banned-api` in `pyproject.toml` does the same for single functions, e.g. `json.dumps`, `os.replace` and `time.time`, with `# noqa: TID251 - <reason>`.

| Code | Name | Rule |
|------|------|------|
| CJA001 | `raw_sdk_call` | Call Adobe only through the shared wrappers. |
| CJA002 | `raw_file_write` | Write files only through the shared atomic writers. |
| CJA003 | `narrow_json_handler` | A handler for a bad JSON file must also catch bad text. |
| CJA004 | `prompt_without_eof` | A prompt must handle the end of the input, and must not show a secret. |
| CJA005 | `default_for_nullable_key` | A `.get(key, default)` default is not used when the value is null. |
| CJA006 | `truthiness_of_nullable_field` | Test a nullable dataclass field in one way: with `is None`. |
| CJA007 | `isna_as_bool` | `pd.isna(x)` returns an array when *x* is a list, and an array has no truth value. |
| CJA008 | `dollar_with_match` | `$` also matches before a final newline, so a check with `match` accepts "name\n". |
| CJA009 | `truncated_float` | `int(0.57 * 100)` is 56, and `math.ceil(0.07 * 100)` is 8. |
| CJA010 | `literal_option_token` | Do not compare command line tokens with a literal option. |
| CJA011 | `escape_by_hand` | Escape text for HTML, Markdown and CSV only with the shared helpers. |
| CJA012 | `silent_truncation` | Text that is cut must show that it was cut. |
| CJA013 | `unordered_iteration` | The order of a set changes from run to run, so do not let it reach an output. |
| CJA014 | `constant_condition` | A condition that is a constant is a leftover: one of its branches can never run. |
| CJA015 | `discarded_result` | Do not throw away a result that carries the outcome. |
| CJA016 | `assignment_to_sys` | Do not replace `sys.stdout`, `sys.exit` or another `sys` attribute. |
| CJA017 | `attribute_error_as_control_flow` | `except AttributeError` around a call also hides typing mistakes inside the called code. |
| CJA018 | `exit_in_library` | Only the command line layer may end the process. |
| CJA019 | `pathlib_predicate` | Before Python 3.14 the `pathlib` tests raise `PermissionError` below a folder that cannot be searched. |
| CJA020 | `store_access_outside_lock` | In a module that has a file lock, load and save the store only while the lock is held. |
| CJA021 | `error_on_stdout` | Print an error to stderr. |
| CJA022 | `duplicate_definition` | One name, one implementation. |
| CJA023 | `unresolved_import` | An import must name the standard library, a module of this package or a declared dependency. |
| CJA024 | `progress_without_tty_check` | A progress line with a carriage return belongs on a terminal only. |
| CJA025 | `number_from_environment` | Do not convert an environment variable with a bare `int()` or `float()`. |
| CJA026 | `time_compared_as_text` | Compare times as `datetime` values, and take the time zone from `zoneinfo`. |
| CJA027 | `foreign_log_handlers` | Only core/logging.py may touch the handlers of a logger, and each file handler names its encoding. |
| CJA028 | `lock_in_signal_module` | A module that installs a signal handler must not use `threading` primitives. |
| CJA029 | `partial_severity_table` | A table keyed by quality severity must have every severity. |
| CJA030 | `unread_constant` | A module constant that nothing reads is a rule that is not applied. |
| CJA031 | `git_without_pathspec` | `git add`, `git commit` and `git diff --cached` need `--` and a list of paths. |
| CJA032 | `literal_stdout_alias` | Do not compare an output option with "-" by hand. |
| CJA033 | `silent_empty_return` | A loader must not turn an error into an empty result without a word. |
| CJA034 | `secret_fragment` | Do not show a part of a credential. |
| CJA035 | `shared_folder_mode` | Make a credential folder with `make_private_dirs`. |
| CJA036 | `pool_without_cancel` | Start a worker pool only as `with cancel_on_error(ThreadPoolExecutor(...)) as pool`. |
| CJA037 | `unlink_of_lock_file` | Remove a lock file only in the helper that checks the owner first. |
| CJA038 | `unknown_option` | An option in a message, and an attribute of `args`, must exist in the parser. |
| CJA039 | `blank_test_by_equality` | `column == ""` finds neither a null nor a value of spaces only. |
| CJA040 | `changed_module_setting` | Do not change a module constant from a function. |
| CJA041 | `raw_text_of_broad_exception` | Write `error_text(e)` of `core/exceptions.py` in a message, not `str(e)`, `{e}` or `%s` with `e`. |

### mypy Configuration

- `[tool.mypy]` in `pyproject.toml` checks all of `src/`. Every function has annotations. There is no baseline, so a new error is fixed, not recorded. An ignore needs its error code and a reason.
- cjapy ships no types. `typings/cjapy/` describes the methods that `src/` uses. Add a method or a parameter there first. A method marked `@deprecated` there needs the wrapper that its message names, e.g. `list_data_views()`. `tests/test_type_check_setup.py` compares it with the installed cjapy.
- `core/api_types.py` holds the types of the raw API records. Every field can be null or NaN there, so mypy reports `dv["name"].lower()`. Keep these types up to the function that normalizes the value, and do not widen a raw record to `dict[str, Any]`. The mypy plugin `scripts/mypy_api_text.py` reports such a text in an f-string (code `api-text`). mypy does not report a null name that goes into a DataFrame or a value of type `Any`.
- No parameter or return value in `src/` may be `Any` (ruff ANN401). Use `object`, `JsonValue`, a `TypeVar` or the real type. Read JSON with `load_json()` or `parse_json()` from `core/json_io.py` (ruff TID251 bans `json.load` and `json.loads`), so that mypy asks for a type test before a field is read.
- Give a closed set of text values a `Literal` type, as `ExclusionReason` in `org/snapshot_utils.py`.
- `tests/test_parameters_are_passed_on.py` fails when a function has a parameter and calls another function that takes the same optional parameter without it.
- A lazy module puts its `__getattr__` in the `else:` of `if TYPE_CHECKING:` and names the real targets in the `if` part. Code that looks up `generator` late uses `LazyModule` from `core/lazy.py`. `tests/test_type_check_setup.py` checks both.

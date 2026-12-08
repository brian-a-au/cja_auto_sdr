# AGENTS.md — CJA Auto SDR Tool Contract

`cja_auto_sdr` generates Solution Design Reference (SDR) documentation from Adobe Customer Journey Analytics data views.

---

## Setup

```bash
uv sync
```

### Auth: Environment Variables

| Variable   | Required | Description            |
|------------|----------|------------------------|
| `ORG_ID`   | Yes      | Adobe Organization ID  |
| `CLIENT_ID`| Yes      | OAuth Client ID        |
| `SECRET`   | Yes      | Client Secret          |
| `SCOPES`   | Yes      | OAuth scopes from Adobe Developer Console |
| `SANDBOX`  | No       | Sandbox name           |

### Auth: Profile Alternative

```bash
uv run cja_auto_sdr --profile-add <name>   # create interactively
uv run cja_auto_sdr --profile <name> ...   # use profile
export CJA_PROFILE=<name>                  # set default
```

Profiles are stored in `~/.cja/orgs/<name>/config.json`. The credential lookup order is `--profile` or `--config-file` (both together is an error), then `CJA_PROFILE`, then the environment variables, then `.env` in the working folder, then `config.json`. One source gives all four fields, and a partial source stops the run with `partial_source`. The tool reads `.env` as a source of its own and does not load it into the environment. A `.env` file in a profile folder is not read. `cja_auto_sdr --show-config --format json` reports the lookup.

---

## Command Reference

### Discovery

```bash
uv run cja_auto_sdr --list-dataviews [--format json|csv] [--output -]
uv run cja_auto_sdr --list-connections [--format json|csv] [--output -]
uv run cja_auto_sdr --list-datasets [--format json|csv] [--output -]
```

Supports `--filter PATTERN`, `--exclude PATTERN`, `--limit N`, `--sort FIELD`.

### Inspection (per data view)

```bash
uv run cja_auto_sdr --describe-dataview <DATA_VIEW_ID_OR_NAME>
uv run cja_auto_sdr --list-metrics <DATA_VIEW_ID_OR_NAME>    [--format json|csv] [--output -]
uv run cja_auto_sdr --list-dimensions <DATA_VIEW_ID_OR_NAME> [--format json|csv] [--output -]
uv run cja_auto_sdr --list-segments <DATA_VIEW_ID_OR_NAME>   [--format json|csv] [--output -]
uv run cja_auto_sdr --list-calculated-metrics <DATA_VIEW_ID_OR_NAME> [--format json|csv] [--output -]
uv run cja_auto_sdr <dv_id> --stats
```

`--list-metrics`, `--list-dimensions`, `--list-segments`, `--list-calculated-metrics` support `--filter`, `--exclude`, `--sort`, `--limit`.

### Generation

| Format value | Output produced                        |
|--------------|----------------------------------------|
| `excel`      | `.xlsx` workbook (default)             |
| `csv`        | CSV file(s)                            |
| `json`       | JSON file                              |
| `html`       | HTML report                            |
| `markdown`   | Markdown file                          |
| `all`        | All file formats + console             |
| `reports`    | Alias: excel + markdown                |
| `data`       | Alias: csv + json                      |
| `ci`         | Alias: json + markdown                 |

```bash
# Generate default Excel SDR
uv run cja_auto_sdr <dv_id>

# JSON SDR artifact
uv run cja_auto_sdr <dv_id> --format json --output-dir /reports

# Write to specific directory
uv run cja_auto_sdr <dv_id> --format excel --output-dir /reports

# Batch: multiple data views
uv run cja_auto_sdr <dv_id1> <dv_id2> --format ci --continue-on-error

# Run summary for observability
uv run cja_auto_sdr <dv_id> --format json --run-summary-json -
```

### Comparison

```bash
# Live diff of two data views
uv run cja_auto_sdr --diff <dv1_id> <dv2_id> [--format json] [--output -]

# Save snapshot to file (convention: place dv_id before flags)
uv run cja_auto_sdr <dv_id> --snapshot <output_file.json>

# Compare data view against snapshot file
uv run cja_auto_sdr <dv_id> --diff-snapshot <snapshot_file.json>

# Compare against most recent snapshot in snapshot-dir
uv run cja_auto_sdr <dv_id> --compare-with-prev

# Compare two snapshot files (no API calls)
uv run cja_auto_sdr --compare-snapshots <file1.json> <file2.json>

# List snapshots
uv run cja_auto_sdr --list-snapshots [<dv_id>]

# Prune snapshots by retention policy
uv run cja_auto_sdr --prune-snapshots --keep-last 20 --keep-since 30d
```

Key flags: `--changes-only`, `--summary`, `--format json --output -`, `--warn-threshold PERCENT`,
`--auto-snapshot`, `--auto-prune`, `--snapshot-dir DIR`, `--keep-last N`, `--keep-since PERIOD`.

### Governance (Org-Wide)

```bash
# Basic org-wide report
uv run cja_auto_sdr --org-report [--format json] [--output -]

# With clustering
uv run cja_auto_sdr --org-report --cluster

# Force similarity matrix
uv run cja_auto_sdr --org-report --force-similarity

# CI/CD governance gates
uv run cja_auto_sdr --org-report --duplicate-threshold 5 --fail-on-threshold
uv run cja_auto_sdr --org-report --isolated-threshold 0.3 --fail-on-threshold

# Adjust stale-lease threshold (default: 3600s)
uv run cja_auto_sdr --org-report --lock-stale-threshold 900

# Trending
uv run cja_auto_sdr --org-report --trending-window 10

# Compare to previous report
uv run cja_auto_sdr --org-report --compare-org-report prev.json
```

### Diagnostics

```bash
# Look up an exit code
uv run cja_auto_sdr --explain-exit-code 2
```

### Validation

```bash
# Validate config and API connectivity (no data view required)
uv run cja_auto_sdr --validate-config

# Dry-run: validate config without generating reports (requires dv_id)
uv run cja_auto_sdr <dv_id> --dry-run

# Machine-readable config status
uv run cja_auto_sdr --config-status --config-json

# Every credential source, the path of each file, and any notices (no API call)
uv run cja_auto_sdr --show-config --format json

# Test a profile: sign-in and the data views call are reported separately
uv run cja_auto_sdr --profile-test <name> --format json
```

`--show-config --format json` prints the `adobe-credentials/v1/config-check` shape, and `--profile-test <name> --format json` prints the `adobe-credentials/v1/live-test` shape. Both exit 0 when `ok` is true and 1 when it is not. Notices and warnings about credentials go to stderr. They never go to stdout and never change the exit code. With `--agent-mode` or `--log-format json`, each one is a JSON log record with `"level": "WARNING"`, `"logger": "cja_auto_sdr.credentials"`, the code in `code`, and `notice` or `warning` in `kind`. In every other mode, each one is a plain text line that starts with `Notice [code]:` or `Warning [code]:`.

---

## Exit Codes

| Code | Meaning                                                                 | Agent Action                                      |
|------|-------------------------------------------------------------------------|---------------------------------------------------|
| `0`  | Success                                                                 | Continue; consume stdout output                   |
| `1`  | General error (auth, API failure, data view not found, I/O error)       | Abort; parse stderr JSON for `error`/`error_type` |
| `2`  | Policy threshold exceeded (diff changes found, quality gate, governance) | Flag for review; do not treat as crash            |
| `3`  | Diff warn-threshold exceeded (`--warn-threshold`)                       | Notify; optionally escalate                       |
| `130`| KeyboardInterrupt (SIGINT)                                              | Treat as cancelled; retry if appropriate          |

Exit code 1 takes precedence over 2 if both conditions apply.

Use `--explain-exit-code CODE` to get a human-readable explanation of any exit code (meaning, common causes, automation guidance). Always exits 0.

---

## Output Conventions

- Use `--format json --output -` for machine-parseable stdout on command families that support direct stdout emission.
- Machine-readable stdout uses `json` or `csv`; org-report also supports `console` on stdout for human-readable output.
- `--output -` implies `--quiet` (suppresses banner/progress to stderr).
- Single-SDR generation honors `--output`: a file path for the single-file formats (`json`, `html`, `markdown`, `excel`), or `--output -`/`stdout` with `--format json` to stream the SDR JSON on stdout. Multi-file formats (`csv`, `all`) and `notion` auto-name under `--output-dir`. Use `--run-summary-json` for stable machine-readable completion metadata.
- For scheduled/agent runs, prefer retry settings such as `--max-retries 5 --retry-max-delay 60` to absorb transient Adobe API rate limits.
- On failure, stderr receives a JSON error envelope:
  ```json
  {"error": "Configuration error: Missing credentials", "error_type": "configuration_error"}
  ```
  Discovery commands emit `error_type: output_error` when the requested output file cannot be written (for example, `--output` points at a directory or an unwritable path). Snapshot commands report the same failure as plain text on stderr instead.
- `--run-summary-json -` writes a structured run summary to stdout regardless of output format.
- `--explain-exit-code CODE --run-summary-json -` writes the explanation to stderr and the run-summary JSON to stdout, keeping both streams independently parseable.
- Wrapper note: `scripts/orchestrator.py` is a higher-level JSON wrapper and always emits its own success/error envelope to stdout so callers can parse one stream. The stderr contract above applies to direct `cja_auto_sdr` CLI invocations.

---

## File Conventions

| Artifact          | Location                          | Override flag        |
|-------------------|-----------------------------------|----------------------|
| SDR reports       | Current directory (default)       | `--output-dir PATH`  |
| Snapshots         | `./snapshots/`                    | `--snapshot-dir DIR` |
| Log output        | stderr with `--agent-mode` or `--output -`; otherwise stdout | `--log-level`, `--log-format json` |
| Org-report cache  | `~/.cja_auto_sdr/cache/`          | n/a                  |
| Profiles          | `~/.cja/orgs/<name>/`             | `--profile`, `CJA_PROFILE`, `CJA_HOME` |

Log levels: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. Log formats: `text` (default), `json`.

---

## Agent Integration

### `--agent-mode` Preset

`--agent-mode` is a convenience preset that expands to:

```
--format json --output - --log-format json
```

It applies machine-friendly defaults. Discovery, diff, and org-report flows emit machine-readable JSON on stdout with structured logs on stderr. Single-SDR generation honors `--output`: a file path writes the single-file formats (`json`, `html`, `markdown`, `excel`) to that path, and `--output -`/`stdout` with `--format json` streams the SDR JSON on stdout with logs on stderr. Multi-file formats (`csv`, `all`) and `notion` keep auto-naming, and batch generation still writes auto-named artifacts under `--output-dir`.

```bash
# Direct stdout command families:
uv run cja_auto_sdr --list-dataviews --agent-mode
uv run cja_auto_sdr --org-report --agent-mode

# Single SDR under the preset streams the SDR JSON to stdout
uv run cja_auto_sdr <dv_id> --agent-mode | jq '.metrics'
```

Config preflight before running unattended:

```bash
uv run cja_auto_sdr --validate-config          # verify credentials + API connectivity
uv run cja_auto_sdr --config-status --config-json  # machine-readable config state
```

### Command-Family Applicability

| Command Family | `--agent-mode` | Notes |
|---|---|---|
| Single SDR | ✅ | Preset streams the SDR JSON to stdout (`--format json --output -`); a `--output <file>` path writes json/html/markdown/excel to that file |
| Batch SDR | Limited | Preset applies, but generated artifacts still land under `--output-dir` per data view |
| Discovery / Inspection | ✅ | JSON on stdout for machine-readable flows; prefer exact IDs for unattended inspection |
| Org Report | ✅ | JSON on stdout; `--format console --output -` is also supported for human-readable stdout |
| Diff Family | ✅ | JSON on stdout for `--diff`, `--diff-snapshot`, `--compare-with-prev`, and `--compare-snapshots` |
| Validation / Preflight | Partial | Use `--show-config --format json` or `--config-status --config-json` for JSON state; `--validate-config` remains exit-code driven |
| Stats | Partial | Supports `--format json --output -` |
| Fast-Path Flags | Partial | `--version` and `--completion` tolerate `--agent-mode`, but the preset is not applied before early exit |

### JSON `advisories` Block

Org-report and diff commands include an `advisories` block in their JSON output. Parse `advisories.findings` and `advisories.recommended_actions` to drive downstream alerting or CI gate decisions. In v3.5.0, an empty advisories block with `findings: []` is still a valid machine-readable payload.

Run-summary advisory rollups are available via `--run-summary-json <file>` under `details.advisories`. The compact rollup includes severity, summary counts, `types`, and `recommended_actions` for org-report and diff runs.

### Exact-ID Guidance

Prefer exact data view IDs (`dv_...`) over names for unattended automation. Name resolution requires an extra API call and is subject to naming ambiguity. Use `--list-dataviews --format json --output -` to resolve names to IDs in a preflight step.

### `scripts/orchestrator.py` Scope

`scripts/orchestrator.py` is a higher-level JSON wrapper that is currently strongest for batched SDR generation and discovery. It is not the primary wrapper for org-report and diff-family flows — invoke those directly via the CLI with `--agent-mode` or explicit `--format json --output -`.

### Tools Manifests and Playbooks

- [`tools/`](tools/) — OpenAI-compatible function call manifests for each command family (`cja_sdr_generate.json`, `cja_sdr_discover.json`, `cja_sdr_governance.json`, `cja_sdr_diff.json`, `cja_sdr_config.json`)
- [`docs/agent-playbooks/`](docs/agent-playbooks/) — task-oriented playbooks (onboarding, quality monitor, diff reviewer, SDR auditor, snapshot manager)
- [`examples/agent-workflows/`](examples/agent-workflows/) — end-to-end workflow examples for common agent automation patterns

---

## Releasing

Releasing `cja-auto-sdr` to PyPI needs the maintainer's go. Pushing a signed `v*.*.*` tag starts `.github/workflows/release.yml`. The workflow checks the tag, builds and tests the packages, uploads them to PyPI over Trusted Publishing (OIDC), creates the GitHub release, and verifies both. No person approves a deployment, so the tag push is the release decision.

A coding agent may push the release tag only when the maintainer asks for that release, for the exact merge commit, in the session. Without that request, an agent never merges or pushes a release tag. Unattended runs never publish, e.g. scheduled jobs, CI, or `--agent-mode` runs. The commands for an agent release are in [`RELEASING.md`](RELEASING.md#releasing-with-a-coding-agent).

The release steps are:

1. Open a PR with the version bump and the `CHANGELOG.md` section.
2. Merge it with `gh pr merge <number> --squash`. `main` is protected.
3. Optionally, do a dry run with "Run workflow" on the `release` workflow. It checks and builds but uploads nothing.
4. After the maintainer's go, tag the merged commit with `git tag -s vX.Y.Z <merge commit> -m "Release vX.Y.Z" && git push origin vX.Y.Z`. This publishes the release.
5. Watch the run to its end.
6. Check PyPI and the GitHub release.

See [`RELEASING.md`](RELEASING.md) for the full runbook.

## See Also

- [`RELEASING.md`](RELEASING.md) — release runbook and PyPI publishing
- [`docs/AGENT_AUTOMATION.md`](docs/AGENT_AUTOMATION.md) — scheduling patterns, agent framework integration, notifications, security
- [`scripts/orchestrator.py`](scripts/orchestrator.py) — multi-org orchestration script
- [`docs/CLI_REFERENCE.md`](docs/CLI_REFERENCE.md) — full human-facing CLI documentation
- [`docs/DIFF_COMPARISON.md`](docs/DIFF_COMPARISON.md) — snapshot and diff deep-dive
- [`docs/ORG_WIDE_ANALYSIS.md`](docs/ORG_WIDE_ANALYSIS.md) — governance analysis guide
- [`docs/FAILURE_CODES.md`](docs/FAILURE_CODES.md) — stable `failure_code` registry for `--run-summary-json`

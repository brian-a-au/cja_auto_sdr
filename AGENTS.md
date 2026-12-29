# AGENTS.md: Tool Contract for Agents

This file is the contract of `cja_auto_sdr` for coding agents and scripts: the commands, the exit codes, the output and the rules for a release.

`cja_auto_sdr` writes Solution Design Reference (SDR) documents from the data views of Adobe Customer Journey Analytics. In a checkout, run `uv sync` once and start each command with `uv run`.

## Credentials

| Variable | Required | Content |
|----------|----------|---------|
| `ORG_ID` | Yes | Adobe organization ID |
| `CLIENT_ID` | Yes | OAuth client ID |
| `SECRET` | Yes | Client secret |
| `SCOPES` | Yes | OAuth scopes from the Adobe Developer Console |
| `SANDBOX` | No | Sandbox name |

The tool looks in this order and uses the first source that has a value:

1. `--profile` or `--config-file`. Both together are an error.
2. `CJA_PROFILE`, the name of a profile
3. The environment variables of the table
4. `.env` in the working folder
5. `config.json` in the working folder

One source must have all four required values. If one is missing, the run stops with `partial_source` and exit code 1. The tool does not fill gaps from another source. A profile is in `~/.cja/orgs/<name>/config.json`. The [Configuration Guide](docs/CONFIGURATION.md) has the details.

Notices and warnings about credentials go to stderr and never change the exit code. With `--agent-mode` or `--log-format json`, each one is a JSON log record with the logger `cja_auto_sdr.credentials`, the code in `code`, and `notice` or `warning` in `kind`. Otherwise it is a line that starts with `Notice [code]:` or `Warning [code]:`.

## Command Reference

These are the main commands. The [CLI Reference](docs/CLI_REFERENCE.md) has every option.

### Check the Setup

```bash
uv run cja_auto_sdr --validate-config                    # credentials and API connection
uv run cja_auto_sdr --show-config --format json          # every credential source, no API call
uv run cja_auto_sdr --config-status --config-json        # the source in use, no API call
uv run cja_auto_sdr --profile-test <name> --format json  # sign-in and API call of one profile
uv run cja_auto_sdr <dv_id> --dry-run                    # one data view, writes no report
```

`--validate-config` and `--dry-run` print text, also with `--agent-mode`. Use their exit code. The JSON of `--show-config` has the shape `adobe-credentials/v1/config-check`, and `--profile-test` has `adobe-credentials/v1/live-test`. Both exit 0 when `ok` is true, and 1 otherwise.

### Discovery and Inspection

```bash
uv run cja_auto_sdr --list-dataviews --format json --output -
uv run cja_auto_sdr --list-connections --format json --output -
uv run cja_auto_sdr --list-datasets --format json --output -
uv run cja_auto_sdr --describe-dataview <DATA_VIEW_ID_OR_NAME>
uv run cja_auto_sdr --list-metrics <DATA_VIEW_ID_OR_NAME>
uv run cja_auto_sdr --list-dimensions <DATA_VIEW_ID_OR_NAME>
uv run cja_auto_sdr --list-segments <DATA_VIEW_ID_OR_NAME>
uv run cja_auto_sdr --list-calculated-metrics <DATA_VIEW_ID_OR_NAME>
uv run cja_auto_sdr <dv_id> --stats
```

All of them have `--format json`, `--format csv` and `--output -`. The `--list-*` commands also have `--filter`, `--exclude`, `--sort` and `--limit`.

### Generation

```bash
uv run cja_auto_sdr <dv_id>                                                # Excel
uv run cja_auto_sdr <dv_id> --format json --output -                       # JSON on stdout
uv run cja_auto_sdr <dv_id> --format json --output ./sdr.json              # one JSON file
uv run cja_auto_sdr <dv_id1> <dv_id2> --format ci --continue-on-error      # several data views
uv run cja_auto_sdr <dv_id> --fail-on-quality HIGH --run-summary-json summary.json
```

| Format | Writes |
|--------|--------|
| `excel` (default), `json`, `html`, `markdown` | One file |
| `csv` | A folder of CSV files |
| `ossie` | Two JSON files |
| `notion` | A page in Notion, and no file |
| `all` | Excel, CSV, JSON, HTML and Markdown |
| `reports`, `data`, `ci` | Excel and Markdown, CSV and JSON, JSON and Markdown |

### Comparison

```bash
uv run cja_auto_sdr --diff <dv1_id> <dv2_id> --format json --output -
uv run cja_auto_sdr <dv_id> --snapshot <file.json>                     # save a snapshot
uv run cja_auto_sdr <dv_id> --diff-snapshot <file.json>                # compare with a file
uv run cja_auto_sdr <dv_id> --compare-with-prev                        # compare with the latest snapshot
uv run cja_auto_sdr --compare-snapshots <old.json> <new.json>          # no API calls
uv run cja_auto_sdr --list-snapshots
uv run cja_auto_sdr --prune-snapshots --keep-last 20 --keep-since 30d
```

Useful options are `--changes-only`, `--summary`, `--warn-threshold PERCENT`, `--auto-snapshot` and `--snapshot-dir DIR`.

### Org Report

```bash
uv run cja_auto_sdr --org-report --format json --output -
uv run cja_auto_sdr --org-report --duplicate-threshold 5 --isolated-threshold 0.3 --fail-on-threshold
uv run cja_auto_sdr --org-report --trending-window 10
uv run cja_auto_sdr --org-report --compare-org-report <previous.json>
```

A threshold changes the exit code only together with `--fail-on-threshold`.

## Exit Codes

| Code | Meaning | What an agent does |
|------|---------|--------------------|
| `0` | Success | Use the output |
| `1` | Error, e.g. credentials, API, data view not found, file not writable | Stop and read stderr |
| `2` | A diff found changes, a quality gate failed, a governance threshold is exceeded, **or the command line is wrong** | See below |
| `3` | The changes of a diff are over `--warn-threshold` | Tell a person |
| `130` | Somebody stopped the run | Run it again if needed |

When stderr starts with `usage:`, code 2 means a wrong command line. Correct the command, and do not report a finding. With `--run-summary-json FILE`, the file then has `"mode": "unknown"` and `"status": "error"`. In all other cases, code 2 is a result and the output is complete.

Code 1 wins over code 2 when both apply. `--explain-exit-code CODE` prints the causes of a code.

## Output Conventions

- `--output -` with `--format json` or `csv` writes only data to stdout. Logs go to stderr. An SDR and a diff have `json` but not `csv` on stdout. Org-report also supports `console` on stdout for people.
- When a format cannot go to stdout, an SDR or diff run writes files. It prints one line `{"output_file": "<path>"}` on stderr for each of them. Formats with several files (`csv`, `ossie`, `all` and the aliases) and batch runs always write to `--output-dir`.
- **Errors.** With `--agent-mode`, `--log-format json`, `--format json`, `--format csv` or `--output -`, a failed command writes one JSON line to stderr:

  ```json
  {"error": "Configuration error: Missing credentials", "error_type": "configuration_error"}
  ```

  Log records can stand before this line. Three kinds of error are always plain text: a wrong command line, options that do not go together, and `--validate-config`. The last one prints its result on stdout.
- **Run summary.** `--run-summary-json FILE` writes the exit code, the state of each data view, the files and the failure codes. With `-`, it goes to stdout. The run exits 1 when the main output goes to stdout too, so use a file with `--agent-mode`.
- When Adobe answers with HTTP 429 (too many requests), use fewer `--workers` and wait some minutes. The retry options help only with a weak network.

## File Conventions

| Files | Place | Option |
|-------|-------|--------|
| Reports | Current folder | `--output-dir PATH` |
| Snapshots | `./snapshots/` | `--snapshot-dir DIR` |
| Log files of SDR runs | `./logs/` | None |
| Org report cache | `~/.cja_auto_sdr/cache/` | None |
| Profiles | `~/.cja/orgs/<name>/` | `CJA_HOME` |

## Agent Integration

### `--agent-mode` Preset

`--agent-mode` stands for `--format json --output - --log-format json`. An option that you give yourself wins over the preset.

```bash
uv run cja_auto_sdr --list-dataviews --agent-mode
uv run cja_auto_sdr <dv_id> --agent-mode | jq '.metrics'
uv run cja_auto_sdr <dv_id> --agent-mode --run-summary-json summary.json
```

### Command-Family Applicability

| Commands | `--agent-mode` |
|----------|----------------|
| One SDR, discovery, inspection, diffs, org report, `--stats` | JSON on stdout |
| Several SDRs | JSON files in `--output-dir`, and their paths on stderr |
| `--show-config` | JSON on stdout |
| `--config-status` | Text. Use `--config-json` for JSON |
| `--validate-config`, `--dry-run` | Text. Use the exit code |
| `--version`, `--completion` | Accepted, with no effect |
| `--interactive` | Exit code 1 |

### JSON `advisories` Block

The JSON of a diff and of an org report has an `advisories` block. Read `advisories.findings` and `advisories.recommended_actions` to decide what comes next. `findings: []` means that there is nothing to do. The run summary has a short form under `details.advisories`, with the severity, the counts, the `types` of the findings and the `recommended_actions`. The [Agent Automation Guide](docs/AGENT_AUTOMATION.md#advisories) lists all actions.

### Exact IDs

Prefer exact data view IDs in unattended runs. Names are not unique. A generation run with a name uses every data view that has this name, and an inspection command stops with `ambiguous_name`.

### Manifests, Playbooks and Scripts

- [`tools/`](tools/README.md) has tool manifests for function calling.
- [`docs/agent-playbooks/`](docs/agent-playbooks/README.md) has step lists for common tasks.
- [`examples/agent-workflows/`](examples/agent-workflows/) has shell scripts for the same tasks.
- [`scripts/orchestrator.py`](scripts/orchestrator.py) is a JSON wrapper for batched SDR generation and discovery. It always writes one JSON object to stdout, also for an error. It is not the primary tool for diffs and org reports. Call the CLI for these.

## Releasing

Pushing a signed `v*.*.*` tag publishes the package to PyPI. No later step waits for a person, so the tag push is the release decision.

A coding agent may push the release tag only when the maintainer asks for that release, for the exact merge commit, in the session. Without that request, an agent never merges or pushes a release tag. Unattended runs never publish. Follow [`RELEASING.md`](RELEASING.md#releasing-with-a-coding-agent).

## See Also

- [`docs/AGENT_AUTOMATION.md`](docs/AGENT_AUTOMATION.md): advisories, schedules and notifications
- [`docs/FAILURE_CODES.md`](docs/FAILURE_CODES.md): the failure codes of the run summary
- [`docs/OUTPUT_FORMATS.md`](docs/OUTPUT_FORMATS.md): the files and the JSON of each format

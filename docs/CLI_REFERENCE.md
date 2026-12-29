# CLI Reference

This page lists every command and option of `cja_auto_sdr`, with the default, the accepted values and the exit codes.

```bash
cja_auto_sdr [OPTIONS] DATA_VIEW_ID_OR_NAME [DATA_VIEW_ID_OR_NAME ...]
```

`DATA_VIEW_ID_OR_NAME` is a data view ID, e.g., `dv_12345`, or a name in quotes, e.g., `"Production Analytics"`. You can give several. [Data View Names](DATA_VIEW_NAMES.md) explains how the tool finds a name.

The command `cja-auto-sdr` does the same as `cja_auto_sdr`. In a checkout of the source code, write `uv run cja_auto_sdr`.

A **Default** of `-` means that the option is not set.

## Quick Navigation

- [Common options](#common-options), with the [options that a command does not use](#options-that-a-command-does-not-use), the [accepted number ranges](#accepted-number-ranges) and the [environment variables](#environment-variables)
- [Exit codes](#exit-codes)
- [Options by topic](#options-by-topic)
  - [Generation](#generation)
  - [Discovery](#discovery) and [discovery inspection](#discovery-inspection)
  - [Snapshots](#snapshots), [Git](#git), [diff](#diff) and [trending](#trending)
  - [Org report](#org-report)
  - [Watch mode](#watch-mode)
  - [Quality](#quality) and [inventory](#inventory)
  - [Batch](#batch) and [resilience](#resilience)
  - [Profiles and configuration](#profiles-and-configuration), and [logging](#logging)
  - [Notion integration](#notion-integration)
- [Machine-readable errors](#machine-readable-errors)
- [Fast-path actions](#fast-path-actions)

## Common Options

| Option | Description | Default |
|--------|-------------|---------|
| `--format FORMAT` | Output format: `excel`, `csv`, `json`, `html`, `markdown`, `notion`, `ossie`, `console` or `all`, or one of the aliases `reports`, `data` and `ci` | excel (SDR), console (other commands) |
| `--output PATH` | Path of the output file. Use `-` or `stdout` to write to stdout, which also turns on `--quiet`. A diff writes a file with `--diff-output` instead | - |
| `--output-dir PATH` | Folder for the generated files. SDR generation, diff, the org report, `--inventory-summary`, `--validate-config`, `--push-to-notion` and `--notion-prune-orphans` use it | Current directory (or `OUTPUT_DIR` if set) |
| `--name-match MODE` | How a data view name is compared: `exact`, `insensitive` or `fuzzy` | exact |
| `-q, --quiet` | Show errors only. Tables of the discovery commands and of `--stats` keep their rows, without the banner and the hints | False |
| `--yes, -y` | Answer yes to every question before a large batch | False |
| `--no-color` | Print without color codes | False |
| `--dry-run`, `--validate-only` | Check the credential, the connection and the data views, and write no report. With `--prune-snapshots`, `--notion-repair-database` or `--notion-prune-orphans`, list what would change and change nothing | False |
| `--run-summary-json PATH` | Write a summary of the run as JSON. Every command accepts it. A relative path starts in the folder of `--output-dir`. Use `-` or `stdout` for stdout | - |
| `--agent-mode` | Preset for scripts and agents. It sets `--format json`, `--output -` and `--log-format json`. An option that you give yourself comes before the preset. It cannot be combined with `--interactive` | False |

A dry run cannot be combined with a diff that deletes old snapshots, which is `--auto-snapshot` with `--auto-prune`, `--keep-last` or `--keep-since`.

[Output Formats](OUTPUT_FORMATS.md) says for each command which formats it supports, which of them can go to stdout, and where the files go. When `--output` has no effect for a command, a warning says so.

### Options That a Command Does Not Use

When you give an option that the command does not use, the command still runs with the same exit code. A warning on stderr names the option:

```text
Warning: --workers, --max-issues have no effect with --list-snapshots.
Warning: --circuit-timeout has no effect without --circuit-breaker.
Warning: --filter has no effect with an empty value.
```

When errors are JSON (see [Machine-readable errors](#machine-readable-errors)), the warning is one JSON line with `warning` and `"warning_type": "ineffective_option"`.

Scripts often add some options to every call. These give no warning: `--quiet`, `--no-color`, `--log-level`, `--log-format`, `--production`, `--yes`, `--agent-mode`, `--run-summary-json`, `--config-file`, `--profile` and the three retry options. A dry run also accepts the options of an SDR run.

Only one command runs at a time. When you give two, a warning names the one that does not run. The commands `--push-to-notion`, `--notion-repair-database`, `--notion-prune-orphans` and `--watch` stop with exit code 1 instead.

### Accepted Number Ranges

A value outside the range is a usage error and exits 2, except where the table says otherwise.

| Option | Accepted values |
|--------|-----------------|
| `--api-min-workers`, `--api-max-workers` | 1 or more. The minimum must not be above the maximum, so give both when the minimum is above 10 |
| `--circuit-failure-threshold` | 1 or more |
| `--circuit-timeout` | 0 or more. With 0, the next request tries again at once |
| `--warn-threshold` | 0 or more. With 0, any change is above the threshold |
| `--retry-base-delay`, `--retry-max-delay` | A number. A negative base delay, or a maximum below the base, exits 1 |
| `--duplicate-threshold` | 0 or more. With 0, any pair is above the threshold |
| `--group-by-field-limit`, `--keep-last`, `--watch-threshold`, `--memory-warning`, `--memory-limit`, `--similarity-max-dvs`, `--cache-max-age` | 0 or more |
| `--trending-window` | 2 or more. A lower number exits 1 |
| `--workers`, `--sample` | 1 or more. A lower number exits 1 |
| `--max-retries`, `--max-issues` | 0 or more. A lower number exits 1 |
| Every option that takes a whole number | At most 2147483647 |

NaN and infinity are never accepted.

### Environment Variables

Set these variables in the environment. Of these, a `.env` file can set only the credential and the Notion variables.

| Variable | Description |
|----------|-------------|
| `ORG_ID`, `CLIENT_ID`, `SECRET`, `SCOPES` | The credential. [Configuration](CONFIGURATION.md) has the format and the order of the sources |
| `SANDBOX` | Sandbox name, optional |
| `CJA_PROFILE` | Default profile. `--profile` and `--config-file` come before it |
| `CJA_HOME` | Folder that is used in place of `~/.cja` |
| `OUTPUT_DIR` | Default of `--output-dir` |
| `LOG_LEVEL`, `LOG_FORMAT` | Defaults of `--log-level` and `--log-format` |
| `MAX_RETRIES`, `RETRY_BASE_DELAY`, `RETRY_MAX_DELAY` | Defaults of the retry options |
| `NOTION_TOKEN`, `NOTION_PARENT_PAGE_ID`, `NOTION_DATABASE_ID`, `NOTION_DATABASE_TITLE` | Notion settings, see [Notion Integration Environment Variables](CONFIGURATION.md#notion-integration-environment-variables) |
| `NO_COLOR` | Any value that is not empty turns colors off |
| `FORCE_COLOR` | `0` turns colors off, any other value turns them on. It comes before `NO_COLOR`, and `--no-color` comes before both |
| `GITHUB_STEP_SUMMARY` | Set by GitHub Actions. Diff, quality and org report runs add a Markdown summary to this file |
| `CJA_LOCK_BACKEND` | Kind of the org report lock: `auto`, `fcntl` or `lease` |
| `PYTHON_DOTENV_DISABLED` | With `1` or `true`, the tool does not read `.env` |
| `TZ` | Time zone for the creation time of an old snapshot that has none |

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success. A diff found no changes |
| 1 | Error, e.g., a failed sign-in, an unknown data view, or a file that cannot be written |
| 2 | A policy result, or a wrong command line. The policies are a diff with changes, `--fail-on-quality` and `--fail-on-threshold` |
| 3 | The diff changed more than `--warn-threshold` allows |
| 130 | Stopped by Ctrl+C (SIGINT) |
| 143 | Stopped by SIGTERM, e.g., by a scheduler |

Code 1 comes before code 2: when a data view fails, the run exits 1 even if a policy also failed. A shell reports a process that another signal stopped as 128 plus the signal number.

When the next program of a pipe stops reading early, the tool exits 1 and prints no message. An example is `cja_auto_sdr --list-dataviews | head`. In a script with `set -o pipefail`, use `--limit 10` in place of `head`.

In PowerShell, `$LASTEXITCODE` holds the exit code of the last command.

## Options by Topic

### Generation

Without another command, the tool generates an SDR for each data view that you name.

| Option | Description | Default |
|--------|-------------|---------|
| `-i, --interactive` | Ask for the data views, the format and the inventories step by step. The list of data views accepts `3`, `1,3,5`, `1-5`, `all`, and `q` to cancel | False |
| `--metrics-only` | Leave out dimensions, in an SDR and in a diff. The SDR marks them as `excluded` in Coverage | False |
| `--dimensions-only` | Leave out metrics, in an SDR and in a diff. It cannot be combined with `--metrics-only` | False |
| `--json-typed` | Write JSON in which lists, booleans, numbers and nested objects keep their type. It needs `--format json` or `--agent-mode`. See [Output Formats](OUTPUT_FORMATS.md) | False |
| `--open` | Open the generated files in their default application | False |
| `--show-timings` | Print how long each step took | False |
| `--stats` | Print the number of metrics and dimensions of each data view, and write no SDR. Exits 1 when a data view or a name could not be read | False |

`--format notion` publishes to Notion and has its own [section](#notion-integration). `--format ossie` writes a semantic model and works for SDR generation only. See [Ossie](OSSIE.md).

#### When an SDR Is Blocked

The tool does not write an SDR that looks complete when it is not.

| Situation | Default | With `--allow-partial` |
|-----------|---------|------------------------|
| The metrics or the dimensions could not be fetched | Exit 1 | Continue, and mark the result as partial |
| Both the metrics and the dimensions are empty | Exit 1 | Continue |
| A quality check stopped with an error | Exit 1 | Continue, and mark the validation as failed |
| The data view is unknown, or you have no access to it | Exit 1 | Exit 1 |

When only one of the two families is empty, an SDR run gives a warning and continues. It exits 1 with `--quality-report`, with `--include-derived`, or when `--metrics-only` or `--dimensions-only` asks for the empty family. With `--inventory-only` and without derived fields, metrics and dimensions are not needed.

### Discovery

| Option | Description | Default |
|--------|-------------|---------|
| `--list-dataviews` | List the data views that you can use | False |
| `--list-connections` | List the connections with their datasets | False |
| `--list-datasets` | List the data views with their connection and datasets | False |
| `--filter PATTERN` | Keep the rows in which a value matches the regular expression. Upper and lower case are the same. In the org report, only the name of the data view is compared | - |
| `--exclude PATTERN` | Leave out the rows in which a value matches | - |
| `--limit N` | Keep the first N rows. In the org report, analyze the first N data views, where N is 1 or more | - |
| `--sort FIELD` | Sort by a field, e.g., `--sort name`. Put `-` before the field for descending order, e.g., `--sort=-id`. For an unknown field, a warning names the fields that exist | - |

These commands and the inspection commands support a table, `--format json` and `--format csv`. Only one of them runs at a time.

Adobe shows connection details only to a CJA product administrator. For other accounts, `--list-connections` and `--list-datasets` show the connection IDs that they find in the data views. See [Connections API Returns Empty Results](TROUBLESHOOTING.md#connections-api-returns-empty-results).

#### Dataset Details in JSON

`--list-datasets --format json` adds a `connectionMetadata` object to a dataset when Adobe reports its settings. The table and the CSV output do not have it.

| JSON field | Field of the CJA Connections API |
|---|---|
| `role` | `type` |
| `schema.id`, `.name`, `.ref` | `schemaInfo.schemaId`, `.schemaName`, `.schemaRef` |
| `identity.timestampId`, `.visitorId` | `timestampId`, `visitorId` |
| `identity.namespace`, `.usePrimaryIdNamespace`, `.identityMap`, `.namespaceColumn` | `identityNamespace`, `usePrimaryIdNamespace`, `identityMap`, `identityNamespaceCol` |
| `lookup.keyField`, `.parentFields`, `.parentDatasetId`, `.parentDatasetType` | `lookupKeyField`, `lookupParentFields`, `lookupParentDataSetId`, `lookupParentDataSetType` |
| `ingestion.streaming`, `.backfillSummary`, `.lastIngestedTime`, `.streamingEnabledAt` | `streaming`, `backfillSummary`, `lastIngestedTime`, `streamingEnabledAt` |
| `dataSource` | `dataSourceType`, with `id`, `type` and `description` |

A field that Adobe does not report is left out. A value of `null`, `false` or an empty list is kept as it is. The same dataset can have other settings in another connection, so do not merge these objects by dataset ID.

### Discovery Inspection

These commands read one data view, given by ID or name.

| Option | Description |
|--------|-------------|
| `--describe-dataview DATA_VIEW` | Show the owner, the dates and the number of components |
| `--list-metrics DATA_VIEW` | List the metrics |
| `--list-dimensions DATA_VIEW` | List the dimensions |
| `--list-segments DATA_VIEW` | List the segments |
| `--list-calculated-metrics DATA_VIEW` | List the calculated metrics |

The four list commands also use `--filter`, `--exclude`, `--sort` and `--limit`:

```bash
cja_auto_sdr --list-metrics dv_12345 --filter revenue --sort=-name
```

The segment table leaves out `tags`, `created` and `modified`. The table of calculated metrics leaves out these and `precision`. JSON and CSV have all fields.

### Snapshots

[Data View Comparison](DIFF_COMPARISON.md) explains the snapshot files and how the tool uses them.

| Option | Description | Default |
|--------|-------------|---------|
| `--snapshot FILE` | Save one data view to a JSON file | - |
| `--list-snapshots` | List the snapshots in `--snapshot-dir`. Data view IDs limit the list | False |
| `--prune-snapshots` | Delete old snapshots in `--snapshot-dir` by the rules of `--keep-last` and `--keep-since` | False |
| `--snapshot-dir DIR` | Folder of the snapshots that the tool names itself | ./snapshots |
| `--auto-snapshot` | Save the current state of the data views that a diff reads from Adobe. In SDR mode, use `--snapshot` | False |
| `--auto-prune` | With `--auto-snapshot`, use `--keep-last 20` and `--keep-since 30d` when you give neither of them | False |
| `--keep-last N` | Keep only the last N snapshots of each data view. 0 keeps all | 0 |
| `--keep-since PERIOD` | Delete snapshots that are older, e.g., `7d`, `2w`, `1m` or `30` for days | - |

### Git

[Git Integration](GIT_INTEGRATION.md) has the setup and the folder layout.

| Option | Description | Default |
|--------|-------------|---------|
| `--git-init` | Create a Git repository for snapshots | False |
| `--git-commit` | Save the data view and commit it after the SDR. Each data view gets its own commit | False |
| `--git-push` | Push after the commit. When the push fails, the commit stays and the run exits 1 | False |
| `--git-message MSG` | Commit message. Without it, the tool writes one | - |
| `--git-dir DIR` | Folder of the repository | ./sdr-snapshots |

### Diff

[Data View Comparison](DIFF_COMPARISON.md) explains what counts as a change.

| Option | Description | Default |
|--------|-------------|---------|
| `--diff` | Compare two data views, given as two IDs or names | False |
| `--diff-snapshot FILE` | Compare a data view with a saved snapshot | - |
| `--compare-with-prev` | Compare a data view with its latest snapshot in `--snapshot-dir` | False |
| `--compare-snapshots A B` | Compare two snapshot files. This needs no credential | - |
| `--changes-only` | Leave out unchanged components | False |
| `--summary` | Show only the numbers | False |
| `--show-only TYPES` | Show only these types, separated by commas: `added`, `removed`, `modified`, `unchanged` | All types |
| `--ignore-fields FIELDS` | Fields that the comparison ignores, separated by commas | - |
| `--extended-fields` | Compare more fields, see [Extended Fields](DIFF_COMPARISON.md#extended-fields) | False |
| `--include-metadata-changes` | Count a new name, owner or description of the data view as a change. Without it, the report shows them and the exit code ignores them | False |
| `--diff-labels A B` | Names for the two sides | `Source` and `Target`, or names with dates for snapshots |
| `--reverse-diff` | Swap the two sides | False |
| `--side-by-side` | Show the old and new values next to each other, in console and Markdown output | False |
| `--group-by-field` | Group the changes by field | False |
| `--group-by-field-limit N` | Number of items in each group. 0 shows all | 10 |
| `--color-theme THEME` | `default` is green and red, `accessible` is blue and orange | default |
| `--quiet-diff` | Print nothing, and return only the exit code | False |
| `--warn-threshold PERCENT` | Exit 3 when more than this percentage changed | - |
| `--diff-output FILE` | Write the report to this file, see below | - |
| `--format-pr-comment` | Print Markdown for a comment on a pull request | False |

`--diff-output` works for console text, the pull request comment, JSON, Markdown, HTML and Excel. The formats `csv` and `all` write several files, so a warning names the folder that is used instead. For stdout, use `--format json --output -`, because `--diff-output -` exits 1. A folder, or a file with several hard links, is also refused.

### Trending

These options read the history of org reports. [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md) explains which reports are part of the history.

| Option | Description | Default |
|--------|-------------|---------|
| `--trending-window [N]` | Add a trend over the last N org reports to the report. Without N, the window is 10 | - |
| `--compare-org-report PREV.json` | Compare this org report with an earlier JSON report. When the earlier report cannot be used, the new report is still written and the run exits 1 | - |
| `--list-org-report-snapshots` | List the saved org reports | False |
| `--inspect-org-report-snapshot FILE` | Show one saved org report | - |
| `--prune-org-report-snapshots` | Delete old saved org reports by the two rules below | False |
| `--org-report-snapshot-org ORG_ID` | List or prune the reports of one organization | - |
| `--org-report-keep-last N` | Keep only the last N reports of each organization. 0 keeps all | 0 |
| `--org-report-keep-since PERIOD` | Delete reports that are older, e.g., `30d` or `12w` | - |

### Org Report

[Org-Wide Analysis](ORG_WIDE_ANALYSIS.md) explains the results. `--filter`, `--exclude` and `--limit` choose the data views.

| Option | Description | Default |
|--------|-------------|---------|
| `--org-report` | Analyze which components the data views of the organization use | False |
| `--org-stats` | Skip the similarity and the clusters, for a short overview | False |
| `--org-summary` | Leave out the detailed lists of components | False |
| `--org-verbose` | No effect. The report already has the full lists | False |
| `--include-names` | Add component names. This needs larger requests | False |
| `--include-metadata` | Add the owner, the dates and the description of each data view | False |
| `--include-drift` | List the components in which two similar data views differ | False |
| `--no-component-types` | Leave out the split into standard and derived components | False |
| `--core-threshold FLOAT` | Share of data views, from 0.0 to 1.0, from which a component is "core" | 0.5 |
| `--core-min-count N` | Number of data views, 1 or more, from which a component is "core". It comes before `--core-threshold` | - |
| `--overlap-threshold FLOAT` | Similarity, from 0.0 to 1.0, from which a pair is reported. Governance checks use at most 0.9 | 0.8 |
| `--skip-similarity` | Do not compare the data views with each other | False |
| `--similarity-max-dvs N` | Skip the comparison when there are more data views than this | 250 |
| `--force-similarity` | Compare them in any case | False |
| `--cluster` | Group similar data views. This needs the `clustering` extra | False |
| `--cluster-method METHOD` | `average` or `complete`. The second gives tighter groups | average |
| `--audit-naming` | Look for mixed naming styles. Only the console and JSON reports show the result | False |
| `--flag-stale` | List components with names such as `test`, `old` or `temp`. Only the console and JSON reports show the result | False |
| `--owner-summary` | Add numbers for each owner. It needs `--include-metadata`. Only the console and JSON reports show the result | False |
| `--duplicate-threshold N` | Highest allowed number of pairs with a similarity of 90% or more | - |
| `--isolated-threshold PERCENT` | Highest allowed share, from 0.0 to 1.0, of components that only one data view has | - |
| `--fail-on-threshold` | Exit 2 when one of these two limits is exceeded, and 1 when it could not be checked. See [Governance Exit Codes](ORG_WIDE_ANALYSIS.md#governance-exit-codes) | False |
| `--sample N` | Analyze N data views, chosen at random | - |
| `--sample-seed SEED` | Seed that makes the choice the same each time | - |
| `--sample-stratified` | Choose from each group of names with the same prefix | False |
| `--use-cache` | Keep the components of each data view on disk and use them in the next run | False |
| `--cache-max-age HOURS` | Age from which a cache entry is not used | 24 |
| `--validate-cache` | Use a cache entry only when the data view did not change since then | False |
| `--refresh-cache` | Delete the cache and fetch everything again | False |
| `--memory-warning MB` | Warn when the component index is larger. 0 turns the warning off | 100 |
| `--memory-limit MB` | Stop when the component index is larger | - |
| `--org-shared-client` | Use one API client for all threads. This is an experiment and can cause errors | False |
| `--lock-stale-threshold SECONDS` | Two org reports of one organization do not run at the same time. A lock that was idle for this time, more than 0 seconds, is taken over | 3600 |

### Watch Mode

Watch mode reads data views again and again, and prints one JSON object for each event.

```bash
cja_auto_sdr --watch dv_12345 dv_67890 --interval 6h
```

| Option | Description | Default |
|--------|-------------|---------|
| `--watch DV_ID [DV_ID ...]` | Watch these data views. Only IDs are accepted, not names | - |
| `--interval PERIOD` | Time between two cycles: `Nh`, `Nd` or `Nw`, e.g., `6h`, `1d` or `2w`. Watch mode needs it | - |
| `--watch-threshold N` | Smallest number of changes for a `change` event. With 0, every cycle prints an event | 1 |

The snapshots are only in memory. After a restart, the first event of each data view is a new baseline. Each cycle is compared with the cycle before it. Changes that stay below the threshold are therefore not added up.

#### Events

The events have the schema `cja-watch-event/v1`. Each is one line on stdout. Log lines go to stderr. Every event has these fields:

| Field | Description |
|-------|-------------|
| `schema` | `cja-watch-event/v1` |
| `type` | `baseline`, `change` or `error` |
| `ts` | Time in UTC |
| `cycle` | Number of the cycle, starting at 1 |
| `data_view_id` | The data view |

The first event of a data view is a baseline:

```json
{
  "schema": "cja-watch-event/v1",
  "type": "baseline",
  "ts": "2026-05-11T18:42:11Z",
  "cycle": 1,
  "data_view_id": "dv_12345",
  "snapshot_id": "dv_12345@2026-05-11T18:42:11.369534+00:00",
  "component_counts": {"dimensions": 3, "metrics": 3, "calculated_metrics": 2, "segments": 2}
}
```

Later cycles print a change when there are enough changes:

```json
{
  "schema": "cja-watch-event/v1",
  "type": "change",
  "ts": "2026-05-12T00:42:11Z",
  "cycle": 2,
  "data_view_id": "dv_12345",
  "previous_snapshot_id": "dv_12345@2026-05-11T18:42:11.369534+00:00",
  "current_snapshot_id": "dv_12345@2026-05-12T00:42:11.374460+00:00",
  "total_changes": 2,
  "changes_by_category": {
    "dimensions": {"added": 0, "removed": 0, "modified": 0},
    "metrics": {"added": 0, "removed": 1, "modified": 1},
    "calculated_metrics": {"added": 0, "removed": 0, "modified": 0},
    "segments": {"added": 0, "removed": 0, "modified": 0}
  }
}
```

`total_changes` is the sum of all numbers in `changes_by_category`. A derived field counts as a metric or a dimension.

An `error` event has `stage` (`fetch` or `diff`), `error_class` and `error_message`. Secrets are removed from the message. The loop continues with the next data view.

With `--log-format json`, the log on stderr also has the events `watch_loop_start`, `watch_cycle_complete` and `watch_loop_stop`.

#### Stopping

Ctrl+C or SIGTERM ends the loop after the current data view, with exit code 0. A second Ctrl+C stops at once. When the sign-in fails at the start, the run exits 1.

#### Incompatible Flags

Watch mode cannot be combined with another command or with the options in this table. The run exits 1.

| Family | Flags |
|---|---|
| Output | `--format`, `--output`, `--agent-mode`, and `--run-summary-json -`. A file path is allowed for the run summary |
| Data views | Data views outside of `--watch` |
| Other runs | `--org-report`, `--diff`, `--batch`, `--stats`, `--dry-run`, `--interactive`, `--trending-window` |
| Quality | `--quality-policy`, `--fail-on-quality` |
| Inventory | `--inventory-summary`, `--include-all-inventory` |
| Discovery | `--list-dataviews`, `--list-connections`, `--list-datasets`, `--describe-dataview`, `--list-metrics`, `--list-dimensions`, `--list-segments`, `--list-calculated-metrics` |
| Snapshots | `--snapshot`, `--list-snapshots`, `--prune-snapshots`, `--diff-snapshot`, `--compare-with-prev`, `--compare-snapshots`, `--diff-labels` |
| Profiles and configuration | `--profile-list`, `--profile-add`, `--profile-import`, `--profile-test`, `--profile-show`, `--show-config`, `--config-status`, `--config-json`, `--validate-config` |
| Git | `--git-init`, `--git-commit`, `--git-push` |

### Quality

[Data Quality](DATA_QUALITY.md) lists the checks and their severity.

| Option | Description | Default |
|--------|-------------|---------|
| `--fail-on-quality SEVERITY` | Exit 2 when there is an issue of this severity or higher: `CRITICAL`, `HIGH`, `MEDIUM`, `LOW` or `INFO` | - |
| `--quality-report FORMAT` | Write only the list of issues, as `json` or `csv`, and no SDR | - |
| `--max-issues N` | Keep only the N most severe issues. 0 keeps all | 0 |
| `--quality-policy PATH` | Read `fail_on_quality`, `quality_report`, `max_issues` and `allow_partial` from a JSON file. An option on the command line comes before the file | - |
| `--allow-partial` | Write an SDR from the parts that could be read, see [above](#when-an-sdr-is-blocked). It cannot be combined with `--quality-report` or `--fail-on-quality` | False |
| `--skip-validation` | Do not run the quality checks | False |

`--fail-on-quality` and `--quality-report` work for SDR generation only, and not with `--skip-validation`. `--fail-on-quality` works with `--inventory-only` only when you also give `--quality-report`, because no checks run otherwise.

### Inventory

[Inventory Overview](INVENTORY_OVERVIEW.md) describes the columns, the scores and the summaries.

| Option | Description | Default |
|--------|-------------|---------|
| `--include-segments` | Add the segments | False |
| `--include-calculated` | Add the calculated metrics | False |
| `--include-derived` | Add the logic of the derived fields. It works for an SDR and for `--inventory-summary` | False |
| `--include-all-inventory` | Add all three. For snapshots, and with `--git-commit`, it adds segments and calculated metrics | False |
| `--inventory-only` | Write only the inventories, without the rest of the SDR | False |
| `--inventory-summary` | Print numbers for each inventory, and write no SDR. With `--format json`, `--output` can name a file or stdout for one data view. Exits 1 when an inventory cannot be read | False |

`--inventory-only` and `--inventory-summary` need an option that names an inventory, e.g., `--include-segments`. They cannot be combined with each other.

`--diff` of two data views does not support inventories, because each data view has its own segment and calculated metric IDs. See [Inventory Diff](DIFF_COMPARISON.md#inventory-diff-snapshot-only).

### Batch

[Batch Processing](BATCH_PROCESSING_GUIDE.md) shows complete examples.

| Option | Description | Default |
|--------|-------------|---------|
| `--batch` | Process the data views in parallel. Two or more data views turn it on | False |
| `--workers N` | Number of data views that run at the same time, from 1 to 256. `auto` chooses it from the CPU and the number of data views | auto |
| `--continue-on-error` | Go on when a data view fails. Without it, the batch stops at the first failure. The run exits 1 in both cases | False |

With 20 or more data views, the tool asks before it starts. It does not ask with `--yes`, `--quiet` or `--dry-run`, or outside a terminal.

### Resilience

[Resilience Layering](RESILIENCE_LAYERING.md) explains how these options work together. [Performance](PERFORMANCE.md) covers the workers.

| Option | Description | Default |
|--------|-------------|---------|
| `--max-retries N` | Number of times that a failed request is sent again. 0 turns retries off | 3 |
| `--retry-base-delay N` | Seconds before the first retry | 1.0 |
| `--retry-max-delay N` | Longest time in seconds between two retries | 30.0 |
| `--api-auto-tune` | Measure the API and log a suggested number of workers. The suggestion does not change the run | False |
| `--api-min-workers N` | With `--api-auto-tune`, the lowest number of API workers for each data view. More than 3 has no further effect | 1 |
| `--api-max-workers N` | With `--api-auto-tune`, the highest number. With 1 or 2, fewer requests run at the same time | 10 |
| `--circuit-breaker` | Refuse new requests of a data view after repeated failures | False |
| `--circuit-failure-threshold N` | Number of failures in a row before requests are refused | 5 |
| `--circuit-timeout SECONDS` | Time before a request is tried again | 30 |

These options have no effect. They still exist so that old scripts run, and they will be removed in version 4.0.

| Option | Description | Default |
|--------|-------------|---------|
| `--enable-cache` | No effect | False |
| `--clear-cache` | No effect | False |
| `--cache-size N` | No effect | 1000 |
| `--cache-ttl N` | No effect | 3600 |
| `--shared-cache` | No effect | False |

### Profiles and Configuration

[Configuration](CONFIGURATION.md) explains the files, the order of the sources and the profiles.

| Option | Description | Default |
|--------|-------------|---------|
| `--config-file PATH`, `--config PATH` | Read the credential from this file. It cannot be combined with `--profile` | config.json |
| `--profile NAME`, `-p NAME` | Use the credential of this profile | `$CJA_PROFILE` |
| `--show-config` | Show every source of the credential and any problems, without an API call. Exits 1 when the credential is not ready to use | False |
| `--config-status` | Show the credential that is used, with masked values and without an API call | False |
| `--config-json` | Print `--config-status` or `--show-config` as JSON. The JSON of `--config-status` has its own older shape | False |
| `--validate-config` | Check the installation, the credential, the API and the output folder | False |
| `--sample-config` | Write a template to `config.sample.json` | False |
| `--profile-list` | List the profiles | False |
| `--profile-add NAME` | Create a profile. The tool asks for each value | - |
| `--profile-show NAME` | Show a profile with masked values | - |
| `--profile-test NAME` | Test the sign-in and the data views call of a profile. Supports `--format json` | - |
| `--profile-import NAME FILE` | Create a profile from a JSON file, a `.env` file or a profile folder | - |
| `--profile-overwrite` | With `--profile-import`, replace an existing profile | False |

### Logging

| Option | Description | Default |
|--------|-------------|---------|
| `--log-level LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` | INFO |
| `--log-format FORMAT` | `text`, or `json` with one JSON object for each line | text |
| `--production` | Write warnings and errors only | False |

SDR runs also write a log file to the folder `logs` in the working folder. When the tool cannot write there, it prints a warning and logs to the console only. [Configuration](CONFIGURATION.md) describes the file names and the fields.

### Notion Integration

[Notion Setup](NOTION_SETUP.md) explains the setup, the registry database and its columns. The integration needs the `notion` extra.

| Option | Description | Default |
|--------|-------------|---------|
| `--format notion` | Publish an SDR as a Notion page, or an org report as rows of the registry | - |
| `--push-to-notion JSON_FILE` | Publish an SDR that you saved as JSON, without a CJA request | - |
| `--notion-force-new` | Create a new page, also when the data view already has one | False |
| `--notion-database-id ID` | Registry database that gets a row for each data view. It comes before `NOTION_DATABASE_ID` | - |
| `--notion-create-database` | Create the registry when no database ID is set, and print its ID. Run it with one data view | False |
| `--notion-database-title NAME` | Title of the new registry. It comes before `NOTION_DATABASE_TITLE` | `CJA SDR Registry` |
| `--notion-repair-database` | Add missing columns to the registry. It never changes or removes a column | False |
| `--notion-prune-orphans` | Move the pages that `--notion-force-new` replaced to the Notion trash | False |
| `--notion-print-database-schema` | Print the columns of the registry. This needs no credential | False |

- The page IDs are in `.notion_pages.json` in the output folder. Use the same `--output-dir` each time, so that the next run updates the page.
- `--workers` above 1 exits 1 with `--format notion`, because the pages are published one after the other.
- `--notion-create-database` exits 1 with several data views when no database ID is set.
- An org report fills one row for each data view and creates no pages. The columns for segments, calculated metrics and derived fields stay empty, and Data Quality is `unknown`.
- `--push-to-notion` prints `notion://pages/<id>` on stdout. With `--run-summary-json -`, this line goes to stderr.

## Machine-Readable Errors

Errors are JSON lines on stderr when the output is for a program, i.e., with `--format json`, `--format csv`, `--output -`, `--agent-mode` or `--log-format json`:

```json
{"error": "dv_12345 - Data view validation failed: Data view dv_12345 not found", "error_type": "data_view_lookup_error", "failure_code": "DATAVIEW_LOOKUP_INVALID", "data_view_id": "dv_12345"}
```

SDR generation, batch runs, the quality report, the inventory summary, diff, snapshots, the org report, discovery and `--stats` use this form. Every object has `error` and `error_type`. Frequent types are `configuration_error`, `connectivity_error`, `not_found`, `ambiguous_name`, `data_view_lookup_error` and `output_error`. `failure_code` is there when a data view was processed and failed. See [Failure Codes](FAILURE_CODES.md).

Stderr can also have text lines, e.g., `Error [no_credential]: ...` or log lines. With `--agent-mode` or `--log-format json`, the log lines are JSON too. Read stderr line by line, and ignore a line that is not JSON.

### Run Summary

`--run-summary-json` writes one JSON object about the run, also when the run fails. The current `summary_version` is `1.1`. New keys can be added at any time, so ignore keys that you do not know.

| Key | Content |
|-----|---------|
| `exit_code` | The exit code of the run |
| `results[]` | One entry for each processed data view, with `failure_code`, `failure_reason`, `output_file`, `output_files`, `partial_output`, `partial_reasons` and `inventory_statuses` |
| `failure_rollups` | Number of failures `by_code` and `by_reason` |
| `inputs` | The data views that you gave. `unresolved_data_view_inputs` has the names that were not found |
| `details` | Settings of the run. An org report adds `lock` and `governance_checks` |

`results` is empty when the run stops before the first data view, e.g., without a credential. Use `exit_code` and the JSON error line in this case. The summary cannot go to stdout when the output already goes there, e.g., for an SDR with `--agent-mode`.

## Fast-Path Actions

These actions need no credential and answer at once.

| Option | Description | Default |
|--------|-------------|---------|
| `-h, --help` | Show all options | - |
| `-V, --version` | Show the version | - |
| `--exit-codes` | Show all exit codes | False |
| `--explain-exit-code CODE` | Explain one exit code, with common causes. With `--run-summary-json -`, the text goes to stderr | - |
| `--completion {bash,zsh,fish}` | Print the line that turns on [tab completion](SHELL_COMPLETION.md) | - |

A script can explain a failed run without changing its stdout:

```bash
cja_auto_sdr dv_12345 --run-summary-json summary.json || cja_auto_sdr --explain-exit-code $? >&2
```

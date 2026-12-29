# Org-Wide Component Analysis Guide

This page explains how to analyze the metrics and dimensions of all data views in your organization with `--org-report`.

**Quick navigation**

- [Quick Start](#quick-start)
- [What the Report Contains](#what-the-report-contains)
- [Choose the Data Views](#choose-the-data-views)
- [More Detail in the Report](#more-detail-in-the-report)
- [Output Formats](#output-formats)
- [Governance Exit Codes](#governance-exit-codes)
- [Changes Over Time](#changes-over-time)
- [Run It Every Week in GitHub Actions](#run-it-every-week-in-github-actions)
- [Large Organizations](#large-organizations)
- [Troubleshooting](#troubleshooting)

## Quick Start

```bash
# Print the report
cja_auto_sdr --org-report

# Write an Excel workbook
cja_auto_sdr --org-report --format excel

# Print only the most important counts
cja_auto_sdr --org-report --org-stats
```

This is the output of `--org-stats` for a small organization:

```text
================================================================================
ORG STATS: 0123456789ABCDEF01234567@AdobeOrg
================================================================================
Data Views: 5 analyzed
Fetch Failures: 0
Components: 15 unique
  Metrics:    9
  Dimensions: 6
Distribution:
  Core:          5 ( 33.3%)
  Common:        9 ( 60.0%)
  Limited:       0 (  0.0%)
  Isolated:      1 (  6.7%)
Duration: 0.01s
================================================================================
```

`--org-stats` does not look for similar data views. It fetches the same data as the full report, so it is not much faster. `--org-summary` prints the console report without the list of core components and the table of component types.

## What the Report Contains

### Distribution

The tool counts in how many data views each component exists. Two components are the same when their IDs are the same.

| Group | A component is in this group when it is in |
|---|---|
| Core | at least 50% of the data views |
| Common | at least 25% of the data views, but it is not core |
| Limited | at least 2 data views, but fewer than 25% |
| Isolated | exactly 1 data view |

The first group that fits counts, from top to bottom. With only two data views, every component is therefore core.

`--core-threshold 0.7` moves the limit for core to 70%. `--core-min-count 5` makes a component core when it is in at least 5 data views, and it replaces the percentage.

The report also counts standard and derived components. `--no-component-types` leaves this part out.

### Similar Data Views

The tool compares each pair of data views. The similarity is the number of components in both, divided by the number of components in at least one of them. This value is the Jaccard similarity.

The report lists all pairs from 80%. `--overlap-threshold` changes this limit. A value above 0.9 works like 0.9, because governance checks need all pairs from 90%.

The comparison is left out when the run has more than 250 data views. `--similarity-max-dvs N` changes this number, and `--force-similarity` removes the limit. `--skip-similarity` turns the comparison off, but this saves little time. The API calls take most of the time of a run.

### Recommendations

| Type | Severity | When it appears |
|---|---|---|
| `review_overlap` | high | Two data views are at least 90% similar. |
| `fetch_errors` | high | At least one data view could not be read. |
| `review_isolated` | medium | A data view has more than 20 isolated components. |
| `standardization_opportunity` | low | More than 5 components are in at least 70% of the data views, but not in all. The run needs more than 3 data views. |
| `high_derived_ratio` | low | More than half of the components of a data view are derived. |
| `stale_data_view` | low | A data view was not changed for about 6 months. This needs `--include-metadata`. |
| `missing_descriptions` | low | At least 30% of the data views have no description. This needs `--include-metadata`. |

### How to Read the Results

| You see | It can mean | What to do |
|---|---|---|
| Two data views that are at least 90% similar | They are a planned pair, such as production and staging, or one of them is a copy that nobody needs. | Ask the owners. `--include-drift` shows which components differ. |
| Many isolated components in one data view | The data view has a special purpose, or it holds leftovers of an old project. | Ask the owner before you delete anything. `--include-metadata` shows who it is. |
| Components in most data views, but not in all | Somebody forgot to add them to the others. | Look up the data views that have them in the [JSON report](#output-formats), and add them to the rest. |

A planned pair also counts for `--duplicate-threshold`. Set this limit to the number of pairs that you want to keep.

## Choose the Data Views

```bash
# Only names that match, and without some of them
cja_auto_sdr --org-report --filter "^Prod" --exclude "Test|Dev"

# A random sample that you can repeat
cja_auto_sdr --org-report --sample 20 --sample-seed 42
```

| Option | Effect |
|---|---|
| `--filter PATTERN` | Analyze only data views whose name matches this regular expression. An invalid pattern ends the run with code 1. |
| `--exclude PATTERN` | Leave out data views whose name matches |
| `--limit N` | Analyze only the first N data views |
| `--sample N` | Analyze a random sample of N data views |
| `--sample-seed SEED` | Get the same sample each time |
| `--sample-stratified` | Take the sample from each group of names with the same start |

The patterns ignore upper and lower case. They match anywhere in the name.

A report on a part of the organization can put a component into another group. For example, a component that is isolated in a sample can be common in the full organization. Every format says when a report comes from a sample.

## More Detail in the Report

```bash
cja_auto_sdr --org-report --include-metadata --owner-summary
cja_auto_sdr --org-report --audit-naming --flag-stale
cja_auto_sdr --org-report --include-drift --include-names --format excel
cja_auto_sdr --org-report --cluster --format excel
```

| Option | What it adds |
|---|---|
| `--include-names` | The names of the components, not only the IDs |
| `--include-metadata` | Owner, dates and description of each data view |
| `--owner-summary` | A table with the counts for each owner. It needs `--include-metadata`. |
| `--include-drift` | For each similar pair, the components that only one of the two has |
| `--audit-naming` | How many names use `snake_case`, `camelCase`, `PascalCase` or another style, and name parts that many components share |
| `--flag-stale` | A list of components whose names look old |
| `--cluster` | Groups of similar data views |

**The results of `--owner-summary`, `--audit-naming` and `--flag-stale` are only in the console report and in JSON.** For another format the run prints a warning and leaves them out.

### Names That Look Old

`--flag-stale` looks for these signs:

- One of the words test, old, temp, tmp, backup, copy, deprecated, legacy, archive, obsolete or unused as a separate part of the name.
- A version at the end, such as `_v2`.
- A date, such as `_20260101` or `_2026-01-01`.

The check reads the ID of the component, or its name if you add `--include-names`. It is only a hint. Check who uses a component before you delete it.

### Clusters

`--cluster` needs the optional package scipy. Without it the run prints a warning and leaves out the clusters.

```bash
pip install "cja-auto-sdr[clustering]"
```

Each cluster has a name, its data views and a cohesion value, which says how similar the members are. `--cluster-method complete` gives tighter clusters than the default `average`.

## Output Formats

```bash
cja_auto_sdr --org-report --format all --output-dir ./reports
cja_auto_sdr --org-report --format json --output org-report.json
cja_auto_sdr --org-report --format json --output - | jq '.summary'
```

| Format | What you get |
|---|---|
| `console` | The report as text. This is the default. `--quiet` prints nothing at all here, so use it only with another format. |
| `json` | One file with all results |
| `excel` | One workbook with the sheets Summary, Data Views, Core Components, Isolated by DV, Similarity and Recommendations. The sheets Drift Details, Clusters, Governance Checks and Trending come with their options. A sheet without rows is left out. |
| `markdown`, `html` | One file |
| `csv` | A folder with one file for each table, e.g. `org_report_summary.csv`, `org_report_data_views.csv` and `org_report_components.csv`. A table without rows gets no file. |
| `all` | All of these |
| `notion` | One row for each data view in a Notion database, see [Notion Setup](NOTION_SETUP.md) |

Without `--output` the files are named `org_report_<org ID>_<time>`. For short names such as `reports` and `ci`, see [Format Aliases](OUTPUT_FORMATS.md#format-aliases).

The JSON report has these main keys:

| Key | Content |
|---|---|
| `summary` | The totals, and whether the run used a sample |
| `data_views` | The counts of each data view, and `error` if it could not be read |
| `distribution` | The components of each group, from `core` to `isolated` |
| `component_index` | For each component ID, the data views that have it |
| `similarity_pairs` | The pairs of similar data views |
| `recommendations`, `governance_checks` | The findings and the results of your limits |

This command shows which data views have the metric `orders`:

```bash
cja_auto_sdr --org-report --format json --output - |
  jq '.component_index["metrics/orders"].data_views'
```

Each similar pair has its value in `jaccard_similarity`. This command lists the pairs from 90%:

```bash
cja_auto_sdr --org-report --format json --output - |
  jq -r '.similarity_pairs[] | select(.jaccard_similarity >= 0.9)
    | "\(.data_view_1.name) <-> \(.data_view_2.name)"'
```

An Excel sheet has at most 1,048,576 rows. If Drift Details needs more, the last row and a warning say how many rows are missing. JSON has all of them.

If the folder of a CSV run already has a report, the tool first deletes the older files for similarity, recommendations, governance checks and trending. It does not touch files with other names.

## Governance Exit Codes

Set limits and let the run fail when the organization is above them.

```bash
cja_auto_sdr --org-report \
  --duplicate-threshold 3 \
  --isolated-threshold 0.4 \
  --fail-on-threshold \
  --format json --output governance-report.json
```

| Option | Effect |
|---|---|
| `--duplicate-threshold N` | Allow at most N pairs that are at least 90% similar |
| `--isolated-threshold SHARE` | Allow at most this share of isolated components, from 0.0 to 1.0 |
| `--fail-on-threshold` | Set the exit code from the checks. Without it the report only shows the results. |

| Exit code | Meaning with `--fail-on-threshold` |
|---|---|
| 0 | Every check passed. A value equal to the limit passes. |
| 1 | The run failed, or a check could not be made |
| 2 | At least one limit is exceeded, and every check could be made |

The report is still written with code 2, and also when a check could not be made.

In JSON, `governance_checks` has one entry for each check. Its `status` is `pass`, `fail` or `not_evaluated`. A check that could not be made has one of these reasons:

| Reason | What to do |
|---|---|
| `skip_similarity`, `org_stats_only` | Remove `--skip-similarity` or `--org-stats`. The duplicate check needs the similarity. |
| `similarity_guardrail` | The run has too many data views. Use a filter, a higher `--similarity-max-dvs` or `--force-similarity`. |
| `no_components` | The data views have no components. |
| `no_data_views` | Not one data view could be read. |

A check looks only at the data views that could be read. The `scope` of the entry says how many failed. If no data view could be read, the run ends with code 1, also without limits.

## Changes Over Time

### Compare With One Older Report

```bash
# Save a report
cja_auto_sdr --org-report --format json --output baseline.json

# Later, compare the organization with it
cja_auto_sdr --org-report --compare-org-report baseline.json
```

The comparison comes before the report:

```text
----------------------------------------------------------------------
CHANGES
----------------------------------------------------------------------
Data Views:  ↑1
Components:  ↑1
Core:        ↓7
Isolated:    ↓1

Data Views Added (1):
  + New View

New High-Similarity Pairs (1):
  ! dv_12345 <-> dv_67890
```

It also lists removed data views and similar pairs that no longer exist. The tool only prints the comparison. It is not in the report file.

The older report must be a JSON report with the full similarity analysis. A report from `--org-stats` or `--skip-similarity` does not work, and neither does a report from a release before 3.4. If the comparison is not possible, the run prints an error, still writes the new report and ends with code 1.

The tool warns when the two reports used different filters or limits. In this case data views can look added or removed only because one report did not include them.

### Follow a Trend

`--trending-window` compares the current run with earlier runs on the same computer.

```bash
# Use at most the last 5 runs. Without a number it is 10.
cja_auto_sdr --org-report --trending-window 5
```

This is a part of the output:

```text
TRENDING (2 snapshots, Dec 29 → Dec 29)
                       Dec 29   Dec 29
Data Views                  4        5
Components                 14       15
Core                       12        5
Isolated                    2        1
High-Sim Pairs              0        1

Top Drift:
  ▸ Staging Analytics (dv_67890)             0.73
  ▸ New View (dv_33333)                      0.60
```

The drift score goes from 0 to 1 and shows which data views changed most. It has four parts:

- The number of components counts 40%.
- The share of core and isolated components counts 20%.
- The similarity to other data views counts 20%.
- Whether the data view appeared or disappeared counts 20%.

Each run with `--trending-window` saves a snapshot of the report in `~/.cja_auto_sdr/cache/org_report_snapshots/`. The first run therefore shows no trend. Old snapshots are deleted, but the newest 25 always stay.

A snapshot does not count for the trend in these cases:

- The run used `--filter` or `--exclude`.
- `--limit` or `--sample` left out data views.
- A data view could not be read.
- The similarity analysis was not complete.

Use the same `--core-threshold`, `--core-min-count` and `--overlap-threshold` for all runs, because the counts depend on them. The tool warns when they differ, but it does not correct the numbers.

These commands manage the saved snapshots:

```bash
cja_auto_sdr --list-org-report-snapshots
cja_auto_sdr --inspect-org-report-snapshot ./org-report.json
cja_auto_sdr --prune-org-report-snapshots --org-report-keep-last 10
```

`--inspect-org-report-snapshot` says whether a report can be used for the trend, and why not.

## Run It Every Week in GitHub Actions

This workflow compares each report with the report of the last successful run. It then stores the new report for the next run.

A job can normally download artifacts only from its own run. The example therefore finds the last run with the `gh` program, which GitHub installs on its runners. This needs the permission `actions: read`.

```yaml
name: Weekly Governance Check
on:
  schedule:
    - cron: '0 9 * * 1'  # Every Monday 9 AM
  workflow_dispatch:

permissions:
  contents: read
  actions: read  # needed to download the report from the previous run

jobs:
  governance:
    runs-on: ubuntu-latest
    steps:
      - name: Setup Python
        uses: actions/setup-python@v7
        with:
          python-version: '3.14'

      - name: Install cja-auto-sdr
        run: pip install cja-auto-sdr

      - name: Download the report from the last successful run
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          prev="$(gh run list --repo "$GITHUB_REPOSITORY" --workflow "$GITHUB_WORKFLOW" \
            --status success --limit 1 --json databaseId --jq '.[0].databaseId // empty')"
          if [ -z "$prev" ]; then
            echo "No earlier successful run, so this run has no baseline."
          elif ! gh run download "$prev" --repo "$GITHUB_REPOSITORY" --name org-report-baseline --dir baseline; then
            echo "Run $prev has no org-report-baseline artifact, so this run has no baseline."
          fi

      - name: Run org-report
        env:
          ORG_ID: ${{ secrets.ORG_ID }}
          CLIENT_ID: ${{ secrets.CLIENT_ID }}
          SECRET: ${{ secrets.SECRET }}
          SCOPES: ${{ secrets.SCOPES }}
        run: |
          # --compare-org-report exits 1 when the baseline file is missing, so pass it only when there is one.
          if [ -f baseline/org-report.json ]; then
            cja_auto_sdr --org-report --format json --output org-report.json \
              --compare-org-report baseline/org-report.json
          else
            cja_auto_sdr --org-report --format json --output org-report.json
          fi

      - name: Store the report as the next baseline
        uses: actions/upload-artifact@v7
        with:
          name: org-report-baseline
          path: org-report.json
          retention-days: 90
```

The comparison is in the log of the job. If the report fails, the run fails, and the next run uses the older report again. If no run succeeds for 90 days, the stored report expires and the next run starts without one.

To make the job fail on a limit, add the options from [Governance Exit Codes](#governance-exit-codes).

## Large Organizations

- Use `--filter`, `--limit` or `--sample` to read fewer data views. This shortens the run most.
- Use `--use-cache` when you run the report several times. The tool then keeps the components of each data view for 24 hours. `--cache-max-age HOURS` changes the time, and `--refresh-cache` empties the cache first.
- Add `--validate-cache` to reuse a stored data view only when CJA shows the same modification date.
- Use `--memory-limit MB` to stop a run when the list of components needs more memory than this. The tool prints a warning from 100 MB, and `--memory-warning MB` changes this limit.

The cache is one file, `~/.cja_auto_sdr/cache/org_report_cache.json`. If the tool cannot read or write it, the run goes on without it.

## Troubleshooting

### "No data views found matching criteria"

Check the patterns of `--filter` and `--exclude`. Run `cja_auto_sdr --list-dataviews` to see the names that your account can read.

### Some data views show ERROR

The recommendation `fetch_errors` has only the number of data views. The reason for each one is in the JSON report:

```bash
cja_auto_sdr --org-report --format json --output - |
  jq '.data_views[] | select(.error) | {id, name, error}'
```

Often the account has no access to these data views. See [API Permission Errors](TROUBLESHOOTING.md#api-permission-errors).

### "Another --org-report is already running"

Only one report can run at a time for one organization. The message shows the process that holds the lock, if the tool knows it.

1. Check whether another terminal or a scheduled job runs a report, and wait until it ends.
2. If the other run crashed, start the report again. Normally the operating system has already released the lock.
3. On a file system without this kind of lock, the tool uses a lock that expires. By default this takes 3,600 seconds. `--lock-stale-threshold 900` makes it 15 minutes.

The lock files are in `~/.cja_auto_sdr/locks/`. The variable `CJA_LOCK_BACKEND` chooses the kind of lock. It can be `auto` (default), `fcntl` or `lease`.

## See Also

- [CLI Reference](CLI_REFERENCE.md): all options, defaults and exit codes
- [Data View Comparison](DIFF_COMPARISON.md): the exact differences between two data views
- [Batch Processing](BATCH_PROCESSING_GUIDE.md): one document for each data view, and schedules
- [Notion Setup](NOTION_SETUP.md): the report as a catalog in Notion
- [Configuration](CONFIGURATION.md): credentials and profiles

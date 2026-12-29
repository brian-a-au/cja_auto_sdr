# Data View Comparison Guide

This page explains how to compare two data views, or one data view at two points in time.

**Quick navigation**

- [Which Command to Use](#which-command-to-use)
- [Snapshots](#snapshots) and the [Snapshot Format](#snapshot-format)
- [How Comparison Works](#how-comparison-works) and the [Extended Fields](#extended-fields)
- [Console Output](#console-output)
- [Report Files](#report-files)
- [Exit Codes](#exit-codes)
- [CI/CD Integration](#cicd-integration)
- [Automatic Snapshots and Retention](#automatic-snapshots-and-retention)
- [Options](#options)
- [Inventory Diff (Snapshot Only)](#inventory-diff-snapshot-only)
- [Troubleshooting](#troubleshooting)

## Which Command to Use

| You want to compare | Command |
|---|---|
| Two data views as they are now | `cja_auto_sdr --diff dv_12345 dv_67890` |
| A data view with a snapshot file | `cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json` |
| A data view with its newest saved snapshot | `cja_auto_sdr dv_12345 --compare-with-prev` |
| Two snapshot files | `cja_auto_sdr --compare-snapshots ./before.json ./after.json` |

The first data view or file is the source, and the second one is the target. In a comparison with a snapshot, the snapshot is the source and the current state is the target. `--reverse-diff` swaps the two sides.

`--compare-snapshots` reads only the two files. It needs no credentials and no network.

You can write a data view name in place of an ID. A diff needs exactly one data view for each name. If a name matches more than one data view, the tool shows a numbered list in a terminal and stops with an error in a script. See [Data View Names](DATA_VIEW_NAMES.md).

## Snapshots

A snapshot is a JSON file with the metrics and dimensions of one data view. Save one before you change a data view, so that you can see later what changed.

```bash
# Save the state before the change
cja_auto_sdr dv_12345 --snapshot ./baseline.json

# Compare the current state with it
cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json
```

You can also compare a snapshot with another data view. This is the way to compare two organizations, because one run uses the credentials of one [profile](CONFIGURATION.md#profile-management):

```bash
cja_auto_sdr --profile client-a dv_12345 --snapshot ./client-a.json
cja_auto_sdr --profile client-b dv_67890 --diff-snapshot ./client-a.json
```

## Snapshot Format

This is a shortened snapshot file. The component records hold more fields than shown here.

```json
{
  "snapshot_version": "1.0",
  "created_at": "2026-12-29T20:57:51.610416+00:00",
  "data_view_id": "dv_12345",
  "data_view_name": "Production Analytics",
  "owner": "Owner One",
  "description": "Main data view",
  "metrics": [
    {"id": "metrics/orders", "name": "Orders", "type": "int"}
  ],
  "dimensions": [
    {"id": "variables/page", "name": "Page", "type": "string"}
  ],
  "metadata": {
    "tool_version": "x.y.z",
    "metrics_count": 1,
    "dimensions_count": 1
  }
}
```

A snapshot that you save with `--include-calculated` or `--include-segments` has these additions:

- `snapshot_version` is `2.0`. Files from older releases can say `1.0`. The tool reads both.
- `calculated_metrics_inventory` and `segments_inventory` hold the records of the inventory. Each list exists only when you used its option.
- `metadata` has `calculated_metrics_count` and `segments_count`.

A snapshot has no separate inventory of derived fields. The rules of a derived field are in the `fieldDefinition` of its metric or dimension.

## How Comparison Works

The tool matches metrics and dimensions by their ID, for example `metrics/orders`. The name plays no part in the match, so a renamed component is a modified component.

| State | Symbol | Meaning |
|---|---|---|
| Added | `+` | The component is only in the target. |
| Removed | `-` | The component is only in the source. |
| Modified | `~` | The component is in both, and at least one compared field differs. |
| Unchanged | none | The component is in both, and all compared fields are equal. |

The tool compares these fields by default:

- `name`
- `title`
- `description`
- `type`
- `schemaPath`

`--ignore-fields description,title` leaves out the fields that you name.

### Extended Fields

`--extended-fields` also compares these fields:

| Field | Meaning |
|---|---|
| `hidden`, `hideFromReporting` | Visibility of the component |
| `precision` | Number of decimal places |
| `segmentable` | Whether segments can use the component |
| `hasData` | Whether the component has data |
| `approved` | Approval status |
| `bucketingSetting`, `persistenceSetting` | Settings of a dimension |
| `fieldDefinition` | Rules and values of a derived field |

**A change in the logic of a derived field is reported only with `--extended-fields`.** Without this option the run ends with exit code 0 when nothing else changed. If a snapshot has no `fieldDefinition`, the tool cannot detect such a change, and the JSON report says so in `coverage.limitations`.

**Settings that are saved but not compared.** A snapshot also holds `attributionSetting`, `includeExcludeSetting`, `noValueOptionsSetting`, `defaultDimensionSort`, `sourceFieldId` and `tags` when CJA sends them. No diff mode compares them. For example, a new attribution model of a metric is not reported. To check these settings, compare the snapshot files with another program, such as `git diff`.

**Names without effect.** The list `coverage.compare_fields` in the JSON report has some names that the tool does not request from CJA, such as `format`, `persistence` and `attribution`. They normally show no change.

### Equal Values

Some differences in the stored text are not a change:

- Null, NaN and empty text are equal.
- Spaces at the start and end of a text do not count.
- The order of keys in an object does not count.

The order of a list does count, except for the lists of an inventory, such as `tags` and `metric_references`. The tool compares `fieldDefinition` more strictly. Only the order of object keys is ignored there, and a definition that is stored as JSON text equals the same definition stored as an object.

### Name, Owner and Description of the Data View

The report shows a change of the name, the owner or the description of the data view. Such a change does not count by default, so the exit code can still be 0. `--include-metadata-changes` makes it count for the exit code. It never counts for `--warn-threshold`.

## Console Output

This is the main part of a real report. Two long columns of the summary table are shortened here.

```text
SUMMARY
                 Before      After      Added    Removed   Modified    Unchanged      Changed
Metrics               3          4         +1         -0         ~2            1      (75.0%)
Dimensions            3          2         +0         -1         ~1            1      (66.7%)

METRICS CHANGES (3)
  [+] metrics/cart_adds  "Cart Adds"
  [~] metrics/orders     "Completed orders"
      name: 'Orders' -> 'Completed orders'; description: 'Description of orders' -> 'Orders that were paid'
  [~] metrics/revenue    "Revenue"
      type: 'currency' -> 'decimal'

DIMENSIONS CHANGES (2)
  [-] variables/campaign "Campaign"
  [~] variables/page     "Page"
      schemaPath: 'web.page' -> 'web.pageName'

================================================================================
Total: 1 added, 1 removed, 3 modified
  Metrics: 1 added, 0 removed, 2 modified
  Dimensions: 0 added, 1 removed, 1 modified
================================================================================
```

**How the percentage is made.** Changed is (added + removed + modified) divided by the larger of the two component counts. In the example, the metrics have 3 changes and the target has 4 metrics, which gives 75.0%. The value can be above 100%, because added and removed components both count. This happens when most components were replaced by others, or when you compare two data views that have little in common.

**Long values are cut.** The default view shows at most 30 characters of a value and then `...`. Use `--side-by-side` or a report file to see the full text. Null values show as `(empty)`, and empty text shows as `''`.

### Side by Side

`--side-by-side` shows each modified component as a small table. It works in the console and in Markdown.

```text
  [~] metrics/revenue    "Revenue"
    ┌─────────────────────────────────────┬─────────────────────────────────────┐
    │ Before                              │ After                               │
    ├─────────────────────────────────────┼─────────────────────────────────────┤
    │ type: currency                      │ type: decimal                       │
    └─────────────────────────────────────┴─────────────────────────────────────┘
```

### Grouped by Field

`--group-by-field` puts the same kind of change together. This helps when one change touched many components.

```text
⚠  BREAKING CHANGES DETECTED
----------------------------------------
  metrics/revenue: type changed
    'currency' → 'decimal'
  variables/page: schemaPath changed
    'web.page' → 'web.pageName'

CHANGES BY FIELD
--------------------------------------------------------------------------------

name (1 component):
  metrics/orders: 'Orders' → 'Completed orders'

schemaPath (1 component):
  variables/page: 'web.page' → 'web.pageName'
```

Each section shows at most 10 items. `--group-by-field-limit 25` changes the number, and `0` shows all items.

The block "BREAKING CHANGES DETECTED" lists changes of `type` and `schemaPath`. The `advisories` in the JSON report count removed components as breaking changes too.

## Report Files

Add `--format` to write a report. Without `--diff-output` the tool chooses the file name and writes to the current folder or to `--output-dir`.

```bash
cja_auto_sdr --diff dv_12345 dv_67890 --format html --output-dir ./reports
cja_auto_sdr --diff dv_12345 dv_67890 --format markdown --diff-output changes.md
cja_auto_sdr --diff dv_12345 dv_67890 --format json --output -
```

| Format | What you get |
|---|---|
| `json` | One file with `summary`, `coverage`, `metric_diffs`, `dimension_diffs` and `advisories` |
| `markdown`, `html` | One file with the summary and the changes |
| `excel` | One workbook with the sheets Summary, Metadata, Coverage, Metrics Diff and Dimensions Diff |
| `csv` | A folder with `summary.csv`, `metadata.csv`, `coverage.csv`, `metrics_diff.csv` and `dimensions_diff.csv` |
| `all` | All of these, and the console report |

Notes on where the report goes:

- Do not redirect the output with `>` to save a Markdown or HTML report. The redirected text holds only the progress messages. Use `--diff-output`.
- `--output -` works with JSON only. `--output FILE` is ignored in diff modes.
- `--diff-output` also saves the console report or the pull request comment as text.
- `csv` and `all` write several files, so they ignore `--diff-output` and print a warning. Use `--output-dir`.
- `--diff-output -` is an error.

**One entry of the JSON report.** `metric_diffs`, `dimension_diffs` and the inventory lists have one entry for each component, also for unchanged ones:

```json
{
  "id": "metrics/orders",
  "name": "Completed orders",
  "change_type": "modified",
  "changed_fields": {
    "name": {"source": "Orders", "target": "Completed orders"}
  }
}
```

`change_type` is `added`, `removed`, `modified` or `unchanged`. The full records are in `source_data` and `target_data`. This command prints one line for each changed field:

```bash
jq -r '(.metric_diffs + .dimension_diffs)[] | select(.change_type == "modified")
  | .id as $id | .changed_fields | to_entries[]
  | "\($id) \(.key): \(.value.source) -> \(.value.target)"' diff.json
```

**What the report compared.** The `coverage` object of the JSON report and the Coverage part of the HTML, CSV and Excel reports name the compared fields, the ignored fields, the component types and the active filters. The JSON object also has a list `limitations`:

| Code | Meaning |
|---|---|
| `warn_threshold_uses_component_percent_only` | The threshold looks only at metrics and dimensions. This code is always there. |
| `show_only_filters_change_detection` | `--show-only` was used, so hidden change types do not count. |
| `field_definition_missing_in_snapshot` | `--extended-fields` was used, but a component has no `fieldDefinition` on at least one side. |

## Exit Codes

| Code | Meaning in a diff |
|---|---|
| 0 | No differences |
| 1 | Error |
| 2 | Differences found |
| 3 | More change than `--warn-threshold` allows |

A mistyped option also ends with code 2, because the option parser uses this code. Test a new command once by hand before you use it in a script.

`--warn-threshold 5` ends with code 3 when the change percent of the metrics or of the dimensions is above 5. `--quiet-diff` prints no report, so only the exit code is left.

`--show-only` removes the other change types before the tool counts. With `--show-only added` a run with only removed components ends with code 0, and the threshold sees only the added components.

## CI/CD Integration

GitHub Actions stops a step at the first command that does not end with 0. Save the exit code with `|| code=$?`, or the lines after the diff never run.

This workflow compares two data views for each pull request. It posts the result as a comment and fails only on an error.

```yaml
name: Compare data views

on: pull_request

permissions:
  pull-requests: write

jobs:
  compare:
    runs-on: ubuntu-latest
    env:
      ORG_ID: ${{ secrets.ORG_ID }}
      CLIENT_ID: ${{ secrets.CLIENT_ID }}
      SECRET: ${{ secrets.SECRET }}
      SCOPES: ${{ secrets.SCOPES }}
    steps:
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: pip install cja-auto-sdr
      - name: Compare
        id: diff
        run: |
          code=0
          cja_auto_sdr --diff dv_12345 dv_67890 \
            --format-pr-comment --diff-output comment.md || code=$?
          if [ "$code" -eq 1 ]; then
            echo "The comparison failed."
            exit 1
          fi
          echo "code=$code" >> "$GITHUB_OUTPUT"
      - name: Comment
        if: steps.diff.outputs.code != '0'
        run: gh pr comment "$PR" --repo "$GITHUB_REPOSITORY" --body-file comment.md
        env:
          GH_TOKEN: ${{ github.token }}
          PR: ${{ github.event.pull_request.number }}
```

In GitHub Actions, the tool also adds a Markdown summary of the diff to the summary page of the run.

This script allows small changes and stops on large ones:

```bash
code=0
cja_auto_sdr --diff dv_12345 dv_67890 --warn-threshold 5 --quiet-diff || code=$?
case "$code" in
  0) echo "No differences." ;;
  2) echo "Differences, but not more than 5%." ;;
  3) echo "More than 5% changed."; exit 1 ;;
  *) echo "The comparison failed."; exit 1 ;;
esac
```

## Automatic Snapshots and Retention

`--auto-snapshot` saves the current state of each live data view of the comparison. The files go to `./snapshots`, or to the folder of `--snapshot-dir`. A file name looks like this: `Production_Analytics_dv_12345_20261229_205751.json`. The time is UTC.

With these two options, each run shows what changed since the run before. The very first run needs a snapshot, so save one into `./snapshots` first.

```bash
cja_auto_sdr dv_12345 --snapshot ./snapshots/first.json
cja_auto_sdr dv_12345 --compare-with-prev --auto-snapshot
```

By default all snapshots stay. These options delete old ones after a new one is saved. They count for each data view separately.

| Option | What it keeps |
|---|---|
| `--keep-last N` | The newest N snapshots. `0` keeps all. |
| `--keep-since PERIOD` | Snapshots that are not older than `7d`, `2w`, `1m` (30 days) or a number of days such as `30` |
| `--auto-prune` | The same as `--keep-last 20 --keep-since 30d`. It has an effect only when you give neither of these two options. |

You can also list and delete snapshots without a comparison:

```bash
cja_auto_sdr --list-snapshots
cja_auto_sdr --list-snapshots dv_12345 --format json --output -

# Show what would be deleted, then delete it
cja_auto_sdr --prune-snapshots --keep-last 10 --dry-run
cja_auto_sdr --prune-snapshots --keep-last 10
```

These two commands accept data view IDs, not names. To keep the history in git, see [Git Integration](GIT_INTEGRATION.md). To compare in a loop that keeps running, see [Watch Mode](CLI_REFERENCE.md#watch-mode).

## Options

These options change what the diff compares or shows. The [CLI Reference](CLI_REFERENCE.md) lists every option with its default.

| Option | Effect |
|---|---|
| `--changes-only` | Leave out unchanged components and empty sections |
| `--summary` | Show only the totals. This works in the console only. |
| `--show-only TYPES` | Show only `added`, `removed`, `modified` or `unchanged`, separated by commas |
| `--metrics-only`, `--dimensions-only` | Compare only one of the two component types |
| `--diff-labels A B` | Names for the two sides in the report |
| `--reverse-diff` | Swap source and target |
| `--quiet-diff` | Print no report |

The other sections of this page explain the rest, e.g. `--ignore-fields`, `--side-by-side` and `--warn-threshold`.

## Inventory Diff (Snapshot Only)

A comparison of one data view over time can include calculated metrics and segments. Save the snapshot with the same options that you use later for the comparison.

```bash
cja_auto_sdr dv_12345 --snapshot ./before.json \
  --include-calculated --include-segments
cja_auto_sdr dv_12345 --diff-snapshot ./before.json \
  --include-calculated --include-segments
```

The options also work with `--compare-with-prev` and `--compare-snapshots`. `--include-all-inventory` stands for both options in snapshot and diff modes.

**Only for the same data view.** Calculated metrics and segments have IDs that belong to one data view. The tool does not try to match them by name or formula, because two metrics with the same name can calculate different things. `--diff` with an inventory option is an error, and so is a snapshot of another data view.

**Both sides must have the data.** If one side has no inventory that you ask for, the run stops with exit code 1. The same happens when the tool cannot fetch it. An empty list in a snapshot is valid. No snapshot is saved or deleted after such an error.

**What the report adds.** The console shows an INVENTORY part in the summary and a section "INVENTORY CHANGES". JSON has `inventory_summary`, `calculated_metrics_diffs` and `segments_diffs`. Excel has the sheets Calc Metrics Diff and Segments Diff. The total counts these changes too, but they have no percentage and do not count for `--warn-threshold`.

**What is compared.** The tool compares the full definition, `definition_json`, and these fields:

- For both types it compares `name`, `description`, `owner`, `approved`, `tags`, `complexity_score`, `functions_used`, `metric_references`, `segment_references` and `nesting_depth`.
- For calculated metrics it also compares `formula_summary`.
- For segments it also compares `definition_summary` and `dimension_references`.

You can use all these names with `--ignore-fields`. A definition holds the ID of each component that it uses. To ignore a change of this ID, add the matching `*_references` field. CJA can also store the display name of the component in the definition. A new display name is still reported, unless you ignore `definition_json`. To compare only the listed fields, ignore `definition_json`. If one of the two sides has no definition, the tool compares the other fields and prints a warning.

A new release can write a summary text in another way. When the definitions are equal, a difference in `formula_summary` alone is not reported.

**Derived fields.** `--include-derived` belongs to the SDR document. It is an error with `--diff` and `--snapshot`, and it has no effect in the other diff modes. Use `--extended-fields` to compare the rules of derived fields.

## Troubleshooting

`source snapshot missing requested data` means that the snapshot has no inventory. Save it again with the inventory options, or compare without them.

For all other messages, see [Diff and Snapshot Errors](TROUBLESHOOTING.md#diff-and-snapshot-errors).

## See Also

- [Git Integration](GIT_INTEGRATION.md): keep snapshots in a git repository
- [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md): compare all data views of an organization
- [Inventory Overview](INVENTORY_OVERVIEW.md): calculated metrics, segments and derived fields
- [Output Formats](OUTPUT_FORMATS.md): file formats and file names
- [CLI Reference](CLI_REFERENCE.md): all options and exit codes

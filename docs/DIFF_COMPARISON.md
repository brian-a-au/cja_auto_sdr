# Data View Comparison Guide

Compare two CJA data views to identify differences in metrics, dimensions, and metadata. This feature enables environment validation, migration verification, and change tracking over time.

Snapshot discovery and retention admit only usable component and optional inventory structures. Truthy component and inventory IDs must be strings; legacy falsy IDs remain skipped. Malformed rows, unusable IDs, and ISO timestamps that overflow UTC or epoch conversion are skipped and left untouched; they do not consume retention quota. Explicit file loading and comparison report input errors. Omitted legacy arrays and inventories remain supported. Missing, blank, or ordinarily malformed timestamps retain the file-mtime fallback, and naive diff timestamps remain interpreted in local time.

## Overview

The diff comparison feature allows you to:
- **Compare two live data views** (e.g., Production vs Staging)
- **Compare against a saved snapshot** (track changes over time)
- **Compare inventory items** in snapshot diffs for the same data view (calculated metrics, segments)
- **Generate diff reports** in all supported output formats
- **Integrate with CI/CD pipelines** using exit codes
- **Publish GitHub Actions summaries** automatically via `GITHUB_STEP_SUMMARY`

## How Comparison Works

### Component Matching

Components (metrics and dimensions) are matched between source and target data views using their **unique ID** (e.g., `metrics/pageviews`, `dimensions/page`). This ID-based matching ensures accurate comparison even when display names change.

### Change Detection

For each component, the comparison identifies one of four states:

| Change Type | Symbol | Description |
|-------------|--------|-------------|
| **Added** | `+` | Component exists in target but not in source |
| **Removed** | `-` | Component exists in source but not in target |
| **Modified** | `~` | Component exists in both, but field values differ |
| **Unchanged** | | Component exists in both with identical field values |

### Fields Compared

By default, the following fields are compared to detect modifications:

| Field | Description |
|-------|-------------|
| `name` | Display name of the component |
| `title` | Title/label shown in UI |
| `description` | Component description text |
| `type` | Data type (string, int, decimal, etc.) |
| `schemaPath` | Schema mapping path |

Use `--ignore-fields` to exclude specific fields from comparison (e.g., ignore description changes).

### Metadata Changes and Coverage

Data view name, owner, and description changes are always reported (`summary.metadata_changes` in JSON, a `Metadata changes: N` line in console, Markdown, PR comment and GitHub step summary output), but by default they do not count as changes: `has_changes`, the exit code, and `--quiet-diff` ignore them. Add `--include-metadata-changes` to count them. Counts of added, removed, and modified components, and `--warn-threshold`, always stay component-only.

JSON output also carries a top-level `coverage` object that states what was compared: `compare_fields` (after `--ignore-fields`), `ignored_fields`, `component_types`, `inventories`, `metadata_fields`, `metadata_policy` (`reported` or `included`), `show_only`, and `limitations`. Limitation codes:

| Code | Meaning |
|------|---------|
| `warn_threshold_uses_component_percent_only` | `--warn-threshold` looks only at the metric and dimension change percent. Always listed. |
| `show_only_filters_change_detection` | `--show-only` removes filtered change types before change detection, so hidden types do not affect `has_changes` or the exit code. Listed only when `--show-only` is used. |
| `field_definition_missing_in_snapshot` | `--extended-fields` was used but matched components lack `fieldDefinition` on one or both sides (for example an older snapshot), so derived-field logic changes may not be detected. |

> **Note:** `--show-only` also narrows change detection today. This is documented behavior, not a change.

HTML, CSV, and Excel reports show the same information. All three always state the metadata policy (`reported` or `included`), even when there are no metadata changes. The HTML summary also shows the `Metadata changes: N` line and a "Comparison coverage" table. CSV output adds `metadata_changes` and `metadata_policy` rows to `metadata.csv` and writes a `coverage.csv` file (`Property,Value`, list values joined with `; `). Excel output adds `Metadata Changes` and `Metadata Policy` rows to the `Metadata` sheet and a `Coverage` sheet after it. When a result has no coverage (for example one built from an older snapshot), the coverage table, `coverage.csv`, and `Coverage` sheet are left out.

### Extended Fields

Use `--extended-fields` to compare these fields of a metric or dimension as well:

| Field | Description |
|-------|-------------|
| `hidden` | Whether the component is hidden |
| `hideFromReporting` | Hide from reporting UI |
| `precision` | Decimal precision for numeric values |
| `segmentable` | Can be used in segments |
| `hasData` | Whether component has data |
| `approved` | Approval status |
| `bucketingSetting` | Bucketing settings object (dimensions) |
| `persistenceSetting` | Persistence settings object (dimensions) |
| `fieldDefinition` | Captured derived-field rules and literal values |

**Names that have no effect with current CJA data.** The comparison also accepts `format`, `reportable`, `componentType`, `attribution`, `attributionModel`, `lookbackWindow`, `dataType`, `bucketing`, `persistence`, `allocation`, `formula`, `isCalculated` and `derivedFieldId`. The tool does not request these names from CJA, so a snapshot normally does not hold them and they never show a change. They are compared only when both snapshots, or one of them, contain them. `coverage.compare_fields` in the JSON output lists them all the same.

**Settings that are saved but not compared.** A snapshot also holds `attributionSetting`, `includeExcludeSetting`, `noValueOptionsSetting`, `defaultDimensionSort`, `sourceFieldId` and `tags` when CJA sends them. No diff mode compares them. For example, a change of the attribution model of a metric, or of the "no value" option of a dimension, is not reported. To check these settings, compare the snapshot files with another tool, e.g., `git diff`.

Derived-field logic changes require `--extended-fields`. Python callers can also select
`DataViewComparator(compare_fields=["fieldDefinition"])`; default comparison fields remain unchanged.
Use `--ignore-fields fieldDefinition` to exclude definitions from extended comparison.
Definitions are compared only when captured in the metric/dimension payloads. Older snapshots
without definitions remain readable, but cannot establish complete derived-logic coverage.

### Metadata Comparison

In addition to components, the comparison tracks data view metadata changes:
- **Data view name** - Display name of the data view
- **Owner** - Owner/creator of the data view
- **Description** - Data view description

### Comparison Logic Example

```
Source Data View (Production)          Target Data View (Staging)
================================       ================================
metrics/pageviews (Page Views)    -->  metrics/pageviews (Page Views)     = UNCHANGED
metrics/visits (Visits)           -->  (not present)                      = REMOVED
metrics/bounce_rate (Bounce Rate) -->  metrics/bounce_rate (Bounce %)     = MODIFIED (name changed)
(not present)                     -->  metrics/new_metric (New Metric)    = ADDED
```

## Modified Detection In-Depth

The "modified" change type requires special attention as it indicates components that exist in both data views but have different field values. This section explains the detection logic, output formats, and how to interpret modifications.

### How Modified Detection Works

A component is classified as **modified** when:
1. The component exists in **both** source and target (matched by unique ID)
2. At least **one compared field** has a different value between source and target

The detection follows this process:

```
1. Match components by ID (e.g., "metrics/pageviews")
   ├── ID exists only in source → REMOVED
   ├── ID exists only in target → ADDED
   └── ID exists in both → Compare fields
                            ├── All fields identical → UNCHANGED
                            └── Any field differs → MODIFIED
```

### Field Comparison Algorithm

For each matched component, the tool compares field values using this logic:

```python
# Pseudocode for modification detection
for each field in compare_fields:
    if field in ignore_fields:
        skip  # User excluded this field

    source_value = source_component.get(field)
    target_value = target_component.get(field)

    # Normalize values for accurate comparison
    source_normalized = normalize(source_value)
    target_normalized = normalize(target_value)

    if source_normalized != target_normalized:
        mark as changed: field → (source_value, target_value)

if any fields changed:
    component is MODIFIED with list of changed_fields
else:
    component is UNCHANGED
```

### Value Normalization

Before comparison, ordinary component fields are normalized to ensure accurate detection:

| Original Value | Normalized Value | Purpose |
|---------------|------------------|---------|
| `None` | `""` (empty string) | Treat null and empty consistently |
| `NaN` (float/pandas) | `""` (empty string) | Treat NaN values as empty |
| `"  text  "` | `"text"` | Ignore leading/trailing whitespace |
| `{"b": 2, "a": 1}` | `{"a": 1, "b": 2}` | Sort dict keys for consistent comparison |
| `[item1, item2]` | Recursively normalized | Handle nested arrays |

This normalization ensures that:
- `description: null` equals `description: ""`
- `description: NaN` equals `description: ""` (both are treated as empty)
- `name: "Page Views "` equals `name: "Page Views"`
- Nested objects with different key ordering compare correctly

`fieldDefinition` uses a separate comparison representation. Valid JSON-encoded definitions
and equivalent native objects/lists compare equally, regardless of object-key order. Rule
list order, value types (including boolean versus number), literal whitespace, nulls, empty
values, and empty object members are preserved. Malformed JSON strings compare literally.
Pandas missing scalars are treated as null. Diff output retains the original before/after values.

**Display Format:** Empty/null/NaN values are displayed as `(empty)` in diff output for clarity.

### Handling Multiple Modified Items

When a diff contains multiple modified components, each modified component is displayed as a **separate row** in the output. This provides a clear, scannable list of all modifications.

#### Multiple Components Modified

Each modified metric or dimension gets its own line with its ID, name, and changed fields:

```
METRICS CHANGES (7)
  [~] metrics/pageviews        description: 'Total page views count' -> 'Total page views count (updated)'
  [~] metrics/visits           type: 'int' -> 'long'
  [~] metrics/bounce_rate      description: 'Bounce rate' -> 'Bounce rate percentage'
  [~] metrics/conversion_rate  name: 'Conversion Rate' -> 'CVR'
  [~] metrics/revenue          type: 'decimal' -> 'currency'
  [~] metrics/orders           description: '(empty)' -> 'Total order count'
  [~] metrics/cart_adds        description: 'Cart additions' -> 'Shopping cart additions'
```

#### Multiple Fields Changed on Same Component

When a single component has **multiple fields** that differ between source and target, all changed fields are displayed together on the same line, separated by semicolons:

```
METRICS CHANGES (2)
  [~] metrics/bounce_rate      name: 'Bounce Rate' -> 'Bounce %'; type: 'decimal' -> 'int'; description: 'Old' -> 'New'
  [~] metrics/conversion       title: 'Conv Rate' -> 'Conversion Rate'; precision: '2' -> '4'
```

This compact format allows you to see at a glance:
- Which components changed
- What specific fields changed within each component
- The before and after values for each field

### Modified Output Formats

#### Console Output (Default)

Modified items display the changed field with before/after values:

```
METRICS CHANGES (4)
  [~] metrics/pageviews                    description: 'Old description' -> 'New description'
  [~] metrics/bounce_rate                  name: 'Bounce Rate' -> 'Bounce %'; type: 'decimal' -> 'int'
  [~] metrics/conversion                   title: 'Conv Rate' -> 'Conversion Rate'
  [~] metrics/sessions                     description: '(empty)' -> 'Session count metric'
```

Key elements:
- `[~]` - Modified indicator (yellow in colored output)
- Component ID and name
- Changed fields with `'old value' -> 'new value'` format
- Multiple field changes on the same component shown semicolon-separated
- Empty/null/NaN values displayed as `(empty)`

#### Side-by-Side Output (`--side-by-side`)

For detailed inspection of modifications, each modified component gets its own side-by-side comparison box. When multiple components are modified, you see multiple boxes:

```text
[~] metrics/bounce_rate "Bounce Rate"
    ┌─────────────────────────────────────┬─────────────────────────────────────┐
    │ Production                          │ Staging                             │
    ├─────────────────────────────────────┼─────────────────────────────────────┤
    │ name: Bounce Rate                   │ name: Bounce %                      │
    │ description: The bounce rate metric │ description: Percentage of bounces  │
    │ type: decimal                       │ type: int                           │
    └─────────────────────────────────────┴─────────────────────────────────────┘

[~] metrics/conversion_rate "Conversion Rate"
    ┌─────────────────────────────────────┬─────────────────────────────────────┐
    │ Production                          │ Staging                             │
    ├─────────────────────────────────────┼─────────────────────────────────────┤
    │ description: Conversion rate for    │ description: Rate of conversions    │
    │   all visitors                      │   from qualified traffic            │
    │ type: decimal                       │ type: percentage                    │
    │ precision: 2                        │ precision: 1                        │
    └─────────────────────────────────────┴─────────────────────────────────────┘
```

This view:

- Each modified component gets a separate labeled box
- Shows only fields that differ within each component
- Presents source (left) and target (right) side by side
- Long values are automatically wrapped within the box
- Uses custom labels from `--diff-labels` if provided
- Available in console and markdown formats

#### JSON Output

In JSON format, all modified items appear in the `metric_diffs` and `dimension_diffs` arrays. Each modified component includes full `changed_fields` details:

```json
{
  "metric_diffs": [
    {
      "id": "metrics/bounce_rate",
      "name": "Bounce %",
      "change_type": "modified",
      "changed_fields": {
        "name": {"source": "Bounce Rate", "target": "Bounce %"},
        "type": {"source": "decimal", "target": "int"}
      },
      "source_data": { "...full source component..." },
      "target_data": { "...full target component..." }
    },
    {
      "id": "metrics/conversion_rate",
      "name": "CVR",
      "change_type": "modified",
      "changed_fields": {
        "name": {"source": "Conversion Rate", "target": "CVR"},
        "description": {"source": "Old description", "target": "New description"}
      },
      "source_data": { "...full source component..." },
      "target_data": { "...full target component..." }
    }
  ]
}
```

The `changed_fields` object maps each changed field to an object with `source` and `target` keys (`{"source": source_value, "target": target_value}`). When a component has multiple fields changed, all appear in the same `changed_fields` object.

#### Grouped by Field Output (`--group-by-field`)

When you have many modified components, it can be helpful to see changes grouped by **which field changed** rather than by component. Use `--group-by-field` to reorganize the output:

```text
================================================================================
DATA VIEW COMPARISON - GROUPED BY FIELD
================================================================================
Source: Production Analytics
Target: Staging Analytics
================================================================================

CHANGES BY FIELD

description (5 changes):
  - metrics/pageviews: 'Total page views count' -> 'Total page views count (updated)'
  - metrics/bounce_rate: 'Bounce rate' -> 'Bounce rate percentage'
  - metrics/orders: '(empty)' -> 'Total order count'
  - metrics/cart_adds: 'Cart additions' -> 'Shopping cart additions'
  - dimensions/campaign: 'Campaign name' -> 'Marketing campaign identifier'

type (4 changes):
  - metrics/visits: 'int' -> 'long'
  - metrics/revenue: 'decimal' -> 'currency'
  - dimensions/device_type: 'string' -> 'enum'
  - dimensions/referrer: 'string' -> 'url'

name (2 changes):
  - metrics/conversion_rate: 'Conversion Rate' -> 'CVR'
  - dimensions/page: 'Page' -> 'Page URL'
```

By default, each section shows up to 10 items with a "... and N more" message for larger lists. Use `--group-by-field-limit` to adjust:

```bash
# Show all items (no truncation)
cja_auto_sdr --diff dv_12345 dv_67890 --group-by-field --group-by-field-limit 0

# Show first 25 items per section
cja_auto_sdr --diff dv_12345 dv_67890 --group-by-field --group-by-field-limit 25
```

This view is particularly useful when:

- You want to see all `type` changes together (potential breaking changes)
- You're auditing `description` updates across many components
- You need to review `name` standardization efforts

### Filtering to Modified Only

Use `--show-only modified` to focus exclusively on modifications:

```bash
cja_auto_sdr --diff dv_12345 dv_67890 --show-only modified
```

This hides added, removed, and unchanged items—useful for reviewing what changed without the noise of new or deleted components.

### Modified with Extended Fields

With `--extended-fields`, modification detection also covers the fields listed under [Extended Fields](#extended-fields):

```bash
cja_auto_sdr --diff dv_12345 dv_67890 --extended-fields --show-only modified
```

Example output:

```
METRICS CHANGES (2)
  [~] metrics/revenue    precision: '0' -> '2'
  [~] metrics/orders     hidden: 'False' -> 'True'
```

### Nested Structure Comparison

Extended fields like `persistenceSetting` and `bucketingSetting` contain nested objects. The comparison handles these recursively:

```
Source persistenceSetting:             Target persistenceSetting:
{                                      {
  "enabled": true,                       "enabled": true,
  "allocationModel": {                   "allocationModel": {
    "func":                      →         "func":
      "allocation-firstKnown_dim",           "allocation-lastKnown_dim",
    "context": "sessions"                  "context": "sessions"
  }                                      }
}                                      }

Result: persistenceSetting field marked as MODIFIED
```

### Ignoring Specific Field Modifications

Use `--ignore-fields` to exclude certain fields from modification detection:

```bash
# Ignore description changes (only detect name, type, etc. changes)
cja_auto_sdr --diff dv_12345 dv_67890 --ignore-fields description

# Ignore multiple fields
cja_auto_sdr --diff dv_12345 dv_67890 --ignore-fields description,title
```

This is useful when:
- Description updates are frequent but not meaningful
- Title formatting differs between environments
- You want to focus on structural changes (type, schemaPath)

### Breaking Change Detection

Certain modifications are flagged as "breaking changes" in the output:

| Field | Why Breaking |
|-------|--------------|
| `type` | Data type change may break downstream reports |
| `schemaPath` | Schema mapping change affects data collection |

These are surfaced when grouping by field (`--group-by-field`) and in PR-comment output, and are included in the JSON `advisories` section:

```
⚠️ BREAKING CHANGES DETECTED
  - metrics/pageviews: type changed from 'int' to 'string'
  - dimensions/page: schemaPath changed
```

### Practical Examples

**Example 1: Name standardization between environments**

```text
$ cja_auto_sdr --diff "Production" "Staging" --show-only modified

METRICS CHANGES (3)
  [~] metrics/page_views    name: 'Page Views' -> 'Pageviews'
  [~] metrics/bounce_rate   name: 'Bounce Rate' -> 'Bounce %'
  [~] metrics/avg_time      name: 'Avg. Time on Page' -> 'Average Time on Page'
```

**Example 2: Schema migration changes**

```text
$ cja_auto_sdr --diff "Before Migration" "After Migration" --extended-fields --show-only modified

METRICS CHANGES (5)
  [~] metrics/revenue       schemaPath: 'commerce.revenue' -> 'commerce.order.priceTotal'
  [~] metrics/orders        type: 'int' -> 'decimal', precision: '0' -> '2'
```

**Example 3: Detailed side-by-side review**

```text
$ cja_auto_sdr --diff dv_12345 dv_67890 --side-by-side --show-only modified

[~] metrics/conversion_rate "Conversion Rate"
┌─────────────────────────────────────┬─────────────────────────────────────┐
│ Production                          │ Staging                             │
├─────────────────────────────────────┼─────────────────────────────────────┤
│ description: Conversion rate for    │ description: Rate of conversions    │
│   all visitors                      │   from qualified traffic            │
│ type: decimal                       │ type: percentage                    │
│ precision: 2                        │ precision: 1                        │
└─────────────────────────────────────┴─────────────────────────────────────┘
```

**Example 4: Empty/null value changes**

When descriptions or other fields change from empty/null to having a value (or vice versa), the diff clearly shows `(empty)`:

```text
$ cja_auto_sdr --diff "Production" "Staging" --show-only modified

METRICS CHANGES (2)
  [~] metrics/first_time_sessions    description: '(empty)' -> 'n/a'
  [~] metrics/return_sessions        description: '(empty)' -> 'Returning visitor sessions'

DIMENSIONS CHANGES (1)
  [~] variables/session_type         description: '(empty)' -> 'First-time vs Return'
```

This makes it clear when fields are being populated with values that were previously undefined, which is common during documentation improvements or environment synchronization.

## Quick Start

### Compare Two Live Data Views

```bash
# By ID
cja_auto_sdr --diff dv_12345 dv_67890

# By name
cja_auto_sdr --diff "Production Analytics" "Staging Analytics"

# Mix IDs and names (both supported)
cja_auto_sdr --diff dv_12345 "Staging Analytics"
cja_auto_sdr --diff "Production Analytics" dv_67890
```

### Using Profiles for Multi-Organization Comparisons

When comparing data views across different Adobe Organizations, use profiles:

```bash
# Compare using a specific organization's credentials
cja_auto_sdr --profile client-a --diff dv_12345 dv_67890

# Save snapshot from one org, compare in another (requires separate runs)
cja_auto_sdr --profile prod-org --snapshot ./snapshots/prod-baseline.json dv_12345
cja_auto_sdr --profile staging-org --diff-snapshot ./snapshots/prod-baseline.json dv_67890
```

> **Note:** Each `--diff` command uses a single set of credentials. To compare data views from different organizations, save a snapshot from one org, then compare against it using credentials from another org.

### Save and Compare Against Snapshots

```bash
# Save a baseline snapshot (by ID or name)
cja_auto_sdr dv_12345 --snapshot ./snapshots/baseline.json
cja_auto_sdr "Production Analytics" --snapshot ./snapshots/baseline.json

# Later, compare against the baseline (by ID or name)
cja_auto_sdr dv_12345 --diff-snapshot ./snapshots/baseline.json
cja_auto_sdr "Production Analytics" --diff-snapshot ./snapshots/baseline.json
```

### Compare With Previous Snapshot (Quick Comparison)

Use `--compare-with-prev` to automatically find and compare against the most recent snapshot for a data view—no need to remember snapshot paths:

```bash
# Compare against most recent snapshot (looks in ./snapshots by default)
cja_auto_sdr dv_12345 --compare-with-prev

# Compare against most recent snapshot in custom directory
cja_auto_sdr dv_12345 --compare-with-prev --snapshot-dir ./my_snapshots

# Works with other diff options
cja_auto_sdr dv_12345 --compare-with-prev --changes-only --format markdown
cja_auto_sdr "Production Analytics" --compare-with-prev --extended-fields
```

**How it works:**
1. Searches `--snapshot-dir` (default: `./snapshots`) for snapshot files
2. Filters to snapshots matching the specified data view ID
3. Selects the most recent snapshot by creation timestamp
4. Runs the comparison automatically

**Workflow:**
```bash
# First time: create initial snapshot with auto-snapshot
cja_auto_sdr --diff dv_12345 dv_12345 --auto-snapshot

# Later: quick comparison against that snapshot
cja_auto_sdr dv_12345 --compare-with-prev
```

### Compare Two Snapshots Directly

Compare two previously saved snapshot files without any API calls—useful for offline analysis, historical comparisons, or when API access is unavailable:

```bash
# Compare two snapshot files directly
cja_auto_sdr --compare-snapshots ./snapshots/before.json ./snapshots/after.json

# With output format
cja_auto_sdr --compare-snapshots ./prod.json ./staging.json --format html

# All diff options work with snapshot comparison
cja_auto_sdr --compare-snapshots ./old.json ./new.json --changes-only --side-by-side
```

### Auto-Snapshot on Diff

Automatically save timestamped snapshots during any diff comparison—no extra commands needed. This creates an audit trail without manual snapshot management.

```bash
# Auto-save snapshots during diff comparison
cja_auto_sdr --diff dv_12345 dv_67890 --auto-snapshot

# Snapshots saved to: ./snapshots/
#   - DataViewName_dv_12345_20260118_143022.json
#   - DataViewName_dv_67890_20260118_143022.json

# Custom snapshot directory
cja_auto_sdr --diff dv_12345 dv_67890 --auto-snapshot --snapshot-dir ./history

# With retention policy (keep only last 10 snapshots per data view)
cja_auto_sdr --diff dv_12345 dv_67890 --auto-snapshot --keep-last 10

# Time-based retention (delete snapshots older than 30 days)
cja_auto_sdr --diff dv_12345 dv_67890 --auto-snapshot --keep-since 30d

# Auto-prune defaults (when both retention flags are omitted)
cja_auto_sdr --diff dv_12345 dv_67890 --auto-snapshot --auto-prune

# Explicit retention values (space or --arg=value form) override defaults
cja_auto_sdr --diff dv_12345 dv_67890 --auto-snapshot --auto-prune --keep-last=0

# Works with diff-snapshot too (saves current state)
cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json --auto-snapshot
```

**Benefits:**
- **Audit Trail**: Every comparison automatically documents the "before" state
- **Rollback Reference**: Can always see what changed when
- **Zero Friction**: No extra commands; happens transparently
- **CI/CD Friendly**: Scheduled diffs build history automatically

**Retention Policy:**
- `--keep-last 0` (default): Keep all snapshots forever
- `--keep-last N`: Keep only the N most recent snapshots per data view
- `--keep-since PERIOD`: Delete snapshots older than `7d`, `2w`, `1m`, or numeric days (for example `30`). The period must be positive; zero, negative, or invalid values exit 1 before any API call
- `--auto-prune`: Applies defaults `--keep-last 20` + `--keep-since 30d` only when both retention flags are omitted
- Explicit retention in either form always takes precedence (`--keep-last N` / `--keep-last=N`, `--keep-since PERIOD` / `--keep-since=PERIOD`)
- Old snapshots are deleted automatically after new ones are saved

## Smart Name Resolution

When you specify data views by name, the tool provides intelligent features to help resolve ambiguities and typos.

### Fuzzy Name Matching

If you mistype a data view name, the tool suggests similar names using fuzzy matching:

```
No data view found with name 'Prodction Analytics'
Did you mean one of these?
  - Production Analytics (edit distance: 1)
  - Production Analytics v2 (edit distance: 4)
```

### Interactive Disambiguation

When a name matches multiple data views (which requires exactly one match for diff operations), you'll be prompted to choose:

```
Multiple data views found with name 'Analytics':
  1. dv_12345 - Analytics (Production)
  2. dv_67890 - Analytics (Staging)
  3. dv_abcde - Analytics (Test)
Enter number to select, or 'q' to quit:
```

> **Note:** Interactive prompts only appear when running in an interactive terminal (TTY). In non-interactive contexts (CI/CD, scripts), the tool will report the ambiguity and exit with an error.

### API Response Caching

To minimize API calls during name resolution, data view listings are cached for 5 minutes. This significantly improves performance when processing multiple data views by name or retrying after errors.

## Command Options

| Option | Description |
|--------|-------------|
| `--profile NAME` / `-p` | Use named profile from `~/.cja/orgs/<NAME>/` for credentials. |
| `--diff` | Compare two data views. Requires exactly 2 data view IDs/names. |
| `--snapshot FILE` | Save a data view snapshot to a JSON file. |
| `--diff-snapshot FILE` | Compare a data view against a saved snapshot. |
| `--compare-with-prev` | Compare against most recent snapshot in --snapshot-dir. |
| `--compare-snapshots A B` | Compare two snapshot files directly (no API calls needed). |
| `--changes-only` | Only show changed items (hide unchanged components). |
| `--summary` | Show summary statistics only (no detailed changes). |
| `--ignore-fields FIELDS` | Comma-separated fields to ignore during comparison. |
| `--diff-labels A B` | Custom labels for source and target sides. |
| `--show-only TYPES` | Filter by change type: added, removed, modified, unchanged (comma-separated). |
| `--metrics-only` | Only compare metrics (exclude dimensions). |
| `--dimensions-only` | Only compare dimensions (exclude metrics). |
| `--extended-fields` | Include extended fields (visibility, precision, persistence, bucketing, derived-field logic, etc.). See [Extended Fields](#extended-fields). |
| `--include-metadata-changes` | Count data view name, owner, and description changes as changes for exit codes and change detection (default: reported but not counted). |
| `--side-by-side` | Show side-by-side comparison view for modified items. |
| `--no-color` | Disable ANSI color codes in console output (global). |
| `--quiet-diff` | Suppress output, only return exit code (0=no changes, 2=changes, 3=threshold). |
| `--reverse-diff` | Swap source and target comparison direction. |
| `--warn-threshold PERCENT` | Exit with code 3 if change percentage exceeds threshold. |
| `--group-by-field` | Group changes by field name instead of by component. |
| `--group-by-field-limit N` | Max items per section in --group-by-field output (default: 10, 0=unlimited). |
| `--diff-output FILE` | Write the diff to `FILE`. Console and PR-comment output is saved as text. JSON, Markdown, HTML, and Excel reports are written to `FILE` instead of an auto-named file in `--output-dir`. CSV writes several files, so it ignores `--diff-output` and prints a warning. `--diff-output` is also ignored for `--format all`, and a warning names the folder. Console text saved to a file has no color codes. Diff modes use `--output` only for `--output -` (JSON to stdout); `--output FILE` is ignored with a warning, so use `--diff-output FILE` instead. `--diff-output -` is rejected with exit 1 before any work and creates no file; use `--format json --output -` to write the diff to stdout. `--output -` with a file-writing non-JSON format (such as Markdown or HTML) prints a warning and writes the file as usual. For JSON, Markdown, HTML, and Excel reports, a hard-linked or non-regular destination (such as a folder) exits 1 with `ERROR: Cannot write --diff-output: ...`; a symlink is followed and the existing file mode is kept. `--diff-output` is ignored with a warning when `--output -` streams the report to stdout. |
| `--format-pr-comment` | Output in GitHub/GitLab PR comment format with collapsible details. |
| `--auto-snapshot` | Automatically save snapshots during diff for audit trail. |
| `--auto-prune` | With `--auto-snapshot`, apply default retention (`--keep-last 20` and `--keep-since 30d`) only when both retention flags are omitted. |
| `--snapshot-dir DIR` | Directory for auto-saved snapshots (default: ./snapshots). |
| `--keep-last N` | Retention: keep only last N snapshots per data view (0 = keep all). |
| `--keep-since PERIOD` | Date-based retention: delete snapshots older than PERIOD (`7d`, `2w`, `1m`, `30`). The period must be positive; zero, negative, or invalid values exit 1 before any API call, as with `--prune-snapshots`. |
| `--list-snapshots` | List snapshots from `--snapshot-dir` (optionally filtered by DATA_VIEW_ID positional args). |
| `--prune-snapshots` | Apply retention policies (`--keep-last`/`--keep-since`) in `--snapshot-dir` without running diff. Add `--dry-run` to list the files and delete nothing. |

## Output Formats

All existing output formats are supported for diff reports:

```bash
# Console output (default for diff)
cja_auto_sdr --diff dv_12345 dv_67890

# HTML report
cja_auto_sdr --diff dv_12345 dv_67890 --format html --output-dir ./reports

# JSON (for CI/CD integration)
cja_auto_sdr --diff dv_12345 dv_67890 --format json

# Markdown (for documentation/PRs)
cja_auto_sdr --diff dv_12345 dv_67890 --format markdown

# Excel workbook
cja_auto_sdr --diff dv_12345 dv_67890 --format excel

# CSV files
cja_auto_sdr --diff dv_12345 dv_67890 --format csv

# All formats at once (includes console output plus all file formats)
cja_auto_sdr --diff dv_12345 dv_67890 --format all
```

## Console Output Example

```
================================================================================
DATA VIEW COMPARISON REPORT
================================================================================
Source: Production Analytics (dv_12345)
Target: Staging Analytics (dv_67890)
Generated: 2025-01-17 14:30:00
================================================================================

SUMMARY
                     Source: Production Analytics (dv_12345) Target: Staging Analytics (dv_67890)     Added    Removed   Modified   Unchanged     Changed
-----------------------------------------------------------------------------------------------------------------------------------------------------------
Metrics                                                  150                                  148        +3         -5         ~7         145     (10.0%)
Dimensions                                                75                                   78        +5         -2         ~4          68     (14.7%)
-----------------------------------------------------------------------------------------------------------------------------------------------------------

METRICS CHANGES (15)
  [+] metrics/new_conversion_rate            "New Conversion Rate"
  [-] metrics/legacy_bounce_rate             "Legacy Bounce Rate"
  [~] metrics/pageviews                      description: 'Old desc' -> 'New desc'

DIMENSIONS CHANGES (11)
  [+] dimensions/user_segment                "User Segment"
  [-] dimensions/old_campaign                "Old Campaign"
  [~] dimensions/device_type                 type: 'string' -> 'enum'

================================================================================
Total: 8 added, 7 removed, 11 modified
  Metrics: 3 added, 5 removed, 7 modified
  Dimensions: 5 added, 2 removed, 4 modified
================================================================================
```

The footer provides at-a-glance totals across all component types, with color-coded values in the terminal (green for added, red for removed, yellow for modified).

## Interpreting the Summary Table

The summary table provides a quick overview of differences between two data views. Here's how to interpret each column and the underlying logic:

### Summary Column Reference

| Column | Description |
|--------|-------------|
| **Source** | Total component count in the source (first) data view |
| **Target** | Total component count in the target (second) data view |
| **Added** | Components that exist in target but NOT in source (new items) |
| **Removed** | Components that exist in source but NOT in target (deleted items) |
| **Modified** | Components that exist in BOTH but have different field values |
| **Unchanged** | Components that are identical in both data views |
| **Changed** | Percentage of components affected by any change |

### Mathematical Relationships

The summary columns are mathematically related. Understanding these relationships helps validate diff results and interpret what happened between two data views.

#### How Components Flow Between Data Views

Think of the source data view's components as being sorted into buckets:

```
Source Components (33 total)
    │
    ├── Removed (22) ──────────────────────► Gone from target
    │
    ├── Modified (10) ─────────────────────► Still in target, but changed
    │
    └── Unchanged (1) ─────────────────────► Still in target, identical
                                                      │
                              Added (17) ─────────────┤
                              (new in target)         │
                                                      ▼
                                            Target Components (28 total)
```

#### Key Formulas

**1. Target count** — How many components end up in the target:
```
Target = Source - Removed + Added
   28  =   33   -   22    +  17   ✓
```

**2. Unchanged count** — Components that exist in both and are identical:
```
Unchanged = Source - Removed - Modified
    1     =   33   -   22    -   10      ✓
```

**3. Total changes** — Sum of all change types:
```
Total Changes = Added + Removed + Modified
     49       =  17   +   22    +   10
```

**4. Change percentage** — Changes relative to the larger of the source and target size:
```
Changed % = (Total Changes / max(Source, Target)) × 100
  148.5%  = (     49       /      max(33, 28)     ) × 100
```

> **Why can Changed % exceed 100%?** When you have both many removals AND many additions, the total changes can exceed the original component count. A 148.5% change rate means the data view underwent significant restructuring—not just edits, but wholesale replacement of components.

### Example Interpretation

```
SUMMARY
                     Source: Source Data View (dv_source) Target: Target Data View (dv_target)     Added    Removed   Modified   Unchanged     Changed
-------------------------------------------------------------------------------------------------------------------------------------------------------
Metrics                                               33                                     28       +17        -22        ~10           1    (148.5%)
Dimensions                                           120                                     98       +48        -70        ~31          21    (124.2%)
```

**Reading the Metrics row:**

| Column | Value | Meaning |
|--------|-------|---------|
| Source | 33 | The first data view has 33 metrics |
| Target | 28 | The second data view has 28 metrics |
| Added | +17 | 17 metrics are new in target (didn't exist in source) |
| Removed | -22 | 22 metrics from source are gone in target |
| Modified | ~10 | 10 metrics exist in both but have different field values |
| Unchanged | 1 | Only 1 metric is identical in both data views |
| Changed | 148.5% | 49 total changes relative to 33, the larger of 33 source and 28 target metrics |

**Validation check:**
- Target = 33 - 22 + 17 = **28** ✓
- Unchanged = 33 - 22 - 10 = **1** ✓

### Understanding High Change Percentages

A change percentage over 100% indicates significant restructuring:

- **>100%**: More changes than original components (heavy additions or both adds and removes)
- **~50-100%**: Substantial changes affecting half or more of components
- **<25%**: Minor changes, mostly stable

### Change Type Symbols

In detailed output, changes are marked with symbols:

| Symbol | Meaning | Color (console) |
|--------|---------|-----------------|
| `[+]` | Added | Green |
| `[-]` | Removed | Red |
| `[~]` | Modified | Yellow |

### Format-Specific Summary Display

The summary appears in all output formats with slight variations:

- **Console**: Colored symbols and percentages with ANSI codes (disable with `--no-color` or `NO_COLOR`; force with `FORCE_COLOR`)
- **Markdown**: Plain text table suitable for documentation and PR comments
- **HTML**: Styled table with color-coded cells
- **Excel**: Dedicated Summary sheet with formatted columns
- **CSV**: `_summary.csv` file with numeric values
- **JSON**: `summary` object with all counts and percentages

## Snapshot Format

Snapshots are saved as JSON files. The format version depends on whether inventory data is included.

### Version 1.0 (Standard)

Basic snapshot without inventory data:

```json
{
  "snapshot_version": "1.0",
  "created_at": "2025-01-17T14:30:00.000000",
  "data_view_id": "dv_12345",
  "data_view_name": "Production Analytics",
  "owner": "admin@example.com",
  "description": "Main production data view",
  "metrics": [
    { "id": "metrics/pageviews", "name": "Page Views", "type": "int", ... }
  ],
  "dimensions": [
    { "id": "dimensions/page", "name": "Page", "type": "string", ... }
  ],
  "metadata": {
    "tool_version": "x.y.z",
    "metrics_count": 150,
    "dimensions_count": 75
  }
}
```

> **Note:** `tool_version` reflects the version of the tool that created the snapshot.

### Version 2.0 (With Inventory)

When created with `--include-calculated` and/or `--include-segments`:

```json
{
  "snapshot_version": "2.0",
  "created_at": "2025-01-17T14:30:00.000000",
  "data_view_id": "dv_12345",
  "data_view_name": "Production Analytics",
  "owner": "admin@example.com",
  "description": "Main production data view",
  "metrics": [...],
  "dimensions": [...],
  "calculated_metrics_inventory": [
    {
      "metric_id": "cm_12345",
      "metric_name": "Revenue per Order",
      "description": "Average revenue per order",
      "owner": "Analytics Team",
      "approved": true,
      "complexity_score": 18.5,
      "functions_used": ["Division", "Metric Reference"],
      "formula_summary": "revenue / orders",
      ...
    }
  ],
  "segments_inventory": [
    {
      "segment_id": "s_mobile",
      "segment_name": "Mobile Visitors",
      "description": "All mobile device visitors",
      "owner": "Analytics Team",
      "approved": true,
      "complexity_score": 12.0,
      "container_type": "visitors",
      "other_segment_references": [],
      "definition_summary": "Person where device_type = 'mobile'",
      ...
    }
  ],
  "metadata": {
    "tool_version": "x.y.z",
    "metrics_count": 150,
    "dimensions_count": 75,
    "calculated_metrics_count": 25,
    "segments_count": 18
  }
}
```

Inventory arrays are only present when the corresponding `--include-*` flag was used during snapshot creation. The `metadata` section includes counts for any included inventory types.

> **Note:** Derived fields inventory (`--include-derived`) is for SDR generation only, not snapshot diff. Use `--extended-fields` to compare captured `fieldDefinition` values in the Metrics/Dimensions diff.

## CI/CD Integration

The diff command uses exit codes for CI/CD integration:

| Exit Code | Meaning |
|-----------|---------|
| 0 | Success, no differences found |
| 1 | Error occurred |
| 2 | Success, differences found |
| 3 | Threshold exceeded (`--warn-threshold` triggered) |

> **Note:** Exit code `2` is used globally for policy threshold failures. In diff mode, it means differences were found.

### Example: GitHub Actions

```yaml
- name: Check for Data View Drift
  run: |
    cja_auto_sdr --diff dv_12345 dv_67890 --changes-only --format json
    if [ $? -eq 2 ]; then
      echo "Warning: Production and Staging data views differ!"
      exit 1  # Fail the build
    fi
```

If running in GitHub Actions, CJA Auto SDR also appends a Markdown diff summary automatically when `GITHUB_STEP_SUMMARY` is present. The summary total includes metrics, dimensions, calculated metrics, and segment inventory changes.

### Example: Pre-deployment Validation

```bash
#!/bin/bash
# Validate staging matches expected baseline before deployment

cja_auto_sdr dv_67890 --diff-snapshot ./expected_baseline.json --changes-only

if [ $? -eq 2 ]; then
    echo "ERROR: Staging environment has unexpected changes!"
    echo "Review the diff report before proceeding."
    exit 1
fi

echo "Validation passed. Proceeding with deployment..."
```

### Example: Threshold-Based CI/CD

```bash
#!/bin/bash
# Fail the build if more than 5% of components changed

cja_auto_sdr --diff dv_12345 dv_67890 --warn-threshold 5 --quiet-diff
exit_code=$?

if [ $exit_code -eq 3 ]; then
    echo "ERROR: Too many changes detected (>5%)!"
    echo "Run without --quiet-diff to see details."
    exit 1
elif [ $exit_code -eq 2 ]; then
    echo "Changes detected, but within acceptable threshold."
fi
```

### Example: Generate PR Comment

```bash
# Generate markdown optimized for GitHub/GitLab PR comments
cja_auto_sdr --diff dv_12345 dv_67890 --format-pr-comment --diff-output pr-comment.md

# Post as PR comment (GitHub CLI)
gh pr comment --body-file pr-comment.md
```

## Use Cases

### 1. Environment Validation

Ensure Production and Staging environments are synchronized:

```bash
cja_auto_sdr --diff "Production" "Staging" --format html --output-dir ./validation-reports
```

### 2. Migration Verification

Before and after a migration, verify no unintended changes occurred:

```bash
# Before migration
cja_auto_sdr dv_12345 --snapshot ./pre-migration.json

# Run migration...

# After migration
cja_auto_sdr dv_12345 --diff-snapshot ./pre-migration.json --format all
```

### 3. Change Tracking

Track changes to a data view over time:

```bash
# Create weekly snapshots
cja_auto_sdr dv_12345 --snapshot ./snapshots/week-$(date +%Y%m%d).json

# Compare with previous week
cja_auto_sdr dv_12345 --diff-snapshot ./snapshots/week-20250110.json
```

### 4. Documentation

Generate diff reports for stakeholder review:

```bash
# Create HTML report for review
cja_auto_sdr --diff dv_12345 dv_67890 --format html --diff-labels "Before" "After"

# Create Markdown for PR description
cja_auto_sdr --diff dv_12345 dv_67890 --format markdown --changes-only > pr-changes.md
```

### 5. Audit Trail

Maintain an audit trail of data view changes:

```bash
# Save snapshot after each approved change
cja_auto_sdr dv_12345 --snapshot ./audit/$(date +%Y%m%d_%H%M%S).json

# Generate comparison reports between any two snapshots
cja_auto_sdr --compare-snapshots ./audit/20250101.json ./audit/20250115.json
```

### 6. Offline Historical Comparison

Compare historical snapshots without API access:

```bash
# Compare snapshots from different time periods
cja_auto_sdr --compare-snapshots ./snapshots/q1-2025.json ./snapshots/q2-2025.json

# Generate all format reports for quarterly review
cja_auto_sdr --compare-snapshots ./q1.json ./q2.json --format all --output-dir ./quarterly-review
```

## Filtering Options

### Show Only Changes

Hide unchanged components to focus on differences:

```bash
cja_auto_sdr --diff dv_12345 dv_67890 --changes-only
```

### Summary Only

Show only summary statistics without detailed changes:

```bash
cja_auto_sdr --diff dv_12345 dv_67890 --summary
```

### Ignore Specific Fields

Exclude certain fields from comparison (e.g., ignore description changes):

```bash
cja_auto_sdr --diff dv_12345 dv_67890 --ignore-fields description,title
```

### Custom Labels

Use custom labels instead of data view names:

```bash
cja_auto_sdr --diff dv_12345 dv_67890 --diff-labels "Production" "Staging"
```

### Filter by Change Type

Show only specific types of changes:

```bash
# Show only added components
cja_auto_sdr --diff dv_12345 dv_67890 --show-only added

# Show only removed components
cja_auto_sdr --diff dv_12345 dv_67890 --show-only removed

# Show only modified components
cja_auto_sdr --diff dv_12345 dv_67890 --show-only modified

# Combine multiple types
cja_auto_sdr --diff dv_12345 dv_67890 --show-only added,modified
```

### Filter by Component Type

Compare only metrics or only dimensions:

```bash
# Compare only metrics
cja_auto_sdr --diff dv_12345 dv_67890 --metrics-only

# Compare only dimensions
cja_auto_sdr --diff dv_12345 dv_67890 --dimensions-only
```

### Side-by-Side View

Display modified items in a side-by-side format for easier comparison:

```bash
# Console side-by-side view
cja_auto_sdr --diff dv_12345 dv_67890 --side-by-side

# Markdown side-by-side (creates comparison tables)
cja_auto_sdr --diff dv_12345 dv_67890 --side-by-side --format markdown
```

Example side-by-side console output:
```
┌─────────────────────────────────────┬─────────────────────────────────────┐
│ Production                          │ Staging                             │
├─────────────────────────────────────┼─────────────────────────────────────┤
│ name: Page Views                    │ name: Page Views (Updated)          │
│ description: Total page views       │ description: All page views tracked │
└─────────────────────────────────────┴─────────────────────────────────────┘
```

### Extended Field Comparison

Compare additional fields such as visibility, precision, persistence and bucketing settings:

```bash
# Include extended fields in comparison
cja_auto_sdr --diff dv_12345 dv_67890 --extended-fields

# Combine with other options
cja_auto_sdr --diff dv_12345 dv_67890 --extended-fields --side-by-side --changes-only
```

## Comparison Fields

By default, the following fields are compared for changes:
- `name` - Component display name
- `title` - Component title
- `description` - Component description
- `type` - Data type
- `schemaPath` - Schema mapping

With `--extended-fields`, additional fields are compared:
- `hidden`, `hideFromReporting` - Visibility settings
- `precision` - Decimal precision
- `bucketingSetting`, `persistenceSetting` - Bucketing and persistence settings of a dimension
- `fieldDefinition` - Captured derived-field logic
- `segmentable`, `hasData`, `approved` - Component capabilities and status

Attribution settings are not compared. [Extended Fields](#extended-fields) lists the names that have no effect and the settings that are not compared.

Use `--ignore-fields` to exclude any of these from comparison.

## Inventory Diff (Snapshot Only)

You can include inventory items (calculated metrics, segments) in snapshot-based diff comparisons. This allows you to track changes to these components over time for the **same data view**.

> **Note:** Derived fields are not a separate snapshot inventory. Use `--extended-fields` to compare their captured `fieldDefinition` values in the Metrics/Dimensions diff. Use `--include-derived` for SDR generation only.

> **Important:** Inventory diff is only supported for snapshot comparisons of the **same data view** over time. Cross-data-view comparisons (e.g., `--diff dv_12345 dv_67890`) do not support inventory options.

### Why Same Data View Only? (Design Choice)

Calculated metrics and segments use **data-view-scoped IDs**. A calculated metric `cm_12345` in Data View A is a completely different component than `cm_67890` in Data View B—even if they have the same name or identical formula.

**CJA Auto SDR intentionally does not attempt name-based or formula-based fuzzy matching for calculated metrics or segments across data views.** This is a deliberate design choice to avoid false positives:

| Matching Strategy | Problem |
|-------------------|---------|
| Name-based matching | Two metrics named "Conversion Rate" in different DVs may calculate completely different things |
| Formula-based matching | Same formula structure may reference different underlying metrics with same names but different meanings |
| ID-based matching | IDs are unique per component—cannot match across DVs |

For reliable cross-DV comparison of calculated metrics or segments, manual review is recommended. The tool focuses on **same-data-view tracking over time**, where ID-based matching is reliable and meaningful.

### Supported Scenarios

| Scenario | Inventory Diff Support |
|----------|----------------------|
| `--diff-snapshot` (same data view) | **Yes** - IDs match reliably |
| `--compare-snapshots` (same data view) | **Yes** - IDs match reliably |
| `--compare-with-prev` (same data view) | **Yes** - IDs match reliably |
| `--diff dv_A dv_B` (cross-data-view) | **No** - IDs cannot match meaningfully |

### Creating Snapshots with Inventory Data

When creating a snapshot, include inventory flags to capture that data:

```bash
# Create snapshot with calculated metrics and segments inventory
cja_auto_sdr dv_12345 --snapshot ./baseline.json \
  --include-calculated --include-segments

# Create snapshot with specific inventory type
cja_auto_sdr dv_12345 --snapshot ./baseline.json --include-calculated
```

Snapshots with inventory data use version 2.0 format and include the inventory arrays.

> **Note:** `--include-derived` is not supported with `--snapshot`. Derived fields inventory is only available in SDR generation mode. Compare captured derived-field definitions using `--extended-fields`. `--include-all-inventory` uses smart mode detection in snapshot/diff workflows and automatically enables only `--include-calculated` + `--include-segments`.

### Comparing Snapshots with Inventory

When comparing against a snapshot, request the same inventory types that were captured:

```bash
# Compare with calculated metrics inventory
cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json --include-calculated

# Compare with calculated metrics and segments inventory
cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json \
  --include-calculated --include-segments

# Compare two snapshot files directly
cja_auto_sdr --compare-snapshots ./before.json ./after.json \
  --include-calculated --include-segments

# Snapshot/diff shorthand (auto-excludes derived)
cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json --include-all-inventory
```

### Inventory Validation

Explicitly requested calculated metrics and segments must be available on both sides of a comparison. An omitted or `null` inventory fails with exit code 1 and identifies the missing inventory and source or target side. A collected empty array (`[]`) is valid evidence: comparing a populated inventory with `[]` reports genuine removals.

Requested inventory import or collection failures also fail with exit code 1. Failed collection or missing requested evidence stops comparison before automatic snapshot saves or retention pruning, preserving previous captures. Machine-readable failures emit an `error`/`error_type` envelope on stderr without a successful diff payload on stdout; API guidance, when available, stays inside the envelope's additive `hint` field. Historical snapshots remain readable and can be compared without requesting their absent inventories.

If the baseline lacks an inventory you request, the error includes guidance such as:

```text
Error: Snapshot missing required inventory data.

Requested: --include-calculated, --include-segments
Snapshot contains:
  - Calculated Metrics: No (not captured)
  - Segments: No (not captured)

To fix: Re-create the snapshot with the required --include-* flags.
```

### Inventory Diff Output

When inventory diff is enabled, the output includes additional sections. Aggregate
`total_changes` counts additions, removals, and modifications across metrics,
dimensions, calculated metrics, and segments exactly once. JSON, CSV/Excel metadata,
HTML, console summaries, grouped summaries, watch events and thresholds, and GitHub
step summaries use this same total. Inventory-disabled comparisons retain component-only
totals. Component-specific percentages and `--warn-threshold` precedence are unchanged.

**Console output:**

```text
SUMMARY
                     Source: Snapshot (2025-01-15) Target: Current     Added    Removed   Modified   Unchanged     Changed
-------------------------------------------------------------------------------------------------------------------------
Metrics                                        150               148       +3         -5         ~7         145     (10.0%)
Dimensions                                      75                78       +5         -2         ~4          68     (14.7%)
Calc Metrics                                    25                27       +3         -1         ~2          22     (24.0%)
Segments                                        18                20       +4         -2         ~1          15     (38.9%)
-------------------------------------------------------------------------------------------------------------------------

CALCULATED METRICS CHANGES (6)
  [+] cm_new123                    "New Conversion Rate"
  [-] cm_old456                    "Legacy Bounce Rate"
  [~] cm_789                       name: 'Revenue Per Visit' -> 'RPV'; formula_summary changed

SEGMENTS CHANGES (7)
  [+] s_mobile_new                 "Mobile Visitors 2025"
  [-] s_legacy                     "Old Campaign Segment"
  [~] s_paid_traffic               description: 'Paid traffic' -> 'All paid traffic sources'
```

**Excel output:** Adds "Calc Metrics Diff" and "Segments Diff" sheets.

**JSON output:** Includes `calculated_metrics_diffs` and `segments_diffs` arrays.

### Inventory Comparison Fields

Full segment and calculated metric definitions are compared for shared IDs when both snapshots contain nonempty `definition_json`. Object key order and JSON whitespace are ignored; list order, operators, predicate values, types, and unknown fields are preserved. Definition-only edits now produce exit code 2 and add `definition_json` to `changed_fields` with the original serialized values.

Logical reference ignores (`metric_references`, `dimension_references` and `segment_references`) mask only the recognized reference leaves, preserving other edits in the same definition. The recognized leaves are the ones that the inventory reads as references. CJA can store the display name of a component as a `description` next to the reference. That text is not masked, so an item whose reference and stored name both changed is still reported through `definition_json`. `--ignore-fields definition_json` skips definition parsing and comparison entirely. Inventory opt-out also skips parsing. Added and removed items are classified without parsing definitions. If either shared item lacks a definition or has an empty string, existing summary comparison continues and a limitation warning goes to stderr. Invalid nonempty JSON in a compared pair produces input failure (exit code 1); legacy valid JSON scalars and arrays remain supported.

Each inventory type compares fields appropriate to its purpose:

Diff output and `--ignore-fields` use the logical field names below. Existing snapshots store calculated metric names as `metric_name`, segment names as `segment_name`, and nested segment references as `other_segment_references`; comparison reads those keys without changing the snapshot format. A detected inventory change follows the usual diff exit code 2.

**Calculated Metrics** - Full governance and formula tracking:

| Field | Description |
|-------|-------------|
| `name` | Metric display name |
| `description` | Metric description |
| `owner` | Owner name |
| `approved` | Approval status |
| `tags` | Organizational tags |
| `complexity_score` | Formula complexity (0-100) |
| `functions_used` | Functions in formula |
| `formula_summary` | Human-readable formula |
| `metric_references` | Referenced base metrics |
| `segment_references` | Referenced segments |
| `nesting_depth` | Formula nesting level |

**Segments** - Full governance and definition tracking:

| Field | Description |
|-------|-------------|
| `name` | Segment display name |
| `description` | Segment description |
| `owner` | Owner name |
| `approved` | Approval status |
| `tags` | Organizational tags |
| `complexity_score` | Definition complexity (0-100) |
| `functions_used` | Operators/functions used |
| `definition_summary` | Human-readable definition |
| `metric_references` | Referenced metrics |
| `segment_references` | Referenced nested segments |
| `dimension_references` | Referenced dimensions |
| `nesting_depth` | Logic nesting level |

### Use Cases for Inventory Diff

1. **Track calculated metric changes over time**
   ```bash
   # Weekly snapshot with calculated metrics
   cja_auto_sdr dv_12345 --snapshot ./weekly/$(date +%Y%m%d).json --include-calculated

   # Compare against last week
   cja_auto_sdr dv_12345 --compare-with-prev --include-calculated
   ```

2. **Audit segment modifications**
   ```bash
   # Before segment cleanup
   cja_auto_sdr dv_12345 --snapshot ./pre-cleanup.json --include-segments

   # After cleanup - see what changed
   cja_auto_sdr dv_12345 --diff-snapshot ./pre-cleanup.json --include-segments --changes-only
   ```

3. **Track derived field changes via standard diff**
   ```bash
   # Quarterly snapshots for audit trail
   cja_auto_sdr dv_12345 --snapshot ./q1-2025.json

   # Compare Q1 to Q2, including captured derived-field definitions
   cja_auto_sdr --compare-snapshots ./q1-2025.json ./q2-2025.json --extended-fields
   ```
   > **Note:** Definition changes appear in the Metrics/Dimensions diff when `fieldDefinition` is captured and `--extended-fields` is selected. Use `--include-derived` only in SDR generation mode to output the derived fields inventory sheet.

## Best Practices

1. **Create baseline snapshots** before making changes to data views
2. **Use meaningful labels** with `--diff-labels` for clearer reports
3. **Integrate with CI/CD** to catch unintended changes early
4. **Store snapshots in version control** for audit trails
5. **Use `--changes-only`** for cleaner output in large data views
6. **Generate multiple formats** with `--format all` for different audiences

## Troubleshooting

### "Snapshot file not found"

Ensure the snapshot file path is correct and accessible:

```bash
ls -la ./snapshots/baseline.json
```

### "Invalid snapshot file"

The file may not be a valid snapshot. Snapshots must contain `snapshot_version` field.

### "Could not resolve data view identifier"

Check that the data view ID or name is correct:

```bash
cja_auto_sdr --list-dataviews
```

## Testing

The diff comparison feature includes comprehensive unit tests in `tests/test_diff_comparison.py`.

### Test Coverage

| Test Class | Tests | Coverage |
|------------|-------|----------|
| `TestDataViewSnapshot` | 4 | Snapshot creation, serialization, deserialization |
| `TestSnapshotManager` | 5 | Save, load, list snapshots, error handling |
| `TestDataViewComparator` | 6 | Comparison logic, change detection, custom labels, inventory diff |
| `TestDiffSummary` | 3 | Summary statistics, has_changes, total_changes, inventory counts |
| `TestDiffOutputWriters` | 8 | Console, JSON, Markdown, HTML, Excel, CSV outputs with inventory |
| `TestEdgeCases` | 4 | Empty snapshots, all added/removed, special characters |
| `TestComparisonFields` | 5 | Default fields, ID matching, metadata, ignore fields |
| `TestCLIArguments` | 6 | Argument parsing for all diff-related flags |
| `TestOutputFormatVerification` | 3 | Output format accuracy and structure |
| `TestExtendedFieldComparison` | 3 | Extended fields, nested structures, attribution |
| `TestShowOnlyFilter` | 3 | Filter by added, removed, modified |
| `TestMetricsOnlyAndDimensionsOnly` | 2 | Component type filtering |
| `TestSideBySideOutput` | 3 | Console and markdown side-by-side views |
| `TestLargeDatasetPerformance` | 3 | 500+ components, memory efficiency |
| `TestUnicodeEdgeCases` | 4 | Emojis, RTL text, special characters |
| `TestDeeplyNestedStructures` | 3 | Attribution settings, format configs |
| `TestConcurrentComparison` | 1 | Thread safety with parallel comparisons |
| `TestSnapshotVersionMigration` | 3 | Version compatibility, future versions |
| `TestNewCLIArguments` | 5 | CLI flags |
| `TestDiffSummaryPercentages` | 11 | Percentage stats, natural language summary, inventory percentages |
| `TestColoredConsoleOutput` | 2 | ANSI color codes, --no-color flag |
| `TestGroupByFieldOutput` | 5 | --group-by-field output mode, --group-by-field-limit |
| `TestPRCommentOutput` | 2 | --format-pr-comment output |
| `TestBreakingChangeDetection` | 3 | Type changes, removals detection |
| `TestNewCLIFlags` | 9 | All new CLI flags |
| `TestAmbiguousNameResolution` | 6 | Ambiguous name handling in diff mode |
| `TestLevenshteinDistance` | 4 | Edit distance algorithm accuracy |
| `TestFindSimilarNames` | 5 | Fuzzy name matching suggestions |
| `TestDataViewCache` | 4 | Cache singleton, TTL, thread safety |
| `TestSnapshotToSnapshotComparison` | 4 | Direct snapshot file comparison |
| `TestPromptForSelection` | 4 | Interactive selection prompts |
| `TestNewFeatureCLIArguments` | 2 | --compare-snapshots CLI argument |
| `TestAutoSnapshotFilenameGeneration` | 4 | Timestamped filename generation, sanitization |
| `TestRetentionPolicy` | 5 | Keep all, delete old, per-data-view filtering |
| `TestAutoSnapshotCLIArguments` | 10 | --auto-snapshot, --snapshot-dir, --keep-last |
| `TestGetMostRecentSnapshot` | 5 | Most recent snapshot lookup, filtering |

### Running Tests

```bash
# Run all diff comparison tests
python -m pytest tests/test_diff_comparison.py -v

# Run specific diff comparison class tests
python -m pytest tests/test_diff_comparison.py::TestDataViewComparator -v
python -m pytest tests/test_diff_comparison.py::TestExtendedFieldComparison -v
python -m pytest tests/test_diff_comparison.py::TestSideBySideOutput -v
python -m pytest tests/test_diff_comparison.py::TestLargeDatasetPerformance -v

# Run with coverage
python -m pytest tests/test_diff_comparison.py --cov=cja_auto_sdr --cov-report=term-missing
```

### Key Test Scenarios

1. **Component Matching** - Verifies components are matched by ID, not name
2. **Change Detection** - Tests all four change types (added, removed, modified, unchanged)
3. **Field Comparison** - Validates all 5 default fields are compared
4. **Extended Fields** - Tests 20+ extended fields including attribution, format, bucketing
5. **Ignore Fields** - Tests `--ignore-fields` functionality
6. **Metadata Tracking** - Verifies data view metadata changes are tracked
7. **Output Formats** - Validates all output formats produce correct structure with inventory
8. **CLI Parsing** - Tests all diff-related command-line arguments
9. **Side-by-Side Output** - Tests console box-drawing and markdown table output
10. **Large Datasets** - Performance tests with 500+ components
11. **Unicode Handling** - Emojis, RTL text, special characters
12. **Concurrent Access** - Thread safety for parallel comparisons
13. **Version Migration** - Snapshot compatibility across versions
14. **Snapshot-to-Snapshot** - Direct comparison of two snapshot files
15. **Fuzzy Matching** - Levenshtein distance algorithm and similar name suggestions
16. **API Caching** - Thread-safe data view cache with TTL expiration
17. **Interactive Selection** - User prompts for disambiguation in TTY mode
18. **Ambiguous Names** - Proper handling when names match multiple data views
19. **Auto-Snapshot** - Automatic snapshot saving with timestamped filenames
20. **Retention Policy** - Configurable snapshot retention per data view
21. **Inventory Diff** - Calculated metrics and segments comparison in snapshots; captured derived-field definitions use the extended Metrics/Dimensions diff
22. **Inventory Change Percentages** - Percentage calculations for inventory item changes

## See Also

- [Configuration Guide](CONFIGURATION.md) - Environment variables for CI/CD pipelines
- [CLI Reference](CLI_REFERENCE.md) - Complete command reference
- [Output Formats](OUTPUT_FORMATS.md) - Detailed format documentation
- [Segments Inventory](SEGMENTS_INVENTORY.md) - Segment documentation (supports snapshot diff)
- [Derived Fields Inventory](DERIVED_FIELDS_INVENTORY.md) - Derived field documentation (SDR only)
- [Calculated Metrics Inventory](CALCULATED_METRICS_INVENTORY.md) - Calculated metrics documentation (supports snapshot diff)
- [Troubleshooting](TROUBLESHOOTING.md) - Common issues and solutions

# Output Format Flexibility

The tool supports multiple output formats beyond Excel, providing flexible integration options for SDR generation, diff comparison, and org-wide analysis.

## Supported Formats

| Format | Description | Best For |
|--------|-------------|----------|
| **Excel** (.xlsx) | Formatted workbook with multiple sheets | Human review, reporting, documentation |
| **CSV** | Individual CSV files for each section | Data processing, spreadsheet import, automation |
| **JSON** | Hierarchical structured data | APIs, automation, integration with tools |
| **HTML** | Professional web-ready report | Web viewing, sharing, presentations |
| **Markdown** (.md) | GitHub/Confluence compatible tables | Documentation, version control, PRs |
| **Notion** | Notion page with structured blocks | Collaborative docs, Notion-based wikis |
| **Ossie** (.ossie.json) | Apache Ossie semantic model and a portability report | AI agents and tools that read vendor-neutral business definitions |
| **Console** | Terminal output with ASCII formatting | Quick review, diff comparison, org-wide analysis, discovery |
| **All** | Generate all formats simultaneously (includes console in diff/org-wide modes) | Complete documentation package |

### Format Availability by Mode

| Format | SDR Generation | Diff Comparison | Org-Wide Analysis | Discovery |
|--------|----------------|-----------------|-------------------|-----------|
| Excel | ✓ (default) | ✓ | ✓ | ✗ |
| CSV | ✓ | ✓ | ✓ | ✓ |
| JSON | ✓ | ✓ | ✓ | ✓ |
| HTML | ✓ | ✓ | ✓ | ✗ |
| Markdown | ✓ | ✓ | ✓ | ✗ |
| Notion | ✓ | ✗ | ✓ (catalog only) | ✗ |
| Ossie | ✓ | ✗ | ✗ | ✗ |
| Console/Table | ✗ | ✓ (default) | ✓ (default) | ✓ (default) |
| All | ✓ | ✓ | ✓ | ✗ |

> The Discovery column covers both discovery commands (`--list-dataviews`, `--list-connections`, `--list-datasets`) and discovery inspection commands (`--describe-dataview`, `--list-metrics`, `--list-dimensions`, `--list-segments`, `--list-calculated-metrics`). All output console (table), JSON, or CSV. They do not generate file-based formats like Excel, HTML, or Markdown.
>
> **Notion + Org-Wide Analysis:** `--org-report --format notion` writes a lightweight catalog row per data view (Name, Data View ID, Metrics/Dimensions Count, SDR Page link) and **requires a registry database** (`NOTION_DATABASE_ID` or `--notion-database-id`), since it writes only rows. Segments, Calculated Metrics, Derived Fields counts, and Data Quality are not populated. No detail pages are created. For complete rows, use `--batch <ids> --format notion`.

### Format Aliases (introduced in v3.2.0)

For convenience, format aliases provide shortcuts to common format combinations:

| Alias | Generates | Best For |
|-------|-----------|----------|
| `reports` | Excel + Markdown | Documentation and stakeholder sharing |
| `data` | CSV + JSON | Data pipelines, automation, integrations |
| `ci` | JSON + Markdown | CI/CD logs and PR comments |

```bash
# Generate Excel and Markdown reports
cja_auto_sdr dv_12345 --format reports

# Generate CSV and JSON for data pipelines
cja_auto_sdr dv_12345 --format data

# Generate JSON and Markdown for CI/CD
cja_auto_sdr --org-report --format ci
```

---

## Usage

### Command-Line Options

```bash
# Excel format (default)
cja_auto_sdr dv_12345

# CSV format
cja_auto_sdr dv_12345 --format csv

# JSON format
cja_auto_sdr dv_12345 --format json

# HTML format
cja_auto_sdr dv_12345 --format html

# Markdown format
cja_auto_sdr dv_12345 --format markdown

# All formats at once
cja_auto_sdr dv_12345 --format all

# Batch processing with CSV output
cja_auto_sdr --batch dv_12345 dv_67890 --format csv --workers 4
```

### Output Routing with `--output`

Use `--output` to specify the output file path, or write directly to stdout:

```bash
# Write an SDR to a specific file
cja_auto_sdr dv_12345 --format json --output ./reports/sdr.json

# Stream an SDR as JSON to stdout for piping
cja_auto_sdr dv_12345 --format json --output - | jq '.metrics'

# Stream versioned typed JSON (native nested values) to stdout
cja_auto_sdr dv_12345 --format json --json-typed --output - | jq '.schema_version'

# Write to stdout (JSON/CSV only) for piping
cja_auto_sdr --list-dataviews --output -
cja_auto_sdr --list-dataviews --output stdout

# Pipe to other tools
cja_auto_sdr --list-dataviews --output - | jq '.dataViews[].id'

# Stats to stdout for scripting
cja_auto_sdr dv_12345 --stats --output -

# CSV stats to file
cja_auto_sdr dv_12345 --stats --format csv --output stats.csv
```

> **`--output` and SDR generation:** For single data view SDR generation, `--output <file>` applies to the single-file formats (`json`, `html`, `markdown`, `excel`) and writes that one file. `--output -`/`stdout` streams the SDR as JSON (use `--format json`); progress and logs go to stderr so stdout stays clean for piping. Multi-file formats (`csv`, `all`, `ossie`) and the external `notion` target ignore `--output` and keep auto-naming, so use `--output-dir` for those.

> **Note:** When using `--output -` or `--output stdout`, the `--quiet` flag is automatically enabled to prevent decorative output from mixing with the data.

---

## Format Details

### 1. Excel Format (.xlsx)

**Default format** - Professional formatted workbook with color-coding and styling.

**Output:**
- Single file: `CJA_DataView_{name}_{id}_SDR.xlsx`
- Multiple sheets (in order):
  1. Metadata
  2. Coverage (see [Coverage and quality status](#coverage-and-quality-status))
  3. Data Quality (color-coded by severity)
  4. DataView Details
  5. Metrics (left out with `--dimensions-only`)
  6. Dimensions (left out with `--metrics-only`)
  7. Segments (if `--include-segments` specified)
  8. Derived Fields (if `--include-derived` specified)
  9. Calculated Metrics (if `--include-calculated` specified)

> **Sheet Ordering:** Inventory sheets (Segments, Derived Fields, Calculated Metrics) appear at the end of the workbook. When multiple are enabled, they appear in the order specified on the command line. For example, `--include-calculated --include-segments` places Calculated Metrics before Segments.
>
> **Inventory-Only Mode:** When `--inventory-only` is used, only sheets 7-9 are generated (requires at least one `--include-*` flag).

**Features:**
- Conditional formatting for data quality issues
- Auto-filtering on all sheets
- Frozen header rows
- Auto-adjusted column widths
- Alternating row colors
- Severity-based color coding (CRITICAL, HIGH, MEDIUM, LOW)
- Cell text is written exactly as it comes from the API: a value that starts with `=` stays text (never a formula), and URL-like text such as `https://...` or `mailto:...` stays plain text (never a clickable link)

**Best for:**
- Manual review and analysis
- Stakeholder presentations
- Documentation archives
- Complex data exploration

---

### 2. CSV Format

**Output:**
- Directory: `{base_name}_csv/`
- Individual CSV files:
  - `metadata.csv`
  - `coverage.csv`
  - `data_quality.csv`
  - `dataview_details.csv`
  - `metrics.csv`
  - `dimensions.csv`

**Features:**
- UTF-8 encoding
- Standard CSV format
- No index columns
- Header row included
- Compatible with all spreadsheet tools
- Staged publication: every section is written to a hidden `.csv-*` directory inside the bundle first, so a failed render leaves the previous bundle unchanged
- Completion manifest: `_manifest.json` is written last

**Manifest contract (`_manifest.json`):**

```json
{
  "manifest_version": "1.0",
  "complete": true,
  "generated_at": "2026-01-01T12:00:00+00:00",
  "files": [
    {"name": "metrics.csv", "sheet": "Metrics", "sha256": "...", "rows": 12, "bytes": 640}
  ]
}
```

- `generated_at` is a UTC ISO-8601 timestamp. `rows` counts data rows and does not include the header. `files` is in section order.
- Consumers should trust `_manifest.json`, not directory contents. Only files listed in the manifest belong to the run.
- If a run fails while publishing, no `_manifest.json` is left in the bundle.
- Files that are not in the new manifest, such as an older `segments.csv` or your own notes, are never deleted.
- Concurrent writes to one bundle are unsupported.
- Replacing several files is not atomic. A reader can see a mix of old and new files while publishing is in progress, which is why the manifest is removed first and written last.

**Best for:**
- Automated data processing
- ETL pipelines
- Database imports
- Custom analysis scripts
- Version control (text-based format)

**Example Use Case:**
```bash
# Export to CSV and process with pandas
cja_auto_sdr dv_12345 --format csv

# Then in Python:
import pandas as pd
metrics = pd.read_csv('CJA_DataView_myview_dv_12345_SDR_csv/metrics.csv')
# Perform custom analysis...
```

---

### 3. JSON Format

**Output:**
- Single file: `{base_name}.json`
- Hierarchical structure with metadata

**JSON Structure:**
```json
{
  "metadata": {
    "Generated At": "2024-01-01 12:00:00",
    "Data View ID": "dv_12345",
    "Data View Name": "My Data View",
    "Tool Version": "3.2.7",
    "Metrics Count": "150",
    "Dimensions Count": "75"
  },
  "data_view": {
    "Name": "My Data View",
    "ID": "dv_12345",
    "Owner": "user@example.com"
  },
  "metrics": [
    {
      "id": "metric1",
      "name": "Page Views",
      "type": "calculated",
      "description": "Total page views"
    }
  ],
  "dimensions": [
    {
      "id": "dim1",
      "name": "Page Name",
      "type": "string",
      "description": "Name of the page"
    }
  ],
  "data_quality": [
    {
      "Severity": "HIGH",
      "Category": "Duplicates",
      "Type": "Metrics",
      "Item Name": "Page Views",
      "Issue": "Duplicate name found",
      "Details": "..."
    }
  ]
}
```

**Features:**
- UTF-8 encoding with non-ASCII support
- Properly indented (2 spaces)
- Null values preserved
- Arrays for collections
- Objects for single records

**Best for:**
- API integrations
- Automation workflows
- JavaScript/Python processing
- Configuration management
- RESTful services
- DevOps pipelines

**Example Use Cases:**
```bash
# 1. API Integration
curl -X POST https://api.example.com/dataviews \
  -H "Content-Type: application/json" \
  -d @CJA_DataView_myview_dv_12345_SDR.json

# 2. Python Processing
import json
with open('CJA_DataView_myview_dv_12345_SDR.json') as f:
    data = json.load(f)
    metrics = data['metrics']
    for metric in metrics:
        print(f"{metric['name']}: {metric['description']}")

# 3. JavaScript/Node.js
const fs = require('fs');
const data = JSON.parse(fs.readFileSync('CJA_DataView_myview_dv_12345_SDR.json'));
console.log(`Metrics: ${data.metrics.length}`);
```

#### Typed JSON (`--json-typed`)

The default JSON keeps the shape shown above. In that shape, nested metric and dimension settings (for example a `fieldDefinition` array) arrive as indented JSON text, and the `data_view` section is a first-row view of the data view settings. That default does not change.

The legacy JSON `data_view` section joins multi-value fields (such as a segment list) with `", "` into one string. `--json-typed` keeps them as native lists.

Add `--json-typed` to get a versioned contract that keeps those values native instead. It works only for SDR generation with `--format json` (or `--agent-mode`, which defaults to JSON on stdout). With any other format, including `all` and the aliases, the run exits 1 with `ERROR: --json-typed requires --format json` before any API call. File output and `--output -` stdout use the same payload builder, so both carry the same content.

```bash
cja_auto_sdr dv_12345 --format json --json-typed
cja_auto_sdr dv_12345 --format json --json-typed --output - | jq '.metrics[0].fieldDefinition'
cja_auto_sdr dv_12345 --agent-mode --json-typed
```

**Typed sections** (same top-level keys as the default JSON, with `schema_version` first):

| Key | Content |
|-----|---------|
| `schema_version` | Always `"cja-auto-sdr.sdr-typed/1"`. A breaking change to the typed contract gets a new version. |
| `metadata` | Same object as the default JSON. |
| `data_view` | The whole data view configuration as returned by the API, with nested objects and full lists (not a first-row expansion). |
| `metrics` | One object per metric, read before display formatting. Nested objects, lists, booleans, and numbers stay native. |
| `dimensions` | One object per dimension, read the same way as `metrics`. |
| `data_quality` | Same records as the default JSON. |
| `derived_fields`, `calculated_metrics`, `segments` | Same content as the default JSON (inventory `to_json()` output, or sheet records when no inventory object exists). |

A section is empty (`{}` or `[]`) whenever the default JSON would leave it empty, for example `metrics` and `dimensions` with `--inventory-only`.

**Missing-scalar rule:** `None`, `pd.NA`, `pd.NaT`, NaN, and infinite numbers become `null`. numpy numbers and booleans become plain JSON numbers and booleans, and timestamps become ISO 8601 strings. Strings are never parsed, so a description that happens to look like JSON (`"{\"a\": 1}"`) stays a string. Empty lists and objects stay empty lists and objects. Files and stdout are written as strict JSON (`allow_nan=False`), so the output never contains `NaN` or `Infinity`.

**Known limit:** the metrics and dimensions come from tabular API frames. If a numeric field is missing on some components, pandas stores the whole column as floating point, so an integer such as `1` can appear as `1.0` for the components that do have it.

---

### Coverage and quality status

Every SDR report says what it collected, so an empty section is never confused with a section that was left out or failed. The Excel `Coverage` sheet, the CSV `coverage.csv` file, and the Coverage section in Markdown and HTML have one row per component family and a last row for the data quality audit:

| Column | Content |
|--------|---------|
| `Family` | Metrics, Dimensions, Derived Fields, Calculated Metrics, Segments, or Data Quality |
| `State` | `collected`, `collected_empty`, `excluded`, `not_requested`, or `failed` for a family. `ran`, `skipped`, `failed`, or `not_run` for Data Quality |
| `Count` | Number of components when the family was collected. Empty otherwise |
| `Detail` | Plain-language explanation, for example `Excluded from this run (by --metrics-only)` or `Fetch failed: unavailable — not an empty result (...)` |

- `excluded` means `--metrics-only`, `--dimensions-only`, or `--inventory-only` left the family out. The excluded family is left out of the component output in every format.
- `not_requested` means the matching `--include-*` flag was not given.
- `failed` means the fetch failed. It is not an empty result.
- An empty component section prints its coverage state instead of a generic "no data" message. HTML keeps empty sections instead of dropping them.
- With `--skip-validation`, the Data Quality section says the audit was skipped and why.
- With `--inventory-only`, the standard sections (including Coverage) are left out of Excel, CSV, Markdown, and HTML as before. JSON still carries `coverage`.
- `--push-to-notion` publishes the Coverage section from the `coverage` object of the JSON file, if the file has one.
- With `--fail-on-quality`, the Metadata section gains `Quality Gate Verdict` (`PASS`, `FAIL`, or `NOT_EVALUATED`) and `Quality Gate Threshold` rows.

JSON output (default and `--json-typed`) gains two additive top-level keys after the existing ones. The schema version stays `cja-auto-sdr.sdr-typed/1`:

- `collected_components`: the families this run requested, for example `["metrics"]` with `--metrics-only`. A family whose fetch failed is still listed. Excluded families keep their key as an empty list for backward compatibility, so use `collected_components` to tell "excluded" from "empty".
- `coverage`: `{"families": [{"family", "state", "count", "detail"}, ...], "quality": {"state", "detail", "issue_count", "severity_counts", "gate"}}`. `gate` is `null` unless `--fail-on-quality` was given.

---

### 4. HTML Format

**Output:**
- Single file: `{base_name}.html`
- Self-contained with embedded CSS

**Features:**
- Professional modern styling
- Responsive design
- Color-coded data quality issues
- Sortable tables
- Hover effects
- Print-optimized CSS
- Metadata section with key-value pairs
- Section icons for visual clarity
- Sticky table headers

**Styling:**
- Modern color scheme
- Severity-based row highlighting:
  - CRITICAL: Red background
  - HIGH: Orange background
  - MEDIUM: Yellow background
  - LOW: Gray background
  - INFO: Blue background
- Alternating row colors for readability
- Hover highlighting
- Professional typography

**Best for:**
- Web sharing
- Email distribution
- Quick viewing in browsers
- Presentations
- Non-technical stakeholders
- Documentation portals

**Example:**
```bash
# Generate HTML and open in browser
cja_auto_sdr dv_12345 --format html
open CJA_DataView_myview_dv_12345_SDR.html  # macOS
# or
xdg-open CJA_DataView_myview_dv_12345_SDR.html  # Linux
# or
start CJA_DataView_myview_dv_12345_SDR.html  # Windows
```

---

### 5. Markdown Format (.md)

**Output:**
- Single file: `{base_name}.md`
- GitHub-flavored markdown with tables

**Features:**
- Table of contents with navigation links
- Component tables with all fields
- Data quality section with severity indicators
- Collapsible sections for large data
- Metadata header with generation info
- Compatible with GitHub, GitLab, Confluence

**Structure:**
```markdown
# SDR: Data View Name

## Table of Contents
- [Metadata](#metadata)
- [Data Quality](#data-quality)
- [Metrics](#metrics)
- [Dimensions](#dimensions)

## Metadata
| Field | Value |
|-------|-------|
| Data View Name | Production Analytics |
| ID | dv_12345 |
...

## Data Quality
| Severity | Category | Type | Issue |
|----------|----------|------|-------|
| HIGH | Duplicates | Metrics | ... |
...

## Metrics (150 total)
| ID | Name | Description | Type |
|----|------|-------------|------|
...

## Dimensions (75 total)
| ID | Name | Description | Schema Path |
|----|------|-------------|-------------|
...
```

**Best for:**
- Documentation repositories
- GitHub/GitLab wikis
- Confluence pages
- Version control tracking
- Pull request attachments
- Technical documentation

**Example:**
```bash
# Generate markdown report
cja_auto_sdr dv_12345 --format markdown

# View in terminal
cat CJA_DataView_myview_dv_12345_SDR.md

# Convert to PDF with pandoc (if installed)
pandoc CJA_DataView_myview_dv_12345_SDR.md -o report.pdf
```

---

### 6. Notion Format

Publishes the SDR directly to a Notion page and (optionally) upserts a row in a "CJA SDR Registry" database. Detail-page publishing requires `NOTION_TOKEN` and `NOTION_PARENT_PAGE_ID`; the org-report catalog flow writes to an existing database and requires a token and database ID, but no parent page. Install the `notion` optional extra (`uv pip install 'cja-auto-sdr[notion]'`).

Each per-data-view publish creates or updates one page under the configured parent. Page IDs are tracked in `.notion_pages.json` in the output directory so re-runs update in place rather than accumulating duplicates. Org-report catalog mode writes registry rows only and does not create detail pages.

**Usage:**
```bash
# Publish SDR directly to Notion
cja_auto_sdr dv_12345 --format notion

# Force a new page even if one already exists
cja_auto_sdr dv_12345 --format notion --notion-force-new

# Push an existing JSON artifact to Notion (no CJA API call)
cja_auto_sdr --push-to-notion ./reports/dv_12345_sdr.json

# Publish and upsert a registry row (requires NOTION_DATABASE_ID)
export NOTION_DATABASE_ID=<database-id>
cja_auto_sdr dv_12345 --format notion

# Create a new registry database during a publish run and capture its ID
cja_auto_sdr dv_12345 --format notion --notion-create-database
```

**Block layout:**
- Metadata callout (data view name, ID, timestamp, version)
- Coverage table (see [Coverage and quality status](#coverage-and-quality-status); not with `--inventory-only`)
- Data Quality callouts (one per issue, severity-coded; omitted if none). The affected items come last, and a text over the Notion limit of 2,000 characters ends with `…`
- Heading + inline table for Metrics, Dimensions, Segments, Calculated Metrics, Derived Fields
- Empty sections are omitted automatically
- Footer paragraph with tool version

**Behaviour and caveats:**
- **Auto-regenerated pages overwrite manual edits.** When the registry contains a page ID for the data view, the writer clears every child block before re-appending the freshly generated SDR. Any annotations, comments-as-blocks, or layout changes a user added inside Notion will be lost on the next run. Use `--notion-force-new` to break the registry link and produce a new page (the old one is recorded as an orphan in `.notion_pages.json`) when you need to preserve manual edits.
- **Orphan tracking and pruning (v3.9.0).** Each time `--notion-force-new` forces a replacement page, the superseded page ID is stored as an orphan in `.notion_pages.json`. Run `--notion-prune-orphans` to archive those pages (sent to Notion trash — recoverable, not permanently deleted) and clear them from the registry. Use `--notion-prune-orphans --dry-run` to preview which pages would be archived without making any changes. **Limitation:** only pages orphaned by `--notion-force-new` from v3.9.0 onward are tracked; pages left behind by earlier runs are not catalogued and are unaffected by pruning.
- **`--push-to-notion` is mutually exclusive with all other generation flags.** Combining it with `--org-report`, `--diff`, `--snapshot`, `--batch`, `--watch`, `--inventory-summary`, `--dry-run`, or positional data view IDs exits with an actionable error (rather than silently dropping `--push-to-notion`).
- **Large sections split into sibling tables.** Notion caps a block's children array at 100. Sections with more than 99 data rows are split into multiple sibling tables under the same heading, preserving row order.
- **API failures surface as friendly messages.** Missing/invalid `NOTION_TOKEN`, deleted parent pages, and rate-limit errors print a one-line summary and exit 1; 429 responses are retried with exponential backoff (or `Retry-After` if Notion provides it) before giving up.
- **`--workers > 1` and `--watch` are rejected** with exit 1 when `--format notion` is active. Use `--batch <ids> --format notion` for multiple data views.

#### Notion Registry Database (v3.8.0)

When `NOTION_DATABASE_ID` is set (or `--notion-database-id` is passed), every `--format notion` run upserts a row in the "CJA SDR Registry" database, keyed by Data View ID. If the env var and flag are both unset, no row is written (v3.7.0 behavior preserved).

**Registry properties (14 total):**

| Property | Type | Description |
|----------|------|-------------|
| Name | Title | Data view display name |
| Data View ID | Text | CJA data view ID (e.g. `dv_abc123`) — primary key for upsert |
| SDR Page | URL | `notion://pages/<page_id>` string pointing to the detail page (NOT a Notion relation) |
| Last Updated | Date | Timestamp of the most recent upsert |
| Tool Version | Text | `cja-auto-sdr` version that wrote the row |
| Captured At | Date | When the data was captured from the CJA API |
| Currency | Text | Always empty. The tool does not read the currency setting of a data view |
| Timezone | Text | Always empty. The tool does not read the timezone setting of a data view |
| Metrics Count | Number | Total metrics in the data view |
| Dimensions Count | Number | Total dimensions in the data view |
| Segments Count | Number | Total segments scoped to the data view |
| Calculated Metrics Count | Number | Total calculated metrics for the data view |
| Derived Fields Count | Number | Total derived fields in the data view |
| Data Quality | Select | Worst data-quality severity as a status (`healthy`, `degraded`, `partial`, `unknown`) |

> **Counts and Data Quality state only what the run measured.** Segments, Calculated Metrics and Derived Fields are counted only with `--include-segments`, `--include-calculated` and `--include-derived`. When a run did not request a component type, left it out (e.g., with `--metrics-only`), or could not fetch it, a new row has an empty count and an existing row keeps its older count. A count of 0 means that the run looked and found none. Data Quality is `unknown` when no quality audit ran, e.g., with `--skip-validation`, also on an existing row. `--push-to-notion` follows the same rules when the JSON file has a `coverage` object. For a file without it, the tool counts the sections in the file, so a section that is not there counts as 0.
>
> **`SDR Page` is a URL string, not a Notion relation.** The property holds `notion://pages/<id>` as plain text. This avoids permission constraints that would prevent cross-database relations in most Notion workspace configurations.
>
> **Registry file v1 → v2 migration:** `.notion_pages.json` previously stored a plain page ID string per data view. From v3.8.0 it stores `{"page_id": "...", "database_row_id": "..."}`. Legacy v1 entries are read transparently and rewritten to v2 format on the next sync — no manual migration is needed.
>
> **Changing the database:** the entry also stores the `data_source_id` of the database that holds the row. When you publish to another database, the tool looks for the data view's row there by Data View ID and creates it if there is none. The row in the old database does not change. An entry from an older release has no `data_source_id`, so the first publish looks the row up once.

**Bootstrap workflow:**

```bash
# 1. Create the registry database on your first publish (needs a data view + --format notion)
cja_auto_sdr dv_12345 --format notion --notion-create-database
# Prints the new database ID  ← capture it

# 2. Add the database ID to your environment
export NOTION_DATABASE_ID=<id>  # or add to .env

# 3. Publish data views — detail page + complete registry row
cja_auto_sdr dv_12345 --format notion
cja_auto_sdr --batch dv_12345 dv_67890 dv_abcde --format notion
```

**Inspecting and repairing the schema (v3.10.0):**

The canonical registry schema can be printed at any time without credentials:

```bash
cja_auto_sdr --notion-print-database-schema
```

When the schema grows across tool versions, use `--notion-repair-database` instead of recreating the database. It is add-only: it adds any missing properties and reports type conflicts, but never changes or removes existing properties or data rows. Requires only `NOTION_TOKEN` and a database id:

```bash
# Preview what would be added (no changes made)
cja_auto_sdr --notion-repair-database --dry-run --notion-database-id <id>

# Apply the repair
cja_auto_sdr --notion-repair-database --notion-database-id <id>
```

**Org-report catalog (lightweight):**

`--org-report --format notion` writes one registry row per data view from the org report summary. Because it writes only rows (no detail pages), it **requires a registry database** — set `NOTION_DATABASE_ID` or pass `--notion-database-id <id>` (running it without one exits with an error). It fills Name, Data View ID, Metrics Count, Dimensions Count, owner/dates, and an SDR Page link where a detail page already exists. The following columns are **not** populated because the org report does not fetch that data:

- Segments Count
- Calculated Metrics Count
- Derived Fields Count
- Data Quality (shows `unknown`)

Detail pages are not created. For complete rows with all counts and linked detail pages, use `--batch <ids> --format notion` instead. Full org-report detail-page generation is planned for a future release.

---

### 7. All Formats

Generate all output formats in a single run for complete documentation packages.

**Output (SDR mode):**
- `CJA_DataView_{name}_{id}_SDR.xlsx` (Excel)
- `CJA_DataView_{name}_{id}_SDR_csv/` (CSV directory)
- `CJA_DataView_{name}_{id}_SDR.json` (JSON)
- `CJA_DataView_{name}_{id}_SDR.html` (HTML)
- `CJA_DataView_{name}_{id}_SDR.md` (Markdown)

**Output (diff/org-wide modes):**
- All file formats above, plus console output displayed in terminal

**Example:**
```bash
# Generate complete documentation package (SDR)
cja_auto_sdr dv_12345 --format all --output-dir ./documentation

# Generate all formats including console output (diff mode)
cja_auto_sdr --diff dv_12345 dv_67890 --format all --output-dir ./reports
```

**Best for:**
- Archival purposes
- Multi-audience distribution
- Compliance requirements
- Complete documentation packages

---

## Integration Examples

### 1. Automated Daily Reports

```bash
#!/bin/bash
# daily_report.sh - Generate daily SDR in HTML for web viewing

DATE=$(date +%Y%m%d)
OUTPUT_DIR="./reports/$DATE"

cja_auto_sdr \
  --batch dv_12345 dv_67890 \
  --format html \
  --output-dir "$OUTPUT_DIR" \
  --workers 4

# Upload to web server
rsync -avz "$OUTPUT_DIR/" user@webserver:/var/www/reports/
```

### 2. JSON API Integration

```python
# api_integration.py - Upload SDR data to monitoring API

import json
import requests
import subprocess

# Generate JSON output
subprocess.run([
    'cja_auto_sdr',
    'dv_12345',
    '--format', 'json'
])

# Load and send to API
with open('CJA_DataView_myview_dv_12345_SDR.json') as f:
    data = json.load(f)

response = requests.post(
    'https://monitoring.example.com/api/dataviews',
    json=data,
    headers={'Authorization': 'Bearer token123'}
)

print(f"Upload status: {response.status_code}")
```

### 3. CSV Data Pipeline

```python
# data_pipeline.py - Process CSV exports for analysis

import pandas as pd
import subprocess

# Generate CSV outputs
subprocess.run([
    'cja_auto_sdr',
    'dv_12345',
    '--format', 'csv'
])

# Load and process
csv_dir = 'CJA_DataView_myview_dv_12345_SDR_csv'
metrics = pd.read_csv(f'{csv_dir}/metrics.csv')
dimensions = pd.read_csv(f'{csv_dir}/dimensions.csv')
quality = pd.read_csv(f'{csv_dir}/data_quality.csv')

# Perform analysis
critical_issues = quality[quality['Severity'] == 'CRITICAL']
print(f"Critical issues found: {len(critical_issues)}")

# Export to database
metrics.to_sql('cja_metrics', con=db_connection, if_exists='replace')
dimensions.to_sql('cja_dimensions', con=db_connection, if_exists='replace')
```

### 4. Multi-Format Batch Processing

```bash
#!/bin/bash
# comprehensive_audit.sh - Generate comprehensive audit package

DATA_VIEWS=(
  "dv_12345"
  "dv_67890"
  "dv_abcde"
)

for dv in "${DATA_VIEWS[@]}"; do
  echo "Processing $dv..."

  # Generate all formats
  cja_auto_sdr "$dv" \
    --format all \
    --output-dir "./audit/$(date +%Y-%m-%d)/$dv"
done

echo "Audit package complete!"
```

---

## File Size Comparison

Typical output sizes for a data view with 150 metrics and 75 dimensions:

| Format | File Size | Compression | Notes |
|--------|-----------|-------------|-------|
| Excel (.xlsx) | ~250 KB | Native compression | Includes formatting |
| CSV (all files) | ~180 KB | None | Text-based, compresses well |
| JSON | ~200 KB | None | Human-readable structure |
| HTML | ~300 KB | None | Includes embedded CSS |

**Tip:** CSV and JSON formats compress very well with gzip (60-80% reduction).

---

## Performance

### Generation Time (Single Data View)

| Format | Time | Relative |
|--------|------|----------|
| Excel | 1.2s | 1.0x |
| CSV | 0.3s | 0.25x |
| JSON | 0.2s | 0.17x |
| HTML | 0.4s | 0.33x |
| Markdown | 0.3s | 0.25x |
| All | 2.4s | 2.0x |

### Batch Processing (10 Data Views, 4 workers)

| Format | Total Time | Per View |
|--------|------------|----------|
| Excel | 35s | 3.5s |
| CSV | 25s | 2.5s |
| JSON | 22s | 2.2s |
| HTML | 28s | 2.8s |
| Markdown | 26s | 2.6s |
| All | 50s | 5.0s |

---

### 8. Apache Ossie Format

`--format ossie` writes the data view as an [Apache Ossie](https://github.com/apache/ossie) semantic model, plus a portability report. Apache Ossie (incubating, formerly Open Semantic Interchange) is a vendor-neutral specification for semantic models. The specification is still changing, so the tool follows one pinned commit of it, at version `0.3.0.dev0`.

This first version is description only. A CJA component has no SQL table here, so the model holds Adobe IDs and Adobe definitions, not SQL that can be run. Its value is one vendor-neutral set of business definitions for AI agents and other tools.

```bash
# Dimensions and metrics only
cja_auto_sdr dv_12345 --format ossie

# With calculated metrics, segments and derived field definitions
cja_auto_sdr dv_12345 --format ossie --include-all-inventory
```

The format writes two files next to the other outputs, with the same base name:

| File | Content |
|------|---------|
| `<base>.ossie.json` | The semantic model |
| `<base>.ossie.portability.json` | The portability report |

The model file is JSON, which is an accepted Ossie form. A YAML parser reads the JSON file as it is. YAML output may be added in a later version.

**Rules of the format:**

- `ossie` is not part of `all`, `reports`, `data` or `ci`. Ask for it by name.
- It works for SDR generation only, also with `--batch`. Diff, org-report and the other modes exit 1.
- `--output` does not apply, because the format writes two files. The tool prints a warning and writes under `--output-dir`.
- Calculated metrics, segments and derived field definitions are in the model only when their `--include-*` flag is set, as in every other format.
- `--metrics-only` and `--dimensions-only` leave the other kind out of both files.

**What the model holds:**

| Adobe | Ossie |
|-------|-------|
| Data view | The model and its one dataset. `name` is an identifier form of the data view ID, and `source` is the placeholder `adobe-cja://<dataViewId>` |
| Dimension | A dataset field, with the friendly name in `label` |
| Metric | A dataset metric |
| Calculated metric | A model metric. The expression is the Adobe definition as canonical JSON (sorted keys, no spaces), and the formula summary is in `ai_context.instructions` |
| Segment | An entry under `segments` in the model-level `nonportable_extensions` data, because Ossie has no construct for a segment yet |
| Derived field | Its dimension or metric, with the definition under `derived_field` in the extension data |

- **Names.** A component name is an identifier form of the Adobe ID: `variables/evar1` becomes `evar1`. The name is in lower case, has only letters, digits and `_`, and has at most 128 characters. A name that would start with a digit gets the prefix `c_`. When two IDs give the same name, the first in ID order keeps it and the others get `_2`, `_3` and so on. The original Adobe ID is always in the extension data, under `id`.
- **Expressions.** No expression has `sql`. Every expression is `nonportable_dialects` with the dialect `ADOBE_CJA`, and it holds the Adobe component ID or, for a calculated metric, the Adobe definition.
- **Synonyms.** `ai_context.synonyms` holds the friendly name, the title if it differs, and the Adobe ID. Nothing is invented.
- **Adobe-only properties.** Every other property that Adobe returns for a component is under `nonportable_extensions`, with the vendor name `ADOBE_CJA`.
- **What the run left out.** When the run did not fetch an inventory, or left metrics or dimensions out, the model-level extension data lists it under `not_included` with a reason (`not_requested`, `unavailable` or `excluded`).

**The portability report** is the `ossie_portability` input of the `ossie-portability` pack of sdr-grader (`--extra-input ossie_portability=<file>`). It has these keys and no others:

| Key | Value |
|-----|-------|
| `protocol_version` | `1` |
| `converter_name` | `cja-auto-sdr` |
| `converter_version` | The version of this tool |
| `ossie_spec_version` | `0.3.0.dev0` |
| `platform` | `cja` |
| `instance_id` | The data view ID |
| `components` | One row for every component, with `component_id`, `kind`, `outcome` and `reason` |

- `kind` is `dimension`, `metric`, `calculated_metric`, `segment` or `derived_field`. When the run has `--include-derived`, a derived field is reported with the kind `derived_field` and not as a dimension or a metric. Without that flag it is reported as its dimension or metric.
- `outcome` uses the Apache Ossie portability vocabulary. In this version, every component in the model is `SURVIVED_VENDOR_ONLY`, because it keeps only its Adobe form. A component that is left out is `DROPPED_DIAGNOSED`. The tool never drops a component without a row.
- The rows are ordered by kind, in the order above, and then by `component_id`. Each ID appears once for a kind.
- `component_id` is the Adobe ID exactly as the SDR JSON output holds it.

sdr-grader assesses the pack only when the report covers every component of the snapshot and names no other component. The two files come from two runs, because `ossie` is not part of any alias. So write the SDR JSON snapshot and the Ossie files with the same data view and the same `--include-*`, `--metrics-only` and `--dimensions-only` flags, one run after the other:

```bash
cja_auto_sdr dv_12345 --format json --include-all-inventory
cja_auto_sdr dv_12345 --format ossie --include-all-inventory
```

When the two files do not match, sdr-grader excludes the rules and reports them as not assessed. The run does not fail, and the grade is not a pass:

| Difference | Reason that sdr-grader gives |
|------------|------------------------------|
| Another data view | The evidence is for another platform, report suite or data view |
| The report names a component that the SDR JSON does not hold. A difference in `--include-derived` alone causes this, because it changes the kind of a derived field | The evidence names components this snapshot does not hold |
| The SDR JSON holds a component that the report does not have, e.g., one that was added between the two runs | The evidence does not cover every component in this snapshot |

With `--include-derived` and `--metrics-only` or `--dimensions-only`, the derived fields of the other kind are in the derived inventory and not in the model. They are reported as `DROPPED_DIAGNOSED` with `component_row_unavailable`. sdr-grader's rule PORT-004 can then fire because of the flags, and not because of the conversion.

| `reason` | Meaning |
|----------|---------|
| `adobe_expression_only` | The component is in the model with its Adobe ID or Adobe definition as the expression |
| `no_ossie_construct` | A segment. It is in the model-level extension data |
| `definition_unavailable` | A calculated metric with no definition. Its Adobe ID is the expression |
| `repeated_id` | Two or more different rows have this ID, so the component is left out |
| `id_used_by_dimension` | A metric has the ID of a dimension, so the metric is left out |
| `component_row_unavailable` | A derived field has no dimension or metric row in this run, so it is left out |

A row with no ID at all cannot be named in the report. The tool counts such rows under `rows_without_id` in the model-level extension data and logs a warning.

**Same input, same bytes.** Both files have sorted keys, 2-space indents and UTF-8 text, they end with one newline, and they hold no timestamp. NaN and Infinity are never written.

---

## Use Case Recommendations

### Excel - When to Use

- Manual analysis and review
- Stakeholder presentations
- Complex formatting requirements
- Color-coded visualization needs
- Multi-sheet organization

### CSV - When to Use

- Automated data processing
- ETL pipelines
- Database imports
- Version control tracking
- Programming language integration

### JSON - When to Use

- API integrations
- Automation workflows
- Configuration management
- JavaScript/Python processing
- Microservices communication

### HTML - When to Use

- Web-based viewing
- Email distribution
- Non-technical audiences
- Quick browser access
- Documentation portals

### Markdown - When to Use

- Documentation repositories (GitHub, GitLab)
- Confluence/wiki pages
- Version control tracking
- Pull request attachments
- Technical documentation
- Text-based archival

### Ossie - When to Use

- Giving AI agents the business definitions of a data view
- Loading Adobe definitions into a tool that reads Apache Ossie
- Input for the `ossie-portability` pack of sdr-grader

### All - When to Use

- Comprehensive documentation
- Archival requirements
- Multi-audience distribution
- Compliance documentation

---

## Testing

The implementation includes 40 comprehensive tests covering:

- CSV file generation and data integrity
- JSON structure and validity
- HTML generation and styling
- Markdown table formatting and TOC generation
- Cross-format data consistency
- Edge cases (empty data, Unicode, special characters)
- Large dataset handling

Run tests:

```bash
# Test all output formats
uv run pytest tests/test_output_formats.py -v

# Test specific format
uv run pytest tests/test_output_formats.py::TestCSVOutput -v
uv run pytest tests/test_output_formats.py::TestJSONOutput -v
uv run pytest tests/test_output_formats.py::TestHTMLOutput -v
uv run pytest tests/test_output_formats.py::TestMarkdownOutput -v
```

---

## Migration Guide

### From Excel-only to Multi-format

**Before:**

```bash
cja_auto_sdr dv_12345
# Always generates Excel
```

**After:**

```bash
# Explicit Excel (same as before)
cja_auto_sdr dv_12345 --format excel

# Or choose other formats
cja_auto_sdr dv_12345 --format csv
cja_auto_sdr dv_12345 --format json
cja_auto_sdr dv_12345 --format html
cja_auto_sdr dv_12345 --format markdown
cja_auto_sdr dv_12345 --format all
```

**Backward Compatibility:** The default format is Excel, so existing scripts continue to work without changes.

---

## Troubleshooting

### Issue: CSV files have encoding problems

**Solution:** CSV files are UTF-8 encoded. Use `encoding='utf-8'` when reading:

```python
df = pd.read_csv('file.csv', encoding='utf-8')
```

### Issue: JSON file is too large to process

**Solution:** Stream the JSON data or use JSON streaming libraries:

```python
import ijson
with open('large.json', 'rb') as f:
    metrics = ijson.items(f, 'metrics.item')
    for metric in metrics:
        process(metric)
```

### Issue: HTML doesn't display correctly

**Solution:** Ensure you're viewing in a modern browser (Chrome, Firefox, Safari, Edge). The HTML uses modern CSS features.

### Issue: Need specific CSV encoding

**Modification:** Edit `write_csv_output()` in `src/cja_auto_sdr/generator.py` to change encoding:

```python
df.to_csv(csv_file, index=False, encoding='latin1')  # or other encoding
```

---

## Summary

Output format flexibility provides:

- **Multiple Format Options:** Excel, CSV, JSON, HTML, Markdown, or all
- **Easy CLI Selection:** Simple `--format` flag
- **Consistent Data:** Same data in all formats
- **Optimized for Use Cases:** Right format for the right purpose
- **Fully Tested:** 40 comprehensive tests
- **Production Ready:** Zero breaking changes

**Result:** Flexible integration options for automation, APIs, web viewing, documentation, and traditional reporting.

---

## Org-Wide Analysis Output (introduced in v3.2.0)

The org-wide analysis mode (`--org-report`) generates specialized output showing component distribution across all data views.

### Console Output (Default)

```bash
# Console output with distribution buckets
cja_auto_sdr --org-report
```

Output includes:
- **Distribution Summary:** Core, Common, Limited, Isolated component counts
- **Similarity Matrix:** Jaccard similarity between data views (unless `--skip-similarity`). For governance checks, the effective overlap threshold is capped at 90% and reports note the configured vs. effective threshold when higher.
- **Governance Recommendations:** Based on component distribution patterns

### Excel/File Output

```bash
# Full org report in Excel
cja_auto_sdr --org-report --format excel

# Quick stats only (minimal output)
cja_auto_sdr --org-report --org-stats

# All formats for comprehensive documentation
cja_auto_sdr --org-report --format all --output-dir ./reports
```

Excel sheets include:
- **Summary:** Organization overview and statistics
- **Component Distribution:** Core, Common, Limited, Isolated buckets
- **Similarity Matrix:** Data view similarity scores
- **Data View Details:** Per-data-view component breakdown

### Trending and Comparison

```bash
# Compare org reports over time
cja_auto_sdr --org-report --compare-org-report ./previous_report.json

# Export for later comparison
cja_auto_sdr --org-report --format json --output ./current_report.json
```

See [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md) for detailed documentation.

---

## Inventory Sheets

### Segments Inventory

When `--include-segments` is specified, a "Segments" sheet/section is added with:
- Complexity scores (0-100)
- Container types (Hit/Visit/Person)
- Definition summaries (human-readable)
- Dimension, metric, and segment references
- Governance info (approved, tags, owner)

```bash
cja_auto_sdr dv_12345 --include-segments
```

See [Segments Inventory](SEGMENTS_INVENTORY.md) for detailed documentation.

### Derived Field Inventory

When `--include-derived` is specified, a "Derived Fields" sheet/section is added with:
- Complexity scores (0-100)
- Functions used
- Schema field references
- Logic summaries

```bash
cja_auto_sdr dv_12345 --include-derived
```

See [Derived Field Inventory](DERIVED_FIELDS_INVENTORY.md) for detailed documentation.

### Calculated Metrics Inventory

When `--include-calculated` is specified, a "Calculated Metrics" sheet/section is added with:
- Complexity scores (0-100)
- Formula summaries
- Metric and segment references
- Owner information

```bash
cja_auto_sdr dv_12345 --include-calculated
```

See [Calculated Metrics Inventory](CALCULATED_METRICS_INVENTORY.md) for detailed documentation.

### Combining Inventories

All three inventories can be included together. The sheets appear at the end of the output in CLI argument order:

```bash
# All three inventories (Segments first)
cja_auto_sdr dv_12345 --include-segments --include-derived --include-calculated

# Custom order (Calculated Metrics first)
cja_auto_sdr dv_12345 --include-calculated --include-segments --include-derived
```

### Inventory-Only Mode

Use `--inventory-only` to generate only inventory sheets without standard SDR content:

```bash
# Segments inventory only (no Metadata, Data Quality, etc.)
cja_auto_sdr dv_12345 --include-segments --inventory-only

# Multiple inventories only
cja_auto_sdr dv_12345 --include-segments --include-calculated --include-derived --inventory-only

# Output in multiple formats
cja_auto_sdr dv_12345 --include-segments --inventory-only --format all
```

> **Note:** `--inventory-only` requires at least one `--include-*` flag.

---

## See Also

- [Configuration Guide](CONFIGURATION.md) - Setup and output directory options
- [CLI Reference](CLI_REFERENCE.md) - Complete output options
- [Batch Processing Guide](BATCH_PROCESSING_GUIDE.md) - Multi-format batch output
- [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md) - Org report output options
- [Data Quality Guide](DATA_QUALITY.md) - Understanding the Data Quality sheet
- [Segments Inventory](SEGMENTS_INVENTORY.md) - Segment filter analysis
- [Derived Field Inventory](DERIVED_FIELDS_INVENTORY.md) - Derived field analysis
- [Calculated Metrics Inventory](CALCULATED_METRICS_INVENTORY.md) - Calculated metrics analysis

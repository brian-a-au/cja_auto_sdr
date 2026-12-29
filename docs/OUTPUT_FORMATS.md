# Output Formats

This page describes the files that each output format writes, where the tool puts them, and what is in them.

- [Supported Formats](#supported-formats)
- [Format Aliases](#format-aliases)
- [Where the Output Goes](#where-the-output-goes)
- [Coverage and Quality Status](#coverage-and-quality-status)
- [Excel](#excel)
- [CSV](#csv)
- [JSON](#json)
- [Typed JSON (`--json-typed`)](#typed-json---json-typed)
- [HTML and Markdown](#html-and-markdown)
- [Notion and Ossie](#notion-and-ossie)
- [Sample Files](#sample-files)

## Supported Formats

Choose a format with `--format`. The file names in the table are for an SDR of one data view. `<base>` is `CJA_DataView_<name>_<ID>_SDR`.

| Format | Writes | Useful for |
|--------|--------|------------|
| `excel` | `<base>.xlsx`, one workbook with a sheet for each section | Review by people. This is the default for an SDR |
| `csv` | The folder `<base>_csv`, one file for each section | Spreadsheets and data pipelines |
| `json` | `<base>.json` | Scripts and other tools |
| `html` | `<base>.html`, one file with its styles inside | Sharing a report that opens in a browser |
| `markdown` | `<base>.md` | Wikis, repositories and pull requests |
| `notion` | A page in Notion | Teams that document in Notion |
| `ossie` | `<base>.ossie.json` and `<base>.ossie.portability.json` | Tools that read Apache Ossie models |
| `console` | Text in the terminal | A quick look. This is the default for a comparison and an org report |
| `all` | Excel, CSV, JSON, HTML and Markdown | One run for all readers |

Not every command supports every format:

| Format | SDR | Diff | Org report | Lists and inspection |
|--------|-----|------|------------|----------------------|
| `excel`, `html`, `markdown` | Yes | Yes | Yes | No |
| `csv`, `json` | Yes | Yes | Yes | Yes |
| `console` | No | Yes, default | Yes, default | Yes, default |
| `notion` | Yes | No | Yes, rows only | No |
| `ossie` | Yes | No | No | No |
| `all` | Yes, without console | Yes, with console | Yes, with console | No |

"Lists and inspection" are commands such as `--list-dataviews` and `--describe-dataview`. When you ask them for a format that they do not have, they print the table and a message.

## Format Aliases

An alias writes two formats in one run.

| Alias | Writes |
|-------|--------|
| `reports` | Excel and Markdown |
| `data` | CSV and JSON |
| `ci` | JSON and Markdown |

```bash
cja_auto_sdr dv_12345 --format reports
cja_auto_sdr --org-report --format ci
```

## Where the Output Goes

Files go to the current folder. `--output-dir` chooses another folder and keeps the automatic names. `--output` names one file, or sends the output to stdout with `-` or `stdout`.

| Command | `--output FILE` | `--output -` |
|---------|-----------------|--------------|
| SDR of one data view | `excel`, `json`, `html`, `markdown` | `json` only |
| SDR of several data views | Ignored, with a warning | Ignored, with a warning |
| Diff | Ignored, with a warning. Use `--diff-output FILE` | `json`, `console` |
| Org report | `excel`, `json`, `html`, `markdown`. For `csv`, the name without `.csv` is a folder. For `all` and the aliases, the name without its ending is used for every file | `json`, `console` |
| Lists, inspection and `--stats` | `json`, `csv` | `json`, `csv` |

```bash
cja_auto_sdr dv_12345 --output ./reports/sdr.html
cja_auto_sdr dv_12345 --format json --output - | jq '.metrics | length'
cja_auto_sdr --list-dataviews --format json --output - | jq -r '.dataViews[].id'
cja_auto_sdr --batch dv_12345 dv_67890 --format csv --output-dir ./reports
```

- Without `--format`, the tool takes the format from the end of the file name, e.g. `.html`.
- `csv`, `ossie`, `all` and the aliases write several files, and `notion` writes none. For an SDR in these formats, the tool ignores `--output`.
- `--output -` also turns `--quiet` on. Logs go to stderr, so that stdout has only the data.
- When you ask for stdout and the format cannot go there, an org report exits 1. An SDR, batch or diff run writes the files and prints one line `{"output_file": "<path>"}` on stderr for each of them. An explicit `--quiet` turns these lines off.
- An SDR run also writes a log file to the folder `logs` in the current folder.

## Coverage and Quality Status

Each SDR says what it collected, so that you can tell an empty section from one that was left out or could not be read. Excel has a `Coverage` sheet, CSV has `coverage.csv`, and HTML and Markdown have a Coverage section. There is one row for each kind of component and a last row for the data quality check.

| Column | Content |
|--------|---------|
| `Family` | Metrics, Dimensions, Derived Fields, Calculated Metrics, Segments or Data Quality |
| `State` | See the next table. For Data Quality, it is `ran`, `skipped`, `failed` or `not_run` |
| `Count` | Number of components, or number of quality issues. It is empty when there is no count |
| `Detail` | The state as a sentence, e.g. `Excluded from this run (by --metrics-only)` |

| State | Meaning |
|-------|---------|
| `collected` | The tool read the components |
| `collected_empty` | The tool read the list, and it has no components |
| `excluded` | `--metrics-only`, `--dimensions-only` or `--inventory-only` left the components out |
| `not_requested` | The `--include-*` option was not given |
| `failed` | The tool could not read the components. This is not an empty result |

An empty section shows its state in place of a table. With `--fail-on-quality`, the Metadata section has two more rows, which [Data Quality](DATA_QUALITY.md#quality-gate) explains. With `--inventory-only`, only the JSON output has the coverage.

## Excel

The workbook has these sheets, in this order:

1. `Metadata`
2. `Coverage`
3. `Data Quality`
4. `DataView`
5. `Metrics`, not with `--dimensions-only`
6. `Dimensions`, not with `--metrics-only`
7. The inventories that you asked for, in the order of their options

With `--inventory-only`, the workbook has only the inventory sheets.

Each sheet has filters and a fixed header row. The rows of the Data Quality sheet have a color for each severity. Text is written as it comes from Adobe. A value that starts with `=` is not a formula, and a web address is not a link. A cell holds at most 32,767 characters, and a longer text is cut with a note.

## CSV

The folder has one file for each section:

- `metadata.csv`, `coverage.csv`, `data_quality.csv` and `dataview_details.csv`
- `metrics.csv` and `dimensions.csv`
- `segments.csv`, `calculated_metrics.csv` and `derived_fields.csv`, when you asked for the inventories
- `_manifest.json`, the list of the files that belong to this run

The files are UTF-8 text with a header row. If a spreadsheet program shows accents wrongly, import the file and choose UTF-8. The tool writes `_manifest.json` last:

```json
{
  "manifest_version": "1.0",
  "complete": true,
  "generated_at": "2026-12-29T21:01:07.534189+00:00",
  "files": [
    {"name": "metadata.csv", "sheet": "Metadata", "sha256": "4628d2d3...", "rows": 17, "bytes": 566}
  ]
}
```

- `rows` does not count the header.
- Read only the files that the manifest names. The tool does not delete other files, so an older `segments.csv` can still be in the folder.
- When there is no `_manifest.json`, the last run did not finish. While a run is publishing, a reader can see old and new files together.
- When a section cannot be made, the files of the previous run stay as they were.
- Do not let two runs write to the same folder at the same time.

## JSON

The file has these keys:

| Key | Content |
|-----|---------|
| `metadata` | Facts about the run, e.g. `Data View ID`, `Tool Version`, `Total Metrics` and `Data Quality Issues` |
| `data_view` | The settings of the data view, with the names of the API, e.g. `id`, `name` and `owner` |
| `metrics`, `dimensions` | One object for each component, with the names of the API |
| `data_quality` | One object for each issue. See [Data Quality](DATA_QUALITY.md#columns) |
| `derived_fields`, `calculated_metrics`, `segments` | The inventories. An object is empty when you did not ask for it. See [Columns](INVENTORY_OVERVIEW.md#columns) |
| `collected_components` | The kinds of components that this run asked for. A kind that could not be read is in the list too |
| `coverage` | `families` has `family`, `state`, `count` and `detail` for each kind. `quality` has `state`, `detail`, `issue_count`, `severity_counts` and `gate` |

This is a part of a real file:

```json
{
  "metadata": {
    "Data View ID": "dv_12345",
    "Data View Name": "Web Production",
    "Total Metrics": 3,
    "Metrics Breakdown": "int: 2\ncurrency: 1"
  },
  "data_view": {
    "id": "dv_12345",
    "name": "Web Production",
    "description": "Website",
    "owner": "{\n  \"name\": \"Sample Owner\"\n}"
  },
  "metrics": [
    {
      "id": "metrics/revenue",
      "name": "Revenue",
      "title": "Revenue",
      "description": "Total revenue",
      "type": "currency",
      "schemaPath": "web.revenue"
    }
  ]
}
```

A nested value, such as `owner` here or the `fieldDefinition` of a derived field, is JSON inside a text. A list in `data_view` is one text with `, ` between the values. Use typed JSON to get the real values. A kind of component that was left out has an empty list, so use `collected_components` to tell "left out" from "empty".

## Typed JSON (`--json-typed`)

`--json-typed` keeps nested objects, lists, true and false, and numbers as they are.

```bash
cja_auto_sdr dv_12345 --format json --json-typed
cja_auto_sdr dv_12345 --agent-mode --json-typed | jq '.dimensions[].fieldDefinition'
```

- It works only for an SDR in the format `json`. With any other format, also `all` and `data`, the run exits 1 with `ERROR: --json-typed requires --format json`.
- The first key is `schema_version` with the value `cja-auto-sdr.sdr-typed/1`. An incompatible change gets a new version. The other keys are the same as in the normal JSON.
- `data_view`, `metrics` and `dimensions` have the values of the API. The other sections do not change.
- A missing value, NaN and an infinite number are `null`. The tool never reads a text as JSON, so a description that looks like JSON stays a text.
- When a number field is missing for some components, the other components can show `1.0` in place of `1`.

## HTML and Markdown

Both formats have the same sections as Excel. Inventory sections come last.

- The HTML file needs no other file and no internet connection. It has no script, so you cannot sort or filter its tables.
- The Markdown file has a list of contents with links. A table with more than 50 rows is in a section that you can open and close.
- The tool escapes characters in names and descriptions that would break a table.

## Notion and Ossie

- `notion` publishes a page for each data view, and can also keep one row for each data view in a database. `--org-report --format notion` writes only rows. See the [Notion Setup Guide](NOTION_SETUP.md).
- `ossie` writes an Apache Ossie model and a report about it. See [Apache Ossie Format](OSSIE.md).

`all` and the aliases contain neither of the two. Ask for them by name.

## Sample Files

[`sample_outputs/markdown/sample_sdr.md`](../sample_outputs/markdown/sample_sdr.md) is a complete Markdown report of an invented data view. The folder [`sample_outputs`](../sample_outputs/) has the same report as [Excel](../sample_outputs/excel/sample_sdr.xlsx), [HTML](../sample_outputs/html/sample_sdr.html), [JSON](../sample_outputs/json/sample_sdr.json) and [CSV](../sample_outputs/csv/). [`sample_outputs/agent/`](../sample_outputs/agent/README.md) has JSON samples of lists, a diff and an org report.

## See Also

- [Component Inventory Overview](INVENTORY_OVERVIEW.md)
- [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md), for the sheets and files of an org report
- [Snapshot and Diff Comparison](DIFF_COMPARISON.md), for the output of a diff
- [CLI Reference](CLI_REFERENCE.md)

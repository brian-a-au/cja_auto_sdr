# Data Quality Validation

This page describes the checks that the tool runs on metrics and dimensions, the issues that it reports, and the options for a quality gate.

- [Validation Checks](#validation-checks)
- [Columns](#columns)
- [Rule IDs](#rule-ids)
- [Limit the Number of Issues](#limit-the-number-of-issues)
- [Quality Gate](#quality-gate)
- [Quality Report](#quality-report)
- [Quality Policy File](#quality-policy-file)
- [Production Mode](#production-mode)
- [Skip the Validation](#skip-the-validation)

## Validation Checks

Every SDR run does these checks, unless you turn them off. The checks look at metrics and dimensions separately. The colors are the row colors in Excel.

| Severity | Category | The tool reports | Excel color |
|----------|----------|------------------|-------------|
| CRITICAL | Empty Data | The data view has no metrics, or no dimensions | Red |
| CRITICAL | Missing Fields | No component of the kind has the field `id`, `name` or `type` | Red |
| HIGH | Duplicates | Two or more components of one kind have the same name | Yellow |
| HIGH | Invalid IDs | An ID is missing, empty or only spaces | Yellow |
| MEDIUM | Null Values | The API sent no value for `id`, `name`, `title` or `description` | Green |
| LOW | Missing Descriptions | A description is missing, empty or only spaces | Blue |
| INFO | Data Quality | There are no issues. The report then has one row that says so | Light green |

After a CRITICAL issue, the tool does not run the other checks for that kind of component.

**One missing description can give two issues.** When the API sends no description at all, the component is in a MEDIUM issue (Null Values) and in a LOW issue (Missing Descriptions). When the API sends an empty text, it is only in the LOW issue. As a result, `--fail-on-quality MEDIUM` can fail only because descriptions are missing.

## Columns

One issue can stand for many components. This is one issue from the JSON output:

```json
{
  "Severity": "HIGH",
  "Category": "Duplicates",
  "Type": "Metrics",
  "Item Name": "Page Views",
  "Issue": "Duplicate name found 2 times",
  "Details": "This metrics name appears 2 times in the data view",
  "Rule ID": "dq.duplicate_name.v1",
  "Component IDs": ["metrics/pageviews", "metrics/pageviews_app"],
  "Occurrences": 2,
  "Unaddressable IDs": 0
}
```

| Column | Content |
|--------|---------|
| Severity, Category | See the table above |
| Type | `Metrics` or `Dimensions` |
| Item Name | The names of the components. Missing descriptions and invalid IDs show a number, e.g. `5 items` |
| Issue, Details | The problem in words, with the names of the components |
| Rule ID | The rule that found the issue |
| Component IDs | The IDs of the components, sorted. JSON has a list, and the other formats have a text with commas. Excel cuts a list that is too long for a cell and says how many IDs are missing |
| Occurrences | The number of affected components |
| Unaddressable IDs | The number of affected components without a usable ID |

## Rule IDs

A rule ID stays the same when somebody renames a component or when the order changes. Use it to follow one finding over time.

| Category | Rule ID |
|----------|---------|
| Empty Data | `dq.empty_data.v1` |
| Missing Fields | `dq.missing_required_fields.v1` |
| Duplicates | `dq.duplicate_name.v1` |
| Null Values | `dq.null_critical_field.v1` |
| Missing Descriptions | `dq.missing_description.v1` |
| Invalid IDs | `dq.invalid_id.v1` |

When the meaning of a rule changes, its ID gets a new version at the end, e.g. `.v2`. An ID never gets another meaning.

## Limit the Number of Issues

`--max-issues` keeps only the first issues, with the highest severity first. This command keeps 10:

```bash
cja_auto_sdr dv_12345 --max-issues 10
```

The number of issues in the Metadata section then counts only the issues that are left. The limit does not change the result of the quality gate.

## Quality Gate

With `--fail-on-quality`, the run exits 2 when there is an issue of the given severity or a higher one. The tool still writes the files.

```bash
cja_auto_sdr dv_12345 --fail-on-quality HIGH
```

This is the message for a data view with a duplicate name:

```text
QUALITY GATE FAILED: Found issues at or above HIGH severity.
  HIGH: 1
  MEDIUM: 1
  LOW: 2
```

The report records the result too. The Metadata section has these two rows:

- `Quality Gate Verdict` is `PASS`, `FAIL` or `NOT_EVALUATED`. The last value means that the validation did not finish.
- `Quality Gate Threshold` is the severity that you gave.

The Data Quality row of the [coverage](OUTPUT_FORMATS.md#coverage-and-quality-status) repeats the verdict. You cannot use the gate with `--skip-validation`, `--inventory-only`, `--allow-partial` or `--watch`.

## Quality Report

`--quality-report` writes only the issues, as JSON or CSV, and no SDR. Each issue also has the ID and the name of its data view, so one report can hold several data views.

```bash
cja_auto_sdr dv_12345 dv_67890 --quality-report csv --output issues.csv
cja_auto_sdr dv_12345 --quality-report json --output - | jq '.[] | select(.Severity == "HIGH")'
```

Without `--output`, the file is `quality_report_<time>.json` or `.csv` in the output folder.

## Quality Policy File

A policy file holds the quality options, so that several jobs can share them:

```json
{
  "fail_on_quality": "HIGH",
  "quality_report": "json",
  "max_issues": 50
}
```

```bash
cja_auto_sdr dv_12345 --quality-policy ./quality_policy.json
```

- The fourth key is `allow_partial`, with `true` or `false`. It works like the option [`--allow-partial`](CLI_REFERENCE.md#when-an-sdr-is-blocked). A file with `"allow_partial": true` cannot have `fail_on_quality` or `quality_report`.
- An option on the command line wins over the file.
- An unknown key stops the run with exit code 1.

## Production Mode

`--production` keeps the log short. The checks and the reports do not change. In place of a warning for each HIGH and CRITICAL issue, the log has one line at the end:

```text
Data quality high-severity summary: CRITICAL: 1, HIGH: 3
```

## Skip the Validation

`--skip-validation` turns all checks off. The Metadata section then shows the status `Skipped`, and the list of issues is empty. An empty list alone does not prove that a data view has no issues.

## See Also

- [Output Formats](OUTPUT_FORMATS.md)
- [CLI Reference](CLI_REFERENCE.md)
- [Batch Processing Guide](BATCH_PROCESSING_GUIDE.md)

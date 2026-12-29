# Quality Monitor

## Purpose

This playbook checks the data quality of data views and stops a pipeline when an issue is too severe.

## When To Use

- In CI, before a change of a data view goes live
- As a regular check, e.g. every day
- After a migration, to see whether descriptions are missing

## Inputs

- One or more data view IDs
- Credentials: see [AGENTS.md](../../AGENTS.md#credentials)
- The lowest severity that stops the pipeline

## Constraints

- The playbook only reports. It does not correct issues.
- `--fail-on-quality` does not work with `--org-report`. Give the data view IDs.
- With MEDIUM or LOW, missing descriptions alone can stop the pipeline. [Data Quality](../DATA_QUALITY.md#validation-checks) explains the checks.

## Primary CLI Flows

**1. Check one data view.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --quality-report json \
  --output quality.json --fail-on-quality HIGH
```

**2. Check several data views and write one report.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID_1> <DATA_VIEW_ID_2> --quality-report json \
  --output quality.json --continue-on-error
```

**3. Read the issues.** The report is a list. Each issue has `Severity`, `Issue`, `Item Name`, `Component IDs` and `Data View ID`.

```bash
jq '.[] | select(.Severity == "CRITICAL" or .Severity == "HIGH")' quality.json
jq '[.[] | select(.Severity == "MEDIUM" or .Severity == "LOW")] | length' quality.json
```

A data view without issues has one row with `Severity == "INFO"`.

**4. Write a report for people.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --format markdown --output-dir ./reports --fail-on-quality HIGH
```

## Success Criteria

- Exit code 0 means that no issue reaches the severity.
- Exit code 2 means that at least one issue does. The report is still complete.
- The report is valid JSON.

## Follow-Up Actions

- **Exit code 2:** stop the pipeline, and send the issues to the owner of the data view.
- **Exit code 0 with issues:** plan the corrections.
- **Later checks:** compare the `Rule ID` and `Component IDs` with the last report to find new issues.

# Quick Reference

This page is a cheat sheet for CJA SDR Generator v3.19.1, with the most useful commands for each task.

[CLI Reference](CLI_REFERENCE.md) has every option with its default, and also the exit codes and the environment variables.

| Task | What you get | Default output |
|------|--------------|----------------|
| [Generate an SDR](#generate-an-sdr) | Documentation of one or more data views | Excel file |
| [Look up data views and components](#look-up-data-views-and-components) | Lists of data views, connections, datasets and components | Table |
| [Compare](#compare) | Changes between two data views or two points in time | Console text |
| [Document inventories](#document-inventories) | Segments, calculated metrics and derived fields | Part of the SDR |
| [Analyze the organization](#analyze-the-organization) | Components that data views share, and data views that are alike | Console text |

## Generate an SDR

```bash
# Choose everything step by step
cja_auto_sdr --interactive

# One data view, by ID or by name
cja_auto_sdr dv_12345 --open
cja_auto_sdr "Production Analytics" --output-dir ./reports

# Several data views at the same time, also when one fails
cja_auto_sdr dv_12345 dv_67890 --continue-on-error

# Another format, or all files at once
cja_auto_sdr dv_12345 --format markdown
cja_auto_sdr dv_12345 --format all

# Only the list of quality problems
cja_auto_sdr dv_12345 --quality-report csv --output issues.csv

# Exit with code 2 when there is a serious problem
cja_auto_sdr dv_12345 --fail-on-quality HIGH
```

The file name is `CJA_DataView_<Name>_<ID>_SDR.xlsx`. See [Output Formats](OUTPUT_FORMATS.md) and [Batch Processing](BATCH_PROCESSING_GUIDE.md).

## Look Up Data Views and Components

```bash
# All data views, connections, or datasets
cja_auto_sdr --list-dataviews --filter "prod" --sort name
cja_auto_sdr --list-connections
cja_auto_sdr --list-datasets --format csv --output datasets.csv

# One data view: owner, dates and numbers
cja_auto_sdr --describe-dataview dv_12345

# The components of one data view
cja_auto_sdr --list-metrics dv_12345 --filter "revenue"
cja_auto_sdr --list-segments dv_12345 --limit 20

# The names of all dimensions, for another program
cja_auto_sdr --list-dimensions dv_12345 --format json --output - | jq -r '.dimensions[].name'

# Only the number of metrics and dimensions
cja_auto_sdr dv_12345 dv_67890 --stats
```

## Compare

```bash
# Two data views
cja_auto_sdr --diff dv_12345 dv_67890 --changes-only

# Save a data view now, and compare it later
cja_auto_sdr dv_12345 --snapshot ./baseline.json
cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json

# Two saved files, without a credential
cja_auto_sdr --compare-snapshots ./before.json ./after.json

# Save a snapshot with each diff, and keep the last 10
cja_auto_sdr --diff dv_12345 dv_67890 --auto-snapshot --keep-last 10

# Compare with the latest saved snapshot
cja_auto_sdr dv_12345 --compare-with-prev

# Write a report file
cja_auto_sdr --diff dv_12345 dv_67890 --format html --diff-output diff.html
```

A diff with changes exits with code 2. See [Data View Comparison](DIFF_COMPARISON.md) and, to keep each version in Git, [Git Integration](GIT_INTEGRATION.md).

## Document Inventories

```bash
# Add all three inventories to the SDR
cja_auto_sdr dv_12345 --include-all-inventory

# Only the segments, without the rest of the SDR
cja_auto_sdr dv_12345 --include-segments --inventory-only

# Only the numbers, in the console
cja_auto_sdr dv_12345 --include-all-inventory --inventory-summary
```

See [Inventory Overview](INVENTORY_OVERVIEW.md).

## Analyze the Organization

```bash
# All data views, or a part of them
cja_auto_sdr --org-report
cja_auto_sdr --org-report --filter "prod" --exclude "test"

# A short overview, without the similarity of the data views
cja_auto_sdr --org-report --org-stats

# An Excel report with component names
cja_auto_sdr --org-report --include-names --format excel

# Exit with code 2 when more than 5 pairs of data views are almost the same
cja_auto_sdr --org-report --duplicate-threshold 5 --fail-on-threshold

# The trend over the last 10 reports
cja_auto_sdr --org-report --trending-window 10
```

See [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md).

## Set Up and Check

```bash
# Write a template, and check the setup
cja_auto_sdr --sample-config
cja_auto_sdr --validate-config

# Show where the credential comes from
cja_auto_sdr --show-config

# One profile for each organization
cja_auto_sdr --profile-add client-a
cja_auto_sdr --profile client-a --list-dataviews

# Check a run without writing a report
cja_auto_sdr dv_12345 --dry-run

# Show more details when something fails
cja_auto_sdr dv_12345 --log-level DEBUG
```

See [Configuration](CONFIGURATION.md) and [Troubleshooting](TROUBLESHOOTING.md).

## Publish to Notion

```bash
# First run: create the registry, and note the ID that the tool prints
cja_auto_sdr dv_12345 --format notion --notion-create-database

# Later runs, with NOTION_DATABASE_ID set
cja_auto_sdr --batch dv_12345 dv_67890 --format notion
```

See [Notion Setup](NOTION_SETUP.md).

## Use in Scripts and Agents

`--agent-mode` sets JSON output on stdout and JSON logs on stderr. Single-SDR generation streams the SDR to stdout. A batch writes files.

```bash
cja_auto_sdr --list-dataviews --agent-mode
cja_auto_sdr dv_12345 --agent-mode | jq '.metrics | length'
cja_auto_sdr --diff dv_12345 dv_67890 --agent-mode
cja_auto_sdr --org-report --agent-mode

# A summary of the run, with the exit code and any failure
cja_auto_sdr dv_12345 --run-summary-json summary.json

# What does this exit code mean?
cja_auto_sdr --explain-exit-code 2

# Print an event each time a data view changes
cja_auto_sdr --watch dv_12345 --interval 6h
```

See the [agent contract](../AGENTS.md) and [Agent Automation](AGENT_AUTOMATION.md).

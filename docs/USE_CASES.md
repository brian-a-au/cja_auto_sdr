# Use Cases

This page shows one command for each common task and names the guide that explains it.

**Quick navigation**

- [Document a Data View](#document-a-data-view)
- [Check an Implementation](#check-an-implementation)
- [Find Data Quality Problems](#find-data-quality-problems)
- [Help New Team Members](#help-new-team-members)
- [Check a Change Before and After](#check-a-change-before-and-after)
- [Compare Production With Staging](#compare-production-with-staging)
- [Keep Records for an Audit](#keep-records-for-an-audit)
- [Prepare a Migration](#prepare-a-migration)
- [Find Connections and Datasets](#find-connections-and-datasets)
- [Look Into a Data View](#look-into-a-data-view)
- [Detect Unwanted Changes in CI](#detect-unwanted-changes-in-ci)
- [Work With Several Organizations](#work-with-several-organizations)
- [Find What Uses a Component](#find-what-uses-a-component)
- [Clean Up an Organization](#clean-up-an-organization)
- [Watch a Data View](#watch-a-data-view)
- [Publish to Notion](#publish-to-notion)

## Document a Data View

You need a current document of all metrics and dimensions, for example for a review with your team.

```bash
cja_auto_sdr dv_12345 --output-dir ./reports
```

The result is an Excel workbook. See [Output Formats](OUTPUT_FORMATS.md) for the other formats.

## Check an Implementation

You planned a set of components and want to know what is in CJA now. Write the components to CSV files and compare them with your plan in a spreadsheet.

```bash
cja_auto_sdr dv_12345 --format csv --output-dir ./check
```

## Find Data Quality Problems

You want only the list of issues, such as duplicate names and missing descriptions, without the full document.

```bash
cja_auto_sdr dv_12345 --quality-report csv
```

Add `--fail-on-quality HIGH` to let a script stop on serious issues. See [Data Quality](DATA_QUALITY.md).

## Help New Team Members

You want a readable overview of the data view with its segments, calculated metrics and derived fields.

```bash
cja_auto_sdr dv_12345 --include-all-inventory --format html
```

See [Inventory Overview](INVENTORY_OVERVIEW.md) for the meaning of each column.

## Check a Change Before and After

You plan a change to a data view. Save its state first and compare after the change.

```bash
cja_auto_sdr dv_12345 --snapshot ./before.json
# Now make the change in CJA.
cja_auto_sdr dv_12345 --diff-snapshot ./before.json --changes-only
```

See [Data View Comparison](DIFF_COMPARISON.md).

## Compare Production With Staging

Two data views should be equal, and you want to see where they differ.

```bash
cja_auto_sdr --diff dv_12345 dv_67890 \
  --diff-labels Production Staging --format html
```

A changed rule of a derived field is reported only with `--extended-fields`.

## Keep Records for an Audit

You must be able to show the state of a data view on an earlier date. Each run adds a commit to a git repository.

```bash
cja_auto_sdr dv_12345 --git-commit \
  --include-calculated --include-segments
```

See [Git Integration](GIT_INTEGRATION.md). To run this each week, see [Run on a Schedule](BATCH_PROCESSING_GUIDE.md#run-on-a-schedule).

## Prepare a Migration

You move to a new data view and want to see what is missing there. The snapshot comes from the old data view.

```bash
cja_auto_sdr dv_12345 --snapshot ./old.json --include-all-inventory
cja_auto_sdr dv_67890 --diff-snapshot ./old.json --show-only removed
```

The second command compares metrics and dimensions. Segments and calculated metrics have other IDs in each data view, so the tool cannot compare them between two data views. Use their list in the snapshot to build them again.

## Find Connections and Datasets

You want to know which datasets feed each data view.

```bash
cja_auto_sdr --list-datasets --format csv --output datasets.csv
```

`--list-connections` shows the connections. If a list is empty, see [Connections API Returns Empty Results](TROUBLESHOOTING.md#connections-api-returns-empty-results).

## Look Into a Data View

You need one fact quickly and no document.

```bash
cja_auto_sdr --describe-dataview dv_12345
cja_auto_sdr --list-metrics dv_12345 --filter revenue
```

See [Discovery Inspection](CLI_REFERENCE.md#discovery-inspection) for dimensions, segments and calculated metrics.

## Detect Unwanted Changes in CI

A build should fail when a data view no longer matches the snapshot in your repository.

```bash
cja_auto_sdr dv_12345 --diff-snapshot ./expected.json --quiet-diff
```

Exit code 0 means no differences, and 2 means differences. See [CI/CD Integration](DIFF_COMPARISON.md#cicd-integration) for a complete workflow.

## Work With Several Organizations

You work for several clients with separate credentials. Save each set as a profile.

```bash
cja_auto_sdr --profile-add client-a
cja_auto_sdr --profile client-a --list-dataviews
```

See [Profile Management](CONFIGURATION.md#profile-management).

## Find What Uses a Component

You want to delete a metric and must know which calculated metrics use it.

```bash
cja_auto_sdr dv_12345 --include-calculated --inventory-only \
  --format json --output inventory.json
jq '.calculated_metrics.metrics[]
  | select(any(.metric_references[]; . == "orders")) | .metric_name' inventory.json
```

See [Query the JSON](INVENTORY_OVERVIEW.md#query-the-json) for segments and more examples. To see which data views of your organization have a component, use the [org report](ORG_WIDE_ANALYSIS.md#output-formats).

## Clean Up an Organization

You want to find data views that are nearly the same, and components that only one data view has.

```bash
cja_auto_sdr --org-report --format excel --output-dir ./audit
```

See [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md) for limits in CI, naming checks and trends.

## Watch a Data View

You want to know soon when something changes. This command checks every hour until you stop it, and prints one line of JSON for each change.

```bash
cja_auto_sdr --watch dv_12345 --interval 1h
```

See [Watch Mode](CLI_REFERENCE.md#watch-mode).

## Publish to Notion

Your team reads the documentation in Notion. After the setup, each run updates the same page.

```bash
cja_auto_sdr dv_12345 --format notion
```

See [Notion Setup](NOTION_SETUP.md).

## See Also

- [Quickstart](QUICKSTART_GUIDE.md): your first run
- [Quick Reference](QUICK_REFERENCE.md): the most important options on one page
- [Agent Automation](AGENT_AUTOMATION.md): use the tool from scripts and agents

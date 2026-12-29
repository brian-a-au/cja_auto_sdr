# Batch Processing Guide

This page explains how to create documents for several data views in one run, and how to run the tool on a schedule.

## Start a Batch

Name more than one data view, by ID or by name. The tool then runs in batch mode.

```bash
cja_auto_sdr dv_12345 "Staging Analytics" --output-dir ./reports
```

`--batch` turns the same mode on for a list that can have only one data view. There are no wildcards, so `dv_*` does not work.

You can keep the list in a file with one ID on each line:

```bash
cja_auto_sdr --batch $(cat dataviews.txt) --output-dir ./reports
```

In PowerShell, use `(Get-Content dataviews.txt)` in place of `$(cat dataviews.txt)`.

| Option | Effect in a batch |
|---|---|
| `--output-dir DIR` | Folder for all documents. `--output FILE` is ignored, and the tool prints a warning. |
| `--continue-on-error` | Go on after a failure |
| `--workers N` | Number of data views that the tool processes at the same time, from 1 to 256 |
| `--log-level WARNING` | Print fewer log lines |
| `--quiet` | Print only errors |

Without `--workers` the tool chooses the number from the data views and the processor cores. For three or more data views, it is the number of data views, but at most one less than the number of cores. Use a smaller number, such as `--workers 2`, if the API answers with [rate limits](TROUBLESHOOTING.md#network-errors). See also [Performance](PERFORMANCE.md).

All other options of a normal document work too. With `--git-commit`, the tool commits a snapshot of each data view after the batch. See [Git Integration](GIT_INTEGRATION.md).

## When a Data View Fails

By default the batch starts no more data views after the first failure. Data views that are already running are finished. The summary lists those that were not processed.

With `--continue-on-error` the tool processes all data views. **The exit code is still 1 if at least one failed.** Your script must handle this code if it should go on.

If the tool does not find a name in the list, it processes the other data views and ends with exit code 1.

## Summary and Logs

This is a real summary. The first data view failed.

```text
================================================================================
BATCH PROCESSING SUMMARY
================================================================================
Total data views: 2
Successful: 1
Failed: 1
Success rate: 50.0%
Total output size: 11.3 KB
Total duration: 1.0s
Average per data view: 0.5s
Throughput: 1.95 views/second

Successful Data Views:
  ✓ dv_67890              Staging Analytics                  11.3 KB    0.4s

Failed Data Views:
  ✗ dv_12345              Data view validation failed: no
```

The tool writes these log files into the folder `logs`, below the folder in which you start it:

- `SDR_Batch_Generation_<time>.log` for the batch. Its lines have the ID of the batch in brackets, such as `[8740bd8d]`.
- `SDR_Generation_<data view ID>_<time>.log` for each data view.

For a script, `--run-summary-json summary.json` writes the result of the run as JSON into the output folder.

## Run on a Schedule

A scheduled job starts in another folder and with another environment than your terminal. Change to your folder first, because the tool looks there for `config.json` and `.env` and writes `logs` there. Give the full path of the program.

### macOS and Linux (cron)

Open the table with `crontab -e`. **A cron job must stand on one line**, so a `\` at the end of a line does not work. A `%` has a special meaning in cron and must be written as `\%`.

```bash
# Each night at 2:00
0 2 * * * cd /path/to/folder && /path/to/cja_auto_sdr --batch $(cat dataviews.txt) --continue-on-error --output-dir reports/$(date +\%Y\%m\%d) --quiet
```

`which cja_auto_sdr` shows the path of the program. The folder [`examples/automation`](../examples/automation/) has larger scripts for cron.

### Windows (Task Scheduler)

```powershell
# Each night at 2:00
$action = New-ScheduledTaskAction -Execute "C:\path\to\cja_auto_sdr.exe" `
  -Argument "--batch dv_12345 dv_67890 --continue-on-error --output-dir reports --quiet" `
  -WorkingDirectory "C:\path\to\folder"
$trigger = New-ScheduledTaskTrigger -Daily -At 2am
Register-ScheduledTask -Action $action -Trigger $trigger -TaskName "CJA SDR"
```

### GitHub Actions

This workflow writes the documents each Monday and stores them with the run, where you can download them.

```yaml
name: Weekly SDR

on:
  schedule:
    - cron: "0 9 * * 1"
  workflow_dispatch:

permissions: {}

jobs:
  sdr:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: pip install cja-auto-sdr
      - name: Write the documents
        env:
          ORG_ID: ${{ secrets.ORG_ID }}
          CLIENT_ID: ${{ secrets.CLIENT_ID }}
          SECRET: ${{ secrets.SECRET }}
          SCOPES: ${{ secrets.SCOPES }}
        run: cja_auto_sdr --batch dv_12345 dv_67890 --continue-on-error --output-dir reports
      - name: Store the documents
        if: always()
        uses: actions/upload-artifact@v7
        with:
          name: sdr-reports
          path: reports/
```

The last step also runs after a failure, so you still get the documents of the other data views. Two other workflows save [git snapshots](GIT_INTEGRATION.md#weekly-snapshot-in-github-actions) and an [org report](ORG_WIDE_ANALYSIS.md#run-it-every-week-in-github-actions).

## Troubleshooting

| Problem | What to do |
|---|---|
| `At least one data view ID or name is required` | Name a data view. If you use `$(cat dataviews.txt)`, check that the file is not empty. |
| `No valid data views found` | The tool found none of the names or IDs. Check them with `cja_auto_sdr --list-dataviews`. Names must match exactly. |
| A document cannot be written | Close the file in Excel, or choose another `--output-dir`. |
| The job works in a terminal but not on a schedule | Check the working folder, the path of the program and the credentials. See [Configuration](CONFIGURATION.md). |

## See Also

- [Data View Names](DATA_VIEW_NAMES.md): how names are matched
- [Output Formats](OUTPUT_FORMATS.md): formats and file names
- [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md): one report about all data views
- [CLI Reference](CLI_REFERENCE.md): all options and exit codes

# Troubleshooting Guide

This page lists the messages that the tool prints when something goes wrong, with the cause and the fix of each one.

The sections follow the order of a run, from the setup to the output. Search the page for a part of your message.

## Quick navigation

- [First Checks](#first-checks)
- [Installation Problems](#installation-problems)
- [Windows-Specific Issues](#windows-specific-issues)
- [Configuration Errors](#configuration-errors)
- [Authentication & Connection Errors](#authentication--connection-errors)
- [API Permission Errors](#api-permission-errors)
- [Network Errors](#network-errors)
- [Data View Errors](#data-view-errors)
- [Option Errors](#option-errors)
- [Diff and Snapshot Errors](#diff-and-snapshot-errors)
- [Inventory Problems](#inventory-problems)
- [Batch Problems](#batch-problems)
- [Output and File Errors](#output-and-file-errors)
- [Org Report and Notion](#org-report-and-notion)
- [Log Files and Support](#log-files-and-support)

## First Checks

```bash
# Which credential does the tool use, and is it complete? No call to Adobe
cja_auto_sdr --show-config

# Do the packages, the credential, the connection and the output folder work?
cja_auto_sdr --validate-config

# Which data views can the credential see?
cja_auto_sdr --list-dataviews

# What does an exit code mean?
cja_auto_sdr --explain-exit-code 1
```

The [CLI Reference](CLI_REFERENCE.md#exit-codes) lists all exit codes.

## Installation Problems

### `command not found: cja_auto_sdr`

**Cause:** The environment that holds the tool is not active.

**Fix:** Activate the environment. In a checkout of the repository, write `uv run` before the command. With `uv tool install`, run `uv tool update-shell` once and open a new terminal.

### `ModuleNotFoundError: No module named 'cjapy'`

The name can also be another package, for example `pandas`.

**Cause:** The command runs with a Python that does not have the packages of the tool.

**Fix:** Install the tool again as in the [Installation Guide](INSTALLATION.md). In a checkout, run `uv sync`.

### `scipy not available - skipping clustering`

**Cause:** `--cluster` needs an optional package. The report is written without the clusters.

**Fix:** Install the extra `clustering`. See [Optional Extras](INSTALLATION.md#optional-extras).

## Windows-Specific Issues

### NumPy Cannot Be Imported

The message starts with `ImportError` and names `numpy`.

**Cause:** The installed NumPy does not fit this Python. For example, Python comes from the Microsoft Store, it is a 32-bit version, or the environment was made with another Python version.

**Fix:** Install a 64-bit Python from [python.org](https://www.python.org/downloads/), create a new environment, and install the tool in it. If pip tries to compile NumPy, install the finished package first:

```powershell
pip install --only-binary :all: numpy
```

### `uv run` Does Not Start the Tool

**Fix:** Activate the environment with `.venv\Scripts\activate` and run `cja_auto_sdr` without `uv run`. You can also start `.venv\Scripts\cja_auto_sdr.exe` directly.

### A Script Cannot Be Loaded Because Running Scripts Is Disabled

**Cause:** PowerShell does not allow the activation script.

**Fix:** Run this command once, and activate the environment again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Configuration Errors

The tool prints a line `Error [code]: ...` on stderr when it cannot use a credential, and it stops with exit code 1. The [Configuration Guide](CONFIGURATION.md#lookup-order) explains the order of the sources.

### `Error [no_credential]: No source gave a credential.`

**Cause:** There is no profile, no environment variable, no `.env` file and no `config.json` in the working folder.

**Fix:** Create a profile with `cja_auto_sdr --profile-add NAME`, or go to the folder that has your file. The tool looks for `.env` and `config.json` only in the folder where you start it.

### `Error [no_credential]: The config file ... holds no credential field that the tool can read.`

**Cause:** The keys have other names, for example upper case names.

**Fix:** Use the keys `org_id`, `client_id`, `secret` and `scopes`, in lower case.

### `Error [partial_source]: ... is missing: scopes.`

The message can also name other fields.

**Cause:** The first source that has a credential field does not have all four. The tool does not take the rest from another source.

**Fix:** Add the missing fields to the source that the message names. If you did not want to use this source, remove its fields. An `ORG_ID` variable that is left in your terminal is a common reason.

Two other reasons are common:

- A key has the wrong name. The secret must have the key `secret` and not `client_secret`, and the scopes must have the key `scopes` and not `scope`.
- The file is for the older JWT sign-in, with keys such as `tech_acct` or `private_key`. Adobe replaced this sign-in. Create an OAuth Server-to-Server credential as in the [Quickstart Guide](QUICKSTART_GUIDE.md#step-1-set-up-adobe-developer-console), and copy its four values.

### `Error [file_unreadable]: The file ... is not valid JSON.`

**Cause:** The file has a typing error, for example a comma after the last field, or a quote that is missing.

**Fix:** Correct the file. This command shows the line of the error. It prints nothing when the file is right:

```bash
python3 -m json.tool config.json /dev/null
```

On Windows, write `python -m json.tool config.json NUL`.

The same code stands for a file that does not exist, that is a folder, or that you may not read. For the last case, run `chmod 600` on your file.

### `Error [profile_not_found]: Profile 'client-a' not found`

**Fix:** `cja_auto_sdr --profile-list` shows the names of your profiles. If you did not give `--profile`, look at the variable `CJA_PROFILE`. If your profiles are in another folder, look at `CJA_HOME`.

### `Error [invalid_profile_name]: Profile name '...' is invalid.`

**Fix:** Use only letters, numbers, dots, dashes and underscores, and start with a letter or a number. When a folder with the old name exists, the message gives the command that renames it.

### `Error [profile_and_config_both_given]`

**Fix:** Give only one of `--profile` and `--config-file`.

### `Configuration issue: ORG_ID '...' is missing '@AdobeOrg' suffix`

This is a warning. The warnings `CLIENT_ID appears too short` and `SECRET appears too short` are of the same kind.

**Cause:** The value is probably not complete. The run goes on, and Adobe normally rejects the sign-in.

**Fix:** Copy the value again from the Adobe Developer Console.

### The Tool Uses the Wrong Organization

**Cause:** A higher source gives the credential, for example environment variables that are still set.

**Fix:** Run `cja_auto_sdr --show-config`. It shows the source in use and every source that was not used.

The other codes and warnings are in [Notices, Warnings and Error Codes](CONFIGURATION.md#notices-warnings-and-error-codes).

## Authentication & Connection Errors

<a id="oauth-token-retrieval-failed-v310"></a>

### `OAuth response missing required fields. Response: {'error': 'invalid_client', ...}`

The line can start with `API connection failed (unexpected)`, `Failed to connect to CJA API` or `Unexpected error`.

**Cause:** Adobe rejected the sign-in. The part after `Response:` is the answer of Adobe, and it names the reason. The client ID, the secret or the scopes are wrong.

**Fix:** Look for one of these words in the message:

| Word | What is wrong |
|------|---------------|
| `invalid_client` | The client ID. When the description names the secret, it is the client secret |
| `invalid_scope` | One or more of the scopes. Copy the whole list again |

If the message does not help, store the credential in a profile and test it. The result names the value that is wrong:

```bash
cja_auto_sdr --profile-test client-a
```

[Test a Profile](CONFIGURATION.md#test-a-profile) explains each result.

### `CJA INITIALIZATION FAILED`

**Cause:** An SDR command could not sign in or could not connect. The line `Unexpected error: ...` below it has the reason.

**Fix:** Look for that reason on this page, or run `cja_auto_sdr --validate-config`.

## API Permission Errors

### `Adobe answered with HTTP 401` or `HTTP 403`

List commands print this text. An SDR run prints `Component fetch failed` and ends the line with `HTTP 403`. A hint below the message starts with `Received HTTP 401` or `Received HTTP 403`.

**Cause:** The sign-in worked, but the credential may not use CJA or this data view.

**Fix:** Check these points, and then run `cja_auto_sdr --validate-config`:

1. The project in the [Adobe Developer Console](https://developer.adobe.com/console/) has the Customer Journey Analytics API and the [Experience Platform API](QUICKSTART_GUIDE.md#15-add-the-adobe-experience-platform-aep-api).
2. The credential has a product profile for each of the two APIs.
3. The CJA product profile in the [Adobe Admin Console](https://adminconsole.adobe.com/) includes the data view.
4. The scopes in your configuration are the same as in the Developer Console.

A change of permissions can take some minutes to work.

### `empty or malformed API response`

**Cause:** Adobe sent an answer without the expected content. Often the project has only the CJA API and not the Experience Platform API.

**Fix:** Check the same points as for HTTP 403.

### Connections API Returns Empty Results

```text
Note: The GET /connections API requires product-admin privileges.
Connection details are unavailable. Showing connection IDs derived
from data views instead.
```

`--list-datasets` prints a similar note.

**Cause:** The technical account of the credential is not a product administrator of CJA. It is an account of its own, so your personal rights do not count.

**Fix:**

1. In the Adobe Developer Console, open the **OAuth Server-to-Server** credential and copy the **Technical Account Email**.
2. In the Adobe Admin Console, open **Products**, then **Customer Journey Analytics**, then the tab **Admins**.
3. Add the email as an administrator, wait some minutes, and run `cja_auto_sdr --list-connections` again.

The command exits with 0 in both cases. An SDR does not need this right.

## Network Errors

### `Network Error: ConnectionError`

The block also names the request and the error, for example a failed name lookup or a timeout. In other commands the same error stands in a line such as `Failed to connect to CJA API: ('Connection aborted.', ...)`.

**Cause:** The computer cannot reach Adobe, or the connection broke.

**Fix:**

- The tool needs HTTPS access to `cja.adobe.io` and `ims-na1.adobelogin.com`. Open both in your firewall.
- Behind a proxy, set the environment variable `HTTPS_PROXY`, for example `export HTTPS_PROXY=http://proxy.example.com:8080`.
- `CERTIFICATE_VERIFY_FAILED` often means that a company proxy opens the encrypted connection. Ask your IT team for its certificate file, and set `REQUESTS_CA_BUNDLE` to the path of this file.
- Try once without your VPN.
- If only some requests fail, run the command again.

### `getMetrics attempt 1/4 failed: ... Retrying in 1.2s...`

**Cause:** A request failed, and the tool repeats it. This is only a problem when `All 4 attempts failed for getMetrics` follows.

**Fix:** Nothing, when the run goes on. For a weak connection, more attempts can help, for example `--max-retries 6`.

### `Component fetch failed. Refusing to generate a partial SDR.`

**Cause:** The metrics or the dimensions could not be read, so the SDR would be incomplete. The line `FAILED: Component fetch failed: ...` has the reason.

**Fix:** Correct the reason and run the command again. With `--allow-partial`, the tool writes the SDR without the missing part and exits with 0. Do not use such a file as your documentation.

### `HTTP 429`, `HTTP 500`, `HTTP 502`, `HTTP 503` or `HTTP 504`

**Cause:** 429 means too many requests. A number from 500 means a problem at Adobe. The tool has already sent the request 4 times.

**Fix:** Wait some minutes. For 429, also use fewer processes, for example `--workers 2`, and do not run several commands at once. The retry options have no effect on these answers. See [Resilience Layering](RESILIENCE_LAYERING.md).

## Data View Errors

### `Data view validation failed: Data view dv_12345 not found`

The list commands print `Data view 'dv_12345' not found`. The text can also be the answer of Adobe, for example `No access to dv_12345`.

**Cause:** The ID is wrong, it belongs to another organization, or the credential may not see it.

**Fix:** Compare the ID with the list of `cja_auto_sdr --list-dataviews`. If the data view is missing there, see [API Permission Errors](#api-permission-errors).

### `Data view name '...' not found in accessible data views`

**Cause:** No data view has exactly this name. The tool also treats an ID without `dv_` at its start as a name.

**Fix:** Copy the name from `cja_auto_sdr --list-dataviews`, with the same upper and lower case, and put it in quotes. The line `Did you mean` gives similar names. See [Data View Names](DATA_VIEW_NAMES.md).

### `Name '...' is ambiguous`

**Cause:** Several data views have this name, and the command needs exactly one.

**Fix:** Use one of the IDs that the message lists. An SDR command does not stop here. It writes an SDR for each data view with the name.

### `No data views found or no access to any data views`

**Cause:** The credential works, but it sees no data view.

**Fix:** Add the credential to a CJA product profile that includes data views. See [API Permission Errors](#api-permission-errors).

### `No metrics or dimensions found - data view may be empty or inaccessible`

**Fix:** Open the data view in CJA and look at its components. If it has some, check the permissions of the credential.

### `At least one data view ID or name is required`

**Fix:** Give an ID or a name, for example `cja_auto_sdr dv_12345`. The tool does not know wildcards such as `dv_*`.

## Option Errors

| Message | Fix |
|---------|-----|
| `error: unrecognized arguments: ...` | The option does not exist. Look at `cja_auto_sdr --help`. The exit code is 2 |
| `--workers must be at least 1`, `--workers cannot exceed 256` | Use a number from 1 to 256, or `auto` |
| `--max-retries cannot be negative.` | Use 0 or more |
| `--retry-max-delay must be >= --retry-base-delay` | Raise the first or lower the second. The value can come from an environment variable, and the message then says so |
| `The environment variable MAX_RETRIES=five is not a valid number, so the default is used.` | Correct or remove the variable |
| `Warning: --... has no effect in SDR mode.` | The option belongs to another command, or it does nothing any more. The run goes on without it |

The [CLI Reference](CLI_REFERENCE.md#accepted-number-ranges) has the ranges of all numbers.

## Diff and Snapshot Errors

| Message | Cause and fix |
|---------|---------------|
| `--diff requires exactly 2 data view IDs or names` | Give two. Put a name with spaces in quotes |
| `Could not resolve source data view: '...'` | The name was not found. See [Data View Errors](#data-view-errors) |
| `Snapshot file not found: ...` | The path is wrong. It is relative to the working folder |
| `Invalid snapshot file: Expecting ...` | The file is not valid JSON. Create the snapshot again |
| `Invalid snapshot file: Invalid snapshot: missing snapshot_version` | The JSON file is not a snapshot, for example it is an SDR. Create a snapshot with `--snapshot FILE` |
| `No previous snapshots found for data view '...' in ./snapshots` | `--compare-with-prev` needs an older snapshot. Create one with `cja_auto_sdr dv_12345 --snapshot ./snapshots/baseline.json`, or name the folder of your snapshots with `--snapshot-dir` |
| `Failed to create snapshot: [Errno 13] Permission denied: '...'` | You may not write to this path. Choose another one |
| `Failed to compare data views: [Errno 13] Permission denied: '...'` | You may not write to the file of `--diff-output` or to the folder of `--snapshot-dir` |

**Old snapshots stay although `--keep-last` is set:** the number counts for each data view and not for the whole folder.

More on snapshots is in [Snapshot and Diff Comparison](DIFF_COMPARISON.md#troubleshooting).

## Inventory Problems

### `--inventory-summary requires at least one inventory flag`

`--inventory-only` prints the same message.

**Fix:** Add `--include-segments`, `--include-calculated`, `--include-derived` or `--include-all-inventory`.

### `--include-segments cannot be used with --diff`

**Cause:** Segments, calculated metrics and derived fields can only be compared between two states of the same data view.

**Fix:** Compare with a snapshot. See [Inventory Diff](DIFF_COMPARISON.md#inventory-diff-snapshot-only).

### `Inventory: Segments: unavailable`

**Cause:** Adobe rejected the request for the segments, or it failed. The SDR is written without them, and its segments section says so. `--inventory-summary` stops with exit code 1 and `Could not read the segments inventory of dv_12345`.

**Fix:** Look at the log for the reason. For HTTP 403, see [API Permission Errors](#api-permission-errors).

### `No segments found for this data view`

This is not an error. The section stays in the output, so that you can see that the tool looked for segments. Calculated metrics and derived fields have the same kind of line.

## Batch Problems

### `Failed Data Views` in the Summary

**Cause:** One or more data views failed. The line of each one has the reason. The exit code is 1, also with `--continue-on-error`.

**Fix:** Run the command again with only the failed data views. Without `--continue-on-error`, the batch stops after the first failure, so other data views may be missing too.

### The Batch Is Slow or Gets HTTP 429

**Fix:** See [Several Data Views](PERFORMANCE.md#several-data-views).

## Output and File Errors

| Message | Cause and fix |
|---------|---------------|
| `Output directory ...: not writable. Check permissions and try again` | Choose another folder with `--output-dir` |
| `Output directory ...: cannot create ... is not writable` | The tool creates the folder, but it may not write to the folder above. Choose another one |
| `Permission denied writing to ... File may be open in another program.` | Close the file, for example in Excel, and run the command again |
| `Excel destination is not a regular file: ...` | The path is a folder. Give the name of a file |
| `Failed to write output to '...'` | You may not write to this file, or it is a folder |
| `Console format is only supported for diff comparison.` | Use another format, for example `--format excel`. The [formats](OUTPUT_FORMATS.md) depend on the command |

## Org Report and Notion

| Message | Fix |
|---------|-----|
| `No data views found matching criteria` | Check `--filter` and `--exclude`. They are regular expressions |
| `Another --org-report is already running for org '...'` | Wait for the other run. See [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md#troubleshooting) |
| `NOTION_TOKEN is not set.` or `NOTION_PARENT_PAGE_ID is not set.` | Set the variable in the environment or in `.env`. See the [Notion Setup Guide](NOTION_SETUP.md) |

The [Notion Setup Guide](NOTION_SETUP.md#troubleshooting) also covers the errors that Notion itself returns.

## Log Files and Support

An SDR run writes a log file to the folder `logs/`. The [Configuration Guide](CONFIGURATION.md#logging) explains its name and its content. For more details, add `--log-level DEBUG` to an SDR command. List commands do not write a log.

```bash
# Show the errors and warnings of all runs
grep -E "ERROR|WARNING|CRITICAL" logs/*.log
```

`Cannot open the log file` or `Cannot create logs directory` means that you may not write to `logs/`. The run goes on and logs to the console only.

To report a problem, open an [issue](https://github.com/brian-a-au/cja_auto_sdr/issues) with the command, the message and the first lines of the log. The tool removes secrets and tokens from the log, but it leaves the names and IDs of your data views in it.

## See Also

- [Configuration Guide](CONFIGURATION.md): credentials, profiles and logging
- [CLI Reference](CLI_REFERENCE.md): options, variables and exit codes
- [Data Quality](DATA_QUALITY.md): the findings of the quality checks
- [Performance Guide](PERFORMANCE.md): the time of a run

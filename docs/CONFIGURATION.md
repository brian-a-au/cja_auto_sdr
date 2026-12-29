# Configuration Guide

This page explains how to give the tool its Adobe credential and its other settings.

## Quick navigation

- [Choose a Method](#choose-a-method)
- [The Credential Fields](#the-credential-fields)
- [Lookup Order](#lookup-order)
- [Profile Management](#profile-management)
- [Environment Variables](#environment-variables)
- [.env File Format](#env-file-format)
- [config.json](#configjson)
- [Check the Configuration](#check-the-configuration)
- [Notices, Warnings and Error Codes](#notices-warnings-and-error-codes)
- [CI/CD and Docker](#cicd-and-docker)
- [Logging](#logging)
- [Security](#security)

## Choose a Method

| Your case | Method |
|-----------|--------|
| Daily work on your own computer | A named [profile](#profile-management) |
| More than one Adobe organization | One [profile](#profile-management) for each organization |
| CI/CD, a container or a server | [Environment variables](#environment-variables) |
| One folder with its own credential | A [`.env` file](#env-file-format) or a [`config.json` file](#configjson) in that folder |

The steps to create the credential in the Adobe Developer Console are in the [Quickstart Guide](QUICKSTART_GUIDE.md#step-1-set-up-adobe-developer-console).

## The Credential Fields

| Field in a file | Environment variable | Required | Description |
|-----------------|----------------------|----------|-------------|
| `org_id` | `ORG_ID` | Yes | Organization ID. It ends with `@AdobeOrg`, in this exact case |
| `client_id` | `CLIENT_ID` | Yes | Client ID of the OAuth Server-to-Server credential, normally 32 characters |
| `secret` | `SECRET` | Yes | Client secret |
| `scopes` | `SCOPES` | Yes | The scopes that the Developer Console lists for the credential, separated by commas or spaces |
| `sandbox` | `SANDBOX` | No | The tool shows this value and does not use it for anything else |

To find the scopes, open your project in the [Adobe Developer Console](https://developer.adobe.com/console/), go to the **OAuth Server-to-Server** credential, and copy the list under **Scopes**.

### Check the Form of a Value

The tool checks the form of the organization ID, the client ID and the secret. A value with a wrong form gives a warning in `--show-config`, in `--validate-config` and in the commands that read data views. The run then goes on, and Adobe decides. The JSON report of `--show-config` does not have this warning. Your values must look like this:

| Field | Right | Wrong |
|-------|-------|-------|
| `org_id` | `ABC123DEF456@AdobeOrg` | `ABC123DEF456` has no suffix. `ABC123DEF456@adobe.com` and `ABC123DEF456@adobeorg` have a wrong one |
| `client_id` | `1234567890abcdef1234567890abcdef` | Fewer than 16 characters, e.g. `abc123` |
| `secret` | The full text from the Developer Console | Fewer than 16 characters |

The tool cannot check whether the scopes are right, because only Adobe knows them. Copy the whole list, and copy it again after you add an API to the project.

### What a Credential Can Read

- A credential belongs to one Adobe organization. For a second organization, you need a second credential.
- The product profiles of the credential decide which data views it can read. Your own permissions in CJA do not count.
- CJA does not use Experience Platform sandboxes, so a credential cannot be limited to one of them.

## Lookup Order

The tool looks for the credential in this order:

1. `--profile NAME` or `--config-file PATH`. It is an error to give both.
2. The profile that the environment variable `CJA_PROFILE` names.
3. The environment variables `ORG_ID`, `CLIENT_ID`, `SECRET` and `SCOPES`.
4. The `.env` file in the working folder.
5. The file `config.json` in the working folder.

These rules apply:

- The first source that holds any of the four required fields gives the credential. The tool does not use the sources after it.
- One source gives all four fields. The tool never combines fields from two sources.
- A source with some of the four fields is a partial source. The run stops with the error `partial_source`, which names the missing fields. A source without `scopes` is a partial source too.
- A file that the tool cannot use stops the run with the error `file_unreadable`.
- When no source holds a field, the run stops with the error `no_credential`.

For example, `config.json` in the working folder is not used when the four environment variables are set. To use the file in that case, give `--config-file config.json`.

## Profile Management

A profile is a named credential in your home folder. You can use it from any folder, and it stays out of your repositories.

### Create a Profile

```bash
# Answer the questions of the tool
cja_auto_sdr --profile-add client-a

# Or import a JSON file or a .env file, without questions
cja_auto_sdr --profile-import client-b ./client-b.json
```

| Command | What it does |
|---------|--------------|
| `--profile-list` | Lists the profiles |
| `--profile-add NAME` | Asks for the fields and creates the profile. It needs a terminal |
| `--profile-import NAME FILE` | Creates the profile from a JSON file, a `.env` file or a profile folder |
| `--profile-overwrite` | With `--profile-import`, replaces a profile that exists |
| `--profile-show NAME` | Shows the profile. The secret and the middle of the client ID are hidden |
| `--profile-test NAME` | Tests the profile against Adobe. See [Test a Profile](#test-a-profile) |

### Use a Profile

```bash
# For one command
cja_auto_sdr --profile client-a --list-dataviews

# For all commands of this terminal session
export CJA_PROFILE=client-a
cja_auto_sdr --list-dataviews
```

`-p` is the short form of `--profile`. A `.env` file cannot set `CJA_PROFILE`.

### Where a Profile Is Stored

Each profile is a folder with one file, `config.json`:

```text
~/.cja/orgs/
├── client-a/
│   └── config.json
└── client-b/
    └── config.json
```

On Windows the folder is `C:\Users\<name>\.cja\orgs\`. To use another folder in place of `~/.cja`, set the environment variable `CJA_HOME`.

The tool creates a profile folder that only your user account can open, and a `config.json` that only your user account can read. A folder that already exists keeps its permissions.

The tool does not read a `.env` file in a profile folder. If a profile from an older release has only a `.env` file, write it as `config.json` with this command:

```bash
cja_auto_sdr --profile-import client-a ~/.cja/orgs/client-a/.env --profile-overwrite
```

### Profile Names

A profile name starts with a letter or a number. It holds only letters, numbers, dots, dashes and underscores, and it has at most 64 characters. For example, `client-a`, `prod_org` and `client-a.eu_west` are valid, and `.hidden` and `has spaces` are not.

An older release could create a folder whose name breaks these rules. The error `invalid_profile_name` then gives the command that renames the folder. The credential in it stays.

### Test a Profile

`--profile-test` signs in to Adobe and then asks CJA for the data views. It reports the two results separately, because the first can work while the second fails.

```bash
cja_auto_sdr --profile-test client-a
cja_auto_sdr --profile-test client-a --format json
```

The command exits with 0 when both steps pass, and with 1 otherwise. An empty list of data views passes, because a credential can be right and still see no data view.

The second step signs in again. When that sign-in fails, the step has the code `unreachable` or `product_check_failed`, and the message says that the second sign-in failed.

| Code | Step | Meaning and next step |
|------|------|-----------------------|
| `bad_client_id` | Sign-in | Adobe does not know the client ID. Copy it again |
| `bad_secret` | Sign-in | Adobe knows the client ID and rejected the secret. Copy the secret again, or create a new one |
| `scopes_rejected` | Sign-in | Adobe rejected one or more scopes. Copy the list from the Developer Console |
| `sign_in_failed` | Sign-in | Sign-in failed for another reason. The message holds the HTTP status and the text of Adobe. For HTTP 429 or a 5xx status, wait a few minutes and try again |
| `no_product_access` | Data views | CJA answered with HTTP 401 or 403. See [API Permission Errors](TROUBLESHOOTING.md#api-permission-errors) |
| `product_check_failed` | Data views | CJA answered, but the answer shows neither access nor missing access. Wait a few minutes and try again |
| `unreachable` | Both | No answer came from Adobe. See [Network Errors](TROUBLESHOOTING.md#network-errors) |

The JSON output has the live test shape of the Adobe credentials standard, version 1. `ok` is `null` for a step that did not run:

```json
{
  "schema": "adobe-credentials/v1/live-test",
  "tool": "cja_auto_sdr",
  "tool_version": "3.19.0",
  "product": "cja",
  "ok": false,
  "source": {"kind": "flag_profile", "name": "profile client-a"},
  "sign_in": {"ok": false, "code": "bad_secret", "message": "Adobe knows the client ID and rejected the secret. ..."},
  "product_access": {"ok": null, "code": null, "message": null}
}
```

### Run One Command for Several Organizations

This script needs [jq](https://jqlang.org/). It writes an SDR for each data view of three profiles:

```bash
#!/bin/bash
# generate_all_clients.sh

for profile in client-a client-b client-c; do
  echo "Processing $profile..."
  cja_auto_sdr --profile "$profile" --list-dataviews --format json \
    | jq -r '.dataViews[].id' \
    | xargs -I {} cja_auto_sdr --profile "$profile" {} \
        --output-dir "./reports/$profile/$(date +%Y%m%d)"
done
```

## Environment Variables

Set the four required fields in the environment of the run:

```bash
# macOS and Linux
export ORG_ID="ABC123DEF456@AdobeOrg"
export CLIENT_ID="your_client_id"
export SECRET="your_secret"
export SCOPES="your_scopes_from_developer_console"
```

```powershell
# Windows PowerShell
$env:ORG_ID = "ABC123DEF456@AdobeOrg"
$env:CLIENT_ID = "your_client_id"
$env:SECRET = "your_secret"
$env:SCOPES = "your_scopes_from_developer_console"
```

In the Windows Command Prompt, use `set ORG_ID=ABC123DEF456@AdobeOrg` and so on, without quotes.

These variables are settings and not part of the credential. The tool reads them from the environment only, and not from a `.env` file:

| Variable | Description | Default |
|----------|-------------|---------|
| `CJA_PROFILE` | Profile to use when neither `--profile` nor `--config-file` is given | None |
| `CJA_HOME` | Folder that holds the profiles, in `orgs/` | `~/.cja` |
| `LOG_LEVEL` | Log level: `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` | `INFO` |
| `LOG_FORMAT` | Log format: `text` or `json` | `text` |
| `OUTPUT_DIR` | Folder for the output files | Working folder |
| `PYTHON_DOTENV_DISABLED` | With the value `1`, the tool does not read `.env` | Not set |

The variables for the retry settings are in the [CLI Reference](CLI_REFERENCE.md#environment-variables). An option on the command line comes before the variable.

### Notion Integration Environment Variables

The tool reads these variables when it writes to Notion. The [Notion Setup Guide](NOTION_SETUP.md) explains how to get the values. They can also stand in `.env`, and the environment comes first.

| Variable | Description | Required |
|----------|-------------|----------|
| `NOTION_TOKEN` | Token of the Notion integration | For all Notion output |
| `NOTION_PARENT_PAGE_ID` | Notion page that holds the SDR pages and a new registry database | To publish SDR pages, and with `--notion-create-database` |
| `NOTION_DATABASE_ID` | Registry database. Without it, the tool writes no registry row. `--notion-database-id` comes first | No |
| `NOTION_DATABASE_TITLE` | Title of a new registry database. `--notion-database-title` comes first | No. The default is `CJA SDR Registry` |

### .env File Format

The tool reads a `.env` file in the working folder only. It does not look in parent folders.

```bash
# .env
ORG_ID=ABC123DEF456@AdobeOrg
CLIENT_ID=your_client_id
SECRET=your_secret
SCOPES=your_scopes_from_developer_console
```

- The file is a source of its own. The tool does not put its values into the environment.
- The names are in upper case. A name such as `org_id` is not read, and a warning names it.
- Each value is read as written. The tool does not fill in `${NAME}`.
- Apart from the credential, the tool takes only the [Notion variables](#notion-integration-environment-variables) from the file.

A checkout of the repository has a template in `.env.example`.

## config.json

```json
{
  "org_id": "ABC123DEF456@AdobeOrg",
  "client_id": "your_client_id",
  "secret": "your_secret",
  "scopes": "your_scopes_from_developer_console"
}
```

- `cja_auto_sdr --sample-config` writes a template with the name `config.sample.json`. Fill it in and rename it to `config.json`.
- The keys are in lower case. The tool ignores a key that it does not know. `cja_auto_sdr --show-config --log-level DEBUG` names each ignored key.
- For a file with another name or in another folder, use `--config-file /path/to/file.json`.

## Check the Configuration

| Command | Calls Adobe | What it does |
|---------|-------------|--------------|
| `--show-config` | No | Shows every source, the credential in use, and all problems |
| `--config-status` | No | Shows the source in use and its fields. With `--config-json`, it writes JSON |
| `--validate-config` | Yes | Checks Python, the packages, the credential, the connection to CJA and the output folder |
| `--profile-test NAME` | Yes | Tests one profile. See [Test a Profile](#test-a-profile) |

Each command exits with 0 when the result is good, and with 1 when it is not. No command shows the secret.

`--validate-config` also passes when the credential sees no data view. Read the line `Found N accessible data view(s)` in its output.

### Show Where the Credential Comes From

`--show-config` reports how the tool finds the credential:

```bash
cja_auto_sdr --show-config
cja_auto_sdr --profile client-a --show-config
cja_auto_sdr --show-config --format json
```

The report lists each source that holds a value, in the lookup order, with the path of its file. It says which source is used, and why the others are not. It also shows the client ID with its middle part hidden, whether the secret is set, the scopes, and any problems, notices and warnings.

With `--format json`, the output has the config check shape of the Adobe credentials standard, version 1:

```json
{
  "schema": "adobe-credentials/v1/config-check",
  "tool": "cja_auto_sdr",
  "tool_version": "3.19.0",
  "product": "cja",
  "ok": true,
  "profile": null,
  "source": {"kind": "dotenv", "name": ".env file", "path": "/work/.env"},
  "sources": [
    {
      "kind": "dotenv",
      "name": ".env file",
      "path": "/work/.env",
      "used": true,
      "fields": ["org_id", "client_id", "secret", "scopes"],
      "skipped": null
    },
    {
      "kind": "default_config",
      "name": "config file config.json",
      "path": "/work/config.json",
      "used": false,
      "fields": ["org_id", "client_id", "secret", "scopes"],
      "skipped": "lower_priority"
    }
  ],
  "credential": {
    "org_id": "ABC123DEF456@AdobeOrg",
    "client_id": "1234****cdef",
    "secret_set": true,
    "scopes": "openid,AdobeID",
    "sandbox": null
  },
  "problems": [],
  "notices": [
    {
      "code": "dotenv_and_config_differ",
      "message": "/work/.env and /work/config.json hold different credentials. This run uses the .env file, ..."
    }
  ],
  "warnings": []
}
```

The `kind` of a source is `flag_profile`, `flag_config`, `profile_variable`, `environment`, `dotenv` or `default_config`. The JSON of `--config-status --config-json` has another, older shape. Use `--show-config --format json` in new scripts.

## Notices, Warnings and Error Codes

The tool prints these lines on stderr, once per run. None of them shows a part of the secret.

**Errors** stop the run with exit code 1. Each line starts with `Error [code]: `, and the message of the command follows it:

| Code | Meaning |
|------|---------|
| `no_credential` | No source holds a credential field, or the file that you named holds none |
| `partial_source` | The first source with a field lacks other fields. The message names them |
| `file_unreadable` | A file does not exist, cannot be read, or does not hold one JSON object |
| `profile_and_config_both_given` | `--profile` and `--config-file` were both given |
| `profile_not_found` | The profile does not exist |
| `invalid_profile_name` | The name breaks the [rules for profile names](#profile-names) |

**Warnings** and the one **notice** do not change the result or the exit code:

| Code | Meaning |
|------|---------|
| `dotenv_and_config_differ` | Notice. `.env` and `config.json` hold different credentials, and the run uses `.env`. Keep only one of them |
| `file_readable_by_others` | Other users of the computer can read the credential file. Run `chmod 600` on it. The tool does not check this on Windows |
| `dotenv_name_not_read` | `.env` holds a credential name that is not in upper case |
| `dotenv_value_read_as_written` | A credential value in `.env` holds `${NAME}`, which the tool does not fill in |
| `dotenv_unreadable` | `.env` cannot be read, for example because it is not UTF-8. The lookup goes on to the next source |
| `upper_case_key` | A JSON file holds a key in upper case, for example `ORG_ID`. The key was not read |
| `profile_dotenv_not_read` | A profile folder holds a `.env` file beside `config.json`. Move the values that you need, and remove the file |

With `--log-format json` or `--agent-mode`, and in a discovery command with `--format json` or `--format csv`, each line is a JSON log record of the logger `cja_auto_sdr.credentials`. The record holds `kind` (`error`, `warning` or `notice`), `code` and `message`. For `partial_source` it also holds the field names in `missing`. `--log-level` does not hide these records.

## CI/CD and Docker

Give the credential to the job as environment variables from the secret store. This GitHub Actions step runs after a step that installs the tool:

```yaml
- name: Generate SDR
  env:
    ORG_ID: ${{ secrets.ADOBE_ORG_ID }}
    CLIENT_ID: ${{ secrets.ADOBE_CLIENT_ID }}
    SECRET: ${{ secrets.ADOBE_SECRET }}
    SCOPES: ${{ secrets.ADOBE_SCOPES }}
  run: cja_auto_sdr dv_12345 --output-dir ./reports --format excel
```

For a container, pass the four variables with `docker run -e ORG_ID -e CLIENT_ID -e SECRET -e SCOPES`. The project does not provide an image. Schedules and longer examples are in the [Batch Processing Guide](BATCH_PROCESSING_GUIDE.md).

## Logging

SDR commands write their log to the console and to a file in the folder `logs/` below the working folder. The name is `SDR_Generation_<data view ID>_<time>.log`, or `SDR_Batch_Generation_<time>.log` for a batch. The time is in UTC.

The log starts with lines that help in a support request:

```text
CJA SDR Generator version: 3.19.0
Python 3.14.0 on darwin
Dependencies: cjapy=0.3.2.post1, pandas=3.1.2, numpy=2.5.4, xlsxwriter=3.3.7, tqdm=4.70.2
Log level: INFO
Run mode: single
```

With `--log-format json`, each log line is one JSON object, for tools such as Splunk or CloudWatch. It holds `timestamp` (UTC), `level`, `logger`, `message`, `module`, `function`, `line`, `process`, `process_name`, `thread` and `thread_name`. An error can also have `exception`, and some records have further fields such as `data_view_id`.

The tool replaces passwords, client secrets, tokens, API keys and `Authorization` values in the log with `[REDACTED]`. This is always on, and it covers the text of errors too.

## Security

- Never commit `config.json` or `.env`. The `.gitignore` of this repository lists both, but a folder of your own needs its own entries.
- Do not type a secret into a command line, because the shell keeps it in its history.
- Give the credential a CJA product profile with only the access that it needs.
- If a secret was exposed, replace it at once:
  1. Open your project in the Adobe Developer Console, and then its **OAuth Server-to-Server** credential.
  2. Create a new client secret, and delete the old one.
  3. Put the new secret into your profile, file or secret store.
  4. Run `cja_auto_sdr --validate-config`.

## See Also

- [Quickstart Guide](QUICKSTART_GUIDE.md): create the credential and run the tool for the first time
- [Troubleshooting](TROUBLESHOOTING.md): error messages and their fixes
- [CLI Reference](CLI_REFERENCE.md): all options
- [Notion Setup Guide](NOTION_SETUP.md): connect the tool to Notion

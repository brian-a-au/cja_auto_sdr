# Configuration Guide

Complete reference for configuring CJA SDR Generator authentication and settings.

---

## Table of Contents

1. [Quick Start](#quick-start)
2. [Configuration Methods](#configuration-methods)
3. [config.json Reference](#configjson-reference)
4. [Environment Variables Reference](#environment-variables-reference)
5. [Profile Management](#profile-management) ← **Recommended for multiple organizations**
6. [OAuth Scopes Explained](#oauth-scopes-explained)
7. [Validation Rules](#validation-rules)
8. [Configuration Precedence](#configuration-precedence)
9. [Multi-Environment Setup](#multi-environment-setup)
10. [Security Best Practices](#security-best-practices)
11. [Troubleshooting](#troubleshooting)

---

## Quick Start

Choose your configuration method:

```
┌─────────────────────────────────────────────────────────────────┐
│                   Which method should I use?                     │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  Single organization, local development?                        │
│  ─────────────────────────────────────────                      │
│  → Use config.json (simplest setup)                             │
│                                                                  │
│  CI/CD, Docker, shared environments?                            │
│  ────────────────────────────────────                           │
│  → Use environment variables (more secure)                      │
│                                                                  │
│  Multiple organizations? (agencies, multi-client, regional)     │
│  ────────────────────────────────────────────────────────────   │
│  → Use PROFILES - see Profile Management section                │
│    $ cja_auto_sdr --profile client-a --list-dataviews           │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### Minimum Required Configuration

Authentication requires these four values. The local credential validator only
warns when scopes are missing, so a successful preflight does not establish that
the Adobe OAuth configuration is complete:

| Field | Where to Find It |
|-------|------------------|
| **Organization ID** | Developer Console → Project → Credentials → Organization ID |
| **Client ID** | Developer Console → Project → Credentials → Client ID |
| **Client Secret** | Developer Console → Project → Credentials → Client Secret |
| **Scopes** | Developer Console → Project → Credentials → Scopes (copy the value configured for your project) |

---

## Configuration Methods

There are three main ways to configure credentials:

| Method | Best For | Multiple Orgs |
|--------|----------|---------------|
| **config.json** | Single org, simple local development | No |
| **Environment Variables** | CI/CD, containers, automation | Via separate configs |
| **Profiles** | Agencies, consultants, multi-org enterprises | **Recommended** |

### Method 1: config.json File

Create a `config.json` file in your working directory:

```json
{
  "org_id": "ABC123DEF456@AdobeOrg",
  "client_id": "1234567890abcdef1234567890abcdef",
  "secret": "p8e-XXX...",
  "scopes": "your_scopes_from_developer_console"
}
```

**Pros:**
- Simple to set up
- Easy to version control (with `.gitignore`)
- Portable across terminals

**Cons:**
- Risk of accidental commit to version control
- Single environment only

### Method 2: Environment Variables

Set variables in your shell or `.env` file:

```bash
export ORG_ID="ABC123DEF456@AdobeOrg"
export CLIENT_ID="1234567890abcdef1234567890abcdef"
export SECRET="p8e-XXX..."
export SCOPES="your_scopes_from_developer_console"
```

Or create a `.env` file in the working folder. The tool reads it as a source of its own, after the environment variables. It does not put the values of the file into the environment. See [.env File Format](#env-file-format).

```bash
# .env file
ORG_ID=ABC123DEF456@AdobeOrg
CLIENT_ID=1234567890abcdef1234567890abcdef
SECRET=p8e-XXX...
SCOPES=your_scopes_from_developer_console
```

**Pros:**
- Never accidentally committed (`.env` is gitignored)
- Easy to switch between environments
- Standard practice for CI/CD
- Secrets stay out of files

**Cons:**
- Slightly more setup
- Terminal-session specific (unless using `.env`)

### Method 3: Profiles (Recommended for Multiple Organizations)

If you work with multiple Adobe Organizations, profiles are the recommended approach. Each profile is a named folder under `~/.cja/orgs/` that holds a `config.json` file. You choose a profile with `--profile` or with the `CJA_PROFILE` environment variable.

```bash
# Create a profile interactively
cja_auto_sdr --profile-add client-a

# Use a profile
cja_auto_sdr --profile client-a --list-dataviews

# Or set as default
export CJA_PROFILE=client-a
cja_auto_sdr --list-dataviews
```

See [Profile Management](#profile-management) for full documentation

---

## config.json Reference

### Complete Field Reference

```json
{
  "org_id": "ABC123DEF456@AdobeOrg",
  "client_id": "1234567890abcdef1234567890abcdef",
  "secret": "p8e-XXX...",
  "scopes": "your_scopes_from_developer_console"
}
```

### Field Details

| Field | Required | Type | Description |
|-------|----------|------|-------------|
| `org_id` | **Yes** | string | Adobe Organization ID. Must end with `@AdobeOrg`. |
| `client_id` | **Yes** | string | OAuth Client ID from Developer Console. Typically 32 characters. |
| `secret` | **Yes** | string | Client Secret from Developer Console. Keep confidential. |
| `scopes` | **Yes** | string | OAuth scopes for API access. Comma or space-separated. |
| `sandbox` | No | string | Reserved for future use. Not currently utilized by cjapy or the CJA API. |

> **Note on scopes:** `scopes` is required for authentication. The local credential validator currently warns rather than rejects when it is missing, so treat that warning as an incomplete credential configuration.

### Example with All Fields

```json
{
  "org_id": "ABC123DEF456789@AdobeOrg",
  "client_id": "1234567890abcdef1234567890abcdef",
  "secret": "p8e-XXXXXXXXXXXXXXXXXXXXXXXXXXXX",
  "scopes": "your_scopes_from_developer_console"
}
```

> **Note:** The `sandbox` field is reserved for future use. The CJA API (`cja.adobe.io`) does not use the `x-sandbox-name` header that other AEP APIs use—CJA resources are scoped at the organization level.

### Generate a Template

Generate a sample config file:

```bash
cja_auto_sdr --sample-config
# Creates: config.sample.json
```

---

## Environment Variables Reference

### Variable Mapping

| Environment Variable | Maps To | Required |
|---------------------|---------|----------|
| `ORG_ID` | `org_id` | **Yes** |
| `CLIENT_ID` | `client_id` | **Yes** |
| `SECRET` | `secret` | **Yes** |
| `SCOPES` | `scopes` | **Yes** |
| `SANDBOX` | `sandbox` | No |

> **Note on scopes:** `SCOPES` is required for authentication even though the local validator warns instead of rejecting when it is missing. Use the value configured for your Adobe project. See [OAuth Scopes Explained](#oauth-scopes-explained).

### Additional Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `LOG_LEVEL` | Logging verbosity: DEBUG, INFO, WARNING, ERROR | INFO |
| `LOG_FORMAT` | Log output format: `text` (human-readable) or `json` (structured) | text |
| `OUTPUT_DIR` | Default output directory for generated files | Current directory |

Set these variables in the environment. A `.env` file does not set them.

### Notion Integration Environment Variables

These variables are used when publishing SDRs to Notion (`--format notion`, `--push-to-notion`, or `--notion-create-database`).

> **New to Notion?** See the [Notion Setup Guide](NOTION_SETUP.md) for step-by-step instructions on creating the integration, sharing the parent page, and bootstrapping the registry database.

| Variable | Description | Required |
|----------|-------------|----------|
| `NOTION_TOKEN` | Notion integration token (starts with `ntn_` for newer integrations, or `secret_` for older ones) | **Yes** (for any Notion output) |
| `NOTION_PARENT_PAGE_ID` | ID of the Notion page under which SDR detail pages are created. Also used as the parent when bootstrapping a new registry database with `--notion-create-database` | Required for detail-page publishing and database creation; not needed for org-report catalog output to an existing database |
| `NOTION_DATABASE_ID` | ID of an existing "CJA SDR Registry" database. When set, a per-data-view SDR publish upserts a row with the fetched counts and Data Quality; org-report catalog mode writes only the fields available from its summary. Unset = no row is written by per-data-view `--format notion` runs (v3.7.0 behavior preserved). Can also be supplied via `--notion-database-id` | No |
| `NOTION_DATABASE_TITLE` | Title for a database created by `--notion-create-database` (default: "CJA SDR Registry"). Overridden by `--notion-database-title`. Applies only when a new database is created; ignored when attaching an existing one | No |

> **Bootstrapping `NOTION_DATABASE_ID`:** Add `--notion-create-database` to your first publish run — `cja_auto_sdr <data_view_id> --format notion --notion-create-database` (it needs a data view and `--format notion`; it is not a standalone command). It creates a new "CJA SDR Registry" database under `NOTION_PARENT_PAGE_ID`, publishes that data view, and prints the new database ID. Copy that value into your environment or `.env` file as `NOTION_DATABASE_ID`, then use it on subsequent runs.
>
> **Unset behavior:** If `NOTION_DATABASE_ID` is not set (and `--notion-database-id` is not passed), `--format notion` runs exactly as in v3.7.0 — the SDR detail page is created or updated, but no registry row is written.
>
> **Schema drift (v3.10.0):** If the tool adds new registry properties in a later version and your database is missing those columns, run `cja_auto_sdr --notion-repair-database` to add them (add-only — never removes existing properties or rows). Use `--dry-run` to preview first. Run `cja_auto_sdr --notion-print-database-schema` to see the full canonical schema without credentials.

### Setting Environment Variables

**macOS/Linux (current session):**
```bash
export ORG_ID="ABC123DEF456@AdobeOrg"
export CLIENT_ID="your_client_id"
export SECRET="your_secret"
export SCOPES="your_scopes_from_developer_console"
```

**macOS/Linux (persistent - add to ~/.bashrc or ~/.zshrc):**
```bash
echo 'export ORG_ID="ABC123DEF456@AdobeOrg"' >> ~/.zshrc
source ~/.zshrc
```

**Windows PowerShell (current session):**
```powershell
$env:ORG_ID = "ABC123DEF456@AdobeOrg"
$env:CLIENT_ID = "your_client_id"
$env:SECRET = "your_secret"
$env:SCOPES = "your_scopes_from_developer_console"
```

**Windows Command Prompt:**
```cmd
set ORG_ID=ABC123DEF456@AdobeOrg
set CLIENT_ID=your_client_id
set SECRET=your_secret
```

### .env File Format

Create a `.env` file in your project directory:

```bash
# Adobe OAuth Server-to-Server Authentication
ORG_ID=ABC123DEF456@AdobeOrg
CLIENT_ID=1234567890abcdef1234567890abcdef
SECRET=p8e-XXXXXXXXXXXXXXXXXXXXXXXXXXXX
SCOPES=your_scopes_from_developer_console

# Optional
# SANDBOX=dev
```

The tool reads `.env` like this:

- It reads `.env` in the working folder only. It does not look in parent folders.
- The file is a source of its own. It comes after the environment variables and before the default `config.json`. See [Configuration Precedence](#configuration-precedence).
- The tool does not put the values of the file into the environment. A variable that is set in the environment comes first.
- The tool reads only the names in upper case, e.g., `ORG_ID`. A credential name in another case, e.g., `org_id`, is not read, and the warning `dotenv_name_not_read` names it.
- The tool reads each value as written. It does not fill in `${NAME}`. A credential value that holds `${` gives the warning `dotenv_value_read_as_written`.
- The file cannot set `CJA_PROFILE`, `LOG_LEVEL`, `LOG_FORMAT`, `OUTPUT_DIR` or the retry settings. Set these in the environment.
- The Notion variables are the only other names that the tool takes from the file. See [Notion Integration Environment Variables](#notion-integration-environment-variables).

To stop the tool from reading `.env`, set `PYTHON_DOTENV_DISABLED=1`. The tool then does not read the file, and `--show-config` does not list it.

---

## OAuth Scopes Explained

OAuth scopes control which APIs your integration can access. The required scopes vary based on your Adobe Developer Console project configuration.

**To find your scopes:**

1. Go to [Adobe Developer Console](https://developer.adobe.com/console/)
2. Open your project
3. Navigate to **Credentials** → **OAuth Server-to-Server**
4. Copy the scopes listed under **Scopes**

For more information on OAuth authentication, see the [Adobe Developer Authentication Guide](https://developer.adobe.com/developer-console/docs/guides/authentication/).

---

## Validation Rules

The tool validates your configuration before connecting to the API. Understanding these rules helps you fix issues quickly.

### org_id Validation

| Rule | Valid Example | Invalid Example |
|------|---------------|-----------------|
| Must end with `@AdobeOrg` | `ABC123@AdobeOrg` | `ABC123@adobe.com` |
| Cannot be empty before `@` | `ABC123@AdobeOrg` | `@AdobeOrg` |
| Case-sensitive suffix | `ABC123@AdobeOrg` | `ABC123@adobeorg` |

**Common Mistakes:**
```
# Wrong suffix
ABC123@adobe.com     → Should be: ABC123@AdobeOrg
ABC123@AdobeOrg.com  → Should be: ABC123@AdobeOrg

# Missing suffix
ABC123               → Should be: ABC123@AdobeOrg
```

### client_id Validation

| Rule | Description |
|------|-------------|
| Minimum length | Must be at least 16 characters |
| Typical format | 32 hexadecimal characters |

**Example:**
```
Valid:   1234567890abcdef1234567890abcdef (32 chars)
Invalid: abc123 (too short)
```

### secret Validation

| Rule | Description |
|------|-------------|
| Minimum length | Must be at least 16 characters |
| Cannot be empty | Must contain actual secret value |

### scopes Validation

| Rule | Description |
|------|-------------|
| Authentication requirement | Provide the OAuth scope string from your Adobe Developer Console project; the local validator warns if it is missing but does not reject the configuration |
| Separator | Comma or space-separated |

### Checking and Validating Configuration

There are three commands for checking your configuration:

| Command | API Call | Best For |
|---------|----------|----------|
| `--show-config` | No | Shows every source that holds a value, the path of each file, the credential in use, and any notices. See [Show Where the Credential Comes From](#show-where-the-credential-comes-from) |
| `--config-status` | No | Quick troubleshooting—shows configuration source, fields, and masked credentials |
| `--validate-config` | Yes | Full validation—runs 5 checks: environment, dependencies, credentials, API connectivity, and output permissions |

```bash
# Quick check: Show configuration status without API call (fast)
cja_auto_sdr --config-status

# Full validation: Test config and API connectivity
cja_auto_sdr --validate-config

# Validate with specific config file
cja_auto_sdr --config-file /path/to/config.json --validate-config

# Dry run (validates and shows what would happen)
cja_auto_sdr dv_12345 --dry-run
```

**`--validate-config` runs 5 steps:**

```text
[1/5] Checking environment... Python 3.14.2, darwin
[2/5] Checking dependencies... core: cjapy, pandas, numpy, xlsxwriter, tqdm, python-dotenv; optional: scipy, argcomplete
[3/5] Checking credentials... Credential found in: Profile: default
[4/5] Testing API connectivity... authenticated as user@example.com
[5/5] Checking output permissions... output directory writable
✔ All checks passed
```

**When to use each:**
- Use `--config-status` first for quick troubleshooting (no network required)
- Use `--validate-config` for full validation—checks environment, dependencies, credentials, API connectivity, and output permissions

### Show Where the Credential Comes From

`--show-config` reports how the tool would find the credential. It makes no API call.

```bash
cja_auto_sdr --show-config
cja_auto_sdr --show-config --format json
cja_auto_sdr --profile client-a --show-config
```

The report holds these things:

- Every source that holds a value, highest first. A file is shown with its path. A profile is shown with the path of its `config.json`.
- A partial source, with the names of the missing fields. The lookup stops at a partial source, so the sources below it are listed as not used.
- The profile, when one is used.
- The client ID as its first 4 characters, `****`, and its last 4 characters.
- Whether the secret is set. No character of the secret is shown.
- The scopes, exactly as you gave them.
- Any problems, e.g., a missing field.
- Any notices and warnings.

The command exits 0 when the credential is ready to use, and 1 when it is not.

A file that the lookup reads and cannot use is the problem `file_unreadable`. This covers these files:

- A `--config-file` or `--config` file that does not exist.
- A config file that is not valid JSON, or that does not hold one JSON object.
- A profile's `config.json` that is not valid JSON, or that does not hold one JSON object.

The message names the file and the problem. The lookup stops there and does not go on to a lower source. `--profile-test` reports the same code for such a profile. Other commands stop with an error that names the file and the problem. A default `config.json` that does not exist is not a problem of its own. When no source gives a credential, the problem is `no_credential`.

With `--format json`, the output has the config check shape of the Adobe credentials standard, version 1:

```json
{
  "schema": "adobe-credentials/v1/config-check",
  "tool": "cja_auto_sdr",
  "tool_version": "3.18.0",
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

The `kind` of a source is one of `flag_profile`, `profile_variable`, `environment`, `dotenv`, `flag_config` and `default_config`. `--config-status` and `--config-status --config-json` keep the output of earlier releases, so a script that reads them needs no change. That output does not have the config check shape of the standard. For example, the JSON of `--config-json` reports the secret as an object with `value` and `set`, not as `secret_set`. Use `--show-config --format json` for the standard shape. `--config-status --format json` prints the text output.

### Notices and Warnings

A notice is one line on stderr. A notice never changes the result of the run, the exit code, or stdout. Each notice is printed once per run. The tool prints one notice:

| Notice | When it is printed |
|--------|--------------------|
| `dotenv_and_config_differ` | The `.env` file in the working folder gives the credential, and the default `config.json` holds a complete credential that is different. The run uses the `.env` file. Keep the credential in one of the two files |

`--show-config` lists the notice in its report and does not print it on stderr.

A warning is also one line on stderr. `file_readable_by_others` is a code of the Adobe credentials standard:

| Warning | When it is printed |
|---------|--------------------|
| `file_readable_by_others` | The group or other users can read a credential file that the tool reads. Run `chmod 600` on the file. The check is skipped on Windows |

The tool also prints these warnings. Their codes belong to this tool and are not codes of the standard. aa_auto_sdr uses the same codes for its `.env` warnings:

| Warning | When it is printed |
|---------|--------------------|
| `dotenv_name_not_read` | The `.env` file sets a credential name that is not in upper case, e.g., `org_id`. The tool does not read that name. The warning names the names as written and the file. It never shows a value |
| `dotenv_value_read_as_written` | A credential value in the `.env` file holds `${NAME}`. The tool reads the value as written and does not fill in the variable. The warning names the variables and the file. It never shows a value |
| `dotenv_unreadable` | The `.env` file cannot be read, e.g., it is not valid UTF-8. The tool skips the file and goes on to the next source |
| `upper_case_key` | A JSON file holds a credential key in upper case, e.g., `ORG_ID`. File keys are lower case, so the key was not read |
| `profile_dotenv_not_read` | A profile folder holds a `.env` file beside `config.json`. A profile is read from `config.json` only, so the `.env` file is not read. The warning names the names in the file and no value. Move any value that you need into `config.json`, and then remove the `.env` file |

When the lookup stops with an error, the tool prints one line on stderr that starts with `Error [code]: `, e.g., `Error [partial_source]: The credential in the environment variables is missing: SECRET.` The code is an error code of the standard, e.g., `partial_source`, `no_credential` or `file_unreadable`. The line is printed once per run, and it never shows any part of the secret. A program that runs the tool and hides its stderr can pass these lines through by their fixed start. The usual error message of the command follows the line.

With `--log-format json`, which `--agent-mode` sets, a notice, a warning or an error line is a JSON log record on stderr, not a plain text line. The logger is `cja_auto_sdr.credentials`. The text is in `message`, the code is in `code`, and `kind` is `notice`, `warning` or `error`. An error record has the level `ERROR` and the others have the level `WARNING`. An error record for a partial source also has the missing fields in `missing`. `--log-level` does not hide these records. A discovery command with `--format json` or `--format csv` writes these lines as JSON records too, so that its stderr holds only JSON.

A key that the tool does not know is ignored. With `--log-level DEBUG`, one log line names each such key. `--show-config --log-level DEBUG` prints these lines on stderr. The discovery commands and the profile commands do not print debug lines.

---

## Configuration Precedence

The tool looks for the credential in this order, highest first. This is the order of rule L3.1 of the Adobe credentials standard:

```
┌─────────────────────────────────────────────────────────────────┐
│                     Configuration Precedence                    │
│                       (highest to lowest)                       │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  1. --profile NAME, or --config-file PATH                       │
│     Giving both is an error.                                    │
│                                                                 │
│  2. CJA_PROFILE (a profile named by the environment variable)   │
│                                                                 │
│  3. Environment variables (ORG_ID, CLIENT_ID, SECRET, SCOPES)   │
│                                                                 │
│  4. .env file in the working folder                             │
│                                                                 │
│  5. config.json in the working folder (default)                 │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

The lookup follows these rules:

- The first source that holds any of the four fields gives the credential. The tool does not read the sources below it.
- One source gives all four fields, `org_id`, `client_id`, `secret` and `scopes`. The tool never takes some fields from one source and the rest from another.
- A source that holds some of the four fields and lacks others is a partial source. The run stops with the error `partial_source`, which names the missing fields. The tool does not go on to a lower source. `scopes` counts as a required field.
- A file that the lookup reads and cannot use stops the run with the error `file_unreadable`. This covers a `--config-file` that does not exist.
- When no source holds a field, the error is `no_credential`.

Run `cja_auto_sdr --show-config` to see every source, which one gives the credential, and why.

**Practical Example:**

```bash
# config.json has ORG_ID=ABC@AdobeOrg
# Environment has ORG_ID, CLIENT_ID, SECRET and SCOPES, with ORG_ID=XYZ@AdobeOrg

cja_auto_sdr --list-dataviews
# Uses: XYZ@AdobeOrg (the environment variables come before config.json)
```

### Checking Active Configuration

See which configuration source is being used:

```bash
# Quick check without API call
cja_auto_sdr --config-status
# Shows: configuration source, all fields (masked), and validation status

# Or with debug logging during a command
cja_auto_sdr --list-dataviews --log-level DEBUG
# Output includes credential source details, such as
# "Using credentials from environment variables" or "Using credentials from config.json"
```

---

## Profile Management

> **This is the recommended approach for managing multiple Adobe Organizations.** Whether you're an agency managing client accounts, an enterprise with regional organizations, or a consultant working with multiple clients, profiles provide a clean, built-in solution.

Profiles provide a built-in way to manage credentials for multiple Adobe Organizations. Each profile is a named directory containing credentials that can be activated via CLI or environment variable.

### Profile Directory Structure

Profiles are stored in your **user home directory** (not the project directory):

```text
~/.cja/orgs/
├── client-a/
│   └── config.json     # JSON credentials
├── client-b/
│   └── config.json
└── internal/
    └── config.json
```

A profile is its `config.json` file. The tool does not read a `.env` file in a profile folder. See [What a Profile Holds](#what-a-profile-holds).

**Expanded paths by platform:**

| Platform | Path |
|----------|------|
| macOS | `/Users/username/.cja/orgs/` |
| Linux | `/home/username/.cja/orgs/` |
| Windows | `C:\Users\username\.cja\orgs\` |

> **Why the home directory?** Credentials are user-specific (not project-specific), can be shared across multiple projects, and storing them outside project directories prevents accidental commits to version control.

**Custom location:** Set `CJA_HOME` to override the default `~/.cja` directory:

```bash
# macOS/Linux
export CJA_HOME=/custom/path
# Profiles will be at: /custom/path/orgs/
```

```powershell
# Windows PowerShell (current session)
$env:CJA_HOME = "C:\custom\path"

# Windows Command Prompt
set CJA_HOME=C:\custom\path
```

### Creating Profiles

**Interactive creation:**

```bash
cja_auto_sdr --profile-add client-a
# Prompts for: Organization ID, Client ID, Secret, Scopes
```

**Manual creation:**

```bash
mkdir -p ~/.cja/orgs/client-a
cat > ~/.cja/orgs/client-a/config.json << 'EOF'
{
  "org_id": "YOUR_ORG_ID@AdobeOrg",
  "client_id": "YOUR_CLIENT_ID",
  "secret": "YOUR_SECRET",
  "scopes": "your_scopes_from_developer_console"
}
EOF
chmod 600 ~/.cja/orgs/client-a/config.json
```

### Using Profiles

**CLI flag (highest priority):**

```bash
cja_auto_sdr --profile client-a --list-dataviews
cja_auto_sdr -p client-a "My Data View" --format excel
```

**Environment variable.** Set `CJA_PROFILE` in the environment. A `.env` file cannot set it.

```bash
export CJA_PROFILE=client-a
cja_auto_sdr --list-dataviews
```

**In batch scripts:**

```bash
CJA_PROFILE=client-a cja_auto_sdr --list-dataviews
CJA_PROFILE=client-b cja_auto_sdr --list-dataviews
```

### Managing Profiles

| Command | Description |
|---------|-------------|
| `--profile-list` | List all available profiles |
| `--profile-add NAME` | Create a new profile interactively |
| `--profile-show NAME` | Show profile configuration. The secret is shown as `****` and the client ID as its first 4 and last 4 characters |
| `--profile-test NAME` | Test a profile against Adobe. Reports sign-in and the data views call separately |
| `--profile-import NAME FILE` | Import profile non-interactively from JSON/.env file (or profile directory) |
| `--profile-overwrite` | With `--profile-import`, allow replacing an existing profile |

**Examples:**

```bash
# List all profiles
cja_auto_sdr --profile-list

# Show profile details (secrets masked)
cja_auto_sdr --profile-show client-a

# Test a profile: sign-in first, then the data views call
cja_auto_sdr --profile-test client-a
cja_auto_sdr --profile-test client-a --format json

# Import profile credentials from file (non-interactive)
cja_auto_sdr --profile-import client-b ./client-b.env
cja_auto_sdr --profile-import client-b ./client-b.json --profile-overwrite
```

### Testing a Profile

`--profile-test NAME` reports two results separately, because one can pass while the other fails:

- **Sign-in.** The tool asks Adobe's sign-in service for a token.
- **Product access.** The tool makes one `getDataViews` call. This step runs only when sign-in worked. An empty list of data views passes, because a credential with access can see no data views.

A failed result has one of these codes:

| Code | Result | Meaning |
|------|--------|---------|
| `bad_client_id` | Sign-in | Adobe does not know the client ID |
| `bad_secret` | Sign-in | Adobe knows the client ID and rejected the secret |
| `scopes_rejected` | Sign-in | Adobe rejected one or more scopes |
| `sign_in_failed` | Sign-in | Sign-in failed for another reason. The message names the HTTP status and holds Adobe's own text, cut to 200 characters. HTTP 429 and a 5xx status are always this code, and the message then says that the cause can be at Adobe, so you can wait a few minutes and try again |
| `no_product_access` | Product access | Customer Journey Analytics answered HTTP 401 or 403, so the credential cannot reach it. Add the Customer Journey Analytics API and the Adobe Experience Platform API to the credential, and add its technical account to a CJA product profile |
| `product_check_failed` | Product access | Customer Journey Analytics answered, but the answer shows neither access nor missing access. This is HTTP 429 or a 5xx status that is still there after the retries, another 4xx status, or an answer that the tool cannot read. The message names the HTTP status, or says that the tool could not read the answer. Wait a few minutes and try again |
| `unreachable` | Either | No answer came, e.g., the connection failed. At sign-in, it also means that the answer did not come from Adobe |

With `--format json`, the output has the live test shape of the Adobe credentials standard, version 1:

```json
{
  "schema": "adobe-credentials/v1/live-test",
  "tool": "cja_auto_sdr",
  "tool_version": "3.18.0",
  "product": "cja",
  "ok": false,
  "source": {"kind": "flag_profile", "name": "profile client-a"},
  "sign_in": {"ok": false, "code": "bad_secret", "message": "Adobe knows the client ID and rejected the secret. ..."},
  "product_access": {"ok": null, "code": null, "message": null}
}
```

`ok` is `null` for a step that did not run. The command exits 0 when both steps pass, and 1 when one does not.

For the data views call, cjapy asks Adobe's sign-in service for a token of its own. When that second sign-in fails, the product access step fails with one of these codes:

- `unreachable` when no answer came.
- `product_check_failed` for any other answer. cjapy does not give the HTTP status of the answer, so this also covers an answer that the sign-in step would report as `unreachable`, e.g., HTTP 200 with no token.

The message says that the tool could not sign in again, and it gives Adobe's answer. A failed second sign-in does not mean that access to the product is missing, because the first sign-in worked.

A message that the tool takes from Adobe, at sign-in or in the data views call, is cut to 200 characters. The tool removes the secret and the full client ID first, so no part of the secret is left at the cut. The words of the tool around Adobe's text do not count toward the limit.

### What a Profile Holds

A profile is read from its `config.json` file only. The file holds all four fields, `org_id`, `client_id`, `secret` and `scopes`. A profile that lacks one of them stops the run with the error `partial_source`.

The tool does not read a `.env` file in a profile folder:

- A `.env` file beside `config.json` gives the warning `profile_dotenv_not_read`. Move any value that you need into `config.json`, and then remove the `.env` file.
- A profile folder with a `.env` file and no `config.json` is an error. The error gives the command that writes the `.env` file as `config.json`, e.g., `cja_auto_sdr --profile-import client-a ~/.cja/orgs/client-a/.env --profile-overwrite`.

### Environment Variables for Profiles

| Variable | Description |
|----------|-------------|
| `CJA_PROFILE` | Default profile. `--profile` and `--config-file` come before it. Set it in the environment, because a `.env` file cannot set it |
| `CJA_HOME` | Override default `~/.cja` directory |

### Profile Naming Rules

Profile names must:
- Start with a letter or number
- Contain only letters, numbers, dots (`.`), dashes (`-`), and underscores (`_`)
- Be 64 characters or less

**Valid names:** `client-a`, `prod_org`, `acme2024`, `my_client`, `client-a.eu_west`
**Invalid names:** `-invalid`, `.hidden`, `has spaces`, `special@chars`

An older release could make a profile folder whose name breaks these rules. The tool does not read such a folder. When you name it with `--profile`, `CJA_PROFILE` or a profile command, the error `invalid_profile_name` gives a new name that keeps the rules and the command that renames the folder, e.g., `mv "~/.cja/orgs/has spaces" "~/.cja/orgs/has-spaces"` with the full paths. Renaming the folder keeps the credential.

The tool creates a new profile folder with mode 0700 and writes `config.json` with mode 0600, so only your user account can read them. A folder that already exists keeps its mode.

### Changes in Release 3.15.0

Release 3.15.0 applies Level 3 of the Adobe credentials standard. It can change which credential the tool uses. Check your setup with `cja_auto_sdr --show-config` after you upgrade. These are the changes:

- `--config-file` comes before `CJA_PROFILE` and the environment variables. Before 3.15.0, the environment variables came first.
- `--profile` and `--config-file` together are an error. Before 3.15.0, the profile was used.
- A partial source stops the run with `partial_source`. Before 3.15.0, a partial set of environment variables was skipped, and the tool read the config file.
- A source without `scopes` is a partial source.
- The tool reads `.env` in the working folder only, as a source of its own. It does not put the values into the environment. Before 3.15.0, the tool also looked in parent folders and loaded the file into the environment.
- `.env` cannot set `CJA_PROFILE`, `LOG_LEVEL`, `LOG_FORMAT`, `OUTPUT_DIR` or the retry settings. Set them in the environment.
- The tool reads a value in `.env` as written. It does not fill in `${NAME}`.
- The tool reads only upper case names in `.env`.
- A profile is its `config.json` only. To keep a profile that has only a `.env` file, run `cja_auto_sdr --profile-import NAME ~/.cja/orgs/NAME/.env --profile-overwrite`.
- A damaged profile `config.json` stops the run with `file_unreadable`, also when the folder has a `.env` file.

`--config-status` and `--config-status --config-json` keep the output shape of earlier releases. They now report the source that the new lookup uses.

---

## Multi-Environment Setup

This section covers managing configurations for multiple Adobe Organizations and deployment scenarios.

> **Recommended Approach:** For most multi-organization use cases, use the built-in **Profile Management** feature described above. Profiles provide a clean, built-in way to manage and switch between organizations without manual shell scripts or symlinks.
>
> The techniques below are provided for advanced scenarios, legacy setups, or cases where profiles don't fit your workflow.

### Understanding Adobe CJA Architecture

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                     Adobe CJA Organization Structure                        │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  Adobe Organization (@AdobeOrg)                                             │
│  ──────────────────────────────                                             │
│  The top-level container for all Adobe resources. Each org has its own:    │
│  • Users and permissions                                                    │
│  • Product licenses and entitlements                                        │
│  • CJA connections, data views, and projects                               │
│  • API credentials (Developer Console projects)                             │
│                                                                              │
│  Key Points:                                                                │
│  • API credential access is controlled by assigned product profiles        │
│  • Multiple data views can exist within a single org                       │
│  • Product profiles can restrict which data views a credential can access  │
│  • For complete data isolation, separate Adobe Organizations are used      │
│                                                                              │
│  Note: Unlike some AEP APIs, the CJA API (cja.adobe.io) does not use the  │
│  x-sandbox-name header. CJA resources are scoped to the organization.      │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Common Multi-Org Scenarios

| Scenario | Description | Recommended Solution |
|----------|-------------|---------------------|
| **Agency Model** | Managing multiple client organizations, each with separate credentials | Use **Profiles** |
| **Regional Separation** | Enterprise with distinct orgs per region (NA, EMEA, APAC) for data residency | Use **Profiles** |
| **Business Unit Isolation** | Separate orgs for divisions, brands, or subsidiaries | Use **Profiles** |
| **Dev/Staging/Prod Separation** | Separate orgs provisioned for each environment | Use **Profiles** |

**Quick start for these scenarios:**

```bash
# Create profiles for each organization
cja_auto_sdr --profile-add client-a
cja_auto_sdr --profile-add client-b
cja_auto_sdr --profile-add internal

# Switch between organizations easily
cja_auto_sdr --profile client-a --list-dataviews
cja_auto_sdr --profile client-b --list-dataviews

# Or set a default
export CJA_PROFILE=client-a
```

> **Note:** The CJA API does not currently support the AEP sandbox model (`x-sandbox-name` header). All CJA resources (connections, data views, projects) are scoped to the organization level. For environment or data isolation, you need separate Adobe Organizations with distinct API credentials. The `sandbox` field in this tool's configuration is reserved for potential future use but is not currently utilized.

---

### CI/CD Pipeline Configuration

For CI/CD pipelines, use environment variables to pass credentials securely:

**GitHub Actions example:**

```yaml
name: Generate SDR Reports

on:
  schedule:
    - cron: '0 6 * * 1'  # Weekly on Monday
  workflow_dispatch:

jobs:
  generate-sdr:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: '3.14'
      - run: pip install uv && uv sync
      - name: Generate SDR
        env:
          ORG_ID: ${{ secrets.ADOBE_ORG_ID }}
          CLIENT_ID: ${{ secrets.ADOBE_CLIENT_ID }}
          SECRET: ${{ secrets.ADOBE_SECRET }}
          SCOPES: ${{ secrets.ADOBE_SCOPES }}
        run: cja_auto_sdr "Production Data View" --output-dir ./reports --format excel
      - uses: actions/upload-artifact@v7
        with:
          name: sdr-reports
          path: ./reports/
```

**Docker example:**

```bash
# Pass environment variables at runtime
docker run -e ORG_ID -e CLIENT_ID -e SECRET -e SCOPES \
  cja_auto_sdr "My Data View" --format excel

# Or use an env file
docker run --env-file .env.production \
  cja_auto_sdr "My Data View" --format excel
```

---

## Security Best Practices

### Do

- **Use environment variables** for production and CI/CD
- **Add config.json to .gitignore** (already done by default)
- **Use .env files** for local development (already gitignored)
- **Rotate secrets** periodically in Adobe Developer Console
- **Limit API scope** to only what's needed

### Automatic Log Redaction

All log output is automatically filtered through a sensitive data redaction layer. The following values are replaced with `[REDACTED]` before they reach any log handler or file:

- API keys, client secrets, access tokens, and refresh tokens
- Bearer authorization headers (scheme preserved: `Bearer [REDACTED]`)
- Password fields (`password`, `passwd`, `pwd`)
- Both `snake_case` and `camelCase` field names (e.g. `client_secret` and `clientSecret`)
- Exception messages and stack traces containing any of the above

Redaction is always active — no configuration is required to enable it.

### Don't

- **Never commit secrets** to version control
- **Never share config.json** files via email/chat
- **Never log secrets** (the tool redacts them automatically)
- **Never use production credentials** for development
- **Never store secrets** in command history

### Checking for Exposed Secrets

Before committing, verify no secrets are staged:

```bash
# Check if config.json is tracked
git status | grep config.json

# Search for potential secrets in staged files
git diff --cached | grep -i "secret\|client_id\|org_id"
```

### Revoking Compromised Credentials

If credentials are exposed:

1. Go to [Adobe Developer Console](https://developer.adobe.com/console)
2. Open your project
3. Navigate to Credentials
4. Generate new Client Secret (old one becomes invalid immediately)
5. Update your config.json or environment variables

---

## Troubleshooting

### Common Errors and Solutions

#### "Config file not found"

```text
Error: Config file not found: config.json
```

**Solutions:**

1. Create config.json in your current directory
2. Use `--config-file` to specify the path
3. Set environment variables instead

```bash
# Option 1: Create from template
cp config.json.example config.json
# Edit config.json with your credentials

# Option 2: Specify path
cja_auto_sdr --config-file /path/to/config.json --list-dataviews

# Option 3: Use environment variables
export ORG_ID="your_org@AdobeOrg"
export CLIENT_ID="your_client_id"
export SECRET="your_secret"
```

#### "ORG_ID is missing '@AdobeOrg' suffix"

```text
Error: ORG_ID 'ABC123' is missing '@AdobeOrg' suffix
```

**Solution:** Add the `@AdobeOrg` suffix:

```json
{
  "org_id": "ABC123@AdobeOrg"
}
```

#### "CLIENT_ID appears too short"

```text
Warning: CLIENT_ID 'abc123...' appears too short
```

**Solution:** Verify you copied the complete Client ID from Adobe Developer Console. It should be 32 characters.

#### "Missing OAuth scopes"

```text
Warning: OAuth scopes not configured
```

**Solution:** Copy scopes from your Adobe Developer Console project:

```json
{
  "scopes": "your_scopes_from_developer_console"
}
```

#### "Invalid JSON"

```text
Error: Invalid JSON syntax at line 3
```

**Common causes:**

- Missing comma between fields
- Trailing comma after last field
- Unquoted strings
- Single quotes instead of double quotes

**Validate your JSON:**

```bash
# macOS/Linux
python3 -c "import json; json.load(open('config.json'))"

# Or use an online validator
```

#### "Authentication failed" (401/403 errors)

```text
Error: API authentication failed (401 Unauthorized)
```

**Solutions:**

1. Verify credentials are correct (no extra spaces)
2. Check that Client Secret hasn't expired
3. Verify OAuth scopes are set correctly
4. Ensure the API project has CJA permissions

```bash
# Test authentication
cja_auto_sdr --validate-config
cja_auto_sdr --list-dataviews
```

### Validation Commands

```bash
# Quick config check (no API call, shows source and masked credentials)
cja_auto_sdr --config-status

# Full validation (tests API connectivity)
cja_auto_sdr --validate-config

# Dry run (validate + simulate)
cja_auto_sdr dv_12345 --dry-run

# Debug logging (see credential source)
cja_auto_sdr --list-dataviews --log-level DEBUG

# Test connection
cja_auto_sdr --list-dataviews
```

### Debug Logging

Enable debug logging to see detailed configuration loading:

```bash
# Via environment variable
LOG_LEVEL=DEBUG cja_auto_sdr --list-dataviews

# Via command line
cja_auto_sdr --list-dataviews --log-level DEBUG
```

### Startup Diagnostics

At launch, the tool logs diagnostic lines containing the tool version, Python version, platform, active log level, inferred run mode (batch, single, or discovery), and dependency versions. These appear automatically at `INFO` level and are useful for troubleshooting environment issues in CI/CD logs or support requests:

```text
CJA SDR Generator v3.18.0 | Python 3.14.2 | darwin | log_level=INFO | mode=single
Dependencies: cjapy=0.3.0, pandas=2.3.3, numpy=2.2.1, xlsxwriter=3.2.9, tqdm=4.67.0
```

### Structured JSON Logging

Use `--log-format json` for machine-readable log output compatible with log aggregation systems (Splunk, ELK, CloudWatch):

```bash
cja_auto_sdr dv_12345 --log-format json
```

JSON records include ISO timestamps, log level, process/thread metadata, and contextual fields (`run_mode`, `data_view_id`, `batch_id`) for correlation across batch runs.

---

## Quick Reference

### Minimum config.json

```json
{
  "org_id": "YOUR_ORG_ID@AdobeOrg",
  "client_id": "YOUR_CLIENT_ID",
  "secret": "YOUR_SECRET",
  "scopes": "your_scopes_from_developer_console"
}
```

### Minimum Environment Variables

```bash
export ORG_ID="YOUR_ORG_ID@AdobeOrg"
export CLIENT_ID="YOUR_CLIENT_ID"
export SECRET="YOUR_SECRET"
export SCOPES="your_scopes_from_developer_console"
```

### Validation Checklist

- [ ] `org_id` ends with `@AdobeOrg`
- [ ] `client_id` is 32 characters
- [ ] `secret` is not empty
- [ ] `scopes` copied from Adobe Developer Console
- [ ] JSON syntax is valid (no trailing commas)
- [ ] File is not committed to version control

---

## See Also

- [Quick Start Guide](QUICKSTART_GUIDE.md) - First-time setup walkthrough
- [Installation Guide](INSTALLATION.md) - Installation methods
- [CLI Reference](CLI_REFERENCE.md) - All command-line options
- [Troubleshooting Guide](TROUBLESHOOTING.md) - Error messages and solutions

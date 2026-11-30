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

Or create a `.env` file. The tool reads it on every install, because `python-dotenv` is a required dependency since v3.14.0:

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

If you work with multiple Adobe Organizations, profiles are the recommended approach. Each profile is a named directory under `~/.cja/orgs/` containing credentials that can be activated via CLI or environment variable.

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
# LOG_LEVEL=DEBUG
```

The tool looks for `.env` in the working folder first and then in each parent folder, and it uses the first file that it finds. It loads the values into the environment, and a variable that is already set keeps its value. To stop the tool from reading this `.env` file, set `PYTHON_DOTENV_DISABLED=1`. The tool then does not look for the file, and `--show-config` does not list it. The `.env` file inside a profile folder is still read, because the tool reads that file itself and not with `python-dotenv`.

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
cja_auto_sdr --dry-run
```

**`--validate-config` runs 5 steps:**

```text
[1/5] Checking environment... Python 3.14.2, darwin
[2/5] Checking dependencies... core: cjapy, pandas, numpy, xlsxwriter, tqdm, python-dotenv; optional: scipy, argcomplete
[3/5] Checking credentials... profile "default" loaded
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

- Every source that holds a value, highest first. A file is shown with its path. A profile is shown with both of its files, `config.json` and `.env`. A `.env` file is shown with the path where the tool found it.
- Every source that was skipped because it was partial, with the names of the missing fields.
- The profile, when one is used.
- The client ID as its first 4 characters, `****`, and its last 4 characters.
- Whether the secret is set. No character of the secret is shown.
- The scopes, exactly as you gave them.
- Any problems, e.g., a missing field.
- Any notices about a later release.

The command exits 0 when the credential is ready to use, and 1 when it is not.

A file that the lookup reads and cannot use is the problem `file_unreadable`. This covers these files:

- A `--config-file` or `--config` file that does not exist.
- A config file that is not valid JSON, or that does not hold one JSON object.
- A profile's `config.json` that is not valid JSON, or that does not hold one JSON object, when the profile has no `.env` file with a credential.

The message names the file and the problem. The lookup stops there and does not go on to a lower source. `--profile-test` reports the same code for such a profile. Other commands stop with an error that names the file and the problem. A default `config.json` that does not exist is not a problem of its own. When no source gives a credential, the problem is `no_credential`.

With `--format json`, the output has the config check shape of the Adobe credentials standard, version 1:

```json
{
  "schema": "adobe-credentials/v1/config-check",
  "tool": "cja_auto_sdr",
  "tool_version": "3.14.0",
  "product": "cja",
  "ok": true,
  "profile": null,
  "source": {"kind": "default_config", "name": "config file config.json", "path": "/work/config.json"},
  "sources": [
    {
      "kind": "environment",
      "name": "environment variables",
      "path": null,
      "used": false,
      "fields": ["org_id", "client_id"],
      "skipped": "partial",
      "missing": ["secret", "scopes"]
    },
    {
      "kind": "default_config",
      "name": "config file config.json",
      "path": "/work/config.json",
      "used": true,
      "fields": ["org_id", "client_id", "secret", "scopes"],
      "skipped": null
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
      "code": "partial_source_skipped",
      "message": "The environment variables hold part of a credential. Missing: SECRET, SCOPES. ...",
      "missing": ["secret", "scopes"]
    }
  ],
  "warnings": []
}
```

The `kind` of a source is one of `flag_profile`, `profile_variable`, `environment`, `dotenv`, `flag_config` and `default_config`. `--config-status` and `--config-status --config-json` keep the output of earlier releases, so a script that reads them needs no change. That output does not have the config check shape of the standard. For example, the JSON of `--config-json` reports the secret as an object with `value` and `set`, not as `secret_set`. Use `--show-config --format json` for the standard shape. `--config-status --format json` prints the text output.

### Notices and Warnings

A notice is one line on stderr. It says that release 3.15 will act differently in your setup. A notice never changes the result of the run, the exit code, or stdout. Each notice is printed once per run.

| Notice | When it is printed | What release 3.15 will do |
|--------|--------------------|--------------------------|
| `dotenv_and_config_differ` | The `.env` file and the config file hold different credentials. The notice names the source that this run uses | It will read `.env` in the working folder only, as a source of its own |
| `partial_source_skipped` | The environment variables hold some of the four fields and a required one is missing. The notice names the missing variables. This run skips them and reads the config file | It will stop with an error. When it does not read these variables, e.g., because they came from `.env` in a parent folder, the notice names the source that it will use |
| `partial_source_skipped` | A source has `org_id`, `client_id` and `secret` and no scopes. The source is the environment variables, a profile or a config file. This run still uses the source, so sign-in cannot start. The notice names `SCOPES` for the variables and `scopes` for a file. `--show-config` also lists the problem `partial_source` | It will report the source as a partial source that lacks scopes. When it uses another source first, e.g., the file that `--config-file` names, the notice names that source and what it will do there |
| `mixed_sources` | The four fields come from two places, e.g., the environment variables and `.env`, or the two files of a profile | It will take all four fields from one source |
| `profile_and_config_both_given` | A profile and `--config-file` are both given. This run uses the profile | `--profile` with `--config-file` will be an error. With `CJA_PROFILE`, the config file will be used |
| `dotenv_value_replaced` | A value that the `.env` file set holds `${NAME}`, and this run replaces it with the value of the variable `NAME`, or with empty text when `NAME` is not set. The notice names the variables and the file. It never shows a value | It will read each value in `.env` as written |

The tool also prints these notices. Their codes belong to this tool. `variable_name_case` will be added to the codes file of the standard. Each one is printed only when release 3.15 would not use the same credential:

| Notice | When it is printed | What release 3.15 will do |
|--------|--------------------|--------------------------|
| `config_file_not_read` | `--config-file` or `--config` names a file, and the environment variables also hold a credential. This run uses the environment variables, also when `.env` set them, and does not read the file | It will use the file that `--config-file` names. When that file does not exist, cannot be read or lacks a field, it will stop with an error |
| `dotenv_in_parent_folder` | The credential comes from a `.env` file in a parent folder of the working folder, and no `--config-file` is given | It will read `.env` in the working folder only |
| `variable_name_case` | A profile `.env` file sets a credential field with a name that is not in upper case, e.g., `org_id`, and that name changes the credential. The notice names the names as written and the file. It never shows a value | It will read only the names in upper case, e.g., `ORG_ID` |
| `dotenv_sets_profile_variable` | The `.env` file sets `CJA_PROFILE`, and no `--profile` or `--config-file` is given. This run uses that profile | It will not load `.env` into the environment, so `.env` cannot choose a profile. It will use the environment variables, `.env` in the working folder or the config file instead |

A warning is also one line on stderr. `file_readable_by_others` is a code of the Adobe credentials standard:

| Warning | When it is printed |
|---------|--------------------|
| `file_readable_by_others` | The group or other users can read a credential file that the tool reads. This covers a `.env` file that set a credential variable of the run. Run `chmod 600` on the file. The check is skipped on Windows |

The tool also prints these warnings. Their codes belong to this tool and are not codes of the standard:

| Warning | When it is printed |
|---------|--------------------|
| `upper_case_key` | A JSON file holds a credential key in upper case, e.g., `ORG_ID`. File keys are lower case, so the key was not read |
| `profile_config_not_read` | A profile's `config.json` is not valid JSON, or does not hold one JSON object, and the profile also has a `.env` file with a credential. The run does not read `config.json` and uses the `.env` file, as earlier releases did. Fix `config.json` or remove it. Release 3.15 will stop with the error `file_unreadable` instead |

With `--log-format json`, which `--agent-mode` sets, a notice or a warning is not a plain text line. It is a JSON log record on stderr with the level `WARNING` and the logger `cja_auto_sdr.credentials`. The text is in `message`, the code is in `code`, and `kind` is `notice` or `warning`. `--log-level` does not hide these records.

A key that the tool does not know is ignored. With `--log-level DEBUG`, one log line names each such key. `--show-config --log-level DEBUG` prints these lines on stderr. The discovery commands and the profile commands do not print debug lines.

---

## Configuration Precedence

When both config.json and environment variables are present:

```
┌─────────────────────────────────────────────────────────────────┐
│                     Configuration Precedence                    │
│                       (highest to lowest)                       │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  1. Environment Variables (ORG_ID, CLIENT_ID, etc.)             │
│     ↓ (if not set, falls back to...)                            │
│                                                                 │
│  2. .env file (loaded via python-dotenv)                        │
│     ↓ (if not set, falls back to...)                            │
│                                                                 │
│  3. --config-file PATH (explicit path)                          │
│     Replaces the default config.json. Step 4 is skipped.        │
│                                                                 │
│  4. config.json in current directory (default)                  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

**Practical Example:**

```bash
# config.json has ORG_ID=ABC@AdobeOrg
# Environment has ORG_ID=XYZ@AdobeOrg

cja_auto_sdr --list-dataviews
# Uses: XYZ@AdobeOrg (environment wins)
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
│   ├── config.json     # JSON credentials
│   └── .env            # ENV format (optional, overrides JSON)
├── client-b/
│   └── config.json
└── internal/
    └── .env
```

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

**Environment variable:**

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
  "tool_version": "3.14.0",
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

### Profile Credential Precedence

Within a profile, credentials are loaded in this order:

1. `.env` file values (if present)
2. `config.json` values (base)

The `.env` file overrides any matching values from `config.json`, allowing you to:
- Store base configuration in `config.json`
- Override specific values via `.env` for environment-specific settings

### Environment Variables for Profiles

| Variable | Description |
|----------|-------------|
| `CJA_PROFILE` | Default profile (overridden by `--profile`) |
| `CJA_HOME` | Override default `~/.cja` directory |

### Profile Naming Rules

Profile names must:
- Start with a letter or number
- Contain only letters, numbers, dots (`.`), dashes (`-`), and underscores (`_`)
- Be 64 characters or less

**Valid names:** `client-a`, `prod_org`, `acme2024`, `my_client`, `client-a.eu_west`
**Invalid names:** `-invalid`, `.hidden`, `has spaces`, `special@chars`

The tool creates a new profile folder with mode 0700 and writes `config.json` with mode 0600, so only your user account can read them. A folder that already exists keeps its mode.

### Updated Configuration Precedence

When profiles are enabled, the complete credential loading order is:

```
┌─────────────────────────────────────────────────────────────────┐
│                     Configuration Precedence                    │
│                       (highest to lowest)                       │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  1. Profile credentials (if --profile or CJA_PROFILE)           │
│     ↓ (if not set, falls back to...)                            │
│                                                                 │
│  2. Environment Variables (ORG_ID, CLIENT_ID, etc.)             │
│     ↓ (if not set, falls back to...)                            │
│                                                                 │
│  3. .env file (loaded via python-dotenv)                        │
│     ↓ (if not set, falls back to...)                            │
│                                                                 │
│  4. --config-file PATH (explicit path)                          │
│     Replaces the default config.json. Step 5 is skipped.        │
│                                                                 │
│  5. config.json in current directory (default)                  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### Backwards Compatibility

The profile feature is fully backwards compatible:
- Existing `config.json` files work when no profile is specified
- Existing environment variables work when no profile is active
- The `--config-file` flag still works and replaces the default `config.json` path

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
cja_auto_sdr --dry-run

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
CJA SDR Generator v3.14.0 | Python 3.14.2 | darwin | log_level=INFO | mode=single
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

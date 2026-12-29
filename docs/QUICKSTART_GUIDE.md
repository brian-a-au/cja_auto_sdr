# Quickstart Guide

This page takes you from an empty folder to your first SDR in Excel, step by step. An SDR (Solution Design Reference) is a document that lists all metrics and dimensions of a data view with their settings.

You need:

- Access to Customer Journey Analytics (CJA) with at least one data view
- Permission to create a project in the Adobe Developer Console
- Product profiles for Customer Journey Analytics and for Experience Platform in your Adobe organization. A product profile is a group of permissions that an administrator creates. If you are not sure that you have both, ask before you start
- A terminal, and a program that opens Excel files

A terminal is a window in which you type commands. On macOS, open the program Terminal. On Windows, open PowerShell from the Start menu. Type or paste one command at a time and press Enter. Lines that start with `#` are only comments.

You do not need Python. The recommended installer, uv, installs it for you.

Most of the time goes into step 1. You do it only once for each Adobe organization.

1. [Set up Adobe Developer Console](#step-1-set-up-adobe-developer-console)
2. [Install the tool](#step-2-install-the-tool)
3. [Configure the credential](#step-3-configure-the-credential)
4. [Check the setup](#step-4-check-the-setup)
5. [Generate the first SDR](#step-5-generate-the-first-sdr)
6. [Read the output](#step-6-read-the-output)

If something fails, see [Common First-Run Issues](#common-first-run-issues).

## Step 1: Set Up Adobe Developer Console

The tool reads CJA through the Adobe API, and it needs a credential for that. You create the credential in a project of the Adobe Developer Console. The project must have two APIs:

| API | Why the tool needs it |
|-----|-----------------------|
| Customer Journey Analytics | To read data views, metrics, dimensions, segments and calculated metrics |
| Experience Platform | To connect the service account of the project to an Experience Platform product profile. The sign-in to CJA fails without it |

A **service account** is the account that a program uses. Adobe creates one for your project, and calls it the technical account. It has its own permissions, so what you can see in CJA yourself makes no difference. The tool only reads from CJA and never changes anything there.

### 1.1 Open the Developer Console

1. Go to [Adobe Developer Console](https://developer.adobe.com/console/).
2. Sign in with the Adobe ID that has access to CJA.
3. Check the organization at the top right. If you belong to several organizations, choose the one that has your data views.

If the console does not let you create a project, your account needs the developer role. The administrator of your Adobe organization can give it to you.

### 1.2 Create a Project

1. Click **Create new project**, or open a project that you already have.
2. Give the project a name, e.g., `CJA SDR Generator`, and save it.

### 1.3 Add the CJA API

1. In the project, click **Add API**.
2. Search for **Customer Journey Analytics**, or filter the list by **Adobe Experience Platform**.
3. Select **Customer Journey Analytics** and click **Next**.

### 1.4 Configure the CJA Credential

1. Select **OAuth Server-to-Server** and click **Next**. This is the only kind of credential that the tool supports.
2. Select a product profile that has access to your data views. The tool sees only the data views of this profile. If there are several and you do not know the right one, ask your administrator which CJA profile contains your data views.
3. Click **Save configured API**.

### 1.5 Add the Adobe Experience Platform (AEP) API

**This step is required.** People often skip it, because the project already looks complete. Without the [Experience Platform API](https://developer.adobe.com/experience-platform-apis/), the tool cannot connect to CJA.

1. Click **Add API** again.
2. Search for **Experience Platform API**, select it, and click **Next**.
3. Select **OAuth Server-to-Server** again and click **Next**.
4. Select a product profile. It gives the service account access to Experience Platform. If there are several, ask your administrator which one an API project may use.
5. Click **Save configured API**.

If you see no product profile, ask the administrator of your Adobe organization to create one in the [Adobe Admin Console](https://adminconsole.adobe.com/).

### 1.6 Check the Project

Open the project overview. It must show two APIs, **Customer Journey Analytics** and **Experience Platform API**, and one **OAuth Server-to-Server** credential that both of them share. If one of the APIs is missing, go back to its step.

### 1.7 Collect the Credential

Open the **OAuth Server-to-Server** credential and copy these four values:

| Value | Where to find it | What it looks like |
|-------|------------------|--------------------|
| Organization ID | On the page of the credential, or in the project overview | `ABC123DEF456@AdobeOrg` |
| Client ID | On the page of the credential | 32 letters and numbers |
| Client secret | On the same page, after **Retrieve client secret** | `p8e-` and more characters |
| Scopes | On the same page, under **Scopes** | A list of names with commas, e.g., `openid,AdobeID,read_organizations` |

- Copy the scopes after you added both APIs. The list changes with each API that you add. Copy the list from your own project, and not the example in the table.
- Copy the organization ID with the part `@AdobeOrg`.
- Treat the client secret like a password. Anybody who has the four values can read your CJA configuration.

## Step 2: Install the Tool

[uv](https://docs.astral.sh/uv/) installs the tool and also a suitable Python version. If you do not have uv, install it first.

macOS and Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows PowerShell:

```powershell
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Open a new terminal, so that it finds `uv`. Then install the tool:

```bash
uv tool install cja-auto-sdr
```

Check that it works:

```text
$ cja_auto_sdr -V
cja_auto_sdr 3.19.0
```

If the terminal does not find `cja_auto_sdr`, run `uv tool update-shell` and open a new terminal.

### Other Ways to Install

If you cannot use uv, install the tool with pip. You need Python 3.11 or higher from [python.org](https://www.python.org/downloads/):

macOS and Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install cja-auto-sdr
```

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install cja-auto-sdr
```

To work with the source code, clone the repository and run `uv sync` in its folder.

The way you installed the tool decides how you start it:

| Installed with | Start it with | Remember |
|----------------|---------------|----------|
| `uv tool install` | `cja_auto_sdr` | It works in every folder |
| pip | `cja_auto_sdr` | Activate the virtual environment in each new terminal |
| Source code | `uv run cja_auto_sdr` | Run it in the folder of the repository |

The examples in all guides use `cja_auto_sdr`. [Installation](INSTALLATION.md) has the details, the optional features and notes for Windows.

<a id="configure-credentials"></a>

## Step 3: Configure the Credential

These commands create a folder for your work and go into it. The tool writes the reports there. When you open a new terminal later, run `cd cja-sdr` again first.

```bash
mkdir cja-sdr
cd cja-sdr
```

Then choose one of three ways to give the four values to the tool:

| Way | Good for |
|-----|----------|
| [A: `config.json`](#option-a-a-configjson-file) | A first try, and one organization |
| [B: environment variables or `.env`](#option-b-environment-variables-or-a-env-file) | CI jobs, containers and servers |
| [C: a profile](#option-c-a-profile) | Daily work from any folder, and more than one organization |

All four values are necessary, and they must come from the same place. When one is missing, the tool names it and stops.

### Option A: A `config.json` File

Let the tool write a template, and copy it:

```bash
cja_auto_sdr --sample-config
cp config.sample.json config.json
```

Open `config.json` in a text editor, e.g., with `open -e config.json` on macOS or `notepad config.json` on Windows. Replace the four values with those from [step 1.7](#17-collect-the-credential):

```json
{
  "org_id": "YOUR_ORG_ID@AdobeOrg",
  "client_id": "YOUR_CLIENT_ID",
  "secret": "YOUR_CLIENT_SECRET",
  "scopes": "your_scopes_from_developer_console"
}
```

Keep the double quotes, and put no comma after the last value. On macOS and Linux, only you can read this copy of the template. If you create the file in another way, run `chmod 600 config.json`, or the tool warns you that others can read it.

The tool finds the file when you run it in the same folder. For a file in another place, add `--config-file /path/to/config.json`.

### Option B: Environment Variables or a `.env` File

Create a file with the name `.env` in your folder. If you are not used to files that start with a dot, option A is easier. The names are in upper case:

```bash
ORG_ID=YOUR_ORG_ID@AdobeOrg
CLIENT_ID=YOUR_CLIENT_ID
SECRET=YOUR_CLIENT_SECRET
SCOPES=your_scopes_from_developer_console
```

In a CI job, set the same four names as environment variables from the secret store of your platform. Then you need no file. [Environment Variables](CONFIGURATION.md#environment-variables) shows the commands for macOS, Linux and Windows.

### Option C: A Profile

A profile keeps the credential in your home folder, so you can run the tool in any folder. The tool asks you for each value:

```bash
cja_auto_sdr --profile-add client-a
```

The client secret stays invisible while you paste it. Press Enter after it.

Name the profile when you run a command:

```bash
cja_auto_sdr --profile client-a --list-dataviews
```

For a second organization, repeat step 1 there and add one more profile. [Profile Management](CONFIGURATION.md#profile-management) explains how to set a default profile, and how to test and import one.

### Keep the Secret Safe

If your folder is in a Git repository, add `config.json` and `.env` to the file `.gitignore`, so that you do not commit the secret. If a secret became public, create a new one in the Developer Console and delete the old one.

## Step 4: Check the Setup

### 4.1 See Which Credential the Tool Uses

```bash
cja_auto_sdr --show-config
```

This does not call Adobe. It lists every place where the tool found a credential, and it hides the secret:

```text
Result: ready
Profile: (none)

Sources, highest first:
  - config file config.json (used)
      file: /home/you/cja-sdr/config.json
      fields: org_id, client_id, secret, scopes
```

`ready` means that all four values are there. It does not mean that they are right, and the next step checks that. If you have more than one source, the first one in the list wins. The order is in [Lookup Order](CONFIGURATION.md#lookup-order).

### 4.2 Check the Connection

```bash
cja_auto_sdr --validate-config
```

The command does five checks: the Python version, the installed packages, the credential, the connection to Adobe, and the output folder. This is the important part of a good result:

```text
[4/5] Testing API connection...
  ✓ CJA client initialized
  ✓ API connection successful
  ✓ Found 2 accessible data view(s)
...
VALIDATION PASSED - Configuration is valid!
```

When a check fails, its number tells you where to look:

| Check that fails | What to do |
|------------------|------------|
| 3, the credential | Compare the four values with [step 1.7](#17-collect-the-credential) |
| 4, the connection | Check that the project has [both APIs](#16-check-the-project), and that each API has a product profile. Then see [API Permission Errors](TROUBLESHOOTING.md#api-permission-errors) |
| 4 passes, but with 0 data views | The product profile of step 1.4 contains no data view. Ask the administrator to add your data views to it |
| 5, the output folder | Run the tool in a folder where you can write files |

### 4.3 Find Your Data View

```bash
cja_auto_sdr --list-dataviews
```

The command lists every data view that the credential can read:

```text
Found 2 accessible data view(s):

ID        Name                  Owner
-------------------------------------------
dv_12345  Production Analytics  Owner One
dv_67890  Staging Analytics     Owner One
```

Real IDs are longer. Copy the ID of the data view that you want to document. From here on, the examples use `dv_12345`. Put your own ID in its place each time. You can also use the name, see [Data View Names](DATA_VIEW_NAMES.md).

### 4.4 Look Before You Generate (Optional)

None of these commands writes a report:

```bash
# Number of metrics and dimensions
cja_auto_sdr dv_12345 --stats

# Owner, connection, and number of components of each kind
cja_auto_sdr --describe-dataview dv_12345

# The metrics with "revenue" in the name, the ID or another text
cja_auto_sdr --list-metrics dv_12345 --filter revenue

# The connections and their datasets
cja_auto_sdr --list-connections

# Everything that a real run checks, without the output file
cja_auto_sdr dv_12345 --dry-run
```

If `--list-connections` shows only IDs that start with `dg_`, see [Connections API Returns Empty Results](TROUBLESHOOTING.md#connections-api-returns-empty-results). An SDR is not affected.

## Step 5: Generate the First SDR

There are two ways. For the first time, the interactive mode is easier.

### 5.1 Interactive Mode

```bash
cja_auto_sdr --interactive
```

The tool asks these questions, one after the other:

1. Which data views do you want to document? Type a number such as `3`, a list such as `1,3,5`, a range such as `1-5`, or `all`.
2. Which output format do you want? Excel is a good first choice.
3. Which inventories do you want to add? You can add segments, calculated metrics and derived fields.
4. Is the selection correct?

Type `q` to stop without a report.

### 5.2 One Command

If you know the ID, one command is enough:

```bash
cja_auto_sdr dv_12345
```

The tool prints its log while it works. The end looks like this:

```text
SUCCESS: SDR generated for Production Analytics
  Output: CJA_DataView_Production Analytics_dv_12345_SDR.xlsx
  Size: 11.7 KB
  Metrics: 3, Dimensions: 3
  Data Quality Issues: 1
```

The file is in the folder where you ran the command.

### 5.3 Useful Options

```bash
# Open the file after the run
cja_auto_sdr dv_12345 --open

# Write to another folder
cja_auto_sdr dv_12345 --output-dir ./reports

# Another format, e.g. for a wiki
cja_auto_sdr dv_12345 --format markdown

# Add segments, calculated metrics and derived fields
cja_auto_sdr dv_12345 --include-all-inventory

# Several data views in one run
cja_auto_sdr dv_12345 dv_67890
```

## Step 6: Read the Output

The workbook has six sheets:

| Sheet | Content |
|-------|---------|
| Metadata | When the SDR was generated, and how many metrics and dimensions of each type there are |
| Coverage | Which parts of the data view were read, so that you can see if something is missing |
| Data Quality | Problems that the tool found, e.g., missing descriptions. The color of a row shows the severity |
| DataView | The settings of the data view, e.g., its owner and its connection |
| Metrics | One row for each metric |
| Dimensions | One row for each dimension |

These columns of the Metrics and Dimensions sheets help most in a review. Adobe decides which columns there are, so your file can have others:

| Column | Content |
|--------|---------|
| `name` | The name that people see in CJA |
| `id` | The ID that reports and the API use |
| `type` | The data type, e.g., `int`, `currency` or `string` |
| `description` | The description from the data view. An empty one is a data quality issue |
| `schemaPath` | The XDM field that the component reads |
| `hidden` | Whether the component is hidden in CJA |

Start with the Data Quality sheet. Its worst problems come first:

| Severity | Example |
|----------|---------|
| CRITICAL | The data view has no metrics |
| HIGH | Two metrics have the same name |
| MEDIUM | Adobe sent no value for a field such as the title |
| LOW | A description is missing |
| INFO | There are no issues |

[Output Formats](OUTPUT_FORMATS.md) describes the other formats. [Data Quality](DATA_QUALITY.md) explains each check.

The folder `logs` has a log file for each run.

## Next Steps

| You want to | Read |
|-------------|------|
| Look up a command | [Quick Reference](QUICK_REFERENCE.md) |
| Document several data views, or run each night | [Batch Processing](BATCH_PROCESSING_GUIDE.md) |
| Add segments, calculated metrics and derived fields | [Inventory Overview](INVENTORY_OVERVIEW.md) |
| See what changed between two data views, or since last week | [Data View Comparison](DIFF_COMPARISON.md) |
| Compare all data views of your organization | [Org-Wide Analysis](ORG_WIDE_ANALYSIS.md) |
| Publish to Notion | [Notion Setup](NOTION_SETUP.md) |
| See solutions for common tasks | [Use Cases](USE_CASES.md) |

A good next step is a snapshot. It saves the state of the data view, and you can compare with it later:

```bash
cja_auto_sdr dv_12345 --snapshot ./baseline.json
cja_auto_sdr dv_12345 --diff-snapshot ./baseline.json
```

## Common First-Run Issues

Each message here is the start of what you see. [Troubleshooting](TROUBLESHOOTING.md) has more.

### No Credential

```text
Error [no_credential]: No source gave a credential.
```

The tool did not find `config.json`. Check that your terminal is in the folder of the file, or give the path with `--config-file`.

### A Value Is Missing

```text
Error [partial_source]: The config file /path/to/config.json is missing: scopes.
```

Add the value that the message names. All four values must come from the same source.

### Adobe Refuses the Sign-In

```text
OAuth response missing required fields.
```

The end of the message has the reason from Adobe, e.g., `invalid_client`. Compare the client ID, the secret and the scopes with the Developer Console. Look for spaces that you copied by mistake. To find out which value is wrong, save them as a profile and run `cja_auto_sdr --profile-test client-a`. See [Authentication & Connection Errors](TROUBLESHOOTING.md#authentication--connection-errors).

### Adobe Refuses the Access

```text
Hint: Received HTTP 403
```

The sign-in worked, but the service account has no permission. Go through this list:

- The project has the Customer Journey Analytics API and the Experience Platform API.
- Each of the two APIs has a product profile.
- The CJA product profile contains your data view.
- You copied the scopes after you added both APIs.

After a change, wait some minutes and run `--validate-config` again.

### The Data View Is Not Found

```text
FAILED: Data view validation failed
```

Run `cja_auto_sdr --list-dataviews`. If the data view is not in the list, the product profile of the service account has no access to it.

### The File Cannot Be Written

Close the workbook if it is open in Excel, and run the command again. If you have no permission to write in the folder, use `--output-dir`.

### The Network Is Slow or Blocked

The tool needs HTTPS access to `cja.adobe.io` and `ims-na1.adobelogin.com`. Behind a company firewall, ask for access to both. The tool repeats a failed request on its own, so a line with `Retrying in` is normal. [Network Errors](TROUBLESHOOTING.md#network-errors) has more, and [Adobe Status](https://status.adobe.com/) shows outages.

### Problems on Windows

If `uv run` or NumPy fails, see [Windows-Specific Issues](TROUBLESHOOTING.md#windows-specific-issues). `cp` in this guide works in PowerShell. In the Command Prompt, use `copy`.

### Something Else

Run the command again with `--log-level DEBUG`, and read the latest file in `logs`. If that does not help, open an [issue on GitHub](https://github.com/brian-a-au/cja_auto_sdr/issues). Do not include credentials or data of your organization.

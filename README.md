# Adobe Customer Journey Analytics SDR Generator

<img width="1024" alt="Adobe Customer Journey Analytics SDR Generator" src="https://github.com/user-attachments/assets/54a43474-3fc6-4379-909c-452c19cdeac2" />

[![PyPI](https://img.shields.io/pypi/v/cja-auto-sdr)](https://pypi.org/project/cja-auto-sdr/)&nbsp;[![Tests](https://github.com/brian-a-au/cja_auto_sdr/actions/workflows/tests.yml/badge.svg)](https://github.com/brian-a-au/cja_auto_sdr/actions/workflows/tests.yml)&nbsp;[![Lint](https://github.com/brian-a-au/cja_auto_sdr/actions/workflows/lint.yml/badge.svg)](https://github.com/brian-a-au/cja_auto_sdr/actions/workflows/lint.yml)&nbsp;[![Version Sync](https://github.com/brian-a-au/cja_auto_sdr/actions/workflows/version-sync.yml/badge.svg)](https://github.com/brian-a-au/cja_auto_sdr/actions/workflows/version-sync.yml)&nbsp;[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)&nbsp;[![Coverage](https://img.shields.io/badge/coverage-99%25-brightgreen.svg)](https://github.com/brian-a-au/cja_auto_sdr/tree/main/tests)&nbsp;[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)&nbsp;[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)&nbsp;[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/brian-a-au/cja_auto_sdr/blob/main/LICENSE)

A Python command line tool that documents your Adobe Customer Journey Analytics (CJA) data views as a Solution Design Reference (SDR). The tool only reads from CJA.

[`aa_auto_sdr`](https://github.com/brian-a-au/aa_auto_sdr) does the same for Adobe Analytics. The two tools have similar commands but do not share code.

Companion projects: [`sdr-visualizer`](https://github.com/brian-a-au/sdr-visualizer) turns the JSON output into a visual catalog, and [`sdr-grader`](https://github.com/brian-a-au/sdr-grader) grades its quality with fixed rules.

## What It Is

A **Solution Design Reference** is a document that lists every metric and dimension of a data view, with its settings. Analysts and developers use it to look up what the data view contains and how each component is configured.

An SDR that a person writes by hand takes a long time, and it is out of date after the next change in CJA. This tool reads the data view through the Adobe API and writes the SDR for you. It can also save a data view and show later what changed.

![Slideshow of cja_auto_sdr in seven steps with sample data: generate the SDR of a data view, review the components, extract Excel, JSON, Notion and Apache Ossie output, read formulas and rules as text, find quality issues, compare two snapshots, and track the drift of all data views over time](https://raw.githubusercontent.com/brian-a-au/cja_auto_sdr/main/docs/showcase.gif)

### How It Works

1. The tool **connects** to CJA with the credential of your Adobe Developer Console project.
2. It **reads** the metrics, the dimensions and the settings of each data view.
3. It **checks** them for problems, e.g., missing descriptions or duplicate names.
4. It **writes** the SDR in the format that you choose.

If a part of the data view cannot be read, the tool stops with an error. It does not write an SDR that looks complete when it is not.

### Key Features

- **Many formats:** Excel, CSV, JSON, HTML and Markdown. You can also publish to Notion, or write an Apache Ossie semantic model.
- **Quality checks:** Each problem has a severity and a rule ID. A CI job can fail when the quality is too low.
- **Inventories:** Add the segments, calculated metrics and derived fields, with a summary of their logic and a complexity score.
- **Comparison:** Compare two data views, or one data view at two points in time. Snapshots can be saved as files or committed to Git.
- **Watch mode:** Print an event each time a data view changes.
- **Org report:** See which components your data views share, and which data views are almost the same.
- **Batch processing:** Document several data views in parallel.
- **Lookup commands:** List data views, connections, datasets and components in the terminal, or as JSON and CSV.
- **Several organizations:** Keep one profile for each Adobe organization.
- **Automation:** Use fixed exit codes, JSON on stdout and an [agent contract](https://github.com/brian-a-au/cja_auto_sdr/blob/main/AGENTS.md) for scripts and AI agents.

### Who It's For

- **Analytics teams** that need current documentation of their data views
- **Consultants** who work with several Adobe organizations
- **Data governance teams** that track quality and changes
- **Engineers** who check CJA in a CI/CD pipeline

## Quick Start

### 1. Install

[uv](https://docs.astral.sh/uv/) is the easiest way to install the tool from [PyPI](https://pypi.org/project/cja-auto-sdr/). It also installs Python when you need it. If you do not have uv yet, [step 2 of the Quickstart Guide](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/QUICKSTART_GUIDE.md#step-2-install-the-tool) has the command for your system.

```bash
uv tool install cja-auto-sdr
cja_auto_sdr --version
```

With pip, use Python 3.11 or higher and a virtual environment. On macOS and Linux, the first command can need `python3`:

```bash
python -m venv .venv
source .venv/bin/activate      # Windows PowerShell: .venv\Scripts\activate
pip install cja-auto-sdr
```

From the source code:

```bash
git clone https://github.com/brian-a-au/cja_auto_sdr.git
cd cja_auto_sdr
uv sync
uv run cja_auto_sdr --version
```

For clustering, Notion and tab completion, install `"cja-auto-sdr[full]"`. The [Installation Guide](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/INSTALLATION.md) has the details and notes for Windows.

### 2. Set Up the Adobe APIs

1. Create a project in the [Adobe Developer Console](https://developer.adobe.com/console/).
2. Add the **Customer Journey Analytics** API. Choose **OAuth Server-to-Server**, and a product profile that has access to your data views.
3. Add the **Experience Platform** API in the same way. Without this second API, the sign-in to CJA fails.
4. Open the **OAuth Server-to-Server** credential and copy these values:

| Value | Name in `config.json` | Name as a variable | Example |
|-------|-----------------------|--------------------|---------|
| Organization ID | `org_id` | `ORG_ID` | `ABC123DEF456@AdobeOrg` |
| Client ID | `client_id` | `CLIENT_ID` | 32 letters and numbers |
| Client secret | `secret` | `SECRET` | `p8e-...` |
| Scopes | `scopes` | `SCOPES` | `openid,AdobeID,...` |

Copy the scopes last, because the list changes with each API. The [Quickstart Guide](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/QUICKSTART_GUIDE.md#step-1-set-up-adobe-developer-console) explains each click, and what to do when you see no product profile.

### 3. Save the Credential

Choose one way. All four values are necessary.

**A file.** Open a terminal in the folder where you want to keep your reports, write a template, and fill in your values:

```bash
cja_auto_sdr --sample-config
cp config.sample.json config.json
```

```json
{
  "org_id": "YOUR_ORG_ID@AdobeOrg",
  "client_id": "YOUR_CLIENT_ID",
  "secret": "YOUR_CLIENT_SECRET",
  "scopes": "your_scopes_from_developer_console"
}
```

**A profile.** It works from any folder, and you can have one for each organization. The tool asks for each value:

```bash
cja_auto_sdr --profile-add client-a
cja_auto_sdr --profile client-a --list-dataviews
```

**Environment variables.** Use them for CI jobs and containers. A `.env` file with the same names works too:

```bash
export ORG_ID="YOUR_ORG_ID@AdobeOrg"
export CLIENT_ID="YOUR_CLIENT_ID"
export SECRET="YOUR_CLIENT_SECRET"
export SCOPES="your_scopes_from_developer_console"
```

Do not commit `config.json` or `.env` to Git. The [Configuration Guide](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/CONFIGURATION.md) explains which source comes first when there are several.

### 4. Check the Setup

```bash
# Show which credential the tool uses, without a call to Adobe
cja_auto_sdr --show-config

# Check the credential and the connection
cja_auto_sdr --validate-config

# Find the ID of your data view
cja_auto_sdr --list-dataviews
```

| Problem | What to do |
|---------|------------|
| `Error [no_credential]` | Run the command in the folder of `config.json`, or name your profile |
| `Error [partial_source]` | Add the value that the message names |
| The sign-in fails | Compare the four values with the Developer Console, and check that the project has both APIs |
| HTTP 403, or no data views | Check the product profiles of both APIs. Your own permissions in CJA do not count |

[Troubleshooting](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/TROUBLESHOOTING.md) lists more messages.

### 5. Create Your First SDR

Use the ID from the list in place of `dv_12345`:

```bash
cja_auto_sdr dv_12345 --open
```

The tool writes an Excel workbook to the current folder and opens it. If you prefer to answer questions step by step, run `cja_auto_sdr --interactive`.

## Common Use Cases

| Task | Command |
| ---- | ------- |
| Document a data view by its name | `cja_auto_sdr "Production Analytics"` |
| Document several data views | `cja_auto_sdr dv_12345 dv_67890 --output-dir ./reports` |
| Write every file format | `cja_auto_sdr dv_12345 --format all` |
| Add segments, calculated metrics and derived fields | `cja_auto_sdr dv_12345 --include-all-inventory` |
| Fail a CI job on serious problems | `cja_auto_sdr dv_12345 --fail-on-quality HIGH` |
| Compare two data views | `cja_auto_sdr --diff dv_12345 dv_67890` |
| Save a data view to compare it later | `cja_auto_sdr dv_12345 --snapshot ./baseline.json` |
| Analyze all data views | `cja_auto_sdr --org-report` |

The [Quick Reference](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/QUICK_REFERENCE.md) has more commands for each task.

## Documentation

**Start**

| Guide | Content |
| ----- | ------- |
| [Quickstart](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/QUICKSTART_GUIDE.md) | From the Developer Console to the first SDR |
| [Installation](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/INSTALLATION.md) | All ways to install, optional features, Windows |
| [Configuration](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/CONFIGURATION.md) | Credential, environment variables, profiles |
| [Quick Reference](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/QUICK_REFERENCE.md) | Useful commands on one page |
| [CLI Reference](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/CLI_REFERENCE.md) | Every option and exit code |
| [Troubleshooting](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/TROUBLESHOOTING.md) | Error messages and solutions |

**Use**

| Guide | Content |
| ----- | ------- |
| [Use Cases](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/USE_CASES.md) | Solutions for common tasks |
| [Output Formats](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/OUTPUT_FORMATS.md) | Files, sheets and columns |
| [Apache Ossie](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/OSSIE.md) | Semantic model and portability report |
| [Notion Setup](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/NOTION_SETUP.md) | Publish pages and keep a registry |
| [Data Quality](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/DATA_QUALITY.md) | Checks, severities and rule IDs |
| [Inventory Overview](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/INVENTORY_OVERVIEW.md) | Segments, calculated metrics and derived fields |
| [Data View Names](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/DATA_VIEW_NAMES.md) | Names in place of IDs |
| [Data View Comparison](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/DIFF_COMPARISON.md) | Diffs and snapshots |
| [Org-Wide Analysis](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/ORG_WIDE_ANALYSIS.md) | Report on all data views, trends and limits |
| [Shell Completion](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/SHELL_COMPLETION.md) | Tab completion for Bash, Zsh and Fish |

**Automate**

| Guide | Content |
| ----- | ------- |
| [Batch Processing](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/BATCH_PROCESSING_GUIDE.md) | Several data views and schedules |
| [Git Integration](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/GIT_INTEGRATION.md) | A commit for each version of a data view |
| [Agent Automation](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/AGENT_AUTOMATION.md) | CI/CD pipelines and AI agents |
| [Failure Codes](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/FAILURE_CODES.md) | Reasons why a data view failed |
| [Performance](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/PERFORMANCE.md) | Workers and large data views |
| [Resilience Layering](https://github.com/brian-a-au/cja_auto_sdr/blob/main/docs/RESILIENCE_LAYERING.md) | Retries and the circuit breaker |

The [changelog](https://github.com/brian-a-au/cja_auto_sdr/blob/main/CHANGELOG.md) lists what changed in each version. The folder [sample_outputs](https://github.com/brian-a-au/cja_auto_sdr/tree/main/sample_outputs) has an example of each format.

## Requirements

- Python 3.11+. uv installs it for you.
- An Adobe Developer Console project with the CJA API and the Experience Platform API
- A network connection to Adobe

## Additional Resources

- [CJA API documentation](https://developer.adobe.com/cja-apis/docs/)
- [cjapy](https://github.com/pitchmuc/cjapy), the Python library that this tool uses for the CJA API

## Community

Contributions are welcome within the narrow scope of the project. Read
[`CONTRIBUTING.md`](https://github.com/brian-a-au/cja_auto_sdr/blob/main/CONTRIBUTING.md)
before you open a pull request.

Report security issues privately as described in
[`SECURITY.md`](https://github.com/brian-a-au/cja_auto_sdr/blob/main/SECURITY.md).
Do not put a vulnerability, a credential, or data from an Adobe organization in
a public issue. The output files contain details about your organization, so
review them before you share them.

Everyone who takes part is expected to follow the
[`CODE_OF_CONDUCT.md`](https://github.com/brian-a-au/cja_auto_sdr/blob/main/CODE_OF_CONDUCT.md).

## License

MIT. See [`LICENSE`](https://github.com/brian-a-au/cja_auto_sdr/blob/main/LICENSE).

## Trademarks

cja_auto_sdr is an independent project. It is not affiliated with, endorsed by,
sponsored by, or supported by Adobe Inc. Adobe, Adobe Analytics, Adobe
Experience Platform, and Customer Journey Analytics are trademarks or registered
trademarks of Adobe Inc. in the United States and other countries. Notion is a
trademark of Notion Labs, Inc. This project uses these names only to say which
products it works with. For help with an Adobe product, contact Adobe. For help
with this tool, open an issue in this repository.

# Installation Guide

This page explains how to install the tool on macOS, Linux and Windows.

## System Requirements

| Requirement | Details |
|-------------|---------|
| Python | Version 3.11 or higher |
| Operating system | macOS, Linux or Windows |
| Network | HTTPS access to `cja.adobe.io` and `ims-na1.adobelogin.com` |

## Install the Tool

### Install from PyPI (Recommended for most users)

The easiest way is [uv](https://docs.astral.sh/uv/getting-started/installation/), which also installs Python. If you do not have uv, run one of these commands and open a new terminal:

```bash
# macOS and Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```powershell
# Windows PowerShell
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then install the tool in an environment of its own. You can run it from any folder:

```bash
uv tool install cja-auto-sdr
```

To try the tool once without an installation, run `uvx cja-auto-sdr --help`.

With pip, first check your version with `python3 --version`, or with `python --version` on Windows. It must be 3.11 or higher. Then use a virtual environment. If macOS or Linux does not know `python`, write `python3` in the first line:

```bash
python -m venv .venv
source .venv/bin/activate      # Windows PowerShell: .venv\Scripts\activate
pip install cja-auto-sdr
```

The package installs two commands that do the same, `cja_auto_sdr` and `cja-auto-sdr`.

### Install from Source

Use a checkout of the repository to change the tool. The steps need `git` and `uv`:

```bash
git clone https://github.com/brian-a-au/cja_auto_sdr.git
cd cja_auto_sdr
uv sync
uv run cja_auto_sdr --version
```

`uv sync` creates the environment `.venv` with the package versions of `uv.lock`, and installs the tools for the tests too. In a checkout, write `uv run` before each command, or activate `.venv` first. Without `git`, download the repository as a ZIP file, extract it, and run `uv sync` in its folder.

## Optional Extras

| Extra | Package | What it adds |
|-------|---------|--------------|
| `clustering` | `scipy` | `--cluster` in the [org-wide analysis](ORG_WIDE_ANALYSIS.md) |
| `completion` | `argcomplete` | [Shell completion](SHELL_COMPLETION.md) with the Tab key |
| `notion` | `notion-client` | [Notion output](NOTION_SETUP.md) |
| `env` | `python-dotenv` | Nothing. The package is always installed, and the name stays so that older install commands work |
| `full` | All packages of this table | All of the above |

Write the extra in brackets after the package name. The quotes are needed in most shells:

```bash
uv tool install "cja-auto-sdr[notion]"
pip install "cja-auto-sdr[clustering,notion]"

# In a checkout of the repository
uv sync --all-extras
```

## Dependencies

The installation adds these packages. `pyproject.toml` has their versions.

| Package | Purpose |
|---------|---------|
| `cjapy` | Calls the CJA API |
| `pandas` and `numpy` | Work with the component tables |
| `xlsxwriter` | Writes Excel files |
| `tqdm` | Shows progress bars |
| `python-dotenv` | Reads the `.env` file |
| `requests` | Sends the sign-in request of `--profile-test` |
| `idna` and `urllib3` | Parts of `requests`, listed to require versions with security fixes |

## Verify the Installation

```bash
# Print the version
cja_auto_sdr --version

# After you set up the credential, test the connection to Adobe
cja_auto_sdr --validate-config
```

## Update

```bash
# Installed with uv
uv tool upgrade cja-auto-sdr

# Installed with pip
pip install --upgrade cja-auto-sdr

# In a checkout of the repository
git pull
uv sync
```

## Windows Notes

| Problem | Fix |
|---------|-----|
| `python` opens the Microsoft Store, or the path of Python contains `WindowsApps` | Install Python from [python.org](https://www.python.org/downloads/) and select "Add Python to PATH" |
| A wrong Python version is used | Name the version when you create the environment: `py -3.14 -m venv .venv` |
| PowerShell does not run `.venv\Scripts\activate` | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once |
| The command `cja_auto_sdr` is not found | Activate the environment, or run `.venv\Scripts\cja_auto_sdr.exe` |

More problems on Windows are in [Windows-Specific Issues](TROUBLESHOOTING.md#windows-specific-issues).

## Next Steps

- [Quickstart Guide](QUICKSTART_GUIDE.md): create the Adobe credential and write the first SDR
- [Configuration Guide](CONFIGURATION.md): profiles, environment variables and files for the credential
- [CLI Reference](CLI_REFERENCE.md): all options

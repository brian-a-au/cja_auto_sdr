# Installation Guide

Complete setup instructions for the CJA SDR Generator.

## System Requirements

- **Python**: Version 3.11 or higher
- **uv**: Modern Python package manager (recommended)
- **Operating System**: Windows, macOS, or Linux
- **Disk Space**: Minimum 100MB for logs and output files
- **Network**: Internet connectivity to Adobe CJA APIs

## Installing uv Package Manager

`uv` is a fast Python package installer written in Rust. It's significantly faster than pip and provides better dependency resolution.

### macOS and Linux

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### Windows (PowerShell)

```powershell
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

### Alternative (using pip)

```bash
pip install uv
```

### Verify Installation

```bash
uv --version
```

## Project Setup

### Install from PyPI (Recommended for most users)

The package is published on [PyPI](https://pypi.org/project/cja-auto-sdr/). If you just want to run the tool (not modify it), install it directly — no git clone or `uv sync` needed:

```bash
# Standard install
pip install cja-auto-sdr

# Or install as an isolated CLI tool (keeps its own venv)
uv tool install cja-auto-sdr
```

To include optional features, install the matching extras:

```bash
pip install "cja-auto-sdr[clustering]"   # scipy-based clustering
pip install "cja-auto-sdr[env]"          # same as the plain install since v3.14.0
pip install "cja-auto-sdr[completion]"   # shell completion
pip install "cja-auto-sdr[notion]"       # Notion publishing
pip install "cja-auto-sdr[full]"         # everything above
```

Verify the install:

```bash
cja-auto-sdr --version
```

Then continue to [Configuration](#next-steps) to set up your Adobe credentials. The Git-based options below are for contributors who want an editable source checkout.

### Option 1: Clone from Git (for development)

**Step 1: Choose an installation location**

**macOS/Linux:**
```bash
# Examples of where to install:
cd ~/projects          # A projects folder in your home directory
cd ~/Documents         # Your documents folder
cd /opt                # System-wide location (may need sudo)
```

**Windows (PowerShell):**
```powershell
# Examples of where to install:
cd $HOME\projects              # A projects folder in your home directory
cd $HOME\Documents             # Your documents folder
cd C:\projects                 # A dedicated projects folder
```

**Step 2: Clone the repository**

```bash
git clone https://github.com/brian-a-au/cja_auto_sdr.git
cd cja_auto_sdr
```

**Step 3: Install dependencies**

```bash
uv sync
```

The `uv sync` command will:
- Create a virtual environment in `.venv/`
- Install all dependencies from `pyproject.toml`
- Generate a `uv.lock` file for reproducible builds
- Install the `cja_auto_sdr` console script

**Step 4: Verify installation**

```bash
# Using uv run (no venv activation needed)
uv run cja_auto_sdr --version

# Or activate the venv first, then run directly
source .venv/bin/activate  # macOS/Linux
# .venv\Scripts\activate   # Windows
cja_auto_sdr --version
```

> **Note:** All subsequent commands assume you're in the `cja_auto_sdr` directory.

### Option 2: Download ZIP

If you don't have git installed:

1. Download the repository as a ZIP file
2. Extract to your preferred location
3. Open terminal and navigate to the extracted folder:
   ```bash
   cd ~/Downloads/cja_auto_sdr-main  # adjust path as needed
   ```
4. Install dependencies:
   ```bash
   uv sync
   ```

### Option 3: Global Installation (pip)

For system-wide installation without cloning:

```bash
# Clone first
git clone https://github.com/brian-a-au/cja_auto_sdr.git
cd cja_auto_sdr

# Install globally (no venv needed after this)
pip install .

# Now usable from anywhere
cja_auto_sdr --version
```

### Option 4: Legacy pip with Virtual Environment

```bash
# Clone the repository
git clone https://github.com/brian-a-au/cja_auto_sdr.git
cd cja_auto_sdr

# Create virtual environment
python -m venv .venv

# Activate
source .venv/bin/activate  # macOS/Linux
# .venv\Scripts\activate   # Windows PowerShell

# Install dependencies from pyproject.toml
pip install .
```

### Option 5: Windows Native Setup (Recommended for Windows Users)

If you encounter issues with `uv` on Windows (especially NumPy import errors), use this native Python approach:

**Step 1: Verify Python Installation**

```text
# Check Python version (must be 3.11+)
python --version

# Verify Python is from python.org, not Microsoft Store
python -c "import sys; print(sys.executable)"
# Should show: C:\Users\YourName\AppData\Local\Programs\Python\...
# NOT: C:\Users\YourName\AppData\Local\Microsoft\WindowsApps\...
```

> **Note:** If Python is from Microsoft Store, uninstall it and reinstall from [python.org](https://www.python.org/downloads/). Check "Add Python to PATH" during installation.

**Step 2: Clone and Setup**

```text
# Clone the repository
git clone https://github.com/brian-a-au/cja_auto_sdr.git
cd cja_auto_sdr

# Create virtual environment
python -m venv .venv

# Activate virtual environment
.venv\Scripts\activate

# Upgrade pip
python -m pip install --upgrade pip

# Install core dependencies
pip install cjapy>=0.3.2.post1 pandas>=2.3.3 xlsxwriter>=3.2.9 tqdm>=4.66.0 numpy>=2.2.0 python-dotenv>=1.2.0 requests>=2.31.0

# Optional: Install scipy for clustering support (--cluster flag)
pip install scipy>=1.14.0

# Or via uv with extras (use double quotes on Windows PowerShell):
# macOS/Linux:  uv pip install 'cja-auto-sdr[clustering]'
# Windows:      uv pip install "cja-auto-sdr[clustering]"

# Install the tool in development mode
pip install -e .
```

**Step 3: Verify Installation**

```text
# Test imports
python -c "import numpy; print(f'NumPy: {numpy.__version__}')"
python -c "import pandas; print(f'Pandas: {pandas.__version__}')"
python -c "import cjapy; print('cjapy: OK')"

# Test the tool
cja_auto_sdr --version
# Or if the console script was installed:
cja_auto_sdr --version
```

**Step 4: Run the Tool**

```text
# Option 1: Run the script directly (most reliable)
cja_auto_sdr --list-dataviews
cja_auto_sdr dv_YOUR_DATA_VIEW_ID

# Option 2: Use the console script (if installation succeeded)
cja_auto_sdr --list-dataviews
cja_auto_sdr dv_YOUR_DATA_VIEW_ID

# Option 3: Use full path to Python in venv
.venv\Scripts\cja_auto_sdr.exe --version
```

**Common Windows Issues:**

| Issue | Solution |
|-------|----------|
| `uv run` doesn't work | Use `cja_auto_sdr` instead |
| NumPy ImportError | Reinstall with `pip install --only-binary :all: numpy` |
| Permission denied | Run PowerShell as Administrator or use `Set-ExecutionPolicy RemoteSigned` |
| Module not found | Ensure venv is activated: `.venv\Scripts\activate` |
| Wrong Python version | Specify Python explicitly: `py -3.11 -m venv .venv` or higher |

## Credential Configuration

> **Important:** Your Adobe Developer Console project must have **both** APIs configured:
> - **Customer Journey Analytics API** - Required for core SDR functionality
> - **Experience Platform (AEP) API** - Associates your service account with an Experience Platform product profile (required for CJA API authentication)
>
> See the [Quickstart Guide](QUICKSTART_GUIDE.md#15-add-the-adobe-experience-platform-aep-api) for detailed setup instructions.

You have two options for configuring credentials:

### Option 1: Environment Variables (Recommended for Production)

The environment variables come before `.env` and `config.json` in the lookup. This is the recommended approach for:
- CI/CD pipelines
- Docker containers
- Production deployments
- Shared development environments

Create a `.env` file in the folder where you run the tool (or set environment variables directly):

```bash
# OAuth Server-to-Server Authentication (Required)
ORG_ID=your_org_id@AdobeOrg
CLIENT_ID=your_client_id
SECRET=your_client_secret
SCOPES=your_scopes_from_developer_console

# Optional
# SANDBOX=your_sandbox_name
```

The tool reads `.env` on every install, because `python-dotenv` is a required dependency. It reads the file in the working folder only, as a source of its own, and does not put its values into the environment. See [.env File Format](CONFIGURATION.md#env-file-format).

See `.env.example` for a complete template.

### Option 2: Configuration File

Create a `config.json` file in your current working directory (default path), or pass `--config-file` to use a different location:

```bash
# Copy the example template
cp config.json.example config.json

# Or generate a sample config
uv run cja_auto_sdr --sample-config
```

Then edit with your credentials:

```json
{
  "org_id": "your_org_id@AdobeOrg",
  "client_id": "your_client_id",
  "secret": "your_client_secret",
  "scopes": "your_scopes_from_developer_console"
}
```

### Configuration Fields

| Field | Description | Required |
|-------|-------------|----------|
| `org_id` | Adobe Organization ID (from Developer Console) | Yes |
| `client_id` | Client ID from your integration | Yes |
| `secret` | Client Secret from your integration | Yes |
| `scopes` | OAuth scopes | Recommended |
| `sandbox` | Sandbox name (optional) | No |

## Project Structure

```
cja_auto_sdr/
├── src/
│   └── cja_auto_sdr/         # Main package (src-layout)
│       ├── generator.py      # Main SDR generator
│       └── inventory/        # Inventory subpackage
├── scripts/                  # Utility scripts
├── .venv/                    # Virtual environment (created by uv)
├── logs/                     # Log files (created automatically)
├── docs/                     # Documentation
├── tests/                    # Test suite
├── pyproject.toml            # Project configuration
├── uv.lock                   # Dependency lock file
├── config.json               # Your CJA credentials (DO NOT COMMIT)
├── .env                      # Environment variables (DO NOT COMMIT)
└── README.md
```

## Security Best Practices

### Files to Never Commit

Add to your `.gitignore`:

```gitignore
# Credentials
config.json
.env

# Generated files
.venv/
logs/
*.xlsx
```

### Credential Security

- Never commit `config.json` or `.env` to version control
- Use service accounts for automated runs
- Rotate credentials periodically
- Restrict access to sensitive data views

## Dependencies

All dependencies are managed through `pyproject.toml`:

```toml
[project]
name = "cja-auto-sdr"
dynamic = ["version"]  # Version read from src/cja_auto_sdr/core/version.py
requires-python = ">=3.11"
dependencies = [
    "cjapy>=0.3.2.post1",
    "numpy>=2.2.0,!=2.4.0",
    "pandas>=2.3.3,<4",
    "xlsxwriter>=3.2.9",
    "tqdm>=4.66.0",
    "python-dotenv>=1.2.0",
    "requests>=2.31.0",
    "idna>=3.15",
    "urllib3>=2.7.0",
]

[project.optional-dependencies]
clustering = ["scipy>=1.14.0"]
env = ["python-dotenv>=1.2.0"]
completion = ["argcomplete>=3.0.0"]
notion = ["notion-client>=3.0.0"]
full = ["scipy>=1.14.0", "python-dotenv>=1.2.0", "argcomplete>=3.0.0", "notion-client>=3.0.0"]

[dependency-groups]
dev = [
    "pytest>=9.0.3",
    "pytest-cov>=4.1.0",
    "pytest-xdist>=3.6.0",
    "coverage>=7.0",
    "pyyaml>=6.0",
    "ruff>=0.9.0",
    # Type check (`uv run mypy`). The stub packages describe the libraries that ship no types.
    "mypy>=1.18",
    "pandas-stubs>=2.3.3",
    "types-requests>=2.32",
    "types-tqdm>=4.67",
    "openpyxl>=3.1.0",
    "notion-client>=3.0.0",
    "httpx>=0.27",
    "markdown-it-py>=4.0",
    "jsonschema>=4.0",
    "apache-ossie",
]
build = ["hatchling"]
readme-check = ["markdown-it-py>=4.0"]
```

### Core Dependencies

| Package | Purpose |
|---------|---------|
| `cjapy` | CJA API wrapper |
| `pandas` | Data manipulation |
| `xlsxwriter` | Excel generation |
| `tqdm` | Progress bars |
| `python-dotenv` | Read the credential and the Notion settings from `.env` in the working folder |
| `requests` | Sign-in request of `--profile-test`. `cjapy` already requires it, so it adds no package to an install |

### Optional Dependencies

| Extra | Package | Purpose |
|-------|---------|---------|
| `clustering` | `scipy` | Hierarchical clustering for `--cluster` flag |
| `env` | `python-dotenv` | Kept so that `cja-auto-sdr[env]` still installs. `python-dotenv` is a required dependency since v3.14.0 |
| `completion` | `argcomplete` | Shell tab completion |
| `notion` | `notion-client` | Publish reports to Notion |
| `full` | All of the above | Install everything |

### Installing Optional Extras

```bash
# macOS/Linux (single quotes)
uv pip install 'cja-auto-sdr[clustering]'
uv pip install 'cja-auto-sdr[env]'
uv pip install 'cja-auto-sdr[full]'

# Windows PowerShell (double quotes required)
uv pip install "cja-auto-sdr[clustering]"
uv pip install "cja-auto-sdr[env]"
uv pip install "cja-auto-sdr[full]"

# For development with all features (all platforms)
uv sync --extra clustering
```

## Verifying Installation

### Check Python Version

```bash
python3 --version
```

Expected output: `Python 3.11.x` or higher

### Check uv Installation

```bash
uv --version
```

### Verify Dependencies

```bash
uv pip list
```

Expected packages: `cjapy`, `pandas`, `xlsxwriter`, `tqdm`, `python-dotenv`, `requests`

### Validate Configuration

```bash
# Test config and API connectivity (no data view required)
uv run cja_auto_sdr --validate-config

# Or dry-run with a specific data view
uv run cja_auto_sdr dv_12345 --dry-run
```

### List Available Data Views

```bash
uv run cja_auto_sdr --list-dataviews
```

## Updating Dependencies

```bash
# Update all dependencies
uv sync --upgrade

# Update specific package
uv add --upgrade cjapy

# Reinstall everything
uv sync --reinstall
```

## Next Steps

- [Configuration Guide](CONFIGURATION.md) - Detailed config.json and environment variable reference
- [CLI Reference](CLI_REFERENCE.md) - Learn all command-line options
- [Troubleshooting](TROUBLESHOOTING.md) - If you encounter issues

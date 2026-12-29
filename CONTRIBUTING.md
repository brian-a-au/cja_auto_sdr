# Contributing to cja_auto_sdr

Thanks for your interest. This project has a narrow scope on purpose. It
generates Solution Design Reference (SDR) documents from Adobe Customer Journey
Analytics data views, and it tracks how those documents change over time.

Please open an issue to discuss a new feature before you write code for it.
Small fixes and documentation corrections can go straight to a pull request.

By taking part, you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
Report security issues privately as described in [SECURITY.md](SECURITY.md). Do
not put a vulnerability, Adobe credentials, or customer data view data in a
public issue or pull request.

The rest of this guide explains how to set up the project, what checks a change
must pass, and how to open a pull request.

## Before you start

Never include real credentials, `config.json`, `.env` files, profile contents,
or output from a real Adobe organization in an issue, a pull request, or a test
fixture. Use made up IDs and names instead.

## Set up

The project uses [uv](https://github.com/astral-sh/uv) and supports Python 3.11
and newer.

```bash
git clone https://github.com/brian-a-au/cja_auto_sdr.git
cd cja_auto_sdr
uv sync --all-extras
```

You do not need Adobe credentials to run the test suite. The tests mock the API.

Run the tool from the checkout with `uv run cja_auto_sdr`.

These are the main folders:

| Folder | Content |
|--------|---------|
| `src/cja_auto_sdr/` | The tool. `generator.py` holds the main flow |
| `src/cja_auto_sdr/api/` | Requests to Adobe, retries and quality checks |
| `src/cja_auto_sdr/cli/` | Command line options and commands |
| `src/cja_auto_sdr/core/` | Credentials, profiles, logging and shared helpers |
| `src/cja_auto_sdr/diff/`, `inventory/`, `org/` | Comparison, inventories and the org report |
| `src/cja_auto_sdr/output/`, `pipeline/` | Output formats, and runs of one or more data views |
| `tests/`, `scripts/` | Tests, and tools for the project |
| `docs/`, `examples/`, `sample_outputs/`, `tools/` | Guides, example scripts, example files, and tool manifests for agents |

## Code rules

- Code in `src/`, `tests/`, and `scripts/` must run on Python 3.11. Do not use
  syntax or standard library features added after 3.11.
- Every module under `src/` starts with `from __future__ import annotations`.
- Keep a change focused on one problem. A pull request that fixes one thing is
  easier to review than one that fixes several.

[AGENTS.md](AGENTS.md) describes the CLI contract that automation and coding
agents depend on, e.g., exit codes and output formats. If your change touches
that contract, update AGENTS.md in the same pull request.

## Checks to run

Run these before you open a pull request. CI runs the same checks.

```bash
uv run python scripts/check_all.py
uv run pytest tests/ -x -q
```

The first command runs every static check of CI at the same time, with the same
commands and tool versions. It takes a few seconds. With `--fix` it also repairs
what a tool can repair: the format, the lockfile and the test counts in
`tests/README.md`.

`mypy` checks the types in `src/` and must report no errors. There is no list of
accepted errors. When it reports one, correct the type or handle the `None`. Use
`# type: ignore[code]` only when neither is possible, and write the reason on the
same line or on the line above. cjapy ships no types, so the methods that the
tool calls are described in `typings/cjapy/`. Add a method there before you use
it. It runs a second time for the code paths of Windows.

Do not use `Any` for a parameter or a return value in `src/`, and read JSON with
`load_json()` or `parse_json()` from `core/json_io.py`. mypy checks nothing on a
value of type `Any`, and past bugs came from there.

### Code rules

Many past bugs had the same cause: new code did not use a helper that already
existed. `scripts/check_code_rules.py` finds this kind of mistake in `src/`. Each
rule has a code, e.g., `CJA002`. Run the script with `--list` to read the reason
of each rule and what to use instead. Ruff does the same for single functions,
e.g., `json.dumps` and `os.replace`. The banned functions and their replacements
are in `pyproject.toml` under `banned-api`.

If a rule does not apply to a line, add a comment with the code and the reason,
on the same line or on the line above:

```python
# cja-rule: allow CJA002 the file is a log that grows
```

A comment without a reason is an error. A comment that is no longer needed is an
error too, so remove it. For a ruff rule, use `# noqa: TID251 - reason`.

To add a rule, write one function with `@rule("CJA0NN")` and a docstring in the
script. Then add one bad and one good example to
`tests/test_check_code_rules.py`, and the row that
`scripts/check_code_rules.py --table` prints to the table in `CLAUDE.md`. Add a
rule only when it finds a real past bug and reports few correct lines.

The unit suite must keep at least 95% coverage. Add tests for new behavior and
for each bug you fix.

If you add or remove tests, run `scripts/check_all.py --fix` to refresh the test
counts. If you add a new test file, also add a row for it to the table in
[tests/README.md](tests/README.md). That file also explains the rules for tests,
e.g., a test must not use the network or write outside its temporary folder.

## Documentation

If you add or change a CLI flag, update the docs that describe it. A new option
always needs a row in `docs/CLI_REFERENCE.md`, and a test checks this. The other
usual places are:

- The guide for that feature, e.g., `docs/DIFF_COMPARISON.md`
- `docs/QUICK_REFERENCE.md`, if many users need the option
- The manifests in `tools/`, if agents need it

Explain each topic in one page only, and link to it from the others.

Add a short entry for user facing changes under the `[Unreleased]` heading in
[CHANGELOG.md](CHANGELOG.md).

## Pull requests

1. Create a branch from `main`, e.g., `feature/short-name`.
2. Make your change and run the checks above.
3. Open a pull request against `main`. Describe what you changed, why you
   changed it, and how you tested it.

The `main` branch is protected. A pull request can merge only after the
required checks pass and the branch is up to date with `main`.

## Releases

The maintainer handles version bumps and releases to PyPI. Contributors do not
need to change the version number. The full process is in
[RELEASING.md](RELEASING.md).

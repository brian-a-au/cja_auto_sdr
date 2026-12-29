# Tool Manifests

This folder has JSON manifests that describe `cja_auto_sdr` as tools for function calling in agent frameworks.

| File | Tool name | Purpose |
|------|-----------|---------|
| [`cja_sdr_config.json`](cja_sdr_config.json) | `cja_sdr_config` | Preflight: check the credentials and the connection |
| [`cja_sdr_discover.json`](cja_sdr_discover.json) | `cja_sdr_discover` | List data views, connections, datasets and components |
| [`cja_sdr_generate.json`](cja_sdr_generate.json) | `cja_sdr_generate` | Write the SDR or a quality report of one data view |
| [`cja_sdr_diff.json`](cja_sdr_diff.json) | `cja_sdr_diff` | Compare data views and snapshots |
| [`cja_sdr_governance.json`](cja_sdr_governance.json) | `cja_sdr_governance` | Write an org report |

A manifest only describes the parameters. Your wrapper starts the CLI. The exit codes and the errors are in [AGENTS.md](../AGENTS.md).

## Applicability of Parameters

Not every parameter fits every `command` value.

| Tool | Rules |
|------|-------|
| `cja_sdr_config` | `config_json` applies to `config_status` and `show_config`, and not to `validate_config` |
| `cja_sdr_discover` | `data_view_id` is required for `describe_dataview`, `list_metrics`, `list_dimensions`, `list_segments` and `list_calculated_metrics`. The other commands do not use it |
| `cja_sdr_generate` | `quality_report` writes only the issues and no SDR. `snapshot` saves only a snapshot and no SDR. `json_typed` needs the format `json` |
| `cja_sdr_diff` | `diff` needs `source` and `target`. `diff_snapshot` needs `source` and `snapshot`. `compare_with_prev` needs `source`. `compare_snapshots` needs `compare_snapshots_source` and `compare_snapshots_target` |
| `cja_sdr_governance` | `duplicate_threshold` is a number of pairs, and `isolated_threshold` is a share from 0.0 to 1.0. They change the exit code only with `fail_on_threshold` |

Use exact data view IDs, not names. `cja_sdr_discover` with `list_dataviews` gives the IDs.

## Where the Output Goes

`agent_mode` stands for the format `json`, the output `-` and JSON logs. A parameter that you set yourself wins.

| Parameter | Use |
|-----------|-----|
| `output` | `-` or `stdout` sends JSON to stdout. For an SDR, a quality report, a list or an org report, it can also be a file path. For a diff, use `diff_output` for a file path |
| `diff_output` | The file for a diff in the formats `console`, `json`, `markdown`, `html` or `excel`, and for the text of `format_pr_comment` |
| `output_dir` | The folder for files with automatic names. The formats that write several files always use it for an SDR: `csv`, `ossie`, `all`, `reports`, `data` and `ci` |
| `run_summary_json` | The path of the [run summary](../docs/AGENT_AUTOMATION.md#run-summary), the option `--run-summary-json`. Use a file, because stdout has the main output |

## Example: A Sequence of Calls

Check the setup, find the data view, and then write the SDR with a quality gate:

```json
[
  {"tool": "cja_sdr_config", "parameters": {"command": "validate_config"}},
  {"tool": "cja_sdr_discover", "parameters": {"command": "list_dataviews", "agent_mode": true}},
  {
    "tool": "cja_sdr_generate",
    "parameters": {
      "data_view_id": "dv_12345",
      "agent_mode": true,
      "fail_on_quality": "HIGH",
      "run_summary_json": "/tmp/summary.json"
    }
  }
]
```

Stop when the first call does not exit 0.

## Example: A Generic Wrapper

1. Load the manifest and check the parameters against `parameters.properties`.
2. Turn `command` into an option, e.g. `list_dataviews` into `--list-dataviews`. For an inspection command, the data view ID follows the option.
3. Turn each other name into an option with hyphens, e.g. `fail_on_quality` into `--fail-on-quality`. Write a parameter with `true` as an option without a value, and leave out a parameter with `false`.
4. Handle the names that differ from the CLI, as in the table below.
5. Run the command, and read stdout, stderr and the exit code.

| Parameter | On the command line |
|-----------|---------------------|
| `data_view_id` of `cja_sdr_generate` | First argument, without an option |
| `source`, `target` | The two values after `--diff`. For `diff_snapshot` and `compare_with_prev`, `source` is the first argument |
| `snapshot` of `cja_sdr_diff` | The value after `--diff-snapshot` |
| `compare_snapshots_source`, `compare_snapshots_target` | The two values after `--compare-snapshots` |
| `filter_pattern`, `exclude_pattern` | `--filter`, `--exclude` |
| `config_json` with `show_config` | `--show-config --format json` |
| All parameters of `cja_sdr_governance` | Add `--org-report` |

```text
{"command": "list_dataviews", "agent_mode": true}
["cja_auto_sdr", "--list-dataviews", "--agent-mode"]
```

Python programs can use [`scripts/orchestrator.py`](../scripts/orchestrator.py) for the SDRs of several data views. It is not a tool for function calling.

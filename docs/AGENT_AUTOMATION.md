# Agent Automation Guide

This guide explains how to run `cja_auto_sdr` without a person, e.g. in a scheduled job, in CI or from an AI agent.

The contract is in [AGENTS.md](../AGENTS.md): the commands, the exit codes, `--agent-mode` and the rules for stdout and stderr. Read it first. This guide adds what you need to build a job around the commands.

- [Choose an Interface](#choose-an-interface)
- [Prepare the Credentials](#prepare-the-credentials)
- [Check the Setup First](#check-the-setup-first)
- [Save the Output](#save-the-output)
- [Run Summary](#run-summary)
- [Advisories](#advisories)
- [Schedules](#schedules)
- [Send a Notification](#send-a-notification)
- [Troubleshooting](#troubleshooting)

## Choose an Interface

| You need | Use |
|----------|-----|
| The result of one command as JSON | `--agent-mode`, or `--format json --output -` |
| Nested settings as real JSON values | `--agent-mode --json-typed`. See [Typed JSON](OUTPUT_FORMATS.md#typed-json---json-typed) |
| Facts about the run, e.g. the state of each data view | `--run-summary-json FILE` |
| Function calling from an LLM framework | The manifests in [`tools/`](../tools/README.md) |
| SDRs of several data views from Python | [`scripts/orchestrator.py`](../scripts/orchestrator.py) |
| A step list for one task | The [playbooks](agent-playbooks/README.md) |
| A model of the data view for an AI agent | `--format ossie`. See [Apache Ossie Format](OSSIE.md) |

`--agent-mode` gives JSON for generation, for the `--list-*` commands, for `--describe-dataview`, for diffs and for org reports. For other commands, the support is partial. `--version` and `--completion` accept the option and ignore it, and `--interactive` refuses it.

## Prepare the Credentials

Give the job its own Adobe credentials, and put them into environment variables from the secret store of your platform. This example uses AWS:

```bash
export ORG_ID="your-org-id@AdobeOrg"
export CLIENT_ID="your-client-id"
export SECRET=$(aws secretsmanager get-secret-value --secret-id cja/prod/secret --query SecretString --output text)
export SCOPES="your-scopes"
```

- All four variables are required. When one is missing, every command that needs credentials stops with exit code 1.
- The tool only reads from CJA, so read access is enough.
- Do not write secrets into scripts or commit them. Do not print the variables in a log.

For several organizations, use one [profile](CONFIGURATION.md#profile-management) for each.

## Check the Setup First

```bash
cja_auto_sdr --validate-config || { echo "The setup is not ready"; exit 1; }
```

This signs in and calls the API. It exits 0 or 1, and it writes the reason as text on stdout. It never writes JSON.

Two commands report the credential source as JSON, without an API call:

| Command | JSON |
|---------|------|
| `--show-config --format json` | Every source that has a value, the source in use, and all problems. The [Configuration Guide](CONFIGURATION.md#show-where-the-credential-comes-from) describes it |
| `--config-status --config-json` | The source in use, with the keys `source`, `source_type`, `profile`, `config_file`, `credentials` and `valid`, and `error` when there is a problem |

Both hide the secret and a part of the client ID. They show the organization ID in full. The JSON has many lines. To add one line for each run to a log file, use `jq`:

```bash
cja_auto_sdr --config-status --config-json | jq -c . >> audit.jsonl
```

A credential notice or warning can appear on stderr of any command. With `--agent-mode`, it is one JSON record. It has more keys than this example:

```json
{"level": "WARNING", "logger": "cja_auto_sdr.credentials", "message": "Other users of this computer can read the credential file ...", "code": "file_readable_by_others", "kind": "warning"}
```

## Save the Output

Get the IDs of the data views once, and use IDs in the job:

```bash
cja_auto_sdr --list-dataviews --agent-mode | jq '[.dataViews[] | {id, name}]'
```

Then save the result of each command:

```bash
# One SDR
cja_auto_sdr dv_12345 --agent-mode > sdr.json

# Several SDRs, one file for each data view
cja_auto_sdr dv_12345 dv_67890 --agent-mode --continue-on-error --output-dir ./reports

# A diff and an org report
cja_auto_sdr --diff dv_12345 dv_67890 --agent-mode > diff.json
cja_auto_sdr --org-report --agent-mode > org.json
```

Without `--continue-on-error`, a run with several data views stops at the first one that fails.

## Run Summary

```bash
cja_auto_sdr dv_12345 --agent-mode --run-summary-json summary.json > sdr.json
```

The summary is one JSON object, also for a run that fails. These are its most useful keys:

| Key | Content |
|-----|---------|
| `mode`, `status`, `exit_code` | What ran and how it ended |
| `inputs` | The data views that you gave, the IDs that the tool found for them, and `unresolved_data_view_inputs`, the names without a match |
| `results` | One entry for each data view, with `success`, the counts, `output_files`, `failure_code` and `failure_reason` |
| `result_counts` | The totals |
| `quality_gate_failed` | `true` when `--fail-on-quality` found an issue |
| `details` | More facts for some commands, e.g. `details.advisories` |

[Failure Codes](FAILURE_CODES.md) explains each `failure_code`.

## Advisories

The JSON of a diff and of an org report has an `advisories` block. It names findings and what to do about them, so that a job can decide without reading the full report.

```json
{
  "advisories": {
    "advisories_version": "1.0",
    "severity": "critical",
    "findings": [
      {
        "type": "governance_threshold_breach",
        "severity": "critical",
        "message": "One or more governance thresholds have been exceeded.",
        "details": { "count": 3, "violations": [...] },
        "recommended_actions": ["review_governance_thresholds", "remediate_threshold_breach"]
      }
    ],
    "summary": {"total_findings": 1, "by_severity": {"critical": 1}},
    "recommended_actions": ["review_governance_thresholds", "remediate_threshold_breach"]
  }
}
```

The last list has the actions of all findings, each one once. `severity` is the highest severity of the findings, or `info` when there are none. An advisory does not change the exit code.

| Finding | Severity | Meaning | `recommended_actions` |
|---------|----------|---------|-----------------------|
| `governance_threshold_breach` | critical | Org report: a threshold is exceeded | `review_governance_thresholds`, `remediate_threshold_breach` |
| `high_overlap` | warning | Org report: two data views share most of their components | `review_overlap_pairs`, `verify_intentional_duplicates` |
| `fetch_failures` | warning | Org report: the tool could not read some data views | `investigate_fetch_failures` |
| `metadata_hygiene` | warning | Org report: descriptions are missing, or data views are old | `add_descriptions`, `review_stale_views`, or both |
| `isolated_review` | info | Org report: a data view has many components that no other data view has | `review_isolated_views` |
| `drift_activity` | info | Org report with `--trending-window`: data views changed over time | `review_drift_activity`, `compare_recent_reports` |
| `breaking_changes` | critical | Diff: components were removed, or their type or schema path changed | `review_breaking_changes`, `update_downstream_dependencies` |
| `schema_changes` | warning | Diff: the breaking changes that change a type or a schema path | `review_schema_changes`, `validate_mappings` |
| `additions_only` | info | Diff: components were only added | `acknowledge_additive_change` |

## Schedules

The repository has complete examples that you can copy:

| File | Job |
|------|-----|
| [`examples/automation/weekly_sdr.sh`](../examples/automation/weekly_sdr.sh) | SDRs every week |
| [`examples/automation/daily_drift_check.sh`](../examples/automation/daily_drift_check.sh) | A comparison with the last snapshot every day |
| [`examples/automation/quarterly_maintenance.sh`](../examples/automation/quarterly_maintenance.sh) | New baselines, an org report and the removal of old snapshots |
| [`examples/github-actions/cja-sdr-audit.yml`](../examples/github-actions/cja-sdr-audit.yml) | An audit in GitHub Actions |
| [`examples/agent-workflows/`](../examples/agent-workflows/) | Workflows that read the advisories |

The [Batch Processing Guide](BATCH_PROCESSING_GUIDE.md) explains schedules with cron and other tools.

`scripts/orchestrator.py` makes the SDRs of several data views and writes one JSON object with all results. It takes the IDs from the command line, from the variable `DATA_VIEWS`, or from the API with `--discover`. It stops a command after 300 seconds, and `--timeout` changes this.

```bash
uv run python scripts/orchestrator.py --discover --timeout 600
```

## Send a Notification

Use the exit code to decide who gets a message. This job reports an exceeded threshold to a chat channel:

```bash
cja_auto_sdr --org-report --agent-mode --duplicate-threshold 5 --fail-on-threshold \
  --run-summary-json summary.json > report.json
EXIT=$?

if [ "$EXIT" -eq 2 ] && [ "$(jq -r .mode summary.json)" != "unknown" ]; then
  ACTIONS=$(jq -r '.advisories.recommended_actions | join(", ")' report.json)
  jq -n --arg text "CJA governance threshold exceeded. Next: $ACTIONS" '{text: $text}' |
    curl -s -X POST "$SLACK_WEBHOOK" -H 'Content-Type: application/json' -d @-
elif [ "$EXIT" -ne 0 ]; then
  echo "The org report failed with exit code $EXIT" >&2
  exit 1
fi
```

A wrong command line exits 2 as well. The mode `unknown` in the summary tells the two cases apart.

To publish results in Notion, see the [Notion Setup Guide](NOTION_SETUP.md).

## Troubleshooting

| Symptom | What to do |
|---------|------------|
| `error_type` is `configuration_error` | Check the credentials with `--show-config` |
| `error_type` is `connectivity_error` | Check the network and the access to the data view. For HTTP 429, lower `--workers` and try again later |
| `error_type` is `data_view_lookup_error` | The data view ID is wrong, or the credential has no access to it |
| `error_type` is `output_error` | The path of `--output` is a folder, or you cannot write there |
| `error_type` is `not_processed` | The run stopped at an earlier data view. Correct that one, or add `--continue-on-error` |
| `error_type` is `ambiguous_name` | Several data views have this name. Use the ID |
| The output of `--output -` is not JSON | Add `--format json`. Without it, an org report writes text |
| Exit code 0 although a threshold is exceeded | Add `--fail-on-threshold` |
| The JSON has no `advisories` block | Only diffs and org reports have it |

## See Also

- [CLI Reference](CLI_REFERENCE.md)
- [Troubleshooting](TROUBLESHOOTING.md)

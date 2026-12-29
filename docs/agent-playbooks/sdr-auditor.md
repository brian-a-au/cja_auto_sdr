# SDR Auditor

## Purpose

This playbook reviews all data views of an organization and sorts the findings by severity.

## When To Use

- As a regular review, e.g. every month
- After a migration that added data views
- Before a large change of the data views

## Inputs

- Credentials: see [AGENTS.md](../../AGENTS.md#credentials)
- Optional: the highest number of similar pairs that you accept (`--duplicate-threshold`)
- Optional: the highest share of isolated components that you accept, from 0.0 to 1.0 (`--isolated-threshold`)

## Constraints

- The playbook only reports. It changes nothing in CJA.
- The report leaves out a data view that it could not read, and names it in a `fetch_failures` finding.
- An advisory alone does not change the exit code.

## Primary CLI Flows

**1. Make the report.**

```bash
uv run cja_auto_sdr --org-report --agent-mode > org-audit.json
```

**2. Or make the report with a gate.**

```bash
uv run cja_auto_sdr --org-report --agent-mode \
  --duplicate-threshold 5 --fail-on-threshold > org-audit.json
```

**3. Read the findings, with the critical ones first.**

```bash
jq '.advisories.findings[] | select(.severity == "critical")' org-audit.json
```

Each finding has `type`, `severity`, `message`, `details` and `recommended_actions`. The [Agent Automation Guide](../AGENT_AUTOMATION.md#advisories) explains the types.

**4. Look at the changes over time.**

```bash
uv run cja_auto_sdr --org-report --trending-window 10 --agent-mode > org-trend.json
```

The number means the last 10 cached org-report snapshots, not 10 days.

**5. Look at one data view in detail.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --agent-mode --json-typed > sdr.json
```

`--json-typed` gives nested fields such as `fieldDefinition` as real JSON. See [Typed JSON](../OUTPUT_FORMATS.md#typed-json---json-typed).

## Success Criteria

- Exit code 0 means that the report is complete.
- If `--fail-on-threshold` is used, exit code 2 indicates a configured governance threshold breach.
- The JSON has at least one data view.

## Follow-Up Actions

- **Critical findings:** tell the owners of the data views.
- **Warnings:** put them on the list for the next review.
- **Quality issues of one data view:** use `quality-monitor.md`.

# Onboarding Guide

## Purpose

This playbook checks a new setup, finds a data view, and makes the first SDR and a first snapshot.

## When To Use

- On a new computer or in a new CI environment
- After you changed the credentials
- Before you build a job around the tool

## Inputs

- Credentials: see [AGENTS.md](../../AGENTS.md#credentials)
- Optional: a data view ID. Step 2 lists the IDs

## Constraints

- The computer needs network access to the Adobe APIs.
- The credentials need read access to at least one data view.
- The playbook changes nothing in CJA.

## Primary CLI Flows

**1. Check the credentials and the connection.**

```bash
uv run cja_auto_sdr --validate-config
```

On exit code 1, read the text on stdout. `uv run cja_auto_sdr --show-config` shows where the credentials come from.

**2. List the data views and choose an ID.**

```bash
uv run cja_auto_sdr --list-dataviews --agent-mode
```

**3. Look at the data view.**

```bash
uv run cja_auto_sdr --describe-dataview <DATA_VIEW_ID>
```

**4. Make the SDR as an Excel file.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --agent-mode --format excel \
  --output ./reports/initial-sdr.xlsx \
  --run-summary-json ./reports/initial-sdr-summary.json
```

**5. Save a first snapshot for later comparisons.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --snapshot ./snapshots/<DATA_VIEW_ID>_baseline.json
```

**6. Optional: save the credentials as a profile.** A person must do this step, because it asks questions.

```bash
uv run cja_auto_sdr --profile-add production
```

## Success Criteria

- Steps 1 to 5 exit 0.
- Step 2 lists at least one data view.
- The Excel file and the snapshot exist.

## Follow-Up Actions

- Move the credentials of a job into a secret store.
- Schedule `sdr-auditor.md` and `snapshot-manager.md`.

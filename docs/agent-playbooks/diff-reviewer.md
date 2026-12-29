# Diff Reviewer

## Purpose

This playbook compares two states of a data view and finds the changes that can break a report.

## When To Use

- After a deployment, to see whether only the expected changes happened
- Before you approve a change of a data view
- On a schedule, to find changes that nobody announced

## Inputs

One of these:

- Two snapshot files. This needs no credentials.
- A data view ID and an older snapshot of it. For the credentials, see [AGENTS.md](../../AGENTS.md#credentials).

Optional: `--changes-only` leaves out unchanged components, and `--warn-threshold <percent>` gives exit code 3 above this share of changes.

## Constraints

- `--compare-snapshots` compares files. `--diff` compares two live data views.
- The tool matches components by ID. A new name is a modification, and a new ID is a removal and an addition.
- The playbook does not save snapshots. Use `snapshot-manager.md` for this.

## Primary CLI Flows

**1. Compare two snapshot files, with the older one first.**

```bash
uv run cja_auto_sdr --compare-snapshots before.json after.json --agent-mode > diff.json
```

**2. Or compare a data view with its latest snapshot.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --compare-with-prev --agent-mode > diff.json
```

**3. Read the result.**

- `summary.has_changes` and `summary.total_changes` say whether there are changes.
- `metric_diffs` and `dimension_diffs` have one entry for each component.
- `advisories.findings` has a finding with the type `breaking_changes` when a component was removed or when its type or schema path changed.

```bash
jq '.advisories.findings[] | select(.type == "breaking_changes") | .details.changes' diff.json
```

## Success Criteria

- Exit code 0, 2, or 3 means that the comparison is complete. 0 means no changes, 2 means changes, and 3 means more changes than the threshold allows.
- The JSON has the key `summary`.

## Follow-Up Actions

- **Breaking changes:** stop the deployment and tell the owner of the data view.
- **Other changes:** ask whether the change was planned.
- **No changes:** nothing to do.

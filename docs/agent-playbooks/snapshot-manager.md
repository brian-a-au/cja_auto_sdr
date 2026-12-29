# Snapshot Manager

## Purpose

This playbook saves the state of data views as snapshot files, and lists, compares and deletes these files.

## When To Use

- Before and after a change of a data view
- On a schedule, to have a history
- When the snapshot folder has too many files

## Inputs

- A data view ID
- Credentials: see [AGENTS.md](../../AGENTS.md#credentials)
- Optional: the snapshot folder (`--snapshot-dir`), which is `./snapshots` without the option

## Constraints

- Snapshots are local files. The tool does not upload them.
- `--prune-snapshots` deletes files. Run it with `--dry-run` first.
- `--compare-with-prev` needs an older snapshot of the data view.

## Primary CLI Flows

**1. Save a snapshot before and after the change.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --snapshot ./snapshots/before.json
uv run cja_auto_sdr <DATA_VIEW_ID> --snapshot ./snapshots/after.json
```

**2. List the snapshots.** Each entry has `filename`, `created_at` and `data_view_id`.

```bash
uv run cja_auto_sdr --list-snapshots <DATA_VIEW_ID> --agent-mode
```

**3. Compare the two files.**

```bash
uv run cja_auto_sdr --compare-snapshots ./snapshots/before.json ./snapshots/after.json --agent-mode > diff.json
```

**4. Save a snapshot with the date in a scheduled job.**

```bash
uv run cja_auto_sdr <DATA_VIEW_ID> --snapshot "./snapshots/<DATA_VIEW_ID>_$(date +%Y%m%d).json"
```

**5. Delete old snapshots.** The first command only lists the files.

```bash
uv run cja_auto_sdr --prune-snapshots --keep-last 20 --dry-run
uv run cja_auto_sdr --prune-snapshots --keep-last 20
```

## Success Criteria

- Saving a snapshot exits 0, and the list shows the new file.
- A comparison exits 0 without changes and 2 with changes.
- After a cleanup, the list no longer shows the deleted files.

## Follow-Up Actions

- Review the changes with `diff-reviewer.md`.
- To keep snapshots in Git, see [Git Integration](../GIT_INTEGRATION.md).

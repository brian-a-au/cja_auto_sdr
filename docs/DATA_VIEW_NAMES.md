# Data View Names

This page explains how to use a data view name in place of its ID, and what happens when a name matches several data views or none.

```bash
cja_auto_sdr "Production Analytics"
cja_auto_sdr dv_12345 "Staging Analytics"
cja_auto_sdr --diff "Production Analytics" "Staging Analytics"
cja_auto_sdr --list-metrics "Production Analytics"
```

A value that starts with `dv_` is an ID. Every other value is a name. Put a name with spaces in quotes. In Bash and Zsh, use single quotes when the name has a `$` or a `!`.

To see the names and IDs, run `cja_auto_sdr --list-dataviews`.

You need an ID for `--watch` and for the filters of `--list-snapshots` and `--prune-snapshots`. In a script, an ID is safer than a name, because a person can rename a data view.

## Choose How Names Are Compared

`--name-match` has three modes:

| Mode | What matches |
|------|--------------|
| `exact` (default) | The whole name, with the same upper and lower case |
| `insensitive` | The whole name, in any case |
| `fuzzy` | The exact name. If there is none, the name in any case. If there is none, the most similar name |

A part of a name never matches in the first two modes, and there are no wildcards.

```bash
cja_auto_sdr "production analytics" --name-match insensitive
cja_auto_sdr "Prodction Analytics" --name-match fuzzy
```

`fuzzy` counts how many letters differ. It accepts a name when this number is at most half the length of the name that you typed, plus 2. This is a wide limit, so a short name can match a wrong data view. The tool prints what it chose:

```text
WARNING - Name 'Prodction Analytics' fuzzy-matched to 'Production Analytics' (distance: 1)
```

Use `fuzzy` when you type a command yourself, and not in a script.

## When a Name Matches Several Data Views

Names in CJA are not always unique. What happens depends on the command.

**Commands that accept several data views** use all of them. These are SDR generation, `--quality-report`, `--inventory-summary`, `--stats` and `--dry-run`:

```text
Data view name resolution:
  ✓ 'Test Environment' → 2 matching data views:
      - dv_11111
      - dv_22222
```

**Commands that need one data view** ask you to choose. These are `--diff`, `--snapshot`, `--diff-snapshot`, `--compare-with-prev` and the inspection commands such as `--list-metrics`. Outside a terminal, or when the output is for a program, they do not ask. They exit 1 and list the IDs:

```text
ERROR: Name 'Test Environment' is ambiguous — matches 2 data views:
  • dv_11111
  • dv_22222

Please specify the exact data view ID instead of the name.
```

As JSON, this error has the `error_type` `ambiguous_name`, and `matches` has the IDs.

## When a Name Is Not Found

The tool shows up to three similar names:

```text
ERROR - Data view name 'production analytics' not found in accessible data views
ERROR -   → Did you mean 'Production Analytics'? (case mismatch)
```

- When no name was found, nothing runs and the exit code is 1.
- When only some names were found, the tool processes these data views. Then it names the others and exits 1.

For a program, the error is a JSON line with the `error_type` `not_found`, and `unresolved_data_view_inputs` has the names. The [run summary](CLI_REFERENCE.md#run-summary) has the same list.

If the name exists in CJA but not in `--list-dataviews`, your credential has no access to it. See [Data View Errors](TROUBLESHOOTING.md#data-view-errors). A failed sign-in also stops the search. The tool then reports the sign-in error and not a missing name.

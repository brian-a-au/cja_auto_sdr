# Apache Ossie Format

This page describes the two files that `--format ossie` writes for a data view.

[Apache Ossie](https://github.com/apache/ossie) (incubating) is a specification for semantic models that does not depend on one vendor. The specification still changes, so the tool follows one fixed commit of it, at version `0.3.0.dev0`.

The model only describes the data view. It holds Adobe IDs and Adobe definitions, and no SQL that you can run. AI agents and other tools can read the business definitions from it.

- [Create the Files](#create-the-files)
- [The Model](#the-model)
- [The Portability Report](#the-portability-report)
- [Use the Report With sdr-grader](#use-the-report-with-sdr-grader)

## Create the Files

```bash
# Dimensions and metrics
cja_auto_sdr dv_12345 --format ossie

# Also calculated metrics, segments and the definitions of derived fields
cja_auto_sdr dv_12345 --format ossie --include-all-inventory
```

| File | Content |
|------|---------|
| `<base>.ossie.json` | The semantic model |
| `<base>.ossie.portability.json` | The portability report, with one row for each component |

- The format works for an SDR of one or more data views. Other commands exit 1.
- `--output` does not apply, because there are two files. Use `--output-dir`.
- `--metrics-only` and `--dimensions-only` leave the other kind out of both files.
- The model file is JSON. A YAML parser can read it too.
- The files have sorted keys and no time, so the same data view always gives the same bytes. NaN and Infinity are never in them.

## The Model

| Adobe | Ossie |
|-------|-------|
| Data view | The model and its one dataset. `source` is the placeholder `adobe-cja://<data view ID>` |
| Dimension | A field of the dataset, with the display name in `label` |
| Metric | A metric of the dataset |
| Calculated metric | A metric of the model. The expression is the Adobe definition as JSON, and the formula summary is in `ai_context.instructions` |
| Segment | An entry under `segments` in the extension data of the model, because Ossie has no element for a segment yet |
| Derived field | Its dimension or metric, with the definition under `derived_field` in the extension data |

- **Names.** A name is made from the Adobe ID, e.g. `evar1` from `variables/evar1`. It has only lower case letters, digits and `_`, and at most 128 characters. A name that would start with a digit gets `c_` in front. When two IDs give the same name, the second one gets `_2`. The Adobe ID is always in the extension data, under `id`.
- **Expressions.** Every expression is in `nonportable_dialects`, with the dialect `ADOBE_CJA`.
- **Synonyms.** `ai_context.synonyms` has the display name, the title when it is different, and the Adobe ID.
- **Extension data.** All other Adobe properties are under `nonportable_extensions`, with the vendor name `ADOBE_CJA`.
- **Missing parts.** The extension data of the model lists what the run did not collect under `not_included`. The reason is `not_requested`, `unavailable` or `excluded`.

## The Portability Report

The report has these keys and no others:

| Key | Value |
|-----|-------|
| `protocol_version` | `1` |
| `converter_name` | `cja-auto-sdr` |
| `converter_version` | The version of this tool |
| `ossie_spec_version` | `0.3.0.dev0` |
| `platform` | `cja` |
| `instance_id` | The data view ID |
| `components` | One row for each component, with `component_id`, `kind`, `outcome` and `reason` |

`kind` is `dimension`, `metric`, `calculated_metric`, `segment` or `derived_field`. A derived field has the kind `derived_field` only when the run has `--include-derived`. Without this option, it is a dimension or a metric.

`outcome` is `SURVIVED_VENDOR_ONLY` for a component in the model, because it has only its Adobe form. It is `DROPPED_DIAGNOSED` for a component that the tool left out.

| `reason` | Meaning |
|----------|---------|
| `adobe_expression_only` | The expression is the Adobe ID or the Adobe definition |
| `no_ossie_construct` | A segment. It is in the extension data of the model |
| `definition_unavailable` | A calculated metric without a definition. Its Adobe ID is the expression |
| `repeated_id` | Left out, because two or more different rows have this ID |
| `id_used_by_dimension` | Left out, because this metric has the ID of a dimension |
| `component_row_unavailable` | Left out, because this derived field has no dimension or metric row in this run |

A row without an ID cannot be in the report. The tool logs a warning and writes the number of such rows under `rows_without_id` in the extension data of the model.

## Use the Report With sdr-grader

The `ossie-portability` rules of sdr-grader read the report (`--extra-input ossie_portability=<file>`). They need an SDR JSON file and a report with exactly the same components. Run the tool twice, one run after the other, with the same data view and the same component options:

```bash
cja_auto_sdr dv_12345 --format json --include-all-inventory
cja_auto_sdr dv_12345 --format ossie --include-all-inventory
```

When the two files do not match, sdr-grader reports the rules as not assessed. Check these causes:

- The files are from different data views.
- The options are different. `--include-derived` in only one run changes the kind of every derived field.
- Somebody added or removed a component between the two runs.

With `--include-derived` together with `--metrics-only` or `--dimensions-only`, the derived fields of the other kind are `DROPPED_DIAGNOSED` with the reason `component_row_unavailable`. The rule PORT-004 of sdr-grader can then report a problem that comes only from these options.

## See Also

- [Output Formats](OUTPUT_FORMATS.md)
- [Component Inventory Overview](INVENTORY_OVERVIEW.md)

# Component Inventory Overview

This page describes the three inventories that you can add to an SDR: calculated metrics, segments and derived fields.

A normal SDR lists the metrics and dimensions of a data view. It does not list calculated metrics and segments, so their inventory is the only place where you see them. Derived fields are in the normal lists, and their inventory adds a description of their logic.

- [Options](#options)
- [Columns](#columns)
- [Complexity Scores](#complexity-scores)
- [Summaries](#summaries)
- [Query the JSON](#query-the-json)
- [Compare Inventories Over Time](#compare-inventories-over-time)
- [When an Inventory Is Empty or Failed](#when-an-inventory-is-empty-or-failed)

## Options

| Option | What it does |
|--------|--------------|
| `--include-calculated` | Adds the calculated metrics of the data view |
| `--include-segments` | Adds the segments of the data view |
| `--include-derived` | Adds the derived fields of the data view |
| `--include-all-inventory` | Adds all three. With a snapshot, a snapshot comparison or `--git-commit`, it adds only calculated metrics and segments |
| `--inventory-only` | Writes only the inventories and leaves the normal sections out |
| `--inventory-summary` | Shows counts and scores and writes no SDR. It cannot be combined with `--inventory-only` |

`--inventory-only` and `--inventory-summary` need at least one `--include-*` option.

```bash
# A normal SDR with all three inventories
cja_auto_sdr dv_12345 --include-all-inventory

# Only segments and calculated metrics, as JSON on stdout
cja_auto_sdr dv_12345 --include-segments --include-calculated --inventory-only --format json --output -

# Only counts and scores
cja_auto_sdr dv_12345 --include-all-inventory --inventory-summary
```

The inventories come after the normal sections, in the order of the options on the command line. In each inventory, the item with the highest complexity score comes first.

With `--format json`, `--inventory-summary` writes the file `<data view name>_inventory_summary.json`. Add `--output -` to get the JSON on stdout. The key `high_complexity_items` lists every item with a score of 75 or more.

## Columns

Excel, CSV, HTML and Markdown show the columns in the table. The JSON output uses other names for some of them. An empty value is `-` in the table formats.

The letters in the second column say which inventory has the column: C is calculated metrics, S is segments, D is derived fields.

| Column | In | JSON key | Content |
|--------|----|----------|---------|
| `name` | C S D | `metric_name`, `segment_name`, `component_name` | Name |
| `id` | C S D | `metric_id`, `segment_id`, `component_id` | Full ID |
| `type` | D | `component_type` | `Metric` or `Dimension` |
| `description` | C S D | `description` | Description |
| `owner` | C S | `owner` | Name of the owner |
| `approved` | C S | `approved` | `Yes` or `No`. True or false in JSON |
| `tags` | C S | `tags` | Names of the tags |
| `complexity_score` | C S D | `complexity_score` | See [Complexity Scores](#complexity-scores) |
| `container_type` | S | `container_type` | Container of the segment, e.g. `Visits`. The JSON value is in lower case |
| `functions_used` | C S D | `functions_used` | Readable names of the functions, e.g. `Division` |
| `metric_references` | C S | `metric_references` | Metrics that the definition uses |
| `dimension_references` | S | `dimension_references` | Dimensions that the definition uses. For calculated metrics, only the JSON has this key |
| `segment_references` | C | `segment_references` | Segments that the definition uses |
| `segment_references` | S | `other_segment_references` | Other segments that the definition uses |
| `branch_count` | D | `branch_count` | Number of Case When branches |
| `schema_fields` | D | `schema_field_count` | Number of schema fields |
| `schema_field_list` | D | `schema_fields` | IDs of the schema fields. The table formats show the first 5 |
| `lookup_references` | D | `lookup_references` | Key fields of the lookups that the field uses. This is not the name of the lookup dataset |
| `rule_names` | D | `rule_names` | Names of the rules in the definition |
| `formula_summary` | C | `formula_summary` | See [Summaries](#summaries) |
| `definition_summary` | S | `definition_summary` | See [Summaries](#summaries) |
| `logic_summary` | D | `logic_summary` | See [Summaries](#summaries) |
| `summary` | C S D | none | Copy of the summary column. It has the same name in all three inventories |
| `polarity` | C | `polarity` | `Positive`, `Negative` or `Neutral`. The JSON has the value of the API |
| `format` | C | `metric_type` | Number format, e.g. `percent` |
| `output_type` | D | `inferred_output_type` | `String`, `Numeric` or `Unknown`. The tool infers it from the functions |
| `created`, `modified` | C S | `created`, `modified` | Times. The JSON has the full value of the API |
| `shared_to` | C S | `shared_to_count` | Number of users and groups that the item is shared with |
| `definition_json` | C S D | `definition_json` | The Adobe definition as JSON text |

The container says how much data a segment takes when its condition is true. `Hits` takes single events, `Visits` takes whole sessions, and `Visitors` takes everything of a person. The summary uses the words `Hit`, `Visit` and `Person` for the same three.

References are short IDs. They have only the last part of the ID, e.g. `revenue` for `metrics/revenue`.

These keys are only in the JSON output:

| Inventory | Keys |
|-----------|------|
| All | `functions_used_internal`, `nesting_depth` |
| Calculated metrics and segments | `owner_id`, `favorite`, `shares`, `data_view_id`, `site_title` |
| Calculated metrics | `operator_count`, `conditional_count`, `dimension_references`, `precision` |
| Segments | `predicate_count`, `logic_operator_count`, `container_count` |
| Derived fields | `operator_count`, `component_references`, `rule_descriptions` |

In the SDR JSON, the items are under `calculated_metrics.metrics`, `segments.segments` and `derived_fields.fields`.

Each inventory also has a `summary` object. `complexity` has `average`, `max`, `high_complexity_count` and `elevated_complexity_count`, and `function_usage` counts each function. For calculated metrics and segments, `governance` has `approved_count`, `unapproved_count`, `shared_count` and `tagged_count`, and `tag_usage` counts each tag. Segments also have `container_types`. The JSON of `--inventory-summary` has the same objects under `inventories`.

### Names of Functions

`functions_used` has names that people can read. `functions_used_internal` in the JSON has the names from the Adobe definition, e.g. `match` for `Case When`.

| Inventory | Examples |
|-----------|----------|
| Calculated metrics | `Division`, `Multiplication`, `Addition`, `Subtraction`, `Conditional (If)`, `Column Sum`, `Cumulative`, `Median`, `Percentile`, `Segment Filter`, `Static Number` |
| Segments | `And`, `Or`, `Not`, `String Equals`, `Contains`, `Matches Regex`, `Exists`, `Sequential`, `Exclude` |
| Derived fields | `Case When`, `Lookup/Classify`, `Math (Division)`, `URL Parse`, `Regex Replace`, `Find & Replace`, `Split`, `Concatenate`, `Merge Fields`, `Deduplicate`, `Shift Field Values`, `Typecast`, `Date Bucket`, `Component Reference` |

Every segment has `Segment Reference` and `Container`, because each Adobe definition starts with them. They do not mean that the segment uses another one. The `summary` object counts all names of your data view under `function_usage`.

## Complexity Scores

Each item has a score from 0 to 100. The tool counts six things in the definition. It divides each count by its maximum, and a result over 1 counts as 1. It multiplies each result by its weight and adds the six numbers.

| Inventory | Factor | Weight | Maximum |
|-----------|--------|--------|---------|
| Calculated metrics | Arithmetic operators | 25% | 50 |
| Calculated metrics | Different metrics | 25% | 10 |
| Calculated metrics | Nesting depth | 20% | 8 |
| Calculated metrics | Different functions | 15% | 15 |
| Calculated metrics | Different segments | 10% | 5 |
| Calculated metrics | Conditions | 5% | 5 |
| Segments | Predicates | 30% | 50 |
| Segments | Logic operators | 20% | 20 |
| Segments | Nesting depth | 20% | 8 |
| Segments | Different dimensions | 10% | 15 |
| Segments | Different metrics | 10% | 5 |
| Segments | Regex patterns | 10% | 5 |
| Derived fields | Operators | 30% | 200 |
| Derived fields | Case When branches | 25% | 50 |
| Derived fields | Nesting depth | 20% | 5 |
| Derived fields | Different functions | 10% | 20 |
| Derived fields | Schema fields | 10% | 10 |
| Derived fields | Regex patterns | 5% | 5 |

Some counts are larger than you may expect:

- In a calculated metric, each comparison and each `and`, `or` and `not` counts as a condition, not only `if`.
- In a segment, each value after the first one in a list counts as one more predicate.
- In a derived field, each branch counts as one operator, and the operators of its condition are added.

The tool counts a score of 75 or more as high, and 50 to below 75 as elevated. Such scores are rare. The ratio `revenue / orders` has a score of 10.0. If no item of your data view reaches 50, use the scores to compare the items with each other, and look at the ones at the top of the list first. A high score is not always a problem, e.g. a marketing channel rule needs many branches. Look for conditions that stand inside each other without need, and for the same logic in several items.

## Summaries

A summary is a short text that the tool makes from the definition. It uses short IDs, not display names. A summary can leave parts out:

- `+2 more` counts conditions that the text does not show. There were too many, or the tool has no words for them.
- `[segment]` after a metric means that a segment filters this metric. Look in `segment_references` for the ID. The brackets can also hold the end of the ID, or the word `filtered`.
- A general text, such as `Sum of metrics`, `Visit where page meets criteria` or `Custom derived field logic`, means that the tool could not write the logic in a short form.

In these cases, read `definition_json`.

Calculated metrics:

| Kind | Example |
|------|---------|
| Ratio | `revenue / orders` |
| Formula with a number | `revenue / orders x 100` |
| Nested formula | `(revenue - cost) / orders` |
| Filter on a metric | `revenue / visits[segment]` |
| Column sum | `SUM(revenue)` |
| Percentile | `P90(load_time)` |
| Running total | `CUM(orders)` |
| Number of different values | `DISTINCT(page)` |
| Number of rows | `COUNT_ROWS()` |
| Median | `Median(session_duration)` |
| Condition | `IF(..., revenue / visits, 0)` |

Segments:

| Kind | Example |
|------|---------|
| One condition | `Hit where page contains 'checkout'` |
| Two conditions | `Visit where channel = 'paid' AND pageviews > 5` |
| List of values | `Hit where country in (US, CA)` |
| More than three conditions | `Hit where page exists AND channel exists AND country exists AND +1 more` |
| Exclusion | `Hit where excluding (ip = '10.0.0.1')` |
| Sequence | `Person where sequential pattern with 3 steps` |

Derived fields:

| Kind | Example |
|------|---------|
| Case When | `Case When (2): channel="email"→"Email"; channel="paid"→"Paid", else: "Other"` |
| Lookup | `Lookup: sku → categoryName from product_catalog` |
| Math | `Math: unitPrice x quantity` |
| URL parse | `URL parse: extract query param 'campaign' from referrer` |
| Split, then lower case | `Split page by "/", get part 3 → lowercase` |
| Find and replace | `Removes 'www.' from page` |
| Next or previous value | `Next value of pageCategory (session, offset 2)` |
| Deduplicate | `Deduplicate orderId per session (keep last)` |
| Merge | `Merge: campaign, channel` |
| Concatenate | `Concat 2 fields with " \| "` |
| Regex replace | `Regex: /[0-9]+/ → "N"` |
| Date bucket | `Buckets timestamp by week` |
| Change of type | `Converts price to integer` |
| Depth | `Counts event depth per session` |

For a next value, `offset 2` means the second value after the current one.

## Query the JSON

Write the inventories to a file once, and query the file with `jq`. The [sample report](../sample_outputs/markdown/sample_sdr.md) shows a row of each inventory.

```bash
cja_auto_sdr dv_12345 --include-all-inventory --inventory-only --format json --output inventory.json

# Segments that are not approved
jq -r '.segments.segments[] | select(.approved == false) | .segment_name' inventory.json

# The 10 most complex segments
jq '.segments.segments[:10][] | {name: .segment_name, score: .complexity_score}' inventory.json

# Segments that use a dimension
jq -r '.segments.segments[] | select(any(.dimension_references[]; . == "page")) | .segment_name' inventory.json

# Calculated metrics that use a metric
jq -r '.calculated_metrics.metrics[] | select(any(.metric_references[]; . == "revenue")) | .metric_name' inventory.json

# Calculated metrics that use a segment
jq -r '.calculated_metrics.metrics[] | select(.segment_references != []) | .metric_name' inventory.json

# Derived fields that use a schema field, with its full path
jq -r '.derived_fields.fields[] | select(any(.schema_fields[]; . == "web.referringDomain")) | .component_name' inventory.json

# Derived fields with a lookup
jq -r '.derived_fields.fields[] | select(any(.functions_used[]; . == "Lookup/Classify")) | .component_name' inventory.json

# How often each function is used
jq '.derived_fields.summary.function_usage' inventory.json

# Calculated metrics that are not approved or have no description
jq -r '.calculated_metrics.metrics[] | select(.approved == false or .description == "") | .metric_name' inventory.json
```

This script lists every segment and calculated metric that uses one component. Run it before you change or delete a component. The component is a short ID, e.g. `revenue`.

```bash
#!/bin/bash
# Usage: ./uses.sh <data view ID> <component>
set -euo pipefail
file=$(mktemp)
trap 'rm -f "$file"' EXIT

cja_auto_sdr "$1" --include-segments --include-calculated --inventory-only --format json --output - > "$file"

jq -r --arg id "$2" '
  (.segments.segments[] | {kind: "segment", name: .segment_name, refs: (.dimension_references + .metric_references)}),
  (.calculated_metrics.metrics[] | {kind: "calculated metric", name: .metric_name, refs: (.dimension_references + .metric_references)})
  | select(any(.refs[]; . == $id))
  | "\(.kind): \(.name)"
' "$file"
```

## Compare Inventories Over Time

You can compare calculated metrics and segments between two snapshots of the same data view. [Inventory Diff](DIFF_COMPARISON.md#inventory-diff-snapshot-only) explains the commands and the fields.

There is no comparison of the derived field inventory. A normal comparison looks at the name and the description of a derived field, but not at its logic. Add `--extended-fields` to find a changed definition. See [Extended Fields](DIFF_COMPARISON.md#extended-fields).

## When an Inventory Is Empty or Failed

| What you see | Meaning |
|--------------|---------|
| Status `completed`, and no items | Adobe returned no items for this data view that your account can see |
| Status `failed` | The tool could not read the inventory. The content is unknown, not empty |
| `Skipping segment ... no valid definition` in the log | Adobe returned a segment without a definition, and the tool left it out. For a calculated metric, the message starts with `Skipping metric` |

The status is in the Metadata section, e.g. in the row `Segments Inventory Status`, and under `inventory_statuses` in the run summary. A failed inventory does not change the exit code of an SDR run. `--inventory-summary` prints an error, still shows the other inventories, and exits 1.

## See Also

- [CLI Reference](CLI_REFERENCE.md)
- [Output Formats](OUTPUT_FORMATS.md)
- [Snapshot and Diff Comparison](DIFF_COMPARISON.md)

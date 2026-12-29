# 📊 CJA Solution Design Reference

## 📋 Metadata

**Generated Date & timestamp and timezone:** 2026-12-29 13:46:07 PST
**Data View ID:** dv_12345
**Data View Name:** Web Production
**Tool Version:** 3.19.0
**Total Metrics:** 3
**Metrics Breakdown:** int: 2 currency: 1
**Total Dimensions:** 2
**Dimensions Breakdown:** string: 2
**Data Quality Validation Status:** Completed
**Data Quality Issues:** 4
**Data Quality Summary:** HIGH: 1 MEDIUM: 1 LOW: 2
**--- Inventory Statistics ---:** 
**Segments Count:** 1
**Segments Complexity (Avg / Max):** 6.3 / 6.3
**Segments High Complexity (≥75):** 0
**Segments Elevated Complexity (50-74):** 0
**Calculated Metrics Count:** 1
**Calculated Metrics Complexity (Avg / Max):** 10.0 / 10.0
**Calculated Metrics High Complexity (≥75):** 0
**Calculated Metrics Elevated Complexity (50-74):** 0
**Derived Fields Count:** 1
**Derived Fields Breakdown:** Metrics: 0, Dimensions: 1
**Derived Fields Complexity (Avg / Max):** 3.6 / 3.6
**Derived Fields High Complexity (≥75):** 0
**Derived Fields Elevated Complexity (50-74):** 0
**Derived Fields Inventory Status:** completed
**Calculated Metrics Inventory Status:** completed
**Segments Inventory Status:** completed

## 📑 Table of Contents

- [Metadata](#metadata)
- [Coverage](#coverage)
- [Data Quality](#data-quality)
- [DataView Details](#dataview-details)
- [Metrics](#metrics)
- [Dimensions](#dimensions)
- [Derived Fields](#derived-fields)
- [Calculated Metrics](#calculated-metrics)
- [Segments](#segments)

---

## Metadata

| Property | Value |
| --- | --- |
| Generated Date & timestamp and timezone | 2026-12-29 13:46:07 PST |
| Data View ID | dv_12345 |
| Data View Name | Web Production |
| Tool Version | 3.19.0 |
| Total Metrics | 3 |
| Metrics Breakdown | int: 2 currency: 1 |
| Total Dimensions | 2 |
| Dimensions Breakdown | string: 2 |
| Data Quality Validation Status | Completed |
| Data Quality Issues | 4 |
| Data Quality Summary | HIGH: 1 MEDIUM: 1 LOW: 2 |
| --- Inventory Statistics --- |  |
| Segments Count | 1 |
| Segments Complexity (Avg / Max) | 6.3 / 6.3 |
| Segments High Complexity (≥75) | 0 |
| Segments Elevated Complexity (50-74) | 0 |
| Calculated Metrics Count | 1 |
| Calculated Metrics Complexity (Avg / Max) | 10.0 / 10.0 |
| Calculated Metrics High Complexity (≥75) | 0 |
| Calculated Metrics Elevated Complexity (50-74) | 0 |
| Derived Fields Count | 1 |
| Derived Fields Breakdown | Metrics: 0, Dimensions: 1 |
| Derived Fields Complexity (Avg / Max) | 3.6 / 3.6 |
| Derived Fields High Complexity (≥75) | 0 |
| Derived Fields Elevated Complexity (50-74) | 0 |
| Derived Fields Inventory Status | completed |
| Calculated Metrics Inventory Status | completed |
| Segments Inventory Status | completed |

*Total Metadata: 28 items*

---

## Coverage

| Family | State | Count | Detail |
| --- | --- | --- | --- |
| Metrics | collected | 3 | Collected |
| Dimensions | collected | 2 | Collected |
| Derived Fields | collected | 1 | Collected |
| Calculated Metrics | collected | 1 | Collected |
| Segments | collected | 1 | Collected |
| Data Quality | ran | 4 | Quality audit ran: 4 issues (HIGH: 1, MEDIUM: 1, LOW: 2). |

*Total Coverage: 6 items*

---

## Data Quality

### Issue Summary

| Severity | Count |
| --- | --- |
| 🔴 CRITICAL | 0 |
| 🟠 HIGH | 1 |
| 🟡 MEDIUM | 1 |
| ⚪ LOW | 2 |

| Severity | Category | Type | Item Name | Issue | Details | Rule ID | Component IDs | Occurrences | Unaddressable IDs |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| HIGH | Duplicates | Metrics | Page Views | Duplicate name found 2 times | This metrics name appears 2 times in the data view | dq.duplicate_name.v1 | metrics/pageviews, metrics/pageviews_app | 2 | 0 |
| MEDIUM | Null Values | Metrics | Page Views | Null values in "description" field | 1 item(s) missing description. Items: Page Views | dq.null_critical_field.v1 | metrics/pageviews_app | 1 | 0 |
| LOW | Missing Descriptions | Metrics | 1 items | 1 items without descriptions | Items: Page Views | dq.missing_description.v1 | metrics/pageviews_app | 1 | 0 |
| LOW | Missing Descriptions | Dimensions | 1 items | 1 items without descriptions | Items: Page Type | dq.missing_description.v1 | dimensions/page_type | 1 | 0 |

*Total Data Quality: 4 items*

---

## DataView Details

| id | name | description | owner |
| --- | --- | --- | --- |
| dv_12345 | Web Production | Website | {   "name": "Sample Owner" } |

*Total DataView Details: 1 items*

---

## Metrics

| id | name | title | description | type | schemaPath |
| --- | --- | --- | --- | --- | --- |
| metrics/pageviews | Page Views | Page Views | Number of page views | int | web.pageviews |
| metrics/pageviews_app | Page Views | Page Views |  | int | web.pageviews_app |
| metrics/revenue | Revenue | Revenue | Total revenue | currency | web.revenue |

*Total Metrics: 3 items*

---

## Dimensions

| id | name | title | description | type | schemaPath | sourceFieldType | fieldDefinition |
| --- | --- | --- | --- | --- | --- | --- | --- |
| dimensions/page | Page | Page | Name of the page | string | web.page |  |  |
| dimensions/page_type | Page Type | Page Type |  | string | web.page_type | derived | [   {     "func": "raw-field",     "id": "web.page",     "label": "page"   },   {     "func": "match",     "field": "page",     "branches": [       {         "pred": {           "func": "contains",           "val": "home"         },         "map-to": "Home"       },       {         "pred": {           "func": "starts-with",           "val": "/p/"         },         "map-to": "Product"       }     ],     "default": "Other"   } ] |

*Total Dimensions: 2 items*

---

## Derived Fields

| name | type | id | description | complexity_score | functions_used | branch_count | schema_fields | schema_field_list | lookup_references | rule_names | logic_summary | output_type | definition_json | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Page Type | Dimension | dimensions/page_type | - | 3.6 | Case When | 2 | 1 | web.page | - | - | Case When (2): page contains "home"→"Home"; page starts "/p/"→"Product", else: "Other" | String | [{"func":"raw-field","id":"web.page","label":"page"},{"func":"match","field":"page","branches":[{"pred":{"func":"contains","val":"home"},"map-to":"Home"},{"pred":{"func":"starts-with","val":"/p/"},"map-to":"Product"}],"default":"Other"}] | Case When (2): page contains "home"→"Home"; page starts "/p/"→"Product", else: "Other" |

*Total Derived Fields: 1 items*

---

## Calculated Metrics

| name | id | description | owner | approved | tags | complexity_score | functions_used | metric_references | segment_references | formula_summary | polarity | format | created | modified | shared_to | definition_json | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Revenue per View | cm_1 | Description of cm_1 | Owner One | Yes | tag one | 10.0 | Division, Metric Reference | pageviews, revenue | - | revenue / pageviews | Positive | decimal | 2026-01-02 10:00 | 2026-03-02 10:00 | - | {"func":"calc-metric","version":[1,0,0],"formula":{"func":"divide","col1":{"func":"metric","name":"metrics/revenue"},"col2":{"func":"metric","name":"metrics/pageviews"}}} | revenue / pageviews |

*Total Calculated Metrics: 1 items*

---

## Segments

| name | id | description | owner | approved | tags | complexity_score | container_type | functions_used | dimension_references | metric_references | segment_references | definition_summary | created | modified | shared_to | definition_json | summary |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Home Page Visits | s_1 | Description of s_1 | Owner One | Yes | - | 6.3 | Visits | Container, Contains, Segment Reference | page | - | - | Visit where page contains 'home' | 2026-01-02 10:00 | 2026-03-02 10:00 | - | {"func":"segment","version":[1,0,0],"container":{"func":"container","context":"visits","pred":{"func":"contains","val":{"func":"attr","name":"dimensions/page"},"str":"home"}}} | Visit where page contains 'home' |

*Total Segments: 1 items*

---

---
*Generated by CJA Auto SDR Generator*
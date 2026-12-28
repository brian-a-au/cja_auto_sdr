"""The names of the functions in CJA definitions, once for all three inventories.

A name that one parser knows and another one does not is missing from a count or a summary
with no sign of it. Add a new name here, and every parser that reads the group knows it.
``tests/test_contract_inventory_parsers.py`` refuses a second list of such names.
"""

from __future__ import annotations

ORDER_SYMBOLS = {"gt": ">", "gte": ">=", "ge": ">=", "lt": "<", "lte": "<=", "le": "<="}
MATH_SYMBOLS = {"divide": "/", "multiply": "x", "add": "+", "subtract": "-"}

SEGMENT_PREDICATES = frozenset(
    {
        "eq",
        "ne",
        "gt",
        "gte",
        "lt",
        "lte",
        "streq",
        "strne",
        "contains",
        "not-contains",
        "starts-with",
        "ends-with",
        "matches",
        "not-matches",
        "exists",
        "not-exists",
        "streq-in",
        "strne-in",
        "within",
        "after",
        "before",
        "ge",
        "le",
        "not-streq",
        "not-streq-in",
        "not-starts-with",
        "not-ends-with",
        "event-exists",
        "not-event-exists",
        "datetime-within",
    }
)
LOGIC_FUNCTIONS = frozenset({"and", "or", "not"})
LOGIC_GROUPS = frozenset({"and", "or"})
REGEX_PREDICATES = frozenset({"matches", "not-matches"})
CONTAINER_FUNCTIONS = frozenset({"container", "sequence", "sequence-prefix", "sequence-suffix", "exclude", "without"})
SEQUENCE_FUNCTIONS = frozenset({"sequence", "sequence-prefix", "sequence-suffix"})
SEQUENCE_RESTRICTIONS = frozenset({"time-restriction", "container-restriction", "exclude-next-checkpoint"})
REFERENCE_FUNCTIONS = frozenset({"attr", "event"})
LITERAL_FUNCTIONS = frozenset({"number", "string"})
EQUAL = frozenset({"eq", "streq"})
NOT_EQUAL = frozenset({"ne", "strne", "not-streq"})
AT_LEAST = frozenset({"gte", "ge"})
AT_MOST = frozenset({"lte", "le"})
EXISTS = frozenset({"exists", "event-exists"})
NOT_EXISTS = frozenset({"not-exists", "not-event-exists"})
STARTS_WITH = frozenset({"starts-with", "starts_with"})
ENDS_WITH = frozenset({"ends-with", "ends_with"})
NEIGHBOR_FUNCTIONS = frozenset({"next", "previous"})
SEQUENTIAL_FUNCTIONS = frozenset({"shift-field-values", "next", "previous"})
DERIVED_FIELD_REFERENCES = frozenset({"raw-field", "field-def-reference"})
TEXT_FUNCTIONS = frozenset({"lowercase", "uppercase", "trim", "concatenate", "split", "url-parse", "regex-replace"})
LABELED_TEXT_FUNCTIONS = frozenset({"lowercase", "uppercase", "trim", "split"})
FORMULA_OPERATORS = frozenset(
    {
        "divide",
        "multiply",
        "add",
        "subtract",
        "negate",
        "pow",
        "sqrt",
        "abs",
        "ceil",
        "floor",
        "round",
        "log",
        "log10",
        "exp",
    }
)
CONDITIONAL_FUNCTIONS = frozenset({"if", "and", "or", "not", "eq", "ne", "gt", "gte", "ge", "lt", "lte", "le"})
SEGMENT_REFERENCES = frozenset({"segment", "segment-ref"})
COLUMN_FUNCTIONS = frozenset({"col-sum", "col-max", "col-min", "col-mean", "col-count", "cumulative", "rolling"})
COLUMN_AGGREGATES = frozenset({"col-sum", "col-max", "col-min", "col-mean", "col-count"})
ROW_AGGREGATES = frozenset({"row-sum", "row-max", "row-min", "row-mean"})
STATISTIC_FUNCTIONS = frozenset({"median", "percentile", "variance", "standard-deviation"})
ROUNDING_FUNCTIONS = frozenset({"sqrt", "log", "log10", "exp", "ceil", "floor", "round"})
ONE_VALUE_FUNCTIONS = frozenset({"abs", "sqrt", "log", "log10", "exp", "ceil", "floor", "round", "negate"})
ROW_COUNTS = frozenset({"static-row", "count-rows", "row-count"})
DISTINCT_COUNTS = frozenset({"distinct-count", "approximate-count-distinct"})

# Functions that only wrap what a condition compares. The list of used functions leaves them out.
PLAIN_OPERAND_FUNCTIONS = frozenset({"attr", "event", "total", "total-distinct", "number", "string"})

# Internal function names and the names that a report shows
FUNCTION_DISPLAY_NAMES: dict[str, str] = {
    "raw-field": "Field Reference",
    "match": "Case When",
    "classify": "Lookup/Classify",
    "deduplicate": "Deduplicate",
    "profile": "Profile Field",
    "timezone-shift": "Timezone Shift",
    "datetime-bucket": "Date Bucket",
    "datetime-slice": "Date Slice",
    "datetime-subtract": "Date Math",
    "iso-date": "ISO Date",
    "field-def-reference": "Component Reference",
    "divide": "Math (Division)",
    "multiply": "Math (Multiplication)",
    "add": "Math (Addition)",
    "subtract": "Math (Subtraction)",
    "do-not-use-lift": "Lift (Internal)",
    "lowercase": "Lowercase",
    "uppercase": "Uppercase",
    "trim": "Trim",
    "split": "Split",
    "concatenate": "Concatenate",
    "url-parse": "URL Parse",
    "regex-replace": "Regex Replace",
    "next": "Next Value",
    "previous": "Previous Value",
    "summarize": "Summarize",
    "merge": "Merge Fields",
    "typecast": "Typecast",
    "lookup": "Lookup",
    "find-replace": "Find & Replace",
    "depth": "Depth",
}

SEGMENT_FUNCTION_DISPLAY_NAMES: dict[str, str] = {
    # Logical operators
    "and": "And",
    "or": "Or",
    "not": "Not",
    # Comparison operators
    "eq": "Equals",
    "ne": "Not Equals",
    "gt": "Greater Than",
    "gte": "Greater Than or Equal",
    "lt": "Less Than",
    "lte": "Less Than or Equal",
    # String operators
    "contains": "Contains",
    "not-contains": "Does Not Contain",
    "starts-with": "Starts With",
    "ends-with": "Ends With",
    "matches": "Matches Regex",
    "not-matches": "Does Not Match Regex",
    # Existence operators
    "exists": "Exists",
    "not-exists": "Does Not Exist",
    # Container types
    "container": "Container",
    "sequence": "Sequential",
    "sequence-prefix": "Sequence Prefix",
    "sequence-suffix": "Sequence Suffix",
    "exclude": "Exclude",
    # Attribution
    "attribution": "Attribution",
    "attribution-instance": "Attribution Instance",
    # References
    "segment": "Segment Reference",
    "dimension": "Dimension Reference",
    "metric": "Metric Reference",
    # Functions
    "streq": "String Equals",
    "strne": "String Not Equals",
    "streq-in": "String In List",
    "strne-in": "String Not In List",
    "within": "Within",
    "after": "After",
    "before": "Before",
    "event": "Event",
    "hit": "Hit",
    "visit": "Visit",
    "visitor": "Visitor",
}

CALC_METRIC_FUNCTION_DISPLAY_NAMES: dict[str, str] = {
    # Arithmetic operations
    "divide": "Division",
    "multiply": "Multiplication",
    "add": "Addition",
    "subtract": "Subtraction",
    "negate": "Negation",
    "abs": "Absolute Value",
    "pow": "Power",
    "sqrt": "Square Root",
    "ceil": "Ceiling",
    "floor": "Floor",
    "round": "Round",
    "log": "Logarithm",
    "log10": "Log Base 10",
    "exp": "Exponential",
    # References
    "metric": "Metric Reference",
    "segment": "Segment Filter",
    "segment-ref": "Segment Filter",
    "calc-metric": "Calculated Metric",
    "number": "Static Number",
    # Aggregation functions
    "col-sum": "Column Sum",
    "col-max": "Column Max",
    "col-min": "Column Min",
    "col-mean": "Column Mean",
    "col-count": "Column Count",
    "row-sum": "Row Sum",
    "row-max": "Row Max",
    "row-min": "Row Min",
    "row-mean": "Row Mean",
    # Conditional
    "if": "Conditional (If)",
    "and": "Logical And",
    "or": "Logical Or",
    "not": "Logical Not",
    "eq": "Equals",
    "ne": "Not Equals",
    "gt": "Greater Than",
    "gte": "Greater Than or Equal",
    "ge": "Greater Than or Equal",
    "lt": "Less Than",
    "lte": "Less Than or Equal",
    "le": "Less Than or Equal",
    # Statistical
    "median": "Median",
    "percentile": "Percentile",
    "variance": "Variance",
    "standard-deviation": "Standard Deviation",
    "correlation": "Correlation",
    "regression": "Regression",
    # Time functions
    "time-comparison": "Time Comparison",
    "cumulative": "Cumulative",
    "rolling": "Rolling Window",
    # Miscellaneous
    "coalesce": "Coalesce",
    "static-row": "Static Row",
    "count-rows": "Count Rows",
    "distinct-count": "Distinct Count",
    "approximate-count-distinct": "Approx Distinct Count",
    "visualization-group": "Visualization Group",
}

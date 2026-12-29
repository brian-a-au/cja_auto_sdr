# Resilience Layering

This page explains, for developers, which layer repeats a failed request to Adobe, and what happens after the last attempt.

## The Rule

Two layers can repeat a request, and each HTTP status belongs to one of them at most. Without this rule, each attempt of one layer would start all attempts of the other.

| Failure | Who repeats it | After the last attempt | Circuit breaker counts |
|---------|----------------|------------------------|------------------------|
| 429, 500, 502, 503, 504 | cjapy | The caller gets the error answer as a dictionary | A failure |
| 408 | This project | `RetryableHTTPError` is raised | A failure |
| `ConnectionError`, `TimeoutError`, `OSError` | Both | The error is raised | A failure |
| Other 4xx | Nobody | The caller gets the error answer as a dictionary | A success, because Adobe answered |
| Any other exception | Nobody | The error is raised | A failure |

The breaker counts once for each request with all its attempts, and not once for each attempt.

## Layer 1: cjapy

`cjapy.connector.AdobeRequest` sends each request through a `urllib3.Retry` adapter:

| Setting | Value |
|---------|-------|
| `total` | 3, so a request is sent up to 4 times |
| `status_forcelist` | 429, 500, 502, 503, 504 |
| `backoff_factor` | 1 |
| `respect_retry_after_header` | `True` |
| `raise_on_status` | `False` |

No option of the tool changes these values. The adapter also repeats connection errors, so `--max-retries 0` does not make such a request fail at once.

After the last attempt, cjapy returns the JSON of the error answer, for example `{"statusCode": 503, "message": "backend timeout"}`. It does not raise an error, so each caller must check what it got.

The request for the access token does not use this adapter.

`limit_cjapy_requests()` in `api/time_limits.py` sets the time limits of cjapy, 30 seconds to connect and 120 seconds without any data.

## Layer 2: This Project

`make_api_call_with_retry()` in `api/resilience.py` repeats the status 408 and network errors. The wait doubles after each attempt, and a random factor between 0.5 and 1.5 changes it.

| Option | Variable | Default |
|--------|----------|---------|
| `--max-retries` | `MAX_RETRIES` | 3, so 4 attempts |
| `--retry-base-delay` | `RETRY_BASE_DELAY` | 1 second |
| `--retry-max-delay` | `RETRY_MAX_DELAY` | 30 seconds |

These options have no effect on 429 and 5xx. For 429, use fewer `--workers`.

Two constants in `core/constants.py` hold the rule. `RETRYABLE_STATUS_CODES` is `{408}`. `UPSTREAM_ADAPTER_STATUS_CODES` is the list of cjapy. For an answer with a status of the second list, the wrapper tells the breaker about a failure and logs no success. The decorator `retry_with_backoff` repeats only errors that are raised, so it returns an answer with the status 408 as it is. It has no breaker.

`_extract_http_status_code_from_result()` finds the status in an answer. It reads the keys `status_code`, `statusCode`, `status`, `http_status`, `httpStatus` and `code`, also inside `error` and `response`.

## What a Caller Must Do

Check each answer before you use it. Use `classify_component_payload()` for metrics and dimensions, and `assess_dataview_lookup_payload()` for a data view.

| Caller | On an error answer |
|--------|--------------------|
| `ParallelAPIFetcher` in `api/fetch.py` | Records the fetch as failed |
| `create_snapshot()` in `diff/snapshot.py` | Raises an error that names the stage |
| `process_inventory_summary()` in `generator.py` | Reports the error and returns `{"error": ...}` |
| Metadata of a data view in `org/analyzer.py` | Logs a warning and leaves the metadata empty |

The [Performance Guide](PERFORMANCE.md#circuit-breaker-pattern) explains `--circuit-breaker` for users.

# Performance Guide

This page explains what takes the time of a run, and which options change it.

Most of the time goes to the answers of Adobe. The quality checks and the output files need little time in comparison. To see the times of your own run, add `--show-timings`:

```bash
cja_auto_sdr dv_12345 --show-timings
```

The report `PERFORMANCE SUMMARY` then has the rows `Parallel API Fetch` and `Data Quality Validation`.

## Requests to Adobe

This table counts one request for each list. When Adobe sends a long list in several pages, each further page is one more request. The sign-in comes on top of these numbers. A batch signs in again for each data view.

| Command | Requests |
|---------|----------|
| SDR of one data view | 3: the metrics, the dimensions and the data view |
| Each of `--include-segments` and `--include-calculated` | 1 more |
| `--include-derived` | None, because derived fields are in the metrics and dimensions |
| A data view given by name | 1 more, and 1 more sign-in, once for all names of the command |
| `--diff` with two data views | 6 |
| `--diff-snapshot` | 3 |
| `--compare-snapshots` | None, and no credential is needed |
| `--org-report` | 1 for the list, and 2 for each data view |

`--metrics-only`, `--dimensions-only` and `--inventory-only` change the output and not the number of requests.

## Several Data Views

The tool processes several data views at the same time, each in its own process. The default `--workers auto` chooses the number of processes from the CPU cores and the number of data views, and the output shows the choice:

```text
Auto-detected workers: 3 (based on 10 CPU cores, 3 data views)
```

- To get the results of many data views sooner, give them to one command and not to one command each.
- When Adobe answers with HTTP 429 (too many requests), or when the computer runs out of memory, set a lower number, for example `--workers 2`.
- `--skip-validation` leaves out the quality checks. This saves very little time.

The [Batch Processing Guide](BATCH_PROCESSING_GUIDE.md) has more on batches.

### API Worker Auto-Tuning

`--api-auto-tune` measures how fast Adobe answers and writes a suggested number of API workers to the log. It does not make a run faster.

```bash
# Measure the times and log the suggestion
cja_auto_sdr dv_12345 --api-auto-tune

# Send the requests of each data view one after another
cja_auto_sdr dv_12345 --api-auto-tune --api-max-workers 1
```

The three requests of a data view start together, before the first time is known, and the next data view starts with the same number again. The suggestion therefore changes nothing, although the log can say `scaling UP 3 → 4 workers`. Only a limit of 1 or 2 with `--api-max-workers` has an effect, because fewer of the three requests then run at the same time. Neither `--api-min-workers` nor `--api-max-workers` changes the number of batch workers.

### Circuit Breaker Pattern

`--circuit-breaker` counts the failed requests of one data view and rejects new requests after a number of failures.

```bash
cja_auto_sdr dv_12345 --circuit-breaker --circuit-failure-threshold 3 --circuit-timeout 60
```

Each data view has its own count, and an SDR has only three such requests, which start together. With the default threshold of 5, the breaker cannot open. With a lower threshold it can open, but normally no request is left to reject. It does not stop the requests of the other data views. When Adobe has a problem, use fewer `--workers`. Without `--continue-on-error`, a batch stops after the first data view that fails.

## See Also

- [CLI Reference](CLI_REFERENCE.md): the defaults of all options
- [Batch Processing Guide](BATCH_PROCESSING_GUIDE.md): several data views and schedules
- [Resilience Layering](RESILIENCE_LAYERING.md): how the tool repeats a failed request
- [Benchmarks](performance/README.md): measurements for developers

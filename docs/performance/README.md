# Benchmarks

This page explains, for developers, how to measure the speed of the tool without Adobe, and it keeps the results of past measurements.

The [Performance Guide](../PERFORMANCE.md) is the page for users.

## Measure a Change

`scripts/benchmark_workloads.py` runs parts of the tool on generated data. It makes no network call and needs no credential. Run it once before and once after your change, on the same computer, with the same packages and with no other work running:

```bash
PYTHONHASHSEED=0 .venv/bin/python scripts/benchmark_workloads.py --output /tmp/before.json
PYTHONHASHSEED=0 .venv/bin/python scripts/benchmark_workloads.py --output /tmp/after.json
```

The script stops when `PYTHONHASHSEED` is not `0`. The scenario `org-clustering` needs the extra `clustering`.

| Option | Default | Meaning |
|--------|---------|---------|
| `--scenarios` | All | The scenarios to run |
| `--samples` | 7 | Measurements of each scenario, at least 2 |
| `--warmups` | 2 | Runs before a warm measurement |
| `--components` | 1,000 | Components of one data view, an even number |
| `--views` | 25 | Data views in the organization scenarios |
| `--batch-size` | 4 | Data views in the scenario `batch-workers` |
| `--output` | Console | File for the results |

| Scenario | What it runs |
|----------|--------------|
| `cli-version`, `cli-help`, `cli-exit-codes` | The command with this option, in a new process |
| `sdr-json`, `sdr-excel` | One SDR, with the quality checks and the output file |
| `org-similarity`, `org-clustering` | The similarity analysis of an organization, without and with clustering |
| `batch-workers` | The work of a batch, one data view after the other |
| `cache-miss`, `cache-hit` | The quality checks with an empty and with a filled validation cache |

### Read the Results

- `cold_process_seconds` is the time of a whole new process. It includes the start of Python, the imports, and the work of the script itself.
- `warm_operation_seconds` is the time of the operation alone.
- `peak_traced_bytes` is the most memory that Python objects used. It does not include all memory of the process.
- `correctness_sha256` is a checksum of the output. It must be the same before and after your change. If it differs, the output changed, and you must explain that before you compare times.

The scenarios do not measure the answers of Adobe, the start of worker processes, or a full org report.

### Compare the Overlap Calculation

`scripts/benchmark_pairwise_jaccard.py` compares the helper that counts shared components with its version at an older commit. It runs code from that commit, so use only a commit that you trust. The commit must be v3.12.10 or older, because the helper of a newer one needs more than the script loads:

```bash
PYTHONHASHSEED=0 .venv/bin/python scripts/benchmark_pairwise_jaccard.py --baseline-ref v3.12.10
```

## Results

All results come from one Mac with an arm64 processor and Python 3.14.0. Compare the numbers of one table with each other, and not with those of your computer. The raw samples of all tables except the bit masks are in [results/](results/).

### Baseline

These are medians at commit `238b048`, before the changes below:

| Scenario | New process (ms) | Operation (ms) | Peak memory (MiB) |
|----------|---:|---:|---:|
| `cli-version` | 92.6 | | |
| `cli-help` | 860.6 | | |
| `cli-exit-codes` | 98.7 | | |
| `sdr-json` | 949.7 | 16.0 | 0.49 |
| `sdr-excel` | 942.2 | 85.6 | 1.77 |
| `org-similarity` | 794.7 | 25.7 | 6.37 |
| `org-clustering` | 1,119.7 | 27.7 | 6.39 |
| `batch-workers` | 868.0 | 59.6 | 0.56 |
| `cache-miss` | 599.6 | 1.8 | 0.09 |
| `cache-hit` | 567.8 | 0.8 | 0.09 |

### Start of `--help`

`--help` no longer imports pandas, NumPy and cjapy. Its median went from 860.6 ms to 69.4 ms.

### Bit Masks for the Similarity Analysis

The analysis gives each component one bit, so the number of shared components of two data views is the bit count of `a & b`. The times are for the full similarity matrix, with 1,300 components for each data view:

| Data views | Different components | Before (ms) | After (ms) |
|---:|---:|---:|---:|
| 25 | 5,000 | 11.9 | 5.5 |
| 250 | 5,000 | 1,152.9 | 61.7 |
| 500 | 5,000 | 4,479.7 | 136.2 |
| 500 | 300,000 | 3,445.5 | 671.4 |

With fewer than about 10 data views, the new way is slower by less than 1 ms.

### Compact Distances for Clustering

Clustering keeps its distances in two arrays and not in a dictionary. With 500 data views and 20 components for each, the peak memory went from 62.7 MB to 45.7 MB, and the operation from 379 ms to 258 ms. The time of the whole process did not get shorter.

## Ideas That Were Not Done

- **Fetch only the needed components.** `--metrics-only` still needs the dimensions, because the quality checks, the counts and the metadata of the output use both. A change needs rules for counts and statuses that are left out.
- **Submit the jobs of a batch in small groups.** The parent process needs 6 ms and 4 MB for 1,000 jobs, so the gain is small. A change would also decide differently which data views still run after a failure.

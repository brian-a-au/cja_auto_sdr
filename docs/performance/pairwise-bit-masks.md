# Bit masks for the pairwise overlap

`OrgComponentAnalyzer._iter_pairwise_jaccard` built a new set for every pair of
data views, only to count its entries. It now gives each component one bit
position and turns each data view into one Python integer. The number of shared
components of a pair is the bit count of `a & b`. The code needs only the
standard library and works on Python 3.11.

The pairs come in the same order and with the same values: score, shared count
and union count. Similarity analysis and clustering both use this iterator.
Thresholds, sorting, drift details and all output are unchanged.

## Measurements

macOS 27.2.1 arm64, CPython 3.14.0, hash seed 0. The timer covers the full
`_compute_similarity_matrix` call with the default thresholds, in CPU time.
Each data view has a random sample of the component IDs in the pool. The table
shows the median of 5 samples (7 for the cases below 100 data views). The old
iterator was copied from v3.17.0 into a subclass. Both versions ran in one
process in alternating order, and their results were equal before the timing.

| Data views | Components per view | Pool | Before (ms) | After (ms) |
|---:|---:|---:|---:|---:|
| 3 | 20 | 60 | 0.003 | 0.010 |
| 5 | 2,000 | 6,000 | 0.776 | 1.593 |
| 25 | 1,300 | 5,000 | 11.900 | 5.548 |
| 250 | 1,300 | 5,000 | 1,152.922 | 61.733 |
| 500 | 1,300 | 5,000 | 4,479.654 | 136.210 |
| 500 | 1,300 | 300,000 | 3,445.491 | 671.427 |

250 data views is the default limit of the similarity analysis. A second run of
the 250 and 500 cases gave 1,130.743 / 59.266 ms and 4,631.590 / 141.255 ms.

- With only a few data views, building the integers costs more than it saves. The
  loss is below 1 ms in the cases above.
- The last row is a bad case: the data views share almost nothing, so the
  integers are long. The gain is smaller there.
- The integers for 500 data views use 0.6 MB with the pool of 5,000 components
  and 28 MB with the pool of 300,000, by `tracemalloc`.

These are synthetic results from one machine that also ran other work. They do
not include API calls, which take most of the time in a run without the cache.

## Correctness

`test_pairwise_bit_masks_match_plain_set_intersection` compares the iterator with
plain set intersection for random sets from fixed seeds, with empty and identical
sets among them. `test_similarity_only_does_not_materialize_rejected_distances`
used to count the set intersections. It now checks that the iterator gives each
pair exactly once and that no accepted pair is intersected a second time.

```bash
.venv/bin/pytest tests/test_org_analyzer_similarity.py -q
```

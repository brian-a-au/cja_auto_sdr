# Failure Codes

This page lists the values of `failure_code`, which say why a data view failed.

You find the code in two places. One is `results[]` in the [run summary](CLI_REFERENCE.md#run-summary). The other is the [JSON error](CLI_REFERENCE.md#machine-readable-errors) on stderr.

| Failure Code | Meaning |
|---|---|
| `CJA_INIT_FAILED` | The tool could not start the connection to CJA, e.g., because the sign-in failed. |
| `DATAVIEW_LOOKUP_INVALID` | Adobe did not return the data view. The ID is wrong, or your credential has no access to it. |
| `COMPONENT_FETCH_FAILED` | The metrics or the dimensions could not be fetched, e.g., because of a network error or an HTTP 403 or 500 answer. |
| `REQUIRED_COMPONENTS_EMPTY` | The data view has no metrics and no dimensions, or a part that this command needs is empty. |
| `DQ_VALIDATION_RUNTIME_FAILED` | A quality check stopped with an error. This is not the code for quality issues. |
| `OUTPUT_PERMISSION_DENIED` | The tool has no permission to write the output file. |
| `OUTPUT_WRITE_FAILED` | The output could not be written for another reason. All Notion failures have this code, also a missing `NOTION_TOKEN`. |
| `BATCH_WORKER_EXCEPTION` | A worker of a batch stopped with an error before it could return a result. |
| `UNEXPECTED_RUNTIME_ERROR` | An error that the tool did not expect. |
| `UNCLASSIFIED_FAILURE` | A failure without a code of its own. |

There is no code when the run stops before it processes a data view, e.g., without a credential or with an unknown name. Then `results` is empty. Use `exit_code` and the JSON error line in this case.

The existing codes do not change. A later version can add codes, so accept a code that you do not know.

[When an SDR is blocked](CLI_REFERENCE.md#when-an-sdr-is-blocked) explains which failures `--allow-partial` accepts.

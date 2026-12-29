# JSON Samples for Agents

These files show the JSON that the tool writes for agents and scripts.

| File | Command | What to look at |
|------|---------|-----------------|
| `sample_list_dataviews_agent_mode.json` | `--list-dataviews --agent-mode` | `dataViews` and `count` |
| `sample_org_report_with_advisories.json` | `--org-report --overlap-threshold 0.5 --agent-mode` | `advisories` |
| `sample_diff_with_advisories.json` | `--diff dv_12345 dv_67890 --changes-only --agent-mode` | `summary` and `advisories` |
| `sample_run_summary_with_advisories.json` | The diff command with `--run-summary-json summary.json` | `details.advisories` |

`scripts/create_sample_outputs.py` makes the files with the real tool and invented data. `tests/test_agent_contract_samples.py` checks that their keys are still the keys of the tool.

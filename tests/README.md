# CJA SDR Generator - Test Suite

This directory contains automated tests for the CJA SDR Generator.

## Test Structure

```
tests/
├── __init__.py                      # Test package initialization
├── conftest.py                      # Pytest fixtures and configuration
├── category_rules.py                # Shared file-based marker/category rules
├── logging_isolation.py             # Saves and restores logging state around each test
├── test_api_tuning.py               # API worker auto-tuning tests
├── test_backwards_compat.py         # Backwards compatibility tests
├── test_batch_processor.py          # Batch processor tests
├── test_cache_edge_cases.py         # Cache edge-case tests
├── test_calculated_metrics_inventory.py  # Calculated metrics inventory tests
├── test_circuit_breaker.py          # Circuit breaker pattern tests
├── test_cja_initialization.py       # CJA initialization and validation tests
├── test_cjapy_retry_interaction.py  # cjapy retry/status-payload normalization contract tests
├── test_classify_component_payload.py  # Shared component payload classification tests
├── test_cli.py                      # Command-line interface tests
├── test_data_quality.py             # Data quality validation tests
├── test_derived_inventory.py        # Derived fields inventory tests
├── test_diff_snapshot_cjapy_payloads.py # Diff snapshot cjapy payload classification tests
├── test_diff_comparison.py          # Data view diff comparison tests
├── test_discovery_formatters.py     # Discovery formatters and WorkerArgs tests
├── test_discovery_normalization.py  # Discovery normalization helpers tests
├── test_discovery_payloads.py       # Discovery payload classification tests
├── test_discovery_component_consistency.py  # Discovery component consistency tests
├── test_discovery_extraction.py     # Discovery module extraction and backwards-compat tests
├── test_discovery_dataset_metadata.py # Connection-scoped dataset discovery metadata contracts
├── test_dry_run.py                  # Dry-run mode tests
├── test_diagnostic_events.py        # Structured diagnostic event vocabulary and redaction tests
├── test_early_exit.py               # Early exit optimization tests
├── test_edge_cases.py               # Edge cases and configuration tests
├── test_env_credentials.py          # Environment variable credentials tests
├── test_error_messages.py           # Enhanced error message tests
├── test_excel_formatting.py         # Excel formatting tests
├── test_fetch_edge_cases.py         # Fetch edge-case tests
├── test_explain_exit_code.py        # Exit-code explainer, fast-path dispatch, and run-summary tests
├── test_git_integration.py          # Git integration and snapshot tests
├── test_inventory_pragma_coverage.py # Inventory pragma coverage hardening tests
├── test_inventory_summary_cjapy_payloads.py # Inventory summary cjapy payload classification tests
├── test_inventory_utils.py          # Inventory utilities tests
├── test_logging_isolation.py        # Logging state restored between tests
├── test_logging_optimization.py     # Logging optimization tests
├── test_name_resolution.py          # Data view name resolution tests
├── test_optimized_validation.py     # Optimized validation tests
├── test_org_report.py               # Org-wide analysis tests
├── test_org_governance_checks.py    # Governance evaluation status and strict exit contracts
├── test_org_report_integration.py   # Org-wide analysis integration tests
├── test_output_formats.py           # Output format tests
├── test_parallel_api_fetcher.py     # Parallel API fetcher tests
├── test_parallel_validation.py      # Parallel validation tests
├── test_process_single_dataview.py  # Single data view processing tests
├── test_process_liveness_smoke.py   # Cross-platform lock PID liveness probes (Windows-safe)
├── test_profiles.py                 # Multi-organization profile tests
├── test_quality_edge_cases.py       # Quality edge-case tests
├── test_resilience_edge_cases.py     # Resilience edge-case tests
├── test_retry.py                    # Retry with exponential backoff tests
├── test_segments_inventory.py       # Segments inventory tests
├── test_shared_cache.py             # Shared validation cache tests
├── test_tuning_edge_cases.py         # Tuning edge-case tests
├── test_type_check_setup.py         # mypy setup and cjapy stub tests
├── test_parameters_are_passed_on.py # Each function passes its own parameters on
├── test_update_test_counts.py       # Test count validation tests
├── test_utils.py                    # Utility function tests
├── test_ux_features.py              # UX enhancement features tests
├── test_validation_cache.py         # Validation caching tests
├── test_e2e_integration.py          # End-to-end integration tests
├── test_main_entry_points.py        # main() and _main_impl() entry point tests
├── test_malformed_api_responses.py  # Negative tests for malformed API data
├── test_output_content_validation.py # Output format content validation tests
├── test_excel_publication.py        # Complete Excel publication and destination compatibility
├── test_component_fetch_validation.py # API error bodies on metrics/dimensions fetch fail closed
├── test_sdr_coverage.py             # Per-family SDR coverage and quality status across formats
├── test_inventory_operation_status.py # Failed vs empty optional inventory status
├── test_output_extraction_contracts.py # Extraction contracts for output.diff and output.inventory
├── test_quality_policy_and_run_summary.py # Quality policy and run summary tests
├── test_api_client.py               # API client exception path tests
├── test_config_validation.py        # Configuration validation tests
├── test_credentials.py              # Credential resolution tests
├── test_credential_form.py          # Form check of the credential values, access to the sample file
├── test_credential_lookup_pinned.py # Pins the lookup result for the main source combinations
├── test_credentials_standard.py     # Mask, notices, file modes, sign-in, --show-config, --profile-test
├── test_standard_cases.py           # Adapter for the shared cases of the Adobe credentials standard
├── test_performance_tracker.py      # Performance tracker tests
├── test_snapshot.py                 # Diff snapshot tests
├── test_requested_comparison_inventories.py # Required comparison evidence and side-effect safety
├── test_colors.py                   # Console color formatting tests
├── test_exceptions.py               # Custom exception class tests
├── test_logging_redaction.py        # Logging and sensitive data redaction tests
├── test_config_dataclasses.py       # Config dataclasses and constants tests
├── test_lock_manager.py             # Lock manager tests
├── test_lock_info_normalization.py  # Lock-info normalization classmethod tests
├── test_lazy_forwarding.py          # Lazy-forwarding infrastructure tests
├── test_api_coverage.py             # API module coverage (cache, quality, fetch, resilience)
├── test_diff_coverage.py            # Diff module coverage (comparator, models, git)
├── test_generator_coverage.py       # Generator utility function coverage
├── test_generator_discovery_compat_coverage.py  # Generator discovery compatibility coverage
├── test_segments_coverage.py        # Segments module coverage (operators, containers)
├── test_diff_inventory_output.py   # Inventory diff output across all formats
├── test_cli_command_handlers.py    # CLI dispatch (--stats, --org-report, --list-snapshots, discovery inspection)
├── test_profile_management.py      # Interactive profile creation, import, test, show
├── test_snapshot_commands.py        # Snapshot creation, comparison, name resolution
├── test_config_and_resolution.py    # Config status, validation, stats, name resolution
├── test_derived_fields_edge_cases.py  # Derived fields edge cases and coverage
├── test_diff_command_coverage.py    # Diff command edge cases and coverage
├── test_generator_interactive_and_console.py  # Generator interactive and console tests
├── test_generator_remaining_coverage.py  # Generator remaining coverage edge cases
├── test_interactive_discovery_coverage.py  # Interactive discovery and helpers coverage
├── test_lock_backends.py            # Lock backends edge cases and coverage
├── test_main_impl_cli_coverage.py   # _main_impl CLI path coverage
├── test_main_impl_coverage.py       # _main_impl coverage edge cases
├── test_org_cache_branches.py       # Org cache branch coverage
├── test_org_writer_compat_contracts.py # Org writer compatibility boundary contract tests
├── test_org_writer_coverage.py      # Org writer edge cases and coverage
├── test_output_writer_coverage.py   # Output writer edge cases and coverage
├── test_exception_contracts.py      # Exception boundary contract tests
├── test_cli_smoke_modes.py          # CLI smoke tests for core command modes
├── test_generator_mock_contract.py  # Generator mock symbol contract tests
├── test_exception_narrowing.py     # Exception narrowing boundary tests
├── test_coverage_hardening.py      # Coverage hardening tests
├── test_trending_models.py         # Trending dataclass construction and bridge tests
├── test_trending_discovery.py      # Snapshot cache discovery, deltas, drift scoring
├── test_trending_cli.py            # --trending-window CLI flag parsing
├── test_trending_output.py         # Trending output across all 6 formats
├── test_trending_integration.py    # Trending backwards compatibility and integration
├── test_org_snapshot_utils.py     # Org snapshot helper utilities edge cases
├── test_org_trending_contracts.py # Org/trending public API contract tests
├── test_org_trending_adversarial.py # Adversarial and stress tests for trending
├── test_cli_diff_contracts.py     # CLI/diff public API contract tests
├── test_list_command_edge_cases.py # List command edge cases and coverage
├── test_cli_commands_config_coverage.py # Config command edge cases and coverage
├── test_cli_execution.py          # CLI execution edge cases and coverage
├── test_diff_git_coverage.py      # Diff/git subprocess error path coverage
├── test_generator_trending_coverage.py # Generator trending integration coverage
├── test_check_pypi_readme_links.py  # PyPI README link validation tests
├── test_dependabot_standard.py     # Dependabot config, workflows and the shared review script
├── test_check_code_rules.py         # One bad and one good example for each project code rule
├── test_shared_helpers.py           # The shared helpers that the code rules point to
├── test_check_version_sync.py       # Version string sync validation across files
├── test_release_notes.py            # CHANGELOG section extraction for release notes
├── test_release_workflow.py         # release.yml, codeql.yml, and action pin contracts
├── test_cli_color_policy_e2e.py     # End-to-end CLI color policy behavior tests
├── test_completion.py               # Shell completion flag (--completion bash/zsh/fish)
├── cli_lab.py                      # Runs command lines with and without an option and compares them (used by test_contract_*.py)
├── contract_harness.py              # Runs the real CLI against a fake Adobe API (used by test_contract_*.py)
├── contract_site/                   # Installs the fake Adobe API in new Python processes
├── cja_mock.py                     # make_cja_mock(): a mock client with only the methods of cjapy.CJA
├── hermetic.py                     # Refuses network access and writes outside temporary folders
├── os_fake.py                      # fake_os(): replaces functions of os for one module only
├── suite_rules.py                  # Static rules for the test files, with the list of exceptions
├── test_contract_dependencies.py   # Every imported package is declared in pyproject.toml
├── test_contract_doc_links.py      # Links, anchors and file names in the docs and in messages exist
├── test_contract_entry_points.py  # The fast path and the full parser give the same answer, as a script, with python -m and for tab completion
├── test_contract_examples_integration.py # The example scripts work with the real CLI, and each file that they announce exists
├── test_contract_option_combinations_integration.py # Rules for two options or two values in one command line
├── test_contract_org_baseline.py  # Other settings are never reported as drift by --compare-org-report
├── test_contract_packaging.py      # Checks of scripts/check_dist.py: package contents and the installed tool
├── test_contract_repository.py     # Ignored files, changelog versions, counts typed by hand, slow test files
├── test_docs_inventory.py          # The inventory page has the weights and summary texts of the code
├── test_docs_repeated_text.py      # No long line stands in two guides
├── test_contract_test_suite.py     # The rules for the tests themselves, static and at run time
├── test_contract_text_parsers.py  # Every function that reads a value from text stands any text
├── test_contract_workflows.py      # CI workflows: local checks match CI, gates, time limits, versions
├── test_contract_harness.py         # Checks of the contract harness itself
├── test_contract_cli_docs.py       # Every command, option, default and variable in the docs, the examples and the messages is right
├── test_contract_option_effects_integration.py # Every option has an effect in every command, or a message names it
├── test_contract_option_names.py   # The code reads only options that the parser has
├── test_contract_option_scope.py   # The table of commands and options is complete, and two commands never run as one
├── test_contract_option_values.py  # No value of an option or a variable makes a traceback or is ignored in silence
├── state_harness.py                 # Failing file calls, damaged files and thread interleaving for the tests below
├── test_contract_locks.py           # Org lock promises for every backend, leftover file and failing OS call
├── test_contract_persisted_files.py # Every stored JSON file when it is damaged, cut, or written by two runs
├── test_contract_cache_keys.py      # Every cache gives the same result as a run with no cache
├── test_contract_credentials.py     # Every command finds the same credential in every source
├── test_contract_secrets.py         # No output, log or temporary file holds the secret or the token
├── test_contract_signals.py         # --watch stops at every line, and signal handlers share no lock
├── test_contract_batch.py          # Every data view of a batch has a result, and no process is left
├── test_contract_git.py            # Each Git command and API request of --git-commit fails in turn
├── test_contract_notion.py         # A Notion publish that stops half way is repaired by the next one
├── test_contract_retries.py        # Retry code, circuit breaker and log agree about each error answer
├── contract_oracles.py              # Reads every output format and judges it (used by test_contract_*.py)
├── contract_notion.py               # A small Notion workspace with the limits of the real API
├── test_contract_outputs.py         # Every mode and format with complete, hostile and empty organizations
├── test_contract_parity.py          # All formats of a report show the same values, whole
├── test_contract_inventory_parsers.py # Unknown functions, random formulas and damaged definitions
├── test_contract_metamorphic.py     # Hash seed, row and thread order, caches, filters and reversed diffs
├── test_contract_console.py        # Every console table keeps its columns and its values, also narrow and with colors
├── test_contract_dry_run.py        # A dry run deletes no file, and the preview of a prune names the files that the prune deletes
├── test_contract_statements.py     # Counts, labels, file names and claims in messages match the data
├── test_contract_missing_values.py # Every form of a missing value reads the same, in helpers, diffs and writers
├── test_contract_requests.py      # Fields and hidden components that the tool asks Adobe for, and repeated requests
├── test_contract_facts.py         # Text and JSON errors, log file and console, and other pairs that must say the same
├── test_contract_scripts.py       # The orchestrator script finds the reason of every failure of the real CLI
├── test_contract_scripts_e2e.py   # The example shell scripts run with the real CLI and write what they say
├── test_contract_texts.py         # Names in docstrings, hints, the newest changelog sections, images
├── test_contract_snippets.py      # Snippets in the docs agree with the files that they repeat
├── test_contract_naming.py        # The naming audit on generated names
├── test_contract_code.py          # Attributes that a lock protects, and errors printed by hand
├── test_contract_error_handlers.py # The check that a test runs every except clause
├── uncovered_handlers.txt         # The except clauses that no unit test runs yet
├── injected_errors.py             # Finds an injected error that nothing raises
├── product_state.py               # Puts the module-level state of the product back after each test
├── ticking_clock.py               # A clock that is one second later at each look
├── contract_run_oracles.py          # Rules about streams, exit codes and failures (used by test_contract_*.py)
├── test_contract_faults.py          # Every mode with API, file system and input file faults, and its streams
├── test_contract_pipeline_faults.py # Each stage of the pipeline raises once, and Notion fails
├── test_contract_inputs_and_gates.py # Names, credentials, questions and thresholds in every mode
├── test_contract_faults_e2e.py      # Faults that need real processes: workers, pipes, signals
├── test_derived_fields_coverage.py  # Derived field complexity scoring, logic summary, predicates
├── test_discovery_exceptions.py     # Discovery exception classification contracts
├── test_lock_backend_edge_cases.py  # Lock backend metadata I/O, stale detection, legacy parsing
├── test_org_analyzer_coverage.py    # Org analyzer governance, naming audit, sampling, memory, drift, clustering
├── test_org_analyzer_metadata_enrichment.py # Org analyzer metadata enrichment payload tests
├── test_orchestrator.py             # Automation orchestrator wrapper tests
├── test_pipeline_single.py          # Modular single-dataview pipeline wrapper tests
├── test_processing_execution_policy.py # Processing execution-policy derivation tests
├── test_github_actions_audit.py     # GitHub Actions audit workflow helper tests
├── test_example_automation_scripts.py # Automation shell script validation tests
├── test_exit_codes.py               # Exit code helpers and signal detection tests
├── test_json_io.py                  # JSON I/O atomic write and read tests
├── test_advisories.py               # Advisory model, builder, and rollup tests
├── test_agent_contract_docs.py      # Agent contract documentation validation tests
├── test_agent_contract_samples.py   # Agent contract sample fixture validation tests
├── test_agent_mode.py               # --agent-mode CLI preset and resolution tests
├── test_agent_output_contract.py    # Centralized agent-output contract resolver tests
├── test_agent_playbooks.py          # Agent playbook structural validation tests
├── test_agent_workflows.py          # Agent workflow shell script validation tests
├── test_manifest_agent_contract.py   # Manifest vs runtime capability drift tests
├── test_tool_manifests.py           # Tool manifest schema and content tests
├── test_watch_duration_parser.py    # parse_duration_seconds Nh|Nd|Nw grammar tests
├── test_redact_text.py              # redact_text public helper contract tests
├── test_watch_events.py             # cja-watch-event/v1 NDJSON schema conformance tests
├── test_watch_pipeline.py           # Watch pipeline cycle orchestrator tests
├── test_watch_cli.py                # Watch mode argparse acceptance and rejection tests
├── test_watch_prevalidation.py      # Watch flag semantic prevalidation tests
├── test_watch_command.py            # Watch command dispatch and signal handler tests
├── test_watch_signals.py            # SIGINT/SIGTERM exit-0 contract tests
├── test_watch_dispatch.py           # End-to-end dispatch wiring tests
├── test_watch_logging.py            # Structured-log event emission tests
├── test_notion_registry.py          # Notion page ID registry CRUD tests
├── test_notion_writer.py            # Notion block builder + API layer tests
├── test_ossie_output.py             # Apache Ossie model and portability report (--format ossie)
├── test_cli_notion.py               # CLI flag wiring for --format notion and --push-to-notion
├── test_push_to_notion.py           # --push-to-notion JSON ingest and error paths
├── test_cli_notion_database.py      # CLI flag wiring for --notion-create-database and --notion-database-id
├── test_notion_database.py          # Notion database creation and upsert tests
├── test_notion_org_publisher.py     # --org-report --format notion catalog publisher tests
├── test_notion_registry_v2.py       # Notion registry v2 schema and legacy v1 migration tests
├── test_cli_notion_prune.py         # CLI flag wiring for --notion-prune-orphans
├── test_cli_notion_repair.py        # CLI flag wiring for --notion-repair-database and --notion-print-database-schema
├── test_org_analyzer_similarity.py  # Org similarity characterization, streaming parity, thresholds, and dispatch tests
├── test_org_writers_csv.py          # Org components-CSV bucket-lookup characterization test
├── test_csv_staging.py              # Staged CSV bundle publication and completion manifest tests
├── test_sdr_markdown_escaping.py    # SDR markdown vectorized cell-escaping characterization test
├── test_diff_excel.py               # Diff Excel row-coloring characterization tests
├── test_diff_report_coverage.py     # Metadata policy and coverage in HTML/CSV/Excel diffs
├── test_diff_markdown_escaping.py   # Diff Markdown and PR comment table-cell escaping
├── test_org_snapshot_parse_cache.py # Org snapshot JSON parse-cache characterization test
├── test_diff_snapshot_retention.py  # Diff snapshot-retention parse-cache characterization test
├── test_diff_comparator_normalize.py # Diff field-normalization type-fast-path characterization test
├── test_logging_diagnostics.py      # emit_diagnostic isEnabledFor guard characterization tests
└── README.md                        # This file
```

**Total: 13,762 comprehensive tests**

### Test Count Breakdown

<!-- BEGIN GENERATED TEST CATEGORY SUMMARY -->
#### Category Summary

| Category | Tests | Files | Notes |
|----------|-------|-------|-------|
| `unit` | 12,701 | 226 | Default primary category for files without explicit integration/e2e/smoke scope |
| `integration` | 989 | 6 | Cross-module integration suites |
| `e2e` | 56 | 4 | End-to-end suites with a mocked external boundary |
| `smoke` | 16 | 2 | Lightweight command-mode coverage |
| `slow` | 0 | 0 | Overlay marker; these tests are also counted in a primary category |
| `contract` | 2,766 | 48 | Overlay marker for `test_contract_*.py`; these tests also run on Windows and macOS |
| **Primary Total** | **13,762** | **238** | **unit + integration + e2e + smoke** |

| CI Slice | Tests | Files | Selector |
|----------|-------|-------|----------|
| `test-unit` | 12,701 | 226 | `-m "unit and not slow"` |
| `test-integration` | 1,061 | 12 | `-m "integration or e2e or slow or smoke"` |
| `smoke-test` | 2,782 | 50 | `-m "smoke or contract"` |

> Coverage note: the `--cov-fail-under=95` gate currently runs only in the `test-unit` CI slice.
<!-- END GENERATED TEST CATEGORY SUMMARY -->


| Test File | Tests | Coverage Area |
|-----------|-------|---------------|
| `test_diff_comparison.py` | 196 | Data view diff comparison feature with inventory support |
| `test_ux_features.py` | 148 | UX features: --open, --stats, --output, --list-dataviews formats, inventory validation, inventory summary, include-all-inventory |
| `test_org_report.py` | 257 | Org-wide component analysis: config, distribution, similarity, output formats, large org scaling, output path aliases |
| `test_org_governance_checks.py` | 30 | Governance evaluation statuses, evidence scope, strict exits, and writer contracts |
| `test_org_report_integration.py` | 46 | Org-wide analysis integration tests: end-to-end flows, caching, filtering, governance |
| `test_cli.py` | 465 | Command-line interface and argument parsing |
| `test_profiles.py` | 122 | Multi-organization profile support |
| `test_derived_inventory.py` | 64 | Derived fields inventory feature |
| `test_diff_snapshot_cjapy_payloads.py` | 15 | Diff snapshot cjapy payload classification |
| `test_inventory_pragma_coverage.py` | 18 | Inventory pragma coverage hardening |
| `test_inventory_summary_cjapy_payloads.py` | 8 | Inventory summary cjapy payload classification |
| `test_inventory_utils.py` | 61 | Inventory utilities and helpers |
| `test_segments_inventory.py` | 71 | Segments inventory feature |
| `test_edge_cases.py` | 35 | Edge cases, configuration dataclasses, custom exceptions |
| `test_calculated_metrics_inventory.py` | 411 | Calculated metrics inventory feature |
| `test_git_integration.py` | 62 | Git integration, snapshot management, inventory snapshots |
| `test_output_formats.py` | 40 | CSV, JSON, HTML, Markdown output generation |
| `test_cja_initialization.py` | 58 | CJA connection and configuration validation |
| `test_cjapy_retry_interaction.py` | 58 | cjapy retry/status-payload normalization contract |
| `test_classify_component_payload.py` | 10 | Shared component payload classification helper |
| `test_utils.py` | 50 | Utility functions and helpers |
| `test_excel_formatting.py` | 37 | Excel sheet formatting and styling |
| `test_parallel_api_fetcher.py` | 41 | Parallel API data fetching |
| `test_api_tuning.py` | 25 | API worker auto-tuning |
| `test_error_messages.py` | 29 | Enhanced error messages and guidance |
| `test_explain_exit_code.py` | 45 | --explain-exit-code shared explainer, parser, fast-path, and run-summary behavior |
| `test_circuit_breaker.py` | 25 | Circuit breaker pattern |
| `test_retry.py` | 25 | Retry with exponential backoff |
| `test_batch_processor.py` | 34 | Batch processing of multiple data views |
| `test_validation_cache.py` | 32 | Validation result caching |
| `test_process_single_dataview.py` | 69 | End-to-end single data view processing |
| `test_process_liveness_smoke.py` | 6 | Cross-platform lock PID liveness probes (Windows-safe) |
| `test_optimized_validation.py` | 14 | Optimized data quality validation |
| `test_name_resolution.py` | 47 | Data view name to ID resolution |
| `test_shared_cache.py` | 30 | Shared validation cache |
| `test_logging_isolation.py` | 7 | Logging handlers, levels and flags restored between tests |
| `test_logging_optimization.py` | 19 | Logging performance optimizations |
| `test_env_credentials.py` | 17 | Environment variable credentials |
| `test_dry_run.py` | 20 | Dry-run mode functionality |
| `test_early_exit.py` | 11 | Early exit optimizations |
| `test_data_quality.py` | 33 | Data quality validation logic |
| `test_parallel_validation.py` | 8 | Parallel validation operations |
| `test_discovery_formatters.py` | 51 | Shared discovery formatters, WorkerArgs dataclass, _exit_error, BANNER_WIDTH |
| `test_discovery_normalization.py` | 17 | Discovery normalization helpers (missing values, owner extraction, tags) |
| `test_discovery_payloads.py` | 63 | Discovery payload classification (error detection, component extraction) |
| `test_discovery_component_consistency.py` | 7 | Discovery component retrieval consistency |
| `test_discovery_extraction.py` | 46 | Discovery module extraction and backwards-compat contracts |
| `test_discovery_dataset_metadata.py` | 27 | Connection-scoped dataset discovery metadata contracts |
| `test_diagnostic_events.py` | 26 | Structured diagnostic event vocabulary, logger adapters, and redaction |
| `test_output_content_validation.py` | 47 | Output format content validation (CSV, JSON, HTML, Excel, Markdown roundtrip) |
| `test_excel_publication.py` | 53 | Excel render/close/publication failures, destination integrity, and filesystem compatibility |
| `test_component_fetch_validation.py` | 31 | Metrics/dimensions error payloads classified as failed, not empty |
| `test_sdr_coverage.py` | 50 | SDR Coverage sheet/section, collected_components, quality gate rows |
| `test_inventory_operation_status.py` | 19 | Optional inventory completed/failed status, unavailable placeholders, run summary parity |
| `test_output_extraction_contracts.py` | 347 | Extraction contracts for output.diff and output.inventory |
| `test_malformed_api_responses.py` | 21 | Negative tests for malformed/unexpected API responses |
| `test_main_entry_points.py` | 58 | main() and _main_impl() entry points, dispatch, run_state, run summary |
| `test_quality_policy_and_run_summary.py` | 188 | Quality policy functions and run summary/status inference |
| `test_e2e_integration.py` | 16 | End-to-end integration tests with real pipeline, mocked API boundary |
| `test_api_client.py` | 45 | API client exception paths and error handling |
| `test_config_validation.py` | 64 | Configuration validation logic |
| `test_credentials.py` | 81 | Credential resolution and source selection |
| `test_credential_form.py` | 8 | Form check of the credential values, and the access to the sample file |
| `test_credential_lookup_pinned.py` | 32 | Pins which credential the lookup returns for the main source combinations |
| `test_credentials_standard.py` | 317 | Client ID mask, notices, file modes, sign-in codes, `--show-config`, `--profile-test` |
| `test_standard_cases.py` | 96 | Shared cases of the Adobe credentials standard v1, checked against `known-differences.json` |
| `test_performance_tracker.py` | 7 | Performance tracker (cache eviction, statistics) |
| `test_snapshot.py` | 108 | Diff snapshot creation and comparison |
| `test_requested_comparison_inventories.py` | 50 | Requested inventory completeness, CLI errors, and snapshot retention safety |
| `test_colors.py` | 122 | Console color formatting, themes, TTY detection |
| `test_exceptions.py` | 70 | Custom exception classes construction and formatting |
| `test_logging_redaction.py` | 185 | Logging, sensitive data redaction, JSON formatter |
| `test_config_dataclasses.py` | 89 | Config dataclasses and constants functions |
| `test_lock_manager.py` | 68 | Lock manager acquire/release/heartbeat lifecycle |
| `test_lazy_forwarding.py` | 74 | Lazy-forwarding infrastructure and make_getattr() |
| `test_lock_backend_edge_cases.py` | 173 | Lock backend metadata I/O, stale detection, legacy parsing |
| `test_derived_fields_coverage.py` | 214 | Derived field complexity scoring, logic summary, predicates |
| `test_org_analyzer_coverage.py` | 191 | Org analyzer governance, naming audit, sampling, memory, drift, clustering |
| `test_org_analyzer_metadata_enrichment.py` | 3 | Org analyzer metadata enrichment payload handling |
| `test_api_coverage.py` | 98 | API cache, quality, fetch, resilience exception paths |
| `test_diff_coverage.py` | 75 | Diff comparator, models, git integration edge cases |
| `test_generator_coverage.py` | 161 | Generator utility functions — coercion, normalization, diff formatting |
| `test_generator_discovery_compat_coverage.py` | 44 | Generator discovery helper parity with extracted list-command implementations |
| `test_segments_coverage.py` | 78 | Segment comparison operators, container types, sequence variants |
| `test_diff_inventory_output.py` | 112 | Inventory diff output across all formats (console, JSON, HTML, Excel, MD, CSV) |
| `test_cli_command_handlers.py` | 166 | CLI dispatch for --stats, --org-report, --list-snapshots, discovery inspection, diff config unpacking |
| `test_profile_management.py` | 57 | Interactive profile creation, import, test, show |
| `test_snapshot_commands.py` | 94 | Snapshot creation, comparison, name resolution |
| `test_config_and_resolution.py` | 134 | Config status, validation, stats, name resolution |
| `test_derived_fields_edge_cases.py` | 37 | Derived fields edge cases and coverage |
| `test_diff_command_coverage.py` | 70 | Diff command edge cases and coverage |
| `test_generator_interactive_and_console.py` | 57 | Generator interactive and console tests |
| `test_generator_remaining_coverage.py` | 88 | Generator remaining coverage edge cases |
| `test_interactive_discovery_coverage.py` | 132 | Interactive discovery and helpers coverage |
| `test_lock_backends.py` | 51 | Lock backends edge cases and coverage |
| `test_main_impl_cli_coverage.py` | 107 | _main_impl CLI path coverage |
| `test_main_impl_coverage.py` | 66 | _main_impl coverage edge cases |
| `test_org_cache_branches.py` | 131 | Org cache branch coverage |
| `test_org_writer_compat_contracts.py` | 116 | Org writer compatibility boundary contract tests |
| `test_org_writer_coverage.py` | 176 | Org writer edge cases and coverage |
| `test_output_writer_coverage.py` | 39 | Output writer edge cases and coverage |
| `test_backwards_compat.py` | 34 | Backwards compatibility tests |
| `test_exception_contracts.py` | 19 | Exception boundary contract tests |
| `test_update_test_counts.py` | 7 | Test count validation tests |
| `test_type_check_setup.py` | 44 | mypy setup: stubs against the installed libraries, lazy modules, strict settings |
| `test_parameters_are_passed_on.py` | 3 | A function passes each parameter on to the functions that take it too |
| `test_cli_smoke_modes.py` | 10 | CLI smoke tests for core command modes |
| `test_generator_mock_contract.py` | 2 | Generator mock symbol contract tests |
| `test_completion.py` | 56 | Shell completion flag (--completion bash/zsh/fish) |
| `test_contract_dependencies.py` | 5 | Every imported package is declared in pyproject.toml |
| `test_contract_doc_links.py` | 2 | Links, anchors and file names in the docs and in messages exist |
| `test_contract_entry_points.py` | 30 | The fast path and the full parser give the same answer, as a script, with python -m and for tab completion |
| `test_contract_examples_integration.py` | 3 | The example scripts work with the real CLI, and each file that they announce exists |
| `test_contract_option_combinations_integration.py` | 248 | Rules for two options or two values in one command line |
| `test_contract_org_baseline.py` | 40 | Other settings are never reported as drift by --compare-org-report |
| `test_contract_packaging.py` | 8 | Checks of scripts/check_dist.py: package contents and the installed tool |
| `test_contract_repository.py` | 12 | Ignored files, changelog versions, counts typed by hand, slow test files |
| `test_docs_inventory.py` | 7 | The inventory page has the weights and summary texts of the code |
| `test_docs_repeated_text.py` | 6 | No long line stands in two guides |
| `test_contract_test_suite.py` | 23 | The rules for the tests themselves, static and at run time |
| `test_contract_text_parsers.py` | 12 | Every function that reads a value from text stands any text |
| `test_contract_workflows.py` | 34 | CI workflows: local checks match CI, gates, time limits, versions |
| `test_contract_harness.py` | 55 | Checks of the contract harness itself |
| `test_contract_faults.py` | 232 | Every mode with API, file system and input file faults, and its streams |
| `test_contract_pipeline_faults.py` | 52 | Each stage of the pipeline raises once, and Notion fails |
| `test_contract_inputs_and_gates.py` | 77 | Names, credentials, questions and thresholds in every mode |
| `test_contract_cli_docs.py` | 165 | Every command, option, default and variable in the docs, the examples and the messages is right |
| `test_contract_option_effects_integration.py` | 615 | Every option has an effect in every command, or a message names it |
| `test_contract_option_names.py` | 6 | The code reads only options that the parser has |
| `test_contract_option_scope.py` | 212 | The table of commands and options is complete, and two commands never run as one |
| `test_contract_option_values.py` | 76 | No value of an option or a variable makes a traceback or is ignored in silence |
| `test_contract_faults_e2e.py` | 27 | Faults that need real processes: workers, pipes, signals |
| `test_contract_locks.py` | 66 | Org lock promises for every backend, leftover file and failing OS call |
| `test_contract_persisted_files.py` | 84 | Every stored JSON file when it is damaged, cut, or written by two runs |
| `test_contract_cache_keys.py` | 35 | Every cache gives the same result as a run with no cache |
| `test_contract_credentials.py` | 29 | Every command finds the same credential in every source |
| `test_contract_secrets.py` | 11 | No output, log or temporary file holds the secret or the token |
| `test_contract_signals.py` | 5 | --watch stops at every line, and signal handlers share no lock |
| `test_contract_batch.py` | 7 | Every data view of a batch has a result, and no process is left |
| `test_contract_git.py` | 3 | Each Git command and API request of --git-commit fails in turn |
| `test_contract_notion.py` | 2 | A Notion publish that stops half way is repaired by the next one |
| `test_contract_retries.py` | 3 | Retry code, circuit breaker and log agree about each error answer |
| `test_contract_outputs.py` | 80 | Every mode and format with complete, hostile and empty organizations |
| `test_contract_parity.py` | 26 | All formats of a report show the same values, whole |
| `test_contract_inventory_parsers.py` | 91 | Unknown functions, random formulas and damaged definitions |
| `test_contract_metamorphic.py` | 42 | Hash seed, row and thread order, caches, filters and reversed diffs |
| `test_contract_console.py` | 42 | Every console table keeps its columns and its values, also narrow and with colors |
| `test_contract_dry_run.py` | 55 | A dry run deletes no file, and the preview of a prune names the files that the prune deletes |
| `test_contract_statements.py` | 44 | Counts, labels, file names and claims in messages match the data |
| `test_contract_missing_values.py` | 45 | Every form of a missing value reads the same, in helpers, diffs and writers |
| `test_contract_requests.py` | 5 | Fields and hidden components that the tool asks Adobe for, and requests that it repeats |
| `test_contract_facts.py` | 74 | Text and JSON errors, log file and console, and other pairs that must say the same |
| `test_contract_scripts.py` | 27 | The orchestrator script finds the reason of every failure of the real CLI |
| `test_contract_scripts_e2e.py` | 6 | The example shell scripts run with the real CLI and write what they say |
| `test_contract_texts.py` | 7 | Names in docstrings, hints, the newest changelog sections, workflow examples and images |
| `test_contract_snippets.py` | 32 | Snippets in the docs agree with the TOML, YAML and JSON files that they repeat |
| `test_contract_naming.py` | 4 | The naming audit on generated names |
| `test_contract_code.py` | 4 | Attributes that a lock protects, and errors printed by hand |
| `test_contract_error_handlers.py` | 3 | The check that a test runs every except clause |
| `test_exception_narrowing.py` | 55 | Exception narrowing boundary tests |
| `test_coverage_hardening.py` | 101 | Coverage hardening tests |
| `test_trending_models.py` | 53 | Trending dataclass construction and bridge tests |
| `test_trending_discovery.py` | 105 | Snapshot cache discovery, deltas, drift scoring |
| `test_trending_cli.py` | 9 | --trending-window CLI flag parsing |
| `test_trending_output.py` | 23 | Trending output across all 6 formats |
| `test_trending_integration.py` | 15 | Trending backwards compatibility and integration |
| `test_org_snapshot_utils.py` | 149 | Org snapshot helper utilities edge cases |
| `test_org_trending_contracts.py` | 108 | Org/trending public API contract tests |
| `test_org_trending_adversarial.py` | 51 | Adversarial and stress tests for trending |
| `test_cli_diff_contracts.py` | 104 | CLI/diff public API contract tests |
| `test_list_command_edge_cases.py` | 68 | List command edge cases and coverage |
| `test_cli_commands_config_coverage.py` | 55 | Config command edge cases and coverage |
| `test_cli_execution.py` | 81 | CLI execution edge cases and coverage |
| `test_diff_git_coverage.py` | 35 | Diff/git subprocess error path coverage |
| `test_generator_trending_coverage.py` | 19 | Generator trending integration coverage |
| `test_check_pypi_readme_links.py` | 33 | PyPI README link validation |
| `test_dependabot_standard.py` | 12 | Dependabot config, workflows and the shared review script |
| `test_check_code_rules.py` | 56 | One bad and one good example for each project code rule |
| `test_shared_helpers.py` | 20 | The shared helpers that the code rules point to |
| `test_check_version_sync.py` | 20 | Version string sync validation across files |
| `test_release_notes.py` | 10 | CHANGELOG section extraction for release notes |
| `test_release_workflow.py` | 75 | release.yml, codeql.yml, and action pin contracts |
| `test_cli_color_policy_e2e.py` | 7 | End-to-end CLI color policy behavior tests |
| `test_discovery_exceptions.py` | 6 | Discovery exception classification contracts |
| `test_orchestrator.py` | 25 | Automation orchestrator wrapper CLI and exit-code handling |
| `test_pipeline_single.py` | 2 | Modular single-dataview pipeline wrapper tests |
| `test_processing_execution_policy.py` | 17 | Processing execution-policy derivation tests |
| `test_github_actions_audit.py` | 7 | GitHub Actions audit workflow helper and manifest staging tests |
| `test_example_automation_scripts.py` | 4 | Automation shell script validation tests |
| `test_exit_codes.py` | 11 | Exit code helpers and signal detection tests |
| `test_json_io.py` | 44 | JSON I/O atomic write and read tests |
| `test_lock_info_normalization.py` | 54 | Lock-info normalization classmethod direct unit tests |
| `test_resilience_edge_cases.py` | 74 | Resilience edge-case tests |
| `test_cache_edge_cases.py` | 20 | Cache edge-case tests |
| `test_quality_edge_cases.py` | 29 | Quality edge-case tests |
| `test_tuning_edge_cases.py` | 15 | Tuning edge-case tests |
| `test_fetch_edge_cases.py` | 12 | Fetch edge-case tests |
| `test_advisories.py` | 55 | Advisory model, builder, and rollup tests |
| `test_agent_contract_docs.py` | 27 | Agent contract documentation validation tests |
| `test_agent_contract_samples.py` | 7 | Agent contract sample fixture validation tests |
| `test_agent_mode.py` | 68 | --agent-mode CLI preset and resolution tests |
| `test_agent_output_contract.py` | 46 | Centralized agent-output contract resolver tests |
| `test_agent_playbooks.py` | 37 | Agent playbook structural validation tests |
| `test_agent_workflows.py` | 70 | Agent workflow shell script validation tests |
| `test_manifest_agent_contract.py` | 17 | Manifest vs runtime capability drift tests |
| `test_tool_manifests.py` | 42 | Tool manifest schema and content tests |
| `test_watch_duration_parser.py` | 24 | parse_duration_seconds Nh|Nd|Nw grammar tests |
| `test_redact_text.py` | 4 | redact_text public helper contract tests |
| `test_watch_events.py` | 8 | cja-watch-event/v1 NDJSON schema conformance tests |
| `test_watch_pipeline.py` | 11 | Watch pipeline cycle orchestrator tests |
| `test_watch_cli.py` | 11 | Watch mode argparse acceptance and rejection tests |
| `test_watch_prevalidation.py` | 57 | Watch flag semantic prevalidation tests |
| `test_watch_command.py` | 26 | Watch command dispatch and signal handler tests |
| `test_watch_signals.py` | 9 | SIGINT/SIGTERM exit-0 contract tests |
| `test_watch_dispatch.py` | 2 | End-to-end dispatch wiring tests |
| `test_watch_logging.py` | 4 | Structured-log event emission tests |
| `test_notion_registry.py` | 19 | Notion page ID registry CRUD tests |
| `test_notion_writer.py` | 137 | Notion block builder + API layer tests |
| `test_ossie_output.py` | 86 | Apache Ossie model and portability report (--format ossie) |
| `test_cli_notion.py` | 51 | CLI flag wiring for --format notion and --push-to-notion |
| `test_push_to_notion.py` | 22 | --push-to-notion JSON ingest and error paths |
| `test_cli_notion_database.py` | 34 | CLI flag wiring for --notion-create-database and --notion-database-id |
| `test_notion_database.py` | 42 | Notion database creation and upsert tests |
| `test_notion_org_publisher.py` | 15 | --org-report --format notion catalog publisher tests |
| `test_notion_registry_v2.py` | 25 | Notion registry v2 schema and legacy v1 migration tests |
| `test_cli_notion_prune.py` | 20 | CLI flag wiring for --notion-prune-orphans |
| `test_cli_notion_repair.py` | 14 | CLI flag wiring for --notion-repair-database and --notion-print-database-schema |
| `test_org_analyzer_similarity.py` | 50 | Org similarity characterization, streaming parity, thresholds, and dispatch tests |
| `test_org_writers_csv.py` | 4 | Org components-CSV bucket-lookup characterization test |
| `test_csv_staging.py` | 17 | Staged CSV bundle publication and completion manifest tests |
| `test_sdr_markdown_escaping.py` | 7 | SDR markdown vectorized cell-escaping characterization test |
| `test_diff_excel.py` | 13 | Diff Excel row-coloring characterization tests |
| `test_diff_report_coverage.py` | 30 | Metadata policy and coverage in HTML/CSV/Excel diffs |
| `test_diff_markdown_escaping.py` | 4 | Diff Markdown and PR comment table-cell escaping |
| `test_org_snapshot_parse_cache.py` | 3 | Org snapshot JSON parse-cache characterization test |
| `test_diff_snapshot_retention.py` | 113 | Diff snapshot-retention parse-cache characterization test |
| `test_diff_comparator_normalize.py` | 39 | Diff field-normalization type-fast-path characterization test |
| `test_logging_diagnostics.py` | 2 | emit_diagnostic isEnabledFor guard characterization tests |
| **Total** | **13,762** | **Collected via pytest --collect-only** |

## Running Tests

### Run All Tests

```bash
# Using uv (recommended)
uv run pytest

# Or with activated virtual environment
pytest
```

### Run By Test Category

Markers are auto-assigned centrally in `tests/conftest.py`. New non-unit test
modules should include `integration`, `e2e`, `smoke`, `slow`, or `perf` in the
filename so they land in the intended CI slice without manual marker plumbing.

```bash
# Fast default development loop
uv run pytest -m "unit and not slow"

# Cross-module integration coverage
uv run pytest -m integration

# End-to-end flows with a mocked external boundary
uv run pytest -m e2e

# Lightweight smoke checks for core command modes
uv run pytest -m smoke

# Performance or intentionally slower slices
uv run pytest -m slow

# Everything except the slower/non-unit slices
uv run pytest -m "unit and not slow and not integration and not e2e and not smoke"
```

### Recommended Local Commands

```bash
# Fast pre-push loop (matches the Linux unit CI slice)
uv run pytest -m "unit and not slow"

# Full pre-merge validation
uv run pytest tests/ -q --tb=short
```

### Run Specific Test Files

```bash
# Test CLI functionality
uv run pytest tests/test_cli.py

# Test data quality validation
uv run pytest tests/test_data_quality.py

# Test optimized validation
uv run pytest tests/test_optimized_validation.py

# Test output formats
uv run pytest tests/test_output_formats.py

# Test utility functions
uv run pytest tests/test_utils.py

# Test early exit optimization
uv run pytest tests/test_early_exit.py

# Test logging optimization
uv run pytest tests/test_logging_optimization.py

# Test parallel validation
uv run pytest tests/test_parallel_validation.py

# Test validation caching
uv run pytest tests/test_validation_cache.py

# Test dry-run mode
uv run pytest tests/test_dry_run.py

# Test retry with exponential backoff
uv run pytest tests/test_retry.py

# Test environment variable credentials
uv run pytest tests/test_env_credentials.py

# Test enhanced error messages
uv run pytest tests/test_error_messages.py

# Test diff comparison feature
uv run pytest tests/test_diff_comparison.py

# Test edge cases, configuration dataclasses, and custom exceptions
uv run pytest tests/test_edge_cases.py
```

### Run Specific Test Classes or Functions

```bash
# Run a specific test class
uv run pytest tests/test_cli.py::TestCLIArguments

# Run a specific test function
uv run pytest tests/test_cli.py::TestCLIArguments::test_parse_single_data_view
```

### Run Tests with Verbose Output

```bash
uv run pytest -v
```

### Run Tests with Coverage Report

```bash
# Install pytest-cov first
uv add --dev pytest-cov

# Run with coverage
uv run pytest --cov=cja_auto_sdr --cov-report=html --cov-report=term
```

## Test Categories

### Marker Taxonomy

- `unit`: Default marker for tests that are not explicitly classified as `integration`, `e2e`, or `smoke`
- `integration`: File-level integration suites such as `test_git_integration.py`, `test_org_report_integration.py`, and `test_trending_integration.py`
- `e2e`: End-to-end suites such as `test_e2e_integration.py` and `test_cli_color_policy_e2e.py`
- `smoke`: Lightweight command-mode coverage in `test_cli_smoke_modes.py` and lock PID liveness probes in `test_process_liveness_smoke.py`
- `contract`: Added to every test in a `test_contract_*.py` file, besides its primary marker. The macOS and Windows jobs run these tests
- `slow`: Performance-oriented tests matching `*_perf.py` or `*_slow.py` filename patterns (e.g. a future `test_cache_perf.py`)

### CI Mapping

- Linux unit coverage job: `pytest -m "unit and not slow" --cov=...`
- Linux integration job: `pytest -m "integration or e2e or slow or smoke"`
- macOS/Windows smoke job: `pytest -m "smoke or contract"` plus direct CLI smoke commands
- Release-gate focused PR job: targeted contract tests for version sync and CLI color policy

### CLI Tests (`test_cli.py`)
- **Argument parsing**: Tests command-line argument parsing
- **Data view validation**: Tests data view ID format validation
- **Flag handling**: Tests --version, --quiet, --dry-run, --validate-only, --list-dataviews, --skip-validation, --sample-config, --max-issues flags
- **Cache flags**: Tests --enable-cache, --clear-cache, --cache-size, --cache-ttl flags
- **Constants validation**: Tests that CLI defaults match module constants
- **Sample config generation**: Tests generate_sample_config function
- **UX improvements**: Tests file size formatting and new flags
- **Error handling**: Tests error cases and edge conditions

### Data Quality Tests (`test_data_quality.py`)
- **Duplicate detection**: Tests detection of duplicate component names
- **Missing field detection**: Tests detection of missing required fields
- **Null value detection**: Tests detection of null values in critical fields
- **Severity classification**: Tests proper severity level assignment
- **Clean data handling**: Tests that clean data produces minimal issues

### Optimized Validation Tests (`test_optimized_validation.py`)
- **Single-pass validation**: Tests optimized validation correctness
- **Performance comparison**: Tests performance improvements vs original
- **Vectorized operations**: Tests vectorized pandas operations
- **Edge cases**: Tests handling of special characters, empty data, missing columns

### Output Format Tests (`test_output_formats.py`)
- **CSV output**: Tests CSV file generation and structure
- **JSON output**: Tests JSON format and validity
- **HTML output**: Tests HTML generation and styling
- **Markdown output**: Tests GitHub/Confluence-compatible markdown generation
  - Table formatting and escaping
  - Collapsible sections for large tables
  - Table of contents with anchor links
  - Issue summary with emoji indicators
  - Unicode support
- **Cross-format consistency**: Tests data consistency across formats
- **Unicode handling**: Tests special characters and encoding

### Utility Tests (`test_utils.py`)
- **Logging setup**: Tests log file creation and configuration
- **Config validation**: Tests configuration file validation
- **Filename sanitization**: Tests filename helper functions
- **Performance tracking**: Tests performance measurement utilities

### Early Exit Tests (`test_early_exit.py`)
- **Empty DataFrame handling**: Tests early exit on empty data
- **Missing required fields**: Tests early exit when fields missing
- **Performance impact**: Tests that early exit improves performance

### Environment Credentials Tests (`test_env_credentials.py`)
- **Environment variable loading**: Tests loading credentials from environment variables
- **Priority handling**: Tests that env vars take precedence over config file
- **Partial credentials**: Tests handling of incomplete credentials
- **Missing credentials**: Tests error handling for missing required credentials

### Logging Optimization Tests (`test_logging_optimization.py`)
- **Production mode**: Tests minimal logging in production mode
- **Log level filtering**: Tests conditional logging based on severity
- **Summary logging**: Tests aggregated issue logging
- **Performance impact**: Tests logging overhead reduction

### Parallel Validation Tests (`test_parallel_validation.py`)
- **Concurrent execution**: Tests parallel validation correctness
- **Thread safety**: Tests lock-protected operations
- **Performance benchmarking**: Tests parallel speedup
- **Error handling**: Tests error handling in parallel mode

### Validation Caching Tests (`test_validation_cache.py`)
- **Cache operations**: Tests cache hit/miss behavior
- **LRU eviction**: Tests least recently used eviction
- **TTL expiration**: Tests time-to-live functionality
- **Thread safety**: Tests concurrent cache access
- **Performance**: Tests cache performance improvements

### Retry Tests (`test_retry.py`)
- **Decorator behavior**: Tests retry_with_backoff decorator
- **Exponential backoff**: Tests delay calculation and progression
- **Jitter**: Tests randomization of delays
- **Retryable exceptions**: Tests which exceptions trigger retry
- **Non-retryable exceptions**: Tests immediate failure for non-retryable errors
- **Max retries**: Tests retry limit enforcement
- **Function wrapper**: Tests make_api_call_with_retry function
- **Metadata preservation**: Tests functools.wraps behavior

### Enhanced Error Message Tests (`test_error_messages.py`)
- **HTTP error messages**: Tests all HTTP status code error messages (400, 401, 403, 404, 429, 500, 502, 503, 504)
- **Network error messages**: Tests ConnectionError, TimeoutError, SSLError messages
- **Configuration error messages**: Tests file not found, invalid JSON, missing credentials, invalid format
- **Data view error messages**: Tests not found errors with and without available count
- **Message formatting**: Tests error message structure, sections, and suggestions
- **Documentation links**: Tests that all error messages include help links
- **Integration**: Tests ErrorMessageHelper integration with retry mechanism and validation

### Parallel API Fetcher Tests (`test_parallel_api_fetcher.py`)
- **Initialization**: Tests ParallelAPIFetcher class initialization and configuration
- **fetch_all_data**: Tests parallel data fetching from CJA API
- **_fetch_metrics**: Tests metrics retrieval with error handling
- **_fetch_dimensions**: Tests dimensions retrieval with error handling
- **_fetch_dataview_info**: Tests data view info retrieval with fallback handling
- **Error handling**: Tests graceful handling of API failures and empty responses
- **Logging**: Tests proper logging of fetch operations and errors

### Batch Processor Tests (`test_batch_processor.py`)
- **Initialization**: Tests BatchProcessor class initialization and worker configuration
- **process_batch**: Tests batch processing workflow with multiple data views
- **print_summary**: Tests summary output formatting and statistics
- **Worker coordination**: Tests parallel worker execution and result collection
- **Error handling**: Tests continue-on-error behavior and failure tracking
- **Result aggregation**: Tests collection and reporting of processing results

### Process Single Dataview Tests (`test_process_single_dataview.py`)
- **Success scenarios**: Tests end-to-end processing with valid configuration
- **Output formats**: Tests CSV, JSON, HTML, and Markdown output generation
- **File naming**: Tests output file naming with data view names and IDs
- **Caching**: Tests cache enable/disable configuration
- **Skip validation**: Tests processing with validation disabled
- **Error handling**: Tests handling of API errors and invalid data views
- **Logger configuration**: Tests proper logger setup and teardown

### Excel Formatting Tests (`test_excel_formatting.py`)
- **Metrics sheet**: Tests Metrics sheet formatting and column widths
- **Dimensions sheet**: Tests Dimensions sheet formatting and styles
- **Data Quality sheet**: Tests severity color-coding and formatting
- **Metadata sheet**: Tests key-value pair formatting
- **Column widths**: Tests auto-width calculation and limits
- **Row heights**: Tests row height configuration
- **Multiple sheets**: Tests formatting across all sheet types
- **Error handling**: Tests graceful handling of formatting errors

### CJA Initialization Tests (`test_cja_initialization.py`)
- **initialize_cja**: Tests CJA client initialization with config file and env vars
- **validate_data_view**: Tests data view validation and existence checking
- **list_dataviews**: Tests data view listing and output formatting
- **validate_config_only**: Tests configuration validation without processing
- **Config file loading**: Tests JSON config file parsing and validation
- **Environment credentials**: Tests loading credentials from environment variables
- **Connection testing**: Tests API connection verification
- **Error scenarios**: Tests handling of invalid configs, missing credentials, and API failures

### Diff Comparison Tests (`test_diff_comparison.py`)
- **DataViewSnapshot**: Tests snapshot creation, serialization (to_dict), deserialization (from_dict)
- **SnapshotManager**: Tests save, load, list snapshots, and error handling for invalid files
- **DataViewComparator**: Tests comparison logic, change detection, custom labels, ignore fields
- **DiffSummary**: Tests has_changes property, total_changes calculation
- **DiffOutputWriters**: Tests all output formats (Console, JSON, Markdown, HTML, Excel, CSV)
- **ComparisonFields**: Tests default field comparison (name, title, description, type, schemaPath)
- **ID-based matching**: Tests that components are matched by ID, not by name
- **Metadata comparison**: Tests data view metadata change tracking
- **CLI arguments**: Tests parsing of --diff, --snapshot, --diff-snapshot, --changes-only, --summary, --ignore-fields, --diff-labels
- **Edge cases**: Tests empty snapshots, all added/removed, special characters in names

### Edge Cases Tests (`test_edge_cases.py`)
- **Custom Exception Hierarchy**: Tests CJASDRError, ConfigurationError, APIError, ValidationError, OutputError
- **Configuration Dataclasses**: Tests RetryConfig, CacheConfig, LogConfig, WorkerConfig, SDRConfig
- **SDRConfig.from_args**: Tests configuration creation from command-line arguments
- **Default Configuration Instances**: Tests DEFAULT_RETRY, DEFAULT_CACHE, DEFAULT_LOG, DEFAULT_WORKERS
- **OutputWriter Protocol**: Tests Protocol implementation and runtime checking
- **Retry Edge Cases**: Tests zero retries, zero delay, large exponential base
- **Empty DataFrame Handling**: Tests validation cache and quality checker with empty DataFrames
- **Cache Edge Cases**: Tests size=1, short TTL, identical DataFrame with different item types
- **DataFrame Column Handling**: Tests missing/extra columns in validation
- **Concurrent Access**: Tests cache operations under concurrent load

### Inventory Utils Tests (`test_inventory_utils.py`)
- **Utility functions**: Tests shared utility functions for inventory modules
- **ID extraction**: Tests component ID extraction from various formats
- **Field formatting**: Tests field formatting and normalization
- **Error handling**: Tests graceful handling of invalid inputs
- **Type validation**: Tests type checking and validation utilities

## Test Fixtures

Test fixtures are defined in `conftest.py`:

- **`mock_config_file`**: Creates a temporary mock configuration file
- **`mock_cja_instance`**: Provides a mocked CJA API instance
- **`sample_metrics_df`**: Sample metrics DataFrame for testing
- **`sample_dimensions_df`**: Sample dimensions DataFrame with test data
- **`temp_output_dir`**: Temporary directory for test outputs
- **`large_sample_dataframe`**: Large DataFrame (500 rows) for performance testing
- **`sample_data_dict`**: Complete data dictionary for output format testing
- **`sample_metadata_dict`**: Metadata dictionary for output format testing
- **`large_metrics_df`**: Large metrics DataFrame (1000 rows) for performance testing
- **`large_dimensions_df`**: Large dimensions DataFrame (1000 rows) for performance testing
- **`mock_env_credentials`**: Mock OAuth environment credentials
- **`clean_env`**: Temporarily clears credential environment variables
- **`restore_logging_state_after_test`** (autouse): Puts the handlers, level, `propagate` flag and `disabled` flag of every logger back to the state they had before the test. A handler that a test added is removed and closed, so a handler on a closed `capsys` stream cannot write "--- Logging error ---" in a later test

## Writing New Tests

### Test Naming Conventions

- Test files: `test_*.py`
- Test classes: `Test*`
- Test functions: `test_*`

### Example Test

```python
def test_example_functionality():
    """Test description"""
    # Arrange
    input_data = "test_input"

    # Act
    result = function_under_test(input_data)

    # Assert
    assert result == expected_output
```

### Using Fixtures

```python
def test_with_fixture(mock_config_file):
    """Test using a fixture"""
    result = validate_config_file(mock_config_file)
    assert result is not None
```

## Continuous Integration

These tests can be integrated into CI/CD pipelines:

### GitHub Actions Example

```yaml
name: Tests

on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: '3.14'
      - name: Install dependencies
        run: |
          pip install uv
          uv sync
      - name: Run tests
        run: uv run pytest
```

## Test Coverage Goals

- **CLI tests**: 100% coverage of argument parsing and validation
- **Data quality tests**: 90%+ coverage of validation logic
- **Optimized validation**: 95%+ coverage of performance-critical paths
- **Output formats**: 90%+ coverage of all export formats
- **Utility tests**: 80%+ coverage of helper functions
- **Performance tests**: All optimization features benchmarked
- **Thread safety**: Concurrent operations tested under load
- **Overall target**: 85%+ code coverage across all modules

## Troubleshooting

### Tests Failing Locally

1. **Ensure dependencies are installed**:

   ```bash
   uv sync
   ```

2. **Check Python version**:

   ```bash
   python3 --version  # Should be 3.11 or higher
   ```

3. **Clear pytest cache**:

   ```bash
   rm -rf .pytest_cache __pycache__ tests/__pycache__
   ```

### Import Errors

If you see import errors, ensure the project root is in Python path:

```bash
export PYTHONPATH="${PYTHONPATH}:$(pwd)"
uv run pytest
```

## Rules for Tests

`tests/hermetic.py` checks every test while it runs:

- A test cannot connect to another computer.
- A test cannot write in the repository or in the real home folder. Each test starts in an empty working folder and with an empty home folder.
- A test must not leave a signal handler, a thread or a child process behind. Changed environment variables and the working folder are put back after the test.
- A warning from our own code is an error. In CI, this includes text files that are opened without an encoding.
- A test that runs for more than 5 minutes stops the run and prints the stack of every thread.

`tests/suite_rules.py` checks the source of the tests:

- `sleep`: do not wait a fixed time for another thread or process. Wait for an event.
- `clock`: do not compare measured times, except in a slow test.
- `deadline`: a wait that protects against a hang must allow at least 10 seconds.
- `hollow`: every test must be able to fail.
- `mock-client`: a mock of the CJA client must come from `make_cja_mock()`.
- `os-patch`: a fake for a low-level function of `os` must not replace it for the whole process. Use `fake_os()` from `tests/os_fake.py`.
- `assert a or b` is not allowed in new code, because one half can be true by accident.

When a rule does not fit, add the place and the reason to `EXCEPTIONS` in that file. The test fails when an exception is no longer needed.

A test must not depend on the tests before it. To run the suite in another order:

```bash
uv run pytest tests/ --order-seed random
```

The first lines of the output name the seed. Pass that number instead of `random` to get the same order again.

## Best Practices

1. **Isolated tests**: Each test should be independent
2. **Mock external dependencies**: Use `make_cja_mock()` from `tests/cja_mock.py` for the CJA client
3. **Clear assertions**: Use descriptive assertion messages
4. **Fast execution**: Keep unit tests fast (< 1 second each)
5. **Descriptive names**: Use clear, descriptive test function names

## Sync Test Counts

Regenerate test counts in docs after adding or removing tests:

```bash
.venv/bin/python scripts/update_test_counts.py
```

Check for drift (CI-friendly):

```bash
.venv/bin/python scripts/update_test_counts.py --check
```

The sync script also fails if collected `test_*.py` modules are missing from
the `tests/README.md` inventory tree or count table.

## Completed Enhancements

- [x] Performance benchmarking tests (implemented in test_optimized_validation.py)
- [x] Tests for output formats including Excel (test_output_formats.py)
- [x] Tests for batch processing functionality (test_batch_processor.py)
- [x] Org-wide analysis tests (test_org_report.py) (including large org scaling, output path aliases, memory warnings, smart cache invalidation)
- [x] Org-wide analysis integration tests (test_org_report_integration.py) (end-to-end flows, caching, filtering, governance thresholds)
- [x] Profile management tests (test_profiles.py)
- [x] API worker auto-tuning tests (test_api_tuning.py)
- [x] Circuit breaker pattern tests (test_circuit_breaker.py)
- [x] Shared validation cache tests (test_shared_cache.py)
- [x] Calculated metrics inventory tests (test_calculated_metrics_inventory.py)
- [x] Segments inventory tests (test_segments_inventory.py)
- [x] Derived fields inventory tests (test_derived_inventory.py)
- [x] Inventory utilities tests (test_inventory_utils.py)
- [x] Git integration tests (test_git_integration.py)
- [x] Inventory diff support in snapshot comparisons (test_diff_comparison.py)
- [x] Inventory summary and include-all-inventory tests (test_ux_features.py)
- [x] Parallel validation tests (test_parallel_validation.py)
- [x] Validation caching tests (test_validation_cache.py)
- [x] Early exit optimization tests (test_early_exit.py)
- [x] Logging optimization tests (test_logging_optimization.py)
- [x] Retry with exponential backoff tests (test_retry.py)
- [x] CLI quick wins tests: --version, --quiet flags (test_cli.py)
- [x] Cache flags tests: --enable-cache, --clear-cache, --cache-size, --cache-ttl (test_cli.py)
- [x] Constants validation tests (test_cli.py)
- [x] Environment variable credentials tests (test_env_credentials.py)
- [x] Parallel API fetcher tests (test_parallel_api_fetcher.py)
- [x] Process single dataview tests (test_process_single_dataview.py)
- [x] Excel formatting tests (test_excel_formatting.py)
- [x] CJA initialization tests (test_cja_initialization.py)
- [x] Name resolution tests (test_name_resolution.py)
- [x] Data view diff comparison tests (test_diff_comparison.py): snapshots, comparison logic, output formats, CLI arguments, name resolution
- [x] Edge case tests (test_edge_cases.py): custom exceptions, configuration dataclasses, OutputWriter Protocol, boundary conditions

## Future Enhancements

- [ ] Add integration tests with actual CJA API (optional, requires credentials)
- [ ] Add end-to-end tests with real data views (optional)
- [ ] Add load testing for batch processing at scale (50+ data views)
- [ ] Add memory profiling tests for large datasets
- [ ] Add network failure simulation tests

# WowFactor Test Suite Documentation

Current inventory of the test suite, how to run it, and the harness that keeps
it honest. (The previous version of this file described the April 2026 suite —
60 passing tests, deleted files, fixed failures — and has been rewritten.)

## Overview

- **1,545 tests** across 64 test files, collected in <1 s, full run ≈ 6 minutes
  on the reference machine (CPython 3.14.10, Textual 8.2.8).
- Pytest config lives in `pyproject.toml`: `asyncio_mode = "auto"`, markers
  `slow` and `integration`, `testpaths = ["tests"]`.
- The suite mixes pure unit tests, Textual `run_test()`/Pilot behavior pilots
  against the real `WowFactorTUI`, and AST/structural guards.

## Running

```bash
pytest tests/                              # full suite (~6 min)
pytest tests/test_benchmark_math.py -v     # one file
pytest tests/ -m "not slow"                # marker filter
pytest tests/ --cov=. --cov-report=html    # coverage (pytest-cov is a dev extra)
```

The launcher (`wowfactor.py`) and CI both use the same declared floor:
Python 3.12+. The suite is verified green on CPython 3.12.16 and 3.14.10.

## Harness (`tests/conftest.py`, `tests/factories.py`)

- **`factories.py`** — `make_result()` / `make_result_dict()` produce the REAL
  nested result shape derived from `core.results.BenchmarkResult` (including
  `schema_version`, `wall_time_seconds`, `warmup_seconds`; `total_operations`
  is derived from `ops_per_second * duration_seconds` so a fixture can never
  describe a record the app could not write). No test fabricates flat dicts.
- **Corpus write-guard** — a session fixture installs a write-redirect guard
  (`core.benchmark.set_results_write_guard`): any corpus mutation that resolves
  to the real `benchmark_results/` lands in a per-session sandbox instead.
  Production never installs the guard.
- **Corpus snapshot detector** — an autouse guard snapshots the real corpus
  (file set + per-file size/mtime) once per session and re-verifies after every
  test; any test that adds, deletes, or modifies a real corpus file fails by
  name with a bounded diff.
- **Pilot fixtures** — `pilot_app()` / `wowfactor_app()` boot the real app
  headlessly for behavior tests. Note: `run_test()` defaults
  `notifications=False`; pilots that assert toasts must pass `notifications=True`.
- **Navigation snapshot/restore** — an autouse fixture isolates
  `NavigationManager` state between pilots.

## Inventory (by group, collected counts)

### Engine & workers — 80 tests
| File | Tests | Focus |
|---|---|---|
| `test_benchmark_math.py` | 28 | warmup exclusion, measured-phase denominator, schema v2 provenance, ops/sec invariant |
| `test_benchmark_worker.py` | 36 | run orchestration, stop event, cache invalidation, interrupted-run semantics |
| `test_threading_logic.py` | 3 | worker threading mechanics |
| `test_threading_ui_integration.py` | 9 | validation, single-notify, stop-event plumbing |
| `test_cpu_sleep.py` | 2 | cooldown timing |
| `test_worker_cancel.py` | 1 | cancellation path |
| `test_worker_integration.py` | 1 | end-to-end run |

### Data contract & results — 123 tests
| File | Tests | Focus |
|---|---|---|
| `test_results_model.py` | 35 | `core/results.py` typed model, parsing, `ResultIndex` |
| `test_result_contract.py` | 29 | AST lint: no raw-dict schema reads anywhere under `ui/` |
| `test_result_consumption.py` | 8 | screens consume typed results correctly |
| `test_factories.py` | 17 | fixtures cross-checked against the real validator |
| `test_score_version_segregation.py` | 34 | v1/v2 segregation: rankings, engine scoping, UI columns, cross-scale refusal |

### Validation & config — 58 tests
| File | Tests | Focus |
|---|---|---|
| `test_validation.py` | 47 | duration/threads/batch-runs bounds (batch floor is 1, ceiling 100) |
| `test_config_manager.py` | 11 | profiles + JSON settings store |

### Analytics & comparison — 126 tests
| File | Tests | Focus |
|---|---|---|
| `test_analytics_engine.py` | 54 | statistics, trends, outliers, comparison math |
| `test_comparator.py` | 10 | `ResultsComparator` (core utility; no UI callers) |
| `test_aggregation.py` | 9 | best-score aggregation |
| `test_comp_keyboard_shortcuts.py` | 24 | harmonized binding vocabulary |
| `test_comp_ui_ux_consistency.py` | 11 | Help keymap vs. framework merged bindings |
| `test_comp_data_visualization.py` | 4 | chart data plumbing |
| `test_comp_error_handling.py` | 4 | compare error paths |
| `test_comp_regression.py` | 4 | pinned regressions |
| `test_comp_search_filters.py` | 4 | filter behavior |
| `test_comp_integration.py` | 2 | end-to-end compare |

### Export — 80 tests
| File | Tests | Focus |
|---|---|---|
| `test_exporters.py` | 53 | all four formats + analytics reports, atomic writes, version columns |
| `test_export_functionality.py` | 13 | `export_results()` pipeline, real error surfacing |
| `test_export_formats.py` | 8 | format correctness |
| `test_export_improvements.py` | 6 | export edge cases |

### UI screens & navigation — 256 tests
| File | Tests | Focus |
|---|---|---|
| `test_app_comprehensive.py` | 62 | broad app behavior |
| `test_i6_profile_creation.py` | 29 | ProfilesScreen CRUD + active-profile prefill |
| `test_i3_compare_cpu_dropdown.py` | 22 | Compare screen behavior |
| `test_i5_footer.py` | 23 | footer/bindings presence |
| `test_i4_progress_bars.py` | 14 | progress API facts, mode toggle, cooldown interruptibility |
| `test_confirm_modal.py` | 15 | ConfirmModal: real delete, cancel paths, honest wording |
| `test_navigation.py` | 14 | navigation contract + negative guards |
| `test_notifications.py` | 12 | native notify pilots |
| `test_settings_screen.py` | 16 | all three themes reachable, live-apply + persist, switches, data section |
| `test_pagination.py` | 9 | page math, clamping, goto |
| `test_charts_ui.py` | 16 | Insights tabs, trend pane ids, sparklines |
| `test_scores_screen.py` | 8 | modes, empty/error/corrupt states |
| `test_compare_screen.py` | 5 | dropdown population, verdict, column safety |
| `test_i2_search_filter.py` | 5 | debounce coalescing, single disk scan |
| `test_reachability.py` | 6 | every SCREENS entry reachable from the menu (C6) |

### Theme & design system — 202 tests
| File | Tests | Focus |
|---|---|---|
| `test_design_system.py` | 148 | token completeness, WCAG matrix computed from palette constants, CSS coverage, render pilots |
| `test_theme_tokens.py` | 42 | palette/token integrity, TCSS hygiene (no `$var:` defs, no hex literals) |
| `test_theme_switching.py` | 12 | theme resolution + persistence round-trip |

### System integration — 16 tests
| File | Tests | Focus |
|---|---|---|
| `test_system_deps.py` | 12 | GameMode status query (pure; no install path exists) |
| `test_power_management.py` | 4 | `PowerPlanManager` (core utility; no UI callers) |

### Integrity & honesty — 61 tests
| File | Tests | Focus |
|---|---|---|
| `test_data_integrity.py` | 43 | path anchoring, atomic writes, filename uniqueness, save-failure signaling |
| `test_corpus_isolation_guard.py` | 13 | the write-guard and snapshot detector themselves |
| `test_honesty.py` | 5 | no algorithm selector in `ui/`; capability sentence pinned verbatim |

### Defect-campaign batches — 269 tests
Regression nets from the December 2026 defect-fix campaign; each batch pins one
defect class with pre-fix discrimination proven.
| File | Tests | Focus |
|---|---|---|
| `test_launcher_deps_batch.py` | 62 | launcher hygiene, dependency drift audit, dead-code deletion guards |
| `test_math_honesty_batch.py` | 43 | std-dev definition, winner/tie math, trend provenance, histogram coverage |
| `test_uistate_config_batch.py` | 38 | disclosure widgets, class-toggled visibility, merged-binding help, persistence rollback |
| `test_r3_regression_batch.py` | 41 | round-3 regression findings |
| `test_concurrency_perf_batch.py` | 30 | non-blocking batch, stop event, no UI-thread scans |
| `test_error_handling_batch.py` | 21 | single corpus reader, cleanup scope, counted==deleted |
| `test_closeout_fixes.py` | 33 | close-out items (scale disclosure, suspect marking, default-screen trap) |
| `test_error_handling.py` | 1 | legacy smoke |

### Infrastructure & startup — 274 tests
| File | Tests | Focus |
|---|---|---|
| `test_harness_all_paths.py` | 127 | cross-cutting core+UI path coverage |
| `test_import_hygiene.py` | 105 | every module imports on the declared floor; no eager-annotation traps |
| `test_integration_app_startup.py` | 23 | app boots to the menu |
| `test_pilot_harness.py` | 17 | the pilot harness itself |
| `test_final_functionality.py` | 2 | legacy end-to-end smoke |

## Environment-sensitive tests (known, reported)

Two tests can fail for environmental reasons, not code reasons:

1. `test_uistate_config_batch.py::TestMalformedValueIsMarkedInvalidNotFatal::test_the_real_corpus_is_unaffected`
   asserts the live corpus contains exactly 4056 records. It fails whenever the
   corpus legitimately grows (e.g. a real benchmark run adds a v2 record). The
   assertion guards the value-gate fix, but hardcoding the count makes it
   corpus-drift-sensitive.
2. `test_benchmark_math.py::TestWarmupExclusion::test_multithread_denominator_is_the_phase_length_not_the_sum`
   is timing-sensitive under full-suite load (thread-startup stagger); it passes
   in isolation.

Everything else was green at the last QA gate (1545 passed / 0 failed on both
CPython 3.12.16 and 3.14.10).

## CI

`.github/workflows/ci.yml` — Ubuntu, Python 3.12 and 3.13 matrix:
`ruff check .`, then `pytest tests/` (with `test_benchmark_worker.py` split
into a separate `continue-on-error` step with a 60 s timeout, because real
benchmark runs are slow on shared runners).

## Notes

- `tests/test_worker_cancel_proper.py` is an empty file (0 collected); it is a
  leftover placeholder, not coverage.
- The suite writes to `logs/wowfactor.log` and may touch `~/.config/wowfactor/`
  when tests build a default `ConfigManager`. Neither is the benchmark corpus,
  but both are outside the repo's isolation guarantees.
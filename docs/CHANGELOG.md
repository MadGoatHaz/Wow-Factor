# Changelog

All notable changes to the WOW Factor TUI project will be documented in this file.

## [Unreleased] — branch `feature/arcade-theme` (2026-12-05 → 2026-12-06, not merged)

The rebuild + defect-fix campaign. Summary; the authoritative per-chunk record
lives in `work/DEV_LOG.md` (untracked scratchpad) and the commit log.

### Changed
- **UI rebuilt: 14 screens → 8 screens + 2 modals** (`menu`, `run`, `scores`,
  `compare`, `insights`, `profiles`, `settings`, `help` + `confirm`/`goto`
  modals). Single+batch benchmark merged into one Run screen; Best+All scores
  merged into one Scores screen with a mode toggle; Analytics+Trends merged into
  Insights; profile selection+creation merged into Profiles. Dead modules
  deleted (custom toast overlay, loading overlay, cleanup screens, old views,
  unregistered export menu, dead DI/service layer).
- **Arcade theme system**: three registered themes — `arcade` (default),
  `high-contrast` (WCAG AAA, test-asserted), `classic` (verbatim fallback).
  Switchable in Settings (live-apply, persisted) or via `WOWFACTOR_THEME`.
  `styles.tcss` is token-only (no file-level `$var` defs, no hex literals —
  test-enforced).
- **Data contract fixed once in core**: typed accessors in `core/results.py`
  (`BenchmarkResult`/`SystemInfo`, `parse_result`, `ResultIndex` cache,
  version helpers, plausibility classifier). The UI no longer hand-rolls raw
  dict reads; an AST test enforces it.
- **Score denominator fixed (MATH-01)**: `ops_per_second` now divides by the
  measured phase, not warmup+measured. New records carry `schema_version: 2`,
  `wall_time_seconds`, `warmup_seconds`. v1 files are never rewritten. The UI
  segregates v1/v2 (Version column, per-version best blocks, per-scale trend
  series, cross-scale comparison refused, mixed-corpus warning).
- **Launcher**: no sudo-install prompt, no per-launch `pip install --upgrade`
  drift; dependency drift reported against `core/versions.py` known-good list.
- **Honesty disclosures**: capability summary rendered verbatim ("1 of 22
  schema algorithms implemented"), suspect-score marking (>1e9 ops/sec),
  not-computable statistics instead of fabricated zeros, real deleted counts on
  Clear Invalid Scores, quit-mid-run wording that matches reality.
- **Data integrity**: package-root-anchored paths (`core/paths.py`), atomic
  writes everywhere (`core/atomic_write.py`), unique result filenames
  (pid+seq), one corpus reader (`core/results.py::read_result_file`), failed
  saves raise instead of reporting success, test-suite corpus write-guard +
  snapshot detector.

### Fixed (defect campaign, abbreviated)
- Concurrency: non-blocking batch runs, cooperative stop event (interrupted
  runs save nothing), no UI-thread corpus scans, sliced interruptible warmup
  wait.
- Error handling: single non-raising corpus reader, no over-deletion in
  cleanup (`results_*.json` only), counted-N == deleted-M reporting, export
  errors surfaced with real text.
- UI state/config: disclosures no longer clobber each other, class-toggled
  visibility fixed repo-wide, help keymap generated from Textual's real merged
  bindings, profile persistence rollback on save failure, `set_setting`
  failures surfaced as errors.
- Math honesty: sample (Bessel-corrected) std dev with "not computable" for
  n<2, winner decided from means (ties → no winner), trend slope provenance,
  histogram coverage disclosure.
- Regression batch R3: std-dev producers closed at the definition, export
  filename collisions, sweep hygiene.

### Known issues (reported, not fixed)
- `wowfactor` console script broken after pip install: the root-level
  `wowfactor` module is not declared in the distribution
  (`[tool.setuptools.packages.find]` includes only `core*`/`ui*`).
- `tests/test_uistate_config_batch.py::test_the_real_corpus_is_unaffected`
  hardcodes a corpus count (4056) and fails when the live corpus grows.
- Test suite appends to `logs/wowfactor.log` and may touch
  `~/.config/wowfactor/` when tests build a default `ConfigManager` (neither is
  the benchmark corpus).

## [1.1.1] - 2026-07-12

Version bump (`61dbb7f`). Notable changes in this period:

- **Benchmark engine moved from multiprocessing to threads** (`fb5c0dd`) — the
  sin/cos/sqrt/exp/log workload is GIL-releasing C-extension math, and threads
  kept every score already on disk valid. (A later campaign kept threading and
  fixed the score denominator; see Unreleased.)
- Duplicate screen classes eliminated; `views.py` split into rendering/charts/
  navigation modules; JSON schema validation added for benchmark profiles.
- The frequency-monitor thread and the power-plan manager still existed in the
  tree at this point (both already dead code paths); both were later removed
  during the defect campaign (see Unreleased).

## [1.1.0] - 2025-12-08

### Added
- **GameMode Integration**: Added support for Feral Interactive's GameMode on Linux to request high-performance mode during benchmarks.
- **Accurate Frequency Monitoring**: Implemented real-time CPU frequency tracking using `psutil` (and `/proc/cpuinfo` on Linux) for precise performance metrics.
- **Benchmark Engine V2**:
    - **Multiprocessing**: Replaced threading with multiprocessing to bypass the GIL and fully utilize all CPU cores.
    - **Math-Heavy Workload**: Switched to a complex floating-point calculation model (sin, cos, sqrt) for more realistic stress testing.
    - **Warmup Phase**: Added a 2-second warmup period before measurement to allow CPU frequency to stabilize at peak levels.
- **Compact UI**: Refined the user interface to be more compact and usable on smaller screens (e.g., 80x24 terminals).

### Changed
- **Project Structure**: Refactored the codebase into a modular structure:
    - `core/`: Contains core logic (benchmarking, power management, system dependencies).
    - `ui/`: Contains UI components and screens.
    - `wowfactor.py`: Simplified entry point.
- **Documentation**: Updated `README.md` and `DOCUMENTATION.md` to reflect the new architecture and features.

### Fixed
- **Pagination**: Removed complex and buggy pagination logic in favor of a simpler, more robust approach.
- **Charts**: Removed incomplete chart implementation to focus on core stability.
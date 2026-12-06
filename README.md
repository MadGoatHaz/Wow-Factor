# 👾 WOW FACTOR 👾

![Version](https://img.shields.io/badge/version-1.1.1-ff00ff.svg)

A CPU benchmark tool with an 80's arcade aesthetic, built on
[Textual](https://textual.textualize.io/). It runs a fixed arithmetic workload,
reports throughput in ops/sec, and stores every result locally so scores can be
ranked, compared, charted, and exported.

```
 __      __               ___________              __
/  \    /  \______  _  __ \_   _____/____    _____/  |_  ___________
\   \/\/   /  _ \ \/ \/ /  |    __) \__  \ _/ ___\   __\/  _ \_  __ \
 \        (  <_> )     /   |     \   / __ \\  \___|  | (  <_> )  | \/
  \__/\  / \____/ \/\_/    \___  /  (____  /\___  >__|  \____/|__|
       \/                      \/        \/     \/
```

## What it is

A terminal CPU benchmark that produces a comparable score. You run it on a
machine, get a number (ops/sec), and the app accumulates that number into a
local history you can stack up against other CPUs and against your own past
runs. The UI is a Textual TUI with an 80's arcade theme (neon-on-black, pixel
borders, block-art banner).

This is a developer tool, not a marketing benchmark. The app discloses what its
engine can and cannot do, labels scores with their scale, refuses to present
incomparable numbers as comparable, and never fabricates a statistic it cannot
compute.

## What it can do

- **Single and batch benchmarks.** Configurable duration (integer seconds, > 0)
  and thread count (1 … `cpu_count`). Batch mode adds a run count (1–100 per the
  validator) and a cooldown between runs, and renders a per-run table plus an
  average row. Stops are cooperative — the workload checks a stop event between
  op batches — and interrupted runs are not saved.
- **One workload, honestly labeled.** The engine implements exactly one
  workload: a mixed float/int/bit arithmetic loop
  (`core/benchmark.py::_cpu_workload` — `sin`/`cos`/`sqrt`/`pow`/`exp`/`log`,
  integer mul/mod/div, shift/xor masking) with a 5-second discarded warmup.
  The result schema's vocabulary declares 22 algorithm identifiers, but those
  exist only for validating historical/external profile files. There is no
  algorithm selector, and the app states the gap verbatim on the Run screen and
  in Settings → Data: *"Engine: mixed-arithmetic (float/int/bit). 1 of 22
  schema algorithms implemented."*
- **CPU comparison.** Pick two CPU models and a score scale; get a winner
  banner with delta %, per-CPU statistics, and a bar chart. Comparing across
  v1/v2 scales is refused by name, not silently averaged.
- **Score history.** Best-per-CPU rankings (1ST/2ND/3RD medal glyphs) and a
  full paginated list of every run, with a Version column on every row.
  Debounced (250 ms) in-memory search across CPU model, platform, and
  timestamp. Results claiming implausible throughput (> 10⁹ ops/sec) are marked
  SUSPECT in the table and rankings — kept on disk, never silently deleted or
  rewritten, and never presented without the mark.
- **Insights.** Distribution histogram (with bin-coverage disclosure), trend
  charts per CPU and per score scale, and stats tables: per-CPU statistics,
  IQR outlier detection, thread efficiency, and improvement rates. Statistics
  that cannot be computed from the data (e.g. std dev from one sample) render
  as "not computable", never as a fabricated zero.
- **Export.** CSV, JSON, XML, and YAML through a single path
  (`core/exporters.py`) into `data/exports/` with timestamped filenames.
  Export failures surface the real error text; nothing is swallowed.
- **Profiles.** Named benchmark default sets (duration / threads / batch runs /
  cooldown) with create, edit, delete, and an active-profile mechanism — the Run
  screen prefills from the active profile. Stored under
  `~/.config/wowfactor/`.
- **Settings.** Theme picker (live-applied and persisted), terminal bell on
  completion, stored reduced-motion / CRT-overlay / ceremony preferences (the
  labels disclose that the corresponding visual effects do not ship yet),
  corpus counts, engine capability summary, GameMode availability, export
  directory, and Clear Invalid Scores behind a confirmation modal that reports
  the real deleted count.
- **Help.** A keymap generated live from each screen's actual bindings, so the
  help screen cannot drift from the app.

## Score versions: v1 vs v2 — read this before comparing old numbers

In builds from July 2026 onward (the commit that replaced multiprocessing with
threads deleted the post-warmup timer reset), the saved `duration_seconds`
spanned the 5-second warmup **plus** the measured phase, while
`total_operations` counted only the measured phase. The saved `ops_per_second`
was therefore systematically low — by a factor of `(5 + d) / d` for a requested
duration `d`. A 2026-12-05 fix (score schema **v2**) divides by the measured
phase only, so new records for *identical hardware* score **1.08×–6.0× higher**
than records written by the diluted builds (60 s runs → 1.08×, 15 s → 1.33×,
5 s → 2.0×, 1 s → 6.0×).

Consequences, all enforced in the app:

- **v1 and v2 scores are not comparable.** A v1→v2 "improvement" on the same
  machine is a denominator fix, not speed.
- Existing files are never rewritten or migrated. A record with no
  `schema_version` key is v1 (legacy); new records carry `schema_version: 2`,
  plus `wall_time_seconds` and `warmup_seconds` as separate fields.
- The UI segregates the scales: every score row carries its Version;
  best-per-CPU ranks within per-version blocks; trend charts draw one series
  per scale; the Compare screen refuses cross-scale pairs; mixed corpora show
  an explicit warning.

## Installation

**Requirements:** Python 3.12+ (the launcher hard-fails below that).
Developed and tested on **Linux**; CI runs on Ubuntu with Python 3.12 and 3.13.
The reference runtime is CPython 3.14.10 with Textual 8.2.8.

### From a checkout (recommended)

```bash
python wowfactor.py
```

The launcher creates `./.venv` if missing, installs only missing dependencies
(never `--upgrade`, so no silent version drift), re-launches itself inside the
venv, and starts the TUI. Dependencies
(`requirements.txt`, mirrored in `pyproject.toml`):

```text
textual>=8.0,<9.0
rich>=14.2,<16
psutil>=5.9.0
py-cpuinfo>=9.0.0
textual-plotext>=0.6.0
plotext>=5.0.0
```

The build is verified against textual 8.2.8, rich 14.3.3, psutil 7.2.2,
py-cpuinfo 9.0.0, textual-plotext 1.0.1, plotext 5.3.2 (the list in
`core/versions.py`). The app logs a warning — but still runs — when your
install differs from that list.

### pip install

```bash
pip install -e ".[dev]"
```

> **Known packaging defect (reported, not fixed):** the `wowfactor` console
> script declared in `pyproject.toml` does not work after pip install. The
> entry point targets the root-level `wowfactor` module, but the distribution
> only declares the `core*`/`ui*` packages, so the module is not installed and
> the script fails with `ModuleNotFoundError`. Use `python wowfactor.py` from a
> checkout.

### GameMode (optional)

WowFactor only *reports* whether Feral GameMode is available (`gamemoded` on
PATH) — once at launch (log) and in Settings → Data. It does not install
GameMode, and it does not request high-performance mode during runs.

## Usage

Launch the app and you land on the **main menu**: a status strip (run count ·
CPU count · platform count · last run, labelled by score scale) and eight
buttons. `?` opens Help on any screen; `b`/`Escape` go back; `q` quits (with a
confirmation modal if a benchmark is mid-run).

- **Run Benchmark** — SINGLE | BATCH radio. Duration and threads inputs; batch
  adds run count and cooldown. A progress bar runs during the measured phase;
  completion shows one headline result (single) or the per-run table + average
  (batch), the score scale used, and exactly one notification. The Run screen
  also states the workload it is about to run.
- **Scores & Rankings** — BEST-PER-CPU | ALL-RUNS modes over one table: rank
  medals, CPU, platform, threads, ops/sec, version, timestamp. Search,
  pagination (`g` jumps to a page), and export (pick CSV/JSON/XML/YAML, then
  Export).
- **Compare CPUs** — two CPU selects plus a scale select. The verdict banner
  names the winner with ▲/▼ delta %, the table carries a Δ % column (sign
  convention stated in the header), and a bar chart follows.
- **Insights** — Distribution / Trend / Stats tabs. Trend draws one color-coded
  series per CPU and per scale; Stats includes outlier flags, thread
  efficiency, and improvement rates.
- **Profiles** — list, set active, create, edit, delete (delete confirmed).
- **Settings** — theme radios (live-apply), sound/motion/ceremony switches,
  and the Data section (counts, capability summary, GameMode status, export
  directory, Clear Invalid Scores).
- **Help** — the live keymap for the current screen.

Textual's built-in `ctrl+p` command palette works throughout.

## Architecture

```
core/                  engine + data (no Textual imports)
  benchmark.py         workload, warmup, measured-phase timing, atomic save,
                       corpus scan, test write-guard
  results.py           THE data contract: typed BenchmarkResult/SystemInfo,
                       parse_result / is_valid_result, schema-version helpers,
                       plausibility classifier, best/rank/filter/group
                       helpers, thread-safe mtime+size-keyed ResultIndex
  analytics_engine.py  statistics, trends, outliers, thread efficiency
  exporters.py         CSV/JSON/XML/YAML + analytics report export
  config.py            profiles + JSON settings (~/.config/wowfactor/)
  schema.py            profile validation vocabulary (22 algorithm ids —
                       validation-only, never a capability claim)
  capabilities.py      the honest capability statement the UI renders verbatim
  versions.py          verified-dependency contract (launcher + app audit it)
  paths.py             package-root-anchored data paths (never CWD-relative)
  atomic_write.py      temp-file + rename durability for every write
  system_deps.py       GameMode availability (pure query)
  validation.py        input bounds   exceptions.py  logging_config.py
  comparator.py        power.py       (tested core utilities; no UI callers)

ui/                    Textual app
  app.py               WowFactorTUI; SCREENS registry = 8 screens + 2 modals;
                       theme registration + resolution
  theme.py             3 palettes, token map, WCAG contrast math, build_themes()
  styles.tcss          references theme tokens only — no file-level $vars, no
                       hex literals (test-enforced; defs would shadow
                       Theme.variables)
  screens/             main_menu, benchmark, scores, views/charts (compare),
                       analytics (insights), profiles, settings, help,
                       confirmation (ConfirmModal), goto (GotoPageModal);
                       base_screen.py harmonizes b/Escape/q/? bindings
  navigation.py  settings_keys.py  shared.py (theme-aware header/gradient)
```

**Data contract.** Results are nested JSON records in `benchmark_results/`
(one file per run, `results_*.json`, unique suffixes, atomic writes). v2 shape:
`timestamp`, `duration_seconds` (measured phase), `total_operations`,
`ops_per_second`, `num_threads`, `wall_time_seconds`, `warmup_seconds`,
`schema_version: 2`, `system{platform, processor_model, processor_frequency}`,
`file_path`. v1 records lack the version/warmup/wall-time keys and their
`duration_seconds` means warmup + measured. The UI reads results **only**
through the typed accessors in `core/results.py`; an AST test fails the build
if any screen hand-rolls a raw-dict schema read. Other locations:
`data/exports/` (exports), `logs/wowfactor.log` (runtime log),
`~/.config/wowfactor/{defaults,benchmark_profiles,settings}.json` (config).
All paths anchor to the package root, so launching from another directory
never splits the corpus.

## Testing

```bash
pytest tests/
```

~1,545 tests, about 6 minutes on the reference machine. The suite is
corpus-isolated: a session write-guard redirects any corpus mutation into a
sandbox, and a per-test snapshot detector fails any test that touches
`benchmark_results/`. CI (`.github/workflows/ci.yml`) runs ruff + pytest on
Ubuntu with Python 3.12 and 3.13. Suite layout, harness details, and the
environment-sensitive tests are documented in `docs/TESTS_README.md`.

## Themes

Three themes, switchable in **Settings → Appearance** (live-applied, persisted
across restarts) or via the `WOWFACTOR_THEME` environment variable (which takes
precedence):

- **arcade** (default) — neon magenta/cyan/yellow on deep-space black-violet.
- **high-contrast** — pure black/white with yellow + cyan accents; every token
  ≥ 7:1 (WCAG AAA), computed from palette constants and asserted in tests.
- **classic** — the pre-arcade palette, kept verbatim as a fallback.

Meaning is never carried by color alone: ranks carry `1ST`/`2ND`/`3RD` text and
medal glyphs, deltas carry `▲`/`▼`/`─` glyphs. Textual has no screen-reader
API, so accessibility here means contrast, redundancy, keyboard completeness,
and motion control — not assistive-technology support.

## Known limitations

- **One workload.** Mixed-arithmetic only. The 22 schema algorithm identifiers
  are a validation vocabulary, not capabilities; there is no selector and none
  is planned without a real implementation.
- **Linux only.** Developed and tested on Linux; CI runs on Ubuntu. The current
  build has not been tested on Windows or macOS. (Some older result files in
  long-lived corpora carry other platforms' system info from earlier versions —
  that is history, not support.)
- **Scores are not cross-machine metrology.** ops/sec depends on machine state
  (frequency scaling, thermals, background load). There is no reference-machine
  normalization, so comparisons between machines are indicative, not certified.
  v1 vs v2 is worse than indicative: not comparable at all (see above).
- **GameMode is optional and unused at run time.** The app reports availability
  only; it neither installs nor invokes it.
- **Threaded, not multiprocessing.** The workload runs on Python threads;
  measured scaling across threads is modest and erratic (~1.2–1.9× at 4 threads
  on the reference machine). A multiprocessing redesign was deliberately not
  done: it would invalidate every score already on disk.
- **Stored preferences without effects.** The reduced-motion, CRT-overlay, and
  ceremony switches store preferences; the corresponding visual effects do not
  ship yet. The Settings labels say so.
- **`wowfactor` console script broken after pip install** (packaging defect,
  reported above; use `python wowfactor.py`).
- **Progress bar asymptotes just below 100%** before being hidden on
  completion — by design, pinned by tests.

## Project layout (quick reference)

| Path | What |
|---|---|
| `wowfactor.py` | Launcher: venv bootstrap, dependency audit, launch |
| `core/` | Benchmark engine, data contract, analytics, exporters, config |
| `ui/` | Textual app, themes, screens |
| `tests/` | Pytest suite (~1,545 tests) |
| `benchmark_results/` | Result corpus (user data — the app never deletes it silently) |
| `data/exports/` | Exported files |
| `docs/` | Changelog, test documentation, historical records |
| `.github/workflows/ci.yml` | CI: ruff + pytest on Ubuntu (3.12, 3.13) |

## License

MIT — see [LICENSE](LICENSE).
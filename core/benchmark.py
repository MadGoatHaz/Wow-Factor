# wow_core.py
# This module contains all data processing and benchmark functions from wow.py

import os
import datetime
import logging
import time
import json
import re
import platform
import uuid
from typing import List, Dict, Any, Optional, Callable, Tuple, Union
from collections import OrderedDict
import multiprocessing
import math
import threading
import queue
import warnings
from dataclasses import dataclass, field

from core import paths
from core.atomic_write import atomic_open
from core.exceptions import BenchmarkSaveError
from core.results import get_index, scan_results

# NOTE (R-16/C5): the former `from core.power import PowerPlanManager` import
# was DEAD — nothing in the run path used it, and wiring a power plan into
# measured runs would change benchmark behaviour (plan §10: math untouched).
# PowerPlanManager remains a tested core-library utility (core/power.py,
# tests/test_power_management.py); the Settings screen discloses GameMode
# availability instead of implying the run path uses it.

# Module-level logger for structured logging
logger = logging.getLogger(__name__)

# Constants
# ---------------------------------------------------------------------------
# FIX-D01 (DATA-INTEGRITY): every data path is anchored to the PACKAGE ROOT via
# core.paths, NEVER to os.getcwd(). These were the literal strings
# "logs" / "benchmark_results" / "logs/wowfactor.log", so launching the app
# from any other directory silently split the corpus: `cd /tmp && .../wowfactor.py`
# created /tmp/benchmark_results/ and showed "NO RESULTS YET" while the user's
# 4056-file corpus sat untouched next to the code.
#
# They remain plain MODULE ATTRIBUTES on purpose — tests repoint them
# (monkeypatch.setattr(benchmark, "BENCHMARK_DIR", tmp)) and the write-redirect
# guard below still compares realpath(BENCHMARK_DIR). Only the DEFAULT moved.
LOG_DIR = paths.log_dir()
BENCHMARK_DIR = paths.corpus_dir()
LOG_FILE = paths.log_file()
WARMUP_DURATION = 5.0  # Seconds of DISCARDED warmup before the measured phase

#: Largest single ``stop_event.wait()`` slice used while waiting out the warmup
#: (FIX-D23). Small enough that a stop lands within one slice of the request,
#: large enough that a 5 s warmup costs ~100 wakeups rather than thousands.
_WARMUP_POLL_SLICE = 0.05

#: On-disk result schema version written by :func:`save_benchmark_results`.
#:
#: ``1`` (legacy — every file already in ``benchmark_results/``):
#:     ``duration_seconds`` is the WHOLE run wall time INCLUDING the warmup
#:     phase, and ``ops_per_second = total_operations / duration_seconds``.
#:     The headline score is therefore diluted by
#:     ``measured / (warmup + measured)`` — 0.167 at a 1 s request, 0.750 at
#:     15 s, 0.923 at 60 s (MATH-01 / audit B-01).
#: ``2`` (written from R-17 on):
#:     ``duration_seconds`` is the MEASURED phase only (warmup excluded) and
#:     ``ops_per_second = total_operations / duration_seconds`` is the true
#:     throughput; ``wall_time_seconds`` and ``warmup_seconds`` record what v1
#:     packed into the single ``duration_seconds`` field.
#:
#: A record with no ``schema_version`` key is v1. v1 and v2 scores are NOT
#: comparable: for identical hardware a v2 score is
#: ``(warmup + measured) / measured`` times higher. Legacy files are NEVER
#: rewritten (the correction factor is not recoverable per file — see
#: ``work/scratch/probe_math_r17.log`` P1/P5: 1113 of 4056 corpus files have
#: ``duration_seconds < WARMUP_DURATION``, so they cannot all have been written
#: by the warmup-inflating code path).
RESULT_SCHEMA_VERSION = 2

# ---------------------------------------------------------------------------
# FIX-CORPUS-ISOLATION — test write-redirect guard
# ---------------------------------------------------------------------------
# ROOT CAUSE of the corpus-pollution defect (QA-FINAL-GATE, 2026-12-06):
# ``BENCHMARK_DIR`` is a CWD-RELATIVE module constant and every mutation path
# below resolved it directly, so ANY test that called ``save_benchmark_results``
# / ``execute_single_benchmark_run`` / ``cleanup_invalid_scores`` without
# repointing ``BENCHMARK_DIR`` wrote real records into the user's
# ``benchmark_results/`` corpus (pytest runs from the project root). A single
# QA run added 48 synthetic v2 records — which R-17's denominator fix scores
# 1.08x-6.0x higher than v1, i.e. fabricated top-of-leaderboard "improvements".
#
# The fix is a guard INSTALLED BY THE TEST SUITE (tests/conftest.py): while a
# guard is active, every corpus MUTATION (save, cleanup) that would resolve to
# the guarded directory is redirected to a sandbox directory instead. A test
# that repoints ``BENCHMARK_DIR`` at its OWN directory (every corpus fixture in
# the suite does) is untouched by the guard — the guard only intercepts writes
# that still resolve to the guarded corpus. Production never installs a guard,
# so production writes go to ``BENCHMARK_DIR`` exactly as before.
#
# Detection is by RESOLVED PATH (realpath), not by attribute identity: a test
# that chdirs (the ``test_comp_*`` suites) or that patches ``BENCHMARK_DIR`` to
# an absolute path both keep their own target, because neither resolves to the
# guarded corpus. A test that patches ``BENCHMARK_DIR`` AT the guarded corpus
# is intercepted — nothing in the suite may write the user's data on purpose.
#
# The single global is set once at session start and cleared at session end;
# worker threads (UI benchmark runs) only ever READ it, and a tuple assignment
# is atomic under the GIL, so no lock is needed here.
_write_guard: Optional[Tuple[str, str]] = None  # (guarded realpath, redirect dir)


def set_results_write_guard(guarded_corpus: str, redirect_dir: str) -> None:
    """Install the test-isolation write guard (see the block comment above).

    Args:
        guarded_corpus: the corpus directory that must NEVER be a write target
            while the guard is active (compared by ``os.path.realpath``).
        redirect_dir: where intercepted mutations go instead.
    """
    global _write_guard
    _write_guard = (os.path.realpath(guarded_corpus), os.path.realpath(redirect_dir))


def clear_results_write_guard() -> None:
    """Remove the guard (production behavior: write to ``BENCHMARK_DIR``)."""
    global _write_guard
    _write_guard = None


def _resolve_write_dir() -> str:
    """The directory corpus MUTATIONS target right now.

    ``BENCHMARK_DIR`` — except under an active guard whose guarded path equals
    the resolved ``BENCHMARK_DIR``, in which case the guard's redirect dir wins.
    """
    if _write_guard is not None:
        guarded, redirect = _write_guard
        if os.path.realpath(BENCHMARK_DIR) == guarded:
            return redirect
    return BENCHMARK_DIR

# Cache implementation
_cache = OrderedDict()
_CACHE_TTL = 300  # 5 minutes TTL
# R-17 (audit B-03, REPRODUCED — not inferred): this module-level cache is
# shared by the UI thread, the benchmark worker threads (via
# ``save_benchmark_results``) and the analytics worker threads (via
# ``_get_all_valid_scores``). Unlocked, a save-time invalidation mutating the
# dict while another thread iterated it raised
# ``RuntimeError: OrderedDict mutated during iteration`` — reproduced twice in
# a 3 s stress (work/scratch/probe_math_r17_gil_cache.log C1). Every access
# below now goes through this RLock. ``_cache`` itself stays a plain
# OrderedDict so callers/tests that inspect or replace it keep working.
#
# RESIDUAL RACE (NOT fixed here, reported honestly): a lock makes each access
# atomic, it does not order them. A slow reader that computes a value and then
# stores it can still land AFTER a newer invalidation, keeping stale aggregator
# data until the TTL expires. Closing that needs a generation counter or the
# mtime-keyed ``core.results.ResultIndex`` (which the UI already uses); the
# ``_cache`` path is now only reached by ``core.analytics_engine``.
_CACHE_LOCK = threading.RLock()


def _is_cache_valid(cache_key: str) -> bool:
    """Check if cached item is still valid (not expired)"""
    with _CACHE_LOCK:
        if cache_key not in _cache:
            return False
        timestamp, _ = _cache[cache_key]
        return time.time() - timestamp < _CACHE_TTL


def _get_from_cache(cache_key: str) -> Optional[object]:
    """Get item from cache if valid"""
    with _CACHE_LOCK:
        if _is_cache_valid(cache_key):
            logger.debug("Cache hit: %s", cache_key)
            item = _cache.pop(cache_key)
            _cache[cache_key] = item
            return item[1]
        else:
            logger.debug("Cache miss: %s", cache_key)
            _cache.pop(cache_key, None)
            return None


def _set_in_cache(cache_key: str, value: object) -> None:
    """Set item in cache"""
    with _CACHE_LOCK:
        _cache.pop(cache_key, None)
        _cache[cache_key] = (time.time(), value)
        if len(_cache) > 100:
            _cache.popitem(last=False)


def _invalidate_cache(cache_key: str) -> None:
    """Invalidate specific cache entry"""
    with _CACHE_LOCK:
        _cache.pop(cache_key, None)


def _invalidate_all_cache() -> None:
    """Invalidate all cache entries (deprecated — use _invalidate_for_cpu or _cleanup_expired_cache)."""
    warnings.warn(
        "_invalidate_all_cache is deprecated; use _invalidate_for_cpu(cpu) or _cleanup_expired_cache()",
        FutureWarning,
        stacklevel=2,
    )
    with _CACHE_LOCK:
        _cache.clear()


def _invalidate_for_cpu(cpu_model: str) -> None:
    """Invalidate all cache entries that contain the given CPU model string,
    plus the general aggregator caches that depend on all-score data.

    R-17 (audit B-03): an EMPTY model name used to substring-match every cached
    value — ``"" in anything`` is ``True`` — so the first run whose
    ``platform.processor()`` fallback returned ``""`` wiped the entire cache.
    That fallback is reachable (``get_cpu_info`` falls back to it when
    ``py-cpuinfo`` is missing, and the shipped corpus already contains files
    with ``"processor_model": ""``). An empty name now invalidates only the
    aggregator keys, which is the conservative choice for data that cannot be
    attributed to a CPU.
    """
    needle = (cpu_model or "").strip()
    with _CACHE_LOCK:
        keys_to_remove = []
        if needle:
            for k, (_ts, val) in _cache.items():
                val_str = str(val)
                if needle in val_str:
                    keys_to_remove.append(k)
        for k in keys_to_remove:
            _cache.pop(k, None)
        # Also clear aggregator caches that include results from all CPUs
        for key in ("_get_all_valid_scores", "get_best_score_per_machine",
                    "get_unique_cpu_models"):
            _cache.pop(key, None)


def _cleanup_expired_cache() -> None:
    """Remove all cache entries whose TTL has expired."""
    now = time.time()
    with _CACHE_LOCK:
        expired_keys = [k for k, (ts, _v) in _cache.items()
                        if now - ts >= _CACHE_TTL]
        for k in expired_keys:
            _cache.pop(k, None)


# ---------------------------------------------------------------------------
# FIX-D21 (MATH/MEASUREMENT) — the CPU-frequency monitor is DELETED.
#
# It was 100% DEAD CODE and its recorded value was a lie. Both halves were
# verified at runtime before deleting (work/scratch/concurrency/probe_before.log
# P6/P7, probe_d21_decision.py):
#
#   * DEAD: ``_monitor_cpu_freq`` polled ``psutil.cpu_freq(percpu=True)`` every
#     10 ms and pushed the max into ``freq_queue`` — but
#     ``execute_single_benchmark_run`` NEVER drained that queue, and ``stats``
#     only ever held ``total_ops``. A spy on ``save_benchmark_results`` recorded
#     ``stats_keys == ['total_ops']`` and ``'max_frequency' in stats == False``
#     on a real run, so the ``if 'max_frequency' in stats`` override below never
#     fired. The thread existed only to be joined and thrown away.
#   * A LIE: the recorded ``processor_frequency`` came from ``get_cpu_info()``
#     called INSIDE ``save_benchmark_results`` — traced on a real run,
#     ``workload_end`` at +6.001 s and ``get_cpu_info`` at +6.031 s, i.e. AFTER
#     the workload finished. A field named ``processor_frequency`` sitting next
#     to ``ops_per_second`` implies the frequency of the RUN; it was an idle-ish
#     post-run snapshot.
#
# WHY DRAINING INSTEAD OF DELETING WAS REJECTED (measured, not assumed —
# work/scratch/concurrency/probe_d21_decision.py):
#
#   1. To make the field mean what it says, the monitor would have to sample
#      during the MEASURED phase — today it only samples the 5 s WARMUP, a phase
#      that R-17 established produces ZERO counted ops and is discarded.
#      Draining the warmup-only queue would label a discarded phase's data as
#      run data, which is the same dishonesty with a different phase number.
#   2. Sampling the measured phase costs real score. One
#      ``psutil.cpu_freq(percpu=True)`` call measured 1.127 ms median
#      (1.822 ms max) — 11.3% of one core's wall time at a 10 ms cadence.
#      Running that poller alongside the workload moved the median score by up
#      to +2.99% / -2.67% across configurations. Requirement: this batch must
#      not alter scores. A deterministic ~3% systematic shift is not noise.
#   3. The signal is not worth the noise anyway. ``psutil.cpu_freq`` on this
#      host returned 139 DISTINCT values between 3729 and 5025 MHz across 3 s
#      of IDLE — a "max" of that is a turbo peak caught at an arbitrary instant,
#      not a property of the machine.
#
# So the monitor is gone and nothing here claims to have measured a frequency.
# ``system.processor_frequency`` remains what it always was for all three of its
# fields (``platform``, ``processor_model``, ``processor_frequency``): a
# description of the SYSTEM, read once after the run. See the call site in
# ``save_benchmark_results``.


def clean_cpu_model_name(model_name: str) -> str:
    """
    Normalize CPU model name to a canonical form for consistent grouping.

    Examples:
    - 'AMD Ryzen 9 5950X 16-Core Processor with Radeon Graphics' → 'AMD Ryzen 9 5950X'
    - 'Intel(R) Core(TM) i7-12700K with UHD Graphics' → 'Intel Core i7-12700K'
    """
    if not model_name or not model_name.strip():
        return ""

    name = model_name.strip()

    # Remove trademark/superscript symbols
    name = re.sub(r'\s*\(R\)|\(TM\)|\(r\)|\(tm\)', '', name, flags=re.IGNORECASE)

    # Remove "X-Core Processor" patterns (e.g., "16-Core Processor", "6-Core Processor")
    name = re.sub(r'\s+\d+-Core\s+Processor', '', name, flags=re.IGNORECASE)

    # Remove GPU co-branding (e.g., "with Radeon Graphics", "with UHD Graphics")
    name = re.sub(r'\s+with\s+(Radeon|UHD|Iris|Intel\s+HD|NVIDIA\s+\w+)\s*Graphics', '', name, flags=re.IGNORECASE)

    # Remove frequency suffixes (e.g., " @ 3.50GHz", "@ 3.5 GHz")
    name = re.sub(r'\s+@\s+[\d.]+\s*(GHz|MHz)', '', name, flags=re.IGNORECASE)

    # Normalize Intel naming: "Intel(R) Core(TM)" → "Intel Core"
    name = re.sub(r'Intel\s*Core', 'Intel Core', name, flags=re.IGNORECASE)
    name = re.sub(r'\s+', ' ', name)  # Collapse multiple spaces

    # Remove trailing/leading punctuation
    name = re.sub(r'[^a-zA-Z0-9\s.\-\+_]+$', '', name).strip()

    return name


def get_cpu_info() -> Tuple[str, str, str]:
    cpu_model, cpu_freq_str, platform_name = "N/A", "N/A", "N/A"
    try:
        import cpuinfo
        info = cpuinfo.get_cpu_info()
        raw_model = info.get('brand_raw', platform.processor())
        cpu_model = clean_cpu_model_name(raw_model)

        import psutil
        current_freqs = psutil.cpu_freq(percpu=True)
        if current_freqs:
            max_current = max(f.current for f in current_freqs)
            cpu_freq_str = f"{max_current / 1000:.2f}GHz"
        elif info.get('hz_advertised_friendly'):
            cpu_freq_str = info.get('hz_advertised_friendly')

        p_system = platform.system()
        if p_system == "Windows":
            build = platform.version().split('.')[-1]
            platform_name = f"Win {platform.release()} ({build})"
        elif p_system == "Linux":
            platform_name = f"Lin {platform.release().split('-')[0]}"
        elif p_system == "Darwin":
            platform_name = f"Mac {platform.release()}"
        else:
            platform_name = p_system

    except Exception as e:
        logger.warning("Could not get detailed CPU info: %s", e)
        cpu_model = platform.processor()
    return cpu_model, cpu_freq_str, platform_name


def format_large_number(num: float) -> str:
    if num >= 1_000_000:
        return f"{num / 1_000_000:.2f}M"
    if num >= 1_000:
        return f"{num / 1_000:.2f}K"
    return f"{num:,.2f}"


def _get_all_valid_scores() -> List[Dict]:
    cache_key = "_get_all_valid_scores"
    cached_result = _get_from_cache(cache_key)
    if cached_result is not None:
        return cached_result

    if not os.path.isdir(BENCHMARK_DIR):
        # FIX-CORPUS-ISOLATION: a READ path must never CREATE the corpus
        # directory. The old ``os.makedirs(BENCHMARK_DIR)`` here was a silent
        # write side effect (and the only thing standing between a missing
        # directory and a FileNotFoundError-free empty result). A missing
        # directory is simply empty; caching [] keeps the old observable
        # behavior for every caller.
        _set_in_cache(cache_key, [])
        return []

    # FIX-D06: this reader used to walk the corpus itself and catch ONLY
    # ``(json.JSONDecodeError, KeyError)``. A corpus file holding one stray
    # 0xFF byte raised UnicodeDecodeError (a ValueError, NOT a JSONDecodeError)
    # and a file at mode 000 raised PermissionError (neither) — both escaped to
    # the UI thread through analytics_engine._load_scores, killing Insights and
    # Compare while Scores (which uses core.results.ResultIndex) stayed fine.
    # It now routes through core.results.scan_results, THE single corpus
    # reader, so every reader in the package shares one error contract.
    scores, _unreadable = scan_results(BENCHMARK_DIR)
    _set_in_cache(cache_key, scores)
    return scores


#: Monotonic per-process counter used to make result filenames unique inside
#: the same second (FIX-D20). Guarded by a lock because saves happen on the UI
#: worker thread and, for a batch, back to back with cooldown 0.
_result_filename_lock = threading.Lock()
_result_filename_seq = 0


def _next_result_filename(target_dir: str, moment: datetime.datetime) -> str:
    """A unique, chronologically sortable corpus filename (FIX-D20).

    Shape::

        results_<YYYYmmdd>_<HHMMSS>_<pid>_<seq>.json

    * the timestamp prefix is unchanged and fixed-width, so ``sorted()`` over
      the directory is still chronological and the 4056 existing
      ``results_<YYYYmmdd>_<HHMMSS>.json`` files interleave correctly with new
      ones (nothing in the repo parses these filenames — every reader filters
      on ``name.endswith(".json")``);
    * ``pid`` separates concurrent processes, ``seq`` separates saves inside one
      process, so two saves in the same second can no longer collide;
    * a defensive ``os.path.exists`` check adds a uuid tail rather than ever
      overwriting an existing record, whatever the cause (pid recycling, a
      hand-placed file, a restored backup).

    Args:
        target_dir: corpus directory the record will be written to.
        moment: the SAME ``datetime`` the record's ``timestamp`` field is
            formatted from, so the file's sort order and the record's own
            timestamp can never straddle a second boundary apart.
    """
    global _result_filename_seq
    with _result_filename_lock:
        _result_filename_seq += 1
        seq = _result_filename_seq
    stamp = moment.strftime("%Y%m%d_%H%M%S")
    base = f"results_{stamp}_{os.getpid()}_{seq:06d}"
    candidate = os.path.join(target_dir, f"{base}.json")
    if os.path.exists(candidate):
        candidate = os.path.join(
            target_dir, f"{base}_{uuid.uuid4().hex}.json")
    return candidate


def warm_score_cache() -> int:
    """Populate the aggregator cache off the UI thread (FIX-D09).

    Returns the number of records warmed.

    WHY THIS EXISTS. The corpus is covered by TWO independent caches — this
    module's ``_cache["_get_all_valid_scores"]`` and
    ``core.results.ResultIndex`` — and the screen workers only ever warmed the
    second (``load_results()`` -> ``ResultIndex.refresh()``). The analytics
    engine reads the FIRST, through
    ``AnalyticsEngine._load_scores`` -> ``_get_all_valid_scores``. Those engine
    calls happen inside ``call_from_thread`` callbacks, i.e. ON THE UI THREAD, so
    the first Insights open and the first Compare click each paid for a full
    corpus walk there. Measured pre-fix
    (work/scratch/concurrency/probe_d09_d21.log): a cold first Insights open
    ran ONE 68-70 ms ``scan_results`` on ``MainThread``, and a first Compare
    click ran TWO of them on ``MainThread`` (121.9 ms of blocked UI).

    Calling this from a screen's worker — before it delivers to the UI thread —
    moves that walk off the UI thread and leaves the engine's later read a cache
    hit. It changes NO data and NO math: it is the same reader, the same
    validity gates, the same records.

    Best-effort by design. A failure here must never break a screen, because
    the UI-thread read still works — it just pays for the walk again.
    """
    try:
        scores = _get_all_valid_scores()
    except Exception:  # noqa: BLE001 — a warm-up is never load-bearing
        logger.debug("Score-cache warm-up failed", exc_info=True)
        return 0
    return len(scores)


def save_benchmark_results(
    stats: Dict,
    duration: float,
    num_threads: int = 1,
    *,
    warmup_seconds: Optional[float] = None,
    wall_time_seconds: Optional[float] = None,
) -> Dict:
    """Write one result record and return it.

    Args:
        stats: ``{'total_ops': <counted ops in the measured phase>}``.
        duration: length of the MEASURED phase in seconds — the denominator of
            ``ops_per_second``. This is NOT the whole run wall time; pass
            ``wall_time_seconds`` for that (R-17 / MATH-01).
        num_threads: worker threads used.
        warmup_seconds: discarded warmup phase length, recorded for provenance.
        wall_time_seconds: total run wall time including warmup. This is what
            schema v1 stored in ``duration_seconds``.

    Optional provenance keys are OMITTED (not written as ``null``) when not
    supplied, so a caller that passes only the historical three arguments
    produces a record ``core.results.parse_result`` still accepts.

    RAISES :class:`core.exceptions.BenchmarkSaveError` when the record could
    not be persisted (D-02). It used to log the error and return the computed
    record ANYWAY, so the run screen rendered "✔ RUN COMPLETE / Score: N
    ops/sec / Results file: ..." for a file that did not exist. Callers that
    must not see an exception can catch it; the UI worker catches it and posts
    ``BenchmarkCompletion(failed=True)``.
    """
    ops = stats.get('total_ops', 0)
    measured = duration if isinstance(duration, (int, float)) and not isinstance(duration, bool) else 0.0
    # FIX-CORPUS-ISOLATION: mutations resolve through the guard, so under the
    # test suite this never targets the user's corpus unless a test explicitly
    # opted out of the guard (production: _write_guard is None -> BENCHMARK_DIR).
    target_dir = _resolve_write_dir()
    logger.info("Saving benchmark results: %s ops/s, %.4f s measured, %d threads",
                format_large_number(ops / measured) if measured > 0 else "0",
                measured, num_threads)
    os.makedirs(target_dir, exist_ok=True)
    # ONE `now()` for both the record's timestamp and the filename stamp: the
    # old code called it twice and the two could straddle a second boundary, so
    # a file could sort BEFORE the record inside it.
    moment = datetime.datetime.now()
    timestamp = moment.strftime("%Y-%m-%d %H:%M:%S")
    # FIX-D20 (DATA-INTEGRITY): the name used to be results_%Y%m%d_%H%M%S.json —
    # ONE-SECOND resolution with no uniqueness component. Two saves inside the
    # same second (a batch with cooldown 0, or two processes) produced the SAME
    # path and the second silently REPLACED the first: measured with a frozen
    # clock, three saves left ONE file holding only the last payload
    # (work/scratch/dataintegrity/probe_d20_frozen.py). The suffix keeps the
    # timestamp prefix fixed-width so names still sort chronologically, and
    # still ends in ".json" so every reader's endswith(".json") filter — and the
    # 4056 existing corpus files — keep working unchanged.
    json_filename = _next_result_filename(target_dir, moment)
    cpu_model, cpu_freq, platform_name = get_cpu_info()

    # ---------------------------------------------------------------------
    # THE SCORE FORMULA (R-17 / MATH-01, audit B-01)
    #
    #   ops_per_second = total_operations / measured_phase_seconds
    #
    # ``measured_phase_seconds`` is the wall time during which the COUNTED ops
    # were produced — the workload's post-warmup window ONLY, reported by the
    # workers through :class:`_MeasuredPhase`. The warmup phase produces no
    # counted ops, so schema v1 divided by ``warmup + measured`` instead and
    # understated every score by
    #
    #     measured / (warmup + measured)     1 s run: 0.167   15 s: 0.750
    #                                        60 s run: 0.923
    #
    # That factor depends on the requested duration, so v1 also leaked the
    # user's duration choice into the ranking (a 60 s run out-scored a 15 s run
    # on identical hardware purely from the artifact).
    #
    # Guard: a missing/non-positive/NaN denominator yields 0.0 rather than
    # raising ZeroDivisionError or writing inf/nan into the corpus.
    # ---------------------------------------------------------------------
    if not (isinstance(measured, (int, float)) and measured > 0) or measured != measured:
        logger.warning(
            "Non-positive or non-finite measured duration (%r); scoring 0 ops/s "
            "instead of dividing by it.", measured)
        ops_per_sec = 0.0
    else:
        ops_per_sec = ops / measured

    # FIX-D21: the ``if 'max_frequency' in stats`` override that used to sit
    # here is DELETED. It was unreachable — no caller ever put ``max_frequency``
    # in ``stats`` (the queue that was supposed to fill it was never drained,
    # see the tombstone above ``clean_cpu_model_name``) — and keeping it implied
    # a measured-frequency path that did not exist. ``cpu_freq`` below is the
    # ONLY source: a post-run system reading.
    #
    # HONESTY NOTE (FIX-D21): ``get_cpu_info()`` is called ABOVE, inside this
    # save, i.e. AFTER the workload has finished. ``processor_frequency`` is
    # therefore a description of the SYSTEM at save time, NOT a measurement of
    # the run. It is recorded beside ``ops_per_second`` and must not be read as
    # "the frequency the benchmark ran at" — on a turbo-boosting CPU the value
    # swings by hundreds of MHz between consecutive idle samples.
    result_data = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "timestamp": timestamp,
        # Clamped: a non-positive measured phase scores 0.0 above, and storing a
        # negative "duration" would only mislead consumers.
        "duration_seconds": round(max(0.0, measured), 4),
        "total_operations": ops,
        "ops_per_second": round(ops_per_sec, 2),
        "num_threads": num_threads,
        "system": {
            "platform": platform_name,
            "processor_model": cpu_model,
            "processor_frequency": cpu_freq
        },
        "file_path": json_filename
    }
    # Provenance for the corrected denominator: what v1 packed into the single
    # `duration_seconds` field is now split into measured + warmup.
    if wall_time_seconds is not None:
        result_data["wall_time_seconds"] = round(float(wall_time_seconds), 4)
    if warmup_seconds is not None:
        result_data["warmup_seconds"] = round(float(warmup_seconds), 4)
    # FIX-D19 + FIX-D02 (DATA-INTEGRITY).
    #
    # D-19: the write used to be ``open(path, "w")`` + ``json.dump`` — truncate
    # first, write second. A crash / full disk / SIGKILL mid-dump left a
    # TRUNCATED record in the corpus permanently (reproduced: a 10-byte
    # fragment; work/scratch/dataintegrity/probe_dataintegrity_before.py P3).
    # ``atomic_open`` writes to a temp file in the SAME directory and renames,
    # so the corpus only ever gains COMPLETE records.
    #
    # D-02: the ``except`` used to log and fall through, returning the computed
    # record as if the save had worked — the run screen then printed
    # "✔ RUN COMPLETE / Score: N ops/sec / Results file: <path that does not
    # exist>". The error is now raised as BenchmarkSaveError so the worker
    # propagates ``failed=True`` and the user sees ✘ RUN FAILED, not a score.
    try:
        with atomic_open(json_filename, 'w', encoding='utf-8') as f:
            json.dump(result_data, f, indent=4)
    except Exception as exc:
        logger.error("Failed to save benchmark JSON results to '%s': %s",
                     json_filename, exc)
        raise BenchmarkSaveError(
            f"the benchmark finished but its result could NOT be saved to "
            f"{json_filename} ({type(exc).__name__}: {exc}). "
            f"NO results were recorded for this run."
        ) from exc
    logger.info("Benchmark JSON results saved to '%s'", json_filename)
    # Cache invalidation only on success: a failed save wrote nothing, so the
    # cached aggregates are still correct.
    _invalidate_for_cpu(cpu_model)
    _cleanup_expired_cache()
    return result_data


class _MeasuredPhase:
    """Thread-safe record of each workload thread's MEASURED-phase window.

    R-17 (MATH-01): the ops/sec denominator must be the window over which the
    COUNTED ops were actually produced. ``_cpu_workload`` burns
    ``WARMUP_DURATION`` seconds before it starts counting, so a denominator
    taken from the RUN start dilutes every score by
    ``measured / (warmup + measured)``.

    Each worker records its own ``(start, end)`` ``time.monotonic()`` timestamps
    around the counted phase. Two aggregates are derived:

    * :attr:`max_window` — the longest single worker window. **This is the
      denominator.** Every worker is wall-clock bounded to ``duration``, so all
      windows are ≈ ``duration`` and the longest one is the phase length.
    * :attr:`span` — the union (``max(end) - min(start)``). Diagnostic only: it
      includes the thread-startup stagger, which is a GIL/scheduler artifact and
      NOT a property of the workload. Measured swing for an identical
      0.6 s / 4-thread config: union 0.767 s in one run, 1.233 s in another
      (work/scratch/probe_math_r17_gil_cache.log + pytest run), while the
      longest individual window stayed ~0.65 s. Dividing by the union would
      therefore have made the score vary 60% run-to-run for no hardware reason.

    ``time.monotonic()`` (not ``time.time()``) because the run spans seconds and
    an NTP step adjustment mid-run would otherwise corrupt the denominator
    (audit item 11).
    """

    __slots__ = ("_lock", "_spans")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._spans: List[Tuple[float, float]] = []

    def record(self, start: float, end: float) -> None:
        """Append one worker's measured-phase window."""
        with self._lock:
            self._spans.append((start, end))

    @property
    def worker_count(self) -> int:
        """How many workers have reported a window."""
        with self._lock:
            return len(self._spans)

    @property
    def max_window(self) -> float:
        """Longest single measured window in seconds; ``0.0`` if none reported.

        The score denominator: ``total_ops / max_window``.
        """
        with self._lock:
            if not self._spans:
                return 0.0
            return max(end - start for start, end in self._spans)

    @property
    def span(self) -> float:
        """Union of the recorded windows in seconds; ``0.0`` if none reported.

        Diagnostic only — see the class docstring (startup stagger dominates it).
        """
        with self._lock:
            if not self._spans:
                return 0.0
            return (max(end for _start, end in self._spans)
                    - min(start for start, _end in self._spans))


def _cpu_workload(duration: float, warmup_time: float, queue: queue.Queue[int], is_infinite: bool = False,
                  stop_event: Optional[threading.Event] = None,
                  measured_phase: Optional[_MeasuredPhase] = None) -> int:
    """
    CPU-intensive workload using heavy floating point math.
    Runs for a warmup period (results discarded) then for the specified duration.

    R-10 (plan §6.5, audit B-05): ``stop_event`` is the COOPERATIVE stop channel.
    ``exclusive=True`` worker cancellation cannot kill a running Python thread
    (audit V13 — runtime-verified), so the UI sets this event and the workload
    checks it between op batches. The math is unchanged: ops are counted exactly
    as before; the event only ends the loop early.

    R-17 (MATH-01): ``measured_phase`` collects this thread's counted-phase
    window so the caller can divide by the time the ops were ACTUALLY produced
    instead of by warmup + duration. Ops counting is unchanged.
    """
    warmup_end = time.monotonic() + warmup_time
    while time.monotonic() < warmup_end:
        if stop_event is not None and stop_event.is_set():
            return 0
        for _ in range(100):
            _ = math.sin(123.456) * math.sqrt(789.012)

    # ---- MEASURED phase begins here. Everything counted below happens after
    # ---- this timestamp; the warmup loop above never touched `local_ops`.
    start_time = time.monotonic()
    local_ops = 0
    reported_ops = 0
    batch_size = 2000
    last_report_time = start_time

    try:
        while True:
            current_time = time.monotonic()
            if stop_event is not None and stop_event.is_set():
                break
            if not is_infinite and (current_time - start_time >= duration):
                break

            for i in range(batch_size):
                val = 1.000001 + (i % 100) * 0.001
                # Float math stress
                _ = (math.sin(val) * math.cos(val)
                     + math.sqrt(val)
                     + math.pow(val, 1.5)
                     + math.exp(val % 5)
                     + math.log(val + 10))

                # Integer arithmetic stress
                a, b, c = i * 997 + 31, i * 887 + 13, i * 757 + 7
                _ = (a * b) % c + (a // c) * 23

                # Bit manipulation stress
                mask = 0x5A5A5A5A
                _ = ((mask << (i % 8)) ^ (mask >> (i % 8))) & 0xFFFFFFFF

            local_ops += batch_size

            if current_time - last_report_time > 0.05:
                delta = local_ops - reported_ops
                if delta > 0:
                    try:
                        queue.put(delta)
                        reported_ops = local_ops
                        last_report_time = current_time
                    except Exception:
                        break

        delta = local_ops - reported_ops
        if delta > 0:
            try:
                queue.put(delta)
            except Exception:
                pass

    except KeyboardInterrupt:
        pass
    finally:
        # R-17: record the window even on an interrupt — the ops counted above
        # were produced inside it. (The pre-measured early `return 0` above
        # never reaches this block, so a stopped-during-warmup thread reports
        # no window.)
        if measured_phase is not None:
            measured_phase.record(start_time, time.monotonic())

    return local_ops


def execute_single_benchmark_run(
    duration: float = 15.0,
    is_infinite: bool = False,
    num_threads: int = 1,
    progress_callback: Optional[Callable[[int, float, float], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> Dict:
    """
    Executes the benchmark using threads.

    HONESTY NOTE (R-17, audit B-02 — the docstring here was FALSE and is
    corrected, the design is NOT): the workload is pure CPython ``math`` /
    integer / bit arithmetic and those calls do **not** release the GIL.
    Measured on this interpreter (CPython 3.14.10, GIL build —
    ``work/scratch/probe_math_r17_gil_cache.log``):

    * a pure ``sin/cos/sqrt/exp/log`` loop does 400k ops in 0.100 s with 1
      thread, 0.111 s with 2 and 0.109 s with 4 — aggregate throughput *falls*
      ~10% as threads are added;
    * the real workload scales 1 thread -> ~1.67M ops/s and 4 threads ->
      ~1.98-3.17M ops/s across 3 repetitions, i.e. ~1.2-1.9x, wildly variable.

    So ``num_threads`` measures interpreter-level GIL contention plus scheduler
    noise, NOT how many cores the CPU has. Scores taken with different thread
    counts are not comparable as hardware performance, and
    ``AnalyticsEngine.get_thread_efficiency`` reports that artifact. True
    parallelism would require ``multiprocessing`` (imported at the top of this
    module and still unused) — that is a redesign which would invalidate every
    score on disk, so the threading model is deliberately left alone here.

    MEASUREMENT SEMANTICS (R-17, MATH-01 / audit B-01) — the saved score is::

        ops_per_second = total_operations / measured_phase_seconds

    where ``measured_phase_seconds`` is the LONGEST worker post-warmup window
    (see :class:`_MeasuredPhase`; the union span is rejected because it absorbs
    thread-startup stagger, which swung 0.77 s -> 1.23 s for an identical
    0.6 s / 4-thread config). The warmup phase produces no counted ops, so v1
    divided by ``warmup + measured`` and understated every score by
    ``measured / (warmup + measured)``. ``duration_seconds`` in the saved record
    is now that measured phase; ``wall_time_seconds`` / ``warmup_seconds`` carry
    the totals v1 folded into ``duration_seconds``.

    ``progress_callback(total_ops, current_time, measure_start)`` receives the
    MEASUREMENT-phase start (monotonic), not the run start, so the live ops/sec
    and the progress bar are on the counted phase — the old basis showed no
    progress during warmup and then diluted the live rate the same way the
    saved score was (and the bar hit 100% ~5 s before the run ended).

    R-10 (plan §4.2/§6.5): ``stop_event`` is the cooperative stop channel. When
    it is set, the workload threads end early and NO result file is saved — an
    interrupted run must not pollute the corpus (this mirrors the old
    ``WorkerCancelled`` path, which also skipped the save). The return value
    carries ``{"interrupted": True, ...}`` instead of a result record.
    """
    stats = {'total_ops': 0}
    # R-17: monotonic for every MEASUREMENT (NTP steps cannot corrupt it);
    # datetime is still used for the human-readable timestamp field.
    run_start = time.monotonic()
    measured_phase = _MeasuredPhase()

    logger.info("Starting benchmark: %ss measured (+%ss warmup), %d threads, infinite=%s",
                duration, WARMUP_DURATION, num_threads, is_infinite)

    # FIX-D21: the CPU-frequency monitor thread that used to start here is
    # DELETED (dead code — see the tombstone above). Nothing polls
    # ``psutil.cpu_freq`` during a run any more, so no thread is spawned, joined
    # or leaked for it. This also removes the untimed ``monitor_thread.join()``
    # hang risk (S-09) and the ``import psutil`` outside a try (S-08).

    work_queue = queue.Queue()

    # Start worker threads
    threads = []
    for _ in range(num_threads):
        t = threading.Thread(
            target=_cpu_workload,
            args=(duration, WARMUP_DURATION, work_queue, is_infinite, stop_event,
                  measured_phase),
            daemon=True
        )
        threads.append(t)
        t.start()

    # FIX-D23 (CONCURRENCY): the warmup wait is now INTERRUPTIBLE. It used to
    # be an unconditional ``time.sleep(WARMUP_DURATION)`` that never looked at
    # ``stop_event``, so a stop requested during warmup was invisible to the
    # caller for the whole 5 s: the workload threads exited early (they check the
    # event between op batches) but the CALLER stayed blocked and could not reach
    # the skip-save branch. Measured pre-fix (work/scratch/concurrency/
    # probe_before.log P5): stop requested at +0.4 s,
    # ``execute_single_benchmark_run`` returned at +5.011 s — a 4.612 s overshoot
    # on a 5.0 s warmup, during which the UI sat on "Stopping…".
    #
    # ``Event.wait(timeout)`` returns as soon as the event is set, so the
    # overshoot collapses to one poll slice. The full warmup still elapses when
    # nobody stops: the loop re-waits the remaining time each pass.
    warmup_end = time.monotonic() + WARMUP_DURATION
    if stop_event is None:
        # No cooperative channel at all — keep the original blocking sleep.
        time.sleep(WARMUP_DURATION)
    else:
        while not stop_event.is_set():
            remaining = warmup_end - time.monotonic()
            if remaining <= 0:
                break
            # Slice the wait so a long warmup still honours a mid-slice stop,
            # while keeping the syscall count low on a 5 s phase.
            stop_event.wait(min(remaining, _WARMUP_POLL_SLICE))

    # R-17: the counted phase starts here. Fallback basis for the denominator
    # when no worker reported a window (mocked workload, thread-start failure).
    measure_start = time.monotonic()

    total_ops = 0

    while any(t.is_alive() for t in threads):
        while not work_queue.empty():
            try:
                total_ops += work_queue.get_nowait()
            except Exception:
                break

        current_time = time.monotonic()
        if progress_callback and (current_time - run_start > 0.1):
            if total_ops > 0:
                progress_callback(total_ops, current_time, measure_start)

        time.sleep(0.05)

    # Final drain
    while not work_queue.empty():
        try:
            total_ops += work_queue.get_nowait()
        except Exception:
            break

    # Join all threads
    for t in threads:
        t.join(timeout=30)
    measure_end = time.monotonic()

    # R-10: a cooperatively-stopped run is NOT saved (mirrors the old
    # WorkerCancelled path, which also skipped the save).
    if stop_event is not None and stop_event.is_set():
        logger.info("Benchmark stopped by cooperative stop event; no result saved.")
        return {
            "interrupted": True,
            "message": "Benchmark stopped by user.",
            "total_operations": 0,
            "ops_per_second": 0.0,
        }

    stats['total_ops'] = total_ops

    # --- denominator resolution (R-17 / MATH-01) -------------------------
    # 1. the LONGEST worker-measured window — authoritative. Every worker is
    #    wall-clock bounded to `duration`, so this is the measured phase length;
    #    the union span is deliberately NOT used (it absorbs thread-startup
    #    stagger, a GIL artifact — see _MeasuredPhase).
    # 2. the main thread's post-warmup window — fallback when no worker
    #    reported (mocked/stubbed workload, or a thread that died before
    #    recording);
    # 3. the requested duration — last resort;
    # 4. 0.0 -> save_benchmark_results scores 0 ops/s instead of dividing.
    measured_duration = measured_phase.max_window
    if not (measured_duration > 0):
        measured_duration = measure_end - measure_start
    if not (measured_duration > 0):
        measured_duration = float(duration) if isinstance(duration, (int, float)) else 0.0
    wall_time = measure_end - run_start

    logger.info("Benchmark finished. Total operations: %d in %.3fs measured "
                "(%.3fs wall incl. %.1fs warmup) with %d threads.",
                stats['total_ops'], measured_duration, wall_time,
                WARMUP_DURATION, num_threads)
    logger.debug("Measured windows: %d worker(s) reported; union span %.3fs "
                 "(diagnostic only), denominator %.3fs.",
                 measured_phase.worker_count, measured_phase.span,
                 measured_duration)
    return save_benchmark_results(
        stats,
        measured_duration,
        num_threads,
        warmup_seconds=WARMUP_DURATION,
        wall_time_seconds=wall_time,
    )


def get_best_score_per_machine() -> List[Dict]:
    cache_key = "get_best_score_per_machine"
    cached_result = _get_from_cache(cache_key)
    if cached_result is not None:
        return cached_result

    all_scores = _get_all_valid_scores()
    if not all_scores:
        return []

    machine_scores = {}
    for score in all_scores:
        system_info = score.get('system', {})
        proc_model = str(system_info.get('processor_model', '')).strip()
        platform_name = str(system_info.get('platform', '')).strip()

        machine_id = (proc_model, platform_name)
        if machine_id not in machine_scores:
            machine_scores[machine_id] = []
        machine_scores[machine_id].append(score)

    top_scores = []
    for machine_id, scores_list in machine_scores.items():
        best_score = sorted(scores_list,
                            key=lambda x: x.get('ops_per_second', 0),
                            reverse=True)[0]
        top_scores.append(best_score)

    top_scores.sort(key=lambda x: x.get('ops_per_second', 0), reverse=True)
    _set_in_cache(cache_key, top_scores)
    return top_scores


def get_scores_for_cpu(cpu_model_name: str) -> List[Dict]:
    cache_key = f"get_scores_for_cpu_{cpu_model_name}"
    cached_result = _get_from_cache(cache_key)
    if cached_result is not None:
        return cached_result

    all_scores = _get_all_valid_scores()
    filtered_scores = [s for s in all_scores
                       if s['system']['processor_model'] == cpu_model_name]
    _set_in_cache(cache_key, filtered_scores)
    return filtered_scores


def get_unique_cpu_models() -> List[str]:
    cache_key = "get_unique_cpu_models"
    cached_result = _get_from_cache(cache_key)
    if cached_result is not None:
        return cached_result

    all_scores = _get_all_valid_scores()
    unique_models = sorted(list(set(
        s['system']['processor_model']
        for s in all_scores
        if 'system' in s and 'processor_model' in s['system']
    )))
    _set_in_cache(cache_key, unique_models)
    return unique_models


@dataclass
class CleanupReport:
    """What "Clear Invalid Scores" counted, deleted, and deliberately spared.

    FIX-D24(b): the modal shows ``counted``; this report says what actually
    happened, so the number the user saw and the number acted on are the same
    number, and anything unexpected is reported instead of hidden.

    Attributes:
        counted: files the corpus scan classified as invalid/corrupt AND
            eligible for deletion (``results_*.json``). This is the number the
            confirmation modal displays.
        deleted: basenames actually removed.
        failed: ``(basename, reason)`` for eligible files that could NOT be
            removed (permissions, a file that vanished mid-scan). Never silent.
        spared: basenames classified invalid/corrupt but NOT deleted because
            they are not ``results_*.json`` — the user's own files, left alone
            (FIX-D24(a)).
    """

    counted: Optional[int] = None
    deleted: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    spared: list = field(default_factory=list)

    def __post_init__(self) -> None:
        # ``counted`` is derived ONLY when the caller omits it, so a report
        # built by hand can never disagree with its own contents. The sentinel
        # is ``None``, NOT ``0``: ``0`` is a legitimate value (a corpus whose
        # only problem file is a spared non-result has counted == 0), and
        # treating it as "unset" would report the spared files as counted —
        # caught by test_counted_is_zero_when_only_unrelated_files_are_bad.
        if self.counted is None:
            self.counted = (
                len(self.deleted) + len(self.failed) + len(self.spared)
            )

    @property
    def acted_on(self) -> int:
        """Files the action touched: deleted + failed + spared."""
        return len(self.deleted) + len(self.failed) + len(self.spared)


def cleanup_invalid_scores_report() -> CleanupReport:
    """Delete invalid/corrupt RESULT files; report what happened (FIX-D24).

    Three defects closed here, all reproduced first in
    ``work/scratch/errorhandling/probe_before.log``:

    * **(a) over-deletion** — the old body deleted EVERY ``*.json`` in the
      corpus directory (probe P4 destroyed ``my_important_notes.json``). It now
      acts only on ``results_*.json``, the prefix this package writes; anything
      else is reported in ``spared`` and left on disk.
    * **(b) counted != deleted** — the old body used a PRESENCE-only check
      (``'ops_per_second' not in data``), while the modal counted through
      ``ResultIndex``, which uses the stricter ``parse_result`` contract. A
      record with ``ops_per_second: "not a number"`` was counted but never
      deleted (probe P5: "Found 1", deleted 0). Both sides now read the SAME
      :meth:`core.results.ResultIndex.deletable_problems` list.
    * **(c) crash-after-count** — the old body caught only
      ``(json.JSONDecodeError, KeyError)``, so a non-UTF-8 or mode-000 file
      raised ``UnicodeDecodeError``/``PermissionError`` AFTER the modal had
      already promised to delete it. Reads now go through
      :func:`core.results.read_result_file`, which never raises.

    FIX-CORPUS-ISOLATION is preserved: the target directory still resolves
    through the write guard, so an unpatched test call can never delete the
    user's real corpus.
    """
    # FIX-CORPUS-ISOLATION: cleanup DELETES files — it is a mutation and
    # resolves through the write guard like save_benchmark_results, so an
    # unpatched test-suite call can never delete the user's corpus files.
    target_dir = _resolve_write_dir()
    if not os.path.isdir(target_dir):
        return CleanupReport()

    # ONE classification, shared with the modal's count (FIX-D24(b)). The index
    # is keyed by absolute directory, so this is the same snapshot the UI read.
    index = get_index(target_dir)
    index.refresh()
    problems = index.problems()

    eligible = [p for p in problems if p.deletable]
    spared = [p.name for p in problems if not p.deletable]

    deleted: List[str] = []
    failed: List[Tuple[str, str]] = []
    for problem in eligible:
        try:
            os.remove(problem.path)
            deleted.append(problem.name)
            logger.info("Deleted invalid score file: %s (%s)",
                        problem.name, problem.reason)
        except OSError as exc:
            # Never raise after the count was shown: report it instead.
            failed.append((problem.name, f"{type(exc).__name__}: {exc}"))
            logger.error("Error deleting %s: %s", problem.name, exc)

    # Invalidate caches that depend on all-score data
    with _CACHE_LOCK:
        for key in ("_get_all_valid_scores", "get_best_score_per_machine",
                    "get_unique_cpu_models"):
            _cache.pop(key, None)
    _cleanup_expired_cache()
    # The index is now stale (files are gone) — refresh so the next count the
    # UI shows is the post-deletion truth, not a snapshot of deleted files.
    index.refresh()

    return CleanupReport(
        counted=len(eligible),
        deleted=deleted,
        failed=failed,
        spared=spared,
    )


def cleanup_invalid_scores() -> List[str]:
    """Back-compatible wrapper: the basenames :func:`cleanup_invalid_scores_report`
    actually deleted.

    Existing callers/tests only ever consumed the deleted list; the full
    reconciliation (counted vs deleted vs spared vs failed) is available on the
    report function for the UI, which must not claim a number the action did
    not achieve.
    """
    return cleanup_invalid_scores_report().deleted


def parse_date(date_str: str) -> Optional[datetime.datetime]:
    """Parse date string in various formats."""
    if not date_str:
        return None
    try:
        if ' ' in date_str:
            return datetime.datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S")
        else:
            return datetime.datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        try:
            return datetime.datetime.strptime(date_str, "%Y/%m/%d")
        except ValueError:
            return None


def is_date_in_range(
    date_val: datetime.datetime,
    start_date: Optional[datetime.datetime],
    end_date: Optional[datetime.datetime]
) -> bool:
    """Check if a date is within a range."""
    if not date_val:
        return False
    if start_date and date_val < start_date:
        return False
    if end_date and date_val > end_date:
        return False
    return True


def get_unique_platforms(scores: List[Dict]) -> List[str]:
    """Get list of unique platforms from scores."""
    return sorted(list(set(
        s.get('system', {}).get('platform', 'Unknown') for s in scores
    )))


def apply_all_filters(
    scores: List[Dict],
    search_term: str,
    start_date: Optional[datetime.datetime],
    end_date: Optional[datetime.datetime],
    platform_filter: str
) -> List[Dict]:
    """Apply all filters to the scores list."""
    filtered_scores = []
    search_lower = search_term.lower() if search_term else ""

    for score in scores:
        if (platform_filter
                and score.get('system', {}).get('platform') != platform_filter):
            continue

        if start_date or end_date:
            timestamp_str = score.get('timestamp')
            if timestamp_str:
                try:
                    score_date = datetime.datetime.strptime(
                        timestamp_str, "%Y-%m-%d %H:%M:%S")
                    if not is_date_in_range(score_date, start_date, end_date):
                        continue
                except ValueError:
                    pass
                if start_date or end_date:
                    pass

        if search_lower:
            cpu_model = score.get('system', {}).get('processor_model', '').lower()
            platform = score.get('system', {}).get('platform', '').lower()
            timestamp = score.get('timestamp', '').lower()
            ops_per_second = str(score.get('ops_per_second', '')).lower()

            if (search_lower not in cpu_model
                    and search_lower not in platform
                    and search_lower not in timestamp
                    and search_lower not in ops_per_second):
                continue

        filtered_scores.append(score)
    return filtered_scores


def aggregate_scores_by_cpu(
    data: List[Dict]
) -> Tuple[List[str], List[float]]:
    """
    Aggregates scores by CPU model, calculating the average score for each.
    """
    if not data:
        return [], []

    cpu_scores = {}
    for item in data:
        system_info = item.get('system', {})
        if not isinstance(system_info, dict):
            system_info = {}
        cpu = system_info.get('processor_model', 'Unknown')
        score = item.get('ops_per_second', 0)

        if cpu not in cpu_scores:
            cpu_scores[cpu] = []
        cpu_scores[cpu].append(score)

    sorted_cpus = sorted(cpu_scores.keys())
    averages = []
    for cpu in sorted_cpus:
        scores = cpu_scores[cpu]
        avg = sum(scores) / len(scores) if scores else 0
        averages.append(round(avg, 2))

    return sorted_cpus, averages


def _score_distribution_bounds(
    scores_sorted: List[float]
) -> tuple[float, float] | None:
    """Percentile-clamped ``(low, high)`` bin bounds, or ``None`` if unneeded.

    The 1st/99th-percentile clamp exists for a real reason — one 68-billion
    outlier would otherwise stretch the axis until every genuine score lands in
    the first bin. What was NOT real was the SILENCE: the histogram dropped
    those records while the Insights table above it printed the full count.
    ``get_score_distribution_exclusions`` now reports exactly what fell outside
    these bounds, from the SAME computation, so the two can never disagree.
    """
    n = len(scores_sorted)
    if n < 3:
        return None
    low_idx = max(0, int(n * 0.01))
    high_idx = min(n - 1, int(n * 0.99))
    return scores_sorted[low_idx], scores_sorted[high_idx]


def get_score_distribution_exclusions(data: List[Dict]) -> Dict[str, int]:
    """How many records ``get_score_distribution`` does NOT put in a bin.

    FIX-D22 — disclosure, not hiding. The histogram clamps its axis to the
    1st/99th percentile and silently skipped everything outside it (measured on
    the user's corpus: 80 of 4056 records, 1.97%, vanished without a word —
    ``work/scratch/mathhonesty/probe_before.log`` D-22), while the table above
    it stated "Results On Scale: 4056". A reader comparing the two numbers had
    no way to know the difference was deliberate.

    Returns a breakdown that always sums to ``len(data)``::

        {'total': N, 'binned': N, 'below_range': N, 'above_range': N,
         'non_numeric': N}

    ``non_numeric`` counts records whose ``ops_per_second`` is missing or not a
    number — the histogram drops those too, and they were dropped silently as
    well (0 on today's corpus, but the disclosure must not depend on that).
    """
    total = len(data)
    numeric: List[float] = []
    for d in data:
        val = d.get('ops_per_second', 0)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            numeric.append(float(val))

    result = {
        'total': total,
        'non_numeric': total - len(numeric),
        'below_range': 0,
        'above_range': 0,
        'binned': 0,
    }
    if not numeric:
        return result

    scores_sorted = sorted(numeric)
    bounds = _score_distribution_bounds(scores_sorted)
    if bounds is None:
        # n < 3: the histogram bins everything into one bin, nothing excluded.
        result['binned'] = len(numeric)
        return result

    min_score, max_score = bounds
    if min_score >= max_score:
        # Degenerate axis (e.g. every score identical): one bin holds all n.
        result['binned'] = len(numeric)
        return result

    below = sum(1 for v in numeric if v < min_score)
    above = sum(1 for v in numeric if v > max_score)
    result['below_range'] = below
    result['above_range'] = above
    result['binned'] = len(numeric) - below - above
    return result


def get_score_distribution(
    data: List[Dict],
    num_bins: int = 20,
    bin_size: Optional[float] = None
) -> Tuple[List[str], List[int]]:
    """
    Calculates score distribution for histogram.
    Uses fixed bin count (num_bins) or explicit bin_size if provided.
    Filters out extreme outliers to prevent runaway bin creation.

    FIX-D22: the filter is still there — a 68-billion outlier must not stretch
    the axis — but it is no longer SILENT. Pair this with
    :func:`get_score_distribution_exclusions` and show the excluded count
    next to the total (``ui/screens/analytics.py`` does), so a reader never
    mistakes "the bins sum to less than the table says" for data loss.
    """
    if not data:
        return [], []

    scores = []
    for d in data:
        val = d.get('ops_per_second', 0)
        if isinstance(val, (int, float)):
            scores.append(val)

    if not scores:
        return [], []

    # Sort scores
    scores_sorted = sorted(scores)

    bounds = _score_distribution_bounds(scores_sorted)
    if bounds is None:
        # Handle small datasets without percentile filtering
        min_score = scores_sorted[0]
        max_score = scores_sorted[-1]
        if min_score == max_score:
            return [f"{int(min_score)}"], [len(scores)]
        step = max(abs(max_score - min_score), 1.0)
        return [f"{int(min_score)}-{int(min_score + step)}"], [len(scores)]

    # Use percentile-based bounds to filter extreme outliers
    min_score, max_score = bounds

    if min_score >= max_score:
        return [f"{int(min_score)}"], [len(scores)]

    # Determine step size: use explicit bin_size if provided, otherwise derive from num_bins
    if bin_size is not None and bin_size > 0:
        step = bin_size
    else:
        step = (max_score - min_score) / num_bins

    if step <= 0:
        step = 1.0

    # Calculate number of bins needed
    if bin_size is not None:
        num_bins = max(1, int(math.ceil((max_score - min_score) / step)))
    else:
        num_bins = num_bins

    bins: Dict[str, int] = OrderedDict()
    for i in range(num_bins):
        bin_start = min_score + i * step
        bin_end = min_score + (i + 1) * step
        label = f"{bin_start:,.0f}-{bin_end:,.0f}"
        bins[label] = 0

    for score in scores:
        # Skip extreme outliers outside our percentile range
        if score < min_score or score > max_score:
            continue
        idx = int((score - min_score) / step)
        if idx >= num_bins:
            idx = num_bins - 1
        label = f"{min_score + idx * step:,.0f}-{min_score + (idx + 1) * step:,.0f}"
        if label in bins:
            bins[label] += 1

    return list(bins.keys()), list(bins.values())


def export_data_to_json(
    screen_instance: object,
    screen_type: str,
    data: List[Dict]
) -> Dict:
    """Prepare data for JSON export with metadata."""
    return {
        "metadata": {
            "screen_type": screen_type,
            "export_format": "json",
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        },
        "data": data if data is not None else []
    }


# setup_logging delegates to core.logging_config for centralized config
def setup_logging(
    level: Union[int, str] = "INFO",
    log_file: str = LOG_FILE
) -> None:
    """Initialize logging using the centralized logging_config module."""
    from core.logging_config import setup_logging as _setup_logging
    _setup_logging(level=level, log_file=log_file)
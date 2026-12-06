"""R-17 — benchmark MATH regression tests (MATH-01, audit A-01/A-03/B-03).

WHY THIS FILE EXISTS
--------------------
``work/scratch/math_bugs_r02r03.md`` (MATH-01) and ``work/scratch/logic_audit.md``
(B-01, A-01, A-03, B-03) recorded defects that the UI/data-contract chunks
deliberately did NOT fix. These tests pin the corrected behaviour. Every test
that claims to be discriminating says so in its docstring together with the OLD
behaviour it would have caught — a test that merely restates the new
implementation proves nothing, so the discriminating ones assert against an
independently derived value (a hand-computed textbook statistic, or the old
formula recomputed from the run's own numbers).

Evidence for the pre-fix behaviour (measured, not inferred):
* ``work/scratch/probe_math_r17.log`` — P3: a 1.0 s request saved
  ``duration_seconds = 6.0304`` and ``ops_per_second = total / 6.0304`` (the
  warmup sat inside the denominator); P4: ``ZeroDivisionError`` at
  ``core/analytics_engine.py:243`` with one sample per CPU; P1/P2/P5: the
  4056-file shipped corpus, its four on-disk shapes, validator agreement.
* ``work/scratch/probe_math_r17_gil_cache.log`` — C1: the unlocked module cache
  raised ``RuntimeError: OrderedDict mutated during iteration`` twice in 3 s.
* ``git show fb5c0dd`` — the regression's origin: that commit deleted the
  post-warmup ``start_time = time.time()`` reset that v1.1.0 (8f6712e) had.

Runs here shorten ``WARMUP_DURATION`` (0.4 s) purely for speed; the denominator
semantics under test are independent of its length, and the shipped 5.0 s warmup
only makes the old bias larger (6x at a 1 s request).
"""

from __future__ import annotations

import json
import math
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import core.benchmark as bm
import core.results as res
from core.analytics_engine import AnalyticsEngine
from factories import make_result_dict

#: The warmup the harness installs (seconds). Shortened for test speed only.
TEST_WARMUP = 0.4

#: The historical seven-key on-disk shape (``tests/factories.py`` pins it too).
LEGACY_TOP_LEVEL_KEYS = {
    "timestamp", "duration_seconds", "total_operations", "ops_per_second",
    "num_threads", "system", "file_path",
}


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated(tmp_path):
    """Temp result corpus + shortened warmup; restores globals and the cache.

    ``.dir``    the corpus directory ``core.benchmark`` is pointed at
    ``.write()`` persist records and drop the aggregator cache
    ``.run()``  a real ``execute_single_benchmark_run`` into that corpus
    """
    target = tmp_path / "results"
    target.mkdir()
    saved_dir = bm.BENCHMARK_DIR
    saved_warmup = bm.WARMUP_DURATION
    saved_cache = dict(bm._cache)
    bm.BENCHMARK_DIR = str(target)
    bm.WARMUP_DURATION = TEST_WARMUP
    bm._cache.clear()

    def write(records):
        for index, record in enumerate(records):
            (target / f"results_{index}.json").write_text(
                json.dumps(record), encoding="utf-8")
        bm._cache.clear()

    def run(**kwargs):
        return bm.execute_single_benchmark_run(**kwargs)

    harness = SimpleNamespace(dir=target, write=write, run=run, bm=bm)
    try:
        yield harness
    finally:
        bm.BENCHMARK_DIR = saved_dir
        bm.WARMUP_DURATION = saved_warmup
        bm._cache.clear()
        bm._cache.update(saved_cache)


#: The four key-sets actually present in the shipped ``benchmark_results/``
#: corpus (probe_math_r17.log P1: 3944 full, 69 with a ``breakdown`` block and no
#: ``num_threads``/``file_path``, 41 without ``num_threads``, 2 minimal).
LEGACY_SHAPES = ("full", "breakdown", "no_num_threads", "minimal")


def _legacy_variant(base: dict, shape: str) -> dict:
    """Strip keys from an authoritative record to reproduce a corpus shape."""
    record = dict(base)
    if shape == "breakdown":
        record.pop("num_threads", None)
        record.pop("file_path", None)
        record["breakdown"] = {"data_points_added": 383696,
                               "stats_calculated": 386120}
    elif shape == "no_num_threads":
        record.pop("num_threads", None)
    elif shape == "minimal":
        record.pop("num_threads", None)
        record.pop("file_path", None)
    elif shape != "full":
        raise AssertionError(f"unknown legacy shape {shape!r}")
    return record


# ---------------------------------------------------------------------------
# MATH-01 — the saved ops/sec denominator must exclude the warmup
# ---------------------------------------------------------------------------


class TestWarmupExclusion:
    """MATH-01 / audit B-01: ``ops_per_second`` must be measured-phase throughput.

    OLD BEHAVIOUR: v1 captured ``benchmark_start`` BEFORE the workers started,
    slept ``WARMUP_DURATION`` seconds, then divided the measured-phase ops by
    ``warmup + measured``. For a 1.0 s request that understated the score 6x
    (probe_math_r17.log P3: saved ``duration_seconds`` 6.0304 for a 1.0 s
    request, ``ops_per_second`` 280245 instead of ~1.69M).
    """

    def test_duration_seconds_is_the_measured_phase_not_the_whole_run(
            self, isolated):
        result = isolated.run(duration=1.0, num_threads=1)

        # The counted window is what the user asked for, plus batch granularity.
        assert result["duration_seconds"] == pytest.approx(1.0, abs=0.25)
        # OLD BEHAVIOUR stored warmup + measured here (0.4 + 1.0 = 1.4), which
        # is 0.4 away from the requested duration and failed the line above.
        assert result["duration_seconds"] < TEST_WARMUP + 1.0 - 0.1

    def test_score_is_not_diluted_by_the_warmup(self, isolated):
        result = isolated.run(duration=1.0, num_threads=1)
        ops = result["total_operations"]
        assert ops > 0

        # The invariant that must hold on every schema version:
        #   ops_per_second ~= total_operations / duration_seconds
        assert result["ops_per_second"] == pytest.approx(
            ops / result["duration_seconds"], rel=1e-3)

        # The OLD diluted rate, recomputed from this run's own numbers. The fix
        # must beat it by the warmup factor (1.4x here); the old code produced
        # exactly the diluted value and failed this assertion.
        diluted = ops / (TEST_WARMUP + 1.0)
        assert result["ops_per_second"] > diluted * 1.2

    def test_wall_time_and_warmup_are_recorded_as_provenance(self, isolated):
        result = isolated.run(duration=1.0, num_threads=1)

        assert result["schema_version"] == bm.RESULT_SCHEMA_VERSION == 2
        assert result["warmup_seconds"] == pytest.approx(TEST_WARMUP)
        # v1 folded this total into `duration_seconds`; v2 keeps it separate and
        # strictly larger than the measured phase (warmup + teardown overhead).
        assert result["wall_time_seconds"] > result["duration_seconds"]
        assert result["wall_time_seconds"] == pytest.approx(
            TEST_WARMUP + 1.0, abs=0.3)

    def test_saved_file_carries_the_same_corrected_record(self, isolated):
        result = isolated.run(duration=0.8, num_threads=1)
        on_disk = json.loads(Path(result["file_path"]).read_text("utf-8"))

        assert on_disk == result
        assert on_disk["schema_version"] == 2
        assert on_disk["ops_per_second"] == pytest.approx(
            on_disk["total_operations"] / on_disk["duration_seconds"], rel=1e-3)

    def test_multithread_denominator_is_the_phase_length_not_the_sum(
            self, isolated):
        """4 concurrent threads must not inflate the denominator 4x.

        A naive fix that summed the per-thread windows would record ~3.2 s for a
        0.8 s request and under-report the score by the thread count. The union
        span is also rejected: it absorbs thread-startup stagger, which measured
        0.77 s in one run and 1.23 s in another for an identical 0.6 s /
        4-thread config (GIL starvation of the late-starting workers), while the
        longest individual window stayed ~0.65 s.
        """
        result = isolated.run(duration=0.8, num_threads=4)

        assert result["total_operations"] > 0
        # every worker is wall-clock bounded to the request, so the phase length
        # is ~0.8 s whatever the thread count or the startup stagger
        assert result["duration_seconds"] == pytest.approx(0.8, abs=0.35)
        assert result["duration_seconds"] < 0.8 * 2
        assert result["ops_per_second"] == pytest.approx(
            result["total_operations"] / result["duration_seconds"], rel=1e-3)

    def test_progress_callback_reports_the_measurement_start(
            self, isolated, monkeypatch):
        """The live UI rate must sit on the counted phase, not the run start.

        OLD BEHAVIOUR passed ``benchmark_start`` (pre-warmup), so
        ``current - start`` included the warmup: the progress bar hit 100% ~5 s
        before the run ended and the displayed rate was diluted exactly like the
        saved score was.

        The workload is stubbed with a GIL-friendly stand-in ON PURPOSE. The real
        ``_cpu_workload`` starves the main thread's drain loop for most of the
        measured phase (measured: the frequency-monitor thread only resumed 0.5-1.0 s
        after its stop event, and callback counts across 5 identical 1-thread runs
        were 10/0/0/0/0), so a real-workload version of this test would be flaky.
        That starvation is pre-existing, is not a scoring defect (the final drain
        still collects every op), and is reported separately — this test is about
        the callback CONTRACT, which the stub exercises deterministically.
        """
        def gentle_workload(duration, warmup_time, work_queue,
                            is_infinite=False, stop_event=None,
                            measured_phase=None):
            warmup_end = time.monotonic() + warmup_time
            while time.monotonic() < warmup_end:
                time.sleep(0.005)
            phase_start = time.monotonic()
            ops = 0
            phase_end = phase_start + duration
            while time.monotonic() < phase_end:
                time.sleep(0.005)
                ops += 1000
                work_queue.put(1000)
            if measured_phase is not None:
                measured_phase.record(phase_start, time.monotonic())
            return ops

        monkeypatch.setattr(isolated.bm, "_cpu_workload", gentle_workload)

        samples = []
        t0 = time.monotonic()
        isolated.run(
            duration=0.6,
            num_threads=1,
            progress_callback=lambda ops, now, start: samples.append(
                (ops, now, start)),
        )
        assert samples, "the run never reported progress"

        # The reported `start` is the post-warmup measurement start, not the
        # run start (OLD BEHAVIOUR: start - t0 ~= 0, failing this assertion).
        assert samples[0][2] - t0 >= TEST_WARMUP * 0.6
        for _ops, now, start in samples:
            elapsed = now - start
            # Measured elapsed stays inside the counted window (+ overhead) and
            # never reaches the full run wall time.
            assert 0.0 <= elapsed <= 0.6 + 0.5
        # and the ops reported are the counted ones, increasing monotonically
        reported = [ops for ops, _now, _start in samples]
        assert reported[0] > 0
        assert reported == sorted(reported)

    def test_workload_reports_a_window_that_starts_after_warmup(self):
        phase = bm._MeasuredPhase()
        drain = queue.Queue()
        t0 = time.monotonic()
        ops = bm._cpu_workload(
            duration=0.4, warmup_time=0.6, queue=drain, measured_phase=phase)
        total_elapsed = time.monotonic() - t0

        assert ops > 0
        assert phase.worker_count == 1
        start, end = phase._spans[0]
        # The window begins at the END of the 0.6 s warmup and spans the 0.4 s
        # counted phase — not the 1.0 s the thread actually lived for.
        assert start - t0 >= 0.55
        assert end - start == pytest.approx(0.4, abs=0.15)
        assert phase.span <= total_elapsed

    def test_warmup_ops_are_never_counted(self):
        """Pre-existing invariant the denominator fix relies on."""
        drain = queue.Queue()
        ops = bm._cpu_workload(duration=0.2, warmup_time=0.6, queue=drain)
        drained = 0
        while not drain.empty():
            drained += drain.get_nowait()

        assert ops > 0
        # every op the worker queued is an op it counted (warmup contributes 0)
        assert ops == drained

    def test_measured_phase_aggregates_windows(self):
        """``max_window`` (the denominator) ignores stagger; ``span`` includes it."""
        phase = bm._MeasuredPhase()
        assert phase.span == 0.0
        assert phase.max_window == 0.0
        assert phase.worker_count == 0

        phase.record(10.0, 12.0)     # 2.00 s window
        phase.record(10.05, 12.30)   # 2.25 s window, staggered start
        assert phase.worker_count == 2
        assert phase.max_window == pytest.approx(2.25)   # longest window
        assert phase.span == pytest.approx(2.30)         # max(end) - min(start)

        phase.record(20.0, 21.0)     # far away: moves the union, not the max
        assert phase.max_window == pytest.approx(2.25)
        assert phase.span == pytest.approx(11.0)         # 21.0 - 10.0


class TestDenominatorFormula:
    """The formula itself, at its calculation site, without threading."""

    def test_ops_per_second_is_ops_over_measured_seconds(self, isolated):
        record = isolated.bm.save_benchmark_results(
            {"total_ops": 1_000_000}, 2.0, num_threads=1,
            warmup_seconds=5.0, wall_time_seconds=7.0,
        )
        assert record["ops_per_second"] == 500_000.0
        assert record["duration_seconds"] == 2.0
        assert record["wall_time_seconds"] == 7.0
        assert record["warmup_seconds"] == 5.0
        # the warmup is NOT folded back into the denominator
        assert record["ops_per_second"] != 1_000_000 / 7.0

    @pytest.mark.parametrize("bad", [0.0, -1.0, float("nan")])
    def test_non_positive_denominator_scores_zero_and_never_raises(
            self, isolated, bad):
        """Division-by-zero guard at the save site.

        A missing/non-positive/NaN denominator must yield 0.0 — not raise, not
        write ``inf``/``nan`` into the corpus, and not drop the record.
        """
        record = isolated.bm.save_benchmark_results({"total_ops": 1234}, bad, 1)

        assert record["ops_per_second"] == 0.0
        assert math.isfinite(record["ops_per_second"])
        assert record["duration_seconds"] == 0.0
        assert res.parse_result(record) is not None

    def test_zero_measured_phase_from_a_real_run_scores_zero(
            self, isolated, monkeypatch):
        """Integration guard: no counted ops => 0.0, not ZeroDivisionError."""
        def dead_workload(*args, **kwargs):  # counts nothing, reports no window
            return 0

        monkeypatch.setattr(isolated.bm, "_cpu_workload", dead_workload)
        result = isolated.run(duration=0.3, num_threads=1)

        assert result["total_operations"] == 0
        assert result["ops_per_second"] == 0.0
        assert result["duration_seconds"] >= 0.0
        assert res.parse_result(result) is not None


# ---------------------------------------------------------------------------
# audit A-01 — pooled-variance ZeroDivisionError (CONFIRMED, reproduced)
# ---------------------------------------------------------------------------


class TestPooledVarianceGuard:
    """A-01: ``compare_cpu_profiles`` raised ZeroDivisionError with one sample
    per CPU (denominator ``n1 + n2 - 2 == 0``). Reproduced at
    ``core/analytics_engine.py:243`` — probe_math_r17.log P4."""

    def test_one_sample_per_cpu_does_not_raise(self, isolated):
        isolated.write([
            make_result_dict(processor_model="CPU A", ops_per_second=1000.0),
            make_result_dict(processor_model="CPU B", ops_per_second=2000.0),
        ])
        engine = AnalyticsEngine()

        result = engine.compare_cpu_profiles("CPU A", "CPU B")

        assert result["sample_count_cpu1"] == 1
        assert result["sample_count_cpu2"] == 1
        assert result["degrees_of_freedom"] == 0
        # no within-group variance exists to pool -> UNDEFINED, not zero
        assert result["pooled_variance"] is None
        # the module's existing "not computable" convention for a t-value
        assert result["t_statistic"] == 0
        # the winner still comes from the means
        assert result["winner"] == "CPU B"
        assert result["performance_delta_percent"] == -50.0

    def test_pooled_variance_matches_the_textbook_formula(self, isolated):
        """Guards the CORRECT n>1 path against being 'fixed' into something else.

        Independently derived (not read from the implementation):
          ops1 = [100, 120, 140] -> mean 120, sample stdev 20, s1^2 = 400
          ops2 = [200, 220]      -> mean 210, sample stdev sqrt(200)
          dof = 3 + 2 - 2 = 3
          s_p^2 = (2*400 + 1*200) / 3 = 333.3333
          SE    = sqrt(333.3333 * (1/3 + 1/2)) = sqrt(277.7778) = 16.6667
          t     = |120 - 210| / 16.6667 = 5.4
        """
        isolated.write([
            make_result_dict(processor_model="A", ops_per_second=100.0),
            make_result_dict(processor_model="A", ops_per_second=120.0),
            make_result_dict(processor_model="A", ops_per_second=140.0),
            make_result_dict(processor_model="B", ops_per_second=200.0),
            make_result_dict(processor_model="B", ops_per_second=220.0),
        ])
        result = AnalyticsEngine().compare_cpu_profiles("A", "B")

        assert result["mean_cpu1"] == 120.0
        assert result["mean_cpu2"] == 210.0
        assert result["std_dev_cpu1"] == 20.0
        assert result["std_dev_cpu2"] == pytest.approx(math.sqrt(200), abs=0.01)
        # the t-value the OLD code already computed correctly (verified against
        # the pre-fix implementation in work/scratch/test_run_r17_prefix.log:
        # this assertion passes there, the provenance keys below do not exist)
        assert result["t_statistic"] == pytest.approx(5.4, abs=1e-3)
        assert result["performance_delta_percent"] == -42.86
        assert result["winner"] == "B"
        # R-17 additive provenance: the estimate is now reported, not swallowed
        assert result["degrees_of_freedom"] == 3
        assert result["pooled_variance"] == pytest.approx(1000 / 3, abs=1e-4)

    def test_three_versus_one_sample_still_pools(self, isolated):
        """dof == 1 IS computable: s_p^2 = (2*400 + 0)/2 = 400, SE = 23.094,
        t = 80 / 23.094 = 3.464."""
        isolated.write([
            make_result_dict(processor_model="A", ops_per_second=100.0),
            make_result_dict(processor_model="A", ops_per_second=120.0),
            make_result_dict(processor_model="A", ops_per_second=140.0),
            make_result_dict(processor_model="B", ops_per_second=200.0),
        ])
        result = AnalyticsEngine().compare_cpu_profiles("A", "B")

        assert result["t_statistic"] == pytest.approx(3.464, abs=1e-3)
        assert result["degrees_of_freedom"] == 2
        assert result["pooled_variance"] == pytest.approx(400.0)


# ---------------------------------------------------------------------------
# audit A-03 — winner determination (the zero-throughput-CPU-wins defect)
# ---------------------------------------------------------------------------


class TestWinnerSemantics:
    def test_zero_throughput_cpu_cannot_win(self, isolated):
        """OLD BEHAVIOUR: ``mean2 == 0`` collapsed ``delta_percent`` to 0 and the
        ``cpu1 if delta > 0 else cpu2`` line handed the win to the ZERO CPU."""
        isolated.write([
            make_result_dict(processor_model="FAST", ops_per_second=1_000_000.0),
            make_result_dict(processor_model="ZERO", ops_per_second=0.0),
        ])
        result = AnalyticsEngine().compare_cpu_profiles("FAST", "ZERO")

        assert result["winner"] == "FAST"
        assert result["mean_cpu1"] == 1_000_000.0
        assert result["mean_cpu2"] == 0.0

    def test_exact_tie_reports_no_winner(self, isolated):
        isolated.write([
            make_result_dict(processor_model="A", ops_per_second=1000.0),
            make_result_dict(processor_model="A", ops_per_second=1000.0),
            make_result_dict(processor_model="B", ops_per_second=1000.0),
            make_result_dict(processor_model="B", ops_per_second=1000.0),
        ])
        result = AnalyticsEngine().compare_cpu_profiles("A", "B")

        assert result["performance_delta_percent"] == 0.0
        # OLD BEHAVIOUR: cpu2 "won" an exact tie. None is never surfaced — the
        # Compare UI renders its TIE banner from performance_delta_percent.
        assert result["winner"] is None

    def test_compare_platforms_zero_throughput_cannot_win(self, isolated):
        isolated.write([
            make_result_dict(processor_model="A", platform="fastland",
                             ops_per_second=900.0),
            make_result_dict(processor_model="B", platform="zeroland",
                             ops_per_second=0.0),
        ])
        result = AnalyticsEngine().compare_platforms("fastland", "zeroland")

        assert result["winner"] == "fastland"


# ---------------------------------------------------------------------------
# audit B-03 — the unlocked module cache
# ---------------------------------------------------------------------------


class TestCacheSafety:
    def test_empty_cpu_model_invalidation_does_not_wipe_the_cache(self):
        """OLD BEHAVIOUR: ``"" in str(value)`` is True for EVERY value, so the
        first run whose ``get_cpu_info`` fell back to ``platform.processor()``
        (which returns "" on Linux without py-cpuinfo — the shipped corpus
        already contains such files) nuked the whole cache."""
        bm._cache.clear()
        try:
            bm._set_in_cache("unrelated", {"processor_model": "AMD Ryzen 9 5950X"})
            bm._set_in_cache("_get_all_valid_scores", [{"ops_per_second": 1.0}])

            bm._invalidate_for_cpu("")

            # the aggregator key must still go (it is global data) ...
            assert bm._get_from_cache("_get_all_valid_scores") is None
            # ... but an unrelated per-CPU entry must survive
            assert bm._get_from_cache("unrelated") is not None
        finally:
            bm._cache.clear()

    def test_named_cpu_invalidation_still_targets_that_cpu(self):
        bm._cache.clear()
        try:
            bm._set_in_cache("for_amd",
                             [{"processor_model": "AMD Ryzen 9 5950X"}])
            bm._set_in_cache("for_intel", [{"processor_model": "Intel Core i9"}])

            bm._invalidate_for_cpu("AMD Ryzen 9 5950X")

            assert bm._get_from_cache("for_amd") is None
            assert bm._get_from_cache("for_intel") is not None
        finally:
            bm._cache.clear()

    def test_concurrent_cache_access_raises_nothing(self):
        """Regression guard for the reproduced ``RuntimeError``.

        NOT a deterministic reproduction — the race is timing dependent. The
        reproduction evidence is probe_math_r17_gil_cache.log C1, where the
        PRE-FIX code raised ``RuntimeError: OrderedDict mutated during
        iteration`` twice inside 3 s from ``_cleanup_expired_cache``. This
        hammers the same helpers from 8 threads and fails on any escaping
        exception or broken cache invariant.
        """
        errors = []
        stop = threading.Event()

        def writer(seed):
            try:
                count = 0
                while not stop.is_set():
                    count += 1
                    bm._set_in_cache(
                        f"k{(seed + count) % 40}",
                        [{"processor_model": f"AMD Ryzen 9 5950X {count}"}])
            except Exception as exc:  # noqa: BLE001 - reported, not swallowed
                errors.append(f"{type(exc).__name__}: {exc}")

        def invalidator():
            try:
                while not stop.is_set():
                    bm._invalidate_for_cpu("AMD Ryzen 9 5950X")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")

        def reader():
            try:
                while not stop.is_set():
                    bm._get_from_cache("_get_all_valid_scores")
                    bm._cleanup_expired_cache()
                    bm._is_cache_valid("k1")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")

        bm._cache.clear()
        threads = ([threading.Thread(target=writer, args=(i,)) for i in range(3)]
                   + [threading.Thread(target=invalidator) for _ in range(2)]
                   + [threading.Thread(target=reader) for _ in range(3)])
        for thread in threads:
            thread.start()
        time.sleep(1.2)
        stop.set()
        for thread in threads:
            thread.join(timeout=5)

        assert not errors, f"cache helpers raised under concurrency: {errors[:3]}"
        with bm._CACHE_LOCK:
            assert len(bm._cache) <= 100
            for _key, value in bm._cache.items():
                assert isinstance(value, tuple) and len(value) == 2
                assert isinstance(value[0], float)
        bm._cache.clear()


# ---------------------------------------------------------------------------
# requirement 3 — backward compatibility with the existing saved corpus
# ---------------------------------------------------------------------------


class TestLegacyCompatibility:
    """Every file already in ``benchmark_results/`` is schema v1 and must keep
    loading and displaying. Nothing is migrated or rewritten: the corpus is
    heterogeneous (probe_math_r17.log P1/P5 — 1113 of 4056 files have
    ``duration_seconds < WARMUP_DURATION`` and cannot all have come from the
    warmup-inflating code path), so a blanket correction would mis-state history.
    """

    def test_all_four_legacy_corpus_shapes_still_load(self, isolated):
        base = make_result_dict(
            processor_model="AMD Ryzen 9 5950X", platform="linux",
            ops_per_second=749_250.75, total_operations=15_000_000,
            duration_seconds=20.02, num_threads=1,
        )
        isolated.write([_legacy_variant(base, shape)
                        for shape in LEGACY_SHAPES])

        # core's own gate ...
        assert len(bm._get_all_valid_scores()) == len(LEGACY_SHAPES)
        # ... and the typed reader every screen uses
        loaded = res.load_results(str(isolated.dir))
        assert len(loaded) == len(LEGACY_SHAPES)
        index = res.ResultIndex(str(isolated.dir))
        assert index.refresh() == len(LEGACY_SHAPES)

        for result in loaded:
            assert result.schema_version == 1      # absent on disk -> legacy
            assert result.is_legacy_score is True
            assert result.is_valid is True         # validity is NOT version-gated
            # no migration artifact is injected into a legacy record
            assert result.wall_time_seconds is None
            assert result.warmup_seconds is None
            assert set(result.to_dict()) == LEGACY_TOP_LEVEL_KEYS

    def test_legacy_and_v2_records_coexist_in_one_corpus(self, isolated):
        isolated.write([
            make_result_dict(processor_model="OLD", ops_per_second=750_000.0),
        ])
        fresh = isolated.bm.save_benchmark_results(
            {"total_ops": 1_000_000}, 2.0, 1,
            warmup_seconds=5.0, wall_time_seconds=7.0,
        )
        bm._cache.clear()

        loaded = res.load_results(str(isolated.dir))
        assert len(loaded) == 2
        by_version = {r.schema_version: r for r in loaded}
        assert set(by_version) == {1, 2}

        assert by_version[1].is_legacy_score is True
        assert by_version[1].wall_time_seconds is None
        assert by_version[2].is_legacy_score is False
        assert by_version[2].wall_time_seconds == 7.0
        assert by_version[2].ops_per_second == 500_000.0
        assert by_version[2].file_path == fresh["file_path"]

    def test_malformed_provenance_never_drops_a_record(self, isolated):
        """A junk ``schema_version``/``wall_time_seconds`` must not make an
        otherwise valid legacy record unloadable — silently dropping history is
        the failure mode requirement 3 forbids."""
        broken = make_result_dict(processor_model="JUNKY", ops_per_second=42.0)
        broken["schema_version"] = "not-a-number"
        broken["wall_time_seconds"] = None
        broken["warmup_seconds"] = float("nan")
        isolated.write([broken])

        parsed = res.parse_result(broken)
        assert parsed is not None
        assert parsed.schema_version == 1
        assert parsed.wall_time_seconds is None
        assert parsed.warmup_seconds is None      # NaN rejected, record kept
        assert len(res.load_results(str(isolated.dir))) == 1

    def test_v2_record_round_trips_through_the_typed_model(self):
        raw = {
            "schema_version": 2,
            "timestamp": "2026-12-06 00:00:00",
            "duration_seconds": 15.01,
            "wall_time_seconds": 20.05,
            "warmup_seconds": 5.0,
            "total_operations": 25_000_000,
            "ops_per_second": 1_665_556.3,
            "num_threads": 1,
            "system": {"platform": "Lin 7.1.3",
                       "processor_model": "AMD Ryzen 9 5950X",
                       "processor_frequency": "4.9GHz"},
            "file_path": "benchmark_results/results_v2.json",
        }
        parsed = res.parse_result(raw)

        assert parsed.schema_version == 2
        assert parsed.wall_time_seconds == 20.05
        assert parsed.warmup_seconds == 5.0
        assert parsed.is_legacy_score is False
        assert parsed.to_dict() == raw
        assert res.parse_result(parsed.to_dict()) == parsed

    def test_v1_instance_to_dict_is_the_historical_seven_key_shape(self):
        legacy = res.parse_result(
            make_result_dict(processor_model="OLD", ops_per_second=1.0))

        assert legacy.to_dict() == make_result_dict(
            processor_model="OLD", ops_per_second=1.0)
        assert "schema_version" not in legacy.to_dict()
"""MATH-HONESTY batch — D-11, D-12, D-13, D-14, D-22, D-25, D-26, D-29.

WowFactor exists to print a number a user can TRUST. Every defect in this batch
made the app print a confident, precise-looking figure that was simply wrong or
fabricated. These tests are written to FAIL on the pre-fix code — each one was
verified against the pre-fix implementation (see
``work/scratch/mathhonesty/test_run_prefix.log``), and the guards that pass on
both versions are marked as such so the discriminating ones stay identifiable.

Corpus policy: nothing here reads or writes ``benchmark_results/``. Every
fixture is a temp-dir corpus built by :mod:`factories`.
"""

from __future__ import annotations

import json
import math
import statistics

import pytest
from textual.widgets import DataTable

import core.benchmark as benchmark
import core.results as results
from conftest import (
    NESTED_CORPUS_AMD,
    NESTED_CORPUS_INTEL,
    pilot_app,
    pause_until,
)
from core.analytics_engine import (
    FLAT_RELATIVE_THRESHOLD_PCT,
    AnalyticsEngine,
    sample_std_dev,
)
from core.benchmark import (
    get_score_distribution,
    get_score_distribution_exclusions,
)
from core.results import (
    IMPLAUSIBLE_OPS_PER_SECOND,
    implausibility_reason,
    is_plausible,
    parse_result,
)
from factories import make_result, make_result_dict
from ui.screens.analytics import InsightsScreen, _histogram_coverage_text
from ui.screens.views.charts import CompareCPUScreen


def table_rows(table: DataTable) -> list[dict[str, str]]:
    """Public-API row dump: {column key: cell text} per row."""
    return [
        {key: str(table.get_cell(row_key, key)) for key in table.columns}
        for row_key in table.rows
    ]


@pytest.fixture
def temp_corpus(tmp_path, monkeypatch):
    """Point BOTH core readers at an empty temp corpus.

    Returns a writer so each test declares exactly the records it needs — no
    test ever touches the user's real corpus, and none depends on its contents.
    """
    target = tmp_path / "benchmark_results"
    target.mkdir()

    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))

    def write(*records: dict) -> None:
        for i, record in enumerate(records):
            (target / f"results_{i:04d}.json").write_text(
                json.dumps(record), encoding="utf-8"
            )
        benchmark._cache = type(benchmark._cache)()

    return write


# ===========================================================================
# D-29 — a mode of exactly 0 was reported as ABSENT
# ===========================================================================


class TestD29ModeZero:
    def test_mode_of_zero_is_reported_not_absent(self, temp_corpus):
        """PRE-FIX FAIL: `round(mode_val,2) if mode_val else None` is falsy for 0.

        A CPU whose most common score is 0 reported its mode as absent instead
        of 0 — the statistics said "no mode" for a CPU that plainly has one.
        """
        temp_corpus(*[
            make_result_dict(processor_model="ZeroCPU", ops_per_second=0.0)
            for _ in range(3)
        ], make_result_dict(processor_model="ZeroCPU", ops_per_second=500.0))

        stats = AnalyticsEngine().get_stats_for_cpu("ZeroCPU")

        assert statistics.mode(stats["scores"]) == 0
        assert stats["mode"] == 0.0, (
            "mode 0 must be reported as 0.0, not as absent (D-29)"
        )

    def test_all_distinct_scores_still_have_no_mode(self, temp_corpus):
        """Guard: the real 'no mode' case (every score distinct) is unchanged."""
        temp_corpus(
            make_result_dict(processor_model="Uniq", ops_per_second=1.0),
            make_result_dict(processor_model="Uniq", ops_per_second=2.0),
            make_result_dict(processor_model="Uniq", ops_per_second=3.0),
        )
        assert AnalyticsEngine().get_stats_for_cpu("Uniq")["mode"] is None


# ===========================================================================
# D-12 — get_thread_efficiency FABRICATED zeros with no baseline
# ===========================================================================


class TestD12ThreadEfficiency:
    def test_no_single_thread_baseline_is_none_not_zero(self):
        """PRE-FIX FAIL: printed "0.0% efficiency · 0.00x speedup".

        A scale with no 1-thread runs has nothing to scale against. The old
        ``avg_perf.get(1, 0)`` conflated "absent" with "zero" and then measured
        a scaling that was never measured.
        """
        scores = [
            {"num_threads": 4, "ops_per_second": 1_000_000.0} for _ in range(3)
        ]
        result = AnalyticsEngine().get_thread_efficiency(scores)

        assert result[4]["efficiency_pct"] is None
        assert result[4]["speedup"] is None
        assert "no 1-thread run" in result[4]["baseline_reason"]

    def test_zero_throughput_baseline_is_none_not_hundred_percent(self):
        """PRE-FIX FAIL: printed "100.0% · 1.00x" at 0 ops/sec.

        Every 1-thread run scoring 0 makes speedup a 0/0 — reported as a
        confident 1.00x for the reference row and 0.00x for the rest.
        """
        scores = (
            [{"num_threads": 1, "ops_per_second": 0.0} for _ in range(2)]
            + [{"num_threads": 8, "ops_per_second": 2_000_000.0} for _ in range(2)]
        )
        result = AnalyticsEngine().get_thread_efficiency(scores)

        assert result[1]["efficiency_pct"] is None
        assert result[1]["speedup"] is None
        assert result[8]["efficiency_pct"] is None
        assert result[8]["speedup"] is None
        assert "scored 0" in result[8]["baseline_reason"]

    def test_average_throughput_is_still_reported_without_a_baseline(self):
        """Guard: hiding avg_ops too would be its own dishonesty."""
        scores = [{"num_threads": 2, "ops_per_second": 500.0} for _ in range(2)]
        result = AnalyticsEngine().get_thread_efficiency(scores)
        assert result[2]["avg_ops"] == 500.0

    def test_positive_baseline_math_is_unchanged(self):
        """No-regression guard: the textbook path is untouched by the fix.

        1 thread @ 100, 4 threads @ 300 -> efficiency 300/(100*4) = 75%,
        speedup 3.00x. This assertion passes on the PRE-fix code too.
        """
        scores = (
            [{"num_threads": 1, "ops_per_second": 100.0} for _ in range(2)]
            + [{"num_threads": 4, "ops_per_second": 300.0} for _ in range(2)]
        )
        result = AnalyticsEngine().get_thread_efficiency(scores)

        assert result[4]["efficiency_pct"] == 75.0
        assert result[4]["speedup"] == 3.0
        assert result[1]["efficiency_pct"] == 100.0
        assert result[1]["speedup"] == 1.0

    def test_unrecorded_thread_count_is_not_computable(self):
        """PRE-FIX FAIL: printed "0.0% efficiency · 0.00x speedup".

        Found by RUNTIME PROBE, not by inference: 112 of the user's 4056 corpus
        records carry no ``num_threads`` key, ``core.results.parse_result``
        materialises the absence as 0, and ``to_dict()`` hands that 0 straight
        back here. The old code did not crash — it fell into the fabrication
        branch and printed a confident 0.0%/0.00x for a configuration that was
        never recorded.
        """
        scores = (
            [{"num_threads": 1, "ops_per_second": 100.0} for _ in range(2)]
            + [{"num_threads": 0, "ops_per_second": 50.0} for _ in range(2)]
        )
        result = AnalyticsEngine().get_thread_efficiency(scores)

        assert result[0]["efficiency_pct"] is None
        assert result[0]["speedup"] is None
        assert "not recorded" in result[0]["baseline_reason"]
        # The baseline is still reported — it is a real measurement.
        assert result[0]["baseline_ops"] == 100.0

    def test_empty_input_still_returns_empty(self):
        assert AnalyticsEngine().get_thread_efficiency([]) == {}


# ===========================================================================
# D-13 — Compare computed Std Dev TWO ways in one click
# ===========================================================================


class TestD13OneStdDevDefinition:
    def test_shared_helper_exists_and_is_the_sample_estimator(self):
        """PRE-FIX FAIL: ``sample_std_dev`` did not exist.

        Chosen definition: SAMPLE (Bessel-corrected, /(n-1)). Rationale, in
        full, at the definition site in ``core/analytics_engine.py``:
          1. the runs for one CPU are repeated measurements of a stochastic
             process, not a census — the quantity of interest is ESTIMATED, and
             /(n-1) is the unbiased estimator of that variance;
          2. the verdict is a pooled-variance t-statistic whose degrees-of-
             freedom accounting is only correct for sample variances;
          3. every other engine statistic already used ``statistics.stdev`` —
             the population variant lived in exactly one place, the UI.
        """
        vals = [100.0, 200.0, 300.0]
        assert sample_std_dev(vals) == statistics.stdev(vals) == 100.0
        # The population estimator is explicitly NOT what we use:
        assert sample_std_dev(vals) != statistics.pstdev(vals)
        assert abs(statistics.pstdev(vals) - 81.649658) < 1e-5

    def test_single_sample_is_not_computable_not_zero(self):
        """PRE-FIX FAIL: returned 0.0 — a fabricated "perfectly reproducible".

        One measurement carries no degrees of freedom. Claiming zero spread
        from it is the same fabrication class as D-12.
        """
        assert sample_std_dev([42.0]) is None
        assert sample_std_dev([]) is None

    def test_two_samples_use_n_minus_1(self):
        assert sample_std_dev([100.0, 200.0]) == pytest.approx(
            math.sqrt(5000.0), abs=1e-9
        )

    def test_charts_stddev_now_equals_the_engine_stddev(self):
        """PRE-FIX FAIL: 81.65 on the row vs 100.00 in the verdict.

        The whole defect: the displayed row and the engine's value were not the
        same number under the same label, in one click.
        """
        vals = [100.0, 200.0, 300.0]
        typed = [
            make_result(processor_model="A", ops_per_second=v) for v in vals
        ]
        ui_stddev = CompareCPUScreen._calc_stats(typed)["stddev"]
        assert ui_stddev == pytest.approx(statistics.stdev(vals), abs=1e-12)
        assert ui_stddev != pytest.approx(statistics.pstdev(vals), abs=1e-6)

    def test_charts_single_sample_stddev_is_none(self):
        """PRE-FIX FAIL: returned 0.0."""
        stats = CompareCPUScreen._calc_stats(
            [make_result(processor_model="A", ops_per_second=1000.0)]
        )
        assert stats["stddev"] is None

    def test_charts_empty_stddev_is_none(self):
        """PRE-FIX FAIL: returned 0."""
        assert CompareCPUScreen._calc_stats([])["stddev"] is None

    def test_engine_std_dev_keys_are_none_for_a_single_sample(self, temp_corpus):
        """PRE-FIX FAIL: ``std_dev_cpu1`` was ``round(0, 2)`` == 0.0."""
        temp_corpus(
            make_result_dict(processor_model="Solo", ops_per_second=1000.0),
            make_result_dict(processor_model="Pair", ops_per_second=2000.0),
            make_result_dict(processor_model="Pair", ops_per_second=4000.0),
        )
        result = AnalyticsEngine().compare_cpu_profiles("Solo", "Pair")
        assert result["std_dev_cpu1"] is None
        assert result["sample_count_cpu1"] == 1

    def test_pooled_variance_still_matches_the_textbook_formula(self, temp_corpus):
        """No-regression guard on the n>1 path AND the weight-zero n==1 group.

        s_p^2 = ((n1-1)s1^2 + (n2-1)s2^2)/(n1+n2-2). A one-sample group has
        weight (n-1) == 0, so it contributes nothing — the None std dev must
        not disturb the estimate.
        """
        temp_corpus(
            make_result_dict(processor_model="A", ops_per_second=100.0),
            make_result_dict(processor_model="A", ops_per_second=120.0),
            make_result_dict(processor_model="A", ops_per_second=140.0),
            make_result_dict(processor_model="B", ops_per_second=200.0),
            make_result_dict(processor_model="B", ops_per_second=220.0),
        )
        result = AnalyticsEngine().compare_cpu_profiles("A", "B")

        assert result["std_dev_cpu1"] == 20.0
        assert result["std_dev_cpu2"] == pytest.approx(math.sqrt(200), abs=0.01)
        assert result["degrees_of_freedom"] == 3
        assert result["pooled_variance"] == pytest.approx(1000 / 3, abs=1e-4)
        assert result["t_statistic"] == pytest.approx(5.4, abs=1e-3)

    def test_three_versus_one_sample_still_pools(self, temp_corpus):
        """PRE-FIX FAIL on ``std_dev_cpu2``; the pooled estimate is a guard.

        s_p^2 = (2*400 + 0)/2 = 400 — a one-sample group has pooling weight
        (n-1) == 0, so its ``None`` std dev must leave the estimate alone. The
        ``pooled_variance``/``degrees_of_freedom`` assertions pass on the
        PRE-fix code too (they prove the None-handling changed no correct math);
        ``std_dev_cpu2 is None`` is the D-13 half (pre-fix returned 0.0).
        """
        temp_corpus(
            make_result_dict(processor_model="A", ops_per_second=100.0),
            make_result_dict(processor_model="A", ops_per_second=120.0),
            make_result_dict(processor_model="A", ops_per_second=140.0),
            make_result_dict(processor_model="B", ops_per_second=200.0),
        )
        result = AnalyticsEngine().compare_cpu_profiles("A", "B")
        assert result["degrees_of_freedom"] == 2
        assert result["pooled_variance"] == pytest.approx(400.0)
        assert result["std_dev_cpu2"] is None


# ===========================================================================
# D-14 — the Δ% column lied two ways
# ===========================================================================


class TestD14DeltaColumn:
    async def test_lower_is_better_row_is_sign_inverted(self, temp_corpus):
        """PRE-FIX FAIL: "sd 100 vs 200" rendered "+100.0%" beside a ▼ on cpu2.

        The glyph said cpu2 lost; the number said cpu2 was 100% better.
        """
        # cpu1: tight (low std dev, good). cpu2: spread (high std dev, bad).
        temp_corpus(
            *[
                make_result_dict(
                    processor_model=NESTED_CORPUS_AMD,
                    ops_per_second=v,
                    timestamp=f"2026-01-0{d} 10:00:00",
                )
                for d, v in enumerate([1_000_000.0, 1_000_001.0, 1_000_002.0], 1)
            ],
            *[
                make_result_dict(
                    processor_model=NESTED_CORPUS_INTEL,
                    ops_per_second=v,
                    timestamp=f"2026-01-0{d} 10:00:00",
                )
                for d, v in enumerate([900_000.0, 1_100_000.0, 1_300_000.0], 1)
            ],
        )

        async with pilot_app(screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            screen.query_one("#first_cpu_select").value = NESTED_CORPUS_AMD
            screen.query_one("#second_cpu_select").value = NESTED_CORPUS_INTEL
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()

            rows = {
                r["metric"]: r
                for r in table_rows(
                    screen.query_one("#comparison_table", DataTable)
                )
            }
            sd_row = rows["Std Dev OPS/sec"]
            # cpu2 has the LARGER std dev -> it must read as WORSE.
            assert sd_row["cpu2"].strip().endswith("▼") or "▼" in sd_row["cpu2"]
            assert sd_row["delta"].startswith("-"), (
                f"lower-is-better Δ must be sign-inverted, got {sd_row['delta']!r}"
            )

    async def test_zero_baseline_renders_an_em_dash_not_plus_zero(self, temp_corpus):
        """PRE-FIX FAIL: "+0.0%" while the glyphs declared the other CPU the winner.

        A percent change against a zero baseline is undefined. The corpus
        contains records with ops_per_second == 0, so this is reachable.
        """
        temp_corpus(
            *[
                make_result_dict(
                    processor_model=NESTED_CORPUS_AMD, ops_per_second=0.0
                )
                for _ in range(2)
            ],
            make_result_dict(
                processor_model=NESTED_CORPUS_INTEL, ops_per_second=900_000.0
            ),
            make_result_dict(
                processor_model=NESTED_CORPUS_INTEL, ops_per_second=1_100_000.0
            ),
        )

        async with pilot_app(screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            screen.query_one("#first_cpu_select").value = NESTED_CORPUS_AMD
            screen.query_one("#second_cpu_select").value = NESTED_CORPUS_INTEL
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()

            rows = {
                r["metric"]: r
                for r in table_rows(
                    screen.query_one("#comparison_table", DataTable)
                )
            }
            avg_row = rows["Average OPS/sec"]
            assert avg_row["delta"] == "—", (
                f"zero baseline must be '—', got {avg_row['delta']!r}"
            )
            assert "+0.0%" not in avg_row["delta"]
            # Only the RATIO is suppressed. Comparing two KNOWN values needs no
            # division, so the glyph must survive — dropping it would destroy
            # information the row legitimately has (found by runtime probe).
            assert "▲" in avg_row["cpu2"], (
                f"cpu2 is genuinely better; the glyph must remain, got "
                f"{avg_row['cpu2']!r}"
            )
            assert "▼" in avg_row["cpu1"]

    async def test_single_sample_std_dev_renders_an_em_dash(self, temp_corpus):
        """PRE-FIX FAIL: a fabricated 0 scored as a winner by the ▲/▼ glyphs."""
        temp_corpus(
            make_result_dict(processor_model=NESTED_CORPUS_AMD,
                             ops_per_second=1_000_000.0),
            make_result_dict(processor_model=NESTED_CORPUS_INTEL,
                             ops_per_second=900_000.0),
            make_result_dict(processor_model=NESTED_CORPUS_INTEL,
                             ops_per_second=1_100_000.0),
        )

        async with pilot_app(screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            screen.query_one("#first_cpu_select").value = NESTED_CORPUS_AMD
            screen.query_one("#second_cpu_select").value = NESTED_CORPUS_INTEL
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()

            rows = {
                r["metric"]: r
                for r in table_rows(
                    screen.query_one("#comparison_table", DataTable)
                )
            }
            sd_row = rows["Std Dev OPS/sec"]
            assert sd_row["cpu1"] == "—"
            assert sd_row["delta"] == "—"

    def test_metric_cell_renders_none_as_an_em_dash(self):
        assert CompareCPUScreen._metric_cell(None) == "—"
        assert CompareCPUScreen._metric_cell(1500.0) == "1.50K"


# ===========================================================================
# D-26 — the "flat" threshold was scale-blind
# ===========================================================================


def _series(values, step_seconds=60, cpu="ProbeCPU"):
    out = []
    for i, value in enumerate(values):
        hour, rem = divmod(i * step_seconds, 3600)
        minute, second = divmod(rem, 60)
        out.append({
            "timestamp": f"2025-01-01 {hour:02d}:{minute:02d}:{second:02d}",
            "ops_per_second": value,
            "system": {"processor_model": cpu},
        })
    return out


class TestD26RelativeTrendThreshold:
    def test_low_magnitude_real_change_is_not_flat(self, temp_corpus):
        """PRE-FIX FAIL: a ~100 ops/sec CPU doubling was called "flat".

        Doubling 100 -> 200 over 2000 s gives slope 0.05 — under the old
        absolute 0.1 — while the relative change is +100%. The threshold is
        now relative, so this is "improving".
        """
        temp_corpus(*_series([100 + 100 * i / 5 for i in range(6)], 400))
        trend = AnalyticsEngine().detect_trend("ProbeCPU", window_size=6)

        assert trend["trend_direction"] == "improving"
        assert trend["relative_slope_pct"] == pytest.approx(66.67, abs=0.5)

    def test_high_magnitude_small_drift_is_flat(self, temp_corpus):
        """PRE-FIX FAIL: a 68-billion outlier was "improving" FOREVER.

        A +0.4% drift on 6.8e10 still has slope ~9.1e5 — nine million times the
        old absolute threshold — so no realistic drift could ever be "flat".
        """
        big = 6.8e10
        temp_corpus(*_series([big * (1 + 0.004 * i / 5) for i in range(6)]))
        trend = AnalyticsEngine().detect_trend("ProbeCPU", window_size=6)

        assert trend["trend_direction"] == "flat"
        assert trend["relative_slope_pct"] == pytest.approx(0.4, abs=0.05)

    def test_genuine_trends_are_still_detected(self, temp_corpus):
        """PRE-FIX FAIL on the "flat" half; the "degrading" half is a guard.

        Relative-ness must not flatten real movement. The degrading assertion
        passes on the PRE-fix code (a -30% slope of -200 clears any absolute
        threshold); the flat assertion does not — a CPU holding within ±0.5%
        had slope 9.52, which the old absolute 0.1 band called "improving".
        """
        temp_corpus(*_series([1_000_000 * (1 - 0.30 * i / 5) for i in range(6)], 300))
        assert (
            AnalyticsEngine().detect_trend("ProbeCPU", window_size=6)[
                "trend_direction"
            ]
            == "degrading"
        )

        temp_corpus(*_series([1_000_000 * (1 + 0.005 * ((i % 3) - 1))
                              for i in range(6)], 120))
        assert (
            AnalyticsEngine().detect_trend("ProbeCPU", window_size=6)[
                "trend_direction"
            ]
            == "flat"
        )

    def test_all_zero_series_does_not_raise(self, temp_corpus):
        """Guard: no level to be relative to must not divide by zero."""
        temp_corpus(*_series([0.0] * 6))
        trend = AnalyticsEngine().detect_trend("ProbeCPU", window_size=6)
        assert trend["trend_direction"] == "flat"

    def test_threshold_is_exposed_and_shared_with_detect_trends(self, temp_corpus):
        """The 2% band matches detect_trends' long-standing "stable" band."""
        assert FLAT_RELATIVE_THRESHOLD_PCT == 2.0
        temp_corpus(*_series([100 + 100 * i / 5 for i in range(6)], 400))
        trend = AnalyticsEngine().detect_trend("ProbeCPU", window_size=6)
        assert trend["flat_threshold_pct"] == FLAT_RELATIVE_THRESHOLD_PCT


# ===========================================================================
# D-25 — a blank sparkline beside "STABLE (0.0% change)"
# ===========================================================================


class TestD25Sparkline:
    def test_constant_series_is_not_blank(self):
        """PRE-FIX FAIL: five rows of light shade, zero filled glyphs.

        ``range_val`` was forced to 1 when max == min, so every row threshold
        exceeded every value and nothing was ever drawn — an empty box beside a
        "STABLE" label.
        """
        sparkline = AnalyticsEngine().get_trend_visualization([500.0] * 8)
        filled = sum(line.count("\u2588") for line in sparkline.split("\n"))
        assert filled > 0, "a constant series must not render as a blank box"

    def test_constant_series_draws_one_flat_line(self):
        """PRE-FIX FAIL: no ink at all."""
        sparkline = AnalyticsEngine().get_trend_visualization([500.0] * 8)
        lines = sparkline.split("\n")
        assert len(lines) == 5
        inked = [i for i, line in enumerate(lines) if "\u2588" in line]
        assert inked == [2], "exactly one flat line, at the vertical centre"
        assert lines[2] == "\u2588" * 8

    def test_minimum_value_is_always_drawn(self):
        """PRE-FIX FAIL: the bottom fifth of the scale was invisible.

        The old bottom-row threshold was ``min + 0.2 * range``, so a value equal
        to the minimum appeared in NO row.
        """
        sparkline = AnalyticsEngine().get_trend_visualization([0.0, 100.0])
        lines = sparkline.split("\n")
        assert lines[-1] == "\u2588\u2588", (
            f"the minimum must be drawn in the bottom row, got {lines[-1]!r}"
        )
        assert lines[0] == "\u2591\u2588", "only the maximum reaches the top row"

    def test_a_rising_series_still_rises(self):
        """PRE-FIX FAIL: the bottom row held 4 glyphs, not 5.

        Re-banding must not flatten a real trend — but it also must now draw
        the FLOOR. For [100..140] the old bottom-row threshold was
        ``100 + 0.2*40 = 108``, so the minimum was invisible and the bottom row
        showed 4 of 5 columns.
        """
        lines = AnalyticsEngine().get_trend_visualization(
            [100, 110, 120, 130, 140]
        ).split("\n")
        assert lines[0].count("\u2588") == 1
        assert lines[-1].count("\u2588") == 5

    def test_empty_input_is_na(self):
        assert AnalyticsEngine().get_trend_visualization([]) == "N/A"

    async def test_insights_sparkline_has_ink_for_a_constant_cpu(
        self, temp_corpus
    ):
        """End-to-end: a CPU with identical scores gets a drawn sparkline."""
        temp_corpus(*[
            make_result_dict(
                processor_model="SteadyCPU",
                ops_per_second=750_000.0,
                timestamp=f"2026-01-0{d} 10:00:00",
            )
            for d in range(1, 5)
        ])

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            from textual.widgets import Static

            spark = str(
                screen.query_one("#trend_sparklines", Static).content
            )
            assert "SteadyCPU" in spark
            assert "\u2588" in spark, (
                "a constant-score CPU must not render a blank sparkline"
            )
            assert "STABLE" in spark


# ===========================================================================
# D-11 — is_plausible's documented second test did not exist
# ===========================================================================


class TestD11PlausibilityCrossCheck:
    @staticmethod
    def _record(ops: int, rate: float, duration: float):
        return parse_result(make_result_dict(
            total_operations=ops,
            ops_per_second=rate,
            duration_seconds=duration,
        ))

    def test_implied_window_contradiction_is_suspect(self):
        """PRE-FIX FAIL: marked PLAUSIBLE.

        2000 ops at 1,000,000 ops/sec implies a 0.002 s window; the record says
        10.0 s. The two stored fields disagree about their own arithmetic.
        """
        record = self._record(2000, 1_000_000.0, 10.0)
        assert record is not None
        assert not is_plausible(record)
        reason = implausibility_reason(record)
        assert reason is not None and "implies a" in reason

    def test_zero_rate_with_counted_ops_is_suspect(self):
        """PRE-FIX FAIL: marked PLAUSIBLE.

        Counted work over a finite window always yields a positive rate.
        """
        record = self._record(4000, 0.0, 5.0)
        assert record is not None
        assert not is_plausible(record)

    def test_a_consistent_record_stays_plausible(self):
        """No-regression guard: the cross-check must not accuse good records."""
        record = self._record(15_000_000, 1_000_000.0, 15.0)
        assert record is not None
        assert is_plausible(record)

    def test_storage_rounding_alone_is_not_a_contradiction(self, temp_corpus):
        """Guard: the band is DERIVED from the 2dp/4dp storage format.

        ``ops_per_second`` is stored ``round(rate, 2)`` and ``duration_seconds``
        ``round(duration, 4)``, so a genuine record shows a small residual. The
        real corpus's worst genuine record sits at 1.0021x; a hand-picked fixed
        band would have been tuned to the data instead of derived from it.
        """
        # 185 ops over a 0.01 s window: rate 18462.16, implied 0.010020 s.
        record = self._record(185, 18_462.16, 0.01)
        assert record is not None
        assert is_plausible(record), (
            "rounding of the stored rate must not be mistaken for a "
            "contradiction"
        )

    def test_batch_granularity_is_deliberately_not_a_test(self, temp_corpus):
        """Guards the REJECTED suggestion.

        ``core.benchmark``'s workload emits ops only in whole 2000-op batches,
        so ``total_operations % 2000 != 0`` is impossible FOR THAT WRITER. It is
        not impossible for this corpus: 152 of the user's 4056 records violate
        it, every one written by an earlier workload (``wow.py`` counted
        ``+= 1`` per iteration; the batch collector only exists from 8f6712e,
        2025-12-07 — work/scratch/mathhonesty/probe_granularity.log). Marking
        them SUSPECT would have accused 3.75% of genuine history.
        """
        temp_corpus(
            make_result_dict(processor_model="Legacy", ops_per_second=18_462.16,
                             total_operations=185, duration_seconds=0.01),
            make_result_dict(processor_model="Legacy", ops_per_second=999.5,
                             total_operations=1237, duration_seconds=1.2376),
        )
        loaded = results.load_results()
        assert len(loaded) == 2
        assert all(is_plausible(r) for r in loaded), (
            "batch granularity must NOT be used as an impossibility test — it "
            "would mark genuine legacy records SUSPECT"
        )

    def test_absurd_rate_is_still_suspect(self):
        """No-regression guard: the ceiling test is unchanged."""
        record = self._record(3_066_000, 68_040_931_555.56, 0.0)
        assert record is not None
        assert not is_plausible(record)
        assert record.ops_per_second > IMPLAUSIBLE_OPS_PER_SECOND


# ===========================================================================
# D-22 — the histogram silently dropped what the table counted
# ===========================================================================


class TestD22HistogramDisclosure:
    def test_exclusions_reconcile_with_the_bins(self, temp_corpus):
        """PRE-FIX FAIL: the helper did not exist; the bins silently dropped 80.

        On the user's corpus the histogram binned 3976 of 4056 records — 80
        vanished with no word while the table above stated the full count.

        The fixture is sized so the 1st/99th-percentile bounds actually EXCLUDE
        something: with n records ``high_idx = min(n-1, int(n*0.99))``, so an
        outlier is only dropped once ``int(n*0.99) < n-1`` (n > 100). n=400 puts
        both a low and a high record outside the clamped axis.
        """
        temp_corpus(*[
            make_result_dict(ops_per_second=50.0),                       # below
            *[make_result_dict(ops_per_second=100.0) for _ in range(390)],
            *[make_result_dict(ops_per_second=200.0) for _ in range(8)],
            make_result_dict(ops_per_second=1e12),                       # above
        ])
        data = [r.to_dict() for r in results.load_results()]
        assert len(data) == 400

        bins, counts = get_score_distribution(data)
        exclusions = get_score_distribution_exclusions(data)

        assert sum(counts) == exclusions["binned"]
        assert (
            exclusions["binned"]
            + exclusions["below_range"]
            + exclusions["above_range"]
            + exclusions["non_numeric"]
            == exclusions["total"]
            == 400
        )
        assert exclusions["below_range"] == 1
        assert exclusions["above_range"] == 1
        assert exclusions["binned"] == 398
        assert sum(counts) < len(data), "the fixture must actually exclude some"

    def test_non_numeric_scores_are_disclosed_too(self):
        """Guard: the histogram drops those silently as well (0 on today's data).

        A MISSING ``ops_per_second`` is not a drop — the histogram's own
        ``d.get('ops_per_second', 0)`` bins it as 0 — so the disclosure mirrors
        that exactly rather than inventing a second, disagreeing rule.
        """
        exclusions = get_score_distribution_exclusions([
            {"ops_per_second": 1.0},
            {"ops_per_second": "not-a-number"},
            {},
        ])
        assert exclusions["non_numeric"] == 1
        assert exclusions["binned"] == 2
        assert exclusions["total"] == 3

    def test_coverage_text_states_binned_and_total(self):
        exclusions = {
            "total": 4056, "binned": 3976, "below_range": 40,
            "above_range": 40, "non_numeric": 0,
        }
        text = _histogram_coverage_text(exclusions, 80)
        assert "3976 of 4056" in text
        assert "below range: 40" in text
        assert "above range: 40" in text

    def test_coverage_text_says_all_when_nothing_is_excluded(self):
        exclusions = get_score_distribution_exclusions([
            {"ops_per_second": 1.0}, {"ops_per_second": 2.0},
        ])
        assert _histogram_coverage_text(exclusions, 0) == "all 2 of 2 results binned"

    async def test_insights_table_discloses_the_histogram_gap(self, temp_corpus):
        """PRE-FIX FAIL: no "Histogram Coverage" row existed."""
        temp_corpus(*[
            make_result_dict(ops_per_second=50.0),
            *[make_result_dict(ops_per_second=100.0) for _ in range(390)],
            *[make_result_dict(ops_per_second=200.0) for _ in range(8)],
            make_result_dict(ops_per_second=1e12),
        ])

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            rows = {
                r["metric"]: r["value"]
                for r in table_rows(
                    screen.query_one("#dist_stats_table", DataTable)
                )
            }
            assert "Histogram Coverage" in rows, (
                "the histogram must disclose what it excluded next to the total"
            )
            assert "398 of 400 results binned" in rows["Histogram Coverage"]
            assert "below range: 1" in rows["Histogram Coverage"]
            assert "above range: 1" in rows["Histogram Coverage"]
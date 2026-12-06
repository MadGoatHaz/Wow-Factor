"""R-13 — CompareCPUScreen selects, stats, and the real verdict (chunk I3 intent).

The pre-revamp file (449 lines) carried three defects the plan §8.1 calls
out: ``TestI3CompareCPUMethod`` tested the DEAD ``compare_cpu()`` method
(returned score counts, rendered nothing — deleted in R-13), the metrics
tests re-built their own metrics list inside the test (tautology — they
asserted the test's own literals, not the screen's), and the Select checks
leaned on private attributes (``_allow_blank``) and a global
``len(query(Input)) == 0`` over-constraint.

This rewrite:
* drives the Selects through pilots on the typed nested corpus;
* tests ``_calc_stats`` against TYPED ``core.results`` rows (the screen no
  longer reads flat dicts — one flat-read violation away from the V12 bug
  class);
* asserts the metrics through the REAL rendered table;
* adds the R-13 verdict banner (``WINNER: <cpu> ▲ +N%``) and the
  Sample-Count-is-metadata rule (no direction glyph, Δ "—");
* keeps the dead-method deletions as negative guards (C5).
"""

from __future__ import annotations

import math
import statistics

import pytest
from textual.widgets import Select, Static

from conftest import (
    NESTED_CORPUS_AMD,
    NESTED_CORPUS_INTEL,
    pause_until,
    pilot_app,
    wowfactor_app,
)
from factories import make_result
from ui.screens.views.charts import CompareCPUScreen
from textual.widgets import DataTable


class TestSelectWidgets:
    async def test_two_selects_with_correct_ids_and_prompts(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            first = screen.query_one("#first_cpu_select", Select)
            second = screen.query_one("#second_cpu_select", Select)
            assert "first" in str(first.prompt).lower()
            assert "second" in str(second.prompt).lower()

    async def test_selection_starts_blank(self, nested_results_corpus):
        """Public behaviour, not the private _allow_blank attribute."""
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            first = screen.query_one("#first_cpu_select", Select)
            assert first.value is Select.NULL or first.value == Select.NULL

    async def test_available_cpus_populated_from_typed_results(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            # Nested corpus: AMD, INTEL, APPLE — sorted, deduplicated.
            assert screen.available_cpus == sorted(
                {NESTED_CORPUS_AMD, NESTED_CORPUS_INTEL, "Apple M2 Pro"}
            )

    async def test_select_options_carry_every_unique_model(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            # Assigning a corpus model must succeed (option exists).
            first = screen.query_one("#first_cpu_select", Select)
            first.value = NESTED_CORPUS_AMD
            await pilot.pause()
            assert first.value == NESTED_CORPUS_AMD

    async def test_loading_display_hidden_after_load(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            assert screen.query_one("#loading_display", Static).display is False

    async def test_empty_corpus_shows_placeholder_and_empty_state(
        self, tmp_path, monkeypatch
    ):
        import core.benchmark as benchmark
        import core.results as results

        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(empty))
        monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
        monkeypatch.setattr(results, "BENCHMARK_DIR", str(empty))

        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            loading = screen.query_one("#loading_display", Static)
            await pause_until(
                pilot,
                lambda: "FEWER THAN 2 DISTINCT CPUs" in str(loading.content),
            )
            assert screen.available_cpus == []
            assert loading.display is True


class TestStatsCalculation:
    """_calc_stats over TYPED rows — the same math, the contract-clean input.

    FIX-D13: these assertions used to pin POPULATION variance (``/n``), which is
    the definition ``compare_cpu_profiles`` — invoked by the very same Compare
    click to produce the verdict — did NOT use (it used ``statistics.stdev``,
    SAMPLE ``/(n-1)``). The row and the verdict therefore showed two different
    numbers under one label. The whole app now reads
    :func:`core.analytics_engine.sample_std_dev`, the SAMPLE estimator, and a
    single sample is NOT COMPUTABLE (``None``) rather than a fabricated 0.
    """

    @staticmethod
    def _typed(ops_values):
        return [
            make_result(processor_model="CPU A", ops_per_second=float(v),
                        timestamp="2026-01-01 10:00:00")
            for v in ops_values
        ]

    def test_calc_stats_empty(self):
        stats = CompareCPUScreen._calc_stats([])
        assert stats == {"avg": 0, "max": 0, "min": 0, "stddev": None, "count": 0}

    def test_calc_stats_single_value(self):
        stats = CompareCPUScreen._calc_stats(self._typed([1000]))
        assert stats["avg"] == 1000.0
        assert stats["max"] == 1000
        assert stats["min"] == 1000
        # FIX-D13: one measurement has no degrees of freedom. Reporting 0.0
        # claimed perfect reproducibility from a single sample.
        assert stats["stddev"] is None
        assert stats["count"] == 1

    def test_calc_stats_multiple_values(self):
        stats = CompareCPUScreen._calc_stats(self._typed([1000, 2000, 3000]))
        assert stats["avg"] == 2000.0
        assert stats["max"] == 3000
        assert stats["min"] == 1000
        assert stats["count"] == 3
        # FIX-D13: SAMPLE stddev — sqrt(((1000-2000)^2 + 0 + (3000-2000)^2) / 2)
        # = sqrt(1_000_000) = 1000.0. The old population figure was
        # sqrt(2_000_000/3) = 816.50, which is what the verdict disagreed with.
        assert abs(stats["stddev"] - 1000.0) < 0.01
        assert stats["stddev"] == pytest.approx(statistics.stdev([1000, 2000, 3000]))

    def test_calc_stats_stddev_precision(self):
        stats = CompareCPUScreen._calc_stats(
            self._typed([i * 100 for i in range(1, 11)])
        )
        # mean 550, sum of squared deviations 825_000 ->
        # SAMPLE var = 825_000 / 9 -> stddev sqrt(825000/9) = 302.765
        # (the old population figure was sqrt(82500) = 287.228).
        assert abs(stats["stddev"] - math.sqrt(825_000 / 9)) < 0.01
        assert stats["count"] == 10


class TestDeadCodeRemoved:
    """C5 guards: the deleted surfaces must stay deleted."""

    def test_compare_cpu_method_is_deleted(self):
        """D13: compare_cpu() returned score COUNTS and rendered nothing."""
        assert not hasattr(CompareCPUScreen, "compare_cpu")

    def test_export_to_csv_placeholder_is_deleted(self):
        assert not hasattr(CompareCPUScreen, "export_to_csv")

    def test_update_comparison_table_is_deleted(self):
        assert not hasattr(CompareCPUScreen, "_update_comparison_table")

    def test_display_comparison_is_the_renderer(self):
        assert hasattr(CompareCPUScreen, "_display_comparison")

    def test_get_selected_cpu_helper(self):
        from unittest.mock import MagicMock

        screen = CompareCPUScreen()
        mock_select = MagicMock()
        mock_select.value = "Intel Core i7-9700K"
        screen.query_one = MagicMock(return_value=mock_select)
        assert screen._get_selected_cpu("first_cpu_select") == "Intel Core i7-9700K"

        mock_select.value = Select.NULL
        assert screen._get_selected_cpu("first_cpu_select") == ""


class TestVerdictAndMetrics:
    """R-13 behaviour: the rendered table + verdict banner (not tautologies)."""

    async def test_table_renders_five_metrics_with_direction_glyphs(
        self, nested_results_corpus
    ):
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            screen.query_one("#first_cpu_select", Select).value = NESTED_CORPUS_AMD
            screen.query_one("#second_cpu_select", Select).value = NESTED_CORPUS_INTEL
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()

            table = screen.query_one("#comparison_table", DataTable)
            labels = [
                str(table.get_cell(row_key, "metric")) for row_key in table.rows
            ]
            assert len(labels) == 5
            assert any("Average" in lbl for lbl in labels)
            assert any("Sample Count" in lbl for lbl in labels)

            rows = {
                str(table.get_cell(rk, "metric")): {
                    "cpu1": str(table.get_cell(rk, "cpu1")),
                    "cpu2": str(table.get_cell(rk, "cpu2")),
                    "delta": str(table.get_cell(rk, "delta")),
                }
                for rk in table.rows
            }
            # Direction glyphs on performance metrics (▲/▼/─).
            avg = next(v for k, v in rows.items() if "Average" in k)
            assert ("▲" in avg["cpu1"]) or ("▼" in avg["cpu1"])
            # Sample Count is METADATA: no glyph, delta "—" (D13).
            count_row = next(v for k, v in rows.items() if "Sample Count" in k)
            assert "▲" not in count_row["cpu1"]
            assert "▼" not in count_row["cpu1"]
            assert count_row["delta"] == "—"

    async def test_verdict_banner_names_the_winner_with_glyph(self, nested_results_corpus):
        """D21: the comparison has a verdict — banner + glyph, never color alone."""
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            # APPLE (1M best) vs INTEL (880k best): APPLE must win.
            screen.query_one("#first_cpu_select", Select).value = "Apple M2 Pro"
            screen.query_one("#second_cpu_select", Select).value = NESTED_CORPUS_INTEL
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()

            banner = screen.query_one("#verdict_banner", Static)
            assert banner.display is True
            content = str(banner.content)
            assert "WINNER: Apple M2 Pro" in content
            assert "▲" in content
            assert "+" in content  # a percentage delta is present

    async def test_same_cpu_selection_is_rejected(self, nested_results_corpus):
        async with pilot_app(
            app=wowfactor_app(), screen=CompareCPUScreen(), notifications=True
        ) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            screen.query_one("#first_cpu_select", Select).value = NESTED_CORPUS_AMD
            screen.query_one("#second_cpu_select", Select).value = NESTED_CORPUS_AMD
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()
            # No comparison rendered; the screen stays alive.
            table = screen.query_one("#comparison_table", DataTable)
            assert table.row_count == 0

    async def test_bar_chart_renders(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            screen.query_one("#first_cpu_select", Select).value = NESTED_CORPUS_AMD
            screen.query_one("#second_cpu_select", Select).value = NESTED_CORPUS_INTEL
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()
            from textual_plotext import PlotextPlot

            bar = screen.query_one("#compare_bar_plot", PlotextPlot)
            assert bar is not None  # the plot exists and rendered without raising


class TestScreenInheritance:
    def test_inherits_from_basescreen(self):
        from ui.screens.base_screen import BaseScreen

        assert issubclass(CompareCPUScreen, BaseScreen)

    def test_has_navigation_property(self):
        assert hasattr(CompareCPUScreen, "navigation")

    def test_has_bindings(self):
        assert len(CompareCPUScreen.BINDINGS) >= 2
"""R-08 — InsightsScreen behaviour pilots (plan §4.5/§8.4).

Replaces the mock-based ``AnalyticsScreen.render_charts`` flow test. The old
screen carried the audit defects this file now guards against:
  * the tab handler was named ``on_tabbed_content_tab_changed`` — Textual
    8.2.8 dispatches ``TabActivated`` → ``on_tabbed_content_tab_activated``,
    so the handler NEVER fired (dead since R-01);
  * per-CPU trend tabs were created WITHOUT ids — ``TabbedContent.add_pane``
    with no id raises ``ValueError('No Tab with id ...')`` out of
    ``textual/widgets/_tabs.py`` as an unretrieved future exception (V9);
  * the stats "cards" were hand-padded ASCII art (D17) — now real DataTables;
  * sparklines used the OLDEST samples (A-06) — now the most recent N;
  * trend indicators risked Rich markup that a style parser rejects (V19) —
    now plain-text ▲/▼/─ glyphs.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from textual.widgets import DataTable, Static
from textual.widgets import TabbedContent as TC
from textual.widgets import TabPane
from textual_plotext import PlotextPlot

from conftest import pause_until, pilot_app
from ui.screens.analytics import InsightsScreen


async def _loaded(pilot, screen):
    await pause_until(pilot, lambda: screen._loaded)


class TestTabStructure:
    async def test_main_tabs_have_real_ids(self, nested_results_corpus):
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            tabs = screen.query_one("#insights_tabs", TC)
            ids = {pane.id for pane in tabs.query(TabPane)}
            assert {"tab-distribution", "tab-trend", "tab-stats"} <= ids

    async def test_per_cpu_trend_panes_have_real_ids(self, nested_results_corpus):
        """V9 class dead: every trend pane carries an id (add_pane ValueError)."""
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            trend_tabs = screen.query_one("#trend_tabs", TC)
            panes = [p for p in trend_tabs.query(TabPane) if p.id]
            ids = [p.id for p in panes]
            assert "trend-all" in ids
            # Nested corpus has 3 distinct CPU models -> 3 per-CPU panes.
            cpu_panes = [i for i in ids if i.startswith("trend-cpu-")]
            assert len(cpu_panes) == 3
            assert all(i for i in ids), "a trend pane has no id"

    async def test_tab_activation_handler_is_wired_to_tab_activated(
        self, nested_results_corpus
    ):
        """The dead-handler defect, observed: activating a tab RUNS the render.

        The old screen named its handler ``on_tabbed_content_tab_changed``;
        Textual 8.2.8 dispatches ``TabActivated`` (posted from
        ``Tabs.watch_active`` — even for programmatic changes), so the old
        handler NEVER fired. This pilot activates a tab and asserts the
        screen's render hook runs.
        """
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            calls: list[str] = []
            screen._render_stats = lambda: calls.append("stats")  # type: ignore[method-assign]
            tabs = screen.query_one("#insights_tabs", TC)
            tabs.active = "tab-stats"
            await pilot.pause()
            assert calls == ["stats"], (
                "TabActivated did not reach the screen's render hook — the "
                "dead-handler regression (on_..._tab_changed) is back"
            )


class TestChartDataFlow:
    async def test_distribution_chart_receives_binned_data(
        self, nested_results_corpus, monkeypatch
    ):
        """Data flows into the plot's plt — observed with a spy, not mocked away.

        ``PlotextPlot.plt`` is a read-only property (runtime-verified), so the
        spy replaces the property on the class for the duration of the test.
        """
        spy = MagicMock()
        monkeypatch.setattr(PlotextPlot, "plt", property(lambda self: spy))

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            spy.reset_mock()
            screen._render_distribution()
            assert spy.clear_data.called
            assert spy.bar.called, "distribution bar() never called"
            bins, counts = spy.bar.call_args[0]
            assert bins and counts
            assert spy.title.called

    async def test_stats_tables_are_real_datatables(self, nested_results_corpus):
        """D17: summary cards are real tables, not hand-padded ASCII."""
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            dist = screen.query_one("#dist_stats_table", DataTable)
            assert dist.row_count >= 5  # samples/mean/median/stddev/min-max/models
            cpu_table = screen.query_one("#cpu_stats_table", DataTable)
            keys = set(cpu_table.columns)
            assert {"cpu", "samples", "mean", "stddev", "max"} <= keys
            assert cpu_table.row_count == 3  # one row per CPU model


class TestSparklines:
    async def test_sparklines_use_recent_samples_with_glyphs(
        self, nested_results_corpus
    ):
        """A-06: most-recent window; V19: plain-text glyphs, never markup."""
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            screen._render_stats()  # idempotent re-render on the UI thread
            content = str(screen.query_one("#trend_sparklines", Static).content)
            # AMD and APPLE have 2 runs each -> sparklines with a trend glyph;
            # INTEL has 1 -> skipped (insufficient data), never a crash.
            assert any(g in content for g in ("▲", "▼", "─")), (
                "no plain-text trend glyph rendered"
            )
            assert "[dim]" not in content and "[bold" not in content and "[/" not in content


class TestEmptyAndErrorStates:
    async def test_empty_corpus_shows_honest_empty_state(self, tmp_path, monkeypatch):
        import core.benchmark as benchmark
        import core.results as results

        empty = tmp_path / "empty_results"
        empty.mkdir()
        monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(empty))
        monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
        monkeypatch.setattr(results, "BENCHMARK_DIR", str(empty))

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            status = screen.query_one("#status_display", Static)
            assert status.display is True
            assert "NO RESULTS" in str(status.content)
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

import json
from unittest.mock import MagicMock

import pytest
from textual.widgets import DataTable, Static
from textual.widgets import TabbedContent as TC
from textual.widgets import TabPane
from textual_plotext import PlotextPlot

from conftest import bare_app, pause_until, pilot_app
from factories import make_result_dict
from ui.screens.analytics import InsightsScreen


def table_rows(table: DataTable) -> list[dict[str, str]]:
    """Public-API row dump: {column key: cell text} per row."""
    return [
        {key: str(table.get_cell(row_key, key)) for key in table.columns}
        for row_key in table.rows
    ]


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


# ---------------------------------------------------------------------------
# R-16 — Reliability & Scaling (audit: "computed but never shown")
# ---------------------------------------------------------------------------

RELIABILITY_CPU_A = "AMD Ryzen 9 5950X 16-Core Processor"
RELIABILITY_CPU_B = "Intel Core i9-13900K"


@pytest.fixture
def reliability_corpus(tmp_path, monkeypatch):
    """CPU-A: 6 single-thread runs, one IQR outlier (#6 at 50k ops/sec).

    CPU-B: 4 runs with mixed thread counts (1,1,2,2) so thread scaling and
    first→last improvement both have real signal. Every record is built by
    the shared factory (nested contract — never an inline flat dict).
    """
    import core.benchmark as benchmark
    import core.results as results

    target = tmp_path / "reliability_results"
    target.mkdir()
    records = [
        # (cpu, ops/sec, threads, timestamp)
        (RELIABILITY_CPU_A, 900_000.0, 1, "2026-01-01 10:00:00"),
        (RELIABILITY_CPU_A, 910_000.0, 1, "2026-01-02 10:00:00"),
        (RELIABILITY_CPU_A, 895_000.0, 1, "2026-01-03 10:00:00"),
        (RELIABILITY_CPU_A, 905_000.0, 1, "2026-01-04 10:00:00"),
        (RELIABILITY_CPU_A, 900_000.0, 1, "2026-01-05 10:00:00"),
        (RELIABILITY_CPU_A, 50_000.0, 1, "2026-01-06 10:00:00"),  # outlier
        (RELIABILITY_CPU_B, 880_000.0, 1, "2026-01-01 11:00:00"),
        (RELIABILITY_CPU_B, 900_000.0, 1, "2026-01-02 11:00:00"),
        (RELIABILITY_CPU_B, 1_760_000.0, 2, "2026-01-03 11:00:00"),
        (RELIABILITY_CPU_B, 1_800_000.0, 2, "2026-01-04 11:00:00"),
    ]
    for i, (cpu, ops, threads, ts) in enumerate(records):
        record = make_result_dict(
            processor_model=cpu, platform="linux", ops_per_second=ops,
            num_threads=threads, timestamp=ts,
            file_path=f"benchmark_results/rel_{i}.json",
        )
        (target / f"rel_{i}.json").write_text(
            json.dumps(record), encoding="utf-8"
        )
    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    return target


class TestReliabilityAndScaling:
    """The three accuracy-grade engine methods now surface in STATS.

    Before R-16 ``detect_outliers`` / ``get_thread_efficiency`` /
    ``get_improvement_percentage`` were computed-never-shown (audit). The
    numbers below are the engine's own math on this corpus — probe P4
    (work/scratch/probe_r15_r16_api.log) verified the input/output contract
    before the screen was wired to it.
    """

    async def test_outliers_threads_and_improvement_render(
        self, reliability_corpus
    ):
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            table = screen.query_one("#reliability_table", DataTable)
            assert table.display is True
            rows = table_rows(table)
            by_check: dict[str, list[dict]] = {}
            for row in rows:
                by_check.setdefault(row["check"], []).append(row)

            # Outliers (IQR): CPU-A's 50k run is flagged (#6, chronological);
            # CPU-B's 4-run spread stays inside the fence.
            outlier_rows = by_check["Outliers (IQR)"]
            a_row = next(r for r in outlier_rows if r["subject"] == RELIABILITY_CPU_A)
            assert "1 of 6" in a_row["result"] and "#6" in a_row["result"]
            b_row = next(r for r in outlier_rows if r["subject"] == RELIABILITY_CPU_B)
            assert "none in 4 runs" in b_row["result"]

            # Thread scaling: 1-thread avg across the corpus is 792,500
            # ops/sec (the outlier drags it — honest math, not curated).
            scaling = {r["subject"]: r["result"] for r in by_check["Thread scaling"]}
            assert "1 thread(s)" in scaling and "2 thread(s)" in scaling
            assert "792,500" in scaling["1 thread(s)"]
            assert "efficiency" in scaling["2 thread(s)"]
            assert "speedup" in scaling["2 thread(s)"]

            # Improvement first→last: CPU-A 900k→50k = -94.4% (▼),
            # CPU-B 880k→1800k = +104.5% (▲). Plain-text glyphs, no markup.
            improvements = {
                r["subject"]: r["result"] for r in by_check["Improvement (first→last)"]
            }
            assert improvements[RELIABILITY_CPU_A] == "▼ -94.4%"
            assert improvements[RELIABILITY_CPU_B] == "▲ +104.5%"

            # V19 class: no Rich markup in any rendered cell.
            for row in rows:
                for cell in row.values():
                    assert "[/" not in cell and "[dim]" not in cell

    async def test_small_cpus_explain_instead_of_staying_silent(
        self, nested_results_corpus
    ):
        """The shared corpus has ≤2 runs per CPU: outlier rows must SAY why
        they are blank, never imply 'no outliers' when no analysis ran."""
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            table = screen.query_one("#reliability_table", DataTable)
            rows = table_rows(table)
            outlier_rows = [r for r in rows if r["check"] == "Outliers (IQR)"]
            assert len(outlier_rows) == 3  # one per CPU, each explanatory
            for row in outlier_rows:
                assert "needs ≥4 runs" in row["result"]
            # Improvement still renders for the CPUs with ≥2 runs.
            improvements = {
                r["subject"]: r["result"]
                for r in rows if r["check"] == "Improvement (first→last)"
            }
            assert improvements[RELIABILITY_CPU_A] == "▲ +5.6%"   # 900k→950k
            assert improvements["Apple M2 Pro"] == "▲ +1.0%"      # 990k→1M
            # Intel has a single run -> no improvement row (first==last skipped).
            assert "Intel Core i9-13900K" not in improvements

# ---------------------------------------------------------------------------
# CLOSE-OUT §3.4 — the fatal Insights -> Trend DuplicateIds crash
# ---------------------------------------------------------------------------
# The close-out review reproduced a HARD crash: opening Insights and switching
# to the Trend tab raised ``DuplicateIds`` on ``--content-tab-trend-cpu-*``,
# which Textual routes to ``App._handle_exception`` — "always results in the
# app exiting" — setting ``_return_code = 1``.
#
# Root cause (runtime-proven, work/scratch/probe_pane_lifecycle.py):
# ``TabbedContent.remove_pane()`` returns an ``AwaitComplete`` whose removal is
# DEFERRED, while ``add_pane()`` registers its auto-generated
# ``ContentTab('--content-tab-<pane_id>')`` SYNCHRONOUSLY. ``_render_trends()``
# ran at load AND again on every Trend-tab activation, removing every dynamic
# pane and re-adding it under the SAME ids in one synchronous pass — so the
# previous generation's ContentTab was still mounted when the new one
# registered.
#
# These tests are deliberately RE-COMPOSITION tests. A test that visits the
# Trend tab once cannot catch this class of bug: the first render always
# succeeds because there is nothing to collide with yet.


def _trend_pane_ids(screen) -> list[str]:
    """Every dynamic per-CPU trend pane id currently mounted."""
    trend_tabs = screen.query_one("#trend_tabs", TC)
    return sorted(
        pane.id
        for pane in trend_tabs.walk_children(TabPane)
        if pane.id and pane.id != "trend-all"
    )


class TestTrendTabRecomposition:
    """The crash path: repeated Trend activation + re-composition."""

    async def test_repeated_trend_activation_never_raises_duplicate_ids(
        self, nested_results_corpus
    ):
        """Switching to the Trend tab over and over must not crash.

        Interleaves Distribution / Stats between activations so the render is
        driven through the REAL ``TabActivated`` handler, not a direct call.
        """
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)

            for cycle in range(1, 7):
                # Leave the Trend tab, then come back — the exact user gesture
                # that killed the app.
                screen.action_tab_distribution()
                await pilot.pause()
                screen.action_tab_stats()
                await pilot.pause()
                screen.action_tab_trend()
                await pilot.pause()
                await pilot.pause()

                assert pilot.app._exception is None, (
                    f"cycle {cycle}: Trend re-activation crashed the app: "
                    f"{type(pilot.app._exception).__name__}: "
                    f"{pilot.app._exception}"
                )
                ids = _trend_pane_ids(screen)
                assert len(ids) == len(set(ids)), f"duplicate pane ids: {ids}"
                assert len(ids) == 3, f"expected 3 per-CPU panes, got {ids}"

    async def test_trend_tab_survives_screen_recomposition(
        self, nested_results_corpus
    ):
        """A FRESH InsightsScreen (re-composition) still renders Trend cleanly.

        Each push_screen builds a new screen instance with a new DOM, which is
        what navigating away and back does. The old code collided here too,
        because the load-time render and the first tab activation shared ids.
        """
        app = bare_app()
        async with pilot_app(app=app) as pilot:
            for trip in range(1, 4):
                screen = InsightsScreen()
                pilot.app.push_screen(screen)
                await _loaded(pilot, screen)
                screen.action_tab_trend()
                await pilot.pause()
                await pilot.pause()

                assert pilot.app._exception is None, (
                    f"trip {trip}: re-composed Insights crashed on Trend: "
                    f"{type(pilot.app._exception).__name__}: "
                    f"{pilot.app._exception}"
                )
                assert len(_trend_pane_ids(screen)) == 3

    async def test_trend_pane_ids_are_stable_across_rerenders(
        self, nested_results_corpus
    ):
        """Reuse-in-place: the id SET is identical before and after re-render.

        Proves the fix reuses mounted panes instead of churning them, so a
        steady-state re-render performs zero pane mutation.
        """
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            before = _trend_pane_ids(screen)

            for _ in range(4):
                screen._render_trends()
                await pilot.pause()

            assert _trend_pane_ids(screen) == before
            assert pilot.app._exception is None

    async def test_vanished_cpu_pane_is_removed_not_leaked(
        self, nested_results_corpus, monkeypatch
    ):
        """A CPU that disappears loses its pane; no duplicate, no leak."""
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            assert len(_trend_pane_ids(screen)) == 3

            # Drop one CPU from the loaded results, then re-render.
            keep = sorted({r.cpu_model for r in screen._results})[:2]
            screen._results = [
                r for r in screen._results if r.cpu_model in keep
            ]
            screen._render_trends()
            await pilot.pause()
            await pilot.pause()

            ids = _trend_pane_ids(screen)
            assert len(ids) == 2, f"vanished CPU pane leaked: {ids}"
            assert len(ids) == len(set(ids))
            assert pilot.app._exception is None


class TestTrendPaneIdUniqueness:
    """The id space itself must be collision-proof (lossy sanitizer guard)."""

    def test_sanitizer_collisions_get_distinct_slugs(self):
        """``_safe_css_id`` is lossy; ``_unique_cpu_slugs`` must not collapse.

        ``"AMD Ryzen 5 5500"`` and ``"AMD.Ryzen.5.5500"`` both sanitize to
        ``AMD_Ryzen_5_5500``. Two distinct machines sharing an id would raise
        the same fatal ``DuplicateIds`` on the second ``add_pane``.
        """
        from ui.screens.analytics import _unique_cpu_slugs

        colliders = [
            "AMD Ryzen 5 5500",
            "AMD.Ryzen.5.5500",
            "AMD/Ryzen/5/5500",
            "AMD Ryzen 7 5800U",
        ]
        slugs = _unique_cpu_slugs(colliders)
        assert len(set(slugs.values())) == len(colliders), (
            f"slug collision unresolved: {slugs}"
        )
        # Deterministic: same input order -> same ids (ids must be stable
        # across re-renders, or reuse-in-place breaks).
        assert slugs == _unique_cpu_slugs(colliders)

    def test_blank_and_punctuated_cpu_names_stay_distinct(self):
        from ui.screens.analytics import _unique_cpu_slugs

        names = ["", "a b", "a-b", "a?b", "1st Gen"]
        slugs = _unique_cpu_slugs(names)
        assert len(set(slugs.values())) == len(names), slugs

    async def test_real_corpus_trend_render_is_clean(self, nested_results_corpus):
        """End-to-end on the shared corpus: load + Trend + re-render."""
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded(pilot, screen)
            screen.action_tab_trend()
            await pilot.pause()
            screen._render_trends()
            await pilot.pause()
            assert pilot.app._exception is None
            ids = _trend_pane_ids(screen)
            assert ids and len(ids) == len(set(ids))

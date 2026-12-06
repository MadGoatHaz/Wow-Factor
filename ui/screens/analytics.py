"""InsightsScreen — distribution, trend, and stats in ONE screen (R-08, plan §4.5).

Merges the near-duplicate ``AnalyticsScreen`` and ``TrendsChartScreen`` (same
worker, same bindings, same TabbedContent + PlotextPlot pattern) into a single
screen with explicitly ID'd tabs — this kills audit D22 (the Trends screen was
a copy of Analytics with one chart) and D12/V9 (tabs created without ids
raised ``ValueError('No Tab with id ...')`` out of ``textual/widgets/_tabs.py``
as an unretrieved future exception).

Fixes landed here:
  * every ``TabPane`` gets a real ``id`` (the ``_tabs.py`` ValueError class);
  * the dead ``on_tabbed_content_tab_changed`` handler is replaced by the real
    ``on_tabbed_content_tab_activated`` (Textual 8.2.8 dispatches
    ``TabActivated`` -> ``on_tabbed_content_tab_activated``; the old name never
    fired — tracked since R-01);
  * D17: summary cards are real ``DataTable``s, not hand-padded ASCII boxes;
  * A-06: sparklines use the MOST RECENT samples, not the oldest;
  * trend indicators are plain-text ▲/▼/─ glyphs — never Rich markup that a
    style parser would reject (V19 / the ``[neon-green-rank]`` bug class);
  * the hand-rolled ``json.dump`` report to the CWD is deleted; reports go
    through ``AnalyticsExporter`` into ``data/exports/`` (R-07/R-08);
  * R-16 (audit "computed but never shown"): the STATS tab now surfaces the
    accuracy-grade engine analytics no screen consumed — ``detect_outliers``
    (IQR), ``get_thread_efficiency``, ``get_improvement_percentage`` — as a
    real ``DataTable`` (plan §4.5: wire the engine methods into Insights);
  * R-05: the disk read runs on a threaded worker with an inline skeleton.

Data contract: charts read typed ``core.results`` accessors; statistics come
from ``AnalyticsEngine``'s PUBLIC methods (the old screen poked the private
``_scores_cache`` — gone).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Dict, List

from textual import on
from textual.app import ComposeResult
from textual.containers import Container, Horizontal
from textual.widgets import Button, DataTable, Footer, Static
from textual.widgets import TabbedContent, TabPane
from textual_plotext import PlotextPlot

from core.analytics_engine import AnalyticsEngine
from core.benchmark import get_score_distribution
from core.exporters import EXPORT_DIR
from core.results import BenchmarkResult, group_by_cpu, load_results

from ui.shared import app_gradient_ramp, colorize_text_gradient, WowFactorHeader

from .base_screen import BaseScreen

logger = logging.getLogger(__name__)

#: Sparkline window: the MOST RECENT N samples (A-06 — the old code sparklined
#: the oldest samples).
SPARKLINE_WINDOW = 20

#: Plain-text trend glyphs (never Rich markup — V19).
TREND_GLYPHS = {"improving": "▲", "degrading": "▼", "stable": "─"}


def convert_timestamp_to_unix(timestamp_str: str) -> float:
    """Convert 'YYYY-MM-DD HH:MM:SS' to a Unix timestamp; 0.0 when malformed."""
    if not timestamp_str:
        return 0.0
    try:
        dt = datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M:%S")
        return dt.timestamp()
    except ValueError:
        return 0.0


def _safe_css_id(name: str) -> str:
    """Sanitize a CPU model into a valid CSS identifier (idempotent, prefixed)."""
    sanitized = re.sub(r"[^a-zA-Z0-9_-]", "_", name)
    if sanitized and sanitized[0].isdigit():
        sanitized = "_" + sanitized
    return sanitized or "unnamed"


class InsightsScreen(BaseScreen):
    """Distribution | Trend | Stats — one screen, ID'd tabs, typed data."""

    BINDINGS = [
        ("1", "tab_distribution", "Distribution tab"),
        ("2", "tab_trend", "Trend tab"),
        ("3", "tab_stats", "Stats tab"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._results: List[BenchmarkResult] = []
        self._loaded = False

    # ------------------------------------------------------------------ UI

    def compose(self) -> ComposeResult:
        with Container(classes="analytics-container"):
            yield WowFactorHeader(id="app-header")
            yield Static(
                colorize_text_gradient("INSIGHTS", app_gradient_ramp(self.app)),
                classes="title compact-header",
            )
            yield Static("SCANNING RESULTS…", id="status_display")
            with TabbedContent(id="insights_tabs"):
                with TabPane("Distribution", id="tab-distribution"):
                    yield PlotextPlot(id="dist_plot")
                    yield DataTable(id="dist_stats_table", zebra_stripes=True)
                with TabPane("Trend", id="tab-trend"):
                    # Nested tabs: one pane per CPU, EVERY pane with a real id
                    # (the V9 ValueError class). The "All CPUs" pane is static.
                    with TabbedContent(id="trend_tabs"):
                        with TabPane("All CPUs", id="trend-all"):
                            yield PlotextPlot(id="trend-all-plot")
                with TabPane("Stats", id="tab-stats"):
                    yield Static("CPU Model Statistics", classes="section-title")
                    yield DataTable(id="cpu_stats_table", zebra_stripes=True)
                    yield Static("Performance Trends", classes="section-title")
                    yield Static("", id="trend_sparklines")
                    # R-16 (audit "computed but never shown"): the three
                    # accuracy-grade AnalyticsEngine methods that were dead
                    # weight — outlier detection (IQR), thread-scaling
                    # efficiency, and first→last improvement per CPU — now
                    # surface here as a real DataTable (plan §4.5: wire the
                    # engine methods into Insights).
                    yield Static("Reliability & Scaling", classes="section-title")
                    yield DataTable(id="reliability_table", zebra_stripes=True)
            with Horizontal(classes="action-buttons compact-button"):
                yield Button(
                    "Export Report", id="export_report_btn", variant="primary"
                )
                yield Button("Back", id="back_to_main_menu", variant="default")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("INSIGHTS")
        self.query_one("#dist_stats_table", DataTable).display = False
        self.query_one("#cpu_stats_table", DataTable).display = False
        self.query_one("#reliability_table", DataTable).display = False
        # R-05: threaded worker + inline skeleton; no UI-thread scan, no overlay.
        self.run_worker(
            self._load_worker, thread=True, group="data_loading", exclusive=True
        )

    # ------------------------------------------------------------- loading

    def _load_worker(self) -> None:
        try:
            results = load_results()
        except Exception as exc:  # surfaced, never swallowed
            logger.error("Error loading insights data: %s", exc)
            self.app.call_from_thread(self._render_error, str(exc))
            return
        self.app.call_from_thread(self._render_loaded, results)

    def _render_loaded(self, results: List[BenchmarkResult]) -> None:
        self._loaded = True
        self._results = results
        status = self.query_one("#status_display", Static)
        if not results:
            status.update("NO RESULTS — run a benchmark first")
            status.display = True
            self._render_empty_charts()
            return
        status.display = False
        self._render_distribution()
        self._render_trends()
        self._render_stats()

    def _render_error(self, message: str) -> None:
        status = self.query_one("#status_display", Static)
        status.update(f"✘ Could not load insights — {message}")
        status.display = True

    def _render_empty_charts(self) -> None:
        for plot_id in ("dist_plot", "trend-all-plot"):
            try:
                plot = self.query_one(f"#{plot_id}", PlotextPlot)
            except Exception:
                continue
            plot.plt.clear_data()
            plot.plt.title("No Data Available")
            plot.refresh()

    # ---------------------------------------------------------- tabs (live)

    @on(TabbedContent.TabActivated, "#insights_tabs")
    def _on_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        """The REAL handler name (the old ``..._tab_changed`` never fired)."""
        event.stop()
        if not self._loaded:
            return
        active = self.query_one("#insights_tabs", TabbedContent).active
        if active == "tab-distribution":
            self._render_distribution()
        elif active == "tab-trend":
            self._render_trends()
        elif active == "tab-stats":
            self._render_stats()

    def action_tab_distribution(self) -> None:
        self.query_one("#insights_tabs", TabbedContent).active = "tab-distribution"

    def action_tab_trend(self) -> None:
        self.query_one("#insights_tabs", TabbedContent).active = "tab-trend"

    def action_tab_stats(self) -> None:
        self.query_one("#insights_tabs", TabbedContent).active = "tab-stats"

    # -------------------------------------------------------- DISTRIBUTION

    def _render_distribution(self) -> None:
        plot = self.query_one("#dist_plot", PlotextPlot)
        plot.plt.clear_data()
        bins, counts = get_score_distribution(
            [r.to_dict() for r in self._results]
        )
        if bins:
            plot.plt.bar(bins, counts)
            plot.plt.title("Score Distribution")
            plot.plt.xlabel("Score Range")
            plot.plt.ylabel("Count")
        else:
            plot.plt.title("No Data Available")
        plot.refresh()

        # D17: overall statistics as a REAL table, not ASCII art.
        engine = AnalyticsEngine()
        overall = engine.get_overall_statistics()
        table = self.query_one("#dist_stats_table", DataTable)
        table.clear(columns=True)
        table.add_column("Metric", key="metric")
        table.add_column("Value", key="value")
        if "error" in overall:
            table.add_row("Status", overall["error"])
        else:
            rows = (
                ("Total Samples", str(overall.get("total_samples", 0))),
                ("Mean Ops/Sec", f"{overall.get('overall_mean_ops', 0):,.2f}"),
                ("Median Ops/Sec", f"{overall.get('overall_median_ops', 0):,.2f}"),
                ("Std Dev", f"{overall.get('overall_std_dev', 0):,.2f}"),
                ("Min / Max", f"{overall.get('overall_min_ops', 0):,.0f} / "
                              f"{overall.get('overall_max_ops', 0):,.0f}"),
                ("CPU Models", str(overall.get("cpu_model_count", 0))),
                ("Platforms", str(overall.get("platform_count", 0))),
            )
            for label, value in rows:
                table.add_row(label, value)
        table.display = True

    # -------------------------------------------------------------- TREND

    def _render_trends(self) -> None:
        """Per-CPU line charts; every pane has a real id (V9 class killed)."""
        by_cpu: Dict[str, List[BenchmarkResult]] = group_by_cpu(self._results)
        for cpu_model in by_cpu:
            by_cpu[cpu_model].sort(key=lambda r: r.when)

        # (Re)build the nested trend tabs: drop dynamic panes, re-add fresh.
        trend_tabs = self.query_one("#trend_tabs", TabbedContent)
        for pane_id in [
            child.id
            for child in trend_tabs.walk_children(TabPane)
            if child.id and child.id != "trend-all"
        ]:
            trend_tabs.remove_pane(pane_id)

        # All-CPU combined chart.
        all_plot = self.query_one("#trend-all-plot", PlotextPlot)
        all_plot.plt.clear_data()
        points = sorted(
            (
                (convert_timestamp_to_unix(r.timestamp), r.ops_per_second)
                for cpu_results in by_cpu.values()
                for r in cpu_results
            ),
            key=lambda pair: pair[0],
        )
        if points:
            xs, ys = zip(*points)
            all_plot.plt.plot(list(xs), list(ys), color="cyan", marker="dot")
            all_plot.plt.title("All Benchmark Runs Over Time")
            all_plot.plt.xlabel("Timestamp")
            all_plot.plt.ylabel("Score (Ops/Second)")
            all_plot.plt.grid(True)
        else:
            all_plot.plt.title("No Data Available")
        all_plot.refresh()

        # One pane per CPU (skipping empty groups), each with a real id.
        for cpu_model, cpu_results in by_cpu.items():
            if not cpu_results:
                continue
            pane_id = f"trend-cpu-{_safe_css_id(cpu_model)}"
            plot_id = f"trend-plot-{_safe_css_id(cpu_model)}"
            plot = PlotextPlot(id=plot_id)
            plot.plt.clear_data()
            xs = [convert_timestamp_to_unix(r.timestamp) for r in cpu_results]
            ys = [r.ops_per_second for r in cpu_results]
            plot.plt.plot(xs, ys, color="magenta", marker="dot")
            plot.plt.title(f"{cpu_model[:40]} — Score Over Time")
            plot.plt.xlabel("Timestamp")
            plot.plt.ylabel("Score (Ops/Second)")
            trend_tabs.add_pane(TabPane(cpu_model[:50], plot, id=pane_id))
        trend_tabs.refresh()

    # --------------------------------------------------------------- STATS

    def _render_stats(self) -> None:
        """Per-CPU stats table (real DataTable) + most-recent sparklines."""
        engine = AnalyticsEngine()
        cpu_stats = engine.get_stats_per_cpu_model()

        table = self.query_one("#cpu_stats_table", DataTable)
        table.clear(columns=True)
        table.add_column("CPU Model", key="cpu")
        table.add_column("Samples", key="samples")
        table.add_column("Mean", key="mean")
        table.add_column("Median", key="median")
        table.add_column("Std Dev", key="stddev")
        table.add_column("Min", key="min")
        table.add_column("Max", key="max")
        table.add_column("Duration Mean", key="duration")
        for cpu_model, stats in cpu_stats.items():
            ops = stats.get("ops_per_second", {})
            durations = stats.get("duration_seconds", {})
            table.add_row(
                cpu_model,
                str(stats.get("sample_count", 0)),
                f"{ops.get('mean', 0):,.1f}",
                f"{ops.get('median', 0):,.1f}",
                f"{ops.get('std_dev', 0):,.1f}",
                f"{ops.get('min', 0):,.0f}",
                f"{ops.get('max', 0):,.0f}",
                f"{durations.get('mean', 0):.2f}s",
            )
        table.display = True

        # Sparklines: MOST RECENT samples (A-06), plain-text glyphs (V19 class).
        by_cpu_chrono: Dict[str, List[BenchmarkResult]] = group_by_cpu(self._results)
        spark_lines: List[str] = []
        for cpu_model, cpu_results in by_cpu_chrono.items():
            cpu_results.sort(key=lambda r: r.when)
            recent = [r.ops_per_second for r in cpu_results[-SPARKLINE_WINDOW:]]
            if len(recent) < 2:
                continue
            trend_info = engine.detect_trends(recent)
            sparkline = engine.get_trend_visualization(recent)
            direction = trend_info.get("trend", "stable")
            glyph = TREND_GLYPHS.get(direction, "─")
            spark_lines.append(
                f"{cpu_model}\n"
                f"  {sparkline}\n"
                f"  {glyph} {direction.upper()} "
                f"({trend_info.get('change_rate', 0.0):+.1f}% change, "
                f"last {len(recent)} runs)"
            )
        spark_widget = self.query_one("#trend_sparklines", Static)
        spark_widget.update(
            "\n".join(spark_lines) if spark_lines
            else "Insufficient data for trend analysis (need ≥2 runs per CPU)"
        )

        # R-16 (audit "computed but never shown"): surface the accuracy-grade
        # engine analytics that no screen consumed — outlier detection (IQR),
        # thread-scaling efficiency, first→last improvement per CPU. All three
        # read the nested typed dicts (BenchmarkResult.to_dict); probe P4
        # (work/scratch/probe_r15_r16_api.log) verified the engine's input
        # contract before use. Plain-text glyphs only — never Rich markup (V19).
        reliability = self.query_one("#reliability_table", DataTable)
        reliability.clear(columns=True)
        reliability.add_column("Check", key="check")
        reliability.add_column("Subject", key="subject")
        reliability.add_column("Result", key="result")

        # Outlier runs per CPU (engine.detect_outliers — needs ≥4 samples).
        # CPUs below the sample floor get an explanatory row, never silence
        # (§7.2: the table must not imply "no outliers" when it couldn't look).
        for cpu_model, cpu_results in sorted(by_cpu_chrono.items()):
            cpu_raw = [r.to_dict() for r in cpu_results]
            if len(cpu_raw) < 4:
                reliability.add_row(
                    "Outliers (IQR)", cpu_model,
                    f"needs ≥4 runs (has {len(cpu_raw)})",
                )
                continue
            flagged = engine.detect_outliers(cpu_raw)
            if flagged:
                runs = ", ".join(f"#{i + 1}" for i in flagged)
                reliability.add_row(
                    "Outliers (IQR)", cpu_model,
                    f"⚠ {len(flagged)} of {len(cpu_raw)} runs flagged ({runs})",
                )
            else:
                reliability.add_row(
                    "Outliers (IQR)", cpu_model,
                    f"✔ none in {len(cpu_raw)} runs",
                )

        # Thread scaling (engine.get_thread_efficiency).
        efficiency = engine.get_thread_efficiency(
            [r.to_dict() for r in self._results]
        )
        for threads in sorted(efficiency):
            info = efficiency[threads]
            reliability.add_row(
                "Thread scaling", f"{threads} thread(s)",
                f"{info['efficiency_pct']:.1f}% efficiency · "
                f"{info['speedup']:.2f}x speedup · "
                f"avg {info['avg_ops']:,.0f} ops/sec",
            )

        # First→last improvement per CPU (engine.get_improvement_percentage).
        improvements = engine.get_improvement_percentage(
            [r.to_dict() for r in self._results]
        )
        for cpu_model, pct in sorted(improvements.items()):
            glyph = "▲" if pct > 0 else ("▼" if pct < 0 else "─")
            reliability.add_row(
                "Improvement (first→last)", cpu_model, f"{glyph} {pct:+.1f}%",
            )

        if reliability.row_count == 0:
            reliability.add_row(
                "—", "—",
                "Not enough data — outlier analysis needs ≥4 runs per CPU",
            )
        reliability.display = True

    # -------------------------------------------------------------- export

    @on(Button.Pressed, "#export_report_btn")
    def _handle_export_report(self, event: Button.Pressed) -> None:
        event.stop()
        if not self._loaded or not self._results:
            self.app.notify(
                "No benchmark data available for reporting.", severity="warning"
            )
            return
        button = self.query_one("#export_report_btn", Button)
        button.disabled = True
        button.label = "EXPORTING…"
        # Keep a reference so the callback can restore the button. Assigned
        # BEFORE the worker starts (the callback runs via call_from_thread on
        # the UI thread after this handler returns).
        self._export_button = button
        self.run_worker(
            self._export_report_worker, thread=True, group="export", exclusive=True
        )

    def _export_report_worker(self) -> None:
        """The hand-rolled json.dump-to-CWD is gone; AnalyticsExporter rules."""
        import os
        from datetime import timezone

        from core import exporters as exporters_module
        from core.exporters import AnalyticsExporter

        try:
            engine = AnalyticsEngine()
            report = engine.generate_summary_report()
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            # CALL-time read of the module attribute (a module-level
            # ``from ... import EXPORT_DIR`` would freeze the import-time
            # value and defeat redirection in tests).
            export_dir = exporters_module.EXPORT_DIR
            os.makedirs(export_dir, exist_ok=True)
            path = os.path.join(export_dir, f"insights_report_{stamp}.json")
            AnalyticsExporter.export_analytics_report(report, path)
        except Exception as exc:  # real error text, never silence
            self.app.call_from_thread(self._export_report_done, None, str(exc))
            return
        self.app.call_from_thread(self._export_report_done, path, None)

    def _export_report_done(self, path: str | None, error: str | None) -> None:
        button = getattr(self, "_export_button", None)
        if button is not None:
            button.disabled = False
            button.label = "Export Report"
        if path is not None:
            self.app.notify(f"Report exported to {path}", severity="success", timeout=10)
        else:
            self.app.notify(f"Report export failed: {error}", severity="error", timeout=10)

    # --------------------------------------------------------------- misc

    @on(Button.Pressed, "#back_to_main_menu")
    def _handle_back(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_go_back()
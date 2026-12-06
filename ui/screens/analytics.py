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
  * R-05: the disk read runs on a threaded worker with an inline skeleton;
  * R-18 (score-version honesty): NOTHING mixes the v1 (legacy) and v2
    (current) score scales. The distribution histogram and overall stats are
    scoped to the current scale (with an explicit exclusion row when the
    corpus mixes); trend charts draw one color-coded series PER SCALE so a
    v1->v2 transition reads as a scale change, never a 1x-6x jump; sparklines,
    the per-CPU stats table, and the reliability table are split per scale
    (a Scale column / per-version labels); the exported report carries a
    ``score_scale`` block naming what was excluded.

Data contract: charts read typed ``core.results`` accessors; statistics come
from ``AnalyticsEngine``'s PUBLIC methods (the old screen poked the private
``_scores_cache`` — gone).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Dict, List

from textual import on
from textual.app import ComposeResult
from textual.containers import Container, Horizontal
from textual.widgets import Button, DataTable, Footer, Static
from textual.widgets import TabbedContent, TabPane
from textual_plotext import PlotextPlot

from core.analytics_engine import (
    AnalyticsEngine,
    NOT_COMPUTABLE_MARK,
    format_std_dev,
)
from core.benchmark import (
    get_score_distribution,
    get_score_distribution_exclusions,
)
from core.exporters import EXPORT_DIR
from core.results import (
    BenchmarkResult,
    group_by_cpu,
    load_results,
    schema_version_label,
)
from core.validation import _get_max_threads

from ui.shared import app_gradient_ramp, colorize_text_gradient, WowFactorHeader

from .base_screen import BaseScreen

logger = logging.getLogger(__name__)

#: Sparkline window: the MOST RECENT N samples (A-06 — the old code sparklined
#: the oldest samples).
SPARKLINE_WINDOW = 20

#: Plain-text trend glyphs (never Rich markup — V19).
TREND_GLYPHS = {"improving": "▲", "degrading": "▼", "stable": "─"}

#: R-18: per-scale trend-series colors (plotext color names). The current scale
#: (v2) leads with cyan; legacy v1 is magenta — two visually distinct lines so
#: a v1->v2 transition reads as a SCALE CHANGE, never a 1x-6x performance jump.
SCALE_COLORS = {2: "cyan", 1: "magenta"}
_SCALE_FALLBACK_COLOR = "yellow"

#: R-18: the mixed-corpus warning shown on the screen header strip.
MIXED_SCALE_NOTE = (
    "⚠ MIXED SCORE SCALES — this corpus carries BOTH v1 (legacy) and v2 "
    "(current) results. They are NOT comparable (R-17 denominator fix): "
    "statistics are scoped to the current scale, trend lines are separated by "
    "scale, and per-CPU tables are split per scale."
)


def _scale_color(version: int) -> str:
    """plotext color for a schema version's trend series."""
    return SCALE_COLORS.get(version, _SCALE_FALLBACK_COLOR)


def _histogram_coverage_text(exclusions: Dict[str, int],
                             excluded_total: int) -> str:
    """One honest line reconciling the histogram with the stated total.

    FIX-D22. Always states what the bins DO cover, and breaks the gap down when
    there is one, so "the bins sum to less than the table" is never a mystery:

      * nothing excluded -> "all N results binned";
      * something excluded -> "N of M binned · below range: a · above range: b
        · non-numeric: c (axis clamped to the 1st-99th percentile)".
    """
    total = exclusions.get("total", 0)
    binned = exclusions.get("binned", 0)
    if not total:
        return "no results on this scale"
    if not excluded_total:
        return f"all {binned} of {total} results binned"
    return (
        f"{binned} of {total} results binned · below range: "
        f"{exclusions.get('below_range', 0)} · above range: "
        f"{exclusions.get('above_range', 0)} · non-numeric: "
        f"{exclusions.get('non_numeric', 0)} (axis clamped to the "
        f"1st-99th percentile)"
    )


def _display_version(results: List[BenchmarkResult]) -> int | None:
    """The CURRENT (highest) scale present — scopes single-value aggregates.

    Returns ``None`` for an empty corpus. Aggregates that collapse a scale into
    one number (overall mean, distribution histogram) are scoped to this so a
    mixed corpus never yields a mean across two denominators.
    """
    versions = {r.schema_version for r in results}
    return max(versions) if versions else None


def _versions_present(results: List[BenchmarkResult]) -> list[int]:
    """Distinct schema versions, DESC (current scale first)."""
    return sorted({r.schema_version for r in results}, reverse=True)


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


def _require_stat_group(stats: Dict[str, Any], group: str) -> Dict[str, Any]:
    """Fetch a sub-stat group, raising ``KeyError`` if the contract changed.

    CLOSE-OUT F-3. ``AnalyticsEngine.get_stats_per_cpu_model()`` returns a bare
    ``Dict[str, Dict]`` — there is no typed model between the engine and this
    screen. The old read (``stats.get("ops_per_second", {})`` followed by
    ``ops.get("mean", 0)``) meant ONE renamed key silently produced a table of
    zeros: measured-looking data that was never measured. Raising instead makes
    the rename visible at the point it happens.
    """
    value = stats.get(group)
    if not isinstance(value, Mapping):
        raise KeyError(group)
    return dict(value)


def _unique_cpu_slugs(cpu_models: List[str]) -> Dict[str, str]:
    """Map each CPU model to a CSS-id-safe slug, disambiguating collisions.

    ``_safe_css_id`` is LOSSY: ``"AMD Ryzen 5 5500"`` and ``"AMD-Ryzen-5-5500"``
    both sanitize to ``AMD_Ryzen_5_5500``. Two distinct machines collapsing onto
    one slug would raise ``DuplicateIds`` on the second ``add_pane`` — the exact
    fatal class fixed in :meth:`InsightsScreen._render_trends`. A colliding slug
    gets a stable ``__2`` / ``__3`` suffix in first-seen order, so every CPU
    always owns a distinct id.

    Verified against the shipped corpus (7 distinct models, 0 collisions), so
    the suffix is a guard for future data, not a change to today's ids.
    """
    slugs: Dict[str, str] = {}
    taken: set[str] = set()
    for cpu in cpu_models:
        base = _safe_css_id(cpu)
        candidate = base
        suffix = 2
        while candidate in taken:
            candidate = f"{base}__{suffix}"
            suffix += 1
        taken.add(candidate)
        slugs[cpu] = candidate
    return slugs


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
            # R-18: mixed-scale warning (class-toggled; .version-note is
            # display:none in styles.tcss until .visible flips it).
            yield Static("", id="version_note", classes="version-note")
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
        # FIX-D09: warm the ANALYTICS aggregator cache HERE, on the worker
        # thread. ``load_results()`` above only warms ``core.results.ResultIndex``
        # — a different cache. The engine calls below run inside
        # ``call_from_thread`` (i.e. on the UI thread) and read
        # ``core.benchmark._cache["_get_all_valid_scores"]``, so without this
        # warm-up the first Insights open paid for a full corpus walk on the UI
        # thread. Measured pre-fix: one 68-70 ms ``scan_results`` on MainThread
        # (work/scratch/concurrency/probe_d09_d21.log P9).
        from core.benchmark import warm_score_cache

        warm_score_cache()
        self.app.call_from_thread(self._render_loaded, results)

    def _render_loaded(self, results: List[BenchmarkResult]) -> None:
        self._loaded = True
        self._results = results
        status = self.query_one("#status_display", Static)

        # R-18: the mixed-scale warning. Shown ONLY when the corpus carries
        # both v1 and v2; single-scale corpora rely on the per-widget scale
        # labels (histogram title, Scale columns, trend legend).
        note = self.query_one("#version_note", Static)
        if len(_versions_present(results)) > 1:
            note.update(MIXED_SCALE_NOTE)
            note.add_class("visible")
        else:
            note.remove_class("visible")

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
        # R-18: the histogram is scoped to ONE scale — binning v1 and v2
        # together would draw a single distribution across two denominators.
        version = _display_version(self._results)
        scoped = [
            r for r in self._results
            if version is None or r.schema_version == version
        ]
        bins, counts = get_score_distribution([r.to_dict() for r in scoped])
        scale_suffix = (
            f" — {schema_version_label(version)} scale"
            if version is not None else ""
        )
        # FIX-D22: the histogram clamps its axis to the 1st/99th percentile so a
        # single 68-billion outlier cannot stretch it — but it used to drop
        # those records SILENTLY while the table below stated the full count.
        # Measured on the user's corpus: 80 of 4056 records (1.97%) vanished
        # with no word (work/scratch/mathhonesty/probe_before.log D-22). The
        # exclusion count is now disclosed next to the stated total.
        exclusions = get_score_distribution_exclusions(
            [r.to_dict() for r in scoped]
        )
        excluded_total = (exclusions["below_range"]
                          + exclusions["above_range"]
                          + exclusions["non_numeric"])
        if bins:
            plot.plt.bar(bins, counts)
            title = f"Score Distribution{scale_suffix}"
            if excluded_total:
                title += f" — {excluded_total} outlier(s) off-scale"
            plot.plt.title(title)
            plot.plt.xlabel("Score Range")
            plot.plt.ylabel("Count")
        else:
            plot.plt.title("No Data Available")
        plot.refresh()

        # D17: overall statistics as a REAL table, scoped to the same scale.
        engine = AnalyticsEngine()
        overall = engine.get_overall_statistics(schema_version=version)
        table = self.query_one("#dist_stats_table", DataTable)
        table.clear(columns=True)
        table.add_column("Metric", key="metric")
        table.add_column("Value", key="value")
        if "error" in overall:
            table.add_row("Status", overall["error"])
        else:
            # FIX-R3-01: the engine reports ``overall_std_dev = None`` for a
            # scale it cannot measure a spread on (fewer than two samples —
            # which is what a user's FIRST v2 run produces). The old read was
            # ``f"{overall.get('overall_std_dev', 0):,.2f}"``, which painted
            # "0.00" and asserted the whole corpus was perfectly reproducible.
            # A table that cannot say a number must not print one.
            overall_std_dev = overall.get("overall_std_dev")
            rows: list[tuple[str, str]] = [
                ("Score Scale",
                 schema_version_label(version) if version is not None else "—"),
                ("Results On Scale", str(overall.get("total_samples", 0))),
                ("Mean Ops/Sec", f"{overall.get('overall_mean_ops', 0):,.2f}"),
                ("Median Ops/Sec", f"{overall.get('overall_median_ops', 0):,.2f}"),
                ("Std Dev",
                 format_std_dev(overall_std_dev, ",.2f")
                 if overall_std_dev is not None else
                 f"{NOT_COMPUTABLE_MARK} not computable from "
                 f"{overall.get('total_samples', 0)} sample(s)"),
                ("Min / Max", f"{overall.get('overall_min_ops', 0):,.0f} / "
                              f"{overall.get('overall_max_ops', 0):,.0f}"),
                ("CPU Models", str(overall.get("cpu_model_count", 0))),
                ("Platforms", str(overall.get("platform_count", 0))),
            ]
            # R-18: when the corpus mixes scales, say EXPLICITLY what was
            # excluded — the aggregates above cover one scale only.
            if len(_versions_present(self._results)) > 1:
                excluded = len(self._results) - len(scoped)
                rows.append((
                    "Excluded (other scale)",
                    f"{excluded} result(s) — NOT comparable, see warning above",
                ))
            # FIX-D22: reconcile the histogram against the stated total. Without
            # this row the bins sum to less than "Results On Scale" with no
            # explanation, and the reader cannot tell deliberate axis-clamping
            # from data loss.
            rows.append((
                "Histogram Coverage",
                _histogram_coverage_text(exclusions, excluded_total),
            ))
            for label, value in rows:
                table.add_row(label, value)
        table.display = True

    # -------------------------------------------------------------- TREND

    def _render_trends(self) -> None:
        """Per-CPU line charts; every pane has a real id (V9 class killed).

        R-18: each chart draws ONE series PER SCHEMA VERSION (color-coded), so
        a v1->v2 transition appears as two lines at different levels with a
        legend — never as a sudden 1x-6x "improvement" on a single line.

        FIX (close-out §3.4, fatal ``DuplicateIds``): this method runs at LOAD
        (``_render_loaded``) AND again on every Trend-tab activation, so it
        must be safely re-entrant. ``TabbedContent.remove_pane()`` returns an
        ``AwaitComplete`` whose removal is DEFERRED, while ``add_pane()``
        registers its auto-generated ``ContentTab('--content-tab-<pane_id>')``
        SYNCHRONOUSLY. The old code removed every dynamic pane and re-added
        them under the SAME ids in one synchronous pass, so the previous
        generation's ``ContentTab`` was still in the DOM when the new one
        registered -> ``DuplicateIds`` -> ``App._handle_exception`` -> the app
        exits with ``_return_code = 1``. Two things fix it:

        * a pane whose id is already mounted is REUSED and only its plot is
          redrawn, so a steady-state re-render performs ZERO pane mutation;
        * the id space is collision-proof (see :func:`_unique_cpu_slugs`), and
          genuinely-vanished panes are removed by id.
        """
        by_cpu: Dict[str, List[BenchmarkResult]] = group_by_cpu(self._results)
        for cpu_model in by_cpu:
            by_cpu[cpu_model].sort(key=lambda r: r.when)

        versions_present = _versions_present(self._results)
        mixed = len(versions_present) > 1

        # All-CPU combined chart — one color-coded series per scale.
        all_plot = self.query_one("#trend-all-plot", PlotextPlot)
        all_plot.plt.clear_data()
        for version in versions_present:
            points = sorted(
                (
                    (convert_timestamp_to_unix(r.timestamp), r.ops_per_second)
                    for r in self._results
                    if r.schema_version == version
                ),
                key=lambda pair: pair[0],
            )
            if not points:
                continue
            xs, ys = zip(*points)
            all_plot.plt.plot(
                list(xs), list(ys), color=_scale_color(version), marker="dot"
            )
        if versions_present:
            title = "All Benchmark Runs Over Time"
            if mixed:
                legend = " · ".join(
                    f"{_scale_color(v)}={schema_version_label(v)}"
                    for v in versions_present
                )
                title += f" — {legend} (scales differ)"
            all_plot.plt.title(title)
            all_plot.plt.xlabel("Timestamp")
            all_plot.plt.ylabel("Score (Ops/Second)")
            all_plot.plt.grid(True)
        else:
            all_plot.plt.title("No Data Available")
        all_plot.refresh()

        # ---- per-CPU panes: REUSE mounted panes, never remove-then-re-add --
        trend_tabs = self.query_one("#trend_tabs", TabbedContent)
        mounted = {
            pane.id
            for pane in trend_tabs.walk_children(TabPane)
            if pane.id and pane.id != "trend-all"
        }
        cpu_models = [c for c, rows in by_cpu.items() if rows]
        slugs = _unique_cpu_slugs(cpu_models)

        # Genuinely-vanished CPUs only. A live id is NEVER in this set, so no
        # removal can collide with a registration made below.
        stale = mounted - {f"trend-cpu-{slug}" for slug in slugs.values()}
        for pane_id in sorted(stale):
            trend_tabs.remove_pane(pane_id)

        for cpu_model in cpu_models:
            slug = slugs[cpu_model]
            pane_id = f"trend-cpu-{slug}"
            plot_id = f"trend-plot-{slug}"
            cpu_results = by_cpu[cpu_model]

            if pane_id in mounted:
                # Re-render in place: the pane and its plot already exist.
                plot = self.query_one(f"#{plot_id}", PlotextPlot)
                plot.plt.clear_data()
            else:
                plot = PlotextPlot(id=plot_id)
                plot.plt.clear_data()

            cpu_versions = _versions_present(cpu_results)
            for version in cpu_versions:
                version_results = [
                    r for r in cpu_results if r.schema_version == version
                ]
                xs = [convert_timestamp_to_unix(r.timestamp)
                      for r in version_results]
                ys = [r.ops_per_second for r in version_results]
                plot.plt.plot(
                    xs, ys, color=_scale_color(version), marker="dot"
                )
            title = f"{cpu_model[:40]} — Score Over Time"
            if len(cpu_versions) > 1:
                title += " (per scale)"
            plot.plt.title(title)
            plot.plt.xlabel("Timestamp")
            plot.plt.ylabel("Score (Ops/Second)")

            if pane_id not in mounted:
                trend_tabs.add_pane(TabPane(cpu_model[:50], plot, id=pane_id))
        trend_tabs.refresh()

    # --------------------------------------------------------------- STATS

    def _render_stats(self) -> None:
        """Per-CPU stats table (real DataTable) + most-recent sparklines.

        R-18: every row is scoped to ONE schema scale (a Scale column names
        it); a CPU's v1 and v2 runs never share a mean/median/std-dev, and no
        sparkline or improvement arrow spans the scale discontinuity.
        """
        engine = AnalyticsEngine()
        versions_present = _versions_present(self._results)

        table = self.query_one("#cpu_stats_table", DataTable)
        table.clear(columns=True)
        table.add_column("CPU Model", key="cpu")
        table.add_column("Scale", key="scale")
        table.add_column("Samples", key="samples")
        table.add_column("Mean", key="mean")
        table.add_column("Median", key="median")
        table.add_column("Std Dev", key="stddev")
        table.add_column("Min", key="min")
        table.add_column("Max", key="max")
        table.add_column("Duration Mean", key="duration")
        for version in versions_present:
            cpu_stats = engine.get_stats_per_cpu_model(schema_version=version)
            for cpu_model, stats in cpu_stats.items():
                try:
                    ops = _require_stat_group(stats, "ops_per_second")
                    durations = _require_stat_group(stats, "duration_seconds")
                except KeyError as exc:
                    # CLOSE-OUT F-3: fail LOUDLY, never silently. The engine's
                    # per-CPU stats are a bare ``Dict[str, Dict]`` with no typed
                    # model, so a single key rename here used to fall through
                    # ``.get(..., 0)`` and paint a table of ZEROS that looked
                    # like measured data. An unrenderable row is now an error
                    # row naming the missing key, not a fabricated number.
                    table.add_row(
                        cpu_model,
                        schema_version_label(version),
                        "—", "—", "—", "—", "—", "—",
                        f"✘ engine contract changed: missing {exc}",
                    )
                    continue
                table.add_row(
                    cpu_model,
                    schema_version_label(version),
                    str(stats.get("sample_count", 0)),
                    f"{ops.get('mean', 0):,.1f}",
                    f"{ops.get('median', 0):,.1f}",
                    # FIX-R3-01: was ``f"{ops.get('std_dev', 0):,.1f}"``. The
                    # ``0`` default AND the engine's ``else 0`` both turned a
                    # one-sample CPU into "Std Dev 0.0" — a measured-looking
                    # zero claiming perfect reproducibility. ``format_std_dev``
                    # renders NOT COMPUTABLE, and dropping the default means a
                    # renamed key fails the same honest way.
                    format_std_dev(ops.get("std_dev"), ",.1f"),
                    f"{ops.get('min', 0):,.0f}",
                    f"{ops.get('max', 0):,.0f}",
                    f"{durations.get('mean', 0):.2f}s",
                )
        table.display = True

        # Sparklines: MOST RECENT samples PER SCALE (A-06 + R-18) — a v1->v2
        # transition must never read as one sparkline's "improving" arrow.
        by_cpu_chrono: Dict[str, List[BenchmarkResult]] = group_by_cpu(self._results)
        spark_lines: List[str] = []
        for cpu_model, cpu_results in by_cpu_chrono.items():
            cpu_results.sort(key=lambda r: r.when)
            per_version: Dict[int, List[BenchmarkResult]] = {}
            for r in cpu_results:
                per_version.setdefault(r.schema_version, []).append(r)
            for version in sorted(per_version, reverse=True):
                label = schema_version_label(version)
                recent = [
                    r.ops_per_second
                    for r in per_version[version][-SPARKLINE_WINDOW:]
                ]
                if len(recent) < 2:
                    continue
                trend_info = engine.detect_trends(recent)
                sparkline = engine.get_trend_visualization(recent)
                direction = trend_info.get("trend", "stable")
                glyph = TREND_GLYPHS.get(direction, "─")
                # FIX-R3-07: ``change_rate`` is None when the series starts at
                # zero — a percentage change from a zero baseline is undefined.
                # The old ``.get('change_rate', 0.0)`` both fabricated a 0 AND
                # would have raised on the new None, so the two are handled
                # together here: an undefined magnitude is SAYING something,
                # not silently printed as "+0.0%".
                change_rate = trend_info.get("change_rate")
                if change_rate is None:
                    rate_text = trend_info.get(
                        "change_rate_reason", "change not computable")
                else:
                    rate_text = f"{change_rate:+.1f}% change"
                spark_lines.append(
                    f"{cpu_model} — {label}\n"
                    f"  {sparkline}\n"
                    f"  {glyph} {direction.upper()} "
                    f"({rate_text}, "
                    f"last {len(recent)} {label} runs)"
                )
        spark_widget = self.query_one("#trend_sparklines", Static)
        spark_widget.update(
            "\n".join(spark_lines) if spark_lines
            else "Insufficient data for trend analysis (need ≥2 runs per CPU)"
        )

        # R-16 (audit "computed but never shown"): surface the accuracy-grade
        # engine analytics that no screen consumed — outlier detection (IQR),
        # thread-scaling efficiency, and first→last improvement per CPU. All
        # three read the nested typed dicts (BenchmarkResult.to_dict); probe P4
        # (work/scratch/probe_r15_r16_api.log) verified the engine's input
        # contract before use. Plain-text glyphs only — never Rich markup (V19).
        # R-18: every row is split PER SCALE (Scale column) — cross-scale
        # outliers, speedups, and improvement arrows are meaningless.
        reliability = self.query_one("#reliability_table", DataTable)
        reliability.clear(columns=True)
        reliability.add_column("Check", key="check")
        reliability.add_column("Subject", key="subject")
        reliability.add_column("Scale", key="scale")
        reliability.add_column("Result", key="result")

        # Outlier runs per (CPU, SCALE) (engine.detect_outliers — needs ≥4).
        # CPUs below the sample floor get an explanatory row, never silence
        # (§7.2: the table must not imply "no outliers" when it couldn't look).
        for cpu_model, cpu_results in sorted(by_cpu_chrono.items()):
            per_version: Dict[int, List[BenchmarkResult]] = {}
            for r in cpu_results:
                per_version.setdefault(r.schema_version, []).append(r)
            for version in sorted(per_version, reverse=True):
                label = schema_version_label(version)
                cpu_raw = [r.to_dict() for r in per_version[version]]
                if len(cpu_raw) < 4:
                    reliability.add_row(
                        "Outliers (IQR)", cpu_model, label,
                        f"needs ≥4 runs (has {len(cpu_raw)})",
                    )
                    continue
                flagged = engine.detect_outliers(cpu_raw)
                if flagged:
                    runs = ", ".join(f"#{i + 1}" for i in flagged)
                    reliability.add_row(
                        "Outliers (IQR)", cpu_model, label,
                        f"⚠ {len(flagged)} of {len(cpu_raw)} runs flagged ({runs})",
                    )
                else:
                    reliability.add_row(
                        "Outliers (IQR)", cpu_model, label,
                        f"✔ none in {len(cpu_raw)} runs",
                    )

        # Thread scaling PER SCALE (engine.get_thread_efficiency) — a v1
        # single-thread avg vs a v2 multi-thread avg is not a speedup.
        # FIX-D12: efficiency/speedup are UNDEFINED without a positive 1-thread
        # baseline. The old code printed "0.0% efficiency · 0.00x speedup" (or
        # "100.0% · 1.00x") for a scale it could not scale — invented numbers in
        # a table the app labels "accuracy-grade". Not computable now renders as
        # an explicit "no baseline" row; the measured avg_ops is still shown.
        #
        # FIX-S13: the validator caps threads at ``multiprocessing.cpu_count()``,
        # but the corpus holds records the CURRENT UI cannot produce — probed
        # (work/scratch/launcher_deps/probe_suspects_before.log, S-13): 100 real
        # records carry ``num_threads: 128`` while this machine reports 32 cores
        # and ``Validation().validate_threads("128")`` refuses it. Reporting an
        # efficiency/speedup for a configuration the app will not run, with
        # nothing marking it, reads as "you can do this here". Those rows now
        # say so.
        max_threads = _get_max_threads()
        for version in versions_present:
            label = schema_version_label(version)
            efficiency = engine.get_thread_efficiency(
                [r.to_dict() for r in self._results
                 if r.schema_version == version]
            )
            for threads in sorted(efficiency):
                info = efficiency[threads]
                eff_pct = info.get("efficiency_pct")
                speedup = info.get("speedup")
                # FIX-S13: a thread count above this machine's cap is a
                # measurement of hardware the current UI cannot configure.
                beyond_cap = (
                    isinstance(threads, int) and threads > max_threads
                )
                cap_note = (
                    f" · {threads} > this machine's {max_threads}-core cap "
                    "(not reproducible here)" if beyond_cap else ""
                )
                if eff_pct is None or speedup is None:
                    reliability.add_row(
                        "Thread scaling", f"{threads} thread(s)", label,
                        f"— efficiency · — speedup · "
                        f"avg {info['avg_ops']:,.0f} ops/sec "
                        f"({info.get('baseline_reason', 'no baseline')})"
                        f"{cap_note}",
                    )
                    continue
                reliability.add_row(
                    "Thread scaling", f"{threads} thread(s)", label,
                    f"{eff_pct:.1f}% efficiency · "
                    f"{speedup:.2f}x speedup · "
                    f"avg {info['avg_ops']:,.0f} ops/sec"
                    f"{cap_note}",
                )

        # First→last improvement PER SCALE (engine.get_improvement_percentage).
        for version in versions_present:
            label = schema_version_label(version)
            improvements = engine.get_improvement_percentage(
                [r.to_dict() for r in self._results
                 if r.schema_version == version]
            )
            for cpu_model, pct in sorted(improvements.items()):
                glyph = "▲" if pct > 0 else ("▼" if pct < 0 else "─")
                reliability.add_row(
                    "Improvement (first→last)", cpu_model, label,
                    f"{glyph} {pct:+.1f}%",
                )

        if reliability.row_count == 0:
            reliability.add_row(
                "—", "—", "—",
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

        from core import exporters as exporters_module
        from core.exporters import AnalyticsExporter, unique_export_path

        try:
            engine = AnalyticsEngine()
            # R-18: the exported report is scoped to the CURRENT scale and
            # carries a score_scale block naming what was excluded — it can
            # never present mixed-scale aggregates without saying so.
            report = engine.generate_summary_report(
                schema_version=_display_version(self._results)
            )
            # CALL-time read of the module attribute (a module-level
            # ``from ... import EXPORT_DIR`` would freeze the import-time
            # value and defeat redirection in tests).
            export_dir = exporters_module.EXPORT_DIR
            # FIX-R3-02: this hand-rolled ``insights_report_<stamp>.json`` had
            # the SAME second-resolution collision ``export_results`` had —
            # two reports inside one second replaced the first via
            # ``os.replace``. It now goes through the ONE uniqueness rule, so
            # the export path and the corpus path cannot drift apart again.
            path = unique_export_path(export_dir, "insights_report", "json")
            os.makedirs(export_dir, exist_ok=True)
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
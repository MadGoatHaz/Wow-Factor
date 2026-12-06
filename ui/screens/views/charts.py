"""CompareCPUScreen — side-by-side CPU verdict (R-13, plan §4.4).

This is the product's headline feature. Repairs landed here:
  * the dead ``compare_cpu()`` method (returned score COUNTS, rendered
    nothing — audit D13, tested only via hasattr) is DELETED;
  * the dead ``export_to_csv()`` ``pass`` placeholder is DELETED;
  * the verdict is now real: ``AnalyticsEngine.compare_cpu_profiles`` feeds a
    ``WINNER: <cpu> ▲ +N%`` banner (glyph + text, never color alone — §2.6),
    the table gained a Δ % column, and a ``PlotextPlot`` bar comparison renders
    the two means (D21);
  * ``Sample Count`` stays a metadata row — never direction-flagged (D13);
  * R-05: the CPU list loads on a threaded worker with an inline skeleton
    (no UI-thread scan, no LoadingOverlay);
  * stats read TYPED ``core.results`` accessors — the old ``_calc_stats`` did
    ``s.get("ops_per_second")`` on raw dicts, one flat-read violation away from
    the V12 bug class;
  * R-18 (score-version honesty): the comparison is ALWAYS scoped to ONE score
    scale via a Scale select (default: the current/highest version present).
    ``AnalyticsEngine.compare_cpu_profiles`` receives that version, so a v1-only
    CPU can never be compared against a v2-only CPU — the engine returns a
    scale-naming error and no verdict is rendered. The banner and bar-chart
    title name the scale; ``_calc_stats`` reads only that scale's rows.
  * no ``[dim]`` markup anywhere (it violates the high-contrast theme's own
    no-dim rule, §2.6.3).

``core.comparator.ResultsComparator`` stays as a tested core-library utility
(10 direct tests in test_comparator.py); it is file-level run comparison, not
the CPU-aggregate comparison this screen needs, and deleting a tested core API
to satisfy a UI-chunk rule would destroy the regression net. The screen's dead
wrapper — the actual C5 violation — is gone.
"""

from __future__ import annotations

from typing import Any

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Select,
    Static,
)
from textual_plotext import PlotextPlot

from core.analytics_engine import AnalyticsEngine, sample_std_dev
from core.benchmark import format_large_number
from core.results import (
    BenchmarkResult,
    load_results,
    schema_version_label,
    unique_cpu_models,
)

from ui.shared import (
    app_gradient_ramp,
    colorize_text_gradient,
    theme_token,
    WowFactorHeader,
)

from ..base_screen import BaseScreen


class CompareCPUScreen(BaseScreen):
    """Compare two CPUs: selects → verdict banner → delta table → bar chart."""

    BINDINGS = [
        Binding("c", "compare", "Compare"),
        Binding("1", "focus_first", "Focus CPU 1"),
        Binding("2", "focus_second", "Focus CPU 2"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.available_cpus: list[str] = []
        self._results: list[BenchmarkResult] = []

    # ------------------------------------------------------------------ UI

    def compose(self) -> ComposeResult:
        # VerticalScroll: the verdict banner + delta table + bar chart stack
        # below the selects; at 80x24 the fixed content alone exceeds the
        # terminal (the pre-revamp screen only "fit" because its table/plot
        # were never observed at small sizes). Scrolling keeps everything
        # reachable; the top widgets stay visible without scrolling.
        with VerticalScroll(classes="data-screen"):
            yield WowFactorHeader(id="app-header")
            yield Static(
                colorize_text_gradient("CPU COMPARISON", app_gradient_ramp(self.app)),
                classes="title",
            )
            # Stacked selection rows (label above each Select): the old
            # single Horizontal row with two 50%-width Selects overflowed the
            # terminal horizontally (latent — the old tests set .value
            # programmatically and never clicked the Selects).
            with Container(classes="cpu-selection"):
                yield Static("Select First CPU:", id="first_cpu_label",
                             classes="form-label")
                yield Select(
                    [],
                    prompt="-- Select first CPU --",
                    allow_blank=True,
                    id="first_cpu_select",
                    classes="cpu-select form-input",
                )
                yield Static("Select Second CPU:", id="second_cpu_label",
                             classes="form-label")
                yield Select(
                    [],
                    prompt="-- Select second CPU --",
                    allow_blank=True,
                    id="second_cpu_select",
                    classes="cpu-select form-input",
                )
            # R-18: the comparison is ALWAYS scoped to one score scale. v1
            # (legacy) and v2 (current) ops/sec are not comparable — comparing
            # across them would manufacture a 1x-6x "winner" purely from the
            # R-17 denominator fix. The scale select sits INLINE with the
            # Compare button: stacking another label+select row pushed the
            # button out of the 32-row viewport (pilot.OutOfBounds).
            with Horizontal(classes="compare-controls"):
                yield Static("Scale:", id="version_label",
                             classes="form-label")
                yield Select(
                    [],
                    prompt="-- v --",
                    id="version_select",
                    classes="version-select",
                )
                yield Button("Compare CPUs", id="compare_button",
                             variant="primary", classes="compare-btn")
            yield Static("LOADING CPUs…", id="loading_display")
            yield Static("", id="verdict_banner", classes="verdict-banner")
            yield DataTable(id="comparison_table", classes="result-table")
            yield PlotextPlot(id="compare_bar_plot")
            with Horizontal(classes="action-buttons"):
                yield Button("Back", id="back_to_main_menu", variant="default")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("CPU COMPARISON")
        self.query_one("#verdict_banner", Static).display = False
        # R-05: threaded worker + inline skeleton; no UI-thread scan.
        self.run_worker(
            self._load_worker, thread=True, group="data_loading", exclusive=True
        )

    # ------------------------------------------------------------- loading

    def _load_worker(self) -> None:
        """Worker thread: typed results via the core.results contract."""
        try:
            results = load_results()
        except Exception as exc:  # surfaced, never swallowed
            self.app.call_from_thread(self._render_load_error, str(exc))
            return
        # FIX-D09: warm the ANALYTICS aggregator cache on this worker thread.
        # ``action_compare`` builds an ``AnalyticsEngine`` SYNCHRONOUSLY on the
        # UI thread (no worker at all), and the engine reads
        # ``core.benchmark._cache["_get_all_valid_scores"]`` — a cache this
        # screen never warmed. Measured pre-fix: a first Compare click ran TWO
        # 70 ms corpus scans on MainThread, 121.9 ms of blocked UI
        # (work/scratch/concurrency/probe_d09_d21.log P10).
        from core.benchmark import warm_score_cache

        warm_score_cache()
        self.app.call_from_thread(self._render_cpus, results)

    def _render_load_error(self, message: str) -> None:
        self.query_one("#loading_display", Static).update(
            f"✘ Could not load CPUs — {message}"
        )

    def _render_cpus(self, results: list[BenchmarkResult]) -> None:
        self._results = results
        self.available_cpus = unique_cpu_models(results)
        self._populate_select_widgets()
        self._populate_version_select()
        self.query_one("#loading_display", Static).display = False
        if len(self.available_cpus) < 2:
            # Empty state (plan §4.4): honest, with the way forward.
            self.query_one("#loading_display", Static).update(
                "FEWER THAN 2 DISTINCT CPUs FOUND — benchmark a second "
                "machine to compare"
            )
            self.query_one("#loading_display", Static).display = True

    def _populate_select_widgets(self) -> None:
        options: list[tuple[str, str]] = [
            (model, model) for model in self.available_cpus
        ]
        if not options:
            options = [("No CPUs available", "")]
        self.query_one("#first_cpu_select", Select).set_options(options)
        self.query_one("#second_cpu_select", Select).set_options(options)

    def _populate_version_select(self) -> None:
        """R-18: offer one option per score scale present; default to the
        CURRENT (highest) scale so new v2 runs compare against v2 runs."""
        versions = sorted({r.schema_version for r in self._results}, reverse=True)
        options = [
            (schema_version_label(version), version) for version in versions
        ]
        if not options:
            options = [("No results", 0)]
        select = self.query_one("#version_select", Select)
        select.set_options(options)
        if versions:
            select.value = versions[0]

    def _get_selected_version(self) -> int | None:
        """The score scale the user selected for this comparison (R-18)."""
        value = self.query_one("#version_select", Select).value
        if value is Select.NULL or value == Select.NULL:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------- compare

    def _get_selected_cpu(self, select_id: str) -> str:
        select_widget = self.query_one(f"#{select_id}", Select)
        value = select_widget.value
        if value is Select.NULL or value == Select.NULL:
            return ""
        return str(value)

    def _cpu_results(
        self, cpu_model: str, schema_version: int | None = None
    ) -> list[BenchmarkResult]:
        """That CPU's results, optionally scoped to ONE score scale (R-18).

        Scoping is mandatory for any comparison: a CPU's v1 and v2 runs are on
        different denominators, so their stats must never share a mean.
        """
        return [
            r for r in self._results
            if r.cpu_model == cpu_model
            and (schema_version is None or r.schema_version == schema_version)
        ]

    @on(Button.Pressed, "#compare_button")
    def _handle_compare(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_compare()

    @on(Button.Pressed, "#back_to_main_menu")
    def _handle_back(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_go_back()

    def action_compare(self) -> None:
        first_cpu = self._get_selected_cpu("first_cpu_select")
        second_cpu = self._get_selected_cpu("second_cpu_select")
        if not first_cpu or not second_cpu:
            self.app.notify("Please select both CPUs.", severity="warning")
            return
        if first_cpu == second_cpu:
            self.app.notify(
                "Select two DIFFERENT CPUs to compare.", severity="warning"
            )
            return

        # R-18: the comparison is scoped to the selected score scale. When a
        # CPU has no results on that scale the engine returns an error naming
        # the scale — a v1-only CPU can never be compared against a v2-only
        # CPU, and no cross-scale verdict is ever rendered.
        version = self._get_selected_version()
        engine = AnalyticsEngine()
        comparison = engine.compare_cpu_profiles(
            first_cpu, second_cpu, schema_version=version
        )
        if "error" in comparison:
            self.app.notify(
                f"Comparison failed: {comparison['error']}", severity="error"
            )
            return

        self._display_comparison(first_cpu, second_cpu, comparison, version)

    def action_focus_first(self) -> None:
        self.query_one("#first_cpu_select", Select).focus()

    def action_focus_second(self) -> None:
        self.query_one("#second_cpu_select", Select).focus()

    # ------------------------------------------------------------ rendering

    @staticmethod
    def _calc_stats(results_list: list[BenchmarkResult]) -> dict[str, Any]:
        """Stats from TYPED accessors — never dict-key reads (contract lint).

        FIX-D13: ``stddev`` comes from :func:`core.analytics_engine.sample_std_dev`,
        the ONE definition the whole app uses. It used to be computed here with
        POPULATION variance (``/n``) while ``compare_cpu_profiles`` — invoked by
        the very same Compare click to produce the verdict — used ``statistics
        .stdev`` (SAMPLE, ``/(n-1)``). For [100, 200, 300] that is 81.65 on the
        row and 100.00 in the verdict: two numbers under one label.

        ``stddev`` is ``None`` for fewer than two samples — NOT COMPUTABLE,
        never a fabricated 0. A single run has no measurable spread, and the old
        ``0`` claimed perfect reproducibility from one measurement.
        """
        if not results_list:
            return {"avg": 0, "max": 0, "min": 0, "stddev": None, "count": 0}
        ops = [r.ops_per_second for r in results_list]
        n = len(ops)
        avg = sum(ops) / n
        return {
            "avg": avg,
            "max": max(ops),
            "min": min(ops),
            "stddev": sample_std_dev(ops),
            "count": n,
        }

    @staticmethod
    def _metric_cell(value: float | None) -> str:
        """Format a metric value, or an explicit '—' when it is not computable.

        FIX-D13: ``None`` must never reach ``format_large_number`` (which would
        raise on the comparison) and must never be shown as ``0``.
        """
        if value is None:
            return "—"
        return format_large_number(value)

    def _display_comparison(
        self,
        cpu1_name: str,
        cpu2_name: str,
        comparison: dict,
        schema_version: int | None = None,
    ) -> None:
        # R-18: stats come ONLY from the compared scale — a CPU's v1 and v2
        # runs never share an avg/max/min/std-dev row.
        stats1 = self._calc_stats(self._cpu_results(cpu1_name, schema_version))
        stats2 = self._calc_stats(self._cpu_results(cpu2_name, schema_version))
        scale_label = (
            schema_version_label(schema_version)
            if schema_version is not None else "mixed scales"
        )

        # D21: verdict banner — glyph + text, never color alone.
        banner = self.query_one("#verdict_banner", Static)
        delta = float(comparison.get("performance_delta_percent", 0.0))
        winner = str(comparison.get("winner", ""))
        up = theme_token(self.app, "color-delta-up")
        down = theme_token(self.app, "color-delta-down")
        flat = theme_token(self.app, "color-delta-flat")
        if abs(delta) < 0.05:
            banner.update(
                f"[{flat}]─ TIE — no measurable difference between the two CPUs "
                f"on the {scale_label} scale[/{flat}]"
            )
        elif winner == cpu1_name:
            banner.update(
                f"[{up}]WINNER: {cpu1_name} ▲ +{abs(delta):.1f}% "
                f"vs {cpu2_name} · {scale_label} scale[/{up}]"
            )
        else:
            banner.update(
                f"[{up}]WINNER: {cpu2_name} ▲ +{abs(delta):.1f}% "
                f"vs {cpu1_name} · {scale_label} scale[/{up}]"
            )
        banner.display = True

        table = self.query_one("#comparison_table", DataTable)
        # V8: default clear() keeps columns -> DuplicateKey on repeated compare.
        table.clear(columns=True)
        table.add_column("Metric", key="metric")
        table.add_column(cpu1_name[:40], key="cpu1")
        table.add_column(cpu2_name[:40], key="cpu2")
        # FIX-D14: the header NAMES the convention, because the sign alone was
        # ambiguous — for Std Dev (lower is better) a positive number means
        # cpu2 got WORSE unless the reader already knows the column is
        # sign-inverted. "cpu2 vs cpu1, + = cpu2 better" is now stated.
        table.add_column("Δ % (cpu2 vs cpu1, + = cpu2 better)", key="delta")

        # Direction semantics: True = higher is better, False = lower is
        # better, None = metadata row (never direction-flagged — D13).
        # ``stddev`` is the only entry that can be None (FIX-D13: one sample has
        # no computable spread).
        metrics: list[
            tuple[str, str, float | None, float | None, bool | None]
        ] = [
            ("Average OPS/sec", "avg", stats1["avg"], stats2["avg"], True),
            ("Max OPS/sec", "max", stats1["max"], stats2["max"], True),
            ("Min OPS/sec", "min", stats1["min"], stats2["min"], True),
            ("Std Dev OPS/sec", "stddev", stats1["stddev"], stats2["stddev"], False),
            # D13: Sample Count is metadata, NOT a performance metric.
            ("Sample Count", "count", float(stats1["count"]), float(stats2["count"]), None),
        ]

        for display_name, _key, val1, val2, higher_better in metrics:
            # FIX-D13: a NOT-COMPUTABLE value (one sample -> no std dev) renders
            # as an explicit "—", never as a fabricated 0 that the ▲/▼ glyphs
            # would then score as a winner or a loser. With one side unknown
            # there is also nothing to compare, so NO glyph is drawn either.
            if val1 is None or val2 is None:
                table.add_row(
                    display_name,
                    self._metric_cell(val1),
                    self._metric_cell(val2),
                    "—",
                )
                continue

            cell1_value = format_large_number(val1)
            cell2_value = format_large_number(val2)

            if higher_better is None:
                # Metadata row: no direction, no colour, no glyph.
                delta_cell = "—"
            elif val1 == 0:
                # FIX-D14(b): a percent change against a ZERO baseline is
                # UNDEFINED, not zero. The old `... if val1 else 0.0` printed
                # "+0.0%" while the glyphs beside it declared the OTHER cpu the
                # winner — the column contradicted the row it annotated. The
                # corpus contains such records (3 files with ops_per_second 0).
                #
                # Only the RATIO is suppressed. The ▲/▼ glyphs are still drawn
                # below, because comparing two KNOWN values needs no division —
                # dropping them too would destroy information the row legitimately
                # has (found by runtime probe, not by inference).
                delta_cell = "—"
            else:
                # FIX-D14(a): the column reads "how much better cpu2 is than
                # cpu1, in percent". For a LOWER-is-better metric (Std Dev) the
                # raw (val2-val1)/val1 is positive exactly when cpu2 got WORSE,
                # so the sign is inverted to keep the column consistent with the
                # ▲/▼ glyphs. Before this fix, Std Dev 100 vs 200 rendered
                # "+100.0%" next to a ▼ on cpu2 — "cpu2 is 100% better" beside
                # a glyph saying cpu2 lost.
                #
                # NOTE the residual asymmetry, which is inherent and NOT a
                # defect: percentage change is relative to cpu1, so 100->200 is
                # +100% while 200->100 is -50% for the same pair of values. The
                # header names the baseline ("cpu2 vs cpu1") so the reader knows.
                raw_pct = (val2 - val1) / val1 * 100
                delta_pct = raw_pct if higher_better else -raw_pct
                delta_cell = f"{delta_pct:+.1f}%"

            if higher_better is not None:
                if higher_better:
                    better = 1 if val1 >= val2 else (2 if val2 > val1 else 0)
                else:
                    better = 1 if val1 <= val2 else (2 if val2 < val1 else 0)
                # Glyph-FIRST (▲/▼/─); the $color-delta-* tokens are the
                # redundant channel, resolved from the ACTIVE theme.
                if better == 1:
                    cell1_value = f"[{up}]▲ {cell1_value}[/{up}]"
                    cell2_value = f"[{down}]▼ {cell2_value}[/{down}]"
                elif better == 2:
                    cell1_value = f"[{down}]▼ {cell1_value}[/{down}]"
                    cell2_value = f"[{up}]▲ {cell2_value}[/{up}]"
                else:
                    cell1_value = f"[{flat}]─ {cell1_value}[/{flat}]"
                    cell2_value = f"[{flat}]─ {cell2_value}[/{flat}]"

            table.add_row(display_name, cell1_value, cell2_value, delta_cell)

        # Bar comparison of the two means (plan §4.4) — R-18: the title names
        # the scale so the bars can never be read as cross-version.
        bar = self.query_one("#compare_bar_plot", PlotextPlot)
        bar.plt.clear_data()
        bar.plt.bar(
            [cpu1_name[:12], cpu2_name[:12]],
            [stats1["avg"], stats2["avg"]],
        )
        bar.plt.title(f"Average OPS/sec — {scale_label} scale")
        bar.plt.ylabel("Ops/Second")
        bar.refresh()

    def action_go_back(self) -> None:
        """Navigate back (inherited binding; kept for explicit call sites)."""
        self.navigation.go_back()
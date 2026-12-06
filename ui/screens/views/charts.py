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
  * no ``[dim]`` markup anywhere (it violates the high-contrast theme's own
    no-dim rule, §2.6.3).

``core.comparator.ResultsComparator`` stays as a tested core-library utility
(10 direct tests in test_comparator.py); it is file-level run comparison, not
the CPU-aggregate comparison this screen needs, and deleting a tested core API
to satisfy a UI-chunk rule would destroy the regression net. The screen's dead
wrapper — the actual C5 violation — is gone.
"""

from __future__ import annotations

from math import sqrt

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

from core.analytics_engine import AnalyticsEngine
from core.benchmark import format_large_number
from core.results import BenchmarkResult, load_results, unique_cpu_models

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
            yield Button("Compare CPUs", id="compare_button", variant="primary",
                         classes="action-btn")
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
        self.app.call_from_thread(self._render_cpus, results)

    def _render_load_error(self, message: str) -> None:
        self.query_one("#loading_display", Static).update(
            f"✘ Could not load CPUs — {message}"
        )

    def _render_cpus(self, results: list[BenchmarkResult]) -> None:
        self._results = results
        self.available_cpus = unique_cpu_models(results)
        self._populate_select_widgets()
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

    # ------------------------------------------------------------- compare

    def _get_selected_cpu(self, select_id: str) -> str:
        select_widget = self.query_one(f"#{select_id}", Select)
        value = select_widget.value
        if value is Select.NULL or value == Select.NULL:
            return ""
        return str(value)

    def _cpu_results(self, cpu_model: str) -> list[BenchmarkResult]:
        return [r for r in self._results if r.cpu_model == cpu_model]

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

        engine = AnalyticsEngine()
        comparison = engine.compare_cpu_profiles(first_cpu, second_cpu)
        if "error" in comparison:
            self.app.notify(
                f"Comparison failed: {comparison['error']}", severity="error"
            )
            return

        self._display_comparison(first_cpu, second_cpu, comparison)

    def action_focus_first(self) -> None:
        self.query_one("#first_cpu_select", Select).focus()

    def action_focus_second(self) -> None:
        self.query_one("#second_cpu_select", Select).focus()

    # ------------------------------------------------------------ rendering

    @staticmethod
    def _calc_stats(results_list: list[BenchmarkResult]) -> dict[str, float]:
        """Stats from TYPED accessors — never dict-key reads (contract lint)."""
        if not results_list:
            return {"avg": 0, "max": 0, "min": 0, "stddev": 0, "count": 0}
        ops = [r.ops_per_second for r in results_list]
        n = len(ops)
        avg = sum(ops) / n
        variance = sum((x - avg) ** 2 for x in ops) / n if n > 0 else 0
        return {
            "avg": avg,
            "max": max(ops),
            "min": min(ops),
            "stddev": sqrt(variance),
            "count": n,
        }

    def _display_comparison(
        self, cpu1_name: str, cpu2_name: str, comparison: dict
    ) -> None:
        stats1 = self._calc_stats(self._cpu_results(cpu1_name))
        stats2 = self._calc_stats(self._cpu_results(cpu2_name))

        # D21: verdict banner — glyph + text, never color alone.
        banner = self.query_one("#verdict_banner", Static)
        delta = float(comparison.get("performance_delta_percent", 0.0))
        winner = str(comparison.get("winner", ""))
        up = theme_token(self.app, "color-delta-up")
        down = theme_token(self.app, "color-delta-down")
        flat = theme_token(self.app, "color-delta-flat")
        if abs(delta) < 0.05:
            banner.update(
                f"[{flat}]─ TIE — no measurable difference between the two CPUs[/{flat}]"
            )
        elif winner == cpu1_name:
            banner.update(
                f"[{up}]WINNER: {cpu1_name} ▲ +{abs(delta):.1f}% "
                f"vs {cpu2_name}[/{up}]"
            )
        else:
            banner.update(
                f"[{up}]WINNER: {cpu2_name} ▲ +{abs(delta):.1f}% "
                f"vs {cpu1_name}[/{up}]"
            )
        banner.display = True

        table = self.query_one("#comparison_table", DataTable)
        # V8: default clear() keeps columns -> DuplicateKey on repeated compare.
        table.clear(columns=True)
        table.add_column("Metric", key="metric")
        table.add_column(cpu1_name[:40], key="cpu1")
        table.add_column(cpu2_name[:40], key="cpu2")
        table.add_column("Δ %", key="delta")

        # Direction semantics: True = higher is better, False = lower is
        # better, None = metadata row (never direction-flagged — D13).
        metrics: list[tuple[str, str, float, float, bool | None]] = [
            ("Average OPS/sec", "avg", stats1["avg"], stats2["avg"], True),
            ("Max OPS/sec", "max", stats1["max"], stats2["max"], True),
            ("Min OPS/sec", "min", stats1["min"], stats2["min"], True),
            ("Std Dev OPS/sec", "stddev", stats1["stddev"], stats2["stddev"], False),
            # D13: Sample Count is metadata, NOT a performance metric.
            ("Sample Count", "count", float(stats1["count"]), float(stats2["count"]), None),
        ]

        for display_name, _key, val1, val2, higher_better in metrics:
            cell1_value = format_large_number(val1)
            cell2_value = format_large_number(val2)

            if higher_better is None:
                delta_cell = "—"  # metadata row: no direction, no color, no glyph
            else:
                delta_pct = ((val2 - val1) / val1 * 100) if val1 else 0.0
                delta_cell = f"{delta_pct:+.1f}%"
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

        # Bar comparison of the two means (plan §4.4).
        bar = self.query_one("#compare_bar_plot", PlotextPlot)
        bar.plt.clear_data()
        bar.plt.bar(
            [cpu1_name[:12], cpu2_name[:12]],
            [stats1["avg"], stats2["avg"]],
        )
        bar.plt.title("Average OPS/sec")
        bar.plt.ylabel("Ops/Second")
        bar.refresh()

    def action_go_back(self) -> None:
        """Navigate back (inherited binding; kept for explicit call sites)."""
        self.navigation.go_back()
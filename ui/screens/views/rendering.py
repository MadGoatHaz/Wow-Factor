# ui/screens/views/rendering.py: ViewBestScoresScreen
# Renders ranked benchmark score tables with gold/silver/bronze styling,
# debounced search filtering, and multi-format export support.

import datetime
from textual.screen import Screen
from textual.app import ComposeResult
from textual.widgets import (
    Static,
    Input,
    Button,
    DataTable,
    Footer,
)
from textual.containers import Container, Horizontal
from typing import TYPE_CHECKING

from ui.shared import app_gradient_ramp, colorize_text_gradient, theme_token, WowFactorHeader

# Import layout optimization utilities for efficient column width calculation
from ui.layout_utils import LayoutOptimizer

# Import core functions for data access and formatting
from core.benchmark import (
    get_best_score_per_machine,
    format_large_number,
)
# R-03 (audit C4 / plan §5.2): typed result contract — this screen never reads
# raw result dict keys again (enforced by tests/test_result_contract.py).
from core.results import BenchmarkResult, filter_results, parse_result

from ..base_screen import BaseScreen

if TYPE_CHECKING:
    from typing import List, Dict, Any

#: Rank cell labels for the top three (plan §2.6: glyph + text, never color
#: alone). Color-rank tokens land with the R-14 design-system pass; until then
#: the medal is conveyed by the ▮ glyph and the ordinal text.
RANK_LABELS = {1: "1ST ▮", 2: "2ND ▮", 3: "3RD ▮"}


class ViewBestScoresScreen(BaseScreen):
    """
    Screen for displaying best scores per machine.
    Features:
    - Ranked display with gold/silver/bronze styling for top 3
    - Debounced search filtering across CPU model, platform, timestamp, and ops/sec
    - Multi-format export (CSV, JSON, XML, YAML)
    """

    def __init__(self) -> None:
        super().__init__()
        self.current_data: list = []
        self.original_all_scores: list = []

    BINDINGS = [
        ("b", "go_back", "Back to Main Menu"),
        ("q", "quit_app", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        with Container(classes="screen-container"):
            yield WowFactorHeader(id="app-header")
            yield Static(colorize_text_gradient("BEST SCORES PER MACHINE", app_gradient_ramp(self.app)), classes="title")
            yield Static("Search:", id="search_label", classes="form-label")
            yield Input(placeholder="Search CPU model, platform, or timestamp...", id="search_input", classes="search-input form-input")
            yield Static("Loading best scores...", id="loading_display")
            yield DataTable(id="best_scores_table", classes="result-table")
            with Horizontal(classes="action-buttons"):
                yield Button("Export", id="export", variant="primary", classes="action-btn")
                yield Button("Back", id="back_to_main_menu", variant="default", classes="action-btn")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("BEST SCORES")
        self.current_data = []
        self.load_data()

    def load_data(self) -> None:
        """Load best scores data from benchmark directory."""
        # Show loading overlay while fetching data
        self.navigation.navigate_to("loading_overlay", message="Loading best scores...")

        try:
            scores = get_best_score_per_machine()
            # R-03: parse through the typed core.results contract (the helper's
            # dicts are nested; parse_result is the single schema-aware gate).
            self.original_all_scores = [
                parsed
                for parsed in (parse_result(s) for s in scores)
                if parsed is not None
            ]
            # Dismiss the loading overlay
            self.navigation.go_back()
            self._update_table_with_scores(self.original_all_scores)
        except Exception as e:
            self.navigation.go_back()
            self._show_error_message()

    def _update_table_with_scores(self, scores: list[BenchmarkResult]) -> None:
        """Update the table with loaded results and apply ranking display.

        R-03 (audit V3/V4): rows render through typed accessors
        (``cpu_model``/``platform``/...) and the rank cell carries the medal
        GLYPH + ordinal text. The old ``table.add_row(..., style=style)`` call
        raised ``TypeError`` — ``DataTable.add_row`` has no ``style``
        parameter — which crashed this screen during row rendering with any
        real data, so Best Scores never opened at all. R-14: medal color now
        arrives as the ``color-rank-*`` token resolved from the active theme
        (glyph + ordinal text remain the primary signal).

        Uses single-pass O(n) column width optimization via LayoutOptimizer.
        Stores the unfiltered dataset in original_all_scores for search filtering.

        Args:
            scores: List of typed :class:`core.results.BenchmarkResult` rows.
        """
        table = self.query_one("#best_scores_table", DataTable)
        # V8 (audit-verified): default clear() keeps columns; re-adding the
        # same keys on every re-render (search, mode change) raised
        # DuplicateKey. columns=True resets them.
        table.clear(columns=True)

        # Store the full unfiltered dataset for search filtering
        # Only set on initial load; do not overwrite when called from _filter_scores
        if not self.original_all_scores:
            self.original_all_scores = list(scores)

        # Add columns
        table.add_column("Rank", key="rank")
        table.add_column("CPU Model", key="processor_model")
        table.add_column("Platform", key="platform")
        table.add_column("Threads", key="num_threads")
        table.add_column("OPS/sec", key="ops_per_second")
        table.add_column("Timestamp", key="timestamp")

        # Sort by ops_per_second descending (typed accessor, never dict keys)
        sorted_scores = sorted(scores, key=lambda r: r.ops_per_second, reverse=True)

        for rank, result in enumerate(sorted_scores, start=1):
            rank_label = RANK_LABELS.get(rank, str(rank))
            if rank in (1, 2, 3):
                # R-14: the color-rank-* token resolved from the ACTIVE theme
                # (markup cannot resolve $names at runtime — verified). The
                # ordinal text + ▮ glyph stay the primary signal: the color is
                # the redundant channel, never the only one (PLAN §2.6).
                rank_hex = theme_token(self.app, f"color-rank-{rank}")
                rank_label = f"[{rank_hex}]{rank_label}[/{rank_hex}]"
            row_data = [
                rank_label,
                result.cpu_model or "Unknown",
                result.platform or "Unknown",
                str(result.num_threads),
                format_large_number(result.ops_per_second),
                result.timestamp or "N/A",
            ]

            table.add_row(*row_data)

        self.current_data = sorted_scores
        # Apply optimized column width calculation using single-pass O(n) algorithm
        self._optimize_table_columns(table, sorted_scores)
        self.query_one("#loading_display", Static).display = False

    def _show_error_message(self) -> None:
        """Show error message if data loading fails."""
        self.navigation.notify("Error loading scores. Please try again.", type="error")

    def _optimize_table_columns(
        self, table: DataTable, data: list[BenchmarkResult]
    ) -> None:
        """Apply optimized column width calculation using LayoutOptimizer.

        Uses single-pass O(n) algorithm instead of legacy O(n*m).

        R-03: LayoutOptimizer reads rows by DataTable column key, so the typed
        results are projected onto a view-model keyed identically to the table
        columns. The old code passed the raw dicts and silently read FLAT keys
        (``row.get("processor_model")``) that never exist in the nested shape,
        so CPU/platform widths always fell back to their base values.

        Args:
            table: DataTable widget to update.
            data: List of typed results for width analysis.
        """
        # Define base column widths matching DEFAULT_WIDTHS in LayoutOptimizer
        base_widths = {
            "rank": 6,
            "processor_model": 30,
            "platform": 25,
            "num_threads": 8,
            "ops_per_second": 14,
            "timestamp": 19,
        }

        # View-model rows: values come from typed accessors only.
        view_rows = [
            {
                "rank": str(rank),
                "processor_model": result.cpu_model,
                "platform": result.platform,
                "num_threads": str(result.num_threads),
                "ops_per_second": format_large_number(result.ops_per_second),
                "timestamp": result.timestamp,
            }
            for rank, result in enumerate(data, start=1)
        ]

        # Calculate optimized widths in single pass
        calculated_widths = LayoutOptimizer.calculate_column_widths(
            view_rows, base_widths, max_rows=200
        )

        # Apply calculated widths to table columns
        for col_key, width in calculated_widths.items():
            try:
                column = table.get_column(col_key)
                if column:
                    column.width = width
            except Exception:
                pass  # Column may not exist yet

    def action_go_back(self) -> None:
        """Navigate back to main menu."""
        self.navigation.go_back()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "export":
            # R-03: current_data holds typed results; exporters consume the
            # nested dict shape, so project through the blessed to_dict().
            self.push_screen_override(
                ExportMenuScreen([r.to_dict() for r in self.current_data])
            )
            event.stop()
        elif event.button.id == "back_to_main_menu":
            self.action_go_back()
            event.stop()
        elif event.button.id == "quit_app":
            self.app.exit()
            event.stop()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Handle search input submission."""
        if event.input.id == "search_input":
            self._filter_scores(event.value)
            event.stop()

    def _filter_scores(self, search_term: str) -> None:
        """Filter results based on search term.

        R-03 (audit DATA_CONTRACT): delegates to ``core.results.filter_results``,
        which searches CPU model, platform, AND timestamp through the typed
        accessors. The old flat field list (``["processor_model", "platform",
        "timestamp"]`` read via ``score.get(field)``) never matched CPU or
        platform because those keys live nested under ``system``.

        Resets to the full dataset when search_term is empty, re-rendering
        the table.

        Args:
            search_term: The text to search for.
        """
        if not search_term:
            # Clear search: restore full dataset from original_all_scores
            self.current_data = list(self.original_all_scores)
            self._update_table_with_scores(self.current_data)
            return

        filtered = filter_results(self.original_all_scores, search_term)
        self.current_data = filtered
        # Re-update table with filtered data
        self._update_table_with_scores(filtered)


class ExportMenuScreen(Screen):
    """Modal export format selection menu for ViewBestScoresScreen."""

    CSS = """
    ExportMenuScreen {
        align: center middle;
    }

    #export-overlay {
        width: 1fr;
        height: 1fr;
        background: black 50%;
    }

    #export-menu {
        dock: center;
        width: 32;
        background: $bg-card;
        border: heavy $border-default;
        padding: 1 2;
    }

    #export-menu .title {
        text-style: bold;
        color: $text-primary;
        text-align: center;
        margin-bottom: 1;
    }

    #export-menu .action-buttons {
        width: 1fr;
        margin-top: 1;
    }

    #export-menu .action-btn {
        width: 1fr;
        margin: 0 1;
    }
    """

    BINDINGS = [
        ("1", "export_csv", "CSV"),
        ("2", "export_json", "JSON"),
        ("3", "export_xml", "XML"),
        ("4", "export_yaml", "YAML"),
        ("escape", "close", "Close"),
    ]

    def __init__(self, data: list) -> None:
        super().__init__()
        self.data = data

    def compose(self) -> ComposeResult:
        yield Static(id="export-overlay")
        with Container(id="export-menu"):
            yield Static("EXPORT FORMAT", classes="title")
            with Horizontal(id="export_buttons", classes="action-buttons"):
                yield Button("CSV", id="export_csv", variant="primary", classes="action-btn")
                yield Button("JSON", id="export_json", variant="primary", classes="action-btn")
                yield Button("XML", id="export_xml", variant="primary", classes="action-btn")
                yield Button("YAML", id="export_yaml", variant="primary", classes="action-btn")
                yield Button("Cancel", id="export_cancel", variant="default", classes="action-btn")

    def _do_export(self, format_type: str) -> None:
        """Execute export and close the menu."""
        try:
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            if format_type == "csv":
                from core.exporters import CsvExporter
                CsvExporter.export(self.data, "best_scores.csv")
            elif format_type == "json":
                from core.exporters import JsonExporter
                JsonExporter.export(self.data, "best_scores.json")
            elif format_type == "xml":
                from core.exporters import XmlExporter
                XmlExporter.export(self.data, f"best_scores_{timestamp}.xml")
            elif format_type == "yaml":
                from core.exporters import YamlExporter
                YamlExporter.export(self.data, f"best_scores_{timestamp}.yaml")
        except Exception:
            pass  # Export errors handled silently for menu context
        finally:
            self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "export_csv":
            self._do_export("csv")
        elif btn_id == "export_json":
            self._do_export("json")
        elif btn_id == "export_xml":
            self._do_export("xml")
        elif btn_id == "export_yaml":
            self._do_export("yaml")
        elif btn_id == "export_cancel":
            self.app.pop_screen()
        event.stop()

    def action_export_csv(self) -> None:
        self._do_export("csv")

    def action_export_json(self) -> None:
        self._do_export("json")

    def action_export_xml(self) -> None:
        self._do_export("xml")

    def action_export_yaml(self) -> None:
        self._do_export("yaml")

    def action_close(self) -> None:
        self.app.pop_screen()
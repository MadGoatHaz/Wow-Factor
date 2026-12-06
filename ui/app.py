"""Main application module for WowFactor TUI."""

import datetime
import logging
import os
from typing import TYPE_CHECKING, List, Dict

if TYPE_CHECKING:
    # Annotation-only import. `core.config` builds a `ConfigManager()` singleton at
    # module scope (it makedirs + reads JSON), so importing it here for real would
    # add import-time side effects to `import ui.app`. A guarded forward reference
    # keeps the `config: "ConfigManager | None"` annotation resolvable for type
    # checkers without changing runtime behaviour.
    from core.config import ConfigManager

import textual
from textual.app import App, ComposeResult
from textual.containers import Container
from textual.widgets import Static, Button

# Import theme system and layout utilities
from ui.theme import CLASSIC_THEME_VARIABLES, DEFAULT_THEME_NAME, build_themes
from ui.layout_utils import DataTableLayoutManager

# Theme resolution policy (PLAN UX-3): WOWFACTOR_THEME env wins over the
# persisted 'theme' setting, which wins over DEFAULT_THEME_NAME ('arcade').
THEME_ENV_VAR = "WOWFACTOR_THEME"
THEME_SETTING_KEY = "theme"

# Motion / presentation preferences (PLAN §2.6.4, §4.7). All default OFF; the
# Settings screen (R-12) writes them through the same JSON store. The reduced-
# motion path is the CONTRACT these keys carry: when `reduced_motion` is true,
# screens must skip CRT overlay, flicker/blink, ceremony animation and any
# set_timer-driven visual pulse. Today ui/ contains no timers or animations at
# all (verified by grep), so the path is plumbing + contract until the
# CRT/ceremony surfaces land; the SettingsScreen reads the same keys.
REDUCED_MOTION_SETTING_KEY = "reduced_motion"
CRT_OVERLAY_SETTING_KEY = "crt_overlay"
CEREMONY_SETTING_KEY = "ceremony"
SOUND_SETTING_KEY = "sound"
MOTION_SETTING_DEFAULTS: dict[str, bool] = {
    REDUCED_MOTION_SETTING_KEY: False,
    CRT_OVERLAY_SETTING_KEY: False,
    CEREMONY_SETTING_KEY: False,
    SOUND_SETTING_KEY: False,
}

from ui.screens.main_menu import MainMenuScreen
from ui.screens.benchmark import RunSingleBenchmarkScreen, RunBatchBenchmarkScreen
from ui.screens.views import ViewBestScoresScreen, CompareCPUScreen, ViewAllScoresScreen
from ui.screens.analytics import AnalyticsScreen, TrendsChartScreen
from ui.screens.cleanup import ClearInvalidScoresResultScreen
from ui.screens.overlay import LoadingOverlay
from ui.screens.confirmation import ClearInvalidScoresConfirmationScreen
from ui.screens.profile_selection import ProfileSelectionScreen
from ui.screens.profile_creation import ProfileCreationScreen
from ui.navigation import NavigationManager


class DataExportMixin:
    """Mixin to provide CSV, JSON, XML, and YAML export functionality to Screens."""

    def export_data(self, data: List[Dict], table, export_type: str, filename_prefix: str) -> None:
        """
        Main entry point for exporting data.
        
        Args:
            data: List of dictionaries (source of truth for JSON).
            table: DataTable instance (source of truth for CSV columns).
            export_type: 'csv', 'json', 'xml', or 'yaml'.
            filename_prefix: Prefix for the output filename.
        """
        if not data and (not table or not table.rows):
             if self.query("DataTable"): # Check if table exists in hierarchy
                self.query_one("#loading_display", Static).update("[yellow]No data to export.[/yellow]")
                self.query_one("#loading_display", Static).display = True
             return

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{filename_prefix}_{timestamp}.{export_type}"
        
        try:
            if export_type == 'csv':
                self._write_csv(table, filename)
            elif export_type == 'json':
                self._write_json(data, filename)
            elif export_type == 'xml':
                from core.exporters import XmlExporter
                XmlExporter.export(data, filename)
            elif export_type == 'yaml':
                from core.exporters import YamlExporter
                YamlExporter.export(data, filename)
            else:
                logging.error(f"Unknown export type: {export_type}")
                return

            self.query_one("#loading_display", Static).update(f"[green]Exported to {filename}[/green]")
            self.query_one("#loading_display", Static).display = True

        except PermissionError as e:
            self.query_one("#loading_display", Static).update(f"[red]Permission denied: {filename}[/red]")
            self.query_one("#loading_display", Static).display = True
            logging.error(f"Permission error during export: {e}")
        except OSError as e:
            self.query_one("#loading_display", Static).update(f"[red]OS error: {str(e)}[/red]")
            self.query_one("#loading_display", Static).display = True
            logging.error(f"OS error during export: {e}")
        except Exception as e:
            self.query_one("#loading_display", Static).update(f"[red]Export failed: {str(e)}[/red]")
            self.query_one("#loading_display", Static).display = True
            logging.error(f"Export failed: {e}")

    def _write_csv(self, table, filename: str) -> None:
        import csv
        import re
        
        with open(filename, 'w', newline='', encoding='utf-8') as csvfile:
            writer = csv.writer(csvfile)
            
            # Write header row based on table column labels
            headers = [str(col.label) for col in table.columns.values()]
            writer.writerow(headers)
            
            # Write data rows
            for row in table.rows:
                row_values = []
                for key in table.columns.keys():
                    cell_value = table.get_cell(row, key)
                    # Strip Textual markup (e.g. [bold]text[/]) using regex
                    clean_value = re.sub(r'\[.*?\]', '', str(cell_value))
                    row_values.append(clean_value)
                writer.writerow(row_values)

    def _write_json(self, data: List[Dict], filename: str) -> None:
        import json
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4)

    def _write_xml(self, data: List[Dict], filename: str) -> None:
        from core.exporters import XmlExporter
        XmlExporter.export(data, filename)

    def _write_yaml(self, data: List[Dict], filename: str) -> None:
        from core.exporters import YamlExporter
        YamlExporter.export(data, filename)


class WowFactorTUI(App):
    """Main TUI application for WowFactor."""
    
    SCREENS = {
        "main_menu": MainMenuScreen,
        "run_single_benchmark": RunSingleBenchmarkScreen,
        "run_batch_benchmark": RunBatchBenchmarkScreen,
        "view_best_scores": ViewBestScoresScreen,
        "compare_cpu": CompareCPUScreen,
        "view_all_scores": ViewAllScoresScreen,
        "clear_invalid_confirm": ClearInvalidScoresConfirmationScreen,
        "clear_invalid_result": ClearInvalidScoresResultScreen,
        "profile_selection": ProfileSelectionScreen,
        "profile_creation": ProfileCreationScreen,
        "analytics": AnalyticsScreen,
        "trends_chart": TrendsChartScreen,
        "loading_overlay": LoadingOverlay,
    }
    
    CSS_PATH = "styles.tcss"  # Load theme stylesheet
    
    def __init__(self, config: "ConfigManager | None" = None) -> None:
        super().__init__()
        if config is None:
            from core.config import config_manager as config
        self.config_manager = config
        # Register the three WowFactor themes, then activate one
        # (WOWFACTOR_THEME env > persisted setting > default 'arcade').
        self._register_wowfactor_themes()
        self.theme = self._resolve_theme_name()
        self.navigation = NavigationManager()
        # Initialize layout manager for optimized column width calculations
        self.layout_manager = DataTableLayoutManager()

    def _register_wowfactor_themes(self) -> None:
        """Register the arcade / high-contrast / classic themes (PLAN UX-3)."""
        for theme in build_themes().values():
            self.register_theme(theme)
        if not textual.__version__.startswith("8."):
            logging.warning(
                "WowFactor TUI is verified against Textual 8.x (running %s); "
                "theme rendering may differ.",
                textual.__version__,
            )

    def _resolve_theme_name(self) -> str:
        """Resolve the active theme name.

        Priority: WOWFACTOR_THEME env var > persisted 'theme' setting >
        DEFAULT_THEME_NAME ('arcade'). Invalid values fall back with a warning.
        """
        registered = set(build_themes())
        env_theme = os.environ.get(THEME_ENV_VAR, "").strip()
        if env_theme:
            if env_theme in registered:
                return env_theme
            logging.warning(
                "Ignoring %s=%r (not a WowFactor theme; valid: %s)",
                THEME_ENV_VAR,
                env_theme,
                ", ".join(sorted(registered)),
            )
        saved = self.config_manager.get_setting(THEME_SETTING_KEY)
        if isinstance(saved, str):
            if saved in registered:
                return saved
            logging.warning(
                "Ignoring persisted theme %r (not a WowFactor theme)", saved
            )
        return DEFAULT_THEME_NAME

    @property
    def reduced_motion(self) -> bool:
        """True when the user opted out of motion (PLAN §2.6.4).

        Screens consult this before scheduling any visual pulse, CRT overlay
        or ceremony animation. Read live (not cached) so the Settings screen
        can flip it at runtime.
        """
        return bool(
            self.config_manager.get_setting(REDUCED_MOTION_SETTING_KEY, False)
        )

    def get_theme_variable_defaults(self) -> dict[str, str]:
        """Classic palette as the fallback pool for every TCSS token.

        Ensures ui/styles.tcss resolves even under themes that omit our
        custom keys (e.g. built-in Textual themes).
        """
        return dict(CLASSIC_THEME_VARIABLES)

    def on_mount(self) -> None:
        self.navigation.initialize(self)
        self.push_screen("main_menu")

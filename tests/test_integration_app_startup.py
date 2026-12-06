"""Integration tests for app startup, CSS parsing, and screen initialization.

These tests verify the application can START and basic initialization works.
They catch bugs that unit tests miss: invalid CSS, missing screens, broken compose,
and navigation initialization failures.
"""

import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch

project_root = Path(__file__).parent.parent


class TestCSSParsing:
    """Tests verifying the CSS file is valid and parseable."""

    def test_css_parses_without_error(self):
        """TCSS file must parse without raising StylesheetParseError.

        Catches the bug where CSS contains invalid syntax that only manifests
        at Textual runtime, not at import time. Parsed with the classic
        theme's variable pool: since the arcade-theme migration, token
        values are supplied by ui/theme.py (Theme.variables /
        get_theme_variable_defaults) instead of file-level definitions.
        """
        from textual.css.stylesheet import Stylesheet

        from ui.theme import CLASSIC_THEME_VARIABLES

        ss = Stylesheet(variables=CLASSIC_THEME_VARIABLES)
        css_path = project_root / "ui" / "styles.tcss"
        ss.read(str(css_path))

        rules = list(ss.rules)
        assert len(rules) > 0, "TCSS must have at least one parseable rule"

    def test_css_has_minimum_rules(self):
        """TCSS file must contain a meaningful number of style rules."""
        from textual.css.stylesheet import Stylesheet

        from ui.theme import CLASSIC_THEME_VARIABLES

        ss = Stylesheet(variables=CLASSIC_THEME_VARIABLES)
        css_path = project_root / "ui" / "styles.tcss"
        ss.read(str(css_path))

        rules = list(ss.rules)
        assert len(rules) >= 5, f"Expected at least 5 CSS rules, got {len(rules)}"

    def test_no_python_docstring_in_tcss(self):
        """TCSS file must not start with a Python triple-quote docstring.

        Catches the bug where the CSS file accidentally contains a Python
        docstring block.
        """
        css_path = project_root / "ui" / "styles.tcss"
        with open(css_path) as f:
            content = f.read().strip()

        for line in content.split('\n'):
            stripped = line.strip()
            if not stripped.startswith('//') and stripped:
                assert not stripped.startswith('"""'), \
                    f"TCSS file must not start with Python docstring. First non-comment line: {stripped}"
                break

    def test_tcss_file_exists_and_is_not_empty(self):
        """The TCSS file must exist and contain content."""
        css_path = project_root / "ui" / "styles.tcss"
        assert css_path.exists(), "TCSS file must exist at ui/styles.tcss"
        assert css_path.stat().st_size > 0, "TCSS file must not be empty"


class TestAppInstantiation:
    """Tests verifying the WowFactorTUI app creates correctly."""

    def test_app_creates_without_error(self):
        """App instantiates with no exceptions.

        FIX-D30: the ``layout_manager`` hasattr assertion that used to sit here
        pinned a class with ZERO callers (``DataTableLayoutManager``). It is
        deleted; this now asserts the LIVE surface the app actually exposes.
        """
        from ui.app import WowFactorTUI

        app = WowFactorTUI()
        assert app is not None
        assert hasattr(app, 'navigation')
        assert not hasattr(app, 'layout_manager')

    def test_app_has_css_path(self):
        """App.CSS_PATH points to 'styles.tcss' (relative path)."""
        from ui.app import WowFactorTUI

        assert WowFactorTUI.CSS_PATH == "styles.tcss"

    def test_app_has_all_required_screen_types(self):
        """The consolidated registry: 8 screens + 2 modals (plan §3.2).

        R-04..R-13 merged 14 screens into this set; the old 13-key registry
        (run_single/run_batch/view_best/view_all/analytics/trends_chart/
        profile_selection/profile_creation/clear_invalid_confirm/
        clear_invalid_result/loading_overlay) is gone.
        """
        from ui.app import WowFactorTUI

        expected = {
            "main_menu", "run", "scores", "compare", "insights",
            "profiles", "settings", "help",   # 8 screens
            "confirm", "goto",                # 2 modals
        }
        assert set(WowFactorTUI.SCREENS.keys()) == expected
        assert len(WowFactorTUI.SCREENS) == 10

    def test_registry_values_are_screen_classes(self):
        """Every registry value is a concrete Screen/ModalScreen subclass."""
        from textual.screen import ModalScreen, Screen

        from ui.app import WowFactorTUI

        for key, cls in WowFactorTUI.SCREENS.items():
            assert isinstance(cls, type), f"{key}: registry value is not a class"
            assert issubclass(cls, (Screen, ModalScreen)), (
                f"{key}: {cls.__name__} is not a Screen/ModalScreen"
            )
        modal_keys = {
            key for key, cls in WowFactorTUI.SCREENS.items()
            if issubclass(cls, ModalScreen)
        }
        assert modal_keys == {"confirm", "goto"}

    def test_app_has_navigation_manager(self):
        """App instance creates with a NavigationManager attached."""
        from ui.app import WowFactorTUI

        app = WowFactorTUI()
        nav = app.navigation
        assert nav is not None
        assert type(nav).__name__ == "NavigationManager"


class TestScreenImport:
    """Tests verifying all consolidated screen classes import + instantiate."""

    def test_main_menu_import_and_instantiate(self):
        """MainMenuScreen can be imported and instantiated."""
        from ui.screens.main_menu import MainMenuScreen

        screen = MainMenuScreen()
        assert screen is not None

    def test_benchmark_screen_import_and_instantiate(self):
        """The merged run screen (SINGLE|BATCH) instantiates."""
        from ui.screens.benchmark import BenchmarkScreen

        assert BenchmarkScreen() is not None

    def test_view_screens_import_and_instantiate(self):
        """The views package carries only the repaired CompareCPUScreen."""
        from ui.screens.views import CompareCPUScreen

        assert CompareCPUScreen() is not None

    def test_scores_screen_import_and_instantiate(self):
        from ui.screens.scores import ScoresScreen

        assert ScoresScreen() is not None

    def test_insights_screen_import_and_instantiate(self):
        """The merged analytics+trends screen instantiates."""
        from ui.screens.analytics import InsightsScreen

        assert InsightsScreen() is not None

    def test_profiles_screen_import_and_instantiate(self):
        from ui.screens.profiles import ProfilesScreen

        assert ProfilesScreen() is not None

    def test_settings_and_help_import_and_instantiate(self):
        from ui.screens.settings import SettingsScreen
        from ui.screens.help import HelpScreen

        assert SettingsScreen() is not None
        assert HelpScreen() is not None

    def test_modals_import_and_instantiate(self):
        """ConfirmModal/GotoPageModal are ModalScreens with real contracts."""
        from textual.screen import ModalScreen

        from ui.screens.confirmation import ConfirmModal
        from ui.screens.goto import GotoPageModal

        modal = ConfirmModal(title="T", body="B", action="QUIT")
        goto = GotoPageModal(total_pages=3)
        assert isinstance(modal, ModalScreen)
        assert isinstance(goto, ModalScreen)
        assert modal._action == "QUIT"
        assert goto._total_pages == 3

    def test_deleted_screens_stay_deleted(self):
        """C5: the consolidated-away screens must not come back."""
        import importlib

        for module_name in (
            "ui.screens.overlay",
            "ui.screens.cleanup",
            "ui.screens.profile_selection",
            "ui.screens.profile_creation",
            "ui.screens.views.rendering",
            "ui.screens.views.navigation",
        ):
            with pytest.raises(ModuleNotFoundError):
                importlib.import_module(module_name)


class TestNavigationInitialization:
    """Tests verifying navigation manager initializes correctly."""

    def test_nav_manager_singleton_behavior(self):
        """Multiple NavigationManager() calls return the same instance."""
        from ui.navigation import NavigationManager

        NavigationManager._instance = None
        NavigationManager._app = None

        nav1 = NavigationManager()
        nav2 = NavigationManager()
        assert nav1 is nav2, "NavigationManager must be a singleton"

    def test_nav_manager_requires_initialize(self):
        """NavigationManager.app property raises RuntimeError before initialize()."""
        from ui.navigation import NavigationManager

        NavigationManager._instance = None
        NavigationManager._app = None

        nav = NavigationManager()
        with pytest.raises(RuntimeError, match="not initialized"):
            _ = nav.app

    def test_nav_manager_initialize_sets_app(self):
        """After initialize(), nav.app returns the app."""
        from ui.navigation import NavigationManager

        NavigationManager._instance = None
        NavigationManager._app = None

        nav = NavigationManager()
        mock_app = MagicMock()
        mock_app.SCREENS = {"main_menu": MagicMock}
        nav.initialize(mock_app)
        assert nav.app is mock_app

    def test_nav_manager_go_back_no_crash_with_empty_stack(self):
        """go_back must not crash when app.screen_stack is empty."""
        from ui.navigation import NavigationManager

        NavigationManager._instance = None
        NavigationManager._app = None

        nav = NavigationManager()
        mock_app = MagicMock()
        mock_app.screen_stack = []
        mock_app.SCREENS = {"main_menu": MagicMock}
        nav.initialize(mock_app)

        nav.go_back()

    def test_nav_manager_go_back_no_crash_with_one_screen(self):
        """go_back must not crash when only one screen is on the stack."""
        from ui.navigation import NavigationManager

        NavigationManager._instance = None
        NavigationManager._app = None

        nav = NavigationManager()
        mock_app = MagicMock()
        mock_app.screen_stack = [MagicMock()]
        mock_app.SCREENS = {"main_menu": MagicMock}
        nav.initialize(mock_app)

        nav.go_back()
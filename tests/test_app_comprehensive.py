"""Comprehensive app entry path tests for WowFactor TUI.

Covers:
- App instantiation
- All screen instantiation
- Navigation manager
- Worker creation (mocked)
- Screen compose methods
- Data export mixin
- Shared components
- Theme system
- CSS file validation
- Message classes
"""

import pytest
import os
import io
from unittest.mock import MagicMock, patch, PropertyMock

# ============================================================================
# App Tests
# ============================================================================


class TestAppInstantiation:
    """Tests for WowFactorTUI app instantiation and core attributes."""

    def test_app_instantiates(self):
        """App can be instantiated without errors."""
        from ui.app import WowFactorTUI
        app = WowFactorTUI()
        assert app is not None
        assert hasattr(app, 'navigation')

    def test_app_has_css_path(self):
        """App has CSS_PATH defined and points to styles.tcss."""
        from ui.app import WowFactorTUI
        assert WowFactorTUI.CSS_PATH == "styles.tcss"

    def test_app_screen_registry(self):
        """App has the consolidated registry (R-04..R-13: 8 screens + 2 modals)."""
        from ui.app import WowFactorTUI
        expected = {
            "main_menu", "run", "scores", "compare", "insights",
            "profiles", "settings", "help",
            "confirm", "goto",
        }
        assert set(WowFactorTUI.SCREENS.keys()) == expected

    def test_app_screen_count(self):
        """App SCREENS dict has exactly 10 entries (8 screens + 2 modals)."""
        from ui.app import WowFactorTUI
        assert len(WowFactorTUI.SCREENS) == 10

    def test_app_has_no_dead_layout_manager(self):
        """FIX-D30: the dead ``layout_manager`` is GONE, and the live width
        path still works.

        This used to be ``assert hasattr(app, 'layout_manager')`` — an
        assertion that pinned dead code in place. ``DataTableLayoutManager``
        had zero callers; the attribute was written once and never read. The
        replacement asserts the two things that actually matter: the zombie is
        deleted, and ``LayoutOptimizer.calculate_column_widths`` — the real
        width calculator ``ui/screens/scores.py`` calls — still returns sane
        widths for real data.
        """
        from ui.app import WowFactorTUI
        from ui.layout_utils import LayoutOptimizer

        app = WowFactorTUI()
        assert not hasattr(app, 'layout_manager')

        import ui.layout_utils as layout_utils
        assert not hasattr(layout_utils, 'DataTableLayoutManager')

        widths = LayoutOptimizer.calculate_column_widths(
            [{"ops": "1,234,567"}, {"ops": "99"}],
            {"ops": 12, "cpu": 20},
        )
        assert set(widths) == {"ops", "cpu"}
        assert all(isinstance(w, int) and w > 0 for w in widths.values())

    def test_app_on_mount_defines_push_screen(self):
        """App on_mount calls navigation.initialize and push_screen."""
        from ui.app import WowFactorTUI
        app = WowFactorTUI()
        # on_mount should call self.navigation.initialize(self)
        # and self.push_screen("main_menu"). Verify navigation exists.
        assert app.navigation is not None


# ============================================================================
# Screen Instantiation Tests
# ============================================================================


class TestScreenInstantiation:
    """Every consolidated screen class instantiates without error (R-04..R-13)."""

    def test_main_menu_screen(self):
        from ui.screens.main_menu import MainMenuScreen
        screen = MainMenuScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_benchmark_screen(self):
        from ui.screens.benchmark import BenchmarkScreen
        screen = BenchmarkScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_scores_screen(self):
        from ui.screens.scores import ScoresScreen
        screen = ScoresScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_compare_cpu_screen(self):
        from ui.screens.views.charts import CompareCPUScreen
        screen = CompareCPUScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_insights_screen(self):
        from ui.screens.analytics import InsightsScreen
        screen = InsightsScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_profiles_screen(self):
        from ui.screens.profiles import ProfilesScreen
        screen = ProfilesScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_settings_screen(self):
        from ui.screens.settings import SettingsScreen
        screen = SettingsScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_help_screen(self):
        from ui.screens.help import HelpScreen
        screen = HelpScreen()
        assert screen is not None
        assert hasattr(screen, 'compose')

    def test_confirm_modal(self):
        from ui.screens.confirmation import ConfirmModal
        modal = ConfirmModal(title="T", body="B", action="QUIT")
        assert modal is not None
        assert modal._action == "QUIT"

    def test_goto_modal(self):
        from ui.screens.goto import GotoPageModal
        modal = GotoPageModal(total_pages=7)
        assert modal is not None
        assert modal._total_pages == 7

    def test_deleted_screens_stay_deleted(self):
        """C5: the consolidated-away screens must not come back."""
        import importlib
        import pytest as _pytest
        for module_name in (
            "ui.screens.overlay",
            "ui.screens.cleanup",
            "ui.screens.profile_selection",
            "ui.screens.profile_creation",
            "ui.screens.views.rendering",
            "ui.screens.views.navigation",
            "ui.notifications",
        ):
            with _pytest.raises(ModuleNotFoundError):
                importlib.import_module(module_name)


# ============================================================================
# Worker Creation Tests (mocked)
# ============================================================================


class TestWorkerCreation:
    """Workers are created correctly (mocked to avoid actual work).

    R-04..R-13: the old load_data()/load_available_cpus()/stop_benchmark_run()
    surfaces are gone — data loads run on threaded workers (R-05) and Stop is
    the cooperative stop event (R-10). Behaviour coverage lives in
    test_threading_ui_integration.py / test_result_consumption.py; these are
    structural guards on the consolidated API.
    """

    def test_screen_has_run_worker(self):
        """All screens inherit run_worker from Textual Screen."""
        from ui.screens.main_menu import MainMenuScreen
        screen = MainMenuScreen()
        assert hasattr(screen, 'run_worker')

    @patch('ui.screens.benchmark.BenchmarkScreen.run_worker')
    def test_benchmark_worker_callable(self, mock_run_worker):
        """BenchmarkScreen.run_worker is called with a callable."""
        from ui.screens.benchmark import BenchmarkScreen
        screen = BenchmarkScreen()
        mock_worker = MagicMock()
        mock_run_worker.return_value = mock_worker
        screen.run_worker(
            lambda: None,
            thread=True,
            group="benchmark_workers",
        )
        call_args = mock_run_worker.call_args
        assert call_args is not None
        assert callable(call_args[0][0])

    def test_scores_screen_has_threaded_load_worker(self):
        """R-05: the scores screen loads on a threaded worker."""
        from ui.screens.scores import ScoresScreen
        screen = ScoresScreen()
        assert hasattr(screen, '_load_worker')
        assert callable(screen._load_worker)

    def test_insights_screen_has_threaded_load_worker(self):
        from ui.screens.analytics import InsightsScreen
        screen = InsightsScreen()
        assert hasattr(screen, '_load_worker')
        assert callable(screen._load_worker)

    def test_benchmark_has_stop_action(self):
        """R-10: Stop is action_stop_benchmark (cooperative stop event)."""
        from ui.screens.benchmark import BenchmarkScreen
        screen = BenchmarkScreen()
        assert hasattr(screen, 'action_stop_benchmark')
        assert callable(screen.action_stop_benchmark)

    async def test_benchmark_stop_sets_cooperative_event(self):
        """The stop action sets the threading.Event the workload checks.

        Mounted under a pilot: the action updates real widgets (query_one
        needs an active app context).
        """
        import threading

        from conftest import pilot_app
        from ui.screens.benchmark import BenchmarkScreen

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen._stop_event = threading.Event()
            screen._run_active = True
            screen.action_stop_benchmark()
            assert screen._stop_event.is_set()


# ============================================================================
# Navigation Tests
# ============================================================================


class TestNavigation:
    """Navigation manager works correctly."""

    def test_navigation_singleton(self):
        """NavigationManager is a singleton (session-scoped via conftest)."""
        from ui.navigation import NavigationManager
        # conftest initializes it once per session
        nav = NavigationManager()
        assert nav is not None

    def test_navigation_has_navigate_to(self):
        """NavigationManager has navigate_to method."""
        from ui.navigation import NavigationManager
        nav = NavigationManager()
        assert hasattr(nav, 'navigate_to')
        assert callable(nav.navigate_to)

    def test_navigation_has_go_back(self):
        """NavigationManager has go_back method."""
        from ui.navigation import NavigationManager
        nav = NavigationManager()
        assert hasattr(nav, 'go_back')
        assert callable(nav.go_back)

    def test_navigation_notify_wrapper_is_deleted(self):
        """R-04: the swallow-wrapper is gone — screens call app.notify()."""
        from ui.navigation import NavigationManager
        nav = NavigationManager()
        assert not hasattr(nav, 'notify')

    def test_navigation_reset_to_main_is_deleted(self):
        """R-04..R-13: reset_to_main was dead (audit C5) — deleted."""
        from ui.navigation import NavigationManager
        nav = NavigationManager()
        assert not hasattr(nav, 'reset_to_main')

    def test_navigation_navigate_to_unknown_screen(self):
        """navigate_to raises ValueError for unknown screen name."""
        from ui.navigation import NavigationManager
        nav = NavigationManager()
        # With conftest's mock app, an unknown screen should raise
        with pytest.raises(ValueError):
            nav.navigate_to("nonexistent_screen")


# ============================================================================
# Data Export Mixin Tests
# ============================================================================


class TestDataExport:
    """R-07: DataExportMixin is DELETED; export lives in core.exporters.

    The mixin was "mixed into NOTHING" (audit V10) — every screen's
    ``self.export_data(...)`` call raised AttributeError. The replacement is
    ``core.exporters.export_results`` (one path, data/exports/, timestamped
    names, real errors); behaviour coverage lives in test_export_functionality.py
    and test_export_improvements.py.
    """

    def test_data_export_mixin_is_deleted(self):
        import ui.app as app_module
        assert not hasattr(app_module, 'DataExportMixin')

    def test_app_has_no_export_data_method(self):
        from ui.app import WowFactorTUI
        assert not hasattr(WowFactorTUI, 'export_data')

    def test_core_export_pipeline_exists(self):
        from core.exporters import export_results
        assert callable(export_results)

    async def test_screen_export_goes_through_core(
        self, nested_results_corpus, tmp_path, monkeypatch
    ):
        """BEHAVIOUR (plan §8.3): the scores screen's export writes a real,
        timestamped file through ``core.exporters.export_results``.

        The old assertion grepped ``inspect.getsource(scores_module)`` — it
        passed on broken code and failed on good refactors. This pilot drives
        the real screen: load -> Export -> a file lands in the redirected
        EXPORT_DIR with the core naming contract.
        """
        import core.exporters as exporters_module
        from conftest import pause_until, pilot_app, wowfactor_app
        from textual.widgets import DataTable
        from ui.screens.scores import ScoresScreen

        export_dir = tmp_path / "exports"
        monkeypatch.setattr(exporters_module, "EXPORT_DIR", str(export_dir))

        app = wowfactor_app()
        async with pilot_app(app=app, screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(
                pilot,
                lambda: screen.query_one("#scores_table", DataTable).row_count > 0,
            )
            screen.action_export()
            # The export runs on a threaded worker; _exporting flips back in
            # _export_done via call_from_thread.
            await pause_until(pilot, lambda: not screen._exporting)
            await pilot.pause()

        written = sorted(export_dir.glob("best_scores_*.csv"))
        assert len(written) == 1, f"expected one timestamped CSV, got {written}"
        assert written[0].stat().st_size > 0


# ============================================================================
# Shared Components Tests
# ============================================================================


class TestSharedComponents:
    """Shared UI components work correctly."""

    def test_wowfactor_header_exists(self):
        from ui.shared import WowFactorHeader
        header = WowFactorHeader()
        assert header is not None
        assert hasattr(header, 'update_title')
        assert hasattr(header, '_render_header')

    def test_gradient_ramp_is_theme_derived(self):
        """R-14: the header ramp resolves from theme variables, not a
        module-level classic-hex constant (audit DESIGN_SYSTEM item 6)."""
        from ui.shared import GRADIENT_TOKEN_ORDER, gradient_ramp
        from ui.theme import ARCADE_THEME_VARIABLES, CLASSIC_THEME_VARIABLES
        arcade = gradient_ramp(ARCADE_THEME_VARIABLES)
        classic = gradient_ramp(CLASSIC_THEME_VARIABLES)
        assert len(arcade) == len(GRADIENT_TOKEN_ORDER)
        assert arcade != classic  # the header differs per theme
        assert all(v.startswith("#") for v in arcade)

    def test_colorize_text_gradient_basic(self):
        from ui.shared import colorize_text_gradient, gradient_ramp
        from ui.theme import ARCADE_THEME_VARIABLES
        result = colorize_text_gradient(
            "test", gradient_ramp(ARCADE_THEME_VARIABLES)
        )
        assert isinstance(result, str)
        # Should contain color markup
        assert "[#" in result

    def test_colorize_text_gradient_empty_text(self):
        from ui.shared import colorize_text_gradient, gradient_ramp
        from ui.theme import ARCADE_THEME_VARIABLES
        result = colorize_text_gradient(
            "", gradient_ramp(ARCADE_THEME_VARIABLES)
        )
        assert result == ""

    def test_colorize_text_gradient_empty_colors(self):
        from ui.shared import colorize_text_gradient
        result = colorize_text_gradient("test", [])
        assert result == "test"

    def test_clear_invalid_screens_are_deleted(self):
        """R-06: the bespoke confirm/result screens are gone; the generic
        ConfirmModal + app.notify() replaced them."""
        import ui.screens.confirmation as confirmation
        assert not hasattr(confirmation, 'ClearInvalidScoresConfirmationScreen')
        assert not hasattr(confirmation, 'ClearInvalidScoresConfirmed')
        import importlib
        import pytest as _pytest
        with _pytest.raises(ModuleNotFoundError):
            importlib.import_module("ui.screens.cleanup")

    def test_loading_overlay_is_deleted(self):
        """R-05: the racy fake overlay is gone (push/pop race, V11)."""
        import importlib
        import pytest as _pytest
        with _pytest.raises(ModuleNotFoundError):
            importlib.import_module("ui.screens.overlay")


# ============================================================================
# Theme System Tests
# ============================================================================


class TestThemeSystem:
    """Theme tokens are correctly defined."""

    def test_color_palette_exists(self):
        from ui.theme import ColorPalette
        assert hasattr(ColorPalette, 'PRIMARY_CYAN')
        assert hasattr(ColorPalette, 'BG_DARK')
        assert hasattr(ColorPalette, 'TEXT_PRIMARY')

    def test_color_palette_values_are_hex(self):
        from ui.theme import ColorPalette
        assert ColorPalette.PRIMARY_CYAN.startswith('#')
        assert ColorPalette.SUCCESS_GREEN.startswith('#')
        assert ColorPalette.ERROR_RED.startswith('#')

    def test_color_palette_get_rgb(self):
        from ui.theme import ColorPalette
        rgb = ColorPalette.get_rgb("#06b6d4")
        assert isinstance(rgb, tuple)
        assert len(rgb) == 3
        assert rgb == (6, 182, 212)

    def test_color_palette_get_css_rgb(self):
        from ui.theme import ColorPalette
        css = ColorPalette.get_css_rgb("#06b6d4")
        assert isinstance(css, str)
        assert "rgb" in css

    # R-14 (plan §8.1 anti-pattern #2): the five hasattr-on-dead-code tests
    # for SpacingScale/Typography are DELETED. Those classes were never
    # imported by any module; the scale they faked now exists as real tokens
    # (space-1..space-6, font-weight-emphasis), asserted in
    # tests/test_design_system.py::TestDesignSystemTokens.


# ============================================================================
# CSS File Validation
# ============================================================================


class TestCSSValidation:
    """TCSS file is valid and parseable."""

    def test_styles_tcss_exists(self):
        assert os.path.exists('ui/styles.tcss')

    def test_styles_tcss_is_not_empty(self):
        with open('ui/styles.tcss') as f:
            content = f.read()
        assert len(content.strip()) > 0

    def test_styles_tcss_no_python_docstring(self):
        with open('ui/styles.tcss') as f:
            first_line = f.readline().strip()
        assert not first_line.startswith('"""'), \
            "TCSS must not start with Python docstring"

    def test_styles_tcss_parseable(self):
        from textual.css.stylesheet import Stylesheet
        ss = Stylesheet()
        ss.read('ui/styles.tcss')
        # Stylesheet loaded without raising


# ============================================================================
# Messages Tests
# ============================================================================


class TestMessages:
    """Custom message classes work correctly."""

    def test_benchmark_progress_message(self):
        from ui.messages import BenchmarkProgress
        msg = BenchmarkProgress(100, 50.0)
        assert msg.total_ops == 100
        assert msg.ops_per_second == 50.0

    def test_benchmark_completion_message(self):
        from ui.messages import BenchmarkCompletion
        msg = BenchmarkCompletion({"result": 42})
        assert msg.result_data == {"result": 42}
        assert msg.interrupted is False

    def test_benchmark_completion_interrupted(self):
        from ui.messages import BenchmarkCompletion
        msg = BenchmarkCompletion({"error": "test"}, interrupted=True)
        assert msg.interrupted is True

    def test_batch_benchmark_progress_message(self):
        from ui.messages import BatchBenchmarkProgress
        msg = BatchBenchmarkProgress(1, 5, 100, 50.0)
        assert msg.batch_run_number == 1
        assert msg.total_batch_runs == 5
        assert msg.total_ops == 100
        assert msg.ops_per_second == 50.0

    def test_batch_benchmark_completion_message(self):
        from ui.messages import BatchBenchmarkCompletion
        msg = BatchBenchmarkCompletion([{"result": 1}], 5)
        assert msg.results == [{"result": 1}]
        assert msg.total_batch_runs == 5
        assert msg.interrupted is False

    def test_batch_benchmark_completion_interrupted(self):
        from ui.messages import BatchBenchmarkCompletion
        msg = BatchBenchmarkCompletion([], 5, interrupted=True)
        assert msg.interrupted is True

    def test_cooldown_message(self):
        from ui.messages import CooldownMessage
        msg = CooldownMessage(2, 5, 3)
        assert msg.current_batch_run == 2
        assert msg.total_batch_runs == 5
        assert msg.cooldown_seconds == 3

    def test_data_load_messages_are_deleted(self):
        """R-04..R-13: DataLoadComplete/DataLoadError were dead (nothing
        imported them; analytics.py carried duplicate copies). Deleted."""
        import ui.messages as messages_module
        assert not hasattr(messages_module, 'DataLoadComplete')
        assert not hasattr(messages_module, 'DataLoadError')

    def test_profile_created_message_is_a_real_message(self):
        """R-11: ProfileCreatedMessage moved to ui.messages and is now a
        real textual.message.Message (the old plain class was never delivered)."""
        from textual.message import Message
        from ui.messages import ProfileCreatedMessage
        msg = ProfileCreatedMessage("My Profile")
        assert isinstance(msg, Message)
        assert msg.profile_name == "My Profile"
        assert msg.handler_name == "on_profile_created"


# ============================================================================
# Base Screen Tests
# ============================================================================


class TestBaseScreen:
    """Base screen classes work correctly."""

    def test_base_screen_inherits_screen(self):
        from ui.screens.base_screen import BaseScreen
        from textual.screen import Screen
        assert issubclass(BaseScreen, Screen)

    def test_screen_with_services_mixin(self):
        from ui.screens.base_screen import ScreenWithServices
        # R-16 (§8.1): the hasattr assertions on `services` / `get_service` /
        # `has_service` are GONE — they enshrined the D15 dead DI surface
        # (`from core import _registry` raised ImportError on every access;
        # the core/services package was deleted with it). The live member is
        # `navigation`, which every screen uses.
        assert hasattr(ScreenWithServices, 'navigation')
        assert not hasattr(ScreenWithServices, 'services')
        assert not hasattr(ScreenWithServices, 'get_service')
        assert not hasattr(ScreenWithServices, 'has_service')


# ============================================================================
# Screen Compose Tests
# ============================================================================


class TestScreenCompose:
    """Every consolidated screen's compose() exists and yields widgets.

    The pre-revamp file carried one pilot per OLD screen (RunSingle/RunBatch,
    ViewBest/ViewAll, Analytics/Trends, ClearInvalid*, ProfileSelection,
    LoadingOverlay). Mount coverage for the consolidated eight lives in
    test_pilot_harness.py::test_screen_mounts_under_the_harness; modal
    mounting lives in test_i5_footer.py. What stays here is the structural
    guard over the WHOLE registry: every registered screen class defines a
    compose method, and the deleted surfaces stay deleted.
    """

    @pytest.fixture(autouse=True)
    def _reset_nav(self):
        """Reset NavigationManager singleton before each test."""
        from ui.navigation import NavigationManager
        NavigationManager._instance = None
        yield
        NavigationManager._instance = None

    def test_compose_methods_exist_all_registry_screens(self):
        """All registry screen classes have a compose method defined."""
        from ui.app import WowFactorTUI

        for key, screen_class in WowFactorTUI.SCREENS.items():
            assert hasattr(screen_class, 'compose'), (
                f"{key}: {screen_class.__name__} has no compose()"
            )
            assert callable(screen_class.compose)

    async def test_modals_compose_without_arguments_beyond_contract(self):
        """ConfirmModal/GotoPageModal mount from their documented params.

        Mounted under a pilot: widget instantiation needs an active app
        context (a bare ``compose()`` call raises NoActiveAppError).
        """
        from conftest import pilot_app, wowfactor_app
        from textual.containers import Container

        from ui.screens.confirmation import ConfirmModal
        from ui.screens.goto import GotoPageModal

        # wowfactor_app: the modals' class CSS references the WowFactor token
        # pool ($border-strong etc.) — modals only ever mount under the themed
        # app in production.
        async with pilot_app(
            app=wowfactor_app(),
            screen=ConfirmModal(title="T", body="B", action="CLEAR_INVALID", count=3),
        ) as pilot:
            modal = pilot.app.screen
            assert modal.query_one("#confirm_yes") is not None
            assert modal.query_one("#confirm_no") is not None

        async with pilot_app(app=wowfactor_app(), screen=GotoPageModal(total_pages=4)) as pilot:
            goto = pilot.app.screen
            assert goto.query_one("#goto_input") is not None

    def test_deleted_screen_modules_stay_deleted(self):
        """C5: no consolidated-away screen module may reappear."""
        import importlib

        import pytest as _pytest

        for module_name in (
            "ui.screens.overlay",
            "ui.screens.cleanup",
            "ui.screens.profile_selection",
            "ui.screens.profile_creation",
            "ui.screens.views.rendering",
            "ui.screens.views.navigation",
            "ui.notifications",
        ):
            with _pytest.raises(ModuleNotFoundError):
                importlib.import_module(module_name)

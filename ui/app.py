"""Main application module for WowFactor TUI."""

import logging
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Annotation-only import. `core.config` builds a `ConfigManager()` singleton at
    # module scope (it makedirs + reads JSON), so importing it here for real would
    # add import-time side effects to `import ui.app`. A guarded forward reference
    # keeps the `config: "ConfigManager | None"` annotation resolvable for type
    # checkers without changing runtime behaviour.
    from core.config import ConfigManager

from textual.app import App

from core.versions import describe_unverified

# Setting-store keys live in ui.settings_keys (neutral module) so screens never
# import the app module; re-exported here because tests import them from ui.app.
from ui.settings_keys import (  # noqa: F401  (re-export)
    ACTIVE_PROFILE_SETTING_KEY,
    CEREMONY_ENV_VAR,
    CEREMONY_SETTING_KEY,
    CRT_OVERLAY_SETTING_KEY,
    MOTION_SETTING_DEFAULTS,
    REDUCED_MOTION_SETTING_KEY,
    SOUND_SETTING_KEY,
    THEME_ENV_VAR,
    THEME_SETTING_KEY,
    ceremony_env_forced_off,
)

# Import theme system and layout utilities
from ui.theme import CLASSIC_THEME_VARIABLES, DEFAULT_THEME_NAME, build_themes

# R-04..R-13 screen consolidation (plan §3.1/§3.2): 14 screens -> 8 screens
# + 2 modals. Deleted from this registry: run_single_benchmark +
# run_batch_benchmark (-> run), view_best_scores + view_all_scores (-> scores),
# analytics + trends_chart (-> insights), profile_selection + profile_creation
# (-> profiles), clear_invalid_confirm + clear_invalid_result (-> confirm
# modal + app.notify), loading_overlay (-> threaded workers). ExportMenuScreen
# was never registered (audit C6) and is deleted with the export pipeline.
from ui.screens.main_menu import MainMenuScreen
from ui.screens.benchmark import BenchmarkScreen
from ui.screens.scores import ScoresScreen
from ui.screens.views.charts import CompareCPUScreen
from ui.screens.analytics import InsightsScreen
from ui.screens.profiles import ProfilesScreen
from ui.screens.settings import SettingsScreen
from ui.screens.help import HelpScreen
from ui.screens.confirmation import ConfirmModal
from ui.screens.goto import GotoPageModal
from ui.navigation import NavigationManager


class WowFactorTUI(App):
    """Main TUI application for WowFactor."""

    #: The consolidated registry: 8 screens + 2 modals (plan §3.2).
    #: C6 (audit): every entry must be reachable from ``main_menu`` —
    #: enforced by tests/test_reachability.py.
    SCREENS = {
        "main_menu": MainMenuScreen,
        "run": BenchmarkScreen,
        "scores": ScoresScreen,
        "compare": CompareCPUScreen,
        "insights": InsightsScreen,
        "profiles": ProfilesScreen,
        "settings": SettingsScreen,
        "help": HelpScreen,
        # Modals (textual.screen.ModalScreen — NOT textual.containers, V15):
        "confirm": ConfirmModal,
        "goto": GotoPageModal,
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
        # FIX-D30: ``self.layout_manager = DataTableLayoutManager()`` is
        # DELETED. The class had zero callers — nothing ever read this
        # attribute — and two hasattr tests were the only thing keeping it
        # alive. LayoutOptimizer.calculate_column_widths (the LIVE path) is
        # called directly by ui/screens/scores.py.

    def _register_wowfactor_themes(self) -> None:
        """Register the arcade / high-contrast / classic themes (PLAN UX-3)."""
        for theme in build_themes().values():
            self.register_theme(theme)
        # FIX-D32 (DEPENDENCY): the old gate was
        # `textual.__version__.startswith("8.")` — a PREFIX check, so textual
        # 8.9 passed "verified against 8.x" having never been run. The warning
        # is now derived from core.versions.VERIFIED_VERSIONS, the exact set
        # this build was tested against, which the launcher logs from too.
        drift = describe_unverified()
        if drift:
            logging.warning(
                "WowFactor TUI is verified against the versions in "
                "core.versions.VERIFIED_VERSIONS; this install differs: %s. "
                "Theme rendering may differ.",
                drift,
            )

    def _resolve_theme_name(self) -> str:
        """Resolve the active theme name.

        Priority: WOWFACTOR_THEME env var > persisted 'theme' setting >
        DEFAULT_THEME_NAME ('arcade'). Invalid values fall back with a warning.
        The persisted-setting branch is LIVE since R-12: the Settings screen
        writes ``set_setting("theme", ...)``.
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

    @property
    def ceremony_enabled(self) -> bool:
        """Effective ceremony preference (R-16).

        ``WOWFACTOR_NO_CEREMONY`` set to a truthy value forces OFF regardless
        of the stored setting — the Settings screen label has promised this
        since R-12; this property is the real resolution point (tested in
        ``tests/test_settings_screen.py::TestCeremonyPreference``). Read live
        so the env var and the Settings switch both take effect without a
        restart.
        """
        if ceremony_env_forced_off():
            return False
        return bool(
            self.config_manager.get_setting(CEREMONY_SETTING_KEY, False)
        )

    def get_theme_variable_defaults(self) -> dict[str, str]:
        """Classic palette as the fallback pool for every TCSS token.

        Ensures ui/styles.tcss resolves even under themes that omit our
        custom keys (e.g. built-in Textual themes).
        """
        return dict(CLASSIC_THEME_VARIABLES)

    def on_mount(self) -> None:
        self.navigation.initialize(self)
        # F-4 (CLOSE-OUT): Textual auto-pushes a blank ``Screen(id="_default")``
        # as screen_stack[0] (App.get_default_screen base impl, textual/app.py).
        # This push_screen NESTS the menu on top of it -> stack == [blank, menu].
        # The blank default is therefore a latent trap, NOT a user-visible
        # defect, and it is PROVEN unreachable by user action
        # (work/scratch/probe_f4_screen_stack.py):
        #   * MainMenuScreen overrides b/escape -> quit_confirm and binds NO
        #     go_back, so nothing pops the menu (quit exits the app);
        #   * every child screen's go_back lands on the menu (which sits between
        #     it and the blank default), never past it;
        #   * ui/ has zero app.query_one calls, so the "query fails even when the
        #     menu is active" half of F-4 has no caller either.
        # The structural fixes were MEASURED and REJECTED, so the blank default
        # stays by design: compose() yielding the menu NESTS it inside the blank
        # default with zero layout space (QA-measured regression, reverted), and
        # overriding get_default_screen() to return the menu DUPLICATES it
        # (stack == [menu, menu], work/scratch/probe_f4_default_screen_fix.py).
        # tests/test_closeout_fixes.py::TestF4BlankDefaultScreenUnreachable pins
        # the unreachability so future code cannot silently expose the trap.
        self.push_screen("main_menu")
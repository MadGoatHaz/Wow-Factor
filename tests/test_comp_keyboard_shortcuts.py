"""R-04..R-13 — keyboard bindings on the consolidated screens (plan §3.3).

The pre-revamp file asserted bindings on ``RunSingleBenchmarkScreen``,
``ViewBestScoresScreen``, ``ViewAllScoresScreen`` and a MOCK
``BenchmarkTrendsScreen``. Bindings now come from the real consolidated
classes with a HARMONIZED vocabulary (``go_back`` / ``quit_app`` / ``help``
on every screen, via ``BaseScreen``), and ``HelpScreen`` renders them live
from the registry — so a binding that exists cannot drift from the docs.

One pilot presses a real key through the event pipeline (escape → go_back
pops the scores screen).
"""

from __future__ import annotations

import pytest
from textual.screen import ModalScreen

from conftest import pilot_app, wowfactor_app
from ui.screens.analytics import InsightsScreen
from ui.screens.benchmark import BenchmarkScreen
from ui.screens.confirmation import ConfirmModal
from ui.screens.goto import GotoPageModal
from ui.screens.help import HelpScreen
from ui.screens.main_menu import MainMenuScreen
from ui.screens.profiles import ProfilesScreen
from ui.screens.scores import ScoresScreen
from ui.screens.settings import SettingsScreen
from ui.screens.views.charts import CompareCPUScreen


def _merged_bindings(cls) -> dict[str, str]:
    """Collect BINDINGS across the MRO (Textual merges them at runtime)."""
    merged: dict[str, str] = {}
    for klass in reversed(cls.__mro__):
        for binding in getattr(klass, "BINDINGS", None) or []:
            if isinstance(binding, tuple):
                merged[binding[0]] = binding[1]
            else:
                merged[binding.key] = binding.action
    return merged


NON_MODAL_SCREENS = [
    MainMenuScreen, BenchmarkScreen, ScoresScreen, CompareCPUScreen,
    InsightsScreen, ProfilesScreen, SettingsScreen, HelpScreen,
]


class TestHarmonizedVocabulary:
    @pytest.mark.parametrize("cls", NON_MODAL_SCREENS, ids=lambda c: c.__name__)
    def test_screen_has_back_quit_and_help(self, cls):
        bindings = _merged_bindings(cls)
        assert "b" in bindings and "q" in bindings and "?" in bindings, (
            f"{cls.__name__} lost the harmonized b/q/? vocabulary"
        )

    @pytest.mark.parametrize("cls", NON_MODAL_SCREENS, ids=lambda c: c.__name__)
    def test_back_actions_resolve_on_the_class(self, cls):
        # The actions must EXIST as methods (a binding to a missing action
        # is a dead key — the audit's dead-handler bug class).
        assert hasattr(cls, "action_go_back")
        assert hasattr(cls, "action_quit_app")
        assert hasattr(cls, "action_help")

    def test_menu_escape_is_quit_confirm_not_go_back(self):
        """The menu is the ROOT — 'back' there would pop into the void."""
        bindings = _merged_bindings(MainMenuScreen)
        assert bindings["escape"] == "quit_confirm"
        assert bindings["b"] == "quit_confirm"
        assert bindings["q"] == "quit_app"

    def test_benchmark_screen_has_run_keys(self):
        bindings = _merged_bindings(BenchmarkScreen)
        assert bindings["ctrl+s"] == "start_benchmark"
        assert bindings["ctrl+x"] == "stop_benchmark"

    def test_scores_screen_has_data_keys(self):
        bindings = _merged_bindings(ScoresScreen)
        for key, action in (
            ("pageup", "previous_page"), ("pagedown", "next_page"),
            ("home", "first_page"), ("end", "last_page"),
            ("g", "goto_page"), ("e", "export"), ("m", "toggle_mode"),
            ("/", "focus_search"),
        ):
            assert bindings.get(key) == action, f"scores lost {key!r}"

    def test_insights_screen_has_tab_keys(self):
        bindings = _merged_bindings(InsightsScreen)
        assert bindings["1"] == "tab_distribution"
        assert bindings["2"] == "tab_trend"
        assert bindings["3"] == "tab_stats"

    def test_compare_screen_has_compare_keys(self):
        bindings = _merged_bindings(CompareCPUScreen)
        assert bindings["c"] == "compare"
        assert bindings["1"] == "focus_first"
        assert bindings["2"] == "focus_second"


class TestModalBindings:
    """8.2.8 bare modals do NOT escape-dismiss — each modal binds escape."""

    def test_confirm_modal_binds_enter_escape_n(self):
        bindings = _merged_bindings(ConfirmModal)
        assert bindings["enter"] == "confirm"
        assert bindings["escape"] == "cancel"
        assert bindings["n"] == "cancel"
        assert issubclass(ConfirmModal, ModalScreen)

    def test_goto_modal_binds_escape(self):
        bindings = _merged_bindings(GotoPageModal)
        assert bindings["escape"] == "cancel"
        assert issubclass(GotoPageModal, ModalScreen)


class TestEscapeBehaviourPilot:
    async def test_escape_pops_the_scores_screen(self):
        """The binding works through the REAL event pipeline."""
        from ui.screens.main_menu import MainMenuScreen as Menu

        async with pilot_app(app=wowfactor_app()) as pilot:
            await pilot.pause()
            assert type(pilot.app.screen).__name__ == "MainMenuScreen"
            pilot.app.push_screen(ScoresScreen())
            await pilot.pause()
            assert type(pilot.app.screen).__name__ == "ScoresScreen"
            await pilot.press("escape")
            await pilot.pause()
            assert type(pilot.app.screen).__name__ == "MainMenuScreen", (
                "escape did not pop back to the menu"
            )
"""R-04..R-13 — UI/UX consistency on the consolidated screens (plan §4.8).

The pre-revamp file tested a MOCK ``HelpOverlay`` and asserted titles on
deleted screens via ``hasattr(screen, 'query_one')`` trivia. Replaced with:
  * the real ``colorize_text_gradient`` helper (ui.shared, unchanged);
  * ``HelpScreen`` rendering its keymap LIVE from the SCREENS registry —
    the docs cannot drift from the bindings;
  * every screen's header title, observed through a pilot.
"""

from __future__ import annotations

import pytest

from conftest import pilot_app, wowfactor_app
from ui.shared import colorize_text_gradient
from ui.screens.analytics import InsightsScreen
from ui.screens.benchmark import BenchmarkScreen
from ui.screens.help import HelpScreen
from ui.screens.main_menu import MainMenuScreen
from ui.screens.profiles import ProfilesScreen
from ui.screens.scores import ScoresScreen
from ui.screens.settings import SettingsScreen
from ui.screens.views.charts import CompareCPUScreen


class TestGradientHelper:
    def test_color_gradient_function(self):
        """The shared gradient helper still emits per-character markup."""
        text = "TEST TEXT"
        colors = ["#FF0000", "#00FF00", "#0000FF"]
        colored = colorize_text_gradient(text, colors)
        assert "[" in colored and "]" in colored
        for char in text.replace(" ", ""):
            assert char in colored


class TestHelpScreenLiveKeymap:
    """The help content is GENERATED from the registry — cannot drift."""

    async def test_help_lists_every_registry_screen_and_key(self):
        from ui.app import WowFactorTUI

        async with pilot_app(app=wowfactor_app(), screen=HelpScreen()) as pilot:
            from textual.widgets import Static

            content = str(pilot.app.screen.query_one("#bindings_content", Static).content)
            for key in WowFactorTUI.SCREENS:
                assert key.replace("_", " ").upper() in content
            # Real bindings from real screens appear in the generated text.
            assert "ctrl+s" in content      # BenchmarkScreen
            assert "pageup" in content      # ScoresScreen
            assert "ctrl+q" in content      # MainMenuScreen

    async def test_help_states_palette_and_a11y_honesty(self):
        from textual.widgets import Static

        async with pilot_app(app=wowfactor_app(), screen=HelpScreen()) as pilot:
            notes = str(pilot.app.screen.query_one("#help_notes", Static).content)
            assert "ctrl+p" in notes, "command palette note missing"
            assert "no screen-reader API" in notes, (
                "the honest accessibility limitation must be stated verbatim"
            )


@pytest.mark.parametrize(
    "screen_cls,expected_title",
    [
        (MainMenuScreen, "BENCHMARK INTERFACE"),
        (BenchmarkScreen, "BENCHMARK"),
        (ScoresScreen, "SCORES"),
        (CompareCPUScreen, "CPU COMPARISON"),
        (InsightsScreen, "INSIGHTS"),
        (ProfilesScreen, "PROFILES"),
        (SettingsScreen, "SETTINGS"),
        (HelpScreen, "HELP"),
    ],
    ids=lambda v: v if isinstance(v, str) else v.__name__,
)
class TestScreenTitles:
    async def test_header_shows_the_screen_title(self, screen_cls, expected_title):
        async with pilot_app(app=wowfactor_app(), screen=screen_cls()) as pilot:
            header = pilot.app.screen.query_one("#app-header")
            assert header._title == expected_title
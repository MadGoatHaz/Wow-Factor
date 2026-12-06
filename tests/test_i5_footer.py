"""R-04..R-13 — Footer presence on the consolidated screens (chunk I5 intent).

The pre-revamp file source-grepped the old 11-screen list. Plan §8.3 prefers
BEHAVIOUR over source inspection, so these pilots MOUNT each screen and
observe the Footer in the live widget tree — and confirm the two modals do
NOT carry one (a modal footer would advertise screen-level bindings that
the modal intercepts).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.widgets import Footer

from conftest import pilot_app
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

SCREEN_CLASSES = [
    MainMenuScreen,
    BenchmarkScreen,
    ScoresScreen,
    CompareCPUScreen,
    InsightsScreen,
    ProfilesScreen,
    SettingsScreen,
    HelpScreen,
]

MODAL_CLASSES = [ConfirmModal, GotoPageModal]


class TestFooterPresence:
    @pytest.mark.parametrize("cls", SCREEN_CLASSES, ids=lambda c: c.__name__)
    async def test_screen_mounts_with_a_footer(self, cls):
        async with pilot_app(screen=cls()) as pilot:
            footers = pilot.app.screen.query(Footer)
            assert len(footers) == 1, (
                f"{cls.__name__} composed {len(footers)} Footers (want 1)"
            )

    @pytest.mark.parametrize("cls,kwargs", [
        (ConfirmModal, {"title": "T", "body": "B"}),
        (GotoPageModal, {"total_pages": 3}),
    ], ids=["ConfirmModal", "GotoPageModal"])
    async def test_modal_has_no_footer(self, cls, kwargs):
        """Modals intercept keys themselves — a footer would lie about them.

        wowfactor_app: the modals' class CSS references the WowFactor token
        pool ($border-strong etc.), which only resolves under the themed app.
        """
        from conftest import wowfactor_app

        async with pilot_app(app=wowfactor_app(), screen=cls(**kwargs)) as pilot:
            assert len(pilot.app.screen.query(Footer)) == 0


class TestFooterDisplaysBindings:
    """The Footer renders the screen's BINDINGS — the discoverability loop.

    ScoresScreen's declared vocabulary must include the data-screen keys;
    the Footer widget itself reads the same BINDINGS (presence proven above).
    """

    async def test_scores_screen_declares_the_data_key_vocabulary(self):
        from ui.screens.base_screen import BaseScreen

        def binding_keys(bindings):
            # BINDINGS entries are Binding objects OR (key, action, desc)
            # tuples depending on the screen.
            keys = set()
            for b in bindings:
                keys.add(b.key if not isinstance(b, tuple) else b[0])
            return keys

        keys = binding_keys(ScoresScreen.BINDINGS) | binding_keys(
            BaseScreen.BINDINGS
        )
        assert {
            "pageup", "pagedown", "home", "end",  # pagination
            "g", "e", "m", "/",                   # goto / export / mode / search
            "b", "q", "?",                        # harmonized back/quit/help
        } <= keys


class TestFooterCSS:
    def test_footer_css_rule_exists(self):
        styles_path = Path(__file__).parent.parent / "ui" / "styles.tcss"
        content = styles_path.read_text()
        assert "Footer {" in content, "styles.tcss should have Footer rule"

    def test_footer_css_uses_theme_token(self):
        styles_path = Path(__file__).parent.parent / "ui" / "styles.tcss"
        content = styles_path.read_text()
        footer_section = content.split("Footer {")[1] if "Footer {" in content else ""
        assert "$" in footer_section, "Footer CSS should use theme tokens"


class TestBaseScreenInheritance:
    @pytest.mark.parametrize("cls", SCREEN_CLASSES, ids=lambda c: c.__name__)
    def test_screen_inherits_basescreen(self, cls):
        from ui.screens.base_screen import BaseScreen

        assert issubclass(cls, BaseScreen), (
            f"{cls.__name__} should inherit from BaseScreen"
        )

    def test_basescreen_compose_yields_footer(self):
        from ui.screens.base_screen import BaseScreen

        screen = BaseScreen()
        composed = list(screen.compose())
        footer_widgets = [w for w in composed if isinstance(w, Footer)]
        assert len(footer_widgets) == 1, "BaseScreen should yield exactly one Footer"

    def test_basescreen_compose_returns_composeresult(self):
        import inspect

        from ui.screens.base_screen import BaseScreen

        sig = inspect.signature(BaseScreen.compose)
        assert sig.return_annotation is not inspect.Parameter.empty
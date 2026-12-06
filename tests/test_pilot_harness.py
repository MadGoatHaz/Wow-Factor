"""R-00 — smoke test for the shared ``pilot_app()`` harness in ``tests/conftest.py``.

Plan reference: ``work/plans/UI_REVAMP.md`` §9 (R-00: "a shared ``pilot_app()``
helper"), §8.4/§8.5 (behaviour tests drive the real UI through ``run_test()``).

Every chunk from R-04 onward is specified as a real ``run_test()`` pilot. If the
harness itself is broken, each of those chunks would silently measure nothing. This
is the smallest possible proof that the harness boots a real Textual app, mounts a
screen, and exposes a working ``Pilot``.
"""

from __future__ import annotations

import pytest

from conftest import TEST_SIZE, bare_app, pilot_app, wowfactor_app


class TestBareApp:
    def test_bare_app_has_no_css(self):
        """``bare_app`` must stay off ``ui/styles.tcss`` so screen tests are theme-neutral."""
        app = bare_app()
        assert app.CSS_PATH is None

    def test_bare_app_has_no_screens(self):
        app = bare_app()
        assert not list(app.screen_stack) or app.screen_stack == []


class TestWowFactorApp:
    def test_wowfactor_app_exposes_the_registry(self):
        app = wowfactor_app()
        assert app.SCREENS, "WowFactorTUI.SCREENS is empty"
        assert "main_menu" in app.SCREENS

    def test_wowfactor_app_accepts_an_explicit_config(self, tmp_path):
        """An explicit config keeps a test off the developer's real ~/.config store."""
        from core.config import ConfigManager

        manager = ConfigManager(config_dir=str(tmp_path / "cfg"))
        app = wowfactor_app(config=manager)
        assert app.config_manager is manager


class TestPilotApp:
    async def test_boots_a_bare_app_and_yields_a_pilot(self):
        async with pilot_app() as pilot:
            assert pilot is not None
            assert pilot.app is not None

    async def test_pushes_a_screen_instance_and_awaits_mount(self):
        from ui.screens.main_menu import MainMenuScreen

        async with pilot_app(screen=MainMenuScreen()) as pilot:
            screen = pilot.app.screen
            assert isinstance(screen, MainMenuScreen), (
                f"expected MainMenuScreen on top of the stack, got {screen!r}"
            )
            # The screen really composed: the menu's action buttons are present.
            from textual.widgets import Button

            buttons = list(screen.query(Button))
            assert buttons, "MainMenuScreen composed no Buttons — compose() did not run"

    async def test_accepts_a_screen_class(self):
        from ui.screens.main_menu import MainMenuScreen

        async with pilot_app(screen=MainMenuScreen) as pilot:
            assert isinstance(pilot.app.screen, MainMenuScreen)

    async def test_honours_the_canonical_size(self):
        async with pilot_app(size=TEST_SIZE) as pilot:
            assert pilot.app.size == TEST_SIZE

    async def test_real_app_boots_to_the_main_menu(self):
        """The themed app must reach its entry screen — the R-01 'app still boots' check."""
        async with pilot_app(app=wowfactor_app()) as pilot:
            from ui.screens.main_menu import MainMenuScreen

            assert isinstance(pilot.app.screen, MainMenuScreen), (
                f"WowFactorTUI did not boot to main_menu; stack={pilot.app.screen_stack!r}"
            )


@pytest.mark.parametrize("screen_module,screen_class", [
    ("ui.screens.main_menu", "MainMenuScreen"),
    ("ui.screens.benchmark", "RunSingleBenchmarkScreen"),
    ("ui.screens.benchmark", "RunBatchBenchmarkScreen"),
    ("ui.screens.views.navigation", "ViewAllScoresScreen"),
    ("ui.screens.views.charts", "CompareCPUScreen"),
    ("ui.screens.analytics", "AnalyticsScreen"),
    ("ui.screens.analytics", "TrendsChartScreen"),
])
async def test_screen_mounts_under_the_harness(screen_module, screen_class):
    """Each screen composes without raising under a real pilot.

    This is the runtime complement to ``test_import_hygiene``: importing a module
    proves the annotations resolve, mounting the screen proves ``compose()`` runs.
    """
    import importlib

    module = importlib.import_module(screen_module)
    cls = getattr(module, screen_class)
    async with pilot_app(screen=cls()) as pilot:
        assert isinstance(pilot.app.screen, cls), f"{screen_class} did not mount"
"""Theme switching tests (PLAN.md UX-3).

Boots the real WowFactorTUI headlessly via Textual's run_test() pilot and
verifies: theme registration, the arcade default, palette application,
runtime switching (arcade <-> classic <-> high-contrast), WOWFACTOR_THEME
env override, invalid-value fallback, and persisted-setting resolution.
"""

from ui.app import THEME_ENV_VAR, WowFactorTUI
from ui.theme import (
    ArcadePalette,
    ColorPalette,
    HighContrastPalette,
    build_themes,
)


class TestThemeRegistration:
    """UX-3: all three themes registered at startup; arcade is default."""

    async def test_all_three_themes_registered(self):
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            assert set(build_themes()) <= set(app.available_themes)

    async def test_default_theme_is_arcade(self):
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            assert app.theme == "arcade"


class TestPaletteApplication:
    """Arcade tokens are live by default; switching re-resolves the CSS."""

    async def test_arcade_tokens_active_by_default(self):
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            assert app.theme_variables["bg-dark"] == ArcadePalette.BG_DARK
            assert app.theme_variables["arc-frame"] == "heavy"

    async def test_arcade_screen_frame_is_heavy(self):
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            style, _color = app.screen.styles.border.top
            assert style == "heavy"

    async def test_switch_to_classic_restores_pre_theme_look(self):
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            app.theme = "classic"
            await pilot.pause()
            assert app.theme_variables["bg-dark"] == ColorPalette.BG_DARK
            assert app.theme_variables["arc-frame"] == "none"
            assert not app.screen.styles.border

    async def test_switch_to_high_contrast(self):
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            app.theme = "high-contrast"
            await pilot.pause()
            assert app.theme_variables["bg-dark"] == HighContrastPalette.BG_DARK
            assert (
                app.theme_variables["text-primary"]
                == HighContrastPalette.TEXT_PRIMARY
            )

    async def test_switch_back_to_arcade(self):
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            app.theme = "classic"
            await pilot.pause()
            app.theme = "arcade"
            await pilot.pause()
            assert app.theme_variables["bg-dark"] == ArcadePalette.BG_DARK


class TestThemeResolution:
    """Env override, invalid fallback, and persisted setting (UX-3)."""

    async def test_env_override_wins(self, monkeypatch):
        monkeypatch.setenv(THEME_ENV_VAR, "classic")
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            assert app.theme == "classic"

    async def test_invalid_env_falls_back_to_arcade(self, monkeypatch):
        monkeypatch.setenv(THEME_ENV_VAR, "bogus-theme")
        app = WowFactorTUI()
        async with app.run_test() as pilot:
            assert app.theme == "arcade"

    async def test_persisted_setting_is_honored(self, tmp_path):
        from core.config import ConfigManager

        manager = ConfigManager(config_dir=str(tmp_path))
        assert manager.set_setting("theme", "high-contrast")
        app = WowFactorTUI(config=manager)
        async with app.run_test() as pilot:
            assert app.theme == "high-contrast"

    async def test_persisted_invalid_setting_falls_back(self, tmp_path):
        from core.config import ConfigManager

        manager = ConfigManager(config_dir=str(tmp_path))
        manager.set_setting("theme", "nope")
        app = WowFactorTUI(config=manager)
        async with app.run_test() as pilot:
            assert app.theme == "arcade"

    async def test_env_wins_over_persisted_setting(self, monkeypatch, tmp_path):
        from core.config import ConfigManager

        manager = ConfigManager(config_dir=str(tmp_path))
        manager.set_setting("theme", "classic")
        monkeypatch.setenv(THEME_ENV_VAR, "high-contrast")
        app = WowFactorTUI(config=manager)
        async with app.run_test() as pilot:
            assert app.theme == "high-contrast"
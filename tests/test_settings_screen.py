"""R-12 — SettingsScreen behaviour (plan §4.7, audit D24).

Before this screen, ``high-contrast`` and ``classic`` were reachable ONLY via
the ``WOWFACTOR_THEME`` env var — 3 themes shipped, 1 reachable. These
pilots prove the screen makes all three reachable IN-APP:

* the theme RadioSet live-applies ``app.theme`` (runtime-verified V16) and
  persists through ``ConfigManager.set_setting`` — the persisted-setting
  branch of ``_resolve_theme_name`` is now LIVE, not dead;
* the motion/audio/ceremony switches write the contract keys ``ui.app``
  defines (``MOTION_SETTING_DEFAULTS``);
* the data section shows typed ResultIndex counts and runs the REAL
  ``cleanup_invalid_scores()`` through the generic ConfirmModal (D1);
* the export directory is disclosed.
"""

from __future__ import annotations

import json

import pytest
from textual.widgets import Button, RadioButton, RadioSet, Static, Switch

from conftest import NESTED_CORPUS_AMD, pause_until, pilot_app, wowfactor_app
from core.config import ConfigManager
from ui.screens.confirmation import ConfirmModal
from ui.screens.settings import SettingsScreen
from ui.settings_keys import (
    CEREMONY_ENV_VAR,
    CEREMONY_SETTING_KEY,
    CRT_OVERLAY_SETTING_KEY,
    REDUCED_MOTION_SETTING_KEY,
    SOUND_SETTING_KEY,
    THEME_SETTING_KEY,
)


@pytest.fixture
def settings_app(tmp_path):
    return wowfactor_app(config=ConfigManager(config_dir=str(tmp_path / "cfg")))


class TestThemeReachability:
    """D24: all three themes reachable in-app."""

    @pytest.mark.parametrize("theme_name", ["high-contrast", "classic", "arcade"])
    async def test_theme_switch_live_applies_and_persists(
        self, settings_app, theme_name
    ):
        radio_id = {
            "arcade": "theme_arcade",
            "high-contrast": "theme_high_contrast",
            "classic": "theme_classic",
        }[theme_name]
        # Ensure the click is a REAL change: a radio that is already pressed
        # does not fire RadioSet.Changed (radio semantics — runtime-verified).
        if settings_app.theme == theme_name:
            settings_app.theme = "classic" if theme_name != "classic" else "arcade"
        async with pilot_app(app=settings_app, screen=SettingsScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            await pilot.click(f"#{radio_id}")
            await pilot.pause()

            # 1. LIVE-applied (V16: app.theme assignment works at runtime).
            assert settings_app.theme == theme_name
            # 2. Persisted through the settings store.
            assert settings_app.config_manager.get_setting(THEME_SETTING_KEY) == \
                theme_name

    async def test_radios_reflect_the_current_theme_at_compose(
        self, settings_app
    ):
        settings_app.theme = "classic"
        async with pilot_app(app=settings_app, screen=SettingsScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            assert screen.query_one("#theme_classic", RadioButton).value is True
            assert screen.query_one("#theme_arcade", RadioButton).value is False

    async def test_persisted_theme_survives_a_fresh_app(self, tmp_path):
        """The _resolve_theme_name persisted branch is LIVE since R-12."""
        from ui.app import WowFactorTUI

        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        config.set_setting(THEME_SETTING_KEY, "high-contrast")
        app = WowFactorTUI(config=config)
        assert app._resolve_theme_name() == "high-contrast"

        # Env still wins over the persisted setting (priority policy UX-3).
        import os

        os.environ["WOWFACTOR_THEME"] = "classic"
        try:
            app2 = WowFactorTUI(config=config)
            assert app2._resolve_theme_name() == "classic"
        finally:
            del os.environ["WOWFACTOR_THEME"]


class TestMotionSwitches:
    @pytest.mark.parametrize(
        "switch_id,setting_key",
        [
            ("switch_reduced_motion", REDUCED_MOTION_SETTING_KEY),
            ("switch_crt_overlay", CRT_OVERLAY_SETTING_KEY),
            ("switch_sound", SOUND_SETTING_KEY),
            ("switch_ceremony", CEREMONY_SETTING_KEY),
        ],
    )
    async def test_switch_persists_to_the_settings_store(
        self, settings_app, switch_id, setting_key
    ):
        async with pilot_app(app=settings_app, screen=SettingsScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            switch = screen.query_one(f"#{switch_id}", Switch)
            before = switch.value
            switch.value = not before
            await pilot.pause()
            assert settings_app.config_manager.get_setting(setting_key) == (not before)

    async def test_switches_reflect_stored_values(self, tmp_path):
        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        config.set_setting(REDUCED_MOTION_SETTING_KEY, True)
        app = wowfactor_app(config=config)
        async with pilot_app(app=app, screen=SettingsScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            assert screen.query_one("#switch_reduced_motion", Switch).value is True


class TestDataSection:
    async def test_counts_render_from_typed_index(self, nested_results_corpus, tmp_path):
        app = wowfactor_app(config=ConfigManager(config_dir=str(tmp_path / "cfg")))
        async with pilot_app(app=app, screen=SettingsScreen()) as pilot:
            screen = pilot.app.screen
            counts_widget = screen.query_one("#data_counts", Static)
            await pause_until(
                pilot, lambda: "valid" in str(counts_widget.content)
            )
            content = str(counts_widget.content)
            assert "5 valid" in content  # nested corpus has 5 results
            assert "3 CPU" in content or "3 CPU(s)" in content

    async def test_clear_invalid_opens_confirm_with_real_count(
        self, tmp_path, monkeypatch
    ):
        import core.benchmark as benchmark
        import core.results as results

        target = tmp_path / "benchmark_results"
        target.mkdir()
        valid = {
            "timestamp": "2026-01-01 10:00:00",
            "duration_seconds": 1.0,
            "total_operations": 10,
            "ops_per_second": 10.0,
            "num_threads": 1,
            "system": {"processor_model": "AMD Ryzen 9", "platform": "linux"},
        }
        # FIX-D24(a): result files carry the ``results_`` prefix this package
        # writes. Cleanup acts ONLY on that prefix, so a test corpus that used
        # bare ``valid.json`` / ``corrupt.json`` names would now be spared —
        # asserting the old destructive contract instead of the fixed one.
        (target / "results_valid.json").write_text(json.dumps(valid), encoding="utf-8")
        (target / "results_corrupt.json").write_text("{not json", encoding="utf-8")
        monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
        monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
        monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))

        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        app = wowfactor_app(config=config)
        async with pilot_app(app=app, screen=SettingsScreen()) as pilot:
            screen = pilot.app.screen
            counts_widget = screen.query_one("#data_counts", Static)
            await pause_until(
                pilot, lambda: "corrupt" in str(counts_widget.content)
            )
            # The unparseable file is CLASSIFIED corrupt by ResultIndex.
            assert "1 corrupt" in str(counts_widget.content)

            screen.query_one("#clear_invalid_btn", Button).post_message(
                Button.Pressed(screen.query_one("#clear_invalid_btn", Button))
            )
            await pilot.pause()
            modal = pilot.app.screen
            assert isinstance(modal, ConfirmModal)
            assert modal._action == "CLEAR_INVALID"
            assert modal._count == 1  # the REAL count, not a stub

            await pilot.pause()
            modal.action_confirm()
            await pilot.pause()
            await pilot.pause()

            # D1 regression: the file is REALLY deleted.
            assert not (target / "results_corrupt.json").exists()
            assert (target / "results_valid.json").exists()

    async def test_export_directory_disclosed(self):
        from core.exporters import EXPORT_DIR

        async with pilot_app(
            app=wowfactor_app(), screen=SettingsScreen()
        ) as pilot:
            screen = pilot.app.screen
            display = str(
                screen.query_one("#export_dir_display", Static).content
            )
            assert EXPORT_DIR in display


class TestCeremonyPreference:
    """R-16: WOWFACTOR_NO_CEREMONY=1 is HONORED, not just advertised.

    The Settings label promised the env var since R-12 but nothing read it —
    a §7.2 honesty gap. ``app.ceremony_enabled`` is now the real resolution
    point: the env override forces OFF regardless of the stored setting, and
    it is read LIVE (no restart needed).
    """

    def test_env_override_forces_ceremony_off(self, tmp_path, monkeypatch):
        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        config.set_setting(CEREMONY_SETTING_KEY, True)
        app = wowfactor_app(config=config)
        # Baseline: the stored setting is on and no env override -> enabled.
        monkeypatch.delenv(CEREMONY_ENV_VAR, raising=False)
        assert app.ceremony_enabled is True
        # The env override forces OFF, live, without touching the store.
        monkeypatch.setenv(CEREMONY_ENV_VAR, "1")
        assert app.ceremony_enabled is False
        assert config.get_setting(CEREMONY_SETTING_KEY) is True  # store untouched

    def test_env_unset_uses_the_stored_setting(self, tmp_path, monkeypatch):
        monkeypatch.delenv(CEREMONY_ENV_VAR, raising=False)
        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        config.set_setting(CEREMONY_SETTING_KEY, True)
        app = wowfactor_app(config=config)
        assert app.ceremony_enabled is True
        config.set_setting(CEREMONY_SETTING_KEY, False)
        assert app.ceremony_enabled is False  # live re-read, not cached

    def test_truthy_env_values(self, tmp_path, monkeypatch):
        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        config.set_setting(CEREMONY_SETTING_KEY, True)
        app = wowfactor_app(config=config)
        for truthy in ("1", "true", "TRUE", "yes", "on"):
            monkeypatch.setenv(CEREMONY_ENV_VAR, truthy)
            assert app.ceremony_enabled is False, truthy
        for falsy in ("0", "false", "no", ""):
            monkeypatch.setenv(CEREMONY_ENV_VAR, falsy)
            assert app.ceremony_enabled is True, falsy
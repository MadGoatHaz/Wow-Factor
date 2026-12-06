"""R-11 — ProfilesScreen behaviour (chunk I6 intent, plan §4.6).

The pre-revamp file (647 lines) tested ``ProfileSelectionScreen`` (whose
selection was DISCARDED — audit D5) and ``ProfileCreationScreen`` as separate
screens, plus ``ProfileCreatedMessage`` as a plain class that
``post_message`` could never deliver. R-11 merged them into ONE screen with:

* an inline create/edit form (real ``ConfigManager.create_profile`` /
  ``update_profile`` / ``delete_profile`` — the last two were unused);
* REAL selection: ``set_setting("active_profile", name)`` persisted through
  the JSON store, and the RUN screen reads it on mount and prefills
  duration/threads/batch/cooldown from ``BenchmarkProfile.defaults`` — the
  R-11 completion criterion, tested end-to-end below;
* ``ProfileCreatedMessage`` as a REAL ``textual.message.Message`` subclass
  (in ``ui.messages``) — delivered to ``on_profile_created``;
* delete behind the ``DELETE_PROFILE`` ``ConfirmModal``.

The ConfigManager-level persistence tests survive verbatim in spirit — the
core store behaviour is asserted independently of any screen.
"""

from __future__ import annotations

import os
import tempfile

import pytest
from textual.message import Message
from textual.widgets import Button, DataTable, Input, Label, Static

from conftest import pilot_app, wowfactor_app
from core.config import ConfigManager
from ui.messages import ProfileCreatedMessage
from ui.screens.benchmark import BenchmarkScreen
from ui.screens.confirmation import ConfirmModal
from ui.screens.profiles import ProfilesScreen
from ui.settings_keys import ACTIVE_PROFILE_SETTING_KEY


@pytest.fixture
def profile_config(tmp_path):
    """A ConfigManager on a temp dir — tests never touch ~/.config."""
    return ConfigManager(config_dir=str(tmp_path / "wowfactor_config"))


async def _mounted_profiles(profile_config):
    app = wowfactor_app(config=profile_config)
    return app


class TestScreenComposition:
    async def test_composes_the_merged_screen(self, profile_config):
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            # The five form fields (create/edit), the action row, the table.
            for input_id in ("input_profile_name", "input_duration",
                             "input_threads", "input_batch_runs",
                             "input_cooldown"):
                assert screen.query_one(f"#{input_id}", Input) is not None
            assert screen.query_one("#save_profile_btn", Button) is not None
            assert screen.query_one("#cancel_form_btn", Button) is not None
            assert screen.query_one("#profiles_table", DataTable) is not None
            assert screen.query_one("#profile_title", Label) is not None

    async def test_form_hidden_until_create_or_edit(self, profile_config):
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            from textual.containers import Container

            form = screen.query_one("#profile_form_container", Container)
            assert form.display is False
            screen.action_create_profile()
            await pilot.pause()
            assert form.display is True
            screen.query_one("#cancel_form_btn", Button).post_message(
                Button.Pressed(screen.query_one("#cancel_form_btn", Button))
            )
            await pilot.pause()
            assert form.display is False

    async def test_error_display_hidden_by_default(self, profile_config):
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            err = screen.query_one("#error_display", Static)
            assert "visible" not in err.classes


class TestInputValidation:
    """The rules carried over from ProfileCreationScreen (R-14 messages)."""

    async def _screen_with_values(self, pilot, values):
        screen = pilot.app.screen
        for input_id, value in values.items():
            screen.query_one(f"#{input_id}", Input).value = value
        await pilot.pause()
        return screen

    @pytest.mark.parametrize(
        "values,fragment",
        [
            ({"input_profile_name": "", "input_duration": "15",
              "input_threads": "1", "input_batch_runs": "5",
              "input_cooldown": "5"}, "required"),
            ({"input_profile_name": "A" * 101, "input_duration": "15",
              "input_threads": "1", "input_batch_runs": "5",
              "input_cooldown": "5"}, "100"),
            ({"input_profile_name": "T", "input_duration": "0",
              "input_threads": "1", "input_batch_runs": "5",
              "input_cooldown": "5"}, "positive"),
            ({"input_profile_name": "T", "input_duration": "99999",
              "input_threads": "1", "input_batch_runs": "5",
              "input_cooldown": "5"}, "3600"),
            ({"input_profile_name": "T", "input_duration": "15",
              "input_threads": "0", "input_batch_runs": "5",
              "input_cooldown": "5"}, "at least 1"),
            ({"input_profile_name": "T", "input_duration": "15",
              "input_threads": "1", "input_batch_runs": "101",
              "input_cooldown": "5"}, "100"),
            ({"input_profile_name": "T", "input_duration": "15",
              "input_threads": "1", "input_batch_runs": "5",
              "input_cooldown": "-1"}, "0 or greater"),
            ({"input_profile_name": "T", "input_duration": "15",
              "input_threads": "1", "input_batch_runs": "5",
              "input_cooldown": "301"}, "300"),
        ],
    )
    async def test_invalid_inputs_rejected(
        self, profile_config, values, fragment
    ):
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_create_profile()
            await pilot.pause()
            await self._screen_with_values(pilot, values)
            is_valid, msg = screen._validate_inputs()
            assert is_valid is False
            assert fragment.lower() in msg.lower(), (
                f"validation message {msg!r} lacks {fragment!r}"
            )

    async def test_valid_inputs_pass(self, profile_config):
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_create_profile()
            await pilot.pause()
            await self._screen_with_values(pilot, {
                "input_profile_name": "My Test Profile",
                "input_duration": "30",
                "input_threads": "1",
                "input_batch_runs": "3",
                "input_cooldown": "10",
            })
            is_valid, msg = screen._validate_inputs()
            assert is_valid is True and msg == ""

    async def test_minimal_valid_inputs_pass(self, profile_config):
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_create_profile()
            await pilot.pause()
            await self._screen_with_values(pilot, {
                "input_profile_name": "Min",
                "input_duration": "1",
                "input_threads": "1",
                "input_batch_runs": "1",
                "input_cooldown": "0",  # zero cooldown is valid
            })
            is_valid, _ = screen._validate_inputs()
            assert is_valid is True

    async def test_duplicate_name_rejected_on_create(self, profile_config):
        profile_config.create_profile(name="Existing Profile", duration=15)
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_create_profile()
            await pilot.pause()
            await self._screen_with_values(pilot, {
                "input_profile_name": "Existing Profile",
                "input_duration": "15",
                "input_threads": "1",
                "input_batch_runs": "5",
                "input_cooldown": "5",
            })
            is_valid, msg = screen._validate_inputs()
            assert is_valid is False
            assert "already exists" in msg.lower()


class TestCreateFlow:
    async def test_save_creates_persists_and_delivers_message(
        self, profile_config
    ):
        """The full R-11 create chain: form -> Message -> list refresh.

        Delivery is proven WITHOUT a spy: ``_handle_save`` only posts
        ``ProfileCreatedMessage`` — the list refresh and the form hide happen
        exclusively in ``on_profile_created``, so a refreshed table proves
        the message was delivered (the old plain-class version never was).
        """
        async with pilot_app(
            app=wowfactor_app(config=profile_config), notifications=True
        ) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()

            screen.action_create_profile()
            await pilot.pause()
            for input_id, value in {
                "input_profile_name": "Integration Test",
                "input_duration": "10",
                "input_threads": "2",
                "input_batch_runs": "3",
                "input_cooldown": "5",
            }.items():
                screen.query_one(f"#{input_id}", Input).value = value

            screen.query_one("#save_profile_btn", Button).post_message(
                Button.Pressed(screen.query_one("#save_profile_btn", Button))
            )
            await pilot.pause()

            # 1. The profile persisted through ConfigManager.
            profile = profile_config.get_profile("Integration Test")
            assert profile is not None
            assert profile.defaults.duration == 10
            assert profile.defaults.num_threads == 2
            assert profile.defaults.batch_runs == 3
            assert profile.defaults.cooldown_seconds == 5
            # 2. The list refreshed: a real row appeared.
            table = screen.query_one("#profiles_table", DataTable)
            names = [
                str(table.get_cell(rk, "name")) for rk in table.rows
            ]
            assert "Integration Test" in names
            # 3. The form hid itself again.
            from textual.containers import Container

            assert screen.query_one(
                "#profile_form_container", Container
            ).display is False

    async def test_profile_survives_a_fresh_manager(self, profile_config):
        """Persistence is on disk, not in memory."""
        profile_config.create_profile(
            name="Disk Check", duration=12, num_threads=3,
            batch_runs=4, cooldown_seconds=6,
        )
        reloaded = ConfigManager(config_dir=profile_config.config_dir)
        profile = reloaded.get_profile("Disk Check")
        assert profile is not None
        assert profile.defaults.duration == 12
        assert profile.defaults.num_threads == 3

    async def test_duplicate_creation_rejected_by_manager(self, profile_config):
        assert profile_config.create_profile(name="Dup", duration=15) is True
        assert profile_config.create_profile(name="Dup", duration=20) is False


class TestEditFlow:
    async def test_edit_updates_the_profile(self, profile_config):
        profile_config.create_profile(name="Editable", duration=15)
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()

            # Select the profile row, then Edit.
            table = screen.query_one("#profiles_table", DataTable)
            table.action_cursor_down()
            await pilot.pause()
            screen.action_edit_profile()
            await pilot.pause()

            assert screen.query_one("#profile_title", Label).content and \
                "Editable" in str(screen.query_one("#profile_title", Label).content)
            screen.query_one("#input_duration", Input).value = "42"
            screen.query_one("#save_profile_btn", Button).post_message(
                Button.Pressed(screen.query_one("#save_profile_btn", Button))
            )
            await pilot.pause()

            updated = profile_config.get_profile("Editable")
            assert updated is not None
            assert updated.defaults.duration == 42


class TestSetActiveAndRunPrefill:
    """THE R-11 completion criterion: selection changes what run prefills."""

    async def test_set_active_persists_and_run_screen_prefills(
        self, profile_config
    ):
        profile_config.create_profile(
            name="Turbo", duration=77, num_threads=6,
            batch_runs=9, cooldown_seconds=11,
        )
        app = wowfactor_app(config=profile_config)
        async with pilot_app(app=app) as pilot:
            # Mount the profiles screen and select Turbo.
            profiles = ProfilesScreen()
            pilot.app.push_screen(profiles)
            await pilot.pause()
            table = profiles.query_one("#profiles_table", DataTable)
            table.action_cursor_down()
            await pilot.pause()
            profiles.action_set_active()
            await pilot.pause()

            # 1. The selection persisted through the settings store.
            assert profile_config.get_setting(ACTIVE_PROFILE_SETTING_KEY) == "Turbo"
            active_display = str(
                profiles.query_one("#active_profile_display", Static).content
            )
            assert "Turbo" in active_display

            # 2. THE RUN SCREEN reads it on mount and prefills.
            pilot.app.pop_screen()
            await pilot.pause()
            run = BenchmarkScreen()
            pilot.app.push_screen(run)
            await pilot.pause()
            assert str(run.query_one("#profile_display", Static).content) == \
                "PROFILE: Turbo"
            assert run.query_one("#duration_input", Input).value == "77"
            assert run.query_one("#threads_input", Input).value == "6"
            assert run.query_one("#batch_runs_input", Input).value == "9"
            assert run.query_one("#cooldown_input", Input).value == "11"

    async def test_no_active_profile_uses_defaults(self, profile_config):
        app = wowfactor_app(config=profile_config)
        async with pilot_app(app=app) as pilot:
            run = BenchmarkScreen()
            pilot.app.push_screen(run)
            await pilot.pause()
            display = str(run.query_one("#profile_display", Static).content)
            assert "none" in display.lower()
            # Defaults come from ConfigManager.get_defaults(), not hardcodes.
            defaults = profile_config.get_defaults()
            assert run.query_one("#duration_input", Input).value == \
                str(defaults.duration)


class TestDeleteFlow:
    async def test_delete_goes_through_confirm_modal(self, profile_config):
        profile_config.create_profile(name="Doomed", duration=15)
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            table = screen.query_one("#profiles_table", DataTable)
            table.action_cursor_down()
            await pilot.pause()

            screen.action_delete_profile()
            await pilot.pause()
            modal = pilot.app.screen
            assert isinstance(modal, ConfirmModal)
            assert modal._action == "DELETE_PROFILE"
            assert modal._target == "Doomed"

            # Cancel leaves the profile alone.
            modal.action_cancel()
            await pilot.pause()
            assert profile_config.get_profile("Doomed") is not None

    async def test_confirmed_delete_removes_the_profile(self, profile_config):
        profile_config.create_profile(name="Doomed", duration=15)
        async with pilot_app(app=wowfactor_app(config=profile_config)) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            table = screen.query_one("#profiles_table", DataTable)
            table.action_cursor_down()
            await pilot.pause()

            screen.action_delete_profile()
            await pilot.pause()
            modal = pilot.app.screen
            modal.action_confirm()  # runs DELETE_PROFILE + notifies
            await pilot.pause()
            await pilot.pause()

            assert profile_config.get_profile("Doomed") is None
            # The list refreshed: the placeholder row is back.
            names = [
                str(table.get_cell(rk, "name")) for rk in table.rows
            ]
            assert all("Doomed" not in n for n in names)


class TestMessageContract:
    """ProfileCreatedMessage is a REAL Message (the old plain class was dead)."""

    def test_is_a_textual_message(self):
        msg = ProfileCreatedMessage("My Profile")
        assert isinstance(msg, Message)
        assert msg.profile_name == "My Profile"

    def test_handler_name_resolves_to_on_profile_created(self):
        msg = ProfileCreatedMessage("X")
        # Textual derives handler names from the CLASS NAME — a class ending
        # in "Message" would dispatch to on_profile_created_message. The
        # module pins handler_name to the screen's conventional handler
        # (runtime-verified); the create-flow test proves actual delivery.
        assert msg.handler_name == "on_profile_created"
        assert ProfilesScreen.on_profile_created.__name__ == "on_profile_created"


class TestAppRegistration:
    def test_profiles_screen_registered(self):
        from ui.app import WowFactorTUI

        assert "profiles" in WowFactorTUI.SCREENS
        from ui.screens.profiles import ProfilesScreen as cls

        assert WowFactorTUI.SCREENS["profiles"] is cls

    def test_importable_from_screens_package(self):
        from ui.screens import ProfilesScreen

        assert ProfilesScreen is not None

    def test_deleted_screens_stay_deleted(self):
        import importlib

        for module_name in (
            "ui.screens.profile_selection",
            "ui.screens.profile_creation",
        ):
            with pytest.raises(ModuleNotFoundError):
                importlib.import_module(module_name)


class TestTCSSStyles:
    def test_profile_styles_exist_in_tcss(self):
        with open("ui/styles.tcss") as f:
            content = f.read()
        assert "input_profile_name" in content
        assert "input_duration" in content
        assert "form-error" in content
        assert ".form-error" in content

    def test_profiles_screen_inherits_basescreen(self):
        from ui.screens.base_screen import BaseScreen

        assert issubclass(ProfilesScreen, BaseScreen)
"""ProfilesScreen — real profile management (R-11, plan §4.6).

Merges the decorative ``ProfileSelectionScreen`` (selection was discarded —
audit D5) and ``ProfileCreationScreen`` into ONE screen with an inline
create/edit form and REAL selection semantics:

* selecting a profile writes ``active_profile`` through the JSON settings
  store; the ``run`` screen reads it on mount and prefills duration/threads/
  batch/cooldown from ``BenchmarkProfile.defaults``;
* create/edit/delete go through ``ConfigManager`` (``create_profile`` /
  ``update_profile`` / ``delete_profile`` — the last two were unused before);
* delete is destructive and goes through ``ConfirmModal`` (DELETE_PROFILE);
* ``ProfileCreatedMessage`` is now a REAL ``textual.message.Message``
  subclass (it was a plain class, so ``post_message`` never delivered it and
  ``on_profile_created`` was dead) — it lives in ``ui.messages``.
"""

from __future__ import annotations

import multiprocessing

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import Button, DataTable, Footer, Input, Label, Static

from core.validation import Validation

from ui.messages import ProfileCreatedMessage
from ui.settings_keys import ACTIVE_PROFILE_SETTING_KEY
from ui.shared import app_gradient_ramp, colorize_text_gradient, WowFactorHeader

from .base_screen import BaseScreen
from .confirmation import ConfirmModal

#: The package's single batch-run validator (FIX-D16). Module-level so both the
#: validation path and any future caller share one instance and one bound.
_validation = Validation()


class ProfilesScreen(BaseScreen):
    """Profile list + inline create/edit form + set-active/delete actions."""

    BINDINGS = [
        Binding("n", "create_profile", "Create"),
        Binding("e", "edit_profile", "Edit"),
        Binding("d", "delete_profile", "Delete"),
        Binding("enter", "set_active", "Set active"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._editing_name: str | None = None  # None => form is hidden/create mode

    # ------------------------------------------------------------------ UI

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="profiles-screen"):
            yield WowFactorHeader(id="app-header")
            yield Static(
                colorize_text_gradient("PROFILES", app_gradient_ramp(self.app)),
                classes="title",
            )
            yield Static("", id="active_profile_display")
            yield DataTable(id="profiles_table", classes="result-table", zebra_stripes=True)
            with Horizontal(classes="action-buttons"):
                yield Button("Set Active", id="set_active_btn", variant="primary")
                yield Button("Create", id="create_profile_btn", variant="primary")
                yield Button("Edit", id="edit_profile_btn", variant="default")
                yield Button("Delete", id="delete_profile_btn", variant="error")
            with Container(id="profile_form_container"):
                yield Label("Create Profile", id="profile_title")
                with Container(classes="form-field"):
                    yield Label("Profile Name:")
                    yield Input(placeholder="e.g., Quick Test", id="input_profile_name")
                with Container(classes="form-field"):
                    yield Label("Duration (sec):")
                    yield Input(placeholder="15", id="input_duration", type="integer")
                with Container(classes="form-field"):
                    yield Label("Threads:")
                    yield Input(placeholder="1", id="input_threads", type="integer")
                with Container(classes="form-field"):
                    yield Label("Batch Runs:")
                    yield Input(placeholder="5", id="input_batch_runs", type="integer")
                with Container(classes="form-field"):
                    yield Label("Cooldown (sec):")
                    yield Input(placeholder="5", id="input_cooldown", type="integer")
                yield Static("", id="error_display", classes="form-error")
                with Container(id="profile_buttons"):
                    yield Button("Save", id="save_profile_btn", variant="primary")
                    yield Button("Cancel", id="cancel_form_btn", variant="default")
            with Horizontal(classes="action-buttons"):
                yield Button("Back", id="back_to_main_menu", variant="default")
        yield Footer()

    # ------------------------------------------------------------- loading

    @property
    def _config(self):
        """The app's ConfigManager (same store the run screen reads)."""
        config = getattr(self.app, "config_manager", None)
        if config is None:
            from core.config import config_manager as config  # type: ignore[no-redef]
        return config

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("PROFILES")
        # The inline form is hidden until Create/Edit reveals it (`display`
        # is a post-mount reactive, not a constructor kwarg).
        self.query_one("#profile_form_container", Container).display = False
        self._refresh_list()

    def _refresh_list(self) -> None:
        table = self.query_one("#profiles_table", DataTable)
        # V8: default clear() keeps columns -> DuplicateKey on re-add.
        table.clear(columns=True)
        table.add_column("Profile", key="name")
        table.add_column("Duration", key="duration")
        table.add_column("Threads", key="threads")
        table.add_column("Batch", key="batch")
        table.add_column("Cooldown", key="cooldown")
        table.add_column("Active", key="active")

        active = self._config.get_setting(ACTIVE_PROFILE_SETTING_KEY)
        for name, profile in self._config.get_all_profiles().items():
            defaults = profile.defaults
            table.add_row(
                name,
                f"{defaults.duration}s",
                str(defaults.num_threads),
                str(defaults.batch_runs),
                f"{defaults.cooldown_seconds}s",
                "◉ ACTIVE" if name == active else "",
            )
        if table.row_count == 0:
            table.add_row(
                "No profiles yet — press n to create one",
                "", "", "", "", "",
            )

        display = self.query_one("#active_profile_display", Static)
        if isinstance(active, str) and self._config.get_profile(active) is not None:
            display.update(f"ACTIVE PROFILE: {active}")
        else:
            display.update("ACTIVE PROFILE: none — runs use the default settings")

    # ----------------------------------------------------------- selection

    def _selected_profile_name(self) -> str | None:
        table = self.query_one("#profiles_table", DataTable)
        if table.row_count == 0:
            return None
        try:
            row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        except Exception:
            return None
        cell = table.get_cell(row_key, "name")
        name = str(cell)
        if name.startswith("No profiles"):
            return None
        return name

    def action_set_active(self) -> None:
        """Enter / Set Active — persist the active profile (fixes D5).

        FIX-D18 (same bug class): ``set_setting`` returns a bool and the old
        body discarded it, so an unwritable config dir produced a green
        "Active profile: X" toast while nothing was written and the choice
        silently reverted on restart. The failure is now reported.
        """
        name = self._selected_profile_name()
        if name is None:
            self.app.notify("Select a profile first.", severity="warning")
            return
        if not self._config.set_setting(ACTIVE_PROFILE_SETTING_KEY, name):
            self.app.notify(
                f"Could not save the active profile '{name}' — the settings "
                "file is not writable. It will revert on restart.",
                severity="error",
            )
            return
        self.app.notify(f"Active profile: {name}", severity="success")
        self._refresh_list()

    @on(Button.Pressed, "#set_active_btn")
    def _handle_set_active(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_set_active()

    # ------------------------------------------------------- create/edit

    def action_create_profile(self) -> None:
        """``n`` — open the inline form in create mode."""
        self._editing_name = None
        self.query_one("#profile_title", Label).update("Create Profile")
        self._set_inputs("", "15", "1", "5", "5")
        self._show_form()

    def action_edit_profile(self) -> None:
        """``e`` — open the inline form prefilled with the selection."""
        name = self._selected_profile_name()
        if name is None:
            self.app.notify("Select a profile to edit.", severity="warning")
            return
        profile = self._config.get_profile(name)
        if profile is None:
            self.app.notify(f"Profile '{name}' no longer exists.", severity="error")
            self._refresh_list()
            return
        self._editing_name = name
        d = profile.defaults
        self.query_one("#profile_title", Label).update(f"Edit Profile: {name}")
        self._set_inputs(name, str(d.duration), str(d.num_threads),
                           str(d.batch_runs), str(d.cooldown_seconds))
        self._show_form()

    def _show_form(self) -> None:
        form = self.query_one("#profile_form_container", Container)
        form.display = True
        self._clear_error()
        self.query_one("#input_profile_name", Input).focus()

    def _set_inputs(self, name: str, duration: str, threads: str,
                    batch: str, cooldown: str) -> None:
        self.query_one("#input_profile_name", Input).value = name
        self.query_one("#input_duration", Input).value = duration
        self.query_one("#input_threads", Input).value = threads
        self.query_one("#input_batch_runs", Input).value = batch
        self.query_one("#input_cooldown", Input).value = cooldown

    def _get_input(self, input_id: str) -> str:
        return self.query_one(f"#{input_id}", Input).value

    def _get_int_input(self, input_id: str, default: int = 0) -> int:
        try:
            return int(self._get_input(input_id))
        except (ValueError, TypeError):
            return default

    def _clear_error(self) -> None:
        error = self.query_one("#error_display", Static)
        error.update("")
        error.remove_class("visible")

    def _show_error(self, message: str) -> None:
        error = self.query_one("#error_display", Static)
        error.update(message)
        error.add_class("visible")

    def _validate_inputs(self) -> tuple[bool, str]:
        """Validation rules carried over from ProfileCreationScreen (R-14)."""
        name = self._get_input("input_profile_name").strip()
        if not name:
            return False, "Profile name is required."
        if len(name) > 100:
            return False, "Profile name must be 100 characters or less."
        existing = self._config.get_all_profiles()
        if self._editing_name is None and name in existing:
            return False, f"A profile named '{name}' already exists."

        duration = self._get_int_input("input_duration")
        if duration <= 0:
            return False, "Duration must be a positive number."
        if duration > 3600:
            return False, "Duration must not exceed 3600 seconds (1 hour)."

        threads = self._get_int_input("input_threads")
        max_threads = multiprocessing.cpu_count() or 1
        if threads < 1:
            return False, "Threads must be at least 1."
        if threads > max_threads:
            return False, f"Threads cannot exceed available CPUs ({max_threads})."

        # FIX-D16: ONE validator. This screen used to hand-roll its own bounds
        # (``>= 1``) while ``core.validation`` required ``>= 2`` for the same
        # field, and the Run screen prefills from a saved profile — so a profile
        # this screen happily saved was rejected by the Run screen it feeds.
        # Both screens now call ``Validation.validate_batch_runs``, whose floor
        # and ceiling are documented constants there.
        _, runs_err = _validation.validate_batch_runs(
            self._get_input("input_batch_runs")
        )
        if runs_err:
            return False, runs_err

        cooldown = self._get_int_input("input_cooldown")
        if cooldown < 0:
            return False, "Cooldown must be 0 or greater."
        if cooldown > 300:
            return False, "Cooldown must not exceed 300 seconds (5 minutes)."

        return True, ""

    @on(Button.Pressed, "#save_profile_btn")
    def _handle_save(self, event: Button.Pressed) -> None:
        event.stop()
        self._clear_error()
        is_valid, error_msg = self._validate_inputs()
        if not is_valid:
            self._show_error(error_msg)
            return

        name = self._get_input("input_profile_name").strip()
        duration = self._get_int_input("input_duration")
        threads = self._get_int_input("input_threads")
        batch_runs = self._get_int_input("input_batch_runs")
        cooldown = self._get_int_input("input_cooldown")

        try:
            if self._editing_name is not None:
                ok = self._config.update_profile(
                    name=self._editing_name,
                    duration=duration,
                    num_threads=threads,
                    batch_runs=batch_runs,
                    cooldown_seconds=cooldown,
                )
                if ok:
                    self.app.notify(
                        f"Profile '{self._editing_name}' updated.",
                        severity="success",
                    )
                    self._hide_form()
                    self._refresh_list()
                else:
                    self._show_error(f"Failed to update profile '{name}'.")
            else:
                ok = self._config.create_profile(
                    name=name,
                    duration=duration,
                    num_threads=threads,
                    batch_runs=batch_runs,
                    cooldown_seconds=cooldown,
                )
                if ok:
                    # REAL Message now (ui.messages) — delivered to
                    # on_profile_created below; the old plain-class version
                    # was never delivered (audit D5).
                    self.post_message(ProfileCreatedMessage(name))
                else:
                    self._show_error(f"Failed to create profile '{name}'.")
        except Exception as exc:  # surfaced, never swallowed
            self._show_error(f"Error saving profile: {exc}")

    def on_profile_created(self, message: ProfileCreatedMessage) -> None:
        """Refresh after a create — the handler that was dead before R-11."""
        self.app.notify(
            f"Profile '{message.profile_name}' created.", severity="success"
        )
        self._hide_form()
        self._refresh_list()

    def _hide_form(self) -> None:
        self.query_one("#profile_form_container", Container).display = False
        self._editing_name = None

    @on(Button.Pressed, "#cancel_form_btn")
    def _handle_cancel_form(self, event: Button.Pressed) -> None:
        event.stop()
        self._hide_form()

    @on(Button.Pressed, "#create_profile_btn")
    def _handle_create(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_create_profile()

    @on(Button.Pressed, "#edit_profile_btn")
    def _handle_edit(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_edit_profile()

    # -------------------------------------------------------------- delete

    def action_delete_profile(self) -> None:
        """``d`` — destructive, so it goes through the ConfirmModal."""
        name = self._selected_profile_name()
        if name is None:
            self.app.notify("Select a profile to delete.", severity="warning")
            return
        self.app.push_screen(
            ConfirmModal(
                title="DELETE PROFILE",
                body=f"Permanently delete profile '{name}'? "
                     "This cannot be undone.",
                confirm_label="Delete",
                action="DELETE_PROFILE",
                target=name,
            ),
            callback=self._delete_done,
        )

    def _delete_done(self, confirmed: bool) -> None:
        if confirmed:
            self._refresh_list()

    @on(Button.Pressed, "#delete_profile_btn")
    def _handle_delete(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_delete_profile()

    # --------------------------------------------------------------- misc

    @on(Button.Pressed, "#back_to_main_menu")
    def _handle_back(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_go_back()
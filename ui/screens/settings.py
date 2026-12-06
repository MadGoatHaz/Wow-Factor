"""SettingsScreen — the only in-app way to reach every theme (R-12, plan §4.7).

Before this screen, ``high-contrast`` and ``classic`` were reachable ONLY via
the ``WOWFACTOR_THEME`` env var (audit D24: "3 themes shipped, 1 reachable").
This screen makes all three reachable in-app:

* Appearance — theme ``RadioSet``; switching LIVE-applies ``app.theme``
  (runtime-verified, audit V16) and persists via ``ConfigManager.set_setting``
  so ``_resolve_theme_name``'s persisted-setting branch is live, not dead;
* Motion — ``reduced_motion`` / ``crt_overlay`` switches (the contract keys
  ``ui.app`` already defines; screens consult ``app.reduced_motion``);
* Audio / Ceremony — ``sound`` / ``ceremony`` switches (all default OFF);
* Data — valid/invalid/corrupt counts from the typed ``ResultIndex``,
  ``Clear Invalid Scores`` through the generic ``ConfirmModal`` (the real
  ``cleanup_invalid_scores()`` now runs and reports the real count — audit
  D1), and the export directory.
"""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Footer, RadioButton, RadioSet, Static, Switch

from core.exporters import EXPORT_DIR
from core.results import get_index

from ui.settings_keys import (
    CEREMONY_SETTING_KEY,
    CRT_OVERLAY_SETTING_KEY,
    MOTION_SETTING_DEFAULTS,
    REDUCED_MOTION_SETTING_KEY,
    SOUND_SETTING_KEY,
    THEME_SETTING_KEY,
)
from ui.shared import app_gradient_ramp, colorize_text_gradient, WowFactorHeader

from .base_screen import BaseScreen
from .confirmation import ConfirmModal

#: Theme RadioSet id -> theme name (registry keys from ui.theme.build_themes).
_THEME_RADIO_IDS = {
    "theme_arcade": "arcade",
    "theme_high_contrast": "high-contrast",
    "theme_classic": "classic",
}
_THEME_ID_BY_NAME = {v: k for k, v in _THEME_RADIO_IDS.items()}


class SettingsScreen(BaseScreen):
    """Appearance / motion / audio / ceremony / data controls."""

    def __init__(self) -> None:
        super().__init__()

    # ------------------------------------------------------------------ UI

    def compose(self) -> ComposeResult:
        # The theme radio AND the switches are initialised AT COMPOSE TIME
        # from the current state: a reactive's INITIAL set never posts
        # Changed (Textual prevents it), so no spurious handler fires at
        # mount. (Setting values post-mount queued the Changed
        # asynchronously — the screen tried to re-apply the theme /
        # re-persist switches — InvalidThemeError under a non-WowFactor
        # app, and config writes from mount-time sync.)
        current = str(getattr(self.app, "theme", ""))
        active_radio = _THEME_ID_BY_NAME.get(current, "theme_arcade")
        config = self._config
        motion_defaults = MOTION_SETTING_DEFAULTS
        switch_values = {
            "switch_reduced_motion": bool(
                config.get_setting(REDUCED_MOTION_SETTING_KEY,
                                   motion_defaults[REDUCED_MOTION_SETTING_KEY])
            ),
            "switch_crt_overlay": bool(
                config.get_setting(CRT_OVERLAY_SETTING_KEY,
                                   motion_defaults[CRT_OVERLAY_SETTING_KEY])
            ),
            "switch_sound": bool(
                config.get_setting(SOUND_SETTING_KEY,
                                   motion_defaults[SOUND_SETTING_KEY])
            ),
            "switch_ceremony": bool(
                config.get_setting(CEREMONY_SETTING_KEY,
                                   motion_defaults[CEREMONY_SETTING_KEY])
            ),
        }

        with VerticalScroll(classes="settings-screen"):
            yield WowFactorHeader(id="app-header")
            yield Static(
                colorize_text_gradient("SETTINGS", app_gradient_ramp(self.app)),
                classes="title",
            )

            yield Static("APPEARANCE", classes="section-title")
            with RadioSet(id="theme_radioset"):
                yield RadioButton(
                    "Arcade (neon)", id="theme_arcade",
                    value=(active_radio == "theme_arcade"),
                )
                yield RadioButton(
                    "High Contrast", id="theme_high_contrast",
                    value=(active_radio == "theme_high_contrast"),
                )
                yield RadioButton(
                    "Classic", id="theme_classic",
                    value=(active_radio == "theme_classic"),
                )

            yield Static("MOTION", classes="section-title")
            yield Switch(
                value=switch_values["switch_reduced_motion"],
                id="switch_reduced_motion",
            )
            yield Static("Reduced motion — disables visual pulses and overlays",
                         classes="form-label")
            yield Switch(
                value=switch_values["switch_crt_overlay"],
                id="switch_crt_overlay",
            )
            yield Static("CRT scanline overlay (auto-hides on small terminals)",
                         classes="form-label")

            yield Static("AUDIO", classes="section-title")
            yield Switch(
                value=switch_values["switch_sound"], id="switch_sound"
            )
            yield Static("Terminal bell on completion", classes="form-label")

            yield Static("CEREMONY", classes="section-title")
            yield Switch(
                value=switch_values["switch_ceremony"], id="switch_ceremony"
            )
            yield Static("Completion ceremony (also honored by WOWFACTOR_NO_CEREMONY=1)",
                         classes="form-label")

            yield Static("DATA", classes="section-title")
            yield Static("SCANNING…", id="data_counts")
            yield Static(f"Export directory: {EXPORT_DIR}/", id="export_dir_display",
                         classes="form-label")
            yield Button("Clear Invalid Scores", id="clear_invalid_btn", variant="error")

            with Horizontal(classes="action-buttons"):
                yield Button("Back", id="back_to_main_menu", variant="default")
        yield Footer()

    # ------------------------------------------------------------- loading

    @property
    def _config(self):
        config = getattr(self.app, "config_manager", None)
        if config is None:
            from core.config import config_manager as config  # type: ignore[no-redef]
        return config

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("SETTINGS")
        # Counts need a disk scan -> threaded worker (R-05), inline skeleton.
        # (Theme radios + switches are compose-time initialisers — no
        # mount-time sync, so no spurious Changed messages at mount.)
        self.run_worker(self._load_counts, thread=True, group="data_loading",
                        exclusive=True)

    def _load_counts(self) -> None:
        """Worker thread: typed ResultIndex counts (never a UI-thread scan)."""
        try:
            index = get_index()
            index.refresh()
            counts = index.counts()
        except Exception as exc:
            self.app.call_from_thread(self._render_counts_error, str(exc))
            return
        self.app.call_from_thread(self._render_counts, counts)

    def _render_counts(self, counts) -> None:
        widget = self.query_one("#data_counts", Static)
        widget.update(
            f"{counts.valid} valid · {counts.invalid} invalid · "
            f"{counts.corrupt} corrupt · {counts.unique_cpus} CPU(s) · "
            f"{counts.unique_platforms} platform(s)"
        )

    def _render_counts_error(self, message: str) -> None:
        self.query_one("#data_counts", Static).update(
            f"✘ Could not read result counts — {message}"
        )

    # ------------------------------------------------------------- theme

    @on(RadioSet.Changed, "#theme_radioset")
    def _on_theme_changed(self, event: RadioSet.Changed) -> None:
        event.stop()
        theme_name = _THEME_RADIO_IDS.get(event.pressed.id)
        if theme_name is None or theme_name == self.app.theme:
            return
        # Live-apply (V16: app.theme assignment works at runtime) + persist.
        self.app.theme = theme_name
        self._config.set_setting(THEME_SETTING_KEY, theme_name)
        self.app.notify(f"Theme: {theme_name}", severity="success")

    # ----------------------------------------------------------- switches

    @on(Switch.Changed, "#switch_reduced_motion")
    def _on_reduced_motion(self, event: Switch.Changed) -> None:
        self._persist_switch(REDUCED_MOTION_SETTING_KEY, event.switch.value)

    @on(Switch.Changed, "#switch_crt_overlay")
    def _on_crt(self, event: Switch.Changed) -> None:
        self._persist_switch(CRT_OVERLAY_SETTING_KEY, event.switch.value)

    @on(Switch.Changed, "#switch_sound")
    def _on_sound(self, event: Switch.Changed) -> None:
        self._persist_switch(SOUND_SETTING_KEY, event.switch.value)

    @on(Switch.Changed, "#switch_ceremony")
    def _on_ceremony(self, event: Switch.Changed) -> None:
        self._persist_switch(CEREMONY_SETTING_KEY, event.switch.value)

    def _persist_switch(self, key: str, value: bool) -> None:
        self._config.set_setting(key, value)

    # --------------------------------------------------------------- data

    @on(Button.Pressed, "#clear_invalid_btn")
    def _handle_clear_invalid(self, event: Button.Pressed) -> None:
        event.stop()
        index = get_index()
        counts = index.counts()
        total = counts.invalid + counts.corrupt
        self.app.push_screen(
            ConfirmModal(
                title="CLEAR INVALID SCORES",
                body=f"Found {total} invalid/corrupt result file(s). "
                     "Delete them permanently?",
                confirm_label="Clear All",
                action="CLEAR_INVALID",
                count=total,
            ),
            callback=self._clear_invalid_done,
        )

    def _clear_invalid_done(self, confirmed: bool) -> None:
        if confirmed:
            # Counts changed on disk; refresh the inline readout.
            self.run_worker(self._load_counts, thread=True,
                            group="data_loading", exclusive=True)

    @on(Button.Pressed, "#back_to_main_menu")
    def _handle_back(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_go_back()
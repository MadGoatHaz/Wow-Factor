"""HelpScreen — discoverability (plan §4.8).

Content is GENERATED LIVE from the ``App.SCREENS`` registry and each screen
class's ``BINDINGS``, so it cannot drift from the real keymaps. Also states
the command-palette note and the honest accessibility limitation (plan §2.6
item 7: Textual exposes no screen-reader API — accessibility here means
contrast, glyph+text redundancy, keyboard completeness, and motion control).
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Container, VerticalScroll
from textual.widgets import Button, Footer, Static

from ui.shared import app_gradient_ramp, colorize_text_gradient, WowFactorHeader

from .base_screen import BaseScreen

#: CRT dither section rule (plan §2.5).
SCANLINE_RULE = "▓▒░" * 20

#: Honesty statement (plan §2.6 item 7) — rendered verbatim.
A11Y_STATEMENT = (
    "ACCESSIBILITY: Textual exposes no screen-reader API. Accessibility in "
    "WowFactor means WCAG-checked contrast, glyph+text redundancy (never "
    "color alone), keyboard completeness, and motion control — not "
    "assistive-technology support."
)

COMMAND_PALETTE_NOTE = (
    "COMMAND PALETTE: press ctrl+p anywhere for the built-in command palette."
)


class HelpScreen(BaseScreen):
    """Live-generated keymap reference for every registered screen."""

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="screen-container"):
            yield WowFactorHeader(id="app-header")
            yield Static(
                colorize_text_gradient("HELP", app_gradient_ramp(self.app)),
                classes="title",
            )
            yield Static(SCANLINE_RULE, classes="scanline-rule")
            yield Static("", id="bindings_content")
            yield Static("", id="help_notes")
            with Container(classes="action-buttons"):
                yield Button("Back", id="back_to_main_menu", variant="default")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("HELP")
        self._render_bindings()
        self.query_one("#help_notes", Static).update(
            f"{COMMAND_PALETTE_NOTE}\n\n{A11Y_STATEMENT}"
        )

    def _render_bindings(self) -> None:
        """Generate the keymap from the registry — cannot drift.

        The ``ui.app`` import is function-level on purpose: ``ui.app`` imports
        this module for the SCREENS registry, so a module-level import here
        would be circular.
        """
        from ui.app import WowFactorTUI

        lines: list[str] = []
        for screen_key, screen_cls in WowFactorTUI.SCREENS.items():
            lines.append(screen_key.replace("_", " ").upper())
            bindings = getattr(screen_cls, "BINDINGS", None) or []
            if not bindings:
                lines.append("  (no screen-specific bindings)")
            for binding in bindings:
                # BINDINGS entries are Binding objects or (key, action, desc)
                # tuples depending on the screen. NOTE: the tuple fallback
                # must not be an eager getattr default — Binding is not
                # subscriptable (crashed the first boot smoke).
                if isinstance(binding, tuple):
                    key = binding[0]
                    description = binding[2] if len(binding) > 2 else ""
                else:
                    key = binding.key
                    description = binding.description or ""
                lines.append(f"  {str(key):>14}   {description}")
            lines.append("")
        self.query_one("#bindings_content", Static).update("\n".join(lines))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back_to_main_menu":
            self.action_go_back()
            event.stop()
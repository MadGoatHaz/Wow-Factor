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


def _advertised_bindings(screen_cls, app) -> list[tuple[str, str]]:
    """The ``(display_key, description)`` pairs a screen actually advertises.

    This is the set the ``Footer`` renders for that screen — nothing more,
    nothing less (FIX-D15).

    Order of preference:

    1. ``screen_cls._merge_bindings()`` — Textual's OWN merge, the same call the
       ``Footer`` reaches through ``screen.active_bindings``. Using it means Help
       cannot drift from the Footer by construction, including the
       same-key subclass override the main menu relies on (its ``b``/``escape``
       rebind ``quit_confirm`` over ``BaseScreen``'s ``go_back``) and the
       ``show=False`` system bindings (``tab``, ``shift+tab``, ``ctrl+c``) the
       Footer deliberately omits.
    2. A local MRO walk mirroring that algorithm, for a Textual build that does
       not expose the private helper. Same semantics: reversed MRO, each
       class's OWN ``__dict__`` BINDINGS only, later (more derived) classes
       winning a key.

    Keys are formatted with ``App.get_key_display`` — the public formatter the
    Footer itself calls — so ``question_mark`` reads ``?`` and ``ctrl+s`` reads
    ``^s`` here exactly as it does in the footer bar.
    """
    merged = getattr(screen_cls, "_merge_bindings", None)
    if callable(merged):
        try:
            shown = merged().shown_keys
        except Exception:  # pragma: no cover — defensive, never crash Help
            shown = None
        if shown is not None:
            return [
                (_key_display(app, binding), binding.description or "")
                for binding in shown
            ]

    # Fallback: the MRO walk, matching Widget._merge_bindings semantics —
    # reversed MRO, each class's OWN ``__dict__`` BINDINGS only (never an
    # inherited list re-read), and a more derived class replacing a base one
    # on the same key. ``show=False`` (the system bindings) removes the key.
    collected: dict[str, str] = {}
    for klass in reversed(getattr(screen_cls, "__mro__", [screen_cls])):
        declared = getattr(klass, "__dict__", {}).get("BINDINGS") or []
        for entry in declared:
            if isinstance(entry, tuple):
                # (key, action, description[, show]) — the tuple form several
                # screens use. Binding is not subscriptable, so this branch is
                # a real isinstance test, not an eager getattr default.
                key = str(entry[0])
                description = str(entry[2]) if len(entry) > 2 else ""
                show = bool(entry[3]) if len(entry) > 3 else True
            else:
                key = str(entry.key)
                description = str(entry.description or "")
                show = bool(entry.show)
            if show:
                collected[key] = description
            else:
                collected.pop(key, None)
    return [(key, description) for key, description in collected.items()]


def _key_display(app, binding) -> str:
    """Format one binding's key the way the Footer does."""
    formatter = getattr(app, "get_key_display", None)
    if callable(formatter):
        try:
            return str(formatter(binding))
        except Exception:  # pragma: no cover — defensive
            pass
    from textual.keys import format_key

    return format_key(binding.key)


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

        FIX-D15: this used to read ``getattr(screen_cls, "BINDINGS")``, which
        returns ONLY the subclass's own list — Python attribute lookup does not
        merge. Textual DOES merge across the MRO (``Widget._merge_bindings``,
        which is what ``Footer`` renders through ``screen.active_bindings``),
        so ``b``/``escape``/``q``/``?`` — declared once on ``BaseScreen`` — were
        missing from Help on Run, Scores, Compare, Insights and Profiles, and
        ``q``/``?`` were missing from the Menu, while the Footer on the SAME
        screen advertised them. The two views of one keymap contradicted each
        other, which is exactly the drift the docstring promised was impossible.
        The merge below is Textual's own, so Help and the Footer now read the
        same source; ``tests/test_uistate_config_batch.py`` asserts they agree
        for every registered screen.
        """
        from ui.app import WowFactorTUI

        lines: list[str] = []
        for screen_key, screen_cls in WowFactorTUI.SCREENS.items():
            lines.append(screen_key.replace("_", " ").upper())
            bindings = _advertised_bindings(screen_cls, self.app)
            if not bindings:
                lines.append("  (no screen-specific bindings)")
            for key, description in bindings:
                lines.append(f"  {key:>14}   {description}")
            lines.append("")
        self.query_one("#bindings_content", Static).update("\n".join(lines))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back_to_main_menu":
            self.action_go_back()
            event.stop()
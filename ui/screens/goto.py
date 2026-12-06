"""Goto-page prompt modal (R-09, plan §4.10).

Implements the dead ``g`` binding of the scores screen as a real prompt.
``ModalScreen`` facts verified at runtime (work/scratch/probe_r04_verify.log):
a bare modal does NOT escape-dismiss in Textual 8.2.8, so escape is bound
explicitly; ``dismiss(result)`` feeds the ``push_screen`` callback.
"""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.screen import ModalScreen
from textual.widgets import Input, Static


class GotoPageModal(ModalScreen[int | None]):
    """Prompt for a page number; dismisses with the page, or ``None``."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
    ]

    CSS = """
    GotoPageModal {
        align: center middle;
    }

    #goto-dialog {
        width: 44;
        height: auto;
        border: heavy $border-strong;
        background: $bg-card;
        padding: 1 2;
    }

    #goto-title {
        text-style: bold;
        color: $text-primary;
        text-align: center;
        margin-bottom: 1;
    }

    #goto-hint {
        color: $text-muted;
        text-align: center;
        margin-top: 1;
    }
    """

    def __init__(self, total_pages: int) -> None:
        super().__init__()
        self._total_pages = max(1, total_pages)

    def compose(self) -> ComposeResult:
        with Container(id="goto-dialog"):
            yield Static(f"GO TO PAGE (1-{self._total_pages})", id="goto-title")
            yield Input(
                placeholder="Page number",
                type="integer",
                id="goto_input",
            )
            yield Static("Enter to jump · Escape to cancel", id="goto-hint")

    def on_mount(self) -> None:
        # FIX-S10: guard the focus, exactly as ConfirmModal.on_mount does.
        # A programmatically dismissed modal can reach on_mount before its
        # children are composed, and ``query_one`` then raises NoMatches —
        # inside a mount handler, i.e. through App._handle_exception, the same
        # fatal funnel that killed the app on the DuplicateIds crash. Probed at
        # runtime (work/scratch/launcher_deps/probe_suspects_before.log, S-10):
        # dismissing before the first refresh produced
        # "NoMatches: No nodes match '#goto_input' on GotoPageModal()".
        # Focusing the input must never be able to take the app down.
        try:
            self.query_one("#goto_input", Input).focus()
        except Exception:  # noqa: BLE001 — pre-compose dismissal edge
            pass

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Input.Submitted, "#goto_input")
    def _handle_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        raw = event.value.strip()
        try:
            page = int(raw)
        except ValueError:
            page = -1
        if 1 <= page <= self._total_pages:
            self.dismiss(page)
            return
        self.app.notify(
            f"Enter a page number between 1 and {self._total_pages}.",
            severity="warning",
        )
        self.dismiss(None)
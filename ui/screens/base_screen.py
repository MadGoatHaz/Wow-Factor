"""
Base screen classes.

This module provides:
- ScreenWithServices: Mixin class for Textual screens (historical name — the
  dead DI surface was removed in R-16; it now provides NavigationManager access)
- BaseScreen: Template class for extracted screens with Footer widget
"""

from typing import Any, Optional
from textual.app import ComposeResult
from textual.screen import Screen as TextualScreen
from textual.widgets import Footer


class ScreenWithServices:
    """
    Mixin for Textual screens providing navigation access.

    R-16 / C5 / D15: the former ``services`` / ``get_service`` /
    ``has_service`` surface is DELETED. It was dead on arrival — it did
    ``from core import _registry``, but ``core/__init__.py`` never defined
    ``_registry``, so every access raised ImportError; ``register_builtin_services``
    was never called; and the ``core/services/`` package it pointed at was
    deleted with it. The class keeps its historical name because the
    reachability test uses it as a structural base; the live member is
    ``navigation``, which every screen uses.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._navigation: Optional[Any] = None

    @property
    def navigation(self) -> Any:
        """
        Get the NavigationManager singleton instance.

        Lazy-loads the NavigationManager on first access.
        This provides a convenient way for screens to navigate without
        needing to import the manager directly.

        Returns:
            The NavigationManager singleton instance.
        """
        if self._navigation is None:
            from ui.navigation import NavigationManager
            self._navigation = NavigationManager()
        return self._navigation


class BaseScreen(ScreenWithServices, TextualScreen):
    """
    Template class for extracted screens with service injection.

    This base class combines:
    - ScreenWithServices: NavigationManager access (the historical DI surface
      was deleted in R-16 — see that class)
    - TextualScreen: The base Textual Screen class

    R-04..R-13 (plan §3.3): the action vocabulary is HARMONIZED here — every
    screen gets ``go_back``, ``quit_app`` and ``help`` plus the matching
    bindings (``b``/``escape`` back, ``q`` quit, ``?`` help). Subclasses that
    need a different escape behaviour (the main menu's quit-confirm) override
    the key; Textual resolves same-key subclass bindings over the base ones
    (runtime-verified). Modals do NOT inherit this class — ``ModalScreen``
    supplies its own dismiss, and 8.2.8 bare modals do not escape-dismiss
    (runtime-verified), so each modal binds escape explicitly.
    """

    BINDINGS = [
        ("b", "go_back", "Back"),
        ("escape", "go_back", "Back"),
        ("q", "quit_app", "Quit"),
        ("?", "help", "Help"),
    ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    def action_go_back(self) -> None:
        """Pop back to the previous screen (unified across all screens)."""
        self.navigation.go_back()

    def action_quit_app(self) -> None:
        """Exit the application (unified across all screens)."""
        self.app.exit()

    def action_help(self) -> None:
        """Open the help screen (unified across all screens)."""
        self.navigation.navigate_to("help")

    def compose(self) -> ComposeResult:
        """
        Compose the base screen widget tree.

        Yields a Footer widget that auto-docks to the bottom and displays
        keybindings from the screen's BINDINGS attribute. Subclasses should
        yield their content first, then include Footer via:
            yield Footer()
        or by calling yield from super().compose() at the end.
        """
        yield Footer()

    def on_show(self) -> None:
        """
        Called when the screen is shown.

        Override this method in subclasses to implement
        initialization logic that must wait until the screen is visible.
        """
        pass

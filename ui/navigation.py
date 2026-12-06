"""Navigation Manager for WowFactor TUI.

Provides centralized screen navigation management to decouple screens from each other.

R-04..R-13 cleanup (plan §3.3, §6.3):
  * ``notify()`` is DELETED — it wrapped ``ToastNotification.show`` in
    ``try/except Exception: pass``, hiding every toast failure, and
    ``ToastNotification`` itself could never dismiss (Textual 8.2.8 has no
    ``Widget.after()``/``.schedule()`` — runtime-verified, audit V5/D4).
    Screens call ``app.notify(message, severity=..., timeout=...)`` directly
    (the native toast auto-dismisses; timeout is in SECONDS — verified);
  * ``reset_to_main()`` is DELETED — it was dead (only tests called it; audit
    C5). The mid-run quit path is the ``QUIT_MIDRUN`` ConfirmModal, which
    exits the app; popping back to a menu was never part of any flow;
  * ``navigate_to`` / ``go_back`` keep their contract.
"""

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from ui.app import WowFactorTUI


class NavigationManager:
    """Singleton service that manages screen navigation in the application.

    This class provides a centralized way to navigate between screens using
    string-based screen names rather than direct class instantiation, which
    decouples screens from each other and centralizes application flow.
    """

    _instance: Optional['NavigationManager'] = None
    _app: Optional['WowFactorTUI'] = None

    def __new__(cls) -> 'NavigationManager':
        """Singleton pattern implementation."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def initialize(self, app: 'WowFactorTUI') -> None:
        """Initialize the NavigationManager with a reference to the main app.

        Args:
            app: The WowFactorTUI application instance.
        """
        self._app = app

    @property
    def app(self) -> 'WowFactorTUI':
        """Get the app reference."""
        if self._app is None:
            raise RuntimeError("NavigationManager not initialized. Call initialize() first.")
        return self._app

    def navigate_to(self, screen_name: str, **kwargs) -> None:
        """Navigate to a screen by its registered name.

        Args:
            screen_name: The key used in the app's SCREENS registry.
            **kwargs: Optional keyword arguments passed to the screen constructor.
        """
        if screen_name not in self.app.SCREENS:
            raise ValueError(f"Unknown screen name: {screen_name}. Available screens: {list(self.app.SCREENS.keys())}")

        screen_class = self.app.SCREENS[screen_name]
        # Instantiate the screen with any provided kwargs
        screen_instance = screen_class(**kwargs)
        self.app.push_screen(screen_instance)

    def go_back(self) -> None:
        """Pop the current screen and return to the previous one.

        F-4 (CLOSE-OUT) note: the screen stack is ``[blank_default, menu, ...]``
        — Textual auto-pushes a blank ``Screen`` at index 0 and the menu is
        pushed on top (see ui/app.py::on_mount). ``go_back`` is only ever
        reachable from a CHILD screen (MainMenuScreen binds b/escape to
        quit_confirm, not go_back), so a pop always lands on the menu, never on
        the blank default. A programmatic ``go_back()`` while the MENU is active
        would pop onto that blank default — no binding, button, or code path in
        ui/ does this, and
        tests/test_closeout_fixes.py::TestF4BlankDefaultScreenUnreachable pins
        it. Do not "fix" this by popping past the menu; the blank default has no
        clean removal in Textual 8.2.8 (compose() nests, get_default_screen()
        duplicates — both measured regressions).
        """
        if len(self.app.screen_stack) > 1:
            self.app.pop_screen()
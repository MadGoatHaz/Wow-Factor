"""
Toast Notification System
Provides a centralized, transient notification widget for consistent user feedback.

R-14 (audit DESIGN_SYSTEM item 6): the hardcoded ``ColorPalette()`` hex reads
and the "round cyan" border are gone. Severity colors resolve from the ACTIVE
theme's variables (``app.theme_variables``) via :func:`notification_colors`,
falling back to the classic pool when no app is attached. Foreground is
``text-dark`` on every severity background: the old pairing (light text on
neon green/red) measured ~1.2-3.4:1 — below AA — while dark-on-bright clears
AA in all three themes (asserted in tests/test_design_system.py).

NOTE: R-04 (notifications chunk) deletes this class wholesale in favour of
Textual's native ``App.notify``; until then it must at least stay on-theme.
"""

from enum import Enum
import time
from typing import Optional, Callable, Dict

from ui.theme import CLASSIC_THEME_VARIABLES


class NotificationType(Enum):
    """Defines the visual style categories for notifications."""
    SUCCESS = "success"
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


#: Severity -> design token carrying the background color.
SEVERITY_TOKENS: Dict[NotificationType, str] = {
    NotificationType.SUCCESS: "color-success",
    NotificationType.ERROR: "color-error",
    NotificationType.WARNING: "color-warning",
    NotificationType.INFO: "color-info",
}


def notification_colors(
    variables: Optional[Dict[str, str]] = None,
) -> Dict[NotificationType, Dict[str, str]]:
    """Severity -> {bg, fg, border-color} resolved from theme variables.

    ``border`` is the hex for the toast's "round" border; ``fg`` is
    ``text-dark`` so text-on-severity-background clears WCAG AA in every
    theme (light-on-neon did not).
    """
    pool = variables or CLASSIC_THEME_VARIABLES
    fg = pool.get("text-dark", CLASSIC_THEME_VARIABLES["text-dark"])
    return {
        severity: {
            "bg": pool.get(token, CLASSIC_THEME_VARIABLES[token]),
            "fg": fg,
            "border": fg,
        }
        for severity, token in SEVERITY_TOKENS.items()
    }


class ToastNotification:
    """
    A lightweight, overlay widget that displays transient messages.
    Supports auto-dismiss and multiple visual styles.
    
    Attributes:
        message (str): The text content of the notification.
        type (NotificationType): Determines the color scheme/style.
        duration (int): Time in seconds before automatic dismissal.
        on_dismissed (Callable): Optional callback when notification closes.
    """

    def __init__(
        self,
        message: str,
        type_: NotificationType = NotificationType.INFO,
        duration: int = 3,
        on_dismissed: Optional[Callable] = None,
        variables: Optional[Dict[str, str]] = None,
    ):
        """
        Initialize the ToastNotification.

        Args:
            message: The notification text to display.
            type_: Visual style category (default: INFO).
            duration: Auto-dismiss time in seconds (default: 3).
            on_dismissed: Callback function triggered when dismissed.
            variables: Theme variable pool for color resolution; the classic
                pool is used when omitted (R-14: no hardcoded palette here).
        """
        self.message = message
        self.type = type_
        self.duration = duration
        self.on_dismissed = on_dismissed
        self._variables = variables
        self._dismiss_timer: Optional[float] = None
        self._created_at: float = time.time()

    @property
    def colors(self) -> Dict[str, str]:
        """Resolved {bg, fg, border} for this notification's severity."""
        return notification_colors(self._variables)[self.type]

    @property
    def bg_color(self) -> str:
        """Returns the background color for this notification type."""
        return self.colors["bg"]

    @property
    def fg_color(self) -> str:
        """Returns the foreground (text) color for this notification type."""
        return self.colors["fg"]

    @property
    def elapsed_time(self) -> float:
        """Returns seconds elapsed since creation."""
        return time.time() - self._created_at

    @property
    def is_expired(self) -> bool:
        """Checks if the notification has exceeded its duration."""
        return self.elapsed_time >= self.duration

    def dismiss(self, immediate: bool = False) -> None:
        """
        Dismiss the notification.

        Args:
            immediate: If True, triggers callback immediately. Otherwise,
                      waits for natural expiration or scheduled timer.
        """
        if self.on_dismissed:
            self.on_dismissed()
        # In Tkinter context, this would call widget.destroy() or hide()

    @classmethod
    def show(cls, parent, message: str, notification_type: NotificationType = NotificationType.INFO, duration: int = 3) -> 'ToastNotification':
        """
        Class method to display a toast notification on the given parent widget.

        Args:
            parent: The parent widget/container where the toast should be displayed.
            message: The notification text to display.
            notification_type: Visual style category (default: INFO).
            duration: Auto-dismiss time in seconds (default: 3).

        Returns:
            The created ToastNotification instance.
        """
        from textual.widgets import Static, Label
        from textual.containers import Container
        from textual.css.query import NoMatches
        
        # Create a container overlay for the toast
        toast_container = Container(id="toast-container")
        toast_container.styles.position = "absolute"
        toast_container.styles.inset = (0, 0, 0, 0)
        toast_container.styles.z = 1000
        
        # R-14: colors resolve from the ACTIVE theme (fallback: classic pool),
        # border from the resolved fg — no hardcoded "round cyan".
        app = getattr(parent, "app", None)
        variables = getattr(app, "theme_variables", None) or None
        colors = notification_colors(variables)[notification_type]

        # Create the toast widget
        toast_label = Label(message, id="toast-label")
        toast_label.styles.background = colors["bg"]
        toast_label.styles.color = colors["fg"]
        toast_label.styles.padding = (1, 2)
        toast_label.styles.border = ("round", colors["border"])

        # Add to parent
        parent.mount(toast_container)
        toast_container.mount(toast_label)

        # Create notification instance for tracking
        notification = cls(message, notification_type, duration, variables=variables)
        
        # Schedule auto-dismiss using parent's after method (Textual/Tkinter compatible)
        def dismiss_callback():
            try:
                toast_container.remove(toast_label)
                parent.remove(toast_container)
            except NoMatches:
                pass
            if notification.on_dismissed:
                notification.on_dismissed()
        
        # Use parent's scheduling mechanism (Textual uses .after())
        if hasattr(parent, 'after'):
            parent.after(duration * 1000, dismiss_callback)
        elif hasattr(parent, 'schedule'):
            parent.schedule(duration, dismiss_callback)
        
        return notification

    def schedule_auto_dismiss(self, scheduler: Callable[[float], None]) -> None:
        """
        Schedule automatic dismissal using a provided scheduler.

        Args:
            scheduler: A function that accepts delay (seconds) and schedules
                      a callback. Example: root.after(delay_ms, callback)
        """
        remaining = self.duration - self.elapsed_time
        if remaining > 0:
            # Convert to milliseconds for Tkinter compatibility
            scheduler(remaining * 1000, lambda: self.dismiss())

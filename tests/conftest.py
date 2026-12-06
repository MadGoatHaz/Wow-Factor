"""
Pytest configuration for WowFactor test suite.
Adds project root to sys.path so tests can import from core and ui modules.
Initializes NavigationManager singleton for all tests.

R-00 (work/plans/UI_REVAMP.md §9) adds the shared ``pilot_app()`` harness helper
below. Every behaviour test in the revamp should drive the real UI through it
instead of asserting on ``inspect.getsource`` (plan §8.3/§8.4).
"""
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock
import pytest

# Add the project root directory to Python path
project_root = Path(__file__).parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))


class MockApp:
    """Minimal mock app for NavigationManager initialization."""

    SCREENS: dict = {"loading_overlay": MagicMock}
    screen_stack: list = []
    current_screen = None

    @property
    def screen(self):
        """Return the top screen from the stack (matches Textual App.screen)."""
        return self.screen_stack[-1] if self.screen_stack else self.current_screen

    def push_screen(self, screen):
        self.screen_stack.append(screen)
        self.current_screen = screen


@pytest.fixture(scope="session", autouse=True)
def initialize_navigation_manager():
    """Session-scoped autouse fixture to initialize NavigationManager singleton."""
    from ui.navigation import NavigationManager

    mock_app = MockApp()
    Manager = NavigationManager()
    Manager.initialize(mock_app)

    yield Manager

    # Teardown: reset singleton state
    NavigationManager._instance = None
    NavigationManager._app = None


# ============================================================================
# R-00 — shared pilot harness
# ============================================================================
# Plan §8.4/§8.5: behaviour tests drive the REAL UI through `run_test()` instead of
# asserting on `inspect.getsource`. These helpers are that single entry point.

#: Canonical pilot size used across the revamp (plan §8.5).
TEST_SIZE: tuple[int, int] = (120, 32)


def bare_app():
    """A minimal Textual ``App`` with no CSS and no screens.

    ``CSS_PATH = None`` keeps the pilot off ``ui/styles.tcss`` so screen tests measure
    widget behaviour, not theme resolution. Use :func:`wowfactor_app` when the real
    themed app is under test.
    """
    from textual.app import App

    class _BareApp(App):
        CSS_PATH = None

    return _BareApp()


def wowfactor_app(config=None):
    """The real :class:`ui.app.WowFactorTUI` (themed, with the SCREENS registry).

    Pass an explicit ``config`` to keep a test off the developer's real
    ``~/.config/wowfactor`` store.
    """
    from ui.app import WowFactorTUI

    return WowFactorTUI(config=config) if config is not None else WowFactorTUI()


@asynccontextmanager
async def pilot_app(app=None, screen=None, *, size=TEST_SIZE, **run_test_kwargs):
    """Async context manager yielding a running Textual ``Pilot``.

    Args:
        app: App instance to run. Defaults to :func:`bare_app`.
        screen: A ``Screen`` instance **or class** pushed after boot and awaited once,
            so the caller observes a mounted screen rather than a mid-push stack.
        size: Pilot terminal size. Defaults to :data:`TEST_SIZE`.
        **run_test_kwargs: forwarded to ``App.run_test()`` (e.g. ``headless=True``).

    Usage::

        async with pilot_app(ViewAllScoresScreen()) as pilot:
            assert pilot.app.screen.query_one("#pagination_info")
    """
    if app is None:
        app = bare_app()

    async with app.run_test(size=size, **run_test_kwargs) as pilot:
        if screen is not None:
            instance = screen() if isinstance(screen, type) else screen
            pilot.app.push_screen(instance)
            await pilot.pause()
        yield pilot


@pytest.fixture
def pilot_app_fixture():
    """Expose :func:`pilot_app` to tests that prefer fixture injection."""
    return pilot_app

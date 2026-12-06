"""R-04..R-13 — NavigationManager behaviour tests (plan §3.3, §8.4).

The pre-revamp suite also tested ``reset_to_main()`` and ``notify()``. Both
are DELETED by the consolidation chunk:
  * ``reset_to_main`` was dead (only tests called it — audit C5). The
    mid-run quit path is the ``QUIT_MIDRUN`` ConfirmModal, which exits the
    app; popping back to a menu was never part of any flow;
  * ``notify`` wrapped ``ToastNotification.show`` in ``try/except Exception:
    pass`` and could never dismiss (Textual 8.2.8 has no ``Widget.after()``
    — runtime-verified). Screens call ``app.notify()`` directly now.
The tests below assert that deletion as behaviour, not as hasattr trivia.
"""

from __future__ import annotations

import pytest

from ui.navigation import NavigationManager


class MockApp:
    """Minimal mock app for NavigationManager initialization."""

    KEYS = (
        "main_menu", "run", "scores", "compare", "insights", "profiles",
        "settings", "help", "confirm", "goto",
    )

    def __init__(self):
        # navigate_to() instantiates SCREENS[key](**kwargs) — the registry
        # must hold CLASSES (the old suite held instances and broke on that).
        self.SCREENS = {key: _NamedScreen for key in self.KEYS}
        self.screen_stack: list = []
        self.pushed: list = []
        self.popped: list = []

    @property
    def screen(self):
        return self.screen_stack[-1] if self.screen_stack else None

    def push_screen(self, screen):
        self.pushed.append(screen)
        self.screen_stack.append(screen)

    def pop_screen(self):
        if self.screen_stack:
            self.popped.append(self.screen_stack.pop())


class _NamedScreen:
    """Stand-in screen class recording the kwargs it was built with."""

    def __init__(self, name: str = "screen", **kwargs):
        self.name = name
        self.kwargs = kwargs


@pytest.fixture
def fresh_nav():
    """A clean NavigationManager + MockApp; resets singleton state after."""
    NavigationManager._instance = None
    NavigationManager._app = None
    nav = NavigationManager()
    app = MockApp()
    nav.initialize(app)
    yield nav, app
    NavigationManager._instance = None
    NavigationManager._app = None


class TestSingleton:
    def test_singleton_returns_same_instance(self, fresh_nav):
        nav, _ = fresh_nav
        assert NavigationManager() is nav

    def test_singleton_reset_produces_new_instance(self, fresh_nav):
        NavigationManager._instance = None
        assert NavigationManager() is not fresh_nav[0]

    def test_initialize_sets_app_reference(self, fresh_nav):
        nav, app = fresh_nav
        assert nav._app is app
        assert nav.app is app

    def test_app_property_raises_before_init(self):
        NavigationManager._instance = None
        NavigationManager._app = None
        nav = NavigationManager()
        with pytest.raises(RuntimeError):
            _ = nav.app
        NavigationManager._instance = None


class TestNavigateTo:
    def test_navigate_to_pushes_screen(self, fresh_nav):
        nav, app = fresh_nav
        nav.navigate_to("run")
        assert len(app.pushed) == 1
        assert app.screen_stack[-1] in app.pushed

    def test_navigate_to_passes_kwargs_to_screen(self, fresh_nav):
        nav, app = fresh_nav
        nav.navigate_to("run", extra="value")
        pushed = app.pushed[-1]
        assert pushed.kwargs.get("extra") == "value"

    def test_navigate_to_invalid_screen_raises_value_error(self, fresh_nav):
        nav, app = fresh_nav
        with pytest.raises(ValueError):
            nav.navigate_to("nonexistent_screen")
        assert app.pushed == []

    def test_navigate_to_invalid_screen_error_message_lists_available(self, fresh_nav):
        nav, _ = fresh_nav
        with pytest.raises(ValueError) as exc_info:
            nav.navigate_to("bogus")
        message = str(exc_info.value)
        assert "Unknown screen name" in message
        assert "main_menu" in message  # available screens are listed

    def test_every_registry_key_navigates(self, fresh_nav):
        """The consolidated registry (8 screens + 2 modals) is navigable."""
        nav, app = fresh_nav
        for key in list(app.SCREENS):
            nav.navigate_to(key)
        assert len(app.pushed) == len(app.SCREENS)


class TestGoBack:
    def test_go_back_pops_screen(self, fresh_nav):
        nav, app = fresh_nav
        nav.navigate_to("run")
        nav.navigate_to("scores")
        depth = len(app.screen_stack)
        nav.go_back()
        assert len(app.screen_stack) == depth - 1

    def test_go_back_noop_when_single_screen(self, fresh_nav):
        nav, app = fresh_nav
        # Stack with one entry: go_back must not pop below the root.
        app.screen_stack.append(_NamedScreen("root"))
        nav.go_back()
        assert len(app.screen_stack) == 1

    def test_go_back_noop_when_empty_stack(self, fresh_nav):
        nav, app = fresh_nav
        nav.go_back()  # must not raise
        assert app.screen_stack == []


class TestDeletedServices:
    """The dead/unsafe services are GONE — asserted as behaviour."""

    def test_reset_to_main_is_deleted(self, fresh_nav):
        nav, _ = fresh_nav
        assert not hasattr(nav, "reset_to_main"), (
            "reset_to_main was dead code (audit C5) — it must stay deleted"
        )

    def test_notify_swallow_wrapper_is_deleted(self, fresh_nav):
        nav, _ = fresh_nav
        assert not hasattr(nav, "notify"), (
            "NavigationManager.notify hid every toast failure behind "
            "'except Exception: pass' — screens call app.notify() directly"
        )
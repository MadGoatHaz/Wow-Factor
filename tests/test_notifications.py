"""R-04 — native notification behaviour (plan §4.10/§8.4, audit D4/V5).

The custom ``ToastNotification`` system is DELETED. Runtime-verified facts
(work/scratch/probe_r04_verify.log, probe_notify_verified.log):

* Textual 8.2.8 has NO ``Widget.after()`` / ``Widget.schedule()`` — the old
  ``notifications.py`` guarded its dismiss callback behind
  ``hasattr(parent, 'after')`` (always False), so toasts were NEVER
  auto-dismissed and accumulated forever;
* ``styles.inset`` / ``styles.z`` do not exist (AttributeError), so the old
  "absolute overlay" positioning was a no-op;
* the NATIVE ``App.notify(message, severity=..., timeout=<SECONDS>)`` works:
  every Screen auto-mounts a ``ToastRack`` (``Screen._extend_compose``),
  toasts auto-dismiss after ``timeout`` seconds, rapid bursts do not
  accumulate past their timeout, and toasts never shift layout;
* GOTCHA: ``App.run_test()`` defaults to ``notifications=False`` — pilots
  that assert toasts MUST pass ``notifications=True``.
"""

from __future__ import annotations

import pytest
from textual.screen import Screen
from textual.widgets import Static
from textual.widgets._toast import Toast

from conftest import pause_until, pilot_app


class NotifyHost(Screen):
    """A plain screen to host notifications (ToastRack is auto-mounted)."""

    def compose(self):
        yield Static("host content", id="host")


def _toasts(app):
    return app.screen.query(Toast)


class TestCustomToastIsGone:
    """The deleted system must stay deleted (C5)."""

    def test_ui_notifications_module_is_deleted(self):
        with pytest.raises(ModuleNotFoundError):
            import ui.notifications  # noqa: F401

    def test_navigation_manager_has_no_notify_wrapper(self):
        from ui.navigation import NavigationManager

        assert not hasattr(NavigationManager, "notify")
        assert not hasattr(NavigationManager, "reset_to_main")

    def test_widget_after_does_not_exist_in_textual_828(self):
        """Root cause documentation: the old dismiss hook was never callable."""
        from textual.widgets import Button, Label

        for cls in (Static, Label, Button, NotifyHost):
            assert not hasattr(cls, "after"), (
                f"{cls.__name__}.after exists — re-verify the R-04 probe"
            )


class TestNativeNotifyPilots:
    """Behaviour pilots — run_test(notifications=True) is mandatory."""

    async def test_toast_appears_then_auto_dismisses(self):
        async with pilot_app(
            app=None, screen=NotifyHost(), notifications=True
        ) as pilot:
            pilot.app.notify("short-lived", timeout=0.3)
            await pilot.pause(0.05)
            assert len(_toasts(pilot.app)) == 1, "toast never appeared"
            await pilot.pause(0.6)
            assert len(_toasts(pilot.app)) == 0, (
                "toast did not auto-dismiss (timeout is in SECONDS)"
            )

    async def test_rapid_bursts_do_not_accumulate(self):
        async with pilot_app(
            app=None, screen=NotifyHost(), notifications=True
        ) as pilot:
            for i in range(5):
                pilot.app.notify(f"burst-{i}", timeout=0.3)
            await pilot.pause(0.05)
            stacked = len(_toasts(pilot.app))
            assert stacked >= 1
            await pilot.pause(0.7)
            assert len(_toasts(pilot.app)) == 0, (
                "toasts accumulated — the old ToastNotification failure mode"
            )

    @pytest.mark.parametrize(
        "severity", ["information", "success", "warning", "error"]
    )
    async def test_severities_are_accepted(self, severity):
        async with pilot_app(
            app=None, screen=NotifyHost(), notifications=True
        ) as pilot:
            pilot.app.notify(f"sev-{severity}", severity=severity, timeout=0.2)
            await pilot.pause(0.05)
            assert len(_toasts(pilot.app)) == 1

    async def test_toast_does_not_shift_layout(self):
        async with pilot_app(
            app=None, screen=NotifyHost(), notifications=True
        ) as pilot:
            host = pilot.app.screen.query_one("#host", Static)
            height_before = host.region.height
            pilot.app.notify("overlay check", timeout=1.0)
            await pilot.pause(0.1)
            assert host.region.height == height_before, (
                "notify disturbed layout — it must be an overlay, not content"
            )

    async def test_run_test_disables_notifications_by_default(self):
        """The harness gotcha, asserted: default pilots see ZERO toasts."""
        async with pilot_app(app=None, screen=NotifyHost()) as pilot:
            pilot.app.notify("invisible", timeout=5)
            await pilot.pause(0.05)
            assert len(_toasts(pilot.app)) == 0, (
                "run_test must default to notifications=False — pilots that "
                "assert toasts need notifications=True"
            )

    async def test_screens_notify_through_the_app_not_a_service(self):
        """The consolidated screens call app.notify directly (no wrapper)."""
        from ui.screens.scores import ScoresScreen

        screen = ScoresScreen()
        # No navigation.notify indirection exists anywhere in the UI package.
        import pathlib
        import re

        ui_root = pathlib.Path(__file__).resolve().parents[1] / "ui"
        offenders = []
        for path in ui_root.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            if re.search(r"navigation\.notify|NavigationManager\.notify", source):
                offenders.append(path.name)
        assert offenders == [], f"navigation.notify survives in {offenders}"
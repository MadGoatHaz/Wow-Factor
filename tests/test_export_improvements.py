"""R-07/R-08 — export error surfacing + dead export code deletion (plan §6.2).

The pre-revamp ``ExportMenuScreen`` wrapped every export in
``try/except Exception: pass`` and wrote fixed-name files into the CWD
(audit D2/D23). Both are deleted. These tests prove the replacements:
  * a failing export surfaces the REAL error text through ``app.notify``
    (severity error) and restores the button;
  * the dead export surfaces stay deleted (no ``export_to_csv`` anywhere,
    no ``ExportMenuScreen``, no ``DataExportMixin``);
  * the Insights report export goes through ``AnalyticsExporter`` into
    ``data/exports/`` — the hand-rolled ``json.dump``-to-CWD is gone.
"""

from __future__ import annotations

import importlib

import pytest

import core.exporters as exporters
from conftest import pause_until, pilot_app, wowfactor_app
from ui.screens.scores import ScoresScreen
from textual.widgets import Button


class TestDeadExportCodeStaysDead:
    """C5: the dead export surfaces must not come back for test-green."""

    def test_export_menu_screen_module_is_deleted(self):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("ui.screens.views.rendering")

    def test_no_export_to_csv_anywhere_in_ui(self):
        import pathlib

        ui_root = pathlib.Path(__file__).resolve().parents[1] / "ui"
        offenders = [
            p.name
            for p in ui_root.rglob("*.py")
            if "def export_to_csv" in p.read_text(encoding="utf-8")
        ]
        assert offenders == [], f"export_to_csv method survives in {offenders}"

    def test_app_has_no_data_export_mixin(self):
        from ui.app import WowFactorTUI

        assert not hasattr(WowFactorTUI, "export_data")
        assert not hasattr(WowFactorTUI, "_write_json")
        assert "DataExportMixin" not in dir(importlib.import_module("ui.app"))

    def test_no_json_import_in_ui_except_allowlisted_plumbing(self):
        """The result-contract lint owns this rule; double-check the modules
        that used to hand-roll exports are clean."""
        import pathlib

        ui_root = pathlib.Path(__file__).resolve().parents[1] / "ui"
        for rel in ("app.py", "screens/analytics.py"):
            source = (ui_root / rel).read_text(encoding="utf-8")
            assert "import json" not in source, (
                f"{rel} hand-rolls JSON again — the R-07/R-08 rewiring regressed"
            )


class TestExportFailureSurfaces:
    async def test_failing_export_notifies_real_error_and_restores_button(
        self, nested_results_corpus, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(exporters, "EXPORT_DIR", str(tmp_path / "exports"))

        def boom(*args, **kwargs):
            raise OSError("disk on fire (simulated)")

        monkeypatch.setattr(exporters, "export_results", boom)
        # The screen imported export_results by name — patch ITS binding too.
        import ui.screens.scores as scores_module

        monkeypatch.setattr(scores_module, "export_results", boom)

        async with pilot_app(
            app=wowfactor_app(), screen=ScoresScreen(), notifications=True
        ) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            button = screen.query_one("#export_button", Button)
            screen.action_export()
            await pause_until(pilot, lambda: not button.disabled)
            assert button.disabled is False
            assert button.label == "Export"
            from textual.widgets._toast import Toast

            toasts = list(screen.app.screen.query(Toast))
            assert toasts, "failed export produced no notification"
            # Toast.render() pulls from the Notification (content/_renderable
            # stay empty — runtime-verified in _toast.py).
            rendered = " ".join(
                str(t._notification.message) for t in toasts
            )
            assert "Export failed" in rendered and "disk on fire" in rendered, (
                "the real error text must surface — not 'except: pass'"
            )

    async def test_insights_report_export_uses_analytics_exporter(
        self, nested_results_corpus, tmp_path, monkeypatch
    ):
        """R-08: the hand-rolled json.dump-to-CWD is gone; reports land in
        the export directory through AnalyticsExporter."""
        import ui.screens.analytics as analytics_module

        # The worker reads core.exporters.EXPORT_DIR at CALL time (function-
        # level import) — patch the source module, not the screen module.
        export_dir = tmp_path / "exports"
        monkeypatch.setattr(exporters, "EXPORT_DIR", str(export_dir))

        async with pilot_app(app=wowfactor_app(), screen=analytics_module.InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            button = screen.query_one("#export_report_btn", Button)
            screen._handle_export_report(
                type("Ev", (), {"stop": lambda self: None, "button": button})()
            )
            await pause_until(pilot, lambda: not button.disabled)
            written = list(export_dir.glob("insights_report_*.json"))
            assert len(written) == 1
            import json as jsonlib

            report = jsonlib.loads(written[0].read_text(encoding="utf-8"))
            assert isinstance(report, dict) and report, "empty report written"
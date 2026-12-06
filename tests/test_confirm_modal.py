"""R-06 — the generic ConfirmModal (plan §4.9, audit D1/C6).

Replaces the bespoke ``ClearInvalidScoresConfirmationScreen`` AND kills the
unreachable ``ClearInvalidScoresResultScreen`` (C6 pile emptied): the modal
runs the REAL core operation on confirm and reports the real count through
``app.notify`` — there is no separate result screen anymore.

Runtime-verified contract (work/scratch/probe_r04_verify.log):
  * ``ModalScreen`` lives in ``textual.screen`` (NOT ``textual.containers``);
  * a BARE modal does NOT escape-dismiss in Textual 8.2.8 — this modal binds
    escape/``n`` explicitly;
  * ``dismiss(result)`` delivers the result to the ``push_screen`` callback.

D1 regression guard: the OLD "Clear Invalid Scores" button deleted NOTHING
(stub notify). Confirming here really deletes the files.
"""

from __future__ import annotations

import json

import pytest
from textual.screen import ModalScreen
from textual.widgets import Button, Static
from textual.widgets._toast import Toast

from conftest import pause_until, pilot_app, wowfactor_app
from ui.screens.confirmation import ConfirmModal


def _write_benchmark_file(directory, name: str, payload: dict | str) -> None:
    path = directory / name
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")


def _toasts(pilot) -> list:
    """Toast widgets currently on screen (empty until a notify lands)."""
    return list(pilot.app.screen.query(Toast))


def _valid_result(cpu: str = "AMD Ryzen 9") -> dict:
    return {
        "timestamp": "2026-01-01 10:00:00",
        "duration_seconds": 1.0,
        "total_operations": 100,
        "ops_per_second": 100.0,
        "num_threads": 1,
        "system": {"processor_model": cpu, "platform": "linux"},
    }


@pytest.fixture
def corpus_with_junk(tmp_path, monkeypatch):
    """One valid result + one corrupt file + one schema-invalid file.

    FIX-D24(a): every file here carries the ``results_`` prefix, because
    cleanup now deletes ONLY ``results_*.json``. The pre-fix cleanup deleted
    every ``*.json``, so these fixtures used to be able to use bare names —
    and that is exactly the over-deletion the fix removes.
    """
    import core.benchmark as benchmark
    import core.results as results

    target = tmp_path / "benchmark_results"
    target.mkdir()
    _write_benchmark_file(target, "results_valid.json", _valid_result())
    _write_benchmark_file(target, "results_corrupt.json", "{not json")
    _write_benchmark_file(
        target, "results_schema_invalid.json", {"ops_per_second": 5.0}
    )

    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    return target


class TestModalContract:
    async def test_is_a_modal_screen_from_textual_screen(self):
        assert issubclass(ConfirmModal, ModalScreen)

    async def test_binds_enter_escape_and_n(self):
        keys = {
            b[0] if isinstance(b, tuple) else b.key
            for b in ConfirmModal.BINDINGS
        }
        # 8.2.8 bare modals do NOT escape-dismiss — explicit bindings are the
        # whole point (runtime-verified).
        assert {"enter", "escape", "n"} <= keys

    async def test_mounts_with_title_body_and_buttons(self):
        async with pilot_app(
            app=wowfactor_app(),
            screen=ConfirmModal(title="TITLE-X", body="BODY-X", action="QUIT"),
        ) as pilot:
            modal = pilot.app.screen
            assert "TITLE-X" in str(modal.query_one("#confirm-title", Static).content)
            assert "BODY-X" in str(modal.query_one("#confirm-body", Static).content)
            assert modal.query_one("#confirm_yes", Button) is not None
            assert modal.query_one("#confirm_no", Button) is not None


class TestCancelPaths:
    @pytest.mark.parametrize("key", ["escape", "n"])
    async def test_cancel_key_dismisses_without_action(self, key, tmp_path, monkeypatch):
        import core.benchmark as benchmark

        target = tmp_path / "benchmark_results"
        target.mkdir()
        _write_benchmark_file(target, "results_corrupt.json", "{not json")
        monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
        monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())

        async with pilot_app(
            app=wowfactor_app(),
            screen=ConfirmModal(
                title="T", body="B", action="CLEAR_INVALID", count=1
            ),
        ) as pilot:
            await pilot.press(key)
            await pilot.pause()
            # The modal is gone and NOTHING was deleted.
            assert not isinstance(pilot.app.screen, ConfirmModal)
            assert (target / "results_corrupt.json").exists(), (
                "cancel must not run the destructive action"
            )

    async def test_cancel_button_dismisses_false(self):
        async with pilot_app(
            app=wowfactor_app(),
            screen=ConfirmModal(title="T", body="B", action="QUIT"),
        ) as pilot:
            modal = pilot.app.screen
            modal.query_one("#confirm_no", Button).post_message(
                Button.Pressed(modal.query_one("#confirm_no", Button))
            )
            await pilot.pause()
            assert not isinstance(pilot.app.screen, ConfirmModal)


class TestClearInvalidAction:
    """D1 regression: confirming REALLY deletes the invalid files."""

    async def test_confirm_deletes_invalid_files_and_reports_real_count(
        self, corpus_with_junk
    ):
        seen_results: list = []
        async with pilot_app(
            app=wowfactor_app(), notifications=True
        ) as pilot:
            pilot.app.push_screen(
                ConfirmModal(
                    title="CLEAR INVALID SCORES",
                    body="Found 2 invalid/corrupt result file(s). "
                         "Delete them permanently?",
                    confirm_label="Clear All",
                    action="CLEAR_INVALID",
                    count=2,
                ),
                callback=lambda ok: seen_results.append(ok),
            )
            modal = pilot.app.screen
            await pilot.pause()  # let the dialog mount before driving it
            modal.action_confirm()
            # FIX-D24(c): the destructive scan+delete now runs on a WORKER, so
            # the modal dismisses immediately and the outcome lands a few loop
            # turns later. Wait for the file to actually disappear instead of
            # counting pauses.
            await pause_until(
                pilot,
                lambda: not (corpus_with_junk / "results_corrupt.json").exists(),
            )
            await pilot.pause()

            # 1. The real files are gone; the valid one survives.
            assert not (corpus_with_junk / "results_corrupt.json").exists()
            assert not (corpus_with_junk / "results_schema_invalid.json").exists()
            assert (corpus_with_junk / "results_valid.json").exists()
            # 2. The callback got True.
            assert seen_results == [True]
            # 3. The real count was reported through notify (D1: not a stub).
            toasts = list(pilot.app.screen.query(Toast))
            messages = " ".join(
                str(t._notification.message) for t in toasts
            )
            assert "Deleted 2 invalid file(s)" in messages

    async def test_confirm_with_nothing_to_delete_warns(self, tmp_path, monkeypatch):
        import core.benchmark as benchmark
        import core.results as results

        clean = tmp_path / "clean_results"
        clean.mkdir()
        _write_benchmark_file(clean, "results_valid.json", _valid_result())
        monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(clean))
        monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
        monkeypatch.setattr(results, "BENCHMARK_DIR", str(clean))

        async with pilot_app(
            app=wowfactor_app(), notifications=True
        ) as pilot:
            pilot.app.push_screen(
                ConfirmModal(
                    title="T", body="B", action="CLEAR_INVALID", count=0
                )
            )
            modal = pilot.app.screen
            await pilot.pause()  # let the dialog mount before driving it
            modal.action_confirm()
            await pause_until(pilot, lambda: _toasts(pilot))
            await pilot.pause()
            toasts = list(pilot.app.screen.query(Toast))
            messages = " ".join(
                str(t._notification.message) for t in toasts
            )
            assert "No invalid score files found" in messages
            assert (clean / "results_valid.json").exists()


class TestDeleteProfileAction:
    async def test_confirm_deletes_the_target_profile(self, tmp_path):
        from core.config import ConfigManager

        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        config.create_profile(name="Doomed", duration=15)
        app = wowfactor_app(config=config)

        async with pilot_app(app=app, notifications=True) as pilot:
            pilot.app.push_screen(
                ConfirmModal(
                    title="DELETE PROFILE",
                    body="Permanently delete profile 'Doomed'?",
                    confirm_label="Delete",
                    action="DELETE_PROFILE",
                    target="Doomed",
                )
            )
            modal = pilot.app.screen
            await pilot.pause()  # let the dialog mount before driving it
            modal.action_confirm()
            await pilot.pause()
            await pilot.pause()

            assert config.get_profile("Doomed") is None
            toasts = list(pilot.app.screen.query(Toast))
            messages = " ".join(
                str(t._notification.message) for t in toasts
            )
            assert "Deleted profile 'Doomed'" in messages

    async def test_missing_profile_reports_failure(self, tmp_path):
        from core.config import ConfigManager

        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        app = wowfactor_app(config=config)

        async with pilot_app(app=app, notifications=True) as pilot:
            pilot.app.push_screen(
                ConfirmModal(
                    title="T", body="B", action="DELETE_PROFILE",
                    target="Ghost",
                )
            )
            modal = pilot.app.screen
            await pilot.pause()  # let the dialog mount before driving it
            modal.action_confirm()
            await pilot.pause()
            await pilot.pause()
            toasts = list(pilot.app.screen.query(Toast))
            messages = " ".join(
                str(t._notification.message) for t in toasts
            )
            assert "Could not delete profile 'Ghost'" in messages


class TestQuitActions:
    async def test_quit_action_exits_the_app(self):
        """QUIT routes to app.exit — spied at the lifecycle boundary so the
        pilot context stays clean (a real exit would tear down run_test)."""
        exited: list = []
        app = wowfactor_app()
        original_exit = app.exit
        app.exit = lambda *args, **kwargs: exited.append(args)  # type: ignore[method-assign]
        async with pilot_app(app=app, screen=ConfirmModal(title="T", body="B", action="QUIT")) as pilot:
            modal = pilot.app.screen
            await pilot.pause()  # let the dialog mount before driving it
            modal.action_confirm()
            await pilot.pause()
            assert exited, "QUIT action did not call app.exit()"
        app.exit = original_exit  # type: ignore[method-assign]

    async def test_quit_midrun_wording_is_honest(self):
        """Plan §3.3: the mid-run modal must not promise a clean stop it
        cannot deliver — R-10 landed the stop event, so the wording may say
        the run is terminated, but partial results are never saved."""
        async with pilot_app(
            app=wowfactor_app(),
            screen=ConfirmModal(
                title="BENCHMARK RUNNING",
                body="A benchmark is running. Confirming exits the app now — "
                     "the run will be terminated and partial results will "
                     "NOT be saved.",
                confirm_label="Exit Now",
                action="QUIT_MIDRUN",
            ),
        ) as pilot:
            body = str(pilot.app.screen.query_one("#confirm-body", Static).content)
            assert "NOT be saved" in body

    async def test_unknown_action_raises(self):
        async with pilot_app(
            app=wowfactor_app(),
            screen=ConfirmModal(title="T", body="B", action="TELEPORT"),
        ) as pilot:
            modal = pilot.app.screen
            await pilot.pause()  # let the dialog mount before driving it
            with pytest.raises(ValueError):
                modal.action_confirm()


class TestResultScreenIsGone:
    """C6: the unreachable result screen must not come back."""

    def test_cleanup_module_deleted(self):
        import importlib

        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("ui.screens.cleanup")

    def test_confirmation_module_exposes_only_the_modal(self):
        import ui.screens.confirmation as confirmation

        assert hasattr(confirmation, "ConfirmModal")
        for gone in (
            "ClearInvalidScoresConfirmationScreen",
            "ClearInvalidScoresConfirmed",
        ):
            assert not hasattr(confirmation, gone), gone
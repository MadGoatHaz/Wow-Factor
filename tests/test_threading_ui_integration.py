"""R-10 — BenchmarkScreen threading / stop / guard behaviour (plan §4.2/§8.4).

Replaces the mock-riddled ``RunSingleBenchmarkScreen`` unit tests: the old
suite mocked ``query_one``/``post_message``/``run_worker`` wholesale and
asserted against ``navigation.notify`` (deleted in R-04). These pilots drive
the REAL consolidated BenchmarkScreen. The CPU workload itself is stubbed
with a canned result (the core math is covered by the core tests), so the
pilots exercise the screen's wiring:

* validation → inline errors, no worker;
* completion → ONE headline Static + ONE ``app.notify`` (the old handler
  fired two toasts — benchmark.py:227-236 and 497-505 pre-revamp);
* the COOPERATIVE stop event (V13: ``exclusive=True`` cancellation cannot
  kill a running Python thread — runtime-verified);
* the mid-run ``QUIT_MIDRUN`` guard (plan §3.3);
* batch mode → per-run DataTable with an AVERAGE row (the single screen's
  duplicate Static+DataTable result display is gone — D8/D9).
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from conftest import pause_until, pilot_app, wowfactor_app
from factories import make_result_dict
from ui.screens.benchmark import BenchmarkScreen
from ui.screens.confirmation import ConfirmModal
from textual.widgets import Button, DataTable, RadioButton, Static


def _canned_result(ops: float = 1234.5) -> dict:
    return make_result_dict(
        processor_model="Test CPU",
        platform="linux",
        ops_per_second=ops,
        total_operations=int(ops * 10),
        num_threads=2,
        timestamp="2026-01-01 12:00:00",
        file_path="benchmark_results/canned.json",
    )


def _stub_execute(monkeypatch, behaviour):
    """Replace the screen module's execute binding with a test stub."""
    import ui.screens.benchmark as benchmark_module

    def fake_run(duration=15.0, is_infinite=False, num_threads=1,
                 progress_callback=None, stop_event=None):
        return behaviour(duration, num_threads, progress_callback, stop_event)

    monkeypatch.setattr(benchmark_module, "execute_single_benchmark_run", fake_run)
    return fake_run


class TestValidation:
    async def test_invalid_threads_shows_inline_error_and_starts_no_worker(self):
        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.query_one("#threads_input").value = "0"
            screen.action_start_benchmark()
            await pilot.pause()
            err = screen.query_one("#threads_error", Static)
            assert "visible" in err.classes
            assert err.styles.display == "block"
            # No run started: the Stop button stays hidden.
            assert screen.query_one("#stop_benchmark", Button).display is False
            assert screen._run_active is False

    async def test_invalid_duration_shows_inline_error(self):
        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.query_one("#duration_input").value = "0"
            screen.action_start_benchmark()
            await pilot.pause()
            err = screen.query_one("#duration_error", Static)
            assert "visible" in err.classes
            assert screen._run_active is False


class TestSingleRunCompletion:
    async def test_success_renders_headline_and_exactly_one_notify(
        self, monkeypatch
    ):
        def behaviour(duration, threads, cb, stop_event):
            if cb:
                cb(5000, 1.0, 0.0)  # one progress tick
            return _canned_result(1234.5)

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            notify = MagicMock()
            pilot.app.notify = notify  # count notifies exactly

            screen.action_start_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)

            # ONE result display: the headline Static (no duplicate table).
            summary = screen.query_one("#result_summary_display", Static)
            assert summary.display is True
            text = str(summary.content)
            assert "1.23K" in text  # format_large_number(1234.5)
            assert "Test CPU" in text
            # The batch table stays hidden in SINGLE mode (D8/D9).
            assert screen.query_one("#batch_result_table", DataTable).display is False
            # ONE notify — not two.
            assert notify.call_count == 1
            assert "Benchmark complete" in str(notify.call_args[0][0])
            assert notify.call_args[1].get("severity") == "success"

    async def test_failure_renders_inline_panel_and_run_again(self, monkeypatch):
        def behaviour(duration, threads, cb, stop_event):
            raise RuntimeError("workload exploded")

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)

            panel = screen.query_one("#error_panel", Static)
            assert "visible" in panel.classes
            assert "RUN FAILED" in str(panel.content)
            assert screen.query_one("#run_again_btn", Button).display is True
            # Never a bare toast: the failure is on-screen.
            assert screen.query_one("#result_summary_display", Static).display is False


class TestCooperativeStop:
    """V13/B-05: worker.cancel() cannot stop a thread — the stop EVENT can."""

    async def test_stop_event_ends_run_without_saving(self, monkeypatch):
        def behaviour(duration, threads, cb, stop_event):
            # Block until the cooperative stop lands (like a real workload).
            if stop_event is not None:
                stop_event.wait(5.0)
            if stop_event is not None and stop_event.is_set():
                # Mirrors core: a stopped run saves nothing.
                return {"interrupted": True, "message": "stopped",
                        "total_operations": 0, "ops_per_second": 0.0}
            return _canned_result()

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            notify = MagicMock()
            pilot.app.notify = notify

            screen.action_start_benchmark()
            await pilot.pause(0.2)
            assert screen._run_active is True

            screen.action_stop_benchmark()
            assert screen._stop_event is not None and screen._stop_event.is_set()

            await pause_until(pilot, lambda: not screen._run_active)
            status = str(screen.query_one("#run_status", Static).content)
            assert "Stopped" in status
            assert "no results saved" in status.lower()
            assert notify.call_count == 1
            assert notify.call_args[1].get("severity") == "warning"
            # No headline rendered for a stopped run.
            assert screen.query_one("#result_summary_display", Static).display is False


class TestMidRunGuard:
    """Plan §3.3: back/quit mid-run opens the QUIT_MIDRUN ConfirmModal."""

    async def test_go_back_mid_run_opens_confirm_modal(self, monkeypatch):
        def behaviour(duration, threads, cb, stop_event):
            if stop_event is not None:
                stop_event.wait(5.0)
            return _canned_result()

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            assert screen._run_active is True

            depth = len(pilot.app.screen_stack)
            screen.action_go_back()
            await pilot.pause()
            assert isinstance(pilot.app.screen, ConfirmModal)
            assert len(pilot.app.screen_stack) == depth + 1
            body = str(pilot.app.screen.query_one("#confirm-body", Static).content)
            assert "NOT be saved" in body  # honest wording

            # Cancel the modal, then stop the run so the worker unblocks.
            pilot.app.screen.action_cancel()
            await pilot.pause()
            assert pilot.app.screen is screen
            screen.action_stop_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)

    async def test_quit_app_mid_run_is_guarded_too(self, monkeypatch):
        def behaviour(duration, threads, cb, stop_event):
            if stop_event is not None:
                stop_event.wait(5.0)
            return _canned_result()

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            screen.action_quit_app()
            await pilot.pause()
            assert isinstance(pilot.app.screen, ConfirmModal)
            screen.action_stop_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)


class TestBatchMode:
    async def test_batch_renders_per_run_table_with_average_row(self, monkeypatch):
        calls = {"n": 0}

        def behaviour(duration, threads, cb, stop_event):
            calls["n"] += 1
            if cb:
                cb(1000 * calls["n"], 1.0, 0.0)
            return _canned_result(1000.0 * calls["n"])

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            notify = MagicMock()
            pilot.app.notify = notify

            # Switch to BATCH: the extra inputs + table become visible.
            screen.query_one("#mode_batch", RadioButton).value = True
            await pilot.pause()
            assert screen._mode == "batch"
            assert screen.query_one("#batch_runs_input").display is True
            screen.query_one("#batch_runs_input").value = "2"
            screen.query_one("#cooldown_input").value = "0"

            screen.action_start_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)

            assert calls["n"] == 2
            table = screen.query_one("#batch_result_table", DataTable)
            assert table.display is True
            assert table.row_count == 3  # two runs + AVERAGE
            avg_row_key = list(table.rows)[-1]
            assert str(table.get_cell(avg_row_key, "run")) == "AVG"
            # ONE notify for the whole batch (the duplicate toasts are gone).
            assert notify.call_count == 1
            assert "Batch complete" in str(notify.call_args[0][0])
            # The SINGLE headline stays hidden in batch mode.
            assert screen.query_one("#result_summary_display", Static).display is False

    async def test_batch_stop_between_runs_saves_completed_runs_only(
        self, monkeypatch
    ):
        def behaviour(duration, threads, cb, stop_event):
            # Simulate a workload tick per run: wait on the stop event with a
            # short timeout so a mid-batch stop deterministically lands
            # BETWEEN runs (the loop checks the event each iteration).
            if stop_event is not None:
                stop_event.wait(0.15)
            if stop_event is not None and stop_event.is_set():
                return {"interrupted": True, "message": "stopped"}
            return _canned_result(500.0)

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.query_one("#mode_batch", RadioButton).value = True
            await pilot.pause()
            screen.query_one("#batch_runs_input").value = "5"
            screen.query_one("#cooldown_input").value = "0"
            screen.action_start_benchmark()
            await pilot.pause(0.3)
            # Stop mid-batch: the loop checks the event between runs.
            screen.action_stop_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)
            status = str(screen.query_one("#run_status", Static).content)
            assert "Stopped after" in status
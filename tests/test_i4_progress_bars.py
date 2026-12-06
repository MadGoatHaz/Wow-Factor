"""R-10 — benchmark progress behaviour (chunk I4 intent, plan §4.2/§8.3).

The pre-revamp file source-grepped ``RunSingleBenchmarkScreen`` /
``RunBatchBenchmarkScreen``. Plan §8.3 prefers behaviour over inspection, so
these pilots observe the REAL progress plumbing of the consolidated
``BenchmarkScreen``:

* the ProgressBar total is the REAL duration (no fake ``total=999999999``);
* progress advances with elapsed time and the percentage is correct;
* the ETA sub-widget toggles with ``_set_progress_eta_visibility`` (the R-14
  fix: ``show_eta`` is consumed at compose time, so ``#eta`` is toggled);
* batch mode shows a RUN n/N counter and totals over the run count;
* the cooldown wait is INTERRUPTIBLE by the cooperative stop event (R-10:
  ``threading.Event.wait`` replaces the old ``asyncio.sleep`` loop — an
  uninterruptible wait would make the stop test time out);
* ``ProgressBar.update()`` rejects ``completed=`` (installed-API fact);
* D16: the indeterminate/infinite branch is deleted — the workload is
  always launched with ``is_infinite=False``;
* the dead patterns stay dead (no Markdown, no json.dumps, no overlay,
  no fake totals, no ``time.sleep`` in the run screen).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from textual.app import App
from textual.widgets import ProgressBar

from conftest import pause_until, pilot_app
from factories import make_result_dict
from ui.screens.benchmark import BenchmarkScreen, _set_progress_eta_visibility

BENCHMARK_SOURCE = (
    Path(__file__).resolve().parents[1] / "ui" / "screens" / "benchmark.py"
).read_text(encoding="utf-8")


def _canned_result(ops: float = 1234.5) -> dict:
    return make_result_dict(
        processor_model="Test CPU", platform="linux",
        ops_per_second=ops, total_operations=int(ops * 10), num_threads=2,
        timestamp="2026-01-01 12:00:00",
        file_path="benchmark_results/canned.json",
    )


def _stubbing_execute(monkeypatch, *, ticks=(), delay_per_tick=0.0):
    """Stub the screen module's execute; record launch args + tick progress."""
    import ui.screens.benchmark as benchmark_module

    captured: list[dict] = []

    def fake_run(*args, **kwargs):
        captured.append({"args": args, "kwargs": kwargs})
        cb = kwargs.get("progress_callback") or (
            args[3] if len(args) > 3 else None
        )
        if cb:
            for total_ops, current, start in ticks:
                cb(total_ops, current, start)
        return _canned_result()

    monkeypatch.setattr(benchmark_module, "execute_single_benchmark_run", fake_run)
    return captured


class TestSingleRunProgress:
    async def test_progress_total_is_the_real_duration(self, monkeypatch):
        captured = _stubbing_execute(
            monkeypatch, ticks=[(500, 5.0, 0.0), (1000, 10.0, 0.0)]
        )

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.query_one("#duration_input").value = "15"
            screen.action_start_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)

            pb = screen.query_one("#benchmark_progress", ProgressBar)
            # D16 + I4: determinate over the REAL duration, launched with
            # is_infinite=False (the infinite branch is deleted).
            assert captured[0]["args"][1] is False
            assert pb.total == 15
            assert pb.progress == 10
            assert pb.percentage == pytest.approx(10 / 15)

    async def test_eta_subwidget_toggles_with_run_state(self, monkeypatch):
        _stubbing_execute(monkeypatch, ticks=[(100, 1.0, 0.0)])

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            pb = screen.query_one("#benchmark_progress", ProgressBar)
            # Hidden before a run.
            assert pb.display is False

            screen.action_start_benchmark()
            await pilot.pause(0.1)
            # R-14: show_eta is consumed at compose time; the #eta SUB-WIDGET
            # carries the visibility.
            eta = pb.query_one("#eta")
            assert eta.display is True

            await pause_until(pilot, lambda: not screen._run_active)
            await pilot.pause()
            # Completion hides the bar entirely.
            assert pb.display is False


class TestBatchProgress:
    async def test_batch_counter_and_total_use_run_count(self, monkeypatch):
        import ui.screens.benchmark as benchmark_module

        def fake_run(*args, **kwargs):
            # A tick of work per run so the counter is observable mid-run
            # (completion CLEARS the counter — asserting after it would be
            # asserting the reset, not the progress).
            time.sleep(0.15)
            return _canned_result(500.0)

        monkeypatch.setattr(
            benchmark_module, "execute_single_benchmark_run", fake_run
        )

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            from textual.widgets import RadioButton

            screen.query_one("#mode_batch", RadioButton).value = True
            await pilot.pause()
            screen.query_one("#batch_runs_input").value = "2"
            screen.query_one("#cooldown_input").value = "0"
            screen.action_start_benchmark()

            counter = screen.query_one("#run_counter_display")
            pb = screen.query_one("#benchmark_progress", ProgressBar)
            # Mid-run: the counter shows RUN n/N (start sets "RUN 0/N", the
            # first progress message moves it) and the bar totals RUNS.
            await pause_until(
                pilot, lambda: str(counter.content) not in ("", "RUN 0/2")
            )
            assert str(counter.content) in ("RUN 1/2", "RUN 2/2")
            assert pb.total == 2  # over RUNS, not a fake constant

            await pause_until(pilot, lambda: not screen._run_active)
            await pilot.pause()
            # Completion clears the counter and shows the per-run table.
            assert str(counter.content) == ""
            from textual.widgets import DataTable

            table = screen.query_one("#batch_result_table", DataTable)
            assert table.display is True
            assert table.row_count == 3  # 2 runs + AVERAGE row


class TestCooldownInterruptibility:
    """R-10/B-05: the cooldown must yield to the cooperative stop event."""

    async def test_stop_during_cooldown_returns_promptly(self, monkeypatch):
        import ui.screens.benchmark as benchmark_module

        def fake_run(*args, **kwargs):
            stop_event = kwargs.get("stop_event") or (
                args[4] if len(args) > 4 else None
            )
            if stop_event is not None:
                # First run: simulate a tick of work, then the cooldown wait
                # below blocks on the event — the stop must cut it short.
                if stop_event.wait(0.05):
                    return {"interrupted": True, "message": "stopped"}
            return _canned_result(500.0)

        monkeypatch.setattr(
            benchmark_module, "execute_single_benchmark_run", fake_run
        )

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            from textual.widgets import RadioButton

            screen.query_one("#mode_batch", RadioButton).value = True
            await pilot.pause()
            screen.query_one("#batch_runs_input").value = "2"
            screen.query_one("#cooldown_input").value = "2"  # 2s cooldown
            screen.action_start_benchmark()
            await pilot.pause(0.3)  # run 1 done, now in the 2s cooldown

            started = time.monotonic()
            screen.action_stop_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)
            elapsed = time.monotonic() - started
            # An uninterruptible sleep would take ~2s; Event.wait cuts it.
            assert elapsed < 1.5, (
                f"stop during cooldown took {elapsed:.2f}s — the wait is not "
                "interruptible by the cooperative stop event"
            )


class TestProgressBarApiFacts:
    """Installed-API regressions (Textual 8.x: update() rejects completed=)."""

    async def test_update_rejects_completed_kwarg(self):
        pb = ProgressBar()
        try:
            pb.update(total=10, completed=0)
        except TypeError:
            pass
        else:
            pytest.fail("ProgressBar.update() unexpectedly accepted 'completed'")
        pb.update(total=10, progress=4)
        assert pb.percentage == 0.4

    async def test_progress_paths_do_not_raise(self):
        """Determinate path on the consolidated screen must not raise."""
        from conftest import wowfactor_app

        class TestApp(App):
            CSS_PATH = None

        async with TestApp().run_test() as pilot:
            pilot.app.push_screen(BenchmarkScreen())
            await pilot.pause()
            pb = pilot.app.screen.query_one("#benchmark_progress", ProgressBar)
            pb.update(total=15, progress=0)
            _set_progress_eta_visibility(pb, visible=True)
            pb.update(total=15, progress=7.5)
            assert pb.percentage == 0.5
            pb.update(total=None)
            _set_progress_eta_visibility(pb, visible=False)
            assert pb.percentage is None


class TestDeadPatternsStayDead:
    """C5/D16 guards on the consolidated run screen source."""

    def test_no_fake_progress_totals(self):
        assert "999999999" not in BENCHMARK_SOURCE

    def test_no_markdown_widget(self):
        assert "Markdown(" not in BENCHMARK_SOURCE

    def test_no_json_dumps_for_results(self):
        assert "json.dumps" not in BENCHMARK_SOURCE

    def test_no_loading_overlay_reference(self):
        assert "loading_overlay" not in BENCHMARK_SOURCE

    def test_no_blocking_time_sleep(self):
        assert "time.sleep" not in BENCHMARK_SOURCE

    def test_no_infinite_mode_branch(self):
        """D16: the hardcoded is_infinite=False indeterminate branch is gone."""
        assert "is_infinite=True" not in BENCHMARK_SOURCE

class TestCompletionBell:
    """R-16: the Settings 'sound' switch finally has a REAL consumer.

    Until R-16 the switch persisted a preference for a feature that did not
    exist (the §7.2 honesty gap: "terminal bell on completion" was advertised
    with no bell). ``App.bell()`` existence was runtime-verified before use
    (work/scratch/probe_r15_r16_api.log P1); these pilots prove the bell
    rings EXACTLY when the stored preference is on — and never when off.
    """

    async def _run_single_to_completion(self, monkeypatch, tmp_path, *, sound):
        from core.config import ConfigManager

        from conftest import wowfactor_app
        from ui.settings_keys import SOUND_SETTING_KEY
        from ui.screens.benchmark import BenchmarkScreen

        config = ConfigManager(config_dir=str(tmp_path / "cfg"))
        config.set_setting(SOUND_SETTING_KEY, sound)
        app = wowfactor_app(config=config)

        rings: list[int] = []
        # Instance-level shadow of App.bell (verified to exist, P1) — the
        # pilot records the ring instead of emitting a real terminal bell.
        monkeypatch.setattr(app, "bell", lambda: rings.append(1))
        _stubbing_execute(monkeypatch)  # canned result; no real workload

        async with pilot_app(app=app, screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)
            await pilot.pause()
        return rings

    async def test_bell_rings_when_sound_setting_on(self, monkeypatch, tmp_path):
        rings = await self._run_single_to_completion(
            monkeypatch, tmp_path, sound=True
        )
        assert rings, "completion fired but the bell never rang (sound=on)"

    async def test_no_bell_when_sound_setting_off(self, monkeypatch, tmp_path):
        rings = await self._run_single_to_completion(
            monkeypatch, tmp_path, sound=False
        )
        assert rings == [], "bell rang with sound=off — the switch is a lie"

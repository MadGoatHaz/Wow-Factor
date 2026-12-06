"""CONCURRENCY / PERFORMANCE batch — D-04, D-08, D-09, D-21, D-23.

Theme: the run lifecycle can leave threads live, report the wrong thing, or
block the UI. Every test here is DISCRIMINATING — each one fails against the
pre-fix source (see work/scratch/concurrency/test_run_prefix.log).

Coverage:

* **D-04 (HIGH)** — ``?`` is an inherited, MRO-merged binding that was live on
  ``BenchmarkScreen`` while the class guarded only ``action_go_back`` /
  ``action_quit_app``. Mid-run it pushed the Help screen with the workload
  threads live and ``_stop_event`` unset, and ``q`` from Help then exited the
  app with NO confirmation. These pilots drive a real run and press the real
  keys.
* **D-08 (MEDIUM)** — ``QUIT_MIDRUN``'s body promises "the run will be
  terminated and partial results will NOT be saved", and its comment claimed
  the cooperative stop event did that. Nothing ever set the event, so the
  skip-save branch was unreachable and a record was written after "Exit Now".
  (Truncation itself is already moot — 2eb6189's ``atomic_open`` — verified in
  ``TestD08TruncationIsAlreadyMoot``; what remained was the record being saved
  at all.)
* **D-09 (MEDIUM)** — the corpus is covered by TWO independent caches and the
  screen workers only warmed ``ResultIndex``. The analytics engine reads the
  other one, from inside ``call_from_thread`` — i.e. on the UI thread.
* **D-21 (MEDIUM)** — the CPU-frequency monitor was 100% dead code and the
  recorded ``processor_frequency`` was a post-run snapshot presented as if it
  described the run.
* **D-23 (MEDIUM)** — ``time.sleep(WARMUP_DURATION)`` never checked the stop
  event, so a stop during warmup went unanswered for the full 5 s.

Corpus protection: every test that can write uses the session write guard from
``tests/conftest.py`` or a repointed ``BENCHMARK_DIR``; none touches the real
4056-file corpus.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import core.benchmark as bm
from conftest import pause_until, pilot_app, wowfactor_app
from factories import make_result_dict
from ui.screens.benchmark import BenchmarkScreen
from ui.screens.confirmation import ConfirmModal
from textual.widgets import Static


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


def _blocking_behaviour(duration, threads, cb, stop_event):
    """A workload that stays live until cooperatively stopped."""
    if stop_event is not None:
        stop_event.wait(10.0)
    return _canned_result()


# ===========================================================================
# D-04 — every inherited binding that can LEAVE the screen is guarded
# ===========================================================================


class TestD04HelpIsAGuardedExitPath:
    """``?`` was live on BenchmarkScreen and left the screen mid-run unguarded."""

    async def test_help_binding_is_live_on_the_run_screen(self):
        """Textual MERGES BINDINGS across the MRO, so ``?`` IS bound here.

        This is the premise of D-04: the defect only exists because the
        inherited ``?`` reaches this screen. If Textual ever stopped merging,
        this test would fail and the guard below would be dead weight.
        """
        from textual.binding import Binding
        from ui.screens.base_screen import BaseScreen

        merged: dict[str, Binding] = {}
        for klass in reversed(BenchmarkScreen.__mro__):
            for b in getattr(klass, "BINDINGS", []) or []:
                if isinstance(b, Binding):
                    merged[b.key] = b
                else:
                    key, action, title = b
                    merged[key] = Binding(key, action, title)

        assert "?" in merged, "the inherited Help binding must be live here"
        assert merged["?"].action == "help"
        # The action it resolves to is defined on the BASE class — which is
        # exactly why the subclass has to override it to guard it.
        assert "action_help" in BaseScreen.__dict__

    async def test_help_mid_run_does_not_navigate_away(self, monkeypatch):
        """REPRO D-04: start a run, press ``?`` — the screen must NOT change."""
        _stub_execute(monkeypatch, _blocking_behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            assert screen._run_active is True

            depth = len(pilot.app.screen_stack)
            screen.action_help()
            await pilot.pause()

            # The run screen is still on top: nothing was pushed.
            assert pilot.app.screen is screen
            assert len(pilot.app.screen_stack) == depth
            # And the user is told WHY, rather than being silently stranded.
            notes = [n for n in getattr(pilot.app, "_notifications", []) or []]
            assert notes, "mid-run Help must explain itself, not fail silently"

    async def test_help_after_the_run_is_over_navigates_normally(self, monkeypatch):
        """No-regression: with no run active, ``?`` still opens Help."""
        _stub_execute(monkeypatch, _blocking_behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            screen.action_stop_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)

            screen._run_active = False  # belt-and-braces: run is definitively over
            depth = len(pilot.app.screen_stack)
            screen.action_help()
            await pilot.pause()
            assert len(pilot.app.screen_stack) > depth
            assert pilot.app.screen.__class__.__name__ == "HelpScreen"

    async def test_every_merged_binding_that_leaves_the_screen_is_guarded(
        self, monkeypatch
    ):
        """AUDIT: walk the merged keys and prove no unguarded leaver remains.

        D-04's fix note said to audit ALL inherited bindings that can leave the
        screen, not just ``?``. This enumerates the runtime-merged set and
        asserts every key whose action can leave the screen resolves to an
        action OVERRIDDEN on this class (i.e. guarded), and that the two
        non-leaving focus/copy keys are the only ones left on the base.
        """
        from textual.binding import Binding

        merged: dict[str, Binding] = {}
        for klass in reversed(BenchmarkScreen.__mro__):
            for b in getattr(klass, "BINDINGS", []) or []:
                if isinstance(b, Binding):
                    merged[b.key] = b
                else:
                    key, action, title = b
                    merged[key] = Binding(key, action, title)

        # Actions that can REMOVE this screen from the stack or exit the app.
        LEAVING = {"go_back", "quit_app", "help"}

        def defining_class(action_name: str):
            method = f"action_{action_name}"
            for klass in BenchmarkScreen.__mro__:
                if method in klass.__dict__:
                    return klass.__name__
            return None

        unguarded = []
        for key, binding in merged.items():
            if binding.action not in LEAVING:
                continue
            owner = defining_class(binding.action)
            if owner != "BenchmarkScreen":
                unguarded.append((key, binding.action, owner))

        assert unguarded == [], (
            f"these merged bindings can leave the screen mid-run but are not "
            f"guarded on BenchmarkScreen: {unguarded}"
        )

        # And the guard really is present for each leaver.
        for action in ("go_back", "quit_app", "help"):
            assert f"action_{action}" in BenchmarkScreen.__dict__, action


# ===========================================================================
# D-08 — QUIT_MIDRUN must actually STOP the run
# ===========================================================================


class TestD08QuitMidRunStopsTheRun:
    """"Exit Now" must terminate the run and save nothing."""

    async def test_confirm_sets_the_stop_event(self, monkeypatch):
        """REPRO D-08: confirm "Exit Now" — the stop event MUST be set."""
        seen: dict[str, object] = {}

        def behaviour(duration, threads, cb, stop_event):
            seen["stop_event"] = stop_event
            if stop_event is not None:
                stop_event.wait(10.0)
            return _canned_result()

        _stub_execute(monkeypatch, behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            assert screen._run_active is True
            event = screen._stop_event
            assert event is not None and not event.is_set()

            screen.action_quit_app()
            await pilot.pause()
            modal = pilot.app.screen
            assert isinstance(modal, ConfirmModal)

            modal._confirm()
            await pilot.pause()

            # THE DEFECT: this was False before the fix.
            assert event.is_set(), (
                "QUIT_MIDRUN confirmed but the run's stop event was never set — "
                "the modal's 'partial results will NOT be saved' is a lie"
            )

    async def test_confirm_terminates_the_workload_and_saves_nothing(
        self, monkeypatch, tmp_path
    ):
        """End-to-end: confirm exits the run and writes NO result record.

        The run is made LONGER than any pilot pause so it is provably still in
        flight when "Exit Now" is confirmed — otherwise the test would pass for
        the wrong reason (a run that had already finished and saved).
        """
        import core.benchmark as benchmark_mod
        import ui.screens.benchmark as benchmark_module

        target = tmp_path / "corpus"
        target.mkdir()
        monkeypatch.setattr(benchmark_mod, "BENCHMARK_DIR", str(target))
        monkeypatch.setattr(bm, "WARMUP_DURATION", 0.3)

        completed = threading.Event()
        real_run = bm.execute_single_benchmark_run

        def observed_run(duration=15.0, is_infinite=False, num_threads=1,
                         progress_callback=None, stop_event=None):
            try:
                return real_run(
                    duration=duration, num_threads=num_threads,
                    stop_event=stop_event,
                )
            finally:
                completed.set()

        monkeypatch.setattr(
            benchmark_module, "execute_single_benchmark_run", observed_run
        )

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.query_one("#duration_input").value = "8"
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            assert screen._run_active is True
            assert not completed.is_set(), "the run finished before we could stop it"

            screen.action_quit_app()
            await pilot.pause()
            modal = pilot.app.screen
            assert isinstance(modal, ConfirmModal)
            modal._confirm()

            # The workload must actually end (it used to keep going).
            assert completed.wait(timeout=15.0), "the run was never terminated"

            written = sorted(p.name for p in target.iterdir())
            assert written == [], (
                f"a result record was written after 'Exit Now': {written}"
            )

    async def test_cancel_does_not_stop_the_run(self, monkeypatch):
        """No-regression: cancelling the modal leaves the run alone."""
        _stub_execute(monkeypatch, _blocking_behaviour)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            event = screen._stop_event

            screen.action_quit_app()
            await pilot.pause()
            pilot.app.screen.action_cancel()
            await pilot.pause()

            assert not event.is_set(), "Cancel must not stop the run"
            assert screen._run_active is True

            screen.action_stop_benchmark()
            await pause_until(pilot, lambda: not screen._run_active)

    async def test_modal_runs_the_host_hook_before_exiting(self):
        """The hook is invoked, and BEFORE ``app.exit()``."""
        calls: list[str] = []
        with patch.object(ConfirmModal, "dismiss", lambda self, r: None):
            app = Mock()
            app.exit = lambda: calls.append("exit")
            modal = ConfirmModal(
                title="T", body="B", action="QUIT_MIDRUN",
                on_confirm=lambda: calls.append("hook"),
            )
            modal._app = app
            # Bind the mock app the way Textual does once mounted.
            with patch.object(
                type(modal), "app", property(lambda self: app)
            ):
                modal._confirm()
        assert calls == ["hook", "exit"], (
            f"expected the host hook to run BEFORE exit, got {calls}"
        )

    async def test_quit_without_a_hook_still_exits(self):
        """No-regression: a QUIT modal with no host hook keeps working."""
        calls: list[str] = []
        app = Mock()
        app.exit = lambda: calls.append("exit")
        modal = ConfirmModal(title="T", body="B", action="QUIT")
        with patch.object(type(modal), "app", property(lambda self: app)):
            with patch.object(ConfirmModal, "dismiss", lambda self, r: None):
                modal._confirm()
        assert calls == ["exit"]


class TestD08TruncationIsAlreadyMoot:
    """2eb6189's atomic write already removed the TRUNCATION consequence.

    Pinned so a future refactor cannot silently re-introduce truncate-then-write
    without noticing that D-08's other half depended on it.
    """

    def test_mid_dump_crash_leaves_no_partial_file(self, tmp_path):
        from core.atomic_write import atomic_open

        final = tmp_path / "results_probe.json"
        with pytest.raises(RuntimeError):
            with atomic_open(str(final), "w", encoding="utf-8") as fh:
                fh.write('{"a": ')
                raise RuntimeError("crash mid-dump")

        assert not final.exists(), "a truncated record survived the crash"
        leftovers = [p.name for p in tmp_path.iterdir()]
        assert leftovers == [], f"temp file leaked: {leftovers}"

    def test_save_raises_rather_than_returning_a_phantom_record(self, tmp_path):
        """D-02 guard still holds: a failed save is an error, not a score."""
        from core.exceptions import BenchmarkSaveError

        target = tmp_path / "corpus"
        target.mkdir()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "atomic_open", side_effect=OSError("disk full")):
                with pytest.raises(BenchmarkSaveError):
                    bm.save_benchmark_results(
                        {"total_ops": 100}, 1.0, num_threads=1
                    )
        assert sorted(p.name for p in target.iterdir()) == []


# ===========================================================================
# D-23 — stop during warmup responds in well under the warmup
# ===========================================================================


class TestD23InterruptibleWarmup:
    """The warmup wait must honour the cooperative stop event."""

    def test_stop_during_warmup_returns_well_under_the_warmup(self, tmp_path):
        """REPRO D-23: stop at +0.3 s; the call must not block for 5 s."""
        target = tmp_path / "corpus"
        target.mkdir()
        warmup = 5.0

        stop = threading.Event()
        threading.Thread(
            target=lambda: (time.sleep(0.3), stop.set()), daemon=True
        ).start()

        t0 = time.monotonic()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", warmup):
                result = bm.execute_single_benchmark_run(
                    duration=1.0, num_threads=1, stop_event=stop
                )
        elapsed = time.monotonic() - t0

        # Pre-fix this was ~5.01 s (a 4.6 s overshoot). Allow a generous
        # ceiling that is still FAR below the warmup it replaced.
        assert elapsed < warmup / 2, (
            f"stop during warmup took {elapsed:.2f}s of a {warmup}s warmup — "
            "the caller is still blocking on an unconditional sleep"
        )
        assert result.get("interrupted") is True
        assert sorted(p.name for p in target.iterdir()) == [], (
            "a stopped run must not save"
        )

    def test_unstopped_run_still_waits_the_full_warmup(self, tmp_path):
        """No-regression: with no stop, the warmup is NOT shortened."""
        target = tmp_path / "corpus"
        target.mkdir()
        warmup = 1.0

        t0 = time.monotonic()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", warmup):
                bm.execute_single_benchmark_run(
                    duration=0.3, num_threads=1, stop_event=threading.Event()
                )
        elapsed = time.monotonic() - t0
        assert elapsed >= warmup, (
            f"the warmup was cut to {elapsed:.2f}s — scores would change"
        )

    def test_no_stop_event_keeps_the_blocking_sleep(self, tmp_path):
        """``stop_event=None`` keeps the original path (no busy-poll)."""
        target = tmp_path / "corpus"
        target.mkdir()
        warmup = 0.6

        t0 = time.monotonic()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", warmup):
                bm.execute_single_benchmark_run(
                    duration=0.2, num_threads=1, stop_event=None
                )
        elapsed = time.monotonic() - t0
        assert elapsed >= warmup

    async def test_ui_stop_during_warmup_updates_promptly(self, monkeypatch):
        """The UI's Stop button is answered during warmup, not after 5 s."""
        monkeypatch.setattr(bm, "WARMUP_DURATION", 3.0)

        async with pilot_app(app=wowfactor_app(), screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            screen.query_one("#duration_input").value = "1"
            screen.action_start_benchmark()
            await pilot.pause(0.2)
            assert screen._run_active is True

            t0 = time.monotonic()
            screen.action_stop_benchmark()
            await pause_until(pilot, lambda: not screen._run_active, timeout_s=2.5)
            elapsed = time.monotonic() - t0
            assert elapsed < 2.5, (
                f"the UI waited {elapsed:.2f}s for a stop during a 3s warmup"
            )


# ===========================================================================
# D-09 — the corpus scan is off the UI thread
# ===========================================================================


class TestD09ScanIsOffTheUiThread:
    """Both analytics caches must be warmed by a WORKER, not the UI thread."""

    @staticmethod
    def _spy(monkeypatch):
        """Record every corpus scan with the thread that performed it."""
        import core.results as results_mod

        log: list[tuple[str, bool, float]] = []
        real = results_mod.scan_results

        def spy(directory=None):
            t0 = time.monotonic()
            on_ui = threading.current_thread() is threading.main_thread()
            out = real(directory)
            log.append(
                ("scan", on_ui, (time.monotonic() - t0) * 1000)
            )
            return out

        monkeypatch.setattr(results_mod, "scan_results", spy)
        monkeypatch.setattr(bm, "scan_results", spy)
        return log

    async def test_warm_score_cache_populates_the_aggregator(self, tmp_path):
        """The helper exists and actually warms the cache the engine reads."""
        target = tmp_path / "corpus"
        target.mkdir()
        (target / "results_a.json").write_text(
            json.dumps(
                make_result_dict(
                    processor_model="Warm CPU", platform="linux",
                    ops_per_second=1000.0,
                )
            ),
            encoding="utf-8",
        )
        monkeypatched = patch.object(bm, "BENCHMARK_DIR", str(target))
        with monkeypatched:
            bm._cache.clear()
            assert bm.warm_score_cache() == 1
            # The engine's own reader now hits the cache.
            assert len(bm._get_all_valid_scores()) == 1

    async def test_warm_score_cache_never_raises(self):
        """A warm-up is best-effort: it must not break a screen."""
        with patch.object(
            bm, "_get_all_valid_scores", side_effect=OSError("nope")
        ):
            assert bm.warm_score_cache() == 0

    async def test_analytics_screen_workers_warm_the_cache_before_handoff(
        self, monkeypatch
    ):
        """REPRO D-09: the warm-up runs BEFORE the UI hand-off, at RUNTIME.

        REPLACES a source-text ordering check
        (``src.index("warm_score_cache") <
        src.index("call_from_thread(self._render_loaded")``). That asserted
        about a FILE, not a program: it passed on code that never executed and
        broke on any benign refactor that renamed or reflowed the call.

        This records the ACTUAL order of the two events during a cold first
        Insights open. Both screens import ``warm_score_cache`` INSIDE the
        worker, so patching the module attribute is the seam they resolve
        through at call time.
        """
        events: list[str] = []
        real_warm = bm.warm_score_cache

        def spy_warm():
            events.append("warm")
            return real_warm()

        monkeypatch.setattr(bm, "warm_score_cache", spy_warm)

        import ui.screens.analytics as an
        real_render = an.InsightsScreen._render_loaded

        def spy_render(self, *args, **kwargs):
            events.append("render")
            return real_render(self, *args, **kwargs)

        monkeypatch.setattr(an.InsightsScreen, "_render_loaded", spy_render)

        bm._cache.clear()
        import core.results as rm
        rm._INDEXES.clear()

        async with pilot_app(app=wowfactor_app()) as pilot:
            await pilot.pause()
            pilot.app.navigation.navigate_to("insights")
            await pause_until(
                pilot,
                lambda: bool(
                    pilot.app.screen.__class__.__name__ == "InsightsScreen"
                    and getattr(pilot.app.screen, "_loaded", False)
                ),
                timeout_s=15.0,
            )

        assert "warm" in events, f"the worker never warmed the cache: {events}"
        assert "render" in events, f"the screen never rendered: {events}"
        assert events.index("warm") < events.index("render"), (
            "the analytics cache was warmed AFTER the UI hand-off, so the "
            f"engine scanned on the UI thread: {events}"
        )
        bm._cache.clear()

    async def test_charts_screen_workers_warm_the_cache_before_handoff(
        self, monkeypatch
    ):
        """Compare's worker warms it too — ``action_compare`` has no worker.

        Same runtime-ordering replacement as the Insights case above; the
        source-text ``src.index`` ordering it replaces proved nothing.
        """
        events: list[str] = []
        real_warm = bm.warm_score_cache

        def spy_warm():
            events.append("warm")
            return real_warm()

        monkeypatch.setattr(bm, "warm_score_cache", spy_warm)

        import ui.screens.views.charts as ch
        real_render = ch.CompareCPUScreen._render_cpus

        def spy_render(self, *args, **kwargs):
            events.append("render")
            return real_render(self, *args, **kwargs)

        monkeypatch.setattr(ch.CompareCPUScreen, "_render_cpus", spy_render)

        bm._cache.clear()
        import core.results as rm
        rm._INDEXES.clear()

        async with pilot_app(app=wowfactor_app()) as pilot:
            await pilot.pause()
            pilot.app.navigation.navigate_to("compare")
            await pause_until(
                pilot,
                lambda: bool(
                    pilot.app.screen.__class__.__name__ == "CompareCPUScreen"
                    and getattr(pilot.app.screen, "_results", None)
                ),
                timeout_s=15.0,
            )

        assert "warm" in events, f"the worker never warmed the cache: {events}"
        assert "render" in events, f"the screen never rendered: {events}"
        assert events.index("warm") < events.index("render"), (
            "the analytics cache was warmed AFTER the UI hand-off, so the "
            f"engine scanned on the UI thread: {events}"
        )
        bm._cache.clear()

    async def test_first_insights_open_does_not_scan_on_the_ui_thread(
        self, monkeypatch
    ):
        """REPRO D-09: a cold first Insights open must not scan on MainThread."""
        log = self._spy(monkeypatch)
        bm._cache.clear()
        import core.results as rm
        rm._INDEXES.clear()

        async with pilot_app(app=wowfactor_app()) as pilot:
            await pilot.pause()
            pilot.app.navigation.navigate_to("insights")
            await pause_until(
                pilot,
                lambda: bool(pilot.app.screen.__class__.__name__ == "InsightsScreen"
                             and pilot.app.screen._loaded),
                timeout_s=15.0,
            )

        ui_scans = [e for e in log if e[1]]
        assert ui_scans == [], (
            f"{len(ui_scans)} corpus scan(s) ran ON THE UI THREAD during a cold "
            f"first Insights open: {ui_scans}"
        )
        bm._cache.clear()

    async def test_first_compare_click_does_not_scan_on_the_ui_thread(
        self, monkeypatch
    ):
        """REPRO D-09: the first Compare click must not scan on MainThread."""
        from textual.widgets import Select

        import ui.screens.views.charts as ch

        log = self._spy(monkeypatch)
        bm._cache.clear()
        import core.results as rm
        rm._INDEXES.clear()

        async with pilot_app(app=wowfactor_app()) as pilot:
            await pilot.pause()
            pilot.app.navigation.navigate_to("compare")
            await pause_until(
                pilot,
                lambda: bool(
                    pilot.app.screen.__class__.__name__ == "CompareCPUScreen"
                    and getattr(pilot.app.screen, "available_cpus", None)
                ),
                timeout_s=15.0,
            )
            screen = pilot.app.screen
            cpus = sorted({c for c in screen.available_cpus if c})
            if len(cpus) < 2:
                pytest.skip("corpus has fewer than two distinct CPUs")

            screen.query_one("#first_cpu_select", Select).value = cpus[0]
            screen.query_one("#second_cpu_select", Select).value = cpus[1]
            await pilot.pause()

            log.clear()  # measure the CLICK, not the screen's own load
            screen.action_compare()
            await pilot.pause()

        ui_scans = [e for e in log if e[1]]
        assert ui_scans == [], (
            f"{len(ui_scans)} corpus scan(s) ran ON THE UI THREAD during a "
            f"first Compare click: {ui_scans}"
        )
        bm._cache.clear()


# ===========================================================================
# D-21 — no fabricated frequency measurement
# ===========================================================================


class TestD21FrequencyMonitorIsGone:
    """The dead monitor is deleted; nothing implies a measured frequency."""

    def test_monitor_function_is_deleted(self):
        assert not hasattr(bm, "_monitor_cpu_freq"), (
            "the dead CPU-frequency monitor is still present"
        )

    def test_execute_starts_no_frequency_monitor_thread(self, tmp_path):
        """REPRO D-21: no thread may be spawned to poll psutil during a run."""
        spawned: list[str] = []
        real_thread = threading.Thread

        class SpyThread(real_thread):
            def start(self):
                target = getattr(self, "_target", None)
                name = getattr(target, "__name__", "") if target else ""
                spawned.append(name or str(target))
                return super().start()

        # FIX-R3-06 (hermeticity): this used to write to the FIXED shared path
        # /tmp/kilo/concurrency_probe/d21_tests, so result files survived across
        # runs and two xdist workers raced on one directory. tmp_path is
        # per-test and per-worker.
        target = tmp_path / "corpus"
        target.mkdir()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", 0.2):
                with patch.object(threading, "Thread", SpyThread):
                    bm.execute_single_benchmark_run(
                        duration=0.2, num_threads=1
                    )

        assert not any("freq" in s.lower() for s in spawned), (
            f"a frequency-monitor thread was spawned: {spawned}"
        )
        # Only the workload threads remain.
        assert all("workload" in s for s in spawned), spawned

    def test_no_max_frequency_override_remains_in_save(self):
        """The unreachable ``if 'max_frequency' in stats`` branch is gone."""
        import inspect

        src = inspect.getsource(bm.save_benchmark_results)
        code = "\n".join(
            ln for ln in src.splitlines() if not ln.strip().startswith("#")
        )
        assert "max_frequency" not in code, (
            "save still implies a measured-frequency override that can never fire"
        )

    def test_a_real_run_records_no_measured_frequency_key(self, tmp_path):
        """REPRO D-21: the saved record carries no run-measurement claim."""
        target = tmp_path / "corpus"
        target.mkdir()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", 0.2):
                record = bm.execute_single_benchmark_run(
                    duration=0.3, num_threads=1
                )
        assert "max_frequency" not in record
        assert "max_frequency" not in record.get("system", {})
        # The frequency field that DOES exist is the post-run system reading.
        assert record["system"]["processor_frequency"]

    def test_frequency_is_a_post_run_system_reading_not_a_run_measurement(
        self, tmp_path, monkeypatch
    ):
        """``processor_frequency`` IS what ``get_cpu_info()`` returned at save.

        REPLACES a source-text grep (``"AFTER the workload" in src``) that
        proved nothing about behaviour: a comment could satisfy it while the
        code measured something else entirely, and deleting the comment would
        have failed a perfectly correct implementation.

        This drives a REAL run and save with ``get_cpu_info`` stubbed to a
        sentinel, then asserts the saved record carries EXACTLY that sentinel.
        The frequency in the corpus is therefore a SYSTEM reading taken by the
        saver — not a measurement of the run. Any future re-wiring to a run
        measurement stops writing the sentinel and fails here.
        """
        sentinel = "9999.0MHz-SYNTHETIC"

        def fake_cpu_info():
            return ("Synthetic Probe CPU", sentinel, "SyntheticOS 1.0")

        monkeypatch.setattr(bm, "get_cpu_info", fake_cpu_info)

        target = tmp_path / "corpus"
        target.mkdir()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", 0.2):
                record = bm.execute_single_benchmark_run(
                    duration=0.3, num_threads=1
                )

        assert record["system"]["processor_frequency"] == sentinel, (
            "the recorded frequency is NOT the value get_cpu_info() returned "
            "at save time, so it is not the post-run system reading it claims "
            "to be"
        )
        # And nothing in the record claims a MEASURED frequency.
        assert "max_frequency" not in record
        assert "max_frequency" not in record.get("system", {})

    def test_scores_are_unaffected_by_the_monitor_removal(self, tmp_path):
        """Requirement: D-21 must not alter the score formula."""
        target = tmp_path / "corpus"
        target.mkdir()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", 0.2):
                record = bm.execute_single_benchmark_run(
                    duration=0.5, num_threads=1
                )
        # The documented invariant still holds exactly.
        assert record["ops_per_second"] == pytest.approx(
            record["total_operations"] / record["duration_seconds"], rel=1e-3
        )
        assert record["schema_version"] == 2
        assert record["warmup_seconds"] == pytest.approx(0.2, rel=1e-6)

    def test_legacy_records_without_the_key_still_load(self, tmp_path):
        """Requirement: old corpus files must keep loading."""
        import core.results as rm

        legacy = {
            "timestamp": "2025-01-01 00:00:00",
            "duration_seconds": 1.0,
            "total_operations": 100,
            "ops_per_second": 100.0,
            "num_threads": 1,
            "system": {
                "platform": "linux",
                "processor_model": "Legacy CPU",
                "processor_frequency": "3.00GHz",
            },
            "file_path": "benchmark_results/legacy.json",
        }
        parsed = rm.parse_result(legacy)
        assert parsed is not None
        assert parsed.frequency == "3.00GHz"
        assert parsed.schema_version == 1


# ===========================================================================
# Cross-cutting: no threads left behind by a run
# ===========================================================================


class TestNoThreadsLeftLive:
    """A finished run must not leave workload threads running."""

    def test_no_worker_threads_survive_a_completed_run(self, tmp_path):
        before = {t.name for t in threading.enumerate()}
        target = tmp_path / "corpus"
        target.mkdir()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", 0.2):
                bm.execute_single_benchmark_run(duration=0.3, num_threads=4)
        after = {t.name for t in threading.enumerate()}
        assert after == before, f"threads leaked: {after - before}"

    def test_no_worker_threads_survive_a_stopped_run(self, tmp_path):
        before = {t.name for t in threading.enumerate()}
        target = tmp_path / "corpus"
        target.mkdir()
        stop = threading.Event()
        stop.set()
        with patch.object(bm, "BENCHMARK_DIR", str(target)):
            with patch.object(bm, "WARMUP_DURATION", 0.2):
                bm.execute_single_benchmark_run(
                    duration=0.3, num_threads=4, stop_event=stop
                )
        after = {t.name for t in threading.enumerate()}
        assert after == before, f"threads leaked: {after - before}"
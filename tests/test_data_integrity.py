"""DATA-INTEGRITY batch (D-01, D-02, D-19, D-20) — regression tests.

Every defect in this batch could DESTROY the user's real benchmark corpus
(``benchmark_results/``, 4056 files). These tests therefore obey two rules
above all others:

1. **CORPUS PROTECTION** — no test here writes to ``benchmark_results/``. Every
   write target is a ``tmp_path`` directory reached by repointing the module
   attribute (``BENCHMARK_DIR`` / ``EXPORT_DIR``), which is exactly the
   redirection commit 07afe92 (FIX-CORPUS-ISOLATION) established. The session
   write guard in ``conftest.py`` plus the autouse ``guard_real_corpus``
   snapshot detector still run behind these tests, so an accidental write fails
   the test by name.
2. **THE TESTS MUST DISCRIMINATE** — each one fails against the pre-fix code.
   The pre-fix behaviour is reproduced and logged in
   ``work/scratch/dataintegrity/probe_dataintegrity_before.py`` (7 FAIL lines)
   and the post-fix behaviour in ``probe_dataintegrity_after.py`` (0 FAIL).

WHAT EACH DEFECT WAS, IN ONE LINE
---------------------------------
* **D-01** ``BENCHMARK_DIR`` / ``EXPORT_DIR`` / ``LOG_FILE`` were CWD-relative
  strings, so ``cd /tmp && .../wowfactor.py`` wrote to ``/tmp/benchmark_results``
  and showed "NO RESULTS YET" — the corpus looked deleted.
* **D-02** ``save_benchmark_results`` caught the write error, logged it and
  returned the computed record ANYWAY, so the run screen printed
  "✔ RUN COMPLETE / Score: N ops/sec / Results file: <nonexistent>".
* **D-19** every write was ``open(path, "w")`` (truncate) then payload — a crash
  or full disk left a zero-byte/truncated corpus record or a destroyed
  ``settings.json``.
* **D-20** result filenames had ONE-SECOND resolution and no uniqueness
  component, so two saves in the same second silently replaced each other.
"""

from __future__ import annotations

import datetime as _real_datetime
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import core.benchmark as bm
import core.exporters as exporters
import core.logging_config as logging_config
import core.paths as paths
import core.results as results
from core.atomic_write import atomic_open
from core.exceptions import BenchmarkSaveError

from conftest import REAL_CORPUS, pause_until, pilot_app, wowfactor_app
from ui.screens.benchmark import BenchmarkScreen
from textual.widgets import Button, DataTable, Static

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ============================================================================
# shared helpers
# ============================================================================


class _FrozenDateTime:
    """``datetime`` whose ``now()`` never advances.

    Used to force several saves into the SAME second — the D-20 scenario a
    cooldown-0 batch or two concurrent processes produce.
    """

    FIXED = _real_datetime.datetime(2026, 12, 6, 13, 30, 0)

    @classmethod
    def now(cls, tz=None):  # noqa: N802 - mirrors datetime.datetime.now
        return cls.FIXED


class _FrozenDatetimeModule:
    datetime = _FrozenDateTime


@pytest.fixture
def frozen_clock(monkeypatch):
    """Pin ``core.benchmark``'s clock so every save lands in one second."""
    monkeypatch.setattr(bm, "datetime", _FrozenDatetimeModule)


@pytest.fixture
def corpus_dir(tmp_path, monkeypatch):
    """A throwaway corpus; both core readers point at it."""
    target = tmp_path / "corpus"
    target.mkdir()
    monkeypatch.setattr(bm, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(bm, "_cache", type(bm._cache)())
    return target


@pytest.fixture
def export_dir(tmp_path, monkeypatch):
    target = tmp_path / "exports"
    target.mkdir()
    monkeypatch.setattr(exporters, "EXPORT_DIR", str(target))
    return target


@pytest.fixture
def disk_full(monkeypatch):
    """Fault-injection FACTORY: ``disk_full()`` makes ``os.fsync`` raise ENOSPC.

    A context manager rather than a plain fixture because the GOOD write must
    still succeed first — only the write under test may fail. ENOSPC on the
    commit is exactly what a full disk produces; ``atomic_open`` must not
    swallow it (swallowing would report success on a full disk — the D-02
    defect class) and must leave the destination untouched.
    """
    import contextlib

    @contextlib.contextmanager
    def _exploding():
        real_fsync = os.fsync

        def exploding_fsync(fd):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(os, "fsync", exploding_fsync)
        try:
            yield
        finally:
            monkeypatch.setattr(os, "fsync", real_fsync)

    return _exploding


def _corpus_files(directory) -> dict:
    """``{name: bytes}`` for every file in a directory (corpus snapshots)."""
    return {p.name: p.read_bytes() for p in Path(directory).iterdir() if p.is_file()}


def _parses(path) -> bool:
    try:
        with open(path, encoding="utf-8") as fh:
            json.load(fh)
    except Exception:  # noqa: BLE001 - any failure means "unparseable"
        return False
    return True


# ============================================================================
# D-01 — corpus / export / log paths are anchored to the PACKAGE ROOT
# ============================================================================


class TestD01PathsAnchoredToPackageRoot:
    """The corpus must be found no matter where the app is launched from."""

    @pytest.mark.parametrize(
        ("module_attr", "expected"),
        [
            (lambda m: m.BENCHMARK_DIR, lambda: str(PROJECT_ROOT / "benchmark_results")),
            (lambda m: m.LOG_FILE, lambda: str(PROJECT_ROOT / "logs" / "wowfactor.log")),
        ],
        ids=["corpus", "log"],
    )
    def test_core_benchmark_paths_are_absolute_and_root_anchored(
        self, module_attr, expected
    ):
        """``BENCHMARK_DIR`` / ``LOG_FILE`` are absolute, package-root paths.

        PRE-FIX these were the literals ``"benchmark_results"`` and
        ``"logs/wowfactor.log"`` — relative, therefore CWD-dependent.
        """
        value = module_attr(bm)
        assert os.path.isabs(value), f"{value!r} is CWD-relative (D-01 regression)"
        assert os.path.realpath(value) == os.path.realpath(expected())

    def test_results_reader_uses_the_same_corpus(self):
        assert os.path.isabs(results.BENCHMARK_DIR)
        assert os.path.realpath(results.BENCHMARK_DIR) == os.path.realpath(
            PROJECT_ROOT / "benchmark_results"
        )

    def test_export_dir_is_root_anchored(self):
        assert os.path.isabs(exporters.EXPORT_DIR)
        assert os.path.realpath(exporters.EXPORT_DIR) == os.path.realpath(
            PROJECT_ROOT / "data" / "exports"
        )

    def test_logging_default_is_root_anchored(self):
        assert os.path.isabs(logging_config.DEFAULT_LOG_FILE)
        assert os.path.realpath(logging_config.DEFAULT_LOG_FILE) == os.path.realpath(
            PROJECT_ROOT / "logs" / "wowfactor.log"
        )

    def test_paths_module_is_the_single_source(self):
        """All four constants derive from ``core.paths``, not from ``os.getcwd``."""
        assert bm.BENCHMARK_DIR == paths.corpus_dir()
        assert bm.LOG_FILE == paths.log_file()
        assert results.BENCHMARK_DIR == paths.corpus_dir()
        assert exporters.EXPORT_DIR == paths.export_dir()
        assert logging_config.DEFAULT_LOG_FILE == paths.log_file()
        assert os.path.realpath(paths.PROJECT_ROOT) == os.path.realpath(PROJECT_ROOT)

    def test_a_save_resolves_to_the_package_corpus_not_the_cwd(self, tmp_path, monkeypatch):
        """From a foreign CWD the WRITE target is still the real corpus.

        The session write guard is lifted for this test only, because it is
        installed precisely to redirect corpus writes into a sandbox — leaving
        it on would assert the guard's behaviour instead of the anchoring.
        Nothing is written either way: only the resolved path is inspected.
        """
        monkeypatch.setattr(bm, "_write_guard", None)
        monkeypatch.chdir(tmp_path)
        assert os.path.realpath(bm._resolve_write_dir()) == os.path.realpath(
            PROJECT_ROOT / "benchmark_results"
        )

    def test_modules_keep_working_from_a_foreign_cwd_subprocess(self, tmp_path):
        """RUNTIME PROOF in a child process whose CWD is ``/tmp``-like.

        This is the user's exact repro — ``cd /tmp && <root>/.venv/bin/python
        <root>/wowfactor.py``. The child imports the real modules under that CWD
        and must still see the real corpus. PRE-FIX the child resolved every
        path against the foreign CWD and reported zero results.
        """
        script = (
            "import json, os, sys;"
            "sys.path.insert(0, sys.argv[1]);"
            "os.chdir(sys.argv[2]);"
            "import core.benchmark as bm, core.results as res,"
            " core.exporters as ex, core.logging_config as lg;"
            "print(json.dumps({"
            "'corpus': os.path.realpath(bm.BENCHMARK_DIR),"
            "'results': os.path.realpath(res.BENCHMARK_DIR),"
            "'export': os.path.realpath(ex.EXPORT_DIR),"
            "'log': os.path.realpath(lg.DEFAULT_LOG_FILE),"
            "'cwd': os.getcwd(),"
            "'loaded': len(res.load_results()),"
            "'index': res.ResultIndex().refresh()}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script, str(PROJECT_ROOT), str(tmp_path)],
            capture_output=True, text=True, timeout=180,
        )
        assert completed.returncode == 0, completed.stderr
        payload = json.loads(completed.stdout.strip().splitlines()[-1])

        root = str(PROJECT_ROOT)
        assert payload["cwd"] == str(tmp_path), "the child did not change CWD"
        assert payload["corpus"] == os.path.realpath(Path(root) / "benchmark_results")
        assert payload["results"] == payload["corpus"]
        assert payload["export"] == os.path.realpath(Path(root) / "data" / "exports")
        assert payload["log"] == os.path.realpath(Path(root) / "logs" / "wowfactor.log")
        # The user-visible symptom: the menu said "NO RESULTS YET".
        on_disk = len([n for n in os.listdir(Path(root) / "benchmark_results")
                       if n.endswith(".json")])
        assert payload["loaded"] == on_disk > 0, (
            f"the real corpus was not visible from the foreign CWD: "
            f"{payload['loaded']} of {on_disk}"
        )
        assert payload["index"] == on_disk

    def test_no_stray_corpus_directory_is_created_in_the_cwd(self, tmp_path, monkeypatch):
        """Reading from a foreign CWD never creates ``<cwd>/benchmark_results``."""
        monkeypatch.chdir(tmp_path)
        results.load_results()
        results.ResultIndex().refresh()
        assert not (tmp_path / "benchmark_results").exists()
        assert not (tmp_path / "logs").exists()


# ============================================================================
# D-02 — a failed write must SURFACE, never claim success
# ============================================================================


class TestD02FailedWriteSurfaces:
    """"The run completed" must never be shown for a run that wrote nothing."""

    def test_save_raises_when_the_write_fails(self, corpus_dir, disk_full):
        """PRE-FIX: the error was logged and the record returned anyway."""
        with disk_full(), pytest.raises(BenchmarkSaveError) as excinfo:
            bm.save_benchmark_results({"total_ops": 999_999}, 2.0, 1)
        message = str(excinfo.value)
        assert "NO results were recorded" in message
        assert "No space left on device" in message
        # The cause chain is preserved so the UI can name the real error.
        assert isinstance(excinfo.value.__cause__, OSError)
        assert excinfo.value.__cause__.errno == 28

    def test_no_record_is_returned_on_failure(self, corpus_dir, disk_full):
        with disk_full(), pytest.raises(BenchmarkSaveError):
            bm.save_benchmark_results({"total_ops": 1}, 1.0, 1)
        assert list(corpus_dir.iterdir()) == [], "a failed save left a file behind"

    def test_execute_single_benchmark_run_propagates_the_save_failure(
        self, corpus_dir, disk_full, monkeypatch
    ):
        """The worker's input is the exception, not a good-looking dict.

        PRE-FIX this returned a fully-populated record (``ops_per_second``
        included) although nothing had been written.
        """
        monkeypatch.setattr(bm, "_cpu_workload", lambda *a, **kw: None)
        monkeypatch.setattr(bm, "WARMUP_DURATION", 0.0)
        with disk_full(), pytest.raises(BenchmarkSaveError):
            bm.execute_single_benchmark_run(1.0, False, 1, None)

    def test_a_successful_run_still_returns_a_record(self, corpus_dir):
        """NEGATIVE CONTROL: the fix did not break the happy path."""
        record = bm.save_benchmark_results({"total_ops": 5_000_000}, 2.0, 1)
        assert results.parse_result(record) is not None
        assert Path(record["file_path"]).is_file()

    # ------------------------------------------------------------- the UI

    def test_ui_shows_failure_not_a_score_when_the_save_fails(
        self, monkeypatch, corpus_dir, disk_full
    ):
        """END-TO-END: real core save path -> real screen -> ✘ RUN FAILED.

        The workload is stubbed (the core math has its own tests) but the SAVE
        is the real one, so the exception really originates in
        ``save_benchmark_results``. PRE-FIX this pilot rendered
        "✔ RUN COMPLETE / Score: ... / Results file: ..." and fired a SUCCESS
        toast for a file that did not exist.
        """
        import ui.screens.benchmark as screen_module

        monkeypatch.setattr(bm, "_cpu_workload", lambda *a, **kw: None)
        monkeypatch.setattr(bm, "WARMUP_DURATION", 0.0)

        async def _run():
            with disk_full():
                async with pilot_app(app=wowfactor_app(),
                                     screen=BenchmarkScreen(),
                                     notifications=True) as pilot:
                    screen = pilot.app.screen
                    notifies = []
                    pilot.app.notify = lambda msg, **kw: notifies.append((msg, kw))

                    screen.action_start_benchmark()
                    await pause_until(pilot, lambda: not screen._run_active)

                    summary = screen.query_one("#result_summary_display", Static)
                    status = str(screen.query_one("#run_status", Static).content)
                    panel = screen.query_one("#error_panel", Static)

                    # --- the defect: no success may be claimed -------------
                    assert "RUN COMPLETE" not in str(summary.content)
                    assert summary.display is False
                    assert not any(kw.get("severity") == "success"
                                   for _msg, kw in notifies), notifies
                    assert not any("complete" in str(m).lower()
                                   for m, _kw in notifies), notifies

                    # --- the fix: a real failure is shown ------------------
                    assert "Run failed." == status
                    assert "visible" in panel.classes
                    assert "RUN FAILED" in str(panel.content)
                    assert "NO results were recorded" in str(panel.content)
                    assert screen.query_one("#run_again_btn", Button).display is True
                    assert any(kw.get("severity") == "error"
                               for _m, kw in notifies)
                    # And nothing was written.
                    assert list(corpus_dir.iterdir()) == []

        import asyncio
        asyncio.run(_run())

    def test_batch_abort_is_reported_as_failure_not_as_a_stop(self, monkeypatch):
        """PRE-FIX an aborted batch posted ``interrupted=True`` → "Stopped".

        Nobody stopped it, and a run whose result could not be saved was
        indistinguishable from a clean stop.
        """
        import ui.screens.benchmark as screen_module
        from ui.messages import BatchBenchmarkCompletion

        def exploding_run(duration=15.0, is_infinite=False, num_threads=1,
                          progress_callback=None, stop_event=None):
            raise BenchmarkSaveError(
                "the benchmark finished but its result could NOT be saved "
                "(/tmp/x.json). NO results were recorded for this run."
            )

        monkeypatch.setattr(screen_module, "execute_single_benchmark_run",
                            exploding_run)

        async def _run():
            async with pilot_app(app=wowfactor_app(),
                                 screen=BenchmarkScreen(),
                                 notifications=True) as pilot:
                screen = pilot.app.screen
                notifies = []
                pilot.app.notify = lambda msg, **kw: notifies.append((msg, kw))
                screen.query_one("#mode_batch").value = True
                await pilot.pause()
                screen.query_one("#batch_runs_input").value = "3"
                screen.query_one("#cooldown_input").value = "0"
                screen.action_start_benchmark()
                await pause_until(pilot, lambda: not screen._run_active)

                status = str(screen.query_one("#run_status", Static).content)
                assert "Stopped" not in status, status
                assert "BATCH FAILED" in status
                panel = screen.query_one("#error_panel", Static)
                assert "visible" in panel.classes
                assert "BATCH FAILED" in str(panel.content)
                assert any(kw.get("severity") == "error" for _m, kw in notifies)
                assert not any(kw.get("severity") == "success"
                               for _m, kw in notifies)

        import asyncio
        asyncio.run(_run())

    def test_batch_completion_message_carries_the_failure_flag(self):
        """The message contract itself: ``failed`` + ``detail`` exist."""
        from ui.messages import BatchBenchmarkCompletion

        msg = BatchBenchmarkCompletion([], 3, interrupted=False, failed=True,
                                       detail="disk full")
        assert msg.failed is True
        assert msg.interrupted is False
        assert msg.detail == "disk full"
        # Backwards compatible: the historical positional construction still
        # means "clean completion".
        legacy = BatchBenchmarkCompletion([], 3)
        assert legacy.failed is False and legacy.interrupted is False


# ============================================================================
# D-19 — atomic writes: a crash cannot truncate
# ============================================================================


class TestD19AtomicWrites:
    """``open(path, "w")`` truncated first; the fix renames instead."""

    # ------------------------------------------------------------ corpus

    def test_failed_corpus_write_leaves_no_truncated_file(self, corpus_dir, disk_full):
        with disk_full(), pytest.raises(BenchmarkSaveError):
            bm.save_benchmark_results({"total_ops": 7}, 1.0, 1)
        leftovers = [p for p in corpus_dir.iterdir()
                     if not _parses(p) or p.name.endswith(".tmp")
                     or p.name.startswith(".")]
        assert leftovers == [], f"a failed write left {leftovers}"

    def test_failed_corpus_write_keeps_an_existing_record_byte_identical(
        self, corpus_dir, disk_full
    ):
        """PRE-FIX a mid-write crash left a 10-byte fragment where a record was."""
        existing = corpus_dir / "results_20260101_000000.json"
        record = {
            "schema_version": 2, "timestamp": "2026-01-01 00:00:00",
            "duration_seconds": 1.0, "total_operations": 5,
            "ops_per_second": 5.0, "num_threads": 1,
            "system": {"platform": "linux", "processor_model": "Test CPU",
                       "processor_frequency": "3.4GHz"},
            "file_path": str(existing),
        }
        existing.write_text(json.dumps(record, indent=4), encoding="utf-8")
        before = existing.read_bytes()

        with disk_full(), pytest.raises(BenchmarkSaveError):
            bm.save_benchmark_results({"total_ops": 7}, 1.0, 1)

        assert existing.read_bytes() == before
        assert _parses(existing)

    def test_partial_payload_write_cannot_truncate_the_destination(
        self, corpus_dir, monkeypatch
    ):
        """The mechanism the defect names verbatim.

        ``json.dump`` writes a PREFIX and then raises — exactly "open() succeeds
        and json.dump raises mid-write". The prefix must land in the TEMP file
        and be removed, never in the corpus.
        """
        real_dump = json.dump

        def partial(obj, fp, *a, **kw):
            fp.write(json.dumps(obj)[:12])
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(json, "dump", partial)
        with pytest.raises(BenchmarkSaveError):
            bm.save_benchmark_results({"total_ops": 7}, 1.0, 1)
        monkeypatch.setattr(json, "dump", real_dump)

        assert list(corpus_dir.iterdir()) == [], "a partial payload reached the corpus"

    # ---------------------------------------------------------- settings

    def test_settings_json_survives_a_failed_write(self, tmp_path, monkeypatch, disk_full):
        """PRE-FIX: a valid store was reduced to ``{\\n `` — total loss."""
        from core.config import ConfigManager

        cfg = tmp_path / "config"
        cfg.mkdir()
        manager = ConfigManager(config_dir=str(cfg))
        assert manager.set_setting("theme", "high-contrast") is True
        assert manager.set_setting("sound", True) is True
        path = Path(manager.settings_file)
        before = path.read_bytes()
        assert json.loads(before) == {"theme": "high-contrast", "sound": True}

        # The in-memory value changes, the DISK must not be corrupted.
        manager._settings["theme"] = "arcade"
        with disk_full():
            assert manager.save_settings() is False

        assert path.read_bytes() == before
        assert json.loads(path.read_bytes()) == {"theme": "high-contrast",
                                                 "sound": True}
        assert not list(cfg.glob(".settings.json*"))

    def test_defaults_file_survives_a_failed_write(self, tmp_path, disk_full):
        from core.config import ConfigManager

        cfg = tmp_path / "config"
        cfg.mkdir()
        manager = ConfigManager(config_dir=str(cfg))
        assert manager.set_defaults(duration=30, num_threads=4) is True
        path = Path(manager.defaults_file)
        before = path.read_bytes()

        manager._defaults.duration = 99
        with disk_full():
            assert manager.save_defaults() is False
        assert path.read_bytes() == before

    def test_profiles_file_survives_a_failed_write(self, tmp_path, disk_full):
        from core.config import ConfigManager

        cfg = tmp_path / "config"
        cfg.mkdir()
        manager = ConfigManager(config_dir=str(cfg))
        assert manager.create_profile("steady", duration=15) is True
        path = Path(manager.profiles_file)
        before = path.read_bytes()

        manager._profiles["burst"] = manager._profiles["steady"]
        with disk_full():
            assert manager.save_profiles() is False
        assert path.read_bytes() == before

    # ---------------------------------------------------------- exports

    @pytest.mark.parametrize("fmt", ["csv", "json", "xml", "yaml"])
    def test_export_format_is_not_truncated_by_a_failed_rewrite(
        self, export_dir, fmt, disk_full
    ):
        records = [{
            "ops_per_second": 1_000_000.0, "timestamp": "2026-01-01 00:00:00",
            "total_operations": 1_000_000, "duration_seconds": 1.0,
            "num_threads": 1,
            "system": {"platform": "linux", "processor_model": "Test CPU",
                       "processor_frequency": "3.4GHz"},
        }]
        path = Path(exporters.export_results(records, fmt, "unit_test"))
        before = path.read_bytes()
        assert before, "the first export wrote nothing"

        with disk_full(), pytest.raises(OSError):
            exporters.export_results(records * 3, fmt, "unit_test2")

        assert path.read_bytes() == before
        assert not list(export_dir.glob(".unit_test2*"))

    # ------------------------------------------------- the primitive itself

    def test_atomic_open_replaces_the_destination(self, tmp_path):
        target = tmp_path / "data.json"
        target.write_text("OLD", encoding="utf-8")
        with atomic_open(str(target), "w", encoding="utf-8") as fh:
            fh.write("NEW")
        assert target.read_text(encoding="utf-8") == "NEW"
        assert list(tmp_path.iterdir()) == [target], "a temp file was left behind"

    def test_atomic_open_removes_the_temp_when_the_body_raises(self, tmp_path):
        target = tmp_path / "data.json"
        target.write_text("OLD", encoding="utf-8")
        with pytest.raises(RuntimeError):
            with atomic_open(str(target), "w", encoding="utf-8") as fh:
                fh.write("PARTIAL")
                raise RuntimeError("crash mid-write")
        assert target.read_text(encoding="utf-8") == "OLD"
        assert list(tmp_path.iterdir()) == [target]

    def test_atomic_open_creates_a_missing_destination(self, tmp_path):
        target = tmp_path / "nested" / "deep" / "data.json"
        with atomic_open(str(target), "w", encoding="utf-8") as fh:
            fh.write("FRESH")
        assert target.read_text(encoding="utf-8") == "FRESH"

    def test_atomic_open_temp_is_never_visible_as_a_result_file(self, tmp_path):
        """Readers filter on ``.endswith(".json")``; a temp must never match."""
        target = tmp_path / "results_20260101_000000_1_000001.json"
        with atomic_open(str(target), "w", encoding="utf-8") as fh:
            fh.write("{}")
            names = [p.name for p in tmp_path.iterdir()]
        assert not any(n.endswith(".json") for n in names), names
        assert target.read_text(encoding="utf-8") == "{}"

    def test_fsync_enospc_is_not_swallowed(self, tmp_path, disk_full):
        """A full disk must fail the write, not be waved through."""
        target = tmp_path / "data.json"
        with disk_full(), pytest.raises(OSError) as excinfo:
            with atomic_open(str(target), "w", encoding="utf-8") as fh:
                fh.write("payload")
        assert excinfo.value.errno == 28
        assert not target.exists()

    def test_unsupported_fsync_errnos_are_tolerated(self, tmp_path, monkeypatch):
        """ENOSYS/EINVAL mean "this fs cannot fsync", not "data was lost"."""
        import errno as _errno

        real_fsync = os.fsync
        monkeypatch.setattr(os, "fsync",
                            lambda fd: (_ for _ in ()).throw(
                                OSError(_errno.EINVAL, "Invalid argument")))
        target = tmp_path / "data.json"
        with atomic_open(str(target), "w", encoding="utf-8") as fh:
            fh.write("payload")
        monkeypatch.setattr(os, "fsync", real_fsync)
        assert target.read_text(encoding="utf-8") == "payload"


# ============================================================================
# D-20 — same-second saves must all survive
# ============================================================================


class TestD20SameSecondUniqueness:
    """PRE-FIX: two saves in one second produced ONE file (the last won)."""

    def test_two_same_second_saves_both_survive(self, corpus_dir, frozen_clock):
        first = bm.save_benchmark_results({"total_ops": 1_000_000}, 1.0, 1)
        second = bm.save_benchmark_results({"total_ops": 2_000_000}, 1.0, 1)

        assert first["file_path"] != second["file_path"]
        assert len(list(corpus_dir.iterdir())) == 2
        values = sorted(
            json.loads(p.read_text(encoding="utf-8"))["total_operations"]
            for p in corpus_dir.iterdir()
        )
        assert values == [1_000_000, 2_000_000]

    def test_three_same_second_saves_all_survive(self, corpus_dir, frozen_clock):
        for ops in (1_000_000, 2_000_000, 3_000_000):
            bm.save_benchmark_results({"total_ops": ops}, 1.0, 1)
        files = sorted(corpus_dir.iterdir())
        assert len(files) == 3
        values = sorted(
            json.loads(p.read_text(encoding="utf-8"))["total_operations"]
            for p in files
        )
        assert values == [1_000_000, 2_000_000, 3_000_000]

    def test_filenames_still_sort_chronologically(self, corpus_dir, frozen_clock):
        """The timestamp prefix stays fixed-width and first."""
        for _ in range(3):
            bm.save_benchmark_results({"total_ops": 1}, 1.0, 1)
        names = sorted(p.name for p in corpus_dir.iterdir())
        assert all(n.startswith("results_20261206_133000_") for n in names), names
        assert names == sorted(names)

    def test_filenames_still_end_with_json_so_readers_are_unaffected(
        self, corpus_dir, frozen_clock
    ):
        for _ in range(2):
            bm.save_benchmark_results({"total_ops": 1}, 1.0, 1)
        for path in corpus_dir.iterdir():
            assert path.name.endswith(".json")

    def test_legacy_and_new_filenames_interleave_correctly(self, corpus_dir,
                                                           frozen_clock):
        """The 4056 existing ``results_<ts>.json`` files must keep sorting."""
        legacy = corpus_dir / "results_20261206_132959.json"
        legacy.write_text(json.dumps({"total_operations": 0}), encoding="utf-8")
        bm.save_benchmark_results({"total_ops": 1}, 1.0, 1)
        bm.save_benchmark_results({"total_ops": 2}, 1.0, 1)
        names = sorted(p.name for p in corpus_dir.iterdir())
        assert names[0] == "results_20261206_132959.json", names

    def test_both_schemas_load_from_a_mixed_directory(self, corpus_dir,
                                                      frozen_clock):
        """NEW records must parse through the typed contract like old ones."""
        legacy = corpus_dir / "results_20260101_000000.json"
        legacy.write_text(json.dumps({
            "timestamp": "2026-01-01 00:00:00", "duration_seconds": 15.0,
            "total_operations": 100, "ops_per_second": 100.0, "num_threads": 1,
            "system": {"platform": "linux", "processor_model": "Legacy CPU",
                       "processor_frequency": "3.0GHz"},
            "file_path": str(legacy),
        }), encoding="utf-8")
        record = bm.save_benchmark_results({"total_ops": 500}, 1.0, 1)

        loaded = {r.file_path: r for r in results.load_results()}
        assert len(loaded) == 2
        assert any(r.schema_version == 1 for r in loaded.values())
        assert any(r.schema_version == 2 for r in loaded.values())
        assert record["file_path"] in loaded

    def test_an_existing_name_is_never_overwritten(self, corpus_dir, monkeypatch):
        """Defensive tail: even a pre-existing file at the candidate name."""
        moment = _FrozenDateTime.FIXED
        seq_before = bm._result_filename_seq
        # Predict the name the next save will take, then occupy it.
        predicted = bm._next_result_filename(str(corpus_dir), moment)
        assert bm._result_filename_seq == seq_before + 1, "helper mutates the counter"
        Path(predicted).write_text("PRE-EXISTING", encoding="utf-8")

        produced = bm._next_result_filename(str(corpus_dir), moment)
        assert produced != predicted
        assert Path(predicted).read_text(encoding="utf-8") == "PRE-EXISTING"
        assert not Path(produced).exists()

    def test_concurrent_saves_from_threads_all_survive(self, corpus_dir,
                                                       frozen_clock, tmp_path):
        """The counter is lock-guarded: parallel saves cannot collide."""
        import threading

        produced: list[str] = []
        lock = threading.Lock()

        def worker(index: int):
            record = bm.save_benchmark_results({"total_ops": index}, 1.0, 1)
            with lock:
                produced.append(record["file_path"])

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert len(set(produced)) == 8
        assert len(list(corpus_dir.iterdir())) == 8


# ============================================================================
# corpus protection — the 4056 real files must survive this chunk untouched
# ============================================================================


class TestCorpusProtection:
    """Requirement 3: no rewrite, no migration, no truncation, no deletion."""

    def test_the_real_corpus_is_still_there_and_loads(self):
        corpus = Path(REAL_CORPUS)
        assert corpus.is_dir()
        names = [n for n in os.listdir(corpus) if n.endswith(".json")]
        assert len(names) >= 4056, f"the corpus shrank to {len(names)} files"
        # Sampled, not exhaustive: reading 4056 files per run is needless.
        sample = sorted(names)[:25] + sorted(names)[-25:]
        for name in sample:
            path = corpus / name
            assert path.stat().st_size > 0, f"{name} is zero bytes"
            assert _parses(path), f"{name} does not parse"

    def test_reading_the_corpus_never_rewrites_it(self, monkeypatch):
        corpus = Path(REAL_CORPUS)
        before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns)
                  for p in corpus.iterdir() if p.is_file()}
        results.load_results()
        results.ResultIndex().refresh()
        bm._get_all_valid_scores()
        after = {p.name: (p.stat().st_size, p.stat().st_mtime_ns)
                 for p in corpus.iterdir() if p.is_file()}
        assert before == after, "a read path mutated the corpus"

    def test_this_module_writes_nothing_into_the_real_corpus(self, corpus_dir):
        """The fixtures above repoint BENCHMARK_DIR; prove they did."""
        assert os.path.realpath(bm.BENCHMARK_DIR) != os.path.realpath(REAL_CORPUS)
        assert os.path.realpath(results.BENCHMARK_DIR) != os.path.realpath(REAL_CORPUS)
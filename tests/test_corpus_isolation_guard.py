"""FIX-CORPUS-ISOLATION — guard tests for the corpus write-redirect.

QA-FINAL-GATE (2026-12-06) found the suite writing 48 synthetic v2 records
into the user's ``benchmark_results/`` corpus. These tests prove the two
closure layers BITE — they are not comments:

1. PREVENTION (``core.benchmark`` write-redirect guard, installed by the
   ``corpus_write_guard`` session fixture in conftest): an unpatched
   ``save_benchmark_results`` / ``execute_single_benchmark_run`` /
   ``cleanup_invalid_scores`` call lands in the SANDBOX, never in the real
   corpus — even when a test patches ``BENCHMARK_DIR`` AT the real corpus.
   Tests that repoint ``BENCHMARK_DIR`` at their OWN directory keep it
   (negative control: the suite's corpus fixtures must survive the guard).
2. DETECTION (``guard_real_corpus`` autouse fixture): the corpus snapshot
   diff catches added/deleted/modified files and created directories —
   proved here against synthetic pollution in throwaway directories, so the
   detector itself is tested without ever polluting the real corpus.

Side-effect removals pinned here: ``_get_all_valid_scores`` no longer
``makedirs``es a missing corpus, and ``ResultsComparator`` no longer creates
its data dir (both were write paths into the corpus from read-only calls).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import core.benchmark as bm
from conftest import REAL_CORPUS, _corpus_diff, _corpus_snapshot


def _sandbox_dir() -> Path:
    """The guard's redirect directory (installed by the session fixture)."""
    assert bm._write_guard is not None, (
        "the corpus write guard is not installed — the conftest session "
        "fixture corpus_write_guard did not run"
    )
    return Path(bm._write_guard[1])


class TestGuardWiring:
    """Layer 1: the guard is active and intercepts every corpus mutation."""

    def test_guard_is_installed_for_every_test(self):
        guarded, redirect = bm._write_guard
        assert guarded == os.path.realpath(str(REAL_CORPUS))
        assert Path(redirect).is_dir()

    def test_unpatched_save_lands_in_the_sandbox_not_the_corpus(self):
        before = _corpus_snapshot(REAL_CORPUS)
        result = bm.save_benchmark_results({"total_ops": 1_000_000}, 1.0, 1)
        written = Path(result["file_path"])
        assert written.parent == _sandbox_dir()
        assert not written.is_relative_to(REAL_CORPUS)
        assert written.is_file()
        # The autouse guard re-verifies this after the test; assert it here
        # too so this file proves the property on its own.
        assert _corpus_snapshot(REAL_CORPUS) == before

    def test_unpatched_full_run_lands_in_the_sandbox(self):
        """The UI worker path (execute_single_benchmark_run -> save) too.

        Warmup is shortened for speed only — the same pattern the
        ``isolated`` fixture in test_benchmark_math.py uses; the guard does
        not depend on the run's timing.
        """
        before = _corpus_snapshot(REAL_CORPUS)
        saved_warmup = bm.WARMUP_DURATION
        bm.WARMUP_DURATION = 0.2
        try:
            result = bm.execute_single_benchmark_run(duration=0.2, num_threads=1)
        finally:
            bm.WARMUP_DURATION = saved_warmup
        written = Path(result["file_path"])
        assert written.parent == _sandbox_dir()
        assert not written.is_relative_to(REAL_CORPUS)
        assert _corpus_snapshot(REAL_CORPUS) == before

    def test_cleanup_invalid_scores_cannot_delete_real_corpus_files(self):
        """cleanup DELETES — under the guard it only ever deletes sandbox files.

        FIX-D24(a): the sentinel carries the ``results_`` prefix because
        cleanup now deletes ONLY ``results_*.json``. The guard's job is
        unchanged — it decides WHERE cleanup may act, not WHICH files it spares.
        """
        before = _corpus_snapshot(REAL_CORPUS)
        sentinel = _sandbox_dir() / "results_sentinel_invalid.json"
        sentinel.write_text("{ not json", encoding="utf-8")
        deleted = bm.cleanup_invalid_scores()
        assert "results_sentinel_invalid.json" in deleted
        assert not sentinel.exists()
        # cleanup resolved to the sandbox, not the corpus: the real corpus
        # snapshot is identical (the autouse guard re-checks after the test —
        # belt and braces).
        assert _corpus_snapshot(REAL_CORPUS) == before

    def test_guard_beats_a_patch_that_points_at_the_real_corpus(self, monkeypatch):
        """The strongest case: even an explicit patch AT the corpus is intercepted."""
        monkeypatch.setattr(bm, "BENCHMARK_DIR", str(REAL_CORPUS))
        result = bm.save_benchmark_results({"total_ops": 1}, 1.0, 1)
        written = Path(result["file_path"])
        assert written.parent == _sandbox_dir()
        assert not written.is_relative_to(REAL_CORPUS)

    def test_repointed_benchmark_dir_keeps_its_own_target(self, tmp_path, monkeypatch):
        """Negative control: the suite's corpus fixtures must survive the guard.

        Every corpus-building fixture (nested_results_corpus,
        mixed_version_corpus, isolated, ...) repoints BENCHMARK_DIR at a tmp
        directory and writes there. The guard only intercepts writes that
        resolve to the REAL corpus — these keep their target.
        """
        mine = tmp_path / "my_corpus"
        mine.mkdir()
        monkeypatch.setattr(bm, "BENCHMARK_DIR", str(mine))
        result = bm.save_benchmark_results({"total_ops": 42}, 1.0, 1)
        assert Path(result["file_path"]).parent == mine
        assert len(list(mine.glob("*.json"))) == 1

    def test_read_path_never_creates_the_corpus_directory(self, tmp_path, monkeypatch):
        """_get_all_valid_scores used to makedirs() a missing corpus — a write
        side effect on a READ path. A missing directory must stay missing."""
        missing = tmp_path / "no_such_corpus"
        monkeypatch.setattr(bm, "BENCHMARK_DIR", str(missing))
        saved_cache = dict(bm._cache)
        bm._cache.clear()
        try:
            scores = bm._get_all_valid_scores()
        finally:
            bm._cache.clear()
            bm._cache.update(saved_cache)
        assert scores == []
        assert not missing.exists(), "the read path created the corpus directory"

    def test_comparator_never_creates_its_data_dir(self, tmp_path):
        """ResultsComparator.__init__ used to makedirs() its data_dir — with
        the CWD-relative default that was a corpus write from a read-only call."""
        from core.comparator import ResultsComparator

        target = tmp_path / "comparator_corpus"
        comparator = ResultsComparator(data_dir=str(target))
        assert not target.exists(), "the comparator created its data dir"
        assert comparator.get_available_results() == []


class TestSnapshotDetector:
    """Layer 2: the per-test corpus guard's detector catches real pollution.

    Proved against throwaway directories (never the real corpus): the
    autouse fixture fails a test when its corpus snapshot changes, so the
    detector logic is what makes that failure meaningful.
    """

    @staticmethod
    def _make_corpus(tmp_path: Path, names: list[str]) -> Path:
        directory = tmp_path / "corpus"
        directory.mkdir()
        for name in names:
            (directory / name).write_text('{"ops_per_second": 1.0}', encoding="utf-8")
        return directory

    def test_unchanged_corpus_compares_equal(self, tmp_path):
        directory = self._make_corpus(tmp_path, ["a.json", "b.json"])
        assert _corpus_snapshot(directory) == _corpus_snapshot(directory)
        assert _corpus_diff(_corpus_snapshot(directory),
                            _corpus_snapshot(directory)) == ""

    def test_detector_catches_an_added_file(self, tmp_path):
        directory = self._make_corpus(tmp_path, ["a.json"])
        before = _corpus_snapshot(directory)
        (directory / "synthetic_v2.json").write_text('{"schema_version": 2}', encoding="utf-8")
        diff = _corpus_diff(before, _corpus_snapshot(directory))
        assert "ADDED" in diff and "synthetic_v2.json" in diff

    def test_detector_catches_a_deleted_file(self, tmp_path):
        directory = self._make_corpus(tmp_path, ["a.json", "b.json"])
        before = _corpus_snapshot(directory)
        (directory / "a.json").unlink()
        diff = _corpus_diff(before, _corpus_snapshot(directory))
        assert "DELETED" in diff and "a.json" in diff

    def test_detector_catches_an_inplace_modification(self, tmp_path):
        directory = self._make_corpus(tmp_path, ["a.json"])
        before = _corpus_snapshot(directory)
        (directory / "a.json").write_text('{"ops_per_second": 999.0}', encoding="utf-8")
        diff = _corpus_diff(before, _corpus_snapshot(directory))
        assert "MODIFIED" in diff and "a.json" in diff

    def test_detector_catches_a_created_directory(self, tmp_path):
        """A corpus that does not exist must STAY non-existent: directory
        creation by a read path was one of the pollution vectors."""
        missing = tmp_path / "absent_corpus"
        before = _corpus_snapshot(missing)
        assert before["exists"] is False
        missing.mkdir()
        after = _corpus_snapshot(missing)
        assert after["exists"] is True
        assert "existence" in _corpus_diff(before, after)
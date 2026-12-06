"""ERROR-HANDLING defect batch — D-05, D-06, D-24 (round-2 hunt).

THEME: a failure reported to the user as something else, or a crash that lands
after the app has already made a promise.

Every defect here was REPRODUCED before it was fixed, against a temp corpus
(``work/scratch/errorhandling/probe_before.log``). Each test below is written
to FAIL on the pre-fix tree — the "teeth" note on each class records exactly
what the old code did and how this test detects it.

CORPUS PROTECTION: no test here writes ``benchmark_results/``. The suite's
session guard (``tests/conftest.py``) additionally redirects any mutation that
still resolves to the real corpus, and the autouse snapshot detector fails a
test if the corpus changed at all.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

import core.benchmark as benchmark
import core.results as results
from conftest import pause_until, pilot_app, wowfactor_app
from factories import make_result_dict


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

VALID_CPU = "ERROR-HANDLING TEST CPU"


def _valid_record(**overrides) -> dict:
    base = dict(
        processor_model=VALID_CPU,
        platform="linux",
        ops_per_second=1_000_000.0,
        timestamp="2026-01-01 10:00:00",
        file_path="benchmark_results/results_probe.json",
    )
    base.update(overrides)
    return make_result_dict(**base)


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    """A TEMP corpus with one valid record, repointed at BOTH core readers.

    ``results._INDEXES`` is cleared so a previous test's memoised index for a
    different directory cannot leak into this one.
    """
    target = tmp_path / "benchmark_results"
    target.mkdir()
    (target / "results_valid.json").write_text(
        json.dumps(_valid_record()), encoding="utf-8"
    )
    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    results._INDEXES.clear()
    yield target
    results._INDEXES.clear()


def _write_non_utf8(directory: Path, name: str) -> Path:
    """A file that is genuinely NOT decodable as UTF-8 (not merely bad JSON)."""
    path = directory / name
    path.write_bytes(b'{"ops_per_second": 1.0, "blob": "\xff\xfe\x00"}')
    return path


def _write_unreadable(directory: Path, name: str) -> Path:
    """A file ``open()`` rejects with PermissionError (mode 000)."""
    path = directory / name
    path.write_text(json.dumps(_valid_record()), encoding="utf-8")
    os.chmod(path, 0)
    return path


def _restore(path: Path) -> None:
    if path.exists():
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


# ===========================================================================
# D-06 — divergent corpus readers
# ===========================================================================
class TestD06ReaderAgreement:
    """ONE error contract for every corpus reader.

    TEETH: pre-fix, ``core.benchmark._get_all_valid_scores`` caught only
    ``(json.JSONDecodeError, KeyError)``. ``UnicodeDecodeError`` IS a
    ``ValueError`` but is NOT a ``JSONDecodeError``, and ``PermissionError`` is
    neither — so both escaped to the UI thread. Reproduced:
    ``probe_before.log`` P1 (UnicodeDecodeError) and P2 (PermissionError), and
    P3 showed ``ResultIndex`` surviving the SAME corpus while
    ``_get_all_valid_scores`` died on it.
    """

    def test_non_utf8_file_does_not_crash_the_reader(self, corpus):
        _write_non_utf8(corpus, "results_binary.json")
        scores = benchmark._get_all_valid_scores()  # must NOT raise
        assert len(scores) == 1, "the valid record still loads"

    def test_mode_zero_file_does_not_crash_the_reader(self, corpus):
        locked = _write_unreadable(corpus, "results_locked.json")
        try:
            scores = benchmark._get_all_valid_scores()  # must NOT raise
            assert len(scores) == 1
        finally:
            _restore(locked)

    def test_both_readers_agree_on_the_same_corpus(self, corpus):
        """The defect was DIVERGENCE: one reader survived, the other died."""
        _write_non_utf8(corpus, "results_binary.json")
        locked = _write_unreadable(corpus, "results_locked.json")
        try:
            index = results.get_index(str(corpus))
            index.refresh()
            counts = index.counts()

            scores = benchmark._get_all_valid_scores()

            # Same corpus, same outcome: both classify 2 files as unreadable
            # and neither raises.
            assert counts.corrupt == 2, counts
            assert counts.valid == 1, counts
            assert len(scores) == 1, scores
        finally:
            _restore(locked)

    def test_cleanup_survives_an_unreadable_corpus(self, corpus):
        """The delete path must never raise AFTER the count was shown."""
        _write_non_utf8(corpus, "results_binary.json")
        locked = _write_unreadable(corpus, "results_locked.json")
        try:
            report = benchmark.cleanup_invalid_scores_report()
            assert "results_binary.json" in report.deleted
            assert "results_locked.json" in report.deleted
            assert not report.failed
        finally:
            _restore(locked)

    def test_read_result_file_is_the_single_contract(self):
        """The exported tuple is what every reader is measured against.

        FIX-R3-05 widened this tuple. It used to be ``(OSError, ValueError)``,
        which did not cover everything ``json.loads`` can raise: a corpus file
        of 100,000 nested arrays makes it raise ``RecursionError`` (a
        ``RuntimeError``), which escaped the reader AND ``scan_results``, losing
        the whole corpus load over one pathological file. ``MemoryError`` had
        the same escape. The assertion below now pins the WIDENED contract and
        the reason each class is in it.
        """
        assert results.CORPUS_READ_ERRORS == (
            OSError, ValueError, RecursionError, MemoryError,
        )
        # UnicodeDecodeError and PermissionError are both inside it.
        assert issubclass(UnicodeDecodeError, ValueError)
        assert issubclass(PermissionError, OSError)
        # FIX-R3-05: the two classes that used to escape it.
        assert issubclass(RecursionError, RuntimeError)
        assert not issubclass(RecursionError, (OSError, ValueError))
        assert not issubclass(MemoryError, (OSError, ValueError))

    def test_pathological_corpus_file_does_not_abort_the_scan(self, corpus):
        """FIX-R3-05: one deeply-nested file must not lose the whole corpus.

        TEETH: reproduced pre-fix — ``scan_results`` raised
        ``RecursionError: Stack overflow (used 8152 kB)`` and returned NOTHING,
        so a single hand-placed file blanked Insights entirely.
        """
        (corpus / "results_deep.json").write_text(
            "[" * 100_000 + "]" * 100_000, encoding="utf-8"
        )
        (corpus / "results_ok.json").write_text(
            json.dumps(_valid_record(processor_model="SURVIVOR CPU")),
            encoding="utf-8",
        )

        payload, error = results.read_result_file(
            str(corpus / "results_deep.json"))
        assert payload is None
        assert error == results.CORPUS_READ_ERROR_UNPARSEABLE

        scores, problems = results.scan_results(str(corpus))
        # The fixture's own valid record plus the survivor: the pathological
        # file is skipped, NOT allowed to take the rest of the corpus with it.
        assert len(scores) == 2, scores
        reasons = dict(problems)
        assert reasons.get("results_deep.json") == "unparseable"

    async def test_compare_screen_survives_a_non_utf8_corpus_file(self, corpus):
        """``ChartsScreen.action_compare`` runs with NO worker at all, so a
        reader exception landed straight on the UI thread.

        TEETH: reproduced pre-fix — ``UnicodeDecodeError: 'utf-8' codec can't
        decode byte 0xff`` out of ``action_compare``.
        """
        from textual.widgets import Select

        from ui.screens.views.charts import CompareCPUScreen

        (corpus / "results_b.json").write_text(
            json.dumps(
                _valid_record(processor_model="SECOND TEST CPU",
                              timestamp="2026-01-02 10:00:00")
            ),
            encoding="utf-8",
        )
        _write_non_utf8(corpus, "results_binary.json")

        async with pilot_app(app=wowfactor_app()) as pilot:
            screen = CompareCPUScreen()
            pilot.app.push_screen(screen)
            await pause_until(pilot, lambda: bool(screen.available_cpus))
            screen.query_one("#first_cpu_select", Select).value = VALID_CPU
            screen.query_one("#second_cpu_select", Select).value = (
                "SECOND TEST CPU"
            )
            screen.action_compare()  # must NOT raise
            for _ in range(10):
                await pilot.pause()
            assert (corpus / "results_binary.json").exists(), (
                "a read path must never delete anything"
            )

    def test_read_result_file_returns_a_reason_never_raises(self, tmp_path):
        good = tmp_path / "results_ok.json"
        good.write_text(json.dumps({"a": 1}), encoding="utf-8")
        payload, error = results.read_result_file(str(good))
        assert error is None and payload == {"a": 1}

        binary = _write_non_utf8(tmp_path, "results_bin.json")
        payload, error = results.read_result_file(str(binary))
        assert payload is None and error == "not-utf8"

        broken = tmp_path / "results_bad.json"
        broken.write_text("{not json", encoding="utf-8")
        payload, error = results.read_result_file(str(broken))
        assert payload is None and error == "not-json"

        missing = results.read_result_file(str(tmp_path / "nope.json"))
        assert missing == (None, "unreadable")


# ===========================================================================
# D-24(a) — cleanup over-deletes unrelated user files
# ===========================================================================
class TestD24aUnrelatedFilesSurvive:
    """A destructive action must not destroy files it does not own.

    TEETH: pre-fix, ``cleanup_invalid_scores`` listed EVERY ``*.json`` in the
    corpus directory with no prefix filter. Reproduced: ``probe_before.log`` P4
    — ``my_important_notes.json`` was DELETED by cleanup.
    """

    def test_unrelated_json_survives_cleanup(self, corpus):
        unrelated = corpus / "my_important_notes.json"
        unrelated.write_text(
            json.dumps({"secret": "user data", "n": 42}), encoding="utf-8"
        )
        (corpus / "results_corrupt.json").write_text("{not json", encoding="utf-8")

        deleted = benchmark.cleanup_invalid_scores()

        assert unrelated.exists(), (
            "cleanup destroyed an unrelated user file — D-24(a)"
        )
        assert json.loads(unrelated.read_text(encoding="utf-8")) == {
            "secret": "user data", "n": 42
        }
        assert deleted == ["results_corrupt.json"]

    def test_unrelated_json_is_reported_as_spared_not_deleted(self, corpus):
        (corpus / "notes.json").write_text("{not json", encoding="utf-8")
        report = benchmark.cleanup_invalid_scores_report()
        assert report.deleted == []
        assert report.spared == ["notes.json"]
        assert (corpus / "notes.json").exists()

    def test_scoringly_named_file_survives(self, corpus):
        """``score_.json`` / ``benchmark.json`` are not result records either."""
        for name in ("score_.json", "benchmark.json", "results.json"):
            (corpus / name).write_text("{not json", encoding="utf-8")
        deleted = benchmark.cleanup_invalid_scores()
        assert deleted == []
        for name in ("score_.json", "benchmark.json", "results.json"):
            assert (corpus / name).exists(), f"{name} was destroyed"

    def test_is_result_file_name_is_the_single_filter(self):
        assert results.is_result_file_name("results_20260101_120000.json")
        assert results.is_result_file_name("results_20260101_120000_9_000001.json")
        assert not results.is_result_file_name("results.json")
        assert not results.is_result_file_name("notes.json")
        assert not results.is_result_file_name("results_notes.txt")


# ===========================================================================
# D-24(b) — counted N, deleted M
# ===========================================================================
class TestD24bCountEqualsAction:
    """The number shown to the user must equal the number acted on.

    TEETH: pre-fix, the modal counted through ``ResultIndex`` (which uses the
    strict ``parse_result`` contract) while cleanup used a PRESENCE-only check
    (``'ops_per_second' not in data``). A record with
    ``ops_per_second: "not a number"`` passes the presence check, so it was
    COUNTED but never DELETED. Reproduced: ``probe_before.log`` P5 —
    "Found 1", deleted 0.
    """

    def test_parse_result_rejected_record_is_deleted(self, corpus):
        """The exact divergence the hunt reported."""
        (corpus / "results_unparseable.json").write_text(
            json.dumps(_valid_record(ops_per_second="not a number")),
            encoding="utf-8",
        )
        index = results.get_index(str(corpus))
        index.refresh()
        counted = len(index.deletable_problems())

        report = benchmark.cleanup_invalid_scores_report()

        assert counted == 1, "ResultIndex must classify it invalid"
        assert report.counted == counted, (
            f"modal said {counted}, action acted on {report.counted}"
        )
        assert report.deleted == ["results_unparseable.json"]
        assert not (corpus / "results_unparseable.json").exists()

    def test_counted_is_zero_when_only_unrelated_files_are_bad(self, corpus):
        """``counted`` must stay 0 when the ONLY problem file is spared.

        A ``0`` sentinel would be indistinguishable from "unset" and the report
        would then claim the spared file was counted — the exact
        counted-!=-deleted lie D-24(b) exists to prevent.
        """
        (corpus / "foreign.json").write_text("{not json", encoding="utf-8")
        report = benchmark.cleanup_invalid_scores_report()
        assert report.counted == 0, report
        assert report.deleted == []
        assert report.spared == ["foreign.json"]

    def test_counted_equals_deleted_plus_failed_plus_spared(self, corpus):
        (corpus / "results_corrupt.json").write_text("{not json", encoding="utf-8")
        (corpus / "results_invalid.json").write_text(
            json.dumps({"ops_per_second": 5.0}), encoding="utf-8"
        )
        (corpus / "foreign.json").write_text("{not json", encoding="utf-8")

        report = benchmark.cleanup_invalid_scores_report()
        assert report.acted_on == (
            len(report.deleted) + len(report.failed) + len(report.spared)
        )
        assert report.counted == len(report.deleted) + len(report.failed)
        assert report.spared == ["foreign.json"]

    def test_deletable_problems_is_a_subset_of_problems(self, corpus):
        _write_non_utf8(corpus, "results_binary.json")
        (corpus / "foreign.json").write_text("{not json", encoding="utf-8")
        index = results.get_index(str(corpus))
        index.refresh()
        problems = index.problems()
        deletable = index.deletable_problems()
        assert len(problems) == 2
        assert len(deletable) == 1
        assert deletable[0].name == "results_binary.json"
        # The count the UI shows is derived from the same pass as the counts.
        counts = index.counts()
        assert counts.invalid + counts.corrupt == len(problems)


# ===========================================================================
# D-24(c) — the destructive action runs on the UI thread
# ===========================================================================
class TestD24cRunsOnAWorker:
    """A destructive scan of 4056 files must not freeze the TUI.

    TEETH: pre-fix, ``ConfirmModal._clear_invalid_scores`` called
    ``cleanup_invalid_scores()`` + ``get_index().refresh()`` INLINE. Reproduced:
    ``probe_before.log`` P6.
    """

    async def test_confirming_returns_before_the_scan_finishes(self, corpus):
        """The modal dismisses immediately; the worker does the deleting."""
        from ui.screens.confirmation import ConfirmModal

        for i in range(50):
            (corpus / f"results_corrupt_{i}.json").write_text(
                "{not json", encoding="utf-8"
            )

        async with pilot_app(app=wowfactor_app(), notifications=True) as pilot:
            pilot.app.push_screen(
                ConfirmModal(
                    title="T", body="B", action="CLEAR_INVALID", count=50
                )
            )
            modal = pilot.app.screen
            await pilot.pause()
            modal.action_confirm()
            # The modal is GONE before the worker can have finished — that is
            # the whole point of moving it off the UI thread.
            await pilot.pause()
            assert not isinstance(pilot.app.screen, ConfirmModal)
            await pause_until(
                pilot, lambda: not (corpus / "results_corrupt_0.json").exists()
            )
            assert not list(corpus.glob("results_corrupt_*.json"))

    async def test_cleanup_is_reported_through_notify(self, corpus):
        from textual.widgets._toast import Toast

        from ui.app import WowFactorTUI  # noqa: F401 (registry import side effect)
        from ui.screens.confirmation import ConfirmModal

        (corpus / "results_corrupt.json").write_text("{not json", encoding="utf-8")
        (corpus / "foreign.json").write_text("{not json", encoding="utf-8")

        async with pilot_app(app=wowfactor_app(), notifications=True) as pilot:
            pilot.app.push_screen(
                ConfirmModal(title="T", body="B", action="CLEAR_INVALID", count=1)
            )
            modal = pilot.app.screen
            await pilot.pause()
            modal.action_confirm()
            await pause_until(pilot, lambda: bool(_toasts(pilot)))
            messages = " ".join(str(t._notification.message) for t in _toasts(pilot))
            assert "Deleted 1 invalid file(s)" in messages
            # FIX-D24(a): the spared file is DISCLOSED, not silently ignored.
            assert "left untouched" in messages


def _toasts(pilot) -> list:
    from textual.widgets._toast import Toast

    return list(pilot.app.screen.query(Toast))


# ===========================================================================
# D-05 — a crash reported as the user's own stop
# ===========================================================================
class TestD05BatchCrashIsReportedAsAFailure:
    """D-05 was already fixed by 2eb6189; these tests PROVE it stays fixed.

    The task asked for proof rather than a re-fix. Pre-fix, the batch worker's
    ``except Exception`` posted ``BatchBenchmarkCompletion(..., interrupted=True)``,
    so the screen rendered "Stopped after 3/5 runs." — the user's own action —
    for a workload that had CRASHED.
    """

    def test_batch_completion_carries_a_failed_flag(self):
        from ui.messages import BatchBenchmarkCompletion

        message = BatchBenchmarkCompletion(
            [], 5, interrupted=False, failed=True, detail="RuntimeError: boom"
        )
        assert message.failed is True
        assert message.interrupted is False
        assert message.detail == "RuntimeError: boom"

    async def test_a_crashing_batch_renders_BATCH_FAILED_not_stopped(
        self, monkeypatch
    ):
        """Drive the real screen: run 3 of 5 raises -> ✘ BATCH FAILED."""
        from textual.widgets import Static

        from ui.screens.benchmark import BenchmarkScreen
        import ui.screens.benchmark as screen_module

        calls = {"n": 0}

        def exploding_run(duration, use_batch, num_threads, callback=None,
                          stop_event=None):
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("workload exploded")
            return _valid_record(
                ops_per_second=float(1_000_000 + calls["n"]),
                timestamp=f"2026-01-0{calls['n']} 10:00:00",
            )

        monkeypatch.setattr(
            screen_module, "execute_single_benchmark_run", exploding_run
        )

        async with pilot_app(app=wowfactor_app()) as pilot:
            screen = BenchmarkScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            screen._run_active = True
            screen._stop_event = None
            screen._batch_worker(5, 0.01, 1, 0)
            await pause_until(
                pilot,
                lambda: "BATCH FAILED" in str(
                    screen.query_one("#run_status", Static).content
                ),
            )
            status = str(screen.query_one("#run_status", Static).content)
            assert "✘ BATCH FAILED" in status, status
            assert "Stopped after" not in status, (
                "a CRASH was reported as the user's own stop — D-05"
            )
            assert "2 of 5" in status, status


# ===========================================================================
# Cross-cutting: the real corpus is never a target
# ===========================================================================
class TestCorpusProtection:
    def test_no_test_writes_the_real_corpus(self):
        """Belt and braces: the real corpus is untouched by this module."""
        real = Path(__file__).resolve().parent.parent / "benchmark_results"
        names = sorted(p.name for p in real.glob("*.json"))
        assert len(names) > 4000, "the real corpus must still be present"
        assert all(n.startswith("results_") for n in names), (
            "a non-results_ file appeared in the real corpus"
        )
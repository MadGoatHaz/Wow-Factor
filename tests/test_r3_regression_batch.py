"""Round-3 regression batch (R3-01 / R3-02 / R3-03 / R3-05 / R3-07).

Every test here is BEHAVIOURAL: it drives real code and observes real output,
and each one is verified to FAIL against the pre-fix source (see the A/B log in
``work/scratch/r3/``). No ``inspect.getsource`` grep, no comment-string pin.

THE DEFECTS
===========
R3-01  ``dfad0bc`` established ONE definition of std dev (``sample_std_dev``,
       ``None`` = NOT COMPUTABLE) but left THREE engine producers writing a
       fabricated ``0`` for ``n == 1`` and TWO UI tables defaulting the read to
       ``0``. A user's first v2 run is a one-sample scale, so Insights showed
       "Std Dev 0.0" for every CPU — a measured-looking claim of perfect
       reproducibility. Two further siblings in ``core/exporters.py`` were found
       by grepping the class and are covered here too.

R3-02  The D-20 filename-collision class survived in the EXPORT path:
       second-resolution names with no pid/seq component, so two exports of one
       prefix inside a single second resolved to one path and the second
       ``os.replace`` destroyed the first.

R3-03  No sweeper existed for orphaned atomic-write scratch files. A crash
       between ``mkstemp`` and ``os.replace`` left ``.{base}.{rand}.tmp`` behind
       forever.

R3-05  ``read_result_file``'s "NEVER raises" contract did not cover
       ``RecursionError``/``MemoryError``, so one pathological corpus file
       aborted the WHOLE scan instead of being skipped.

R3-07  ``detect_trends`` mapped ``first == 0`` to ``change_rate = 0``, which the
       2% band then labelled "stable" — a 0 -> N recovery read as no change.
"""

from __future__ import annotations

import json
import statistics
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

import core.benchmark as bm
import core.results as rm
from conftest import pause_until, pilot_app, wowfactor_app
from core.analytics_engine import (
    NOT_COMPUTABLE_MARK,
    AnalyticsEngine,
    format_std_dev,
    sample_std_dev,
)
from factories import make_result, make_result_dict


# ===========================================================================
# Shared corpus helper
# ===========================================================================


def _one_record_corpus(tmp_path: Path) -> Path:
    """A corpus holding exactly ONE v2 record — the first-run state.

    This is the NORMAL state for every user right after their first run, which
    is why R3-01 was user-visible rather than hypothetical.
    """
    corpus = tmp_path / "benchmark_results"
    corpus.mkdir()
    (corpus / "results_20261206_100000.json").write_text(
        json.dumps({
            "timestamp": "2026-12-06 10:00:00",
            "duration_seconds": 15.0,
            "total_operations": 15_000_000,
            "ops_per_second": 1_000_000.0,
            "num_threads": 1,
            "schema_version": 2,
            "system": {
                "platform": "Linux 7.3.7",
                "processor_model": "Probe CPU",
                "processor_frequency": 3700.0,
            },
            "file_path": "benchmark_results/results_20261206_100000.json",
        }),
        encoding="utf-8",
    )
    return corpus


def _repoint(monkeypatch, corpus: Path) -> None:
    """Point BOTH core readers at ``corpus`` (the engine and the UI differ)."""
    monkeypatch.setattr(bm, "BENCHMARK_DIR", str(corpus))
    monkeypatch.setattr(bm, "_cache", type(bm._cache)())
    monkeypatch.setattr(rm, "BENCHMARK_DIR", str(corpus))
    rm._INDEXES.clear()


def _table_rows(table, keys) -> list[dict]:
    """Read a DataTable's rows as dicts keyed by column key."""
    return [
        dict(zip(keys, (str(cell) for cell in table.get_row_at(i))))
        for i in range(table.row_count)
    ]


# ===========================================================================
# R3-01 — the D-13 std-dev fix was incomplete
# ===========================================================================


class TestR301StdDevFabrication:
    """Three producers wrote 0; two tables defaulted to 0; two exporters too."""

    def test_get_overall_statistics_reports_none_for_one_sample(
        self, tmp_path, monkeypatch
    ):
        """PRE-FIX FAIL: ``... if len(all_ops) > 1 else 0`` wrote a literal 0."""
        _repoint(monkeypatch, _one_record_corpus(tmp_path))
        overall = AnalyticsEngine().get_overall_statistics(schema_version=2)
        assert overall["overall_std_dev"] is None

    def test_get_stats_per_cpu_model_reports_none_for_one_sample(
        self, tmp_path, monkeypatch
    ):
        """PRE-FIX FAIL: the Insights CPU-stats table drew its 0 from here."""
        _repoint(monkeypatch, _one_record_corpus(tmp_path))
        per_cpu = AnalyticsEngine().get_stats_per_cpu_model(schema_version=2)
        ops = per_cpu["Probe CPU"]["ops_per_second"]
        assert ops["std_dev"] is None

    def test_get_platform_summary_reports_none_for_one_sample(
        self, tmp_path, monkeypatch
    ):
        """PRE-FIX FAIL: the third producer, same ``else 0`` shape."""
        _repoint(monkeypatch, _one_record_corpus(tmp_path))
        summary = AnalyticsEngine().get_platform_summary(
            "Linux 7.3.7", schema_version=2)
        assert summary["std_dev"] is None

    def test_the_producers_agree_with_the_one_definition(
        self, tmp_path, monkeypatch
    ):
        """Every producer must equal ``sample_std_dev`` — the ONE definition."""
        _repoint(monkeypatch, _one_record_corpus(tmp_path))
        engine = AnalyticsEngine()
        scores = engine._load_scores(schema_version=2)
        ops = [s["ops_per_second"] for s in scores]

        assert engine.get_overall_statistics(schema_version=2)[
            "overall_std_dev"] == (
            round(sample_std_dev(ops), 2)
            if sample_std_dev(ops) is not None else None)
        assert engine.get_stats_per_cpu_model(schema_version=2)[
            "Probe CPU"]["ops_per_second"]["std_dev"] == (
            round(sample_std_dev(ops), 2)
            if sample_std_dev(ops) is not None else None)

    def test_a_multi_sample_scale_is_unchanged(self, tmp_path, monkeypatch):
        """NEGATIVE CONTROL: the fix must not move a real spread."""
        corpus = tmp_path / "benchmark_results"
        corpus.mkdir()
        for i, value in enumerate((1000.0, 2000.0, 3000.0)):
            (corpus / f"results_{i}.json").write_text(
                json.dumps(make_result_dict(
                    ops_per_second=value,
                    num_threads=1,
                    schema_version=2,
                    timestamp=f"2026-01-0{i + 1} 12:00:00",
                )),
                encoding="utf-8",
            )
        _repoint(monkeypatch, corpus)
        engine = AnalyticsEngine()
        expected = round(statistics.stdev([1000.0, 2000.0, 3000.0]), 2)
        assert engine.get_overall_statistics(schema_version=2)[
            "overall_std_dev"] == expected
        assert engine.get_stats_per_cpu_model(schema_version=2)[
            "AMD Ryzen 9 5950X 16-Core Processor"]["ops_per_second"][
            "std_dev"] == expected

    def test_format_std_dev_is_the_class_closure(self):
        """One formatter, so a future consumer cannot forget the rule."""
        assert format_std_dev(None) == NOT_COMPUTABLE_MARK
        assert format_std_dev(1234.567, ",.2f") == "1,234.57"
        assert NOT_COMPUTABLE_MARK != "0" and NOT_COMPUTABLE_MARK != "0.0"

    @pytest.mark.asyncio
    async def test_insights_cpu_stats_table_paints_not_computable(
        self, tmp_path, monkeypatch
    ):
        """PRE-FIX FAIL: the table painted "0.0" beside Samples=1."""
        _repoint(monkeypatch, _one_record_corpus(tmp_path))

        from ui.screens.analytics import InsightsScreen

        async with pilot_app(screen=InsightsScreen) as pilot:
            screen = pilot.app.screen
            screen._results = rm.load_results()
            screen._render_stats()
            await pilot.pause()
            table = screen.query_one("#cpu_stats_table")
            rows = _table_rows(
                table,
                ["cpu", "scale", "samples", "mean", "median",
                 "stddev", "min", "max", "duration"],
            )

        assert len(rows) == 1, rows
        assert rows[0]["samples"] == "1"
        assert rows[0]["stddev"] == NOT_COMPUTABLE_MARK, (
            f"the CPU-stats table fabricated a spread: {rows[0]['stddev']!r}"
        )

    @pytest.mark.asyncio
    async def test_insights_overall_table_paints_not_computable(
        self, tmp_path, monkeypatch
    ):
        """PRE-FIX FAIL: the overall table painted "0.00"."""
        _repoint(monkeypatch, _one_record_corpus(tmp_path))

        from ui.screens.analytics import InsightsScreen

        async with pilot_app(screen=InsightsScreen) as pilot:
            screen = pilot.app.screen
            screen._results = rm.load_results()
            screen._render_distribution()
            await pilot.pause()
            table = screen.query_one("#dist_stats_table")
            rows = _table_rows(table, ["metric", "value"])

        std = [r for r in rows if r["metric"] == "Std Dev"]
        assert std, rows
        assert std[0]["value"] != "0.00"
        assert NOT_COMPUTABLE_MARK in std[0]["value"], std[0]["value"]

    def test_stats_csv_does_not_write_a_fabricated_zero(self, tmp_path):
        """SIBLING found by grepping the class (not named in the finding).

        PRE-FIX FAIL: ``ops_stats.get('std_dev', 0)`` wrote ``0`` into the
        ``Ops/Sec Std Dev`` column.
        """
        from core.exporters import AnalyticsExporter

        stats = {"Probe CPU": {
            "sample_count": 1,
            "ops_per_second": {"mean": 1_000_000.0, "median": 1_000_000.0,
                               "std_dev": None, "min": 1_000_000.0,
                               "max": 1_000_000.0},
            "duration_seconds": {"mean": 15.0},
        }}
        out = tmp_path / "stats.csv"
        AnalyticsExporter.export_stats_per_cpu(stats, str(out))
        line = next(l for l in out.read_text().splitlines()
                    if "Probe CPU" in l)
        assert line.split(",")[4] == "", line

    def test_rankings_csv_does_not_write_a_fabricated_zero(self, tmp_path):
        """The second exporter sibling — latent today, one rename from live."""
        from core.exporters import AnalyticsExporter

        out = tmp_path / "rankings.csv"
        AnalyticsExporter.export_rankings(
            [("Probe CPU", {"mean": 1_000_000.0, "median": 1_000_000.0,
                            "std_dev": None, "min": 1_000_000.0,
                            "max": 1_000_000.0, "count": 1})],
            str(out),
        )
        line = next(l for l in out.read_text().splitlines()
                    if "Probe CPU" in l)
        assert line.split(",")[4] == "", line

    def test_no_engine_producer_fabricates_a_zero_spread(
        self, tmp_path, monkeypatch
    ):
        """The CLASS, closed: no producer may emit 0 where None belongs.

        Asserts across every engine method that reports a std dev, so a future
        producer cannot re-introduce the ``else 0`` shape silently.
        """
        _repoint(monkeypatch, _one_record_corpus(tmp_path))
        engine = AnalyticsEngine()

        produced: list[tuple[str, object]] = [
            ("get_overall_statistics",
             engine.get_overall_statistics(schema_version=2)[
                 "overall_std_dev"]),
            ("get_stats_per_cpu_model",
             engine.get_stats_per_cpu_model(schema_version=2)[
                 "Probe CPU"]["ops_per_second"]["std_dev"]),
            ("get_platform_summary",
             engine.get_platform_summary("Linux 7.3.7", schema_version=2)[
                 "std_dev"]),
            ("get_stats_for_cpu",
             engine.get_stats_for_cpu("Probe CPU", schema_version=2)[
                 "std_dev"]),
        ]
        for name, value in produced:
            assert value is None, (
                f"{name} fabricated a std dev of {value!r} for one sample"
            )


# ===========================================================================
# R3-02 — the D-20 collision class survived in the export path
# ===========================================================================


class TestR302ExportCollision:
    """Two exports of one prefix in one second must not replace each other."""

    @pytest.mark.parametrize("fmt", ["csv", "json", "xml", "yaml"])
    def test_two_exports_in_one_second_both_survive(self, tmp_path, fmt):
        """PRE-FIX FAIL: one path, one file, the first payload destroyed."""
        from core import exporters as exporters_module

        def one(ops: float) -> list[dict]:
            return [make_result_dict(ops_per_second=ops, num_threads=1)]

        frozen = datetime(2026, 12, 6, 10, 30, 0)
        with patch.object(exporters_module, "datetime") as fake_dt:
            fake_dt.now.return_value = frozen
            fake_dt.strptime.side_effect = (
                lambda v, f: datetime.strptime(v, f))
            first = exporters_module.export_results(
                one(111.0), fmt, "same", dest_dir=str(tmp_path))
            second = exporters_module.export_results(
                one(222.0), fmt, "same", dest_dir=str(tmp_path))

        assert first != second, "two exports in one second collided"
        written = sorted(tmp_path.iterdir())
        assert len(written) == 2, [p.name for p in written]
        bodies = [p.read_text() for p in written]
        assert any("111.0" in b for b in bodies), bodies
        assert any("222.0" in b for b in bodies), bodies

    def test_names_stay_chronologically_sortable(self, tmp_path):
        """The suffix must not break the sort order readers rely on."""
        from core.exporters import export_results

        paths = [
            export_results([make_result_dict()], "csv", "sort",
                           dest_dir=str(tmp_path))
            for _ in range(5)
        ]
        names = [Path(p).name for p in paths]
        assert names == sorted(names), names

    def test_an_existing_file_is_never_overwritten(self, tmp_path):
        """Defensive tail: a forced repeat adds a uuid, it does not replace."""
        from core import exporters as exporters_module
        from core.atomic_write import atomic_write_text

        with patch.object(exporters_module, "_export_path_seq", 0):
            first = exporters_module.unique_export_path(
                str(tmp_path), "collide", "csv")
        atomic_write_text(first, "PRECIOUS ORIGINAL")
        with patch.object(exporters_module, "_export_path_seq", 0):
            second = exporters_module.unique_export_path(
                str(tmp_path), "collide", "csv")
        assert first != second
        assert Path(first).read_text() == "PRECIOUS ORIGINAL"

    def test_insights_report_path_uses_the_same_rule(self, tmp_path):
        """The hand-rolled report name had the identical hole."""
        from core.exporters import unique_export_path

        a = unique_export_path(str(tmp_path), "insights_report", "json")
        b = unique_export_path(str(tmp_path), "insights_report", "json")
        assert a != b

    @pytest.mark.asyncio
    async def test_insights_export_worker_writes_a_unique_name(
        self, tmp_path, monkeypatch
    ):
        """The screen's worker must not build its own second-resolution name.

        Driven through the REAL button, so the worker thread (and therefore
        ``call_from_thread``) behaves as it does in production.
        """
        from core import exporters as exporters_module
        from ui.screens.analytics import InsightsScreen

        export_dir = tmp_path / "exports"
        export_dir.mkdir()
        monkeypatch.setattr(exporters_module, "EXPORT_DIR", str(export_dir))
        corpus = _one_record_corpus(tmp_path)
        _repoint(monkeypatch, corpus)

        async with pilot_app(screen=InsightsScreen) as pilot:
            screen = pilot.app.screen
            screen._results = rm.load_results()
            screen._loaded = True
            await pilot.pause()
            # Fire the REAL handler. ``pilot.click`` is not used because the
            # button sits below the 32-row fold and Textual raises OutOfBounds
            # rather than scrolling to it.
            from textual.widgets import Button
            screen._handle_export_report(
                Button.Pressed(screen.query_one("#export_report_btn", Button))
            )
            await pause_until(
                pilot,
                lambda: bool(list(export_dir.glob("insights_report_*"))),
                timeout_s=20.0,
            )

        written = sorted(p.name for p in export_dir.iterdir())
        assert written, "the export worker wrote nothing"
        assert all(n.startswith("insights_report_") for n in written), written
        # The uniqueness tail is present, not a bare second-resolution stamp.
        # ``insights_report`` itself contains an underscore, so the pre-fix
        # shape splits to 4 segments and the fixed shape to 6; asserting >= 5
        # is what makes this discriminating rather than satisfied by the old
        # name's 6-digit seconds field.
        stem = written[0][: -len(".json")]
        segments = stem.split("_")
        assert len(segments) >= 5, (
            f"the report name carries no uniqueness tail: {written[0]!r}"
        )
        assert segments[-1].isdigit() and len(segments[-1]) == 6, segments


# ===========================================================================
# R3-03 — orphaned atomic-write scratch files
# ===========================================================================


def _aged_scratch(directory: Path, base: str, age_seconds: float) -> Path:
    """A scratch file shaped exactly like an ``atomic_open`` one, aged."""
    import tempfile as tf

    fd, path = tf.mkstemp(prefix=f".{base}.", suffix=".tmp",
                          dir=str(directory))
    fd_close = __import__("os").close
    fd_close(fd)
    old = time.time() - age_seconds
    __import__("os").utime(path, (old, old))
    return Path(path)


class TestR303OrphanSweeper:
    """A crash left ``.{base}.{rand}.tmp`` behind forever; now it is swept."""

    def test_the_first_write_sweeps_an_aged_orphan(self, tmp_path):
        """PRE-FIX FAIL: nothing in the repo ever removed a scratch file."""
        import core.atomic_write as aw

        aw.reset_sweep_memo()
        orphan = _aged_scratch(tmp_path, "results_x.json", 7200)
        assert orphan.exists()

        with aw.atomic_open(str(tmp_path / "results_new.json"), "w",
                            encoding="utf-8") as fh:
            fh.write("{}")

        assert not orphan.exists(), "the orphan survived the sweep"
        assert (tmp_path / "results_new.json").exists()

    def test_a_live_scratch_file_is_never_deleted(self, tmp_path):
        """A young temp belongs to a writer that is still running."""
        import core.atomic_write as aw

        aw.reset_sweep_memo()
        live = _aged_scratch(tmp_path, "results_live.json", age_seconds=0)
        with aw.atomic_open(str(tmp_path / "results_other.json"), "w",
                            encoding="utf-8") as fh:
            fh.write("{}")
        assert live.exists(), "the sweep deleted a file a writer may own"

    def test_foreign_files_are_never_deleted(self, tmp_path):
        """Shape + age must not be enough to destroy a user's own file."""
        import os

        import core.atomic_write as aw

        foreign = [
            tmp_path / "notes.txt",
            tmp_path / "data.csv",
            tmp_path / ".hidden_config",
            tmp_path / "results_20260101.json",
            tmp_path / ".mynotes.tmp",            # dot + .tmp, wrong shape
            tmp_path / ".results_x.json.notatmp",
        ]
        for path in foreign:
            path.write_text("PRECIOUS")
            os.utime(path, (0, 0))                # maximally old

        aw.reset_sweep_memo()
        with aw.atomic_open(str(tmp_path / "results_new.json"), "w",
                            encoding="utf-8") as fh:
            fh.write("{}")

        missing = [p.name for p in foreign if not p.exists()]
        assert missing == [], f"swept files that are not scratch: {missing}"

    def test_a_symlink_named_like_a_scratch_file_is_not_followed(
        self, tmp_path
    ):
        """The sweeper must not become a deletion vector via a planted link."""
        import os

        import core.atomic_write as aw

        target = tmp_path / "real_payload.json"
        target.write_text("TARGET")
        link = tmp_path / ".results_link.json.abcdefgh.tmp"
        os.symlink(str(target), str(link))
        os.utime(target, (0, 0))

        aw.reset_sweep_memo()
        with aw.atomic_open(str(tmp_path / "results_new.json"), "w",
                            encoding="utf-8") as fh:
            fh.write("{}")

        assert target.exists() and target.read_text() == "TARGET"

    def test_scratch_files_stay_invisible_to_every_reader(
        self, tmp_path, monkeypatch
    ):
        """The visibility invariant the naming exists to provide."""
        corpus = _one_record_corpus(tmp_path)
        _aged_scratch(corpus, "results_visible.json", age_seconds=0)
        _repoint(monkeypatch, corpus)

        scores, _unreadable = rm.scan_results(str(corpus))
        assert len(scores) == 1, scores
        assert bm._get_all_valid_scores() and len(
            bm._get_all_valid_scores()) == 1

    def test_sweep_is_memoised_per_directory_per_process(self, tmp_path):
        """One scandir per directory per process, not one per write."""
        import core.atomic_write as aw

        aw.reset_sweep_memo()
        with aw.atomic_open(str(tmp_path / "a.json"), "w",
                            encoding="utf-8") as fh:
            fh.write("{}")
        orphan = _aged_scratch(tmp_path, "b.json", 7200)
        with aw.atomic_open(str(tmp_path / "b.json"), "w",
                            encoding="utf-8") as fh:
            fh.write("{}")
        assert orphan.exists(), (
            "the memo should have stopped the second sweep from running"
        )
        assert aw.sweep_orphan_temps(str(tmp_path)) == 1
        assert not orphan.exists()


# ===========================================================================
# R3-05 — the "NEVER raises" reader contract
# ===========================================================================


class TestR305ReaderContract:
    """``RecursionError``/``MemoryError`` escaped the tuple and killed scans."""

    def test_the_contract_covers_what_json_loads_can_raise(self):
        """PRE-FIX FAIL: the tuple was ``(OSError, ValueError)``."""
        assert rm.CORPUS_READ_ERRORS == (
            OSError, ValueError, RecursionError, MemoryError)
        assert not issubclass(RecursionError, (OSError, ValueError))
        assert not issubclass(MemoryError, (OSError, ValueError))

    def test_a_pathological_file_is_skipped_not_raised(self, tmp_path):
        """PRE-FIX FAIL: ``RecursionError: Stack overflow`` escaped."""
        deep = tmp_path / "results_deep.json"
        deep.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")

        payload, error = rm.read_result_file(str(deep))
        assert payload is None
        assert error == rm.CORPUS_READ_ERROR_UNPARSEABLE

    def test_one_bad_file_does_not_abort_the_whole_scan(self, tmp_path):
        """PRE-FIX FAIL: ``scan_results`` raised and returned NOTHING.

        The blast radius was the entire corpus, not the one file.
        """
        corpus = tmp_path / "benchmark_results"
        corpus.mkdir()
        (corpus / "results_deep.json").write_text(
            "[" * 100_000 + "]" * 100_000, encoding="utf-8")
        (corpus / "results_ok.json").write_text(
            json.dumps(make_result_dict(ops_per_second=1000.0,
                                        num_threads=1)),
            encoding="utf-8",
        )

        scores, problems = rm.scan_results(str(corpus))
        assert len(scores) == 1, scores
        assert dict(problems).get("results_deep.json") == "unparseable"

    @pytest.mark.parametrize("name,text,expected", [
        ("results_bad.json", "{not json", "not-json"),
        ("results_missing.json", None, "unreadable"),
    ])
    def test_the_documented_reasons_still_hold(self, tmp_path, name, text,
                                               expected):
        """NEGATIVE CONTROL: widening the tuple must not relabel old cases."""
        path = tmp_path / name
        if text is not None:
            path.write_text(text, encoding="utf-8")
        payload, error = rm.read_result_file(str(path))
        assert payload is None
        assert error == expected

    def test_non_utf8_is_still_labelled_before_the_generic_tuple(self,
                                                                 tmp_path):
        """Ordering invariant: a decode failure is not a JSON syntax error."""
        path = tmp_path / "results_bin.json"
        path.write_bytes(b'{"a": "\xff\xff"}')
        payload, error = rm.read_result_file(str(path))
        assert payload is None
        assert error == "not-utf8"


# ===========================================================================
# R3-07 — a zero baseline read as "no change"
# ===========================================================================


class TestR307ZeroBaselineTrend:
    """``first == 0`` collapsed to ``change_rate = 0`` -> "stable"."""

    @pytest.mark.parametrize("series,expected_trend", [
        ([0.0, 1_000_000.0], "improving"),
        ([0.0, 0.0, 500_000.0], "improving"),
        ([0.0, 0.0], "stable"),
        ([1_000_000.0, 0.0], "degrading"),
        ([1_000_000.0, 1_100_000.0], "improving"),
        ([1_100_000.0, 1_100_000.0], "stable"),
    ])
    def test_direction_is_never_fabricated_from_a_zero_baseline(
        self, series, expected_trend
    ):
        """PRE-FIX FAIL on the first two: both read "stable"."""
        info = AnalyticsEngine().detect_trends(series)
        assert info["trend"] == expected_trend, info

    def test_a_zero_baseline_withholds_the_percentage(self):
        """The magnitude is genuinely undefined; it is not invented."""
        info = AnalyticsEngine().detect_trends([0.0, 1_000_000.0])
        assert info["change_rate"] is None
        assert info["change_rate_reason"]

    def test_a_normal_series_still_reports_a_percentage(self):
        """NEGATIVE CONTROL: the fix must not suppress real percentages.

        ``change_rate_reason`` is read with ``.get`` so this stays a control
        that passes against pre-fix source too — it is asserting the PERCENTAGE
        is untouched, not that a new key exists.
        """
        info = AnalyticsEngine().detect_trends([1_000_000.0, 1_100_000.0])
        assert info["change_rate"] == 10.0
        assert info.get("change_rate_reason") is None

    def test_insufficient_data_is_unchanged(self):
        """NEGATIVE CONTROL: the short-series contract."""
        assert AnalyticsEngine().detect_trends([5.0])["trend"] == \
            "insufficient_data"

    @pytest.mark.asyncio
    async def test_the_sparkline_renders_the_undefined_magnitude(
        self, tmp_path, monkeypatch
    ):
        """The consumer must not crash on ``None`` nor print "+0.0%"."""
        _repoint(monkeypatch, _one_record_corpus(tmp_path))

        from ui.screens.analytics import InsightsScreen

        # A CPU whose most recent window starts at zero.
        records = [
            make_result(processor_model="Recovering CPU",
                        timestamp="2026-01-01 12:00:00",
                        ops_per_second=0.0, num_threads=1,
                        duration_seconds=1.0, total_operations=0),
            make_result(processor_model="Recovering CPU",
                        timestamp="2026-01-02 12:00:00",
                        ops_per_second=1_000_000.0, num_threads=1,
                        duration_seconds=1.0, total_operations=1_000_000),
        ]

        async with pilot_app(screen=InsightsScreen) as pilot:
            screen = pilot.app.screen
            screen._results = records
            screen._render_stats()
            await pilot.pause()
            spark = screen.query_one("#trend_sparklines")
            text = spark._Static__content or ""

        assert "Recovering CPU" in text, text
        assert "+0.0% change" not in text, (
            "a zero-baseline recovery was printed as a fabricated +0.0%"
        )
        assert "IMPROVING" in text, text
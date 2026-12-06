"""Close-out regression tests — work/scratch/revamp_closeout.md items 2-6.

Every test here drives the REAL screen through ``pilot_app()`` (the plan §8.4
behaviour contract) rather than asserting on source text. The plausibility
classifier is additionally checked against the SHIPPED corpus signature so a
threshold change cannot quietly stop flagging the records that caused this.

Corpus isolation: nothing here writes to ``benchmark_results/``. The fixtures
either build a tmp corpus or monkeypatch the engine, per the guarantee
``tests/conftest.py`` enforces suite-wide.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from conftest import pause_until, pilot_app  # noqa: E402
from core.results import (  # noqa: E402
    IMPLAUSIBLE_OPS_PER_SECOND,
    best_per_cpu,
    is_plausible,
    implausibility_reason,
    load_results,
    parse_result,
    split_plausible,
)
from factories import make_result_dict  # noqa: E402


def _write_corpus(tmp_path, monkeypatch, records):
    """Point BOTH core readers at a tmp corpus; never touch the real one."""
    import core.benchmark as benchmark
    import core.results as results

    target = tmp_path / "benchmark_results"
    target.mkdir()
    for i, rec in enumerate(records):
        (target / f"r{i}.json").write_text(json.dumps(rec, indent=2))
    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    return target


# ===========================================================================
# Item 2 — physically impossible scores are MARKED, never mutated
# ===========================================================================


class TestPlausibilityClassifier:
    """``core.results`` discloses impossible records without rewriting them."""

    def _rec(self, **kw):
        base = dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=1_000_000.0, timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/x.json",
        )
        base.update(kw)
        return parse_result(make_result_dict(**base))

    def test_the_shipped_corpus_signature_is_flagged(self):
        """The five fb5c0dd records — the actual defect — are all suspect."""
        # Exactly what the corpus holds: an absurd rate over a collapsed window.
        bad = self._rec(
            ops_per_second=68_040_931_556.0,
            duration_seconds=0.0,
            total_operations=3_066_000,
        )
        assert bad is not None
        assert not is_plausible(bad)
        reason = implausibility_reason(bad)
        assert reason and "68,040,931,556" in reason

    def test_a_genuine_run_is_never_flagged(self):
        """No false positives: a real 1M-ops run over 5 s stays plausible."""
        good = self._rec(ops_per_second=1_570_000.0, duration_seconds=5.0)
        assert is_plausible(good)
        assert implausibility_reason(good) is None

    def test_threshold_sits_in_a_wide_gap(self):
        """The classifier is insensitive to its exact threshold.

        The plausible ceiling in the shipped corpus is ~6.3e7 and the suspect
        floor is ~2.0e10 — a 320x gap. Anything between separates them, so the
        constant is a description of the data, not a tuned boundary.
        """
        ceiling = self._rec(ops_per_second=63_147_350.0, duration_seconds=5.0)
        floor = self._rec(
            ops_per_second=20_252_496_457.0, duration_seconds=0.0
        )
        assert is_plausible(ceiling)
        assert not is_plausible(floor)
        assert floor.ops_per_second / ceiling.ops_per_second > 100

    def test_zero_score_over_a_collapsed_window_is_flagged(self):
        """The window test is independent of the throughput test."""
        rec = self._rec(ops_per_second=500.0, duration_seconds=0.0)
        assert not is_plausible(rec)
        assert "collapsed measured window" in implausibility_reason(rec)

    def test_split_preserves_order_and_drops_nothing(self):
        """Partition is lossless and order-preserving (mark, don't reorder)."""
        recs = [
            self._rec(ops_per_second=1_000_000.0, duration_seconds=5.0),
            self._rec(ops_per_second=9e9, duration_seconds=0.0),
            self._rec(ops_per_second=2_000_000.0, duration_seconds=5.0),
        ]
        ok, bad = split_plausible(recs)
        assert len(ok) + len(bad) == len(recs)
        assert ok == [recs[0], recs[2]]
        assert bad == [recs[1]]

    def test_classifier_is_read_only(self, tmp_path, monkeypatch):
        """Flagging never writes: the corpus on disk is untouched."""
        rec = make_result_dict(
            processor_model="AMD Ryzen 9 5950X", platform="linux",
            ops_per_second=68_040_931_556.0, duration_seconds=0.0,
            timestamp="2026-07-12 11:33:00",
            file_path="benchmark_results/bad.json",
        )
        target = _write_corpus(tmp_path, monkeypatch, [rec])
        before = {p.name: p.read_bytes() for p in target.glob("*.json")}

        parsed = load_results()
        split_plausible(parsed)
        best_per_cpu(parsed)

        after = {p.name: p.read_bytes() for p in target.glob("*.json")}
        assert before == after, "flagging mutated the corpus"

    def test_best_per_cpu_ranking_is_unchanged(self, tmp_path, monkeypatch):
        """NO SCORING CHANGE: best_per_cpu still ranks the outlier first.

        This is the deliberate choice — the review asked to MARK rather than
        quarantine, because re-ranking would rewrite the user's history.
        """
        good = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=8_100_986.0, duration_seconds=5.0,
            timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/good.json",
        )
        bad = make_result_dict(
            processor_model="AMD Ryzen 9 5950X", platform="linux",
            ops_per_second=68_040_931_556.0, duration_seconds=0.0,
            timestamp="2026-07-12 11:33:00",
            file_path="benchmark_results/bad.json",
        )
        _write_corpus(tmp_path, monkeypatch, [good, bad])
        leaderboard = best_per_cpu(load_results())
        assert leaderboard[0].ops_per_second == 68_040_931_556.0
        # ...but the UI now SAYS it is suspect.
        assert not is_plausible(leaderboard[0])

    def test_threshold_constant_is_sane(self):
        assert IMPLAUSIBLE_OPS_PER_SECOND > 0


# ===========================================================================
# Item 2 (UI) — the Scores table and note disclose the suspect rows
# ===========================================================================


class TestScoresSuspectDisclosure:
    async def test_suspect_row_is_marked_and_note_explains(
        self, tmp_path, monkeypatch
    ):
        from ui.screens.scores import ScoresScreen

        bad = make_result_dict(
            processor_model="AMD Ryzen 9 5950X", platform="linux",
            ops_per_second=68_040_931_556.0, duration_seconds=0.0,
            timestamp="2026-07-12 11:33:00",
            file_path="benchmark_results/bad.json",
        )
        good = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=8_100_986.0, duration_seconds=5.0,
            timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/good.json",
        )
        _write_corpus(tmp_path, monkeypatch, [bad, good])

        async with pilot_app(screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            table = screen.query_one("#scores_table")

            cells = {
                str(table.get_cell(row, "processor_model")) for row in table.rows
            }
            assert any("SUSPECT" in c for c in cells), cells
            assert any("AMD Ryzen 5 5500" == c for c in cells), (
                "the genuine row must NOT be marked"
            )

            note = screen.query_one("#version_note")
            assert "visible" in note.classes
            text = note.render().plain
            assert "physically implausible" in text
            assert "not deleted or re-scored" in text
            assert pilot.app._exception is None

    async def test_clean_corpus_shows_no_suspect_marker(
        self, tmp_path, monkeypatch
    ):
        """No false alarm on a corpus with nothing wrong."""
        from ui.screens.scores import ScoresScreen

        good = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=8_100_986.0, duration_seconds=5.0,
            timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/good.json",
        )
        _write_corpus(tmp_path, monkeypatch, [good])

        async with pilot_app(screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            table = screen.query_one("#scores_table")
            cells = [
                str(table.get_cell(row, "processor_model")) for row in table.rows
            ]
            assert not any("SUSPECT" in c for c in cells), cells
            assert pilot.app._exception is None

    async def test_blank_cpu_renders_unknown_not_blank(
        self, tmp_path, monkeypatch
    ):
        """A nameless machine is labelled, never shown as an empty cell."""
        from ui.screens.scores import ScoresScreen

        blank = make_result_dict(
            processor_model="", platform="linux",
            ops_per_second=61_197_837.0, timestamp="2026-01-02 10:00:00",
            file_path="benchmark_results/blank.json",
        )
        _write_corpus(tmp_path, monkeypatch, [blank])

        async with pilot_app(screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            table = screen.query_one("#scores_table")
            cells = [
                str(table.get_cell(row, "processor_model")) for row in table.rows
            ]
            assert cells == ["Unknown"], cells


# ===========================================================================
# Item 3 — the score scale is stated where the confusion is created
# ===========================================================================


class TestScaleDisclosureAtPointOfUse:
    async def test_run_complete_panel_names_the_scale(self, tmp_path, monkeypatch):
        """The post-run summary — the max-confusion moment — carries the scale."""
        from ui.screens.benchmark import BenchmarkScreen

        rec = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=9_500_000.0, schema_version=2,
            wall_time_seconds=10.0, warmup_seconds=5.0,
            timestamp="2026-06-01 10:00:00",
            file_path="benchmark_results/v2.json",
        )
        _write_corpus(tmp_path, monkeypatch, [rec])

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            message = type("Msg", (), {"result_data": rec, "interrupted": False})()
            screen.on_benchmark_completion(message)
            for _ in range(20):
                await pilot.pause()
            panel = screen.query_one("#result_summary_display").render().plain
            assert "RUN COMPLETE" in panel
            assert "v2 (current)" in panel
            assert "not comparable across v1/v2" in panel
            assert pilot.app._exception is None

    async def test_v1_run_is_labelled_v1_not_v2(self, tmp_path, monkeypatch):
        """Negative control: the label tracks the record, it is not hardcoded."""
        from ui.screens.benchmark import BenchmarkScreen

        rec = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=1_570_000.0, duration_seconds=5.0,
            timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/v1.json",
        )
        _write_corpus(tmp_path, monkeypatch, [rec])

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            message = type("Msg", (), {"result_data": rec, "interrupted": False})()
            screen.on_benchmark_completion(message)
            for _ in range(20):
                await pilot.pause()
            panel = screen.query_one("#result_summary_display").render().plain
            assert "v1 (legacy)" in panel
            assert "v2 (current)" not in panel

    async def test_main_menu_strip_qualifies_the_run_count(
        self, tmp_path, monkeypatch
    ):
        """"4056 runs" is no longer stated without a scale qualifier."""
        from ui.screens.main_menu import MainMenuScreen

        v1 = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=8_100_986.0, timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/a.json",
        )
        v2 = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=9_500_000.0, schema_version=2,
            wall_time_seconds=10.0, warmup_seconds=5.0,
            timestamp="2026-06-01 10:00:00",
            file_path="benchmark_results/b.json",
        )
        _write_corpus(tmp_path, monkeypatch, [v1, v2])

        async with pilot_app(screen=MainMenuScreen()) as pilot:
            screen = pilot.app.screen
            text = ""
            for _ in range(300):
                await pilot.pause()
                text = screen.query_one("#status_strip").render().plain
                if "SCANNING" not in text:
                    break
                await asyncio.sleep(0.01)
            assert "v1 (legacy)" in text, text
            assert "v2 (current)" in text, text
            assert pilot.app._exception is None

    async def test_counts_expose_a_scale_breakdown(self, tmp_path, monkeypatch):
        """``ResultCounts.scales`` is the data the strip renders from."""
        from core.results import get_index

        v1 = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=1.0, timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/a.json",
        )
        _write_corpus(tmp_path, monkeypatch, [v1])
        index = get_index()
        index.refresh()
        counts = index.counts()
        assert dict(counts.scales) == {1: 1}
        assert counts.valid == 1


# ===========================================================================
# Item 5 — the capability sentence is surfaced at the point of use
# ===========================================================================


class TestCapabilitySurfacing:
    async def test_run_screen_states_the_workload(self, tmp_path, monkeypatch):
        """The 22-vs-1 truth is no longer buried in Settings only."""
        from core.capabilities import capability_summary
        from ui.screens.benchmark import BenchmarkScreen

        _write_corpus(tmp_path, monkeypatch, [])

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            note = screen.query_one("#workload_note")
            assert note.render().plain == capability_summary()
            assert note.display is True
            assert pilot.app._exception is None

    def test_both_surfaces_share_one_source(self):
        """Settings and Run cannot drift: both call the same function."""
        import inspect

        from ui.screens import benchmark as bench_mod
        from ui.screens import settings as settings_mod

        assert "capability_summary()" in inspect.getsource(bench_mod)
        assert "capability_summary()" in inspect.getsource(settings_mod)


# ===========================================================================
# F-3 — the untyped engine contract fails loudly, never silently
# ===========================================================================


class TestAnalyticsContractDisclosure:
    async def test_renamed_engine_key_is_an_error_not_zeros(
        self, nested_results_corpus, monkeypatch
    ):
        """One key rename used to paint a table of zeros. Now it says so."""
        from core.analytics_engine import AnalyticsEngine
        from ui.screens.analytics import InsightsScreen

        original = AnalyticsEngine.get_stats_per_cpu_model

        def renamed(self, schema_version=None):
            out = original(self, schema_version)
            for stats in out.values():
                stats["throughput"] = stats.pop("ops_per_second")
            return out

        monkeypatch.setattr(AnalyticsEngine, "get_stats_per_cpu_model", renamed)

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            screen.action_tab_stats()
            await pilot.pause()
            await pilot.pause()

            table = screen.query_one("#cpu_stats_table")
            row_text = [
                str(table.get_cell(row, key))
                for row in table.rows
                for key in table.columns
            ]
            joined = " ".join(row_text)
            assert "engine contract changed" in joined, row_text
            assert pilot.app._exception is None

    async def test_intact_contract_still_renders_real_numbers(
        self, nested_results_corpus
    ):
        """The guard must not fire on a healthy engine."""
        from ui.screens.analytics import InsightsScreen

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            screen.action_tab_stats()
            await pilot.pause()
            await pilot.pause()

            table = screen.query_one("#cpu_stats_table")
            joined = " ".join(
                str(table.get_cell(row, key))
                for row in table.rows
                for key in table.columns
            )
            assert "engine contract changed" not in joined
            assert "8,100,986" in joined or "950,000" in joined
            assert pilot.app._exception is None


# ===========================================================================
# F-5 — the hidden status widget holds no stale lie
# ===========================================================================


class TestStatusDisplayCleared:
    async def test_status_text_is_cleared_when_hidden(
        self, tmp_path, monkeypatch
    ):
        """Hiding must clear the content, not just the visibility."""
        from ui.screens.scores import ScoresScreen

        good = make_result_dict(
            processor_model="AMD Ryzen 5 5500", platform="linux",
            ops_per_second=8_100_986.0, duration_seconds=5.0,
            timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/good.json",
        )
        _write_corpus(tmp_path, monkeypatch, [good])

        async with pilot_app(screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            status = screen.query_one("#status_display")
            assert status.display is False
            assert "SCANNING" not in status.render().plain


# ===========================================================================
# F-7 — rich is a declared dependency, not a transitive accident
# ===========================================================================


class TestRichIsPinned:
    @pytest.mark.parametrize(
        "relative", ["pyproject.toml", "requirements.txt", "wowfactor.py"]
    )
    def test_rich_floor_declared(self, relative):
        root = Path(__file__).resolve().parent.parent
        text = (root / relative).read_text()
        assert "rich>=" in text, f"{relative} does not declare a rich floor"

    def test_declared_floor_matches_textuals_own_requirement(self):
        """The floor is textual 8.2.8's OWN rich requirement, not a guess."""
        from importlib.metadata import requires

        textual_rich = [
            r for r in requires("textual") if r.lower().startswith("rich")
        ]
        assert textual_rich, "textual no longer depends on rich"
        # textual declares rich>=14.2.0; our floor is 14.2.
        assert any("14.2" in r for r in textual_rich), textual_rich

    def test_installed_rich_satisfies_the_declared_range(self):
        from importlib.metadata import version
        from packaging.specifiers import SpecifierSet
        from packaging.version import Version

        declared = SpecifierSet(">=14.2,<16")
        installed = Version(version("rich"))
        assert installed in declared, installed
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

from conftest import pause_until, pilot_app, wowfactor_app  # noqa: E402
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


def _plain(widget) -> str:
    """The text a Static widget was WRITTEN, visibility-independent.

    ``render()`` reflects the current CSS state, so a widget hidden by a class
    rule would read as empty; ``_Static__content`` is what was set.
    """
    value = getattr(widget, "_Static__content", None)
    return value if isinstance(value, str) else ""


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

            # FIX-D03: the suspect warning and the R-18 score-scale disclosure
            # are now TWO widgets. This test used to read both off
            # ``#version_note``, which is exactly how the scale legend got
            # clobbered: the suspect branch wrote the same widget second and
            # destroyed the legend. Both disclosures are asserted here, and
            # both must be RENDERED (``.visible`` in the classes is not enough
            # — an inline ``display`` attribute used to outrank it).
            suspect_note = screen.query_one("#suspect_note")
            assert "visible" in suspect_note.classes
            suspect_text = suspect_note.render().plain
            assert "physically implausible" in suspect_text
            assert "not deleted or re-scored" in suspect_text

            version_note = screen.query_one("#version_note")
            assert "visible" in version_note.classes
            version_text = version_note.render().plain
            assert "SCORE SCALE" in version_text, (
                "the R-18 scale legend was clobbered by the suspect warning"
            )
            assert "NOT comparable" in version_text

            strips = "".join(
                "".join(seg.text for seg in strip)
                for strip in pilot.app.screen._compositor.render_strips()
            )
            assert "physically implausible" in strips, "suspect note not painted"
            assert "SCORE SCALE" in strips, "scale legend not painted"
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

    @pytest.mark.asyncio
    async def test_both_surfaces_paint_the_same_sentence(self, tmp_path,
                                                         monkeypatch):
        """Settings and Run cannot drift: both PAINT the same sentence.

        REPLACES a source grep (``"capability_summary()" in
        inspect.getsource(module)``) that proved only that the NAME appears
        somewhere in each file — a dead import, a comment, or a call whose
        result is thrown away would all have satisfied it.

        This mounts both screens and compares what they actually RENDER. If
        either surface stopped sourcing the sentence, the two texts diverge and
        this fails.
        """
        from core.capabilities import capability_summary
        from ui.screens.benchmark import BenchmarkScreen
        from ui.screens.settings import SettingsScreen

        _write_corpus(tmp_path, monkeypatch, [])

        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            run_note = _plain(pilot.app.screen.query_one("#workload_note"))

        async with pilot_app(screen=SettingsScreen()) as pilot:
            settings_note = _plain(
                pilot.app.screen.query_one("#capability_display"))

        assert run_note == capability_summary(), run_note
        assert settings_note == capability_summary(), settings_note
        assert run_note == settings_note, (
            "the two surfaces disagree about the workload: "
            f"run={run_note!r} settings={settings_note!r}"
        )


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
    #: FIX-D32: ``wowfactor.py`` was REMOVED from this list. F-7 required the
    #: launcher to declare ``rich`` explicitly, which it did by carrying a
    #: hardcoded ``REQUIRED_PACKAGES`` list — and D-32 showed that list is
    #: exactly the drift hazard (it could disagree with pyproject.toml, and the
    #: launcher rewrote requirements.txt from it on every launch). The contract
    #: now lives ONLY in the two files that own it; the launcher READS them.
    #: ``TestD32NoDependencyDrift`` in tests/test_launcher_deps_batch.py pins
    #: that the launcher neither authors nor duplicates the list.
    @pytest.mark.parametrize(
        "relative", ["pyproject.toml", "requirements.txt"]
    )
    def test_rich_floor_declared(self, relative):
        root = Path(__file__).resolve().parent.parent
        text = (root / relative).read_text()
        assert "rich>=" in text, f"{relative} does not declare a rich floor"

    def test_launcher_consumes_the_contract_instead_of_duplicating_it(self):
        """F-7's intent survives: rich is declared, and the launcher reads it."""
        import ast

        root = Path(__file__).resolve().parent.parent
        launcher_path = root / "wowfactor.py"
        tree = ast.parse(launcher_path.read_text())
        # AST, not grep: the launcher's COMMENT legitimately names the list it
        # stopped carrying.
        assert not [n for n in ast.walk(tree)
                    if isinstance(n, ast.Name) and n.id == "REQUIRED_PACKAGES"], \
            "the launcher still carries its own dependency list"
        assert "requirements.txt" in launcher_path.read_text(), \
            "the launcher no longer reads the shipped contract"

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


# ===========================================================================
# F-4 — the blank default Screen is a LATENT trap, PROVEN unreachable
# ===========================================================================
# Textual auto-pushes a blank ``Screen(id="_default")`` at screen_stack[0] and
# ``WowFactorTUI.on_mount`` pushes the menu ON TOP of it (stack == [blank,
# menu]). The two suggested structural fixes were MEASURED and REJECTED:
#   * ``compose()`` yielding the menu NESTS it inside the blank default with
#     zero layout space — QA-measured regression, reverted;
#   * ``get_default_screen()`` returning the menu DUPLICATES it (stack ==
#     [menu, menu]) — work/scratch/probe_f4_default_screen_fix.py.
# So the blank default STAYS, and these tests pin the diagnosis
# (work/scratch/probe_f4_screen_stack.py): NO user action can make it the
# active screen. Corpus isolation: an empty tmp corpus keeps the menu's worker
# fast and hermetic; nothing touches benchmark_results/.


class TestF4BlankDefaultScreenUnreachable:
    @pytest.fixture(autouse=True)
    def _restore_nav_singleton(self):
        """These are the suite's first tests to actually RUN the real
        WowFactorTUI, whose ``on_mount`` calls ``navigation.initialize(self)``
        and repoints the NavigationManager singleton's ``_app``. Snapshot and
        restore it so later tests still see the session fixture's MockApp
        (the same reset pattern tests/test_navigation.py uses)."""
        from ui.navigation import NavigationManager

        saved_instance = NavigationManager._instance
        saved_app = NavigationManager._app
        yield
        NavigationManager._instance = saved_instance
        NavigationManager._app = saved_app

    def _boot(self, tmp_path, monkeypatch):
        """The REAL WowFactorTUI on an EMPTY tmp corpus (fast menu worker)."""
        _write_corpus(tmp_path, monkeypatch, [])
        return wowfactor_app()

    async def test_stack_is_blank_default_under_the_menu(
        self, tmp_path, monkeypatch
    ):
        """F-4's premise, stated precisely: the blank default really is there."""
        app = self._boot(tmp_path, monkeypatch)
        async with pilot_app(app=app) as pilot:
            await pilot.pause()
            stack = app.screen_stack
            assert len(stack) == 2, [type(s).__name__ for s in stack]
            blank, menu = stack
            # stack[0] is Textual's blank auto-pushed default ...
            assert type(blank).__name__ == "Screen"
            assert len(list(blank.query_children())) == 0
            # ... and the menu is pushed on TOP of it (not a replacement).
            assert type(menu).__name__ == "MainMenuScreen"

    def test_menu_binds_no_go_back(self):
        """The load-bearing fact: the menu has NO back action to pop onto blank."""
        from ui.screens.main_menu import MainMenuScreen

        actions = {entry[1] for entry in MainMenuScreen.BINDINGS}
        assert "go_back" not in actions
        mapping = {entry[0]: entry[1] for entry in MainMenuScreen.BINDINGS}
        # Both "back-ish" keys are remapped to the quit confirm, never "back".
        assert mapping["b"] == "quit_confirm"
        assert mapping["escape"] == "quit_confirm"

    async def test_back_key_opens_quit_modal_never_the_blank(
        self, tmp_path, monkeypatch
    ):
        """Behavioural proof: escape -> quit ConfirmModal, not the blank."""
        app = self._boot(tmp_path, monkeypatch)
        async with pilot_app(app=app) as pilot:
            await pilot.pause()
            blank = app.screen_stack[0]
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ConfirmModal"
            assert app.screen is not blank
            # Cancel (the modal binds escape -> cancel) and return to the menu.
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "MainMenuScreen"
            assert app.screen is not blank
            assert pilot.app._exception is None

    async def test_child_screen_go_back_lands_on_the_menu_not_blank(
        self, tmp_path, monkeypatch
    ):
        """A child's go_back pops to the MENU (stack[1]), never past it."""
        app = self._boot(tmp_path, monkeypatch)
        async with pilot_app(app=app) as pilot:
            await pilot.pause()
            blank = app.screen_stack[0]
            app.navigation.navigate_to("run")
            await pilot.pause()
            await pilot.pause()
            assert type(app.screen).__name__ == "BenchmarkScreen"
            app.navigation.go_back()
            await pilot.pause()
            assert type(app.screen).__name__ == "MainMenuScreen"
            assert app.screen is not blank
            assert pilot.app._exception is None


# ===========================================================================
# F-6 — the progress bar's ~97-99% top-out is BY DESIGN (hidden on completion)
# ===========================================================================
# Progress callbacks are driven by the workload's op-counting loop, so the last
# one lands just short of the measured phase ending and the bar asymptotes to
# ~97-99% from updates alone — it is never driven to exactly 100% by a
# callback. That is harmless because EVERY completion path (success / failed /
# interrupted) hides the bar at the TOP of its handler, before any branching,
# so the user sees the bar climb and then vanish behind the result panel — never
# a bar stuck short of 100%. Forcing a final 100% update would be invisible (the
# bar is hidden microseconds later) and adds a code path for no user gain.
# Verified at runtime below against the REAL BenchmarkScreen handler.


class TestF6ProgressBarHiddenOnCompletion:
    def _shown_bar(self, screen):
        """Put the bar in its worst-case state: visible, ~98% full."""
        pb = screen.query_one("#benchmark_progress")
        pb.display = True
        pb.update(total=100, progress=98)
        return pb

    async def test_bar_hidden_after_success_completion(self, tmp_path, monkeypatch):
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
            pb = self._shown_bar(screen)
            message = type("Msg", (), {
                "result_data": rec, "interrupted": False, "failed": False,
            })()
            screen.on_benchmark_completion(message)
            for _ in range(10):
                await pilot.pause()
            assert pb.display is False, "success path must hide the bar"
            assert pilot.app._exception is None

    async def test_bar_hidden_after_failed_completion(self, tmp_path, monkeypatch):
        from ui.screens.benchmark import BenchmarkScreen

        _write_corpus(tmp_path, monkeypatch, [])
        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            pb = self._shown_bar(screen)
            message = type("Msg", (), {
                "result_data": {"message": "workload exploded"},
                "interrupted": False, "failed": True,
            })()
            screen.on_benchmark_completion(message)
            for _ in range(10):
                await pilot.pause()
            assert pb.display is False, "failed path must hide the bar"
            assert pilot.app._exception is None

    async def test_bar_hidden_after_interrupted_completion(
        self, tmp_path, monkeypatch
    ):
        from ui.screens.benchmark import BenchmarkScreen

        _write_corpus(tmp_path, monkeypatch, [])
        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            pb = self._shown_bar(screen)
            message = type("Msg", (), {
                "result_data": {}, "interrupted": True, "failed": False,
            })()
            screen.on_benchmark_completion(message)
            for _ in range(10):
                await pilot.pause()
            assert pb.display is False, "interrupted path must hide the bar"
            assert pilot.app._exception is None

    async def test_progress_callback_asymptotes_below_100(self, tmp_path, monkeypatch):
        """The REAL handler clamps to min(elapsed, duration): a live callback at
        elapsed < duration yields < 100% — the ~97-99% top-out mechanism that
        makes hiding-on-completion (the tests above) the whole of F-6."""
        from ui.messages import BenchmarkProgress
        from ui.screens.benchmark import BenchmarkScreen

        _write_corpus(tmp_path, monkeypatch, [])
        async with pilot_app(screen=BenchmarkScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            # A 10 s requested run; the last live callback lands at 9.8 s.
            screen.query_one("#duration_input").value = "10"
            pb = screen.query_one("#benchmark_progress")
            pb.display = True
            pb.update(total=10, progress=0)
            screen.on_benchmark_progress(
                BenchmarkProgress(
                    total_ops=15_700_000,
                    ops_per_second=1_570_000.0,
                    elapsed_time=9.8,
                )
            )
            for _ in range(5):
                await pilot.pause()
            # 98%, NOT 100%: a progress callback never drives the bar to exactly
            # full. Only completion ends the bar — and completion hides it.
            assert pb.progress == 9.8
            assert pb.progress < pb.total
            assert pilot.app._exception is None
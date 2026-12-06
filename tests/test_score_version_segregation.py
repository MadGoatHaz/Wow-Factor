"""R-18 — score-version discontinuity: honest presentation + correct segregation.

The R-17 warmup-denominator fix (commit a8a2d6f) changed how ``ops_per_second``
is computed: old (v1) results stay tagged legacy and new (v2) scores are
1.08x-6.0x higher for IDENTICAL hardware. If the UI ever places a v1 and a v2
result in the same ranking, comparison, or time series, it presents the
denominator fix as a fabricated 6x "improvement" with arcade-polish confidence.

These tests are the regression net for that trust bug. They FAIL if:

* a v1 and a v2 result are ever ranked together (ScoresScreen BEST mode,
  ``core.results.best_per_cpu``);
* a comparison crosses scales (CompareCPUScreen refuses; the engine scopes);
* a trend series spans the discontinuity (InsightsScreen draws one series per
  scale, sparklines split per scale);
* an aggregate (mean/median/histogram) mixes the two denominators;
* an export drops the version label.

And they PROVE the other half of the contract: both versions still LOAD from
disk, legacy files are never rewritten, and new files carry an EXPLICIT
``schema_version`` (the v1 reading is a documented, unambiguous inference —
absent key -> v1 — never a silent guess).

Fixtures are built only through ``tests/factories.py`` (the suite's single
result-fixture source), and every UI test drives the REAL screen through a
pilot against a REAL on-disk corpus (no mocked loaders).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from textual.widgets import DataTable, Select, Static
from textual_plotext import PlotextPlot
from unittest.mock import MagicMock

import core.benchmark as bm
import core.results as res
from conftest import pause_until, pilot_app, wowfactor_app
from factories import make_result, make_result_dict
from ui.screens.analytics import InsightsScreen
from ui.screens.scores import ScoresScreen
from ui.screens.views.charts import CompareCPUScreen

ALPHA = "CPU Alpha"
BETA = "CPU Beta"
GAMMA = "CPU Gamma"

_STRIP = lambda cell: re.sub(r"\[[^\]]*\]", "", str(cell))


def table_rows(table: DataTable) -> list[dict[str, str]]:
    """Public-API row dump: {column key: cell text} per row."""
    return [
        {key: str(table.get_cell(row_key, key)) for key in table.columns}
        for row_key in table.rows
    ]


def _v2(record: dict, *, ops: float, ts: str, wall: float = 20.0) -> dict:
    """Stamp a v1-shaped record dict as an explicit v2 (current-scale) record.

    The v2 ops value is inflated the way the R-17 denominator fix inflates it,
    so any test that accidentally compares scales would see a fake winner.

    FIX-D11: stamping a record must not leave it self-contradictory. This helper
    overwrites ``ops_per_second`` and ``duration_seconds`` AFTER
    ``make_result_dict`` has already derived ``total_operations`` from the
    DEFAULT rate, so the derived total has to be recomputed here too — otherwise
    the record claims 5.1M ops/sec over 15 s while carrying a 12,345,678-op
    count, and ``core.results.is_plausible`` (which now cross-checks exactly
    that) correctly marks it SUSPECT.
    """
    out = dict(record)
    out["schema_version"] = 2
    out["ops_per_second"] = ops
    out["timestamp"] = ts
    out["duration_seconds"] = 15.0
    out["wall_time_seconds"] = wall
    out["warmup_seconds"] = 5.0
    out["total_operations"] = int(round(ops * out["duration_seconds"]))
    return out


# ---------------------------------------------------------------------------
# the mixed-scale corpus
# ---------------------------------------------------------------------------


@pytest.fixture
def mixed_version_corpus(tmp_path, monkeypatch):
    """A corpus carrying BOTH schema versions across three CPUs.

    * CPU Alpha: TWO v1 runs (900k, 910k) AND TWO v2 runs (5M, 5.1M) — the
      same hardware on both scales, so a cross-scale comparison would invent a
      ~5.6x "winner" out of nothing.
    * CPU Beta:  v1 only (800k).
    * CPU Gamma: v2 only (4M).

    Beta-vs-Gamma is the cross-scale pair the Compare screen must REFUSE.
    Both core readers are repointed (the screens and the engine read through
    different modules).
    """
    target = tmp_path / "mixed_results"
    target.mkdir()

    base = dict(platform="linux", num_threads=1,
                processor_frequency="3.4GHz")
    records = [
        # Alpha v1 (legacy, warmup-diluted denominator)
        make_result_dict(processor_model=ALPHA, ops_per_second=900_000.0,
                         timestamp="2026-01-01 10:00:00",
                         file_path="benchmark_results/mix_a_v1a.json", **base),
        make_result_dict(processor_model=ALPHA, ops_per_second=910_000.0,
                         timestamp="2026-01-01 11:00:00",
                         file_path="benchmark_results/mix_a_v1b.json", **base),
        # Alpha v2 (current, corrected measured-phase denominator)
        _v2(make_result_dict(processor_model=ALPHA, **base), ops=5_000_000.0,
            ts="2026-01-02 10:00:00"),
        _v2(make_result_dict(processor_model=ALPHA, **base), ops=5_100_000.0,
            ts="2026-01-02 11:00:00"),
        # Beta v1 only
        make_result_dict(processor_model=BETA, ops_per_second=800_000.0,
                         timestamp="2026-01-03 10:00:00",
                         file_path="benchmark_results/mix_b_v1.json", **base),
        # Gamma v2 only
        _v2(make_result_dict(processor_model=GAMMA, **base), ops=4_000_000.0,
            ts="2026-01-04 10:00:00"),
    ]
    # The _v2 helper drops file_path variety; give each record a unique path.
    for i, record in enumerate(records):
        record.setdefault("file_path", f"benchmark_results/mix_{i}.json")
        (target / f"mix_{i}.json").write_text(
            json.dumps(record), encoding="utf-8"
        )

    monkeypatch.setattr(bm, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(bm, "_cache", type(bm._cache)())
    monkeypatch.setattr(res, "BENCHMARK_DIR", str(target))
    return target


# ---------------------------------------------------------------------------
# 1. the version marker: explicit on new files, unambiguous inference on old
# ---------------------------------------------------------------------------


class TestVersionMarker:
    """Requirement 2: EXPLICIT + PERSISTED on new files; a documented,
    unambiguous inference rule for old ones — never a silent guess."""

    def test_absent_schema_version_infers_v1(self):
        # The shipped-corpus rule: no key -> legacy v1 (verified 0/4056 files
        # carry the key; the key did not exist before R-17).
        legacy = make_result_dict(ops_per_second=750_000.0)
        assert "schema_version" not in legacy
        assert res.schema_version_of(legacy) == 1
        assert res.parse_result(legacy).schema_version == 1

    def test_explicit_v2_is_v2(self):
        record = make_result_dict(schema_version=2, ops_per_second=5_000_000.0)
        assert res.schema_version_of(record) == 2
        assert res.parse_result(record).schema_version == 2

    @pytest.mark.parametrize("junk", ["not-a-number", None, float("nan"), True])
    def test_malformed_version_coerces_to_v1_never_drops(self, junk):
        record = make_result_dict(ops_per_second=42.0)
        record["schema_version"] = junk
        parsed = res.parse_result(record)
        assert parsed is not None, "a junk version must NOT drop the record"
        assert parsed.schema_version == 1

    def test_label_is_stable_and_distinct(self):
        assert res.schema_version_label(1) == "v1 (legacy)"
        assert res.schema_version_label(2) == "v2 (current)"
        assert res.schema_version_label(1) != res.schema_version_label(2)

    def test_new_files_carry_an_explicit_version_on_disk(self, tmp_path):
        target = tmp_path / "fresh"
        target.mkdir()
        original = bm.BENCHMARK_DIR
        original_cache = dict(bm._cache)
        try:
            bm.BENCHMARK_DIR = str(target)
            bm._cache.clear()
            saved = bm.save_benchmark_results(
                {"total_ops": 1_000_000}, 2.0, 1,
                warmup_seconds=5.0, wall_time_seconds=7.0,
            )
            on_disk = json.loads(Path(saved["file_path"]).read_text())
        finally:
            bm.BENCHMARK_DIR = original
            bm._cache.clear()
            bm._cache.update(original_cache)

        assert on_disk["schema_version"] == bm.RESULT_SCHEMA_VERSION == 2
        assert res.schema_version_of(on_disk) == 2

    def test_both_versions_load_from_disk_and_legacy_is_never_rewritten(
        self, mixed_version_corpus
    ):
        """Requirement 4 + 6: old results still load; nothing is migrated."""
        legacy_files = sorted(mixed_version_corpus.glob("*.json"))
        before = {p: p.read_bytes() for p in legacy_files}

        loaded = res.load_results(str(mixed_version_corpus))

        assert len(loaded) == 6, "every record — v1 AND v2 — must load"
        versions = {r.schema_version for r in loaded}
        assert versions == {1, 2}, "both scales present in one corpus"
        # Nothing rewritten: byte-identical after a load (no migration, no
        # injected schema_version, no deletion).
        assert {p: p.read_bytes() for p in legacy_files} == before
        # The legacy records are labelled, not dropped.
        legacy = [r for r in loaded if r.is_legacy_score]
        assert len(legacy) == 3
        assert all(r.is_valid for r in loaded), "validity is NOT version-gated"


# ---------------------------------------------------------------------------
# 2. core ranking primitives never rank across scales
# ---------------------------------------------------------------------------


class TestBestPerCpuSegregation:
    """``best_per_cpu`` is the ranking primitive the ScoresScreen uses; it must
    segregate by scale so no caller can rank a v1 against a v2 by position."""

    def _mixed(self):
        return [
            make_result(processor_model=ALPHA, ops_per_second=900_000.0,
                        timestamp="2026-01-01 10:00:00"),
            make_result(processor_model=ALPHA, ops_per_second=910_000.0,
                        timestamp="2026-01-01 11:00:00"),
            make_result(processor_model=ALPHA, ops_per_second=5_000_000.0,
                        timestamp="2026-01-02 10:00:00", schema_version=2),
            make_result(processor_model=ALPHA, ops_per_second=5_100_000.0,
                        timestamp="2026-01-02 11:00:00", schema_version=2),
            make_result(processor_model=BETA, ops_per_second=800_000.0,
                        timestamp="2026-01-03 10:00:00"),
            make_result(processor_model=GAMMA, ops_per_second=4_000_000.0,
                        timestamp="2026-01-04 10:00:00", schema_version=2),
        ]

    def test_one_row_per_cpu_per_scale(self):
        best = res.best_per_cpu(self._mixed())
        # Alpha yields TWO rows (best v1 + best v2); Beta and Gamma one each.
        assert len(best) == 4
        alpha_rows = [r for r in best if r.cpu_model == ALPHA]
        assert {r.schema_version for r in alpha_rows} == {1, 2}

    def test_ordering_is_version_major(self):
        best = res.best_per_cpu(self._mixed())
        versions = [r.schema_version for r in best]
        # Every v2 row precedes every v1 row — a v1 can never be ranked above
        # (or interleaved with) a v2 by position alone.
        assert versions == sorted(versions, reverse=True)
        assert set(versions[:2]) == {2}
        assert set(versions[2:]) == {1}

    def test_v1_best_is_not_contaminated_by_v2(self):
        best = res.best_per_cpu(self._mixed())
        alpha_v1 = next(r for r in best
                        if r.cpu_model == ALPHA and r.schema_version == 1)
        # Alpha's v1 best is 910k — the v2 5.1M run must NOT represent it.
        assert alpha_v1.ops_per_second == pytest.approx(910_000.0)

    def test_group_by_version_is_current_scale_first(self):
        grouped = res.group_by_version(self._mixed())
        assert list(grouped) == sorted(grouped, reverse=True)
        assert set(grouped) == {1, 2}


# ---------------------------------------------------------------------------
# 3. the analytics engine scopes comparisons/aggregates to one scale
# ---------------------------------------------------------------------------


class TestEngineVersionScoping:
    @pytest.fixture
    def engine(self, mixed_version_corpus):
        from core.analytics_engine import AnalyticsEngine
        return AnalyticsEngine()

    def test_cross_scale_cpu_comparison_is_refused(self, engine):
        """Beta is v1-only, Gamma is v2-only: NO scale admits both, so the
        engine must refuse rather than manufacture a cross-scale winner."""
        on_v2 = engine.compare_cpu_profiles(BETA, GAMMA, schema_version=2)
        assert "error" in on_v2
        assert "v2" in on_v2["error"], "the refusal must name the scale"

        on_v1 = engine.compare_cpu_profiles(BETA, GAMMA, schema_version=1)
        assert "error" in on_v1
        assert "v1" in on_v1["error"]

    def test_scoped_comparison_uses_one_scale_only(self, engine):
        """Alpha (v1+v2) vs Gamma (v2) on v2: the means are v2-only."""
        result = engine.compare_cpu_profiles(ALPHA, GAMMA, schema_version=2)
        assert "error" not in result
        # Alpha v2 mean = (5M + 5.1M)/2 = 5.05M; a mixed mean would be 2.98M.
        assert result["mean_cpu1"] == pytest.approx(5_050_000.0, rel=1e-6)
        assert result["mean_cpu2"] == pytest.approx(4_000_000.0, rel=1e-6)
        assert result["winner"] == ALPHA

    def test_overall_statistics_scoped_to_one_scale(self, engine):
        scoped = engine.get_overall_statistics(schema_version=2)
        # v2 records: 5M, 5.1M, 4M -> mean 4.7M. Mixed mean would be ~2.7M.
        assert scoped["overall_mean_ops"] == pytest.approx(4_700_000.0, rel=1e-6)
        assert scoped["total_samples"] == 3

    def test_unscoped_call_still_works_for_legacy_callers(self, engine):
        # schema_version=None preserves the historical all-versions behavior.
        everything = engine.get_overall_statistics()
        assert everything["total_samples"] == 6

    def test_report_carries_a_score_scale_block(self, engine):
        report = engine.generate_summary_report(schema_version=2)
        assert "score_scale" in report
        block = report["score_scale"]
        assert block["version"] == 2
        assert block["excluded_results"] == 3, "the 3 v1 records are excluded"
        assert "NOT comparable" in block["note"]


# ---------------------------------------------------------------------------
# 4. ScoresScreen: Version column + per-scale ranking + mixed warning
# ---------------------------------------------------------------------------


class TestScoresScreenSegregation:
    async def test_every_row_carries_a_version_label(self, mixed_version_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            rows = table_rows(screen.query_one("#scores_table", DataTable))
            assert rows, "best mode must render rows"
            for row in rows:
                assert row["version"] in {"v1", "v2"}, (
                    f"row lacks a version indicator: {row}"
                )

    async def test_best_mode_ranks_within_version_blocks(self, mixed_version_corpus):
        """THE fail-if-mixed test for rankings.

        A version-blind ``best_per_cpu`` would collapse Alpha to its v2 best
        (3 rows, medals 1ST/2ND/3RD across scales). The segregated screen must
        show 4 rows — medals RESTART per scale block — and the v1 block's 1ST
        must be Alpha's 910k v1 run, never the 5.1M v2 run.
        """
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            rows = table_rows(screen.query_one("#scores_table", DataTable))

            assert len(rows) == 4, (
                "expected one row per (CPU, scale): Alpha v1+v2, Beta v1, Gamma v2"
            )
            # Version-major: the v2 block leads, then the v1 block.
            assert [r["version"] for r in rows] == ["v2", "v2", "v1", "v1"]
            # Medals restart inside each block — two 1ST rows, one per scale.
            ranks = [_STRIP(r["rank"]) for r in rows]
            assert ranks[0].startswith("1ST") and ranks[2].startswith("1ST"), (
                f"medals must restart per scale block, got {ranks}"
            )
            # The v1 block's top is Alpha's v1 best (910k), NOT the v2 5.1M.
            v1_top = rows[2]
            assert v1_top["version"] == "v1"
            assert v1_top["processor_model"] == ALPHA
            assert "910.00K" in v1_top["ops_per_second"]
            assert "5.10M" not in v1_top["ops_per_second"]

    async def test_mixed_corpus_shows_the_scale_warning(self, mixed_version_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            note = screen.query_one("#version_note", Static)
            assert "visible" in note.classes
            content = str(note.content)
            assert "NOT comparable" in content
            assert "v1" in content and "v2" in content

    async def test_single_scale_corpus_has_no_mixed_warning(
        self, nested_results_corpus
    ):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            note = screen.query_one("#version_note", Static)
            # Single scale -> no MIXED warning (the legend may show, but the
            # warning text must not).
            assert "MIXED SCORE SCALES" not in str(note.content)


# ---------------------------------------------------------------------------
# 5. CompareCPUScreen: cross-scale comparison is refused, in-scale is scoped
# ---------------------------------------------------------------------------


class TestCompareScreenSegregation:
    async def test_cross_scale_comparison_is_refused(self, mixed_version_corpus):
        """Beta (v1-only) vs Gamma (v2-only): the screen must NOT render a
        verdict. This fails outright if cross-scale comparison is allowed."""
        async with pilot_app(
            app=wowfactor_app(), screen=CompareCPUScreen(), notifications=True
        ) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])

            # The scale select defaults to the highest present (v2).
            version = screen.query_one("#version_select", Select)
            assert version.value == 2

            screen.query_one("#first_cpu_select", Select).value = BETA
            screen.query_one("#second_cpu_select", Select).value = GAMMA
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()

            table = screen.query_one("#comparison_table", DataTable)
            assert len(table_rows(table)) == 0, (
                "a cross-scale comparison must render NO stats table"
            )
            banner = screen.query_one("#verdict_banner", Static)
            assert banner.display is not True or not str(banner.content).strip(), (
                "a cross-scale comparison must render NO winner banner"
            )

    async def test_comparison_is_scoped_to_the_selected_scale(
        self, mixed_version_corpus
    ):
        """Alpha (v1+v2) vs Gamma (v2) on v2: the rendered averages are v2-only
        (Alpha 5.05M), never the mixed-scale mean (2.98M)."""
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            screen.query_one("#version_select", Select).value = 2
            screen.query_one("#first_cpu_select", Select).value = ALPHA
            screen.query_one("#second_cpu_select", Select).value = GAMMA
            await pilot.pause()
            screen.action_compare()
            await pilot.pause()

            banner = screen.query_one("#verdict_banner", Static)
            content = str(banner.content)
            assert "WINNER" in content
            assert "v2 (current)" in content, "the banner must name the scale"

            rows = table_rows(screen.query_one("#comparison_table", DataTable))
            avg = next(r for r in rows if "Average" in r["metric"])
            assert "5.05M" in avg["cpu1"], "Alpha's v2 mean, not its mixed mean"
            assert "4.00M" in avg["cpu2"]
            assert "2.98M" not in avg["cpu1"], (
                "the mixed-scale mean (2.98M) must never appear"
            )

    async def test_version_select_defaults_to_current_scale(self, mixed_version_corpus):
        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            assert screen.query_one("#version_select", Select).value == 2


# ---------------------------------------------------------------------------
# 6. InsightsScreen: trends, sparklines, and tables split per scale
# ---------------------------------------------------------------------------


class TestInsightsSegregation:
    async def test_trend_charts_draw_one_series_per_scale(self, mixed_version_corpus, monkeypatch):
        """A v1->v2 transition must be TWO color-coded lines, never one line
        jumping 5.6x. Proved by spying on the plot calls made during the
        screen's initial (single) trend render — re-rendering trends re-mounts
        panes, a pre-existing Textual lifecycle concern outside this chunk."""
        spy = MagicMock()
        monkeypatch.setattr(PlotextPlot, "plt", property(lambda self: spy))

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_insights(pilot, screen)  # _render_trends runs here
            colors = {
                call.kwargs.get("color")
                for call in spy.plot.call_args_list
            }
            # v2 = cyan, v1 = magenta: BOTH scales drawn as separate series.
            assert {"cyan", "magenta"} <= colors, (
                f"expected one series per scale, colors used: {colors}"
            )
            titles = [
                call.args[0] for call in spy.title.call_args_list if call.args
            ]
            assert any("scales differ" in t for t in titles), (
                "the combined trend chart must announce the scale split"
            )

    async def test_single_scale_corpus_draws_one_series(self, nested_results_corpus, monkeypatch):
        spy = MagicMock()
        monkeypatch.setattr(PlotextPlot, "plt", property(lambda self: spy))

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_insights(pilot, screen)
            colors = {
                call.kwargs.get("color")
                for call in spy.plot.call_args_list
            }
            # Nested corpus is all v1 -> exactly one series color (magenta).
            assert colors == {"magenta"}

    async def test_sparklines_split_per_scale(self, mixed_version_corpus):
        """Alpha's sparklines are per scale: v1 +1.1%, v2 +2.0%. A mixed
        sparkline would read +466.7% — the fabricated discontinuity jump."""
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_insights(pilot, screen)
            screen._render_stats()
            content = str(screen.query_one("#trend_sparklines", Static).content)

            assert "v1 (legacy)" in content and "v2 (current)" in content, (
                "each scale gets its own labelled sparkline"
            )
            assert "+1.1%" in content, "Alpha v1 within-scale change"
            assert "+2.0%" in content, "Alpha v2 within-scale change"
            assert "+466" not in content, (
                "the cross-scale jump (900k -> 5.1M) must never be rendered"
            )

    async def test_stats_table_splits_rows_per_scale(self, mixed_version_corpus):
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_insights(pilot, screen)
            rows = table_rows(screen.query_one("#cpu_stats_table", DataTable))
            # Alpha v1 + Alpha v2 + Beta v1 + Gamma v2 = 4 rows, never merged.
            assert len(rows) == 4
            alpha_rows = {r["scale"]: r for r in rows if r["cpu"] == ALPHA}
            assert set(alpha_rows) == {"v1 (legacy)", "v2 (current)"}
            assert "905,000.0" in alpha_rows["v1 (legacy)"]["mean"]
            assert "5,050,000.0" in alpha_rows["v2 (current)"]["mean"]
            # The mixed-scale mean (2,977,500.0) must appear nowhere.
            assert all("2,977,500.0" not in r["mean"] for r in rows)

    async def test_reliability_table_carries_a_scale_column(self, mixed_version_corpus):
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_insights(pilot, screen)
            table = screen.query_one("#reliability_table", DataTable)
            assert "scale" in set(table.columns)
            rows = table_rows(table)
            assert rows
            for row in rows:
                assert row["scale"] in {"v1 (legacy)", "v2 (current)", "—"}

    async def test_mixed_corpus_shows_the_insights_warning(self, mixed_version_corpus):
        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_insights(pilot, screen)
            note = screen.query_one("#version_note", Static)
            assert "visible" in note.classes
            assert "NOT comparable" in str(note.content)

    async def test_distribution_histogram_is_scoped(self, mixed_version_corpus, monkeypatch):
        spy = MagicMock()
        monkeypatch.setattr(PlotextPlot, "plt", property(lambda self: spy))

        async with pilot_app(screen=InsightsScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_insights(pilot, screen)
            spy.reset_mock()
            screen._render_distribution()
            titles = [
                call.args[0] for call in spy.title.call_args_list if call.args
            ]
            # The histogram is scoped to the current scale and says so.
            assert any("v2 (current)" in t for t in titles), (
                f"distribution title must name the scale: {titles}"
            )


async def _loaded_insights(pilot, screen):
    await pause_until(pilot, lambda: screen._loaded)


# ---------------------------------------------------------------------------
# 7. exports carry the version explicitly
# ---------------------------------------------------------------------------


class TestExportCarriesVersion:
    def test_csv_export_includes_schema_version(self, tmp_path):
        from core.exporters import CsvExporter

        payload = [
            make_result_dict(processor_model=ALPHA, ops_per_second=900_000.0),
            _v2(make_result_dict(processor_model=ALPHA), ops=5_000_000.0,
                ts="2026-01-02 10:00:00"),
        ]
        out = tmp_path / "mixed.csv"
        CsvExporter.export(payload, str(out))
        content = out.read_text()
        header = next(line for line in content.splitlines()
                      if not line.startswith("#"))
        assert "schema_version" in header
        rows = [line for line in content.splitlines()
                if not line.startswith("#")][1:]
        # The legacy row is explicitly v1, the new row explicitly v2.
        assert any('"1"' in r for r in rows)
        assert any('"2"' in r for r in rows)

    def test_xml_and_yaml_carry_schema_version(self, tmp_path):
        from core.exporters import XmlExporter, YamlExporter

        payload = [
            make_result_dict(processor_model=ALPHA, ops_per_second=900_000.0),
            _v2(make_result_dict(processor_model=ALPHA), ops=5_000_000.0,
                ts="2026-01-02 10:00:00"),
        ]
        xml_out = tmp_path / "mixed.xml"
        yaml_out = tmp_path / "mixed.yaml"
        XmlExporter.export(payload, str(xml_out))
        YamlExporter.export(payload, str(yaml_out))
        assert "<schema_version>1</schema_version>" in xml_out.read_text()
        assert "<schema_version>2</schema_version>" in xml_out.read_text()
        assert "schema_version: 1" in yaml_out.read_text()
        assert "schema_version: 2" in yaml_out.read_text()
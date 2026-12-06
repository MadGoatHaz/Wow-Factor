"""R-03/R-09 — score screens consume the nested contract (plan §5.2).

Proves, through real pilots against a real on-disk nested corpus:

1. ScoresScreen OPENS and RENDERS rows in both modes (V3/V4: the old
   ``add_row(..., style=...)`` raised TypeError and the screen was removed
   during row rendering — Best Scores never opened with real data);
2. rows show REAL cpu/platform values (V12: flat reads showed
   "Unknown"/"Unknown" on every row);
3. rank cells carry the medal glyph + ordinal text (plan §2.6);
4. search by CPU model, platform, AND timestamp matches (the audit's
   DATA_CONTRACT defect: flat field lists never matched CPU/platform);
5. re-render after filtering / page changes never raises DuplicateKey (V8).

The pre-revamp file drove ``ViewBestScoresScreen`` / ``ViewAllScoresScreen``
through a ``screen_nav_stack`` fixture (LoadingOverlay push/pop) — both
screens and the overlay are gone; the consolidated ScoresScreen is the
subject now.
"""

from __future__ import annotations

import re

import pytest
from textual.widgets import DataTable, Input, RadioButton

from conftest import NESTED_CORPUS_AMD, NESTED_CORPUS_APPLE, NESTED_CORPUS_INTEL
from conftest import pause_until, pilot_app, wowfactor_app
from ui.screens.scores import PAGE_SIZE, ScoresScreen

AMD = NESTED_CORPUS_AMD
INTEL = NESTED_CORPUS_INTEL
APPLE = NESTED_CORPUS_APPLE


def table_rows(table: DataTable) -> list[dict[str, str]]:
    """Public-API row dump: {column key: cell text} per row."""
    return [
        {key: str(table.get_cell(row_key, key)) for key in table.columns}
        for row_key in table.rows
    ]


async def _loaded_scores(pilot, screen, *, mode: str = "best"):
    """Wait for the threaded load, then switch mode if needed."""
    await pause_until(pilot, lambda: screen._loaded)
    if mode == "all":
        screen.query_one("#mode_all", RadioButton).value = True
        await pilot.pause()


async def search_screen(pilot, screen, term: str) -> None:
    """Drive the search Input through the keyboard (real event path)."""
    search = screen.query_one("#search_input", Input)
    await pilot.click("#search_input")
    search.value = term
    await pilot.press("enter")  # Input.Submitted -> on_input_submitted
    await pilot.pause()


class TestBestScoresRendersNestedValues:
    """V3/V4/V12 regression: the screen opens and shows real values."""

    async def test_screen_stays_mounted_and_renders_rows(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen)

            # V4 regression: the old screen crashed during row rendering and
            # was REMOVED from the stack. It must still be the active screen.
            assert isinstance(pilot.app.screen, ScoresScreen), (
                "screen crashed/removed during rendering (the V3 add_row bug?)"
            )

            table = screen.query_one("#scores_table", DataTable)
            rows = table_rows(table)
            # Three machines: APPLE/darwin (best 1M), AMD/linux (950k),
            # INTEL/Windows (880k) — ranked desc.
            assert len(rows) == 3
            assert rows[0]["processor_model"] == APPLE
            assert rows[0]["platform"] == "darwin"
            assert rows[1]["processor_model"] == AMD
            assert rows[1]["platform"] == "linux"
            assert rows[2]["processor_model"] == INTEL
            assert rows[2]["platform"] == "Windows"

            # V12 regression: no "Unknown" fallbacks anywhere.
            for row in rows:
                assert row["processor_model"] != "Unknown"
                assert row["platform"] != "Unknown"

    async def test_rank_cells_carry_medal_glyphs(self, nested_results_corpus):
        from ui.screens.scores import RANK_LABELS

        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen)
            table = screen.query_one("#scores_table", DataTable)
            rows = table_rows(table)
            # R-14: rank cells carry the color-rank-* token as runtime markup
            # (DataTable cells cannot take CSS classes); the glyph + ordinal
            # remain the primary signal, so strip the markup before comparing.
            strip = lambda cell: re.sub(r"\[[^\]]*\]", "", cell)
            assert strip(rows[0]["rank"]) == RANK_LABELS[1]  # "1ST ▮"
            assert strip(rows[1]["rank"]) == RANK_LABELS[2]  # "2ND ▮"
            assert strip(rows[2]["rank"]) == RANK_LABELS[3]  # "3RD ▮"
            assert "▮" in rows[0]["rank"]

    async def test_search_matches_cpu_platform_and_timestamp(
        self, nested_results_corpus
    ):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen)
            table = screen.query_one("#scores_table", DataTable)

            # CPU model substring (case-insensitive).
            await search_screen(pilot, screen, "ryzen")
            rows = table_rows(table)
            assert len(rows) == 1 and rows[0]["processor_model"] == AMD

            # Platform substring.
            await search_screen(pilot, screen, "WINDOWS")
            rows = table_rows(table)
            assert len(rows) == 1 and rows[0]["platform"] == "Windows"

            # Timestamp substring (the AMD best run is 2026-01-02).
            await search_screen(pilot, screen, "2026-01-02")
            rows = table_rows(table)
            assert len(rows) == 1 and rows[0]["processor_model"] == AMD

            # No match -> empty table, screen still alive.
            await search_screen(pilot, screen, "zzz-nothing")
            assert table_rows(table) == []
            assert isinstance(pilot.app.screen, ScoresScreen)

            # Clearing the search restores the full dataset.
            await search_screen(pilot, screen, "")
            assert len(table_rows(table)) == 3

    async def test_filter_re_render_does_not_crash(self, nested_results_corpus):
        """V8/DuplicateKey regression: re-rendering after a filter must work."""
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen)
            # Two consecutive filters re-run add_column on the same table;
            # the old clear() (which keeps columns) raised DuplicateKey here.
            await search_screen(pilot, screen, "apple")
            await search_screen(pilot, screen, "intel")
            await search_screen(pilot, screen, "")
            table = screen.query_one("#scores_table", DataTable)
            assert len(table_rows(table)) == 3
            # R-18: 6 original columns + the per-row Version (score-scale) column.
            assert len(table.columns) == 7


class TestAllScoresRendersNestedValues:
    """ALL-RUNS mode: real values, real search, pagination-safe re-render."""

    async def test_rows_show_real_values(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen, mode="all")

            assert isinstance(pilot.app.screen, ScoresScreen)
            table = screen.query_one("#scores_table", DataTable)
            rows = table_rows(table)
            assert len(rows) == 5
            # Sorted newest-first by parsed timestamp.
            assert rows[0]["timestamp"] == "2026-01-05 10:00:00"
            assert rows[0]["processor_model"] == APPLE
            assert rows[-1]["timestamp"] == "2026-01-01 10:00:00"
            for row in rows:
                assert row["processor_model"] != "Unknown"
                assert row["platform"] != "Unknown"

    async def test_search_matches_cpu_and_platform(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen, mode="all")
            table = screen.query_one("#scores_table", DataTable)

            await search_screen(pilot, screen, "m2 pro")
            rows = table_rows(table)
            assert len(rows) == 2
            assert all(r["processor_model"] == APPLE for r in rows)

            await search_screen(pilot, screen, "darwin")
            rows = table_rows(table)
            assert len(rows) == 2

            await search_screen(pilot, screen, "2026-01-03")
            rows = table_rows(table)
            assert len(rows) == 1 and rows[0]["processor_model"] == INTEL

            await search_screen(pilot, screen, "")
            assert len(table_rows(table)) == 5

    async def test_page_navigation_rerenders_without_crash(
        self, nested_results_corpus, monkeypatch
    ):
        """Page changes re-run add_column — must not raise DuplicateKey (V8)."""
        import ui.screens.scores as scores_module

        # Force a multi-page corpus view: shrink the page size, re-render.
        monkeypatch.setattr(scores_module, "PAGE_SIZE", 2)

        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen, mode="all")
            assert screen.total_pages == 3  # 5 records / 2 per page

            screen.action_next_page()
            await pilot.pause()
            rows = table_rows(screen.query_one("#scores_table", DataTable))
            assert len(rows) == 2  # page 2 holds records 3-4

            screen.action_first_page()
            await pilot.pause()
            rows = table_rows(screen.query_one("#scores_table", DataTable))
            assert len(rows) == 2
            assert rows[0]["timestamp"] == "2026-01-05 10:00:00"

    async def test_best_and_all_modes_share_one_column_set(
        self, nested_results_corpus
    ):
        """The merge promise (plan §4.3): same table, same columns, both modes."""
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _loaded_scores(pilot, screen)
            table = screen.query_one("#scores_table", DataTable)
            best_columns = {key for key in table.columns}
            best_rows = len(table_rows(table))

            await _loaded_scores(pilot, screen, mode="all")
            all_columns = {key for key in table.columns}
            all_rows = len(table_rows(table))

            assert best_columns == all_columns
            assert best_rows == 3   # one row per machine
            assert all_rows == 5    # every result
            assert best_rows != all_rows
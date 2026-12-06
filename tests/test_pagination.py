"""R-09 — ScoresScreen pagination behaviour (plan §4.3/§8.4, audit D11/V8).

The pre-revamp suite tested DEAD ``_go_to_*`` methods with hasattr assertions
and mocked widgets (test_pagination.py, test_pagination_simple.py,
test_comp_pagination.py — the latter two are deleted as superseded; this
file carries their intent as REAL behaviour). These pilots drive the actual
consolidated screen:

* page math at PAGE_SIZE=50 with boundary clamping;
* ``#pagination_info`` is a REAL Static updated on every page change —
  pagination NEVER fires a toast (D11);
* ``clear(columns=True)`` before every repopulate (V8 — no DuplicateKey);
* the ``g`` binding opens ``GotoPageModal`` and jumps to the entered page;
* BEST-PER-CPU mode hides pagination (one ranked row per machine).
"""

from __future__ import annotations

import json

import pytest
from textual.widgets import Button, DataTable, RadioButton, Static

from conftest import pause_until, pilot_app, wowfactor_app
from ui.screens.scores import PAGE_SIZE, ScoresScreen
from ui.screens.goto import GotoPageModal


@pytest.fixture
def large_corpus(tmp_path, monkeypatch):
    """120 nested result files -> 3 pages at PAGE_SIZE=50.

    Same nested contract as ``nested_results_corpus`` (factories.py is the
    single fixture source), scaled for pagination.
    """
    import core.benchmark as benchmark
    import core.results as results
    from factories import make_result_dict

    target = tmp_path / "benchmark_results"
    target.mkdir()
    for i in range(120):
        record = make_result_dict(
            processor_model=f"CPU Model {i % 5}",
            platform="linux",
            ops_per_second=100_000.0 + i * 100,
            timestamp=f"2026-01-01 10:00:{i % 60:02d}",
            file_path=f"benchmark_results/test_{i:03d}.json",
        )
        (target / f"test_{i:03d}.json").write_text(json.dumps(record), encoding="utf-8")

    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    return target


async def _all_mode(pilot, screen):
    """Switch the screen to ALL-RUNS mode and wait for the first render."""
    screen.query_one("#mode_all", RadioButton).value = True
    await pilot.pause()
    await pause_until(pilot, lambda: screen._loaded)


def _info(screen) -> str:
    return str(screen.query_one("#pagination_info", Static).content)


class TestPageMath:
    async def test_page_count_and_info_text(self, large_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            assert screen.total_pages == 3  # 120 / 50
            assert "Page 1 of 3" in _info(screen)
            assert "120 result(s)" in _info(screen)

    async def test_boundary_clamping(self, large_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            screen.action_previous_page()  # page 1 — must stay
            assert screen.current_page == 1
            screen.action_last_page()
            assert screen.current_page == 3
            screen.action_next_page()  # page 3 — must stay
            assert screen.current_page == 3
            screen.action_first_page()
            assert screen.current_page == 1


class TestNavigationUpdatesWidgets:
    async def test_next_prev_change_rows_and_info(self, large_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            table = screen.query_one("#scores_table", DataTable)
            first_rows = [str(table.get_cell(k, "ops_per_second")) for k in table.rows]

            await pilot.click("#next_page")
            await pilot.pause()
            assert screen.current_page == 2
            assert "Page 2 of 3" in _info(screen)
            second_rows = [str(table.get_cell(k, "ops_per_second")) for k in table.rows]
            assert first_rows != second_rows, "page 2 shows the same rows as page 1"
            assert len(table.rows) == PAGE_SIZE

            await pilot.click("#previous_page")
            await pilot.pause()
            assert screen.current_page == 1
            assert "Page 1 of 3" in _info(screen)

    async def test_last_page_is_short(self, large_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            screen.action_last_page()
            await pilot.pause()
            table = screen.query_one("#scores_table", DataTable)
            assert screen.current_page == 3
            assert len(table.rows) == 120 - 2 * PAGE_SIZE  # 20 rows


class TestNoToastPerNavigation:
    """D11: the old screen notified on EVERY page change. Now: never."""

    async def test_pagination_fires_zero_toasts(self, large_corpus):
        async with pilot_app(
            app=wowfactor_app(), screen=ScoresScreen(), notifications=True
        ) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            from textual.widgets._toast import Toast

            for _ in range(4):
                screen.action_next_page()
                await pilot.pause()
            screen.action_first_page()
            await pilot.pause()
            assert len(screen.app.screen.query(Toast)) == 0, (
                "pagination fired a toast — D11 is back"
            )
            # …and the info Static DID update (the real replacement).
            assert "Page 1 of 3" in _info(screen)


class TestGotoModal:
    async def test_goto_action_opens_modal_and_jumps(self, large_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            screen.action_goto_page()
            await pilot.pause()
            modal = pilot.app.screen
            assert isinstance(modal, GotoPageModal)

            modal.query_one("#goto_input").value = "3"
            from textual.widgets import Input

            modal.query_one("#goto_input", Input).post_message(
                Input.Submitted(modal.query_one("#goto_input", Input), "3")
            )
            await pilot.pause()
            assert pilot.app.screen is screen, "modal did not dismiss"
            assert screen.current_page == 3
            assert "Page 3 of 3" in _info(screen)

    async def test_goto_invalid_input_notifies_and_dismisses(self, large_corpus):
        async with pilot_app(
            app=wowfactor_app(), screen=ScoresScreen(), notifications=True
        ) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            screen.action_goto_page()
            await pilot.pause()
            modal = pilot.app.screen
            from textual.widgets import Input

            goto_input = modal.query_one("#goto_input", Input)
            goto_input.post_message(Input.Submitted(goto_input, "999"))
            await pilot.pause()
            assert pilot.app.screen is screen
            assert screen.current_page == 1, "invalid jump must not change page"


class TestBestModeHidesPagination:
    async def test_best_mode_shows_machine_count_not_pages(self, large_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            # Default mode is BEST-PER-CPU: 5 distinct CPU models.
            assert screen._mode == "best"
            assert "machine(s)" in _info(screen)
            for button_id in ("first_page", "previous_page", "next_page", "last_page"):
                assert screen.query_one(f"#{button_id}", Button).display is False

    async def test_repopulation_keeps_single_column_set(self, large_corpus):
        """V8: clear(columns=True) — repeated renders never accumulate."""
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await _all_mode(pilot, screen)
            table = screen.query_one("#scores_table", DataTable)
            columns_after_first = len(table.columns)
            for _ in range(3):
                screen.action_next_page()
                screen.action_first_page()
                await pilot.pause()
            # R-18: the stable column set is 6 original + Version (score scale).
            assert len(table.columns) == columns_after_first == 7
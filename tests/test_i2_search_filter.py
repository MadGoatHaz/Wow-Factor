"""R-09 — search behaviour on the consolidated ScoresScreen (chunk I2 intent).

The pre-revamp file tested ``ViewBestScoresScreen._filter_scores`` (deleted)
and ``ExportMenuScreen`` (deleted with R-07 — covered by
test_export_functionality.py / test_export_improvements.py). What remains
unique to this chunk is the D10 fix itself:

* search is LIVE and DEBOUNCED 250 ms — ``Input.Changed`` re-arms a single
  ``Timer`` (``Timer.stop()`` + re-set; runtime-verified in
  work/scratch/probe_debounce_verified2.log — Textual 8.2.8 has no
  name-based timer replacement, and ``Timer`` has no ``.cancel()``);
* filtering is IN MEMORY via ``core.results.filter_results`` — a keystroke
  never re-scans the disk (``load_results`` runs once, on the loader worker);
* Enter (``Input.Submitted``) applies immediately;
* the filter matches CPU model, platform AND timestamp (the audit's
  DATA_CONTRACT defect — flat field lists never matched CPU/platform).

Cross-references: row-level search outcomes are asserted in
test_result_consumption.py; pagination interaction in test_pagination.py.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from textual.widgets import Input

from conftest import pause_until, pilot_app, wowfactor_app
from ui.screens.scores import SEARCH_DEBOUNCE_SECONDS, ScoresScreen


@pytest.fixture
def search_spy(monkeypatch, nested_results_corpus):
    """Spy on the in-memory filter + the disk loader of the scores module."""
    import ui.screens.scores as scores_module

    filter_calls = MagicMock(wraps=scores_module.filter_results)
    monkeypatch.setattr(scores_module, "filter_results", filter_calls)

    load_calls = MagicMock(wraps=scores_module.load_results)
    monkeypatch.setattr(scores_module, "load_results", load_calls)
    return filter_calls, load_calls


class TestSearchWiring:
    async def test_search_input_exists_with_placeholder(self):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            search = screen.query_one("#search_input", Input)
            assert search.placeholder  # honest affordance

    async def test_disk_is_scanned_once_not_per_keystroke(
        self, search_spy, nested_results_corpus
    ):
        filter_calls, load_calls = search_spy
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            load_calls.assert_called_once()  # the loader worker's single pass
            base = filter_calls.call_count   # initial render applied once

            # Three keystrokes -> debounce coalesces to ONE filter pass.
            search = screen.query_one("#search_input", Input)
            for ch in "abc":
                search.value += ch
                screen.on_input_changed(
                    Input.Changed(search, search.value)
                )
            await pilot.pause(SEARCH_DEBOUNCE_SECONDS + 0.15)
            assert filter_calls.call_count == base + 1, (
                f"debounce added {filter_calls.call_count - base} filter "
                "passes — keystrokes are not coalesced (D10 regression)"
            )
            # Still exactly one disk scan — filtering is in-memory.
            load_calls.assert_called_once()

    async def test_enter_applies_immediately(self, search_spy, nested_results_corpus):
        filter_calls, _ = search_spy
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            search = screen.query_one("#search_input", Input)
            search.value = "apple"
            screen.on_input_submitted(Input.Submitted(search, "apple"))
            await pilot.pause()
            assert filter_calls.call_count >= 1
            last_term = filter_calls.call_args[0][1]
            assert last_term == "apple"

    async def test_debounce_window_is_250ms(self):
        """The plan-mandated window (D10) — asserted from the constant."""
        assert SEARCH_DEBOUNCE_SECONDS == 0.25


class TestFilterCoversContractFields:
    """The audit's DATA_CONTRACT defect: search must match CPU/platform/time."""

    async def test_filter_results_matches_nested_fields(self):
        from core.results import filter_results
        from factories import make_result

        results = [
            make_result(processor_model="AMD Ryzen 9 5950X", platform="linux",
                        ops_per_second=950_000, timestamp="2026-01-02 10:00:00"),
            make_result(processor_model="Apple M2 Pro", platform="darwin",
                        ops_per_second=1_000_000, timestamp="2026-01-05 10:00:00"),
            make_result(processor_model="Intel Core i9-13900K", platform="Windows",
                        ops_per_second=880_000, timestamp="2026-01-03 10:00:00"),
        ]
        assert len(filter_results(results, "ryzen")) == 1
        assert len(filter_results(results, "DARWIN")) == 1  # case-insensitive
        assert len(filter_results(results, "2026-01-03")) == 1
        assert filter_results(results, "") == results
        assert filter_results(results, "zzz") == []
"""R-09 — ScoresScreen states and mode behaviour (plan §4.3/§8.4).

Complements test_result_consumption.py (nested rendering, search) and
test_pagination.py (page math, goto). This file covers the screen's STATE
machine:

* BEST-PER-CPU | ALL-RUNS mode toggle (radio click AND the ``m`` action);
* the EMPTY state (zero valid results -> honest message + a way forward);
* the ERROR state (load failure -> inline banner, never a bare toast);
* the corrupt-file note (typed ResultIndex counts);
* ``g`` in BEST mode explains that pagination is inactive there (the old
  stub notified "needs implementation" — a dead feature advert);
* the run-benchmark button navigates to the run screen.
"""

from __future__ import annotations

import json

import pytest
from textual.widgets import Button, DataTable, RadioButton, Static

from conftest import NESTED_CORPUS_AMD, pause_until, pilot_app, wowfactor_app
from ui.screens.scores import ScoresScreen


def _write_valid(path, cpu="AMD Ryzen 9", ops=950_000.0, ts="2026-01-02 10:00:00"):
    payload = {
        "timestamp": ts,
        "duration_seconds": 1.0,
        "total_operations": int(ops),
        "ops_per_second": ops,
        "num_threads": 1,
        "system": {"processor_model": cpu, "platform": "linux"},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture
def empty_corpus(tmp_path, monkeypatch):
    import core.benchmark as benchmark
    import core.results as results

    target = tmp_path / "empty_results"
    target.mkdir()
    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    return target


class TestModeToggle:
    async def test_radio_click_switches_modes_and_row_counts(
        self, nested_results_corpus
    ):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            table = screen.query_one("#scores_table", DataTable)
            assert screen._mode == "best"
            assert table.row_count == 3  # one row per machine

            await pilot.click("#mode_all")
            await pilot.pause()
            assert screen._mode == "all"
            assert table.row_count == 5  # every result

            await pilot.click("#mode_best")
            await pilot.pause()
            assert screen._mode == "best"
            assert table.row_count == 3

    async def test_m_action_toggles_mode(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            assert screen._mode == "best"
            screen.action_toggle_mode()
            await pilot.pause()
            assert screen._mode == "all"
            screen.action_toggle_mode()
            await pilot.pause()
            assert screen._mode == "best"

    async def test_mode_toggle_preserves_search_term(self, nested_results_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            search = screen.query_one("#search_input")
            search.value = "apple"
            screen.on_input_submitted(
                type("S", (), {"input": search, "stop": lambda self: None})()
            )
            await pilot.pause()
            # The filter applies to the CURRENT mode's dataset.
            best_rows = screen.query_one("#scores_table", DataTable).row_count
            assert best_rows == 1  # APPLE in best mode
            screen.action_toggle_mode()
            await pilot.pause()
            all_rows = screen.query_one("#scores_table", DataTable).row_count
            assert all_rows == 2  # APPLE's two runs in ALL mode


class TestEmptyState:
    async def test_empty_corpus_shows_message_and_run_button(self, empty_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            status = screen.query_one("#status_display", Static)
            assert status.display is True
            assert "NO RESULTS" in str(status.content)
            run_btn = screen.query_one("#run_benchmark_button", Button)
            assert run_btn.display is True

    async def test_run_button_navigates_to_the_run_screen(self, empty_corpus):
        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            screen.query_one("#run_benchmark_button", Button).post_message(
                Button.Pressed(screen.query_one("#run_benchmark_button", Button))
            )
            await pilot.pause()
            from ui.screens.benchmark import BenchmarkScreen

            assert isinstance(pilot.app.screen, BenchmarkScreen)


class TestErrorState:
    async def test_load_failure_renders_inline_banner(self, monkeypatch):
        import ui.screens.scores as scores_module

        def broken_load():
            raise OSError("disk unreadable (simulated)")

        monkeypatch.setattr(scores_module, "load_results", broken_load)

        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            status = screen.query_one("#status_display", Static)
            assert status.display is True
            content = str(status.content)
            assert "✘" in content and "disk unreadable" in content, (
                "load failure must render the REAL error inline (D23)"
            )


class TestCorruptNote:
    async def test_corrupt_files_are_counted_and_noted(self, tmp_path, monkeypatch):
        import core.benchmark as benchmark
        import core.results as results

        target = tmp_path / "mixed_results"
        target.mkdir()
        _write_valid(target / "valid.json")
        (target / "corrupt.json").write_text("{not json", encoding="utf-8")
        monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
        monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
        monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))

        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            note = screen.query_one("#data_note", Static)
            assert "visible" in note.classes
            assert "1 corrupt" in str(note.content)
            # The valid result still renders.
            assert screen.query_one("#scores_table", DataTable).row_count == 1


class TestGotoInBestMode:
    async def test_goto_explains_pagination_is_inactive(self, nested_results_corpus):
        """The old stub advertised a dead feature; now it explains the mode."""
        async with pilot_app(
            app=wowfactor_app(), screen=ScoresScreen(), notifications=True
        ) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            assert screen._mode == "best"
            screen.action_goto_page()
            await pilot.pause()
            # No modal in best mode…
            assert not isinstance(pilot.app.screen, __import__(
                "ui.screens.goto", fromlist=["GotoPageModal"]
            ).GotoPageModal)
            # …and the explanation is a toast, not silence.
            from textual.widgets._toast import Toast

            messages = " ".join(
                str(t._notification.message)
                for t in screen.app.screen.query(Toast)
            )
            assert "ALL-RUNS" in messages
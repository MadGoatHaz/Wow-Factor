"""R-03 behaviour tests — CompareCPUScreen data contract (plan §8.4).

THE regression test for the always-empty dropdowns (audit V12): the old screen
read ``score.get("processor_model")`` — a FLAT key that never exists in the
nested on-disk shape — so both CPU Selects were permanently empty and the
headline Compare CPU feature was non-functional. These pilots drive the REAL
screen against a REAL on-disk nested corpus (written by the same shape
``core.benchmark.save_benchmark_results`` produces) and prove:

1. both Selects populate with the corpus's actual CPU models;
2. selecting two CPUs and clicking Compare renders the stats table;
3. repeated compares do not accumulate columns (V8: ``clear()`` keeps
   columns; the fix is ``clear(columns=True)``).

R-13 extends this file with the verdict-banner UX (winner, delta %, chart).
"""

from __future__ import annotations

import pytest
from textual.widgets import DataTable, Select
from textual.widgets.select import InvalidSelectValueError

from conftest import (
    NESTED_CORPUS_AMD,
    NESTED_CORPUS_APPLE,
    NESTED_CORPUS_INTEL,
    pause_until,
    pilot_app,
    wowfactor_app,
)

AMD = NESTED_CORPUS_AMD
INTEL = NESTED_CORPUS_INTEL
APPLE = NESTED_CORPUS_APPLE


def table_rows(table: DataTable) -> list[dict[str, str]]:
    """Public-API row dump: {column key: cell text} per row."""
    return [
        {key: str(table.get_cell(row_key, key)) for key in table.columns}
        for row_key in table.rows
    ]


class TestCompareCPUDropdownPopulation:
    """The dropdowns MUST populate from nested data (the V12 defect)."""

    async def test_both_selects_populate_from_nested_results_corpus(self, nested_results_corpus):
        from textual.widgets import Static

        from ui.screens.views.charts import CompareCPUScreen

        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            # R-05: population runs on a threaded worker — wait for it.
            await pause_until(pilot, lambda: screen.available_cpus != [])

            first = screen.query_one("#first_cpu_select", Select)
            second = screen.query_one("#second_cpu_select", Select)

            # Screen state sourced from the typed core.results accessors.
            expected = sorted([AMD, INTEL, APPLE])
            assert screen.available_cpus == expected

            # BEHAVIOURAL proof (no private-API reads): a Select only accepts
            # values present in its options. Under the old flat-read bug both
            # dropdowns held only the "No CPUs available" placeholder, so
            # these assignments raised InvalidSelectValueError.
            first.value = AMD
            second.value = INTEL
            await pilot.pause()
            assert first.value == AMD
            assert second.value == INTEL

            # The loading hint must be gone once population succeeds.
            assert screen.query_one("#loading_display", Static).display is False

    async def test_empty_corpus_keeps_placeholder_and_rejects_selection(
        self, monkeypatch
    ):
        """Negative control: with no results the placeholder is the only option.

        Proves population is data-driven: an empty corpus yields the
        placeholder, and real CPU names are then NOT selectable.
        """
        import ui.screens.views.charts as charts_module
        from ui.screens.views.charts import CompareCPUScreen

        monkeypatch.setattr(charts_module, "load_results", lambda *a, **k: [])

        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            from textual.widgets import Static

            loading = screen.query_one("#loading_display", Static)
            # The empty corpus resolves to the honest empty-state banner on
            # the same status widget (R-05 inline skeleton pattern).
            await pause_until(
                pilot,
                lambda: "FEWER THAN 2" in str(loading.content),
            )
            assert screen.available_cpus == []
            first = screen.query_one("#first_cpu_select", Select)
            with pytest.raises(InvalidSelectValueError):
                first.value = AMD


class TestCompareButtonFlow:
    """Selecting CPUs and comparing renders the stats table end-to-end."""

    async def test_compare_renders_stats_table(self, nested_results_corpus):
        from ui.screens.views.charts import CompareCPUScreen

        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])

            first = screen.query_one("#first_cpu_select", Select)
            second = screen.query_one("#second_cpu_select", Select)
            first.value = AMD
            second.value = INTEL
            await pilot.pause()

            await pilot.click("#compare_button")
            await pilot.pause()

            table = screen.query_one("#comparison_table", DataTable)
            rows = table_rows(table)
            assert len(rows) == 5, "expected the 5 metric rows"
            labels = [row["metric"] for row in rows]
            assert "Average OPS/sec" in labels
            # Column labels carry the selected CPU names.
            column_labels = {str(col.label) for col in table.columns.values()}
            assert AMD in column_labels
            assert INTEL in column_labels

            # AMD ran twice (900k, 950k -> avg 925k) vs Intel 880k once:
            # the average row must show AMD's higher number in the cpu1 cell.
            avg_row = next(r for r in rows if r["metric"] == "Average OPS/sec")
            assert "925.00K" in avg_row["cpu1"]
            assert "880.00K" in avg_row["cpu2"]

    async def test_repeated_compare_does_not_accumulate_columns(self, nested_results_corpus):
        """V8 regression: clear() keeps columns -> DuplicateKey on re-add."""
        from ui.screens.views.charts import CompareCPUScreen

        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])

            first = screen.query_one("#first_cpu_select", Select)
            second = screen.query_one("#second_cpu_select", Select)
            first.value = AMD
            second.value = INTEL

            table = screen.query_one("#comparison_table", DataTable)
            for _ in range(3):
                await pilot.click("#compare_button")
                await pilot.pause()

            # R-13 added the Δ % column: metric + cpu1 + cpu2 + delta = 4.
            assert len(table.columns) == 4, (
                f"columns accumulated across compares: {list(table.columns)}"
            )
            assert len(table_rows(table)) == 5

    async def test_compare_without_selection_warns_and_renders_nothing(
        self, nested_results_corpus
    ):
        """No selection -> warning path, table stays empty (no crash)."""
        from ui.screens.views.charts import CompareCPUScreen

        async with pilot_app(app=wowfactor_app(), screen=CompareCPUScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen.available_cpus != [])
            await pilot.click("#compare_button")
            await pilot.pause()
            table = screen.query_one("#comparison_table", DataTable)
            assert len(table_rows(table)) == 0
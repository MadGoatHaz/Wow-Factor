"""ScoresScreen — the consolidated comparison surface (R-09, plan §4.3).

Merges ``ViewBestScoresScreen`` and ``ViewAllScoresScreen`` (near-duplicates:
same table, same search, same export path) into ONE screen with a mode toggle:

* ``BEST-PER-CPU`` — one ranked row per CPU (medal glyph + ordinal text for
  the top three, never color alone — plan §2.6);
* ``ALL-RUNS`` — every result, paginated 50/page with a REAL
  ``#pagination_info`` Static (no per-page toast — audit D11) and a
  ``GotoPageModal`` behind the ``g`` binding.

Fixes landed here:
  * D10 — search is live AND debounced 250 ms (``Input.Changed`` +
    ``Timer.stop()`` re-arm pattern; runtime-verified in
    work/scratch/probe_debounce_verified2.log), filtering IN MEMORY via
    ``core.results.filter_results`` — never a disk rescan per keystroke;
  * D11 — pagination info is a real widget updated on every page change;
  * D2/D23 — export goes through ``core.exporters.export_results`` (one path,
    ``data/exports/``, timestamped names, all four formats, real error text);
    the dead ``_go_to_*`` methods, the ``_update_pagination_display`` no-op
    stub, and the per-page toast are deleted;
  * V3/V4 — medal rendering via glyph markup, ``clear(columns=True)`` before
    every repopulate (V8);
  * R-05 — disk reads run on a threaded worker with an inline skeleton; the
    racy ``LoadingOverlay`` push/pop is gone;
  * R-18 (score-version honesty) — every row carries a Version (score-scale)
    column; BEST-PER-CPU ranks WITHIN each schema-version block (``best_per_cpu``
    is version-aware, medals restart per block) so a v1 (legacy, warmup-diluted)
    run is never presented as outranking — or being outranked by — a v2 (current)
    run; a mixed corpus shows an explicit "scales are NOT comparable" warning;
  * D-03 — the scale disclosure (``#version_note``) and the suspect-score
    warning (``#suspect_note``) are TWO widgets. They used to share one, so the
    suspect branch — which always ran second — overwrote the scale legend and
    the R-18 disclosure was never shown on a single-scale corpus;
  * D-10 — no class-toggled widget carries an inline ``display`` attribute. An
    inline style outranks a class rule, so the mount-time ``display = False``
    made ``add_class("visible")`` a permanent no-op and both honesty notes
    (corrupt-file count, scale legend) were written and never painted.
"""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.timer import Timer
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    RadioButton,
    RadioSet,
    Select,
    Static,
)

from core.benchmark import format_large_number
from core.exporters import export_results
from core.results import (
    BenchmarkResult,
    ResultCounts,
    best_per_cpu,
    filter_results,
    get_index,
    is_plausible,
    load_results,
    schema_version_label,
    split_plausible,
)

from ui.layout_utils import LayoutOptimizer
from ui.shared import app_gradient_ramp, colorize_text_gradient, theme_token, WowFactorHeader

from .base_screen import BaseScreen
from .goto import GotoPageModal

#: Rank cell labels for the top three (plan §2.6: glyph + text, never color
#: alone). Color-rank tokens resolve from the ACTIVE theme (markup cannot
#: resolve $names at runtime — verified in R-03/R-14).
RANK_LABELS = {1: "1ST ▮", 2: "2ND ▮", 3: "3RD ▮"}

#: Rows per page in ALL-RUNS mode (plan §4.3).
PAGE_SIZE = 50

#: Search debounce window in seconds (plan §4.3; verified coalescing).
SEARCH_DEBOUNCE_SECONDS = 0.25

#: R-18: the mixed-scale warning shown whenever a corpus carries BOTH schema
#: versions. v1 (legacy) and v2 (current) ``ops_per_second`` values are NOT on
#: one scale — a v2 score is ``(warmup + measured) / measured`` times a v1 score
#: of the same run (R-17 / MATH-01) — so placing them in one ranking would
#: present the denominator fix as a 1x-6x hardware "improvement".
MIXED_SCALE_WARNING = (
    "⚠ MIXED SCORE SCALES — this corpus carries BOTH v1 (legacy) and v2 "
    "(current) results. They are NOT comparable: v2 uses the corrected "
    "measured-phase denominator (R-17), so identical hardware scores 1.08x-6x "
    "higher on v2. Rankings, medals, and trends are computed PER SCALE."
)


def _scale_counts(results: list[BenchmarkResult]) -> dict[int, int]:
    """How many results each schema version carries (R-18 note helper)."""
    counts: dict[int, int] = {}
    for result in results:
        counts[result.schema_version] = (
            counts.get(result.schema_version, 0) + 1
        )
    return counts


class ScoresScreen(BaseScreen):
    """Ranked, searchable, exportable score table (BEST-PER-CPU | ALL-RUNS)."""

    BINDINGS = [
        Binding("/", "focus_search", "Search"),
        Binding("g", "goto_page", "Go to page"),
        Binding("e", "export", "Export"),
        Binding("m", "toggle_mode", "Toggle mode"),
        Binding("pageup", "previous_page", "Previous page"),
        Binding("pagedown", "next_page", "Next page"),
        Binding("home", "first_page", "First page"),
        Binding("end", "last_page", "Last page"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._mode = "best"  # "best" | "all"
        self._all_results: list[BenchmarkResult] = []
        self._filtered: list[BenchmarkResult] = []
        self._counts: ResultCounts | None = None
        self.current_page = 1
        self.total_pages = 1
        self._search_timer: Timer | None = None
        self._exporting = False
        self._loaded = False

    # ------------------------------------------------------------------ UI

    def compose(self) -> ComposeResult:
        with Container(classes="data-screen"):
            yield WowFactorHeader(id="app-header")
            yield Static(
                colorize_text_gradient("SCORES", app_gradient_ramp(self.app)),
                classes="title",
            )
            with Horizontal(classes="scores-toolbar"):
                yield Input(
                    placeholder="Search CPU model, platform, or timestamp…",
                    id="search_input",
                )
                with RadioSet(id="score_mode", compact=True):
                    yield RadioButton(
                        "Best per CPU", id="mode_best", value=True
                    )
                    yield RadioButton("All runs", id="mode_all")
                yield Select(
                    [("CSV", "csv"), ("JSON", "json"), ("XML", "xml"), ("YAML", "yaml")],
                    value="csv",
                    id="export_format",
                )
                yield Button("Export", id="export_button", variant="primary")
            with Container(classes="pagination-container"):
                yield Static("", id="pagination_info", classes="pagination-info")
                with Horizontal(classes="pagination-buttons"):
                    yield Button("First", id="first_page", variant="default")
                    yield Button("Prev", id="previous_page", variant="default")
                    yield Button("Next", id="next_page", variant="default")
                    yield Button("Last", id="last_page", variant="default")
            yield Static("SCANNING RESULTS…", id="status_display")
            # FIX-D10: NO inline ``display = False`` at mount. These two
            # Statics are class-toggled (``.form-error``/``.version-note`` are
            # ``display: none`` in styles.tcss until ``.visible`` flips them),
            # and an INLINE style attribute BEATS a class rule — so hiding them
            # with the attribute made ``add_class("visible")`` a no-op and the
            # warning could never render. Stylesheet visibility is the ONLY
            # switch here (styles.tcss says the same thing: "toggle the CLASS,
            # never the attribute").
            yield Static("", id="data_note", classes="form-error")
            # R-18: score-scale disclosure. Two SEPARATE widgets (FIX-D03):
            # the scale legend and the suspect-score warning used to share
            # ``#version_note``, so whichever wrote second CLOBBERED the
            # first. On the user's real corpus (0 files carry ``schema_version``
            # -> a single v1 scale) the suspect branch fired second and the
            # scale legend was silently overwritten and never shown — which
            # defeats the whole R-18 safeguard, because R-18 exists precisely
            # because v1 and v2 scores are not comparable.
            yield Static("", id="version_note", classes="version-note")
            yield Static("", id="suspect_note", classes="version-note")
            yield DataTable(id="scores_table", classes="result-table", zebra_stripes=True)
            with Horizontal(classes="action-buttons"):
                yield Button(
                    "Run Benchmark", id="run_benchmark_button",
                    variant="primary",
                )
                yield Button("Back", id="back_to_main_menu", variant="default")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("SCORES")
        # FIX-D10: ``#data_note`` is NOT hidden here any more. It starts hidden
        # because ``.form-error`` is ``display: none`` in the stylesheet; the
        # inline ``display = False`` this replaced overrode the ``.visible``
        # class rule forever, so the corrupt-file note was written and never
        # painted (runtime-measured: work/scratch/uistateconfig/probe_before2.log
        # P2b — ``display = False``, ``styles.display = none``, classes already
        # contained ``visible``, text absent from the compositor output).
        self.query_one("#run_benchmark_button", Button).display = False
        # R-05: inline skeleton + threaded worker; no LoadingOverlay, no UI-thread scan.
        self.query_one("#status_display", Static).display = True
        self.query_one("#status_display", Static).update("SCANNING RESULTS…")
        self.run_worker(
            self._load_worker, thread=True, group="data_loading", exclusive=True
        )

    # ------------------------------------------------------------- loading

    def _load_worker(self) -> None:
        """Worker thread: stat-scan + parse via the typed ResultIndex contract."""
        try:
            results = load_results()
            counts = get_index().counts()
        except Exception as exc:  # surfaced, never swallowed (audit D23)
            self.app.call_from_thread(self._render_error, f"{type(exc).__name__}: {exc}")
            return
        self.app.call_from_thread(self._render_loaded, results, counts)

    def _render_loaded(
        self, results: list[BenchmarkResult], counts: ResultCounts
    ) -> None:
        self._loaded = True
        self._all_results = results
        self._counts = counts
        status = self.query_one("#status_display", Static)
        # CLOSE-OUT F-5: clear the content, not just the visibility. The widget
        # was hidden with display=False while still holding "SCANNING RESULTS…",
        # so ANY future re-show without an explicit update would paint a lie —
        # a permanent "scanning" banner over already-loaded data.
        status.update("")
        status.display = False

        # FIX-D10: class-only visibility. The old ``else: note.display = False``
        # re-applied the inline attribute that had already made the note
        # invisible at mount, so even a LATER corrupt file could not show it.
        note = self.query_one("#data_note", Static)
        if counts.corrupt:
            note.update(
                f"✘ {counts.corrupt} corrupt file(s) skipped — see Settings → Data"
            )
            note.add_class("visible")
        else:
            note.remove_class("visible")

        # R-18: score-scale indicator. A mixed v1/v2 corpus gets the explicit
        # warning; a single-scale corpus gets a one-line legend so the Version
        # column is never mysterious. Class-toggled (never .display — the R-14
        # lesson: inline display fights the stylesheet's .visible rule).
        #
        # FIX-D03: this widget now carries the SCALE disclosure ONLY. The
        # suspect-score warning moved to its own ``#suspect_note`` below, so
        # neither can overwrite the other.
        version_note = self.query_one("#version_note", Static)
        scale_counts = _scale_counts(results)
        if len(scale_counts) > 1:
            version_note.update(MIXED_SCALE_WARNING)
            version_note.add_class("visible")
        elif scale_counts:
            version, count = next(iter(scale_counts.items()))
            version_note.update(
                f"SCORE SCALE: all {count} result(s) are "
                f"{schema_version_label(version)}. v1 = legacy warmup-diluted "
                "scores (pre-R-17) · v2 = current corrected scores. The scales "
                "are NOT comparable across versions."
            )
            version_note.add_class("visible")
        else:
            version_note.remove_class("visible")

        if not results:
            # Empty state (plan §4.3): real content + a way forward.
            status.update("NO RESULTS — run a benchmark first")
            status.display = True
            self.query_one("#run_benchmark_button", Button).display = True
            self._filtered = []
            self._render_table()
            return

        # CLOSE-OUT §3.5: disclose impossible scores WHERE they are shown. The
        # top of the leaderboard is exactly where the user forms an opinion
        # about their hardware, so the count and the worst example belong here.
        #
        # FIX-D03: written to ``#suspect_note``, NOT to ``#version_note``. The
        # shared widget meant this always ran second and replaced the scale
        # legend — so on a single-scale corpus (the user's real 4056-file
        # corpus: 0 files carry ``schema_version``) the R-18 disclosure was
        # computed and then destroyed before it could be seen.
        suspect_note = self.query_one("#suspect_note", Static)
        _, suspect = split_plausible(results)
        if suspect:
            worst = max(suspect, key=lambda r: r.ops_per_second)
            suspect_note.update(
                f"⚠ {len(suspect)} result(s) are physically implausible and are "
                f"marked SUSPECT in the table — e.g. "
                f"{format_large_number(worst.ops_per_second)} ops/sec over "
                f"{worst.duration_seconds:.4f}s (window {worst.timestamp}). "
                "They are flagged, not deleted or re-scored: your stored history "
                "is untouched. Do not compare against them."
            )
            suspect_note.add_class("visible")
        else:
            suspect_note.remove_class("visible")

        self.query_one("#run_benchmark_button", Button).display = False
        self.current_page = 1
        self._apply_filter()

    def _render_error(self, message: str) -> None:
        self._loaded = True
        status = self.query_one("#status_display", Static)
        status.update(f"✘ Could not load scores — {message}")
        status.display = True

    # --------------------------------------------------------------- modes

    @on(RadioSet.Changed, "#score_mode")
    def _on_mode_changed(self, event: RadioSet.Changed) -> None:
        event.stop()
        mode = "all" if event.pressed.id == "mode_all" else "best"
        if mode != self._mode:
            self._mode = mode
            self.current_page = 1
            self._apply_filter()

    def action_toggle_mode(self) -> None:
        """``m`` — flip BEST-PER-CPU | ALL-RUNS (RadioSet handles the rest)."""
        target = "#mode_all" if self._mode == "best" else "#mode_best"
        self.query_one(target, RadioButton).value = True

    # -------------------------------------------------------------- search

    def on_input_changed(self, event: Input.Changed) -> None:
        """D10: live search, debounced 250 ms (Timer.stop + re-arm, verified)."""
        if event.input.id != "search_input":
            return
        if self._search_timer is not None:
            self._search_timer.stop()
        self._search_timer = self.set_timer(
            SEARCH_DEBOUNCE_SECONDS, self._debounced_filter
        )

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in the search box filters immediately (debounce skipped)."""
        if event.input.id == "search_input":
            event.stop()
            if self._search_timer is not None:
                self._search_timer.stop()
                self._search_timer = None
            self._debounced_filter()

    def _debounced_filter(self) -> None:
        self._search_timer = None
        self.current_page = 1
        self._apply_filter()

    def _search_term(self) -> str:
        return self.query_one("#search_input", Input).value.strip()

    # ------------------------------------------------------------- rendering

    def _dataset(self) -> list[BenchmarkResult]:
        """The unfiltered dataset for the active mode."""
        if self._mode == "best":
            return best_per_cpu(self._all_results)
        return sorted(self._all_results, key=lambda r: r.when, reverse=True)

    def _apply_filter(self) -> None:
        self._filtered = filter_results(self._dataset(), self._search_term())
        self.total_pages = max(
            1, (len(self._filtered) + PAGE_SIZE - 1) // PAGE_SIZE
        )
        if self.current_page > self.total_pages:
            self.current_page = self.total_pages
        self._render_table()

    def _render_table(self) -> None:
        table = self.query_one("#scores_table", DataTable)
        # V8: default clear() keeps columns -> DuplicateKey on re-add.
        table.clear(columns=True)
        table.add_column("Rank", key="rank")
        table.add_column("Version", key="version")  # R-18 per-row scale label
        table.add_column("CPU Model", key="processor_model")
        table.add_column("Platform", key="platform")
        table.add_column("Threads", key="num_threads")
        table.add_column("OPS/sec", key="ops_per_second")
        table.add_column("Timestamp", key="timestamp")

        if self._mode == "best":
            # R-18: medals rank WITHIN each schema-version block. best_per_cpu
            # returns version-major rows (current scale first), so the v2 block
            # leads and the v1 block's 1ST is a separate, never-comparable
            # leaderboard — a v1 row can never inherit a cross-scale position.
            ranked = self._version_block_ranks(self._filtered)
            start_rank = 1
        else:
            start_idx = (self.current_page - 1) * PAGE_SIZE
            end_idx = min(start_idx + PAGE_SIZE, len(self._filtered))
            ranked = [
                (start_idx + offset + 1, result)
                for offset, result in enumerate(
                    self._filtered[start_idx:end_idx]
                )
            ]
            start_rank = start_idx + 1

        for rank, result in ranked:
            table.add_row(*self._row_cells(rank, result))

        page_data = [result for _rank, result in ranked]
        self._optimize_table_columns(table, page_data, start_rank=start_rank)
        self._update_pagination_info()

    @staticmethod
    def _version_block_ranks(
        data: list[BenchmarkResult],
    ) -> list[tuple[int, BenchmarkResult]]:
        """``(rank-within-its-version-block, result)`` for version-major rows.

        R-18: ranks restart at 1 for every schema-version block, so no v1 row
        is presented as outranking (or being outranked by) a v2 row.
        """
        ranked: list[tuple[int, BenchmarkResult]] = []
        last_version: int | None = None
        rank_in_block = 0
        for result in data:
            if result.schema_version != last_version:
                last_version = result.schema_version
                rank_in_block = 1
            else:
                rank_in_block += 1
            ranked.append((rank_in_block, result))
        return ranked

    def _row_cells(self, rank: int, result: BenchmarkResult) -> list[str]:
        rank_label = str(rank)
        if self._mode == "best" and rank in RANK_LABELS:
            # Glyph + ordinal text stay primary; the color-rank token is the
            # redundant channel (plan §2.6), resolved from the ACTIVE theme.
            # R-18: `rank` is the rank WITHIN the row's own version block, so
            # the medal never implies a cross-scale position.
            rank_hex = theme_token(self.app, f"color-rank-{rank}")
            rank_label = f"[{rank_hex}]{RANK_LABELS[rank]}[/{rank_hex}]"
        # CLOSE-OUT §3.5: MARK, never mutate. A physically impossible record
        # (5 in the shipped corpus claim 20-68 BILLION ops/sec over a 0.0000 s
        # window) still ranks where it ranks — hiding or re-scoring it would
        # rewrite the user's history — but the row now SAYS it is suspect
        # instead of presenting "68040.93M" as the user's best.
        cpu_label = result.cpu_model or "Unknown"
        if not is_plausible(result):
            cpu_label = f"⚠ {cpu_label} [SUSPECT]"
        return [
            rank_label,
            f"v{result.schema_version}",  # R-18: per-row scale indicator
            cpu_label,
            result.platform or "Unknown",
            str(result.num_threads),
            format_large_number(result.ops_per_second),
            result.timestamp or "N/A",
        ]

    def _update_pagination_info(self) -> None:
        """D11: a REAL Static updated on every page change — never a toast."""
        info = self.query_one("#pagination_info", Static)
        if self._mode == "best":
            # R-18: best mode is one row per (machine, scale), so report both
            # the row count and the distinct-machine count — never imply the
            # rows are one leaderboard when they are per-scale blocks.
            machines = len({r.cpu_model for r in self._filtered})
            info.update(
                f"{len(self._filtered)} best score(s) · {machines} machine(s)"
            )
            for button_id in ("first_page", "previous_page", "next_page", "last_page"):
                self.query_one(f"#{button_id}", Button).display = False
            return
        for button_id in ("first_page", "previous_page", "next_page", "last_page"):
            self.query_one(f"#{button_id}", Button).display = True
        info.update(
            f"Page {self.current_page} of {self.total_pages} · "
            f"{len(self._filtered)} result(s)"
        )

    def _optimize_table_columns(
        self,
        table: DataTable,
        data: list[BenchmarkResult],
        start_rank: int = 1,
    ) -> None:
        """Single-pass O(n) column width optimization (shared by both modes)."""
        base_widths = {
            "rank": 8,
            "version": 8,
            "processor_model": 30,
            "platform": 25,
            "num_threads": 8,
            "ops_per_second": 14,
            "timestamp": 19,
        }
        view_rows = [
            {
                "rank": str(rank),
                "version": f"v{result.schema_version}",
                "processor_model": result.cpu_model,
                "platform": result.platform,
                "num_threads": str(result.num_threads),
                "ops_per_second": format_large_number(result.ops_per_second),
                "timestamp": result.timestamp,
            }
            for rank, result in enumerate(data, start=start_rank)
        ]
        calculated_widths = LayoutOptimizer.calculate_column_widths(
            view_rows, base_widths, max_rows=200
        )
        for col_key, width in calculated_widths.items():
            try:
                column = table.get_column(col_key)
                if column:
                    column.width = width
            except Exception:  # column may not exist yet
                pass

    # ---------------------------------------------------------- pagination

    def action_previous_page(self) -> None:
        if self._mode == "all" and self.current_page > 1:
            self.current_page -= 1
            self._render_table()

    def action_next_page(self) -> None:
        if self._mode == "all" and self.current_page < self.total_pages:
            self.current_page += 1
            self._render_table()

    def action_first_page(self) -> None:
        if self._mode == "all":
            self.current_page = 1
            self._render_table()

    def action_last_page(self) -> None:
        if self._mode == "all":
            self.current_page = self.total_pages
            self._render_table()

    def action_goto_page(self) -> None:
        """``g`` — real prompt (the old stub notified 'needs implementation')."""
        if self._mode != "all":
            self.app.notify(
                "Pagination is active in ALL-RUNS mode.", severity="information"
            )
            return
        self.app.push_screen(
            GotoPageModal(self.total_pages), callback=self._goto_page
        )

    def _goto_page(self, page: int | None) -> None:
        if page is not None and 1 <= page <= self.total_pages:
            self.current_page = page
            self._render_table()

    # -------------------------------------------------------------- export

    def action_focus_search(self) -> None:
        self.query_one("#search_input", Input).focus()

    @on(Button.Pressed, "#export_button")
    def _handle_export(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_export()

    @on(Button.Pressed, "#run_benchmark_button")
    def _handle_run(self, event: Button.Pressed) -> None:
        event.stop()
        self.navigation.navigate_to("run")

    @on(Button.Pressed, "#back_to_main_menu")
    def _handle_back(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_go_back()

    @on(Button.Pressed, "#first_page")
    def _handle_first(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_first_page()

    @on(Button.Pressed, "#previous_page")
    def _handle_prev(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_previous_page()

    @on(Button.Pressed, "#next_page")
    def _handle_next(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_next_page()

    @on(Button.Pressed, "#last_page")
    def _handle_last(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_last_page()

    def action_export(self) -> None:
        """``e`` / Export button — one path through core.exporters (R-07)."""
        if self._exporting:
            return
        if not self._filtered:
            self.app.notify("Nothing to export.", severity="warning")
            return
        fmt_select = self.query_one("#export_format", Select)
        fmt = fmt_select.value
        if fmt is Select.NULL:
            fmt = "csv"
        prefix = "best_scores" if self._mode == "best" else "all_scores"
        payload = [r.to_dict() for r in self._filtered]
        self._exporting = True
        button = self.query_one("#export_button", Button)
        button.disabled = True
        button.label = "EXPORTING…"
        # FIX-S14: keep the reference (as InsightsScreen._export_report_done
        # already does) so the callback never has to QUERY for the button.
        # Assigned BEFORE the worker starts: the callback lands via
        # call_from_thread on the UI thread after this handler returns, and by
        # then the screen may have been popped.
        self._export_button = button
        self.run_worker(
            lambda: self._export_worker(payload, str(fmt), prefix),
            thread=True,
            group="export",
            exclusive=True,
        )

    def _export_worker(self, payload: list[dict], fmt: str, prefix: str) -> None:
        try:
            path = export_results(payload, fmt, prefix)
        except Exception as exc:  # real error text, never silence (D23)
            self.app.call_from_thread(self._export_done, None, str(exc))
            return
        self.app.call_from_thread(self._export_done, path, None)

    def _export_done(self, path: str | None, error: str | None) -> None:
        self._exporting = False
        # FIX-S14: NO query_one. An export that completes after the screen has
        # been popped used to raise NoMatches inside a call_from_thread
        # callback — the same fatal funnel as the DuplicateIds crash. Probed at
        # runtime (work/scratch/launcher_deps/probe_suspects_before.log, S-14):
        # "_export_done after the screen is popped -> NoMatches: No nodes match
        # '#export_button' on ScoresScreen()". The button reference is held
        # instead, so a popped screen simply leaves it alone; the user-facing
        # notify still fires, because the export really did happen.
        button = getattr(self, "_export_button", None)
        if button is not None:
            button.disabled = False
            button.label = "Export"
        if path is not None:
            self.app.notify(f"Exported to {path}", severity="success", timeout=10)
        else:
            self.app.notify(f"Export failed: {error}", severity="error", timeout=10)

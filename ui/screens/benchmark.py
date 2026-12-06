"""BenchmarkScreen — the merged run screen (R-10, plan §4.2).

Merges ``RunSingleBenchmarkScreen`` and ``RunBatchBenchmarkScreen`` (near
duplicates: same worker pattern, same bindings, same progress plumbing) into
ONE screen with a ``SINGLE`` | ``BATCH`` mode toggle.

Fixes landed here:
  * D8/D9 — ONE result display, never both: SINGLE shows a headline ``Static``;
    BATCH shows the per-run ``DataTable`` (with an AVERAGE row). The old screen
    rendered the same numbers twice (summary Static + metrics DataTable);
  * duplicate completion toasts — completion fires exactly ONE ``app.notify()``
    (the old handler fired two: "completed successfully!" AND "complete: N
    ops/sec", at benchmark.py:227-236 and 497-505 in the pre-revamp file);
  * D6/S-01/B-05 — the batch loop runs under ``run_worker(thread=True)`` and
    Stop is a COOPERATIVE ``threading.Event``: ``exclusive=True`` cancellation
    cannot kill a running Python thread (audit V13, runtime-verified), and
    ``core.benchmark`` now checks the event inside ``_cpu_workload`` so a stop
    ends the run within one op batch and saves NOTHING (interrupted runs must
    not pollute the corpus);
  * D16 — the hardcoded-``is_infinite=False`` indeterminate branch is DELETED
    (no UI exposes an infinite mode; honesty rule §7.2);
  * R-11 — inputs prefill from the ACTIVE profile's defaults (or the config
    defaults); the header shows ``PROFILE: <name>``;
  * mid-run ``b``/``escape``/``q`` are guarded by the ``QUIT_MIDRUN``
    ``ConfirmModal`` with honest wording (the app exits; partial results are
    not saved);
  * workload failure renders an inline ``✘ RUN FAILED`` panel with a Run Again
    button — never a bare toast.

Benchmark math and scoring semantics are UNCHANGED (plan §10): this screen
only adds the stop-event plumbing; ``_cpu_workload``'s math, the
ops/duration formula, and the save schema are untouched.
"""

from __future__ import annotations

import logging
import multiprocessing
import threading

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    ProgressBar,
    RadioButton,
    RadioSet,
    Static,
)

from core.benchmark import execute_single_benchmark_run, format_large_number
from core.capabilities import capability_summary
from core.exceptions import BenchmarkSaveError
from core.results import parse_result, schema_version_label
from core.validation import Validation

from ui.messages import (
    BatchBenchmarkCompletion,
    BatchBenchmarkProgress,
    BenchmarkCompletion,
    BenchmarkProgress,
    CooldownMessage,
)
from ui.settings_keys import ACTIVE_PROFILE_SETTING_KEY, SOUND_SETTING_KEY
from ui.shared import app_gradient_ramp, colorize_text_gradient, WowFactorHeader

from .base_screen import BaseScreen
from .confirmation import ConfirmModal

_validation = Validation()


def _set_progress_eta_visibility(progress_bar: ProgressBar, visible: bool) -> None:
    """Show or hide a ProgressBar's ETA label.

    Textual consumes ``show_eta`` only while ``compose()`` runs, so assigning
    the attribute after mount does not change the rendered DOM; the ``#eta``
    sub-widget is toggled directly (verified in R-14's progress-bar fix).
    """
    progress_bar.show_eta = visible
    try:
        progress_bar.query_one("#eta").display = visible
    except Exception:
        pass


class BenchmarkScreen(BaseScreen):
    """Run a benchmark: SINGLE or BATCH, honest progress, one result display."""

    BINDINGS = [
        Binding("ctrl+s", "start_benchmark", "Start"),
        Binding("ctrl+x", "stop_benchmark", "Stop"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._mode = "single"  # "single" | "batch"
        self._run_active = False
        self._stop_event: threading.Event | None = None
        self._total_runs = 0

    # ------------------------------------------------------------------ UI

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="run-benchmark-screen"):
            yield WowFactorHeader(id="app-header")
            yield Static(
                colorize_text_gradient("RUN BENCHMARK", app_gradient_ramp(self.app)),
                classes="title",
            )
            yield Static("", id="profile_display", classes="form-label")

            with RadioSet(id="run_mode", compact=True):
                yield RadioButton("SINGLE", id="mode_single", value=True)
                yield RadioButton("BATCH", id="mode_batch")

            yield Static("Duration per run (seconds, minimum 1):", classes="form-label")
            yield Input(value="15", placeholder="Duration (seconds)",
                        id="duration_input", type="integer", classes="form-input")
            yield Static("", id="duration_error", classes="validation-error")
            yield Static(
                f"Threads (max: {multiprocessing.cpu_count()}):", classes="form-label"
            )
            yield Input(value="1", placeholder="Threads",
                        id="threads_input", type="integer", classes="form-input")
            yield Static("", id="threads_error", classes="validation-error")

            # Batch-only config (revealed by the mode toggle; hidden in the
            # default SINGLE mode by on_mount — `display` is a post-mount
            # reactive, NOT a constructor kwarg).
            yield Static("Number of batch runs (2-100):",
                         id="batch_runs_label", classes="form-label")
            yield Input(value="5", placeholder="Batch Runs (2-100)",
                        id="batch_runs_input", type="integer",
                        classes="form-input")
            yield Static("", id="batch_runs_error", classes="validation-error")
            yield Static("Cooldown between runs (seconds, 0-300):",
                         id="cooldown_label", classes="form-label")
            yield Input(value="5", placeholder="Cooldown (seconds)",
                        id="cooldown_input", type="integer",
                        classes="form-input")
            yield Static("", id="cooldown_error", classes="validation-error")

            with Horizontal(classes="action-buttons"):
                yield Button("Start", id="start_benchmark", variant="primary")
                yield Button("Stop", id="stop_benchmark", variant="error",
                             disabled=True)

            yield Static("Ready to start.", id="run_status")
            yield Static("", id="run_counter_display")
            # CLOSE-OUT §3.2: the honesty gap was closed on paper but
            # under-surfaced in practice — the capability sentence lived in
            # exactly ONE place (Settings → DATA), which a user who never opens
            # Settings would never read. The Run screen is where the user
            # decides what a score MEANS, so the same derived sentence is
            # repeated here. It is not a second hand-written string: both call
            # capability_summary(), which is built from the module constants,
            # so the two cannot drift apart.
            yield Static(capability_summary(), id="workload_note",
                         classes="form-label")
            yield ProgressBar(id="benchmark_progress", show_eta=True)
            yield Static("", id="cooldown_display")

            # ONE result display per mode (D8/D9): headline OR per-run table.
            yield Static("", id="result_summary_display",
                         classes="result-summary")
            yield DataTable(id="batch_result_table", zebra_stripes=True)

            # Workload failure panel (never a bare toast).
            yield Static("", id="error_panel", classes="validation-error")
            yield Button("Run Again", id="run_again_btn", variant="primary")

            with Horizontal(classes="action-buttons"):
                yield Button("Back", id="back_to_main_menu", variant="default")
        yield Footer()

    # ------------------------------------------------------------- mounting

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("BENCHMARK")
        # Initial visibility: batch config + per-run table + stop/run-again are
        # hidden until the mode toggle / run state reveals them.
        for widget_id in ("batch_runs_label", "batch_runs_input",
                          "cooldown_label", "cooldown_input",
                          "stop_benchmark", "benchmark_progress",
                          "cooldown_display", "result_summary_display",
                          "batch_result_table", "run_again_btn"):
            self.query_one(f"#{widget_id}").display = False
        self._prefill_from_config()

    def _prefill_from_config(self) -> None:
        """R-11: prefill from the ACTIVE profile, else config defaults.

        The old screens hardcoded ``value="15"``/``"1"``/``"5"`` regardless of
        any saved profile; the active-profile setting was decorative (D5).
        """
        config = getattr(self.app, "config_manager", None)
        if config is None:
            from core.config import config_manager as config  # type: ignore[no-redef]

        active = config.get_setting(ACTIVE_PROFILE_SETTING_KEY)
        profile = (
            config.get_profile(active) if isinstance(active, str) else None
        )
        if profile is not None:
            defaults = profile.defaults
            label = f"PROFILE: {profile.name}"
        else:
            defaults = config.get_defaults()
            label = "PROFILE: none — using default settings"

        self.query_one("#profile_display", Static).update(label)
        self.query_one("#duration_input", Input).value = str(defaults.duration)
        self.query_one("#threads_input", Input).value = str(defaults.num_threads)
        self.query_one("#batch_runs_input", Input).value = str(defaults.batch_runs)
        self.query_one("#cooldown_input", Input).value = str(
            defaults.cooldown_seconds
        )

    # ----------------------------------------------------------- mode toggle

    @on(RadioSet.Changed, "#run_mode")
    def _on_mode_changed(self, event: RadioSet.Changed) -> None:
        event.stop()
        self._mode = "batch" if event.pressed.id == "mode_batch" else "single"
        batch = self._mode == "batch"
        for widget_id in ("batch_runs_label", "batch_runs_input", "batch_runs_error",
                          "cooldown_label", "cooldown_input", "cooldown_error"):
            self.query_one(f"#{widget_id}", (Static, Input)).display = batch

    # --------------------------------------------------------- inline errors

    def _show_inline_error(self, widget_id: str, message: str) -> None:
        # R-14 pattern: toggle the `.visible` CLASS (display:none +
        # .visible{display:block} in styles.tcss) — the old `.display` toggle
        # fought `visibility: hidden` and left errors invisible.
        error = self.query_one(f"#{widget_id}", Static)
        error.update(message)
        error.add_class("visible")

    def _clear_inline_errors(self) -> None:
        for widget_id in ("duration_error", "threads_error", "batch_runs_error",
                          "cooldown_error"):
            error = self.query_one(f"#{widget_id}", Static)
            error.update("")
            error.remove_class("visible")

    def _hide_error_panel(self) -> None:
        panel = self.query_one("#error_panel", Static)
        panel.update("")
        panel.remove_class("visible")
        self.query_one("#run_again_btn", Button).display = False

    # --------------------------------------------------------------- start

    @on(Button.Pressed, "#start_benchmark")
    def _handle_start(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_start_benchmark()

    @on(Button.Pressed, "#stop_benchmark")
    def _handle_stop(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_stop_benchmark()

    @on(Button.Pressed, "#run_again_btn")
    def _handle_run_again(self, event: Button.Pressed) -> None:
        event.stop()
        self._hide_error_panel()
        self.action_start_benchmark()

    @on(Button.Pressed, "#back_to_main_menu")
    def _handle_back(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_go_back()

    def action_start_benchmark(self) -> None:
        """ctrl+s / Start — validate, then launch the threaded worker."""
        if self._run_active:
            return
        self._clear_inline_errors()
        self._hide_error_panel()

        duration, dur_err = _validation.validate_duration(
            self.query_one("#duration_input", Input).value
        )
        if dur_err:
            self._show_inline_error("duration_error", dur_err)
            return
        num_threads, thr_err = _validation.validate_threads(
            self.query_one("#threads_input", Input).value
        )
        if thr_err:
            self._show_inline_error("threads_error", thr_err)
            return

        num_batch_runs = 1
        cooldown = 0
        if self._mode == "batch":
            num_batch_runs, runs_err = _validation.validate_batch_runs(
                self.query_one("#batch_runs_input", Input).value
            )
            if runs_err:
                self._show_inline_error("batch_runs_error", runs_err)
                return
            cooldown = self._validate_cooldown()
            if cooldown is None:
                return

        self._run_active = True
        self._stop_event = threading.Event()
        self._total_runs = num_batch_runs

        start = self.query_one("#start_benchmark", Button)
        stop = self.query_one("#stop_benchmark", Button)
        start.disabled = True
        stop.disabled = False
        stop.display = True
        self.query_one("#back_to_main_menu", Button).disabled = True
        self.query_one("#result_summary_display", Static).display = False
        self.query_one("#batch_result_table", DataTable).display = False

        status = self.query_one("#run_status", Static)
        pb = self.query_one("#benchmark_progress", ProgressBar)
        if self._mode == "batch":
            status.update(f"Starting batch of {num_batch_runs} runs…")
            self.query_one("#run_counter_display", Static).update(
                f"RUN 0/{num_batch_runs}"
            )
            # Determinate bar over RUNS (D16: the infinite/indeterminate
            # branch is deleted — no UI exposes it).
            pb.update(total=num_batch_runs, progress=0)
            _set_progress_eta_visibility(pb, visible=True)
        else:
            status.update("Benchmark started…")
            self.query_one("#run_counter_display", Static).update("")
            pb.update(total=duration, progress=0)
            _set_progress_eta_visibility(pb, visible=True)
        pb.display = True
        self.query_one("#cooldown_display", Static).display = False

        if self._mode == "batch":
            self.run_worker(
                lambda: self._batch_worker(
                    num_batch_runs, duration, num_threads, cooldown
                ),
                thread=True,
                group="benchmark_workers",
            )
        else:
            self.run_worker(
                lambda: self._single_worker(duration, num_threads),
                thread=True,
                group="benchmark_workers",
            )

    def _validate_cooldown(self) -> int | None:
        raw = self.query_one("#cooldown_input", Input).value
        try:
            cooldown = int(raw)
        except (ValueError, TypeError):
            self._show_inline_error("cooldown_error", f"'{raw}' is not a valid integer.")
            return None
        if cooldown < 0 or cooldown > 300:
            self._show_inline_error(
                "cooldown_error", "Cooldown must be between 0 and 300 seconds."
            )
            return None
        return cooldown

    def _ring_completion_bell(self) -> None:
        """Settings 'sound' — terminal bell on completion (plan §4.7, R-16).

        The ``sound`` switch had NO consumer until R-16 (it persisted a
        preference for a feature that did not exist — the §7.2 honesty gap).
        It now rings the terminal bell exactly when the stored preference is
        on. ``App.bell()`` existence was runtime-verified before use
        (work/scratch/probe_r15_r16_api.log P1).
        """
        config = getattr(self.app, "config_manager", None)
        if config is None:
            from core.config import config_manager as config  # type: ignore[no-redef]
        if config.get_setting(SOUND_SETTING_KEY, False):
            self.app.bell()

    # ----------------------------------------------------------------- stop

    def action_stop_benchmark(self) -> None:
        """ctrl+x / Stop — set the COOPERATIVE event (V13: worker.cancel()
        cannot stop a running Python thread)."""
        if self._run_active and self._stop_event is not None:
            self._stop_event.set()
            self.query_one("#run_status", Static).update("Stopping…")
            self.query_one("#stop_benchmark", Button).disabled = True

    # -------------------------------------------------------------- workers

    def _single_worker(self, duration: float, num_threads: int) -> None:
        def progress_callback(total_ops: int, current_time: float,
                              start_time: float) -> None:
            elapsed = current_time - start_time
            ops_per_second = total_ops / elapsed if elapsed > 0 else 0.0
            self.post_message(
                BenchmarkProgress(total_ops, ops_per_second, elapsed)
            )

        try:
            result = execute_single_benchmark_run(
                duration, False, num_threads, progress_callback,
                stop_event=self._stop_event,
            )
        except Exception as exc:
            error_msg = (
                f"Benchmark worker failed unexpectedly: {type(exc).__name__}: {exc}"
            )
            logging.error(error_msg, exc_info=True)
            # D-02: a save failure already carries the whole story ("the
            # benchmark finished but its result could NOT be saved ... NO
            # results were recorded"), and the generic cause-chain wording would
            # bury it under "OSError: [Errno 28]". Use it verbatim.
            if isinstance(exc, BenchmarkSaveError):
                friendly = str(exc)
            else:
                cause = exc.__cause__
                if cause is not None:
                    friendly = (
                        f"Benchmark failed due to {type(cause).__name__}: {cause}"
                    )
                else:
                    friendly = (
                        "Benchmark worker encountered an unexpected error. "
                        "Check the logs for details."
                    )
            self.post_message(
                BenchmarkCompletion(
                    {"error": str(exc), "message": friendly,
                     "error_type": type(exc).__name__},
                    interrupted=False,
                    failed=True,
                )
            )
            return
        except BaseException as exc:  # noqa: BLE001 — FIX-S03
            # S-03: the old code caught ``Exception`` only, so a BaseException
            # (KeyboardInterrupt, SystemExit, or anything a C extension raises
            # outside the Exception hierarchy) escaped the worker WITHOUT
            # posting. ``_run_active`` is cleared ONLY in the completion
            # handlers, so the run state stayed set forever: Start stayed
            # disabled, Stop stayed enabled, and there was no timeout, no
            # watchdog and no recovery path short of relaunching the app.
            # Probed (work/scratch/launcher_deps/probe_suspects_before.log,
            # S-03): no timer/watchdog/recovery member existed anywhere in the
            # module. Posting a failure here is what makes the state clearable.
            logging.critical(
                "Benchmark worker died without posting (BaseException): %s: %s",
                type(exc).__name__, exc, exc_info=True)
            self.post_message(
                BenchmarkCompletion(
                    {"error": f"{type(exc).__name__}: {exc}",
                     "message": ("Benchmark worker crashed. No results were "
                                 "recorded."),
                     "error_type": type(exc).__name__},
                    interrupted=False,
                    failed=True,
                )
            )
            return

        interrupted = bool(result.get("interrupted")) if isinstance(result, dict) else False
        self.post_message(BenchmarkCompletion(result, interrupted=interrupted))

    def _batch_worker(self, num_batch_runs: int, duration: float,
                      num_threads: int, cooldown: int) -> None:
        all_results = []
        stop_event = self._stop_event
        i = 0  # bound before the loop so the except-branch log is always safe
        try:
            for i in range(1, num_batch_runs + 1):
                if stop_event is not None and stop_event.is_set():
                    self.post_message(
                        BatchBenchmarkCompletion(all_results, num_batch_runs,
                                                 interrupted=True)
                    )
                    return

                self.post_message(BatchBenchmarkProgress(i, num_batch_runs, 0, 0.0))

                def progress_callback(total_ops: int, current_time: float,
                                      start_time: float, _run: int = i) -> None:
                    elapsed = current_time - start_time
                    ops_per_second = total_ops / elapsed if elapsed > 0 else 0.0
                    self.post_message(
                        BatchBenchmarkProgress(_run, num_batch_runs,
                                               total_ops, ops_per_second)
                    )

                result = execute_single_benchmark_run(
                    duration, False, num_threads, progress_callback,
                    stop_event=stop_event,
                )
                if isinstance(result, dict) and result.get("interrupted"):
                    self.post_message(
                        BatchBenchmarkCompletion(all_results, num_batch_runs,
                                                 interrupted=True)
                    )
                    return
                all_results.append(result)

                if i < num_batch_runs:
                    stopped_during_cooldown = False
                    for remaining in range(cooldown, 0, -1):
                        if stop_event is not None and stop_event.is_set():
                            stopped_during_cooldown = True
                            break
                        self.post_message(
                            CooldownMessage(i, num_batch_runs, remaining)
                        )
                        # R-10: Event.wait replaces asyncio.sleep — the
                        # cooldown is interruptible by the cooperative stop.
                        if stop_event is not None and stop_event.wait(1.0):
                            stopped_during_cooldown = True
                            break
                    if stopped_during_cooldown:
                        self.post_message(
                            BatchBenchmarkCompletion(all_results, num_batch_runs,
                                                     interrupted=True)
                        )
                        return
        except Exception as exc:
            logging.error(
                "Batch benchmark worker failed during run %d: %s: %s",
                i, type(exc).__name__, exc, exc_info=True,
            )
            # D-02: an aborted batch is a FAILURE, not an interrupt. It used to
            # post interrupted=True, so the screen told the user "Stopped after
            # N/M runs" when nobody stopped anything — and a run whose result
            # could not be saved looked like a normal stop.
            detail = (
                str(exc) if isinstance(exc, BenchmarkSaveError)
                else f"{type(exc).__name__}: {exc}"
            )
            self.post_message(
                BatchBenchmarkCompletion(
                    all_results, num_batch_runs,
                    interrupted=False, failed=True, detail=detail,
                )
            )
            return
        except BaseException as exc:  # noqa: BLE001 — FIX-S03
            # S-03 (batch path): same hole as the single-run worker — a
            # BaseException escaped without posting, leaving ``_run_active``
            # set and Start disabled forever. See _single_worker.
            logging.critical(
                "Batch benchmark worker died without posting (BaseException) "
                "during run %d: %s: %s", i, type(exc).__name__, exc,
                exc_info=True)
            self.post_message(
                BatchBenchmarkCompletion(
                    all_results, num_batch_runs,
                    interrupted=False, failed=True,
                    detail=f"{type(exc).__name__}: {exc}",
                )
            )
            return

        self.post_message(
            BatchBenchmarkCompletion(all_results, num_batch_runs,
                                     interrupted=False)
        )

    # ------------------------------------------------------- message handlers

    def on_benchmark_progress(self, message: BenchmarkProgress) -> None:
        self.query_one("#run_status", Static).update(
            f"Ops: {format_large_number(message.total_ops)} | "
            f"Ops/sec: {format_large_number(message.ops_per_second)}"
        )
        pb = self.query_one("#benchmark_progress", ProgressBar)
        duration = 0
        try:
            duration = float(self.query_one("#duration_input", Input).value)
        except (ValueError, TypeError):
            pass
        if duration > 0:
            # F-6 (CLOSE-OUT, BY DESIGN — do not "fix"): the bar is clamped with
            # min(elapsed, duration), and progress callbacks are driven by the
            # workload's op-counting loop, so the LAST callback lands just short
            # of the measured phase ending. The bar therefore asymptotes to
            # ~97-99% from progress updates alone — it is never driven to exactly
            # 100% by a callback. That is harmless BECAUSE every completion path
            # (success / failed / interrupted, single AND batch) HIDES the bar at
            # the top of its handler, before any branching — so the user sees the
            # bar climb and then vanish behind the result panel, never a bar stuck
            # short of 100%. Forcing a final 100% update here would be invisible
            # (the bar is hidden microseconds later) and would add a code path for
            # no user-visible gain. Verified at runtime by
            # tests/test_closeout_fixes.py::TestF6ProgressBarHiddenOnCompletion.
            pb.update(total=duration, progress=min(message.elapsed_time, duration))
        pb.display = True

    def on_benchmark_completion(self, message: BenchmarkCompletion) -> None:
        """ONE result display + ONE notify (D8/D9 + the duplicate-toast fix)."""
        self._run_active = False
        self._stop_event = None
        start = self.query_one("#start_benchmark", Button)
        stop = self.query_one("#stop_benchmark", Button)
        start.disabled = False
        stop.disabled = True
        stop.display = False
        self.query_one("#back_to_main_menu", Button).disabled = False
        # F-6 (BY DESIGN): hiding the bar FIRST — before the failed/interrupted/
        # success branches below — is what makes the ~97-99% progress top-out
        # harmless: every completion path removes the bar, so no stuck bar is
        # ever observed. See the F-6 note in on_benchmark_progress.
        try:
            self.query_one("#benchmark_progress", ProgressBar).display = False
        except Exception:
            pass
        self.query_one("#run_counter_display", Static).update("")
        self.query_one("#cooldown_display", Static).display = False

        status = self.query_one("#run_status", Static)
        summary = self.query_one("#result_summary_display", Static)

        if getattr(message, "failed", False):
            # Workload failure: inline panel + Run Again, never a bare toast.
            text = message.result_data.get("message", "Benchmark failed.")
            self._show_inline_error("error_panel", f"✘ RUN FAILED — {text}")
            self.query_one("#run_again_btn", Button).display = True
            self.app.notify(f"Benchmark failed: {text}", severity="error", timeout=10)
            status.update("Run failed.")
            return

        if message.interrupted:
            status.update("Stopped — no results saved.")
            self.app.notify("Benchmark stopped — no results saved.",
                            severity="warning")
            return

        # Success: parse through the typed contract; headline ONLY (no table —
        # the table is the batch display; showing both was the D8 duplication).
        result = parse_result(message.result_data)
        if result is None:
            status.update("Completed, but the result could not be parsed.")
            self.app.notify("Benchmark produced no valid results.",
                            severity="error")
            return

        self.app.notify(
            f"Benchmark complete: {format_large_number(result.ops_per_second)} ops/sec",
            severity="success",
        )
        self._ring_completion_bell()
        status.update("Complete.")
        summary.update(
            f"✔ RUN COMPLETE\n"
            f"Score: {format_large_number(result.ops_per_second)} ops/sec\n"
            f"Operations: {format_large_number(result.total_operations)}\n"
            f"Duration: {result.duration_seconds:.2f}s · Threads: {result.num_threads}\n"
            f"CPU: {result.cpu_model} @ {result.frequency}\n"
            f"Platform: {result.platform}\n"
            # CLOSE-OUT §3.3: name the scale AT THE MOMENT OF MAXIMUM CONFUSION.
            # This is the panel the user reads immediately after watching a run
            # produce a number, with their old best one screen away. R-17 makes
            # v2 score 1.08x-6x higher for identical hardware, so an unlabelled
            # "1.57M" next to a remembered "~61M" reads as the machine getting
            # SLOWER — or, on a v1 outlier, impossibly faster. The label is the
            # cheapest possible fix and it changes no scoring.
            f"Score scale: {schema_version_label(result.schema_version)}"
            f" — not comparable across v1/v2 (see Scores)\n"
            f"Results file: {result.file_path}"
        )
        summary.display = True

    def on_batch_benchmark_progress(self, message: BatchBenchmarkProgress) -> None:
        self.query_one("#run_counter_display", Static).update(
            f"RUN {message.batch_run_number}/{message.total_batch_runs}"
        )
        self.query_one("#run_status", Static).update(
            f"Ops: {format_large_number(message.total_ops)} | "
            f"Ops/sec: {format_large_number(message.ops_per_second)}"
        )
        self.query_one("#cooldown_display", Static).display = False
        pb = self.query_one("#benchmark_progress", ProgressBar)
        total = self._total_runs or message.total_batch_runs
        pb.update(total=total, progress=message.batch_run_number - 1)
        pb.display = True

    def on_cooldown_message(self, message: CooldownMessage) -> None:
        cooldown = self.query_one("#cooldown_display", Static)
        cooldown.update(
            f"Cooldown: {message.cooldown_seconds}s until next run "
            f"(next: RUN {message.current_batch_run + 1} "
            f"OF {message.total_batch_runs})…"
        )
        cooldown.display = True

    def on_batch_benchmark_completion(self, message: BatchBenchmarkCompletion) -> None:
        """Per-run DataTable (with AVERAGE row) + ONE notify."""
        self._run_active = False
        self._stop_event = None
        start = self.query_one("#start_benchmark", Button)
        start.disabled = False
        stop = self.query_one("#stop_benchmark", Button)
        stop.disabled = True
        stop.display = False
        self.query_one("#back_to_main_menu", Button).disabled = False
        self.query_one("#cooldown_display", Static).display = False
        try:
            self.query_one("#benchmark_progress", ProgressBar).display = False
        except Exception:
            pass
        self.query_one("#run_counter_display", Static).update("")

        status = self.query_one("#run_status", Static)
        table = self.query_one("#batch_result_table", DataTable)
        table.clear(columns=True)
        table.add_column("Run", key="run")
        table.add_column("Ops/Second", key="ops")
        table.add_column("Total Ops", key="total")
        table.add_column("Duration", key="duration")

        results = list(message.results)
        for i, raw in enumerate(results, start=1):
            parsed = parse_result(raw)
            if parsed is None:
                continue
            table.add_row(
                str(i),
                format_large_number(parsed.ops_per_second),
                format_large_number(parsed.total_operations),
                f"{parsed.duration_seconds:.2f}s",
            )

        if results and table.row_count > 0:
            parsed_results = [
                parsed for parsed in (parse_result(r) for r in results)
                if parsed is not None
            ]
            avg_ops = (
                sum(r.ops_per_second for r in parsed_results) / len(parsed_results)
                if parsed_results else 0.0
            )
            table.add_row(
                "AVG", format_large_number(avg_ops), "—", "—"
            )
        table.display = True

        if getattr(message, "failed", False):
            # D-02: an aborted batch must read as a FAILURE. It used to arrive
            # as interrupted=True and render "Stopped after N/M runs", i.e. the
            # screen claimed the user had stopped a batch that crashed — and a
            # run whose result could not be saved was indistinguishable from a
            # clean stop. The runs that DID complete are still tabled above.
            detail = getattr(message, "detail", "") or "the batch aborted"
            status.update(f"✘ BATCH FAILED after {len(results)} of "
                          f"{message.total_batch_runs} runs.")
            self._show_inline_error(
                "error_panel", f"✘ BATCH FAILED — {detail}"
            )
            self.query_one("#run_again_btn", Button).display = True
            self.app.notify(
                f"Batch failed after {len(results)} of "
                f"{message.total_batch_runs} runs: {detail}",
                severity="error", timeout=10,
            )
            return

        if message.interrupted:
            status.update(
                f"Stopped after {len(results)}/{message.total_batch_runs} runs."
            )
            self.app.notify(
                f"Batch stopped after {len(results)} of "
                f"{message.total_batch_runs} runs.",
                severity="warning",
            )
            return

        if results:
            parsed_results = [
                parsed for parsed in (parse_result(r) for r in results)
                if parsed is not None
            ]
            avg_ops = (
                sum(r.ops_per_second for r in parsed_results) / len(parsed_results)
                if parsed_results else 0.0
            )
            status.update(f"Complete — {len(results)} runs.")
            self.app.notify(
                f"Batch complete: {len(results)} runs, "
                f"{format_large_number(avg_ops)} ops/sec average.",
                severity="success",
            )
            self._ring_completion_bell()
        else:
            status.update("Completed with no recorded runs.")
            self.app.notify("Batch produced no valid results.", severity="error")

    # ---------------------------------------------------- mid-run guard (plan §3.3)

    def action_go_back(self) -> None:
        """Guarded mid-run: the QUIT_MIDRUN modal, honest wording (§3.3)."""
        if self._run_active:
            self._confirm_midrun_quit()
            return
        self.navigation.go_back()

    def action_quit_app(self) -> None:
        if self._run_active:
            self._confirm_midrun_quit()
            return
        self.app.exit()

    def action_help(self) -> None:
        """FIX-D04 (HIGH): ``?`` is a mid-run EXIT PATH and is now guarded.

        ``BaseScreen`` binds ``?`` -> ``help`` and defines ``action_help``
        itself, and Textual MERGES ``BINDINGS`` across the MRO at runtime — so
        ``?`` was live on this screen all along while this class guarded only
        ``action_go_back``/``action_quit_app``. Pressing ``?`` mid-run pushed the
        Help screen with the workload threads still live and ``_stop_event``
        unset, and ``q`` from Help then exited the app with no confirmation at
        all. The merged key set was enumerated at runtime
        (work/scratch/concurrency/probe_before.log P1): ``?`` -> ``help`` was the
        only inherited action that could leave the screen unguarded — ``b`` and
        ``escape`` resolve to ``go_back`` and ``q`` to ``quit_app`` on THIS
        class, and ``tab``/``shift+tab``/``ctrl+c`` only move focus or copy text.

        Help is not a quit, so it does not get the QUIT_MIDRUN modal (that modal
        promises the app EXITS). Mid-run it is refused with an honest reason:
        the run is still going, and leaving the screen would strand it.
        """
        if self._run_active:
            self.app.notify(
                "A benchmark is running — Help is unavailable until it stops "
                "or you confirm an exit.",
                severity="warning",
            )
            return
        self.navigation.navigate_to("help")

    def _confirm_midrun_quit(self) -> None:
        self.app.push_screen(
            ConfirmModal(
                title="BENCHMARK RUNNING",
                body="A benchmark is running. Confirming exits the app now — "
                     "the run will be terminated and partial results will "
                     "NOT be saved.",
                confirm_label="Exit Now",
                action="QUIT_MIDRUN",
                # FIX-D08: the modal's own wording promises the run is
                # terminated and nothing partial is saved. That promise was
                # FALSE — see ConfirmModal._confirm. The screen supplies the
                # callback that makes it true BEFORE the app exits.
                on_confirm=self._halt_run_for_exit,
            )
        )

    def _halt_run_for_exit(self) -> None:
        """FIX-D08 (MEDIUM): stop the run before the app exits.

        The QUIT_MIDRUN modal told the user "the run will be terminated and
        partial results will NOT be saved", and ``ConfirmModal``'s comment
        claimed the cooperative stop event did that. It did not: the modal had
        no way to reach this screen's ``_stop_event``, so confirming "Exit Now"
        called ``app.exit()`` and left the event UNSET. Verified at runtime
        (work/scratch/concurrency/probe_before.log P3): after confirming,
        ``_stop_event.is_set()`` was ``False``, the run was never terminated,
        and a result file was written anyway — the exact "partial results will
        NOT be saved" lie the modal told.

        Setting the event first makes the promise true: ``_cpu_workload`` ends
        within one op batch and ``execute_single_benchmark_run`` takes its
        skip-save branch, so no record reaches the corpus.
        """
        if self._stop_event is not None:
            self._stop_event.set()
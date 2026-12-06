"""Generic destructive-action confirmation modal (R-06, plan §4.9).

Replaces the bespoke ``ClearInvalidScoresConfirmationScreen`` AND kills the
unreachable ``ClearInvalidScoresResultScreen``: the result of a confirmed
destructive action is reported through ``app.notify()`` on the calling screen —
there is no separate result screen anymore (audit C6 pile, emptied).

Textual facts verified at runtime (work/scratch/probe_r04_verify.log,
probe_notify_verified.log):
  * ``ModalScreen`` lives in ``textual.screen``, NOT ``textual.containers``;
  * a BARE ``ModalScreen`` does NOT dismiss on escape — this modal binds
    escape/``n`` explicitly;
  * ``dismiss(result)`` delivers the result to the ``push_screen`` callback.

The modal runs the REAL core operation on confirm (audit D1: "Clear Invalid
Scores" used to delete nothing) and reports the real count.
"""

from __future__ import annotations

from functools import partial
from typing import Callable, Optional

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.screen import ModalScreen
from textual.widgets import Button, Static


def _report_cleanup(report, app) -> None:
    """Worker-thread body: run the destructive cleanup, then report on the UI
    thread. FIX-D24(b)/(c).

    The reconciliation is the point: the modal promised ``count`` files, and
    this says what ACTUALLY happened — deleted, failed, and deliberately spared
    because they are not ``results_*.json``. A number the action did not
    achieve is never claimed.
    """
    try:
        summary = report()
    except Exception as exc:  # noqa: BLE001 — surfaced, never swallowed
        app.call_from_thread(
            app.notify,
            f"✘ Clear Invalid Scores failed — {type(exc).__name__}: {exc}",
            severity="error",
            timeout=10,
        )
        return

    def _announce() -> None:
        deleted = len(summary.deleted)
        failed = len(summary.failed)
        spared = len(summary.spared)
        if deleted and not failed:
            app.notify(
                f"Deleted {deleted} invalid file(s).", severity="success"
            )
        elif deleted:
            app.notify(
                f"Deleted {deleted} invalid file(s); "
                f"{failed} could not be removed.",
                severity="warning",
                timeout=10,
            )
        elif failed:
            app.notify(
                f"✘ Could not remove {failed} invalid file(s).",
                severity="error",
                timeout=10,
            )
        else:
            app.notify("No invalid score files found.", severity="warning")
        if spared:
            # FIX-D24(a): say so, rather than silently leaving them.
            app.notify(
                f"{spared} non-result file(s) in the results directory were "
                "left untouched (only results_*.json are cleared).",
                severity="warning",
                timeout=10,
            )
        if failed:
            for name, reason in summary.failed[:5]:
                app.notify(f"✘ {name}: {reason}", severity="error", timeout=10)

    app.call_from_thread(_announce)
    # NOTE: no ``get_index().refresh()`` here. ``cleanup_invalid_scores_report``
    # already refreshes the index for the directory it actually deleted from
    # (the write-guard-resolved one), and refreshing the DEFAULT directory here
    # would scan a different corpus under an active test guard. The Settings
    # screen re-reads its own counts through its existing ``_load_counts``
    # worker in ``_clear_invalid_done``.


class ConfirmModal(ModalScreen[bool]):
    """One generic confirmation for every destructive action.

    Args:
        title: Headline shown in the dialog.
        body: Explanation text (may include the affected count).
        confirm_label: Label of the confirm button.
        action: Which real operation to run on confirm:
            ``CLEAR_INVALID`` — delete invalid/corrupt result files and report
            the real count via ``app.notify``;
            ``DELETE_PROFILE`` — delete the profile named by ``target``;
            ``QUIT_MIDRUN`` / ``QUIT`` — exit the application.
        count: Optional affected-file count for the body text.
        target: Optional profile name for ``DELETE_PROFILE``.

    Hosts learn the outcome through the ``push_screen`` callback (Textual
    delivers the ``dismiss`` result to it — runtime-verified); no separate
    ``on_done`` plumbing exists.
    """

    BINDINGS = [
        Binding("enter", "confirm", "Confirm"),
        Binding("escape", "cancel", "Cancel"),
        Binding("n", "cancel", "Cancel"),
    ]

    CSS = """
    ConfirmModal {
        align: center middle;
    }

    #confirm-dialog {
        width: 64;
        height: auto;
        border: heavy $border-strong;
        background: $bg-card;
        padding: 1 2;
    }

    #confirm-title {
        text-style: bold;
        color: $color-error;
        text-align: center;
        margin-bottom: 1;
    }

    #confirm-body {
        color: $text-primary;
        text-align: center;
        margin-bottom: 1;
    }

    #confirm-buttons {
        width: 100%;
        height: auto;
        align-horizontal: center;
    }

    #confirm-buttons Button {
        margin: 0 1;
        min-width: 16;
    }
    """

    def __init__(
        self,
        *,
        title: str,
        body: str,
        confirm_label: str = "Confirm",
        action: str = "QUIT",
        count: Optional[int] = None,
        target: Optional[str] = None,
        on_confirm: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        self._title = title
        self._body = body
        self._confirm_label = confirm_label
        self._action = action
        self._count = count
        self._target = target
        # FIX-D08: a host-supplied hook that runs BEFORE ``app.exit()`` for the
        # quit actions. The QUIT_MIDRUN body promises the run is terminated and
        # nothing partial is saved; that promise is only true if the HOST can
        # stop its own work, and a modal cannot reach a screen's private state.
        # ``BenchmarkScreen`` passes ``_halt_run_for_exit`` here.
        self._on_confirm = on_confirm

    def compose(self) -> ComposeResult:
        with Container(id="confirm-dialog"):
            yield Static(self._title, id="confirm-title")
            yield Static(self._body, id="confirm-body")
            with Horizontal(id="confirm-buttons"):
                yield Button(
                    self._confirm_label, id="confirm_yes", variant="error"
                )
                yield Button("Cancel", id="confirm_no", variant="default")

    def on_mount(self) -> None:
        # Defensive: a programmatically dismissed modal can reach on_mount
        # before its children are composed (runtime-observed NoMatches when
        # action_confirm() fires between push_screen and the first refresh).
        # Focusing the default button must never crash the app.
        try:
            self.query_one("#confirm_yes", Button).focus()
        except Exception:  # noqa: BLE001 — pre-compose dismissal edge
            pass

    # -- bindings -----------------------------------------------------------

    def action_confirm(self) -> None:
        self._confirm()

    def action_cancel(self) -> None:
        self.dismiss(False)

    # -- buttons --------------------------------------------------------------

    @on(Button.Pressed, "#confirm_yes")
    def _handle_confirm(self, event: Button.Pressed) -> None:
        event.stop()
        self._confirm()

    @on(Button.Pressed, "#confirm_no")
    def _handle_cancel(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(False)

    # -- the real operation ----------------------------------------------------

    def _confirm(self) -> None:
        ran = True
        if self._action == "CLEAR_INVALID":
            ran = self._clear_invalid_scores()
        elif self._action == "DELETE_PROFILE":
            ran = self._delete_profile()
        elif self._action in ("QUIT_MIDRUN", "QUIT"):
            # Honest wording contract (plan §3.3): the app exits.
            #
            # FIX-D08: this branch used to rely on a claim, not a mechanism.
            # Its comment said "R-10 landed the cooperative stop event, so a
            # mid-run exit terminates the workload; partial results are never
            # saved" — but NOTHING set that event. The modal had no reference to
            # the running screen, so confirming "Exit Now" called ``app.exit()``
            # with ``_stop_event`` unset. Measured (work/scratch/concurrency/
            # probe_before.log P3): the event stayed False after confirm, the
            # workload kept running, and a result record was written to the
            # corpus anyway — the modal's own "partial results will NOT be
            # saved" was false.
            #
            # The host now supplies ``on_confirm``, invoked BEFORE the exit so
            # the workload's skip-save branch is reachable. Truncation itself is
            # already moot: 2eb6189's ``atomic_open`` writes via temp+rename and
            # removes the temp on failure, so a daemon thread dying mid-
            # ``json.dump`` can no longer leave a half-written corpus file
            # (verified: a mid-dump crash left ZERO files — P4). What remained,
            # and what this fixes, is the record being saved AT ALL.
            if self._on_confirm is not None:
                self._on_confirm()
            self.app.exit()
        else:
            raise ValueError(f"Unknown ConfirmModal action: {self._action!r}")
        self.dismiss(ran)

    def _clear_invalid_scores(self) -> bool:
        """Dispatch the destructive cleanup to a WORKER (FIX-D24(c)).

        It used to run ``cleanup_invalid_scores()`` + ``get_index().refresh()``
        INLINE on the UI thread: a full scan+delete of the corpus froze the TUI
        on a destructive action the user could not interrupt. The modal now
        dismisses immediately and the worker reports the real outcome through
        ``app.notify``.

        ``self.app`` is captured BEFORE the dismiss — a dismissed screen's
        ``.app`` raises ``NoActiveAppError`` once it leaves the stack (verified
        at runtime, work/scratch/errorhandling/probe_worker_api.log).
        """
        from core.benchmark import cleanup_invalid_scores_report

        app = self.app
        app.run_worker(
            partial(_report_cleanup, cleanup_invalid_scores_report, app),
            thread=True,
            group="corpus_cleanup",
            exclusive=True,
        )
        return True

    def _delete_profile(self) -> bool:
        """Delete the target profile through ConfigManager (D24)."""
        config = getattr(self.app, "config_manager", None)
        if config is None:
            from core.config import config_manager as config  # type: ignore[no-redef]
        target = self._target or ""
        if config.delete_profile(target):
            self.app.notify(f"Deleted profile '{target}'.", severity="success")
            return True
        self.app.notify(
            f"Could not delete profile '{target}'.", severity="error"
        )
        return False
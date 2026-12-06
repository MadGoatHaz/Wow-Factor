#!/usr/bin/env python3
"""
Custom message classes for WowFactor TUI application.
These classes are used for communication between different components of the application.

R-04..R-13 cleanup (audit C5 / plan §4.6):
  * ``DataLoadComplete`` / ``DataLoadError`` are DELETED — they were dead
    (nothing imported them; ``ui/screens/analytics.py`` carried its own
    duplicate copies, and the R-08 InsightsScreen uses threaded workers with
    ``call_from_thread`` instead of data-load messages);
  * ``ProfileCreatedMessage`` MOVES here from ``profile_creation.py`` and is
    now a REAL ``textual.message.Message`` subclass. It used to be a plain
    class, so ``post_message`` never delivered it and ``on_profile_created``
    was dead (audit D5);
  * ``BenchmarkCompletion`` gained an explicit ``failed`` flag so the run
    screen can distinguish "stopped by user" (interrupted) from "workload
    crashed" (failed) — both used to arrive as ``interrupted=True``.
"""

from textual.message import Message  # Import Message for custom events


class BenchmarkProgress(Message):
    """Message for live progress updates from benchmark worker."""
    def __init__(self, total_ops: int, ops_per_second: float, elapsed_time: float = 0.0):
        super().__init__()
        self.total_ops = total_ops
        self.ops_per_second = ops_per_second
        self.elapsed_time = elapsed_time


class BenchmarkCompletion(Message):
    """Message for when the benchmark worker completes.

    Args:
        result_data: The saved result record (nested shape) on success, or an
            error dict on failure.
        interrupted: True when the cooperative stop event ended the run
            (no results were saved).
        failed: True when the workload itself raised — distinct from an
            intentional stop so the UI can render the ✘ RUN FAILED panel.
    """
    def __init__(self, result_data: dict, interrupted: bool = False,
                 failed: bool = False):
        super().__init__()
        self.result_data = result_data
        self.interrupted = interrupted
        self.failed = failed


class BatchBenchmarkProgress(Message):
    """Message for live progress updates from individual benchmark run within a batch."""
    def __init__(self, batch_run_number: int, total_batch_runs: int, total_ops: int, ops_per_second: float):
        super().__init__()
        self.batch_run_number = batch_run_number
        self.total_batch_runs = total_batch_runs
        self.total_ops = total_ops
        self.ops_per_second = ops_per_second


class BatchBenchmarkCompletion(Message):
    """Message for when the entire batch benchmark worker completes.

    Args:
        results: the per-run records that completed.
        total_batch_runs: how many runs were requested.
        interrupted: True when the cooperative stop event ended the batch
            (the user asked for it to stop).
        failed: True when the batch ABORTED on an error — including a result
            that could not be saved (D-02). Before this flag existed an aborted
            batch was reported as ``interrupted``, i.e. the screen told the user
            "Stopped" when nothing had stopped it.
        detail: human-readable reason for the abort (empty unless ``failed``).
    """
    def __init__(self, results: list, total_batch_runs: int,
                 interrupted: bool = False, failed: bool = False,
                 detail: str = ""):
        super().__init__()
        self.results = results
        self.total_batch_runs = total_batch_runs
        self.interrupted = interrupted
        self.failed = failed
        self.detail = detail


class CooldownMessage(Message):
    """Message for cooldown periods between batch runs."""
    def __init__(self, current_batch_run: int, total_batch_runs: int, cooldown_seconds: int):
        super().__init__()
        self.current_batch_run = current_batch_run
        self.total_batch_runs = total_batch_runs
        self.cooldown_seconds = cooldown_seconds


class ProfileCreatedMessage(Message):
    """Posted when a new profile is successfully saved (R-11).

    REAL ``Message`` subclass (the pre-revamp version was a plain class that
    ``post_message`` could never deliver). ``ProfilesScreen`` posts it from
    its save handler and handles it in ``on_profile_created`` to refresh the
    list.
    """

    def __init__(self, profile_name: str) -> None:
        super().__init__()
        self.profile_name = profile_name


# Textual's ``Message.__init_subclass__`` derives the handler name from the
# CLASS NAME — a class ending in "Message" would dispatch to
# ``on_profile_created_message`` (runtime-verified). The chunk contract (and
# the screen's handler) is ``on_profile_created``, so pin it explicitly.
ProfileCreatedMessage.handler_name = "on_profile_created"
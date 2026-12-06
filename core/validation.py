"""Input validation layer for benchmark parameters."""

import multiprocessing

from core.exceptions import BenchmarkInputError


def _get_max_threads() -> int:
    """Return the maximum number of threads allowed for benchmarks."""
    return multiprocessing.cpu_count() or 1


class Validation:
    """
    Centralized input validation for benchmark parameters.

    All methods return a tuple of (validated_value, error_message).
    If validation succeeds, error_message is None.
    If validation fails, validated_value is None.
    """

    def validate_duration(self, value: str) -> tuple:
        """
        Validate the benchmark duration.

        Duration must be a positive integer (> 0).

        Args:
            value: Raw string from the input widget.

        Returns:
            Tuple of (duration_int, None) on success or (None, error_str) on failure.
        """
        if not value or not value.strip():
            return (None, "Duration cannot be empty.")
        try:
            duration = int(value)
        except ValueError:
            return (None, f"'{value}' is not a valid integer for duration.")
        if duration <= 0:
            return (None, "Duration must be greater than 0.")
        return (duration, None)

    def validate_threads(self, value: str) -> tuple:
        """
        Validate the thread count.

        Thread count must be an integer within [1, cpu_count()].

        Args:
            value: Raw string from the input widget.

        Returns:
            Tuple of (threads_int, None) on success or (None, error_str) on failure.
        """
        max_threads = _get_max_threads()
        if not value or not value.strip():
            return (None, "Thread count cannot be empty.")
        try:
            threads = int(value)
        except ValueError:
            return (None, f"'{value}' is not a valid integer for threads.")
        if threads < 1:
            return (None, "Thread count must be at least 1.")
        if threads > max_threads:
            return (None, f"Thread count must not exceed {max_threads} (CPU cores).")
        return (threads, None)

    #: The ONE batch-run bound, shared by every screen (FIX-D16).
    #:
    #: WHY THE FLOOR IS 1 AND NOT 2
    #: ----------------------------
    #: Two validators used to disagree about this field: this one required
    #: ``>= 2`` while ``ui/screens/profiles.py`` allowed ``>= 1``, and
    #: ``ui/screens/benchmark.py`` prefills the Run screen from the saved
    #: profile — so a profile the app itself saved with ``batch_runs = 1`` was
    #: refused by the Run screen with "Batch runs must be at least 2." The
    #: floor is 1 because:
    #:
    #: 1. The Run screen's OWN single-run path already uses a run count of 1
    #:    (``ui/screens/benchmark.py`` sets ``num_batch_runs = 1`` for SINGLE
    #:    mode and never validates it). A validator that rejects a value the
    #:    same screen produces is internally inconsistent.
    #: 2. A 1-run batch fabricates nothing: it writes exactly one record, the
    #:    per-run table shows one row, the AVERAGE row equals that run
    #:    (``sum(...)/len(...)`` — there is no ``n - 1`` anywhere in the batch
    #:    path), and the progress bar is determinate with ``total = 1``.
    #: 3. The statistical argument for ``>= 2`` (one sample has no variance) is
    #:    already handled honestly DOWNSTREAM: ``sample_std_dev`` returns
    #:    ``None`` for ``n < 2``, and Insights renders that as an explicit
    #:    "not computable" mark (``format_std_dev`` -> ``—``) rather than
    #:    inventing a zero. Nothing is wrong with the configuration, so there
    #:    is no correctness reason to refuse it.
    #:
    #:    FIX-R3-01 made this sentence TRUE. It was false when written: three
    #:    engine producers (``get_platform_summary``,
    #:    ``get_overall_statistics``, ``get_stats_per_cpu_model``) still wrapped
    #:    ``statistics.stdev`` in ``... if len(...) > 1 else 0`` and both
    #:    Insights tables defaulted the read to ``0``, so a one-sample scale
    #:    painted "Std Dev 0.0". This comment is now enforced by
    #:    ``tests/test_r3_regression_batch.py`` rather than by assertion.
    #: 4. Neither the config schema (``BenchmarkDefaults`` / ``validate_config``
    #:    only require "is a number") nor the Profiles screen bounds it, so the
    #:    ``>= 2`` floor existed nowhere except as an arbitrary asymmetry.
    #:
    #: The CEILING (100) is unchanged and was never in dispute.
    BATCH_RUNS_MIN = 1
    BATCH_RUNS_MAX = 100

    def validate_batch_runs(self, value: str) -> tuple:
        """
        Validate the batch run count.

        Batch runs must be an integer within
        ``[Validation.BATCH_RUNS_MIN, Validation.BATCH_RUNS_MAX]`` = [1, 100].
        This is the ONLY batch-run bound in the package: both the Run screen
        and the Profiles screen call it (FIX-D16), so a value the Profiles
        screen accepts can never be rejected by the Run screen.

        Args:
            value: Raw string from the input widget.

        Returns:
            Tuple of (batch_runs_int, None) on success or (None, error_str) on failure.
        """
        if not value or not value.strip():
            return (None, "Batch runs cannot be empty.")
        try:
            runs = int(value)
        except ValueError:
            return (None, f"'{value}' is not a valid integer for batch runs.")
        if runs < self.BATCH_RUNS_MIN:
            return (None, f"Batch runs must be at least {self.BATCH_RUNS_MIN}.")
        if runs > self.BATCH_RUNS_MAX:
            return (
                None, f"Batch runs must not exceed {self.BATCH_RUNS_MAX}."
            )
        return (runs, None)


# Module-level convenience functions that raise exceptions (for non-UI usage).
def validate_duration(value: str) -> int:
    """Validate duration, raising BenchmarkInputError on failure."""
    result, err = Validation().validate_duration(value)
    if err:
        raise BenchmarkInputError(err)
    return result


def validate_threads(value: str) -> int:
    """Validate threads, raising BenchmarkInputError on failure."""
    result, err = Validation().validate_threads(value)
    if err:
        raise BenchmarkInputError(err)
    return result


def validate_batch_runs(value: str) -> int:
    """Validate batch runs, raising BenchmarkInputError on failure."""
    result, err = Validation().validate_batch_runs(value)
    if err:
        raise BenchmarkInputError(err)
    return result


def validate_inputs(duration: str, threads: str) -> dict:
    """Validate duration and threads together, raising on first failure."""
    return {
        "duration": validate_duration(duration),
        "threads": validate_threads(threads),
    }


def validate_batch_inputs(batch_runs: str, duration: str, threads: str) -> dict:
    """Validate batch inputs together, raising on first failure."""
    return {
        "batch_runs": validate_batch_runs(batch_runs),
        "duration": validate_duration(duration),
        "threads": validate_threads(threads),
    }
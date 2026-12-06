"""WowFactor custom exception hierarchy."""

class WowFactorError(Exception):
    """Base exception for all WowFactor errors."""
    pass

class BenchmarkError(WowFactorError):
    """Base exception for benchmark-related errors."""
    pass

class BenchmarkInputError(BenchmarkError):
    """Raised when benchmark input validation fails."""
    pass

class BenchmarkCancelledError(BenchmarkError):
    """Raised when a benchmark is cancelled by the user."""
    pass


class BenchmarkSaveError(BenchmarkError):
    """Raised when a completed run's result could NOT be persisted (D-02).

    ``core.benchmark.save_benchmark_results`` used to swallow the write error,
    log it, and return the computed record unchanged. The UI worker therefore
    saw a perfectly good-looking result and rendered "✔ RUN COMPLETE / Score: N
    ops/sec / Results file: ..." for a file that did not exist — and on a full
    disk the corpus was left holding a TRUNCATED record (D-19).

    Raising here is what makes the failure reach the user: the run screen's
    ``_single_worker`` catches it and posts ``BenchmarkCompletion(failed=True)``,
    which renders the ✘ RUN FAILED panel instead of a score.
    """
    pass

class BenchmarkTimeoutError(BenchmarkError):
    """Raised when a benchmark exceeds its timeout."""
    pass

class DataLoadError(BenchmarkError):
    """Raised when benchmark data cannot be loaded."""
    pass

class AnalyticsError(WowFactorError):
    """Base exception for analytics-related errors."""
    pass

class DataInsufficientError(AnalyticsError):
    """Raised when insufficient data for analytics."""
    pass

class ExportError(WowFactorError):
    """Base exception for export-related errors."""
    pass

class FormatUnsupportedError(ExportError):
    """Raised when an export format is not supported."""
    pass

class ConfigError(WowFactorError):
    """Base exception for configuration-related errors."""
    pass

class ConfigValidationError(ConfigError):
    """Raised when configuration validation fails."""
    pass

class SystemErrorCustom(WowFactorError):
    """Base exception for system-level errors."""
    pass

class InputValidationError(WowFactorError):
    """Raised when user input fails validation."""
    pass

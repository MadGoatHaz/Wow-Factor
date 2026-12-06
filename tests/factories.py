"""Shared test factories for the WowFactor suite.

R-00 of `work/plans/UI_REVAMP.md` establishes this module as the SINGLE source of
benchmark-result fixtures. Every test that needs a result must build it here, never
as an inline dict literal.

WHY THIS EXISTS (audit §8.2 / plan §5.4)
----------------------------------------
The old tests fabricated **flat** ``{"processor_model": ...}`` dicts. That is exactly
the shape the buggy ``ui/`` readers asked for and exactly the shape ``core/`` has
never produced. The authoritative on-disk shape is **nested** — see
``core/benchmark.py::save_benchmark_results``:

    {
      "timestamp":         "YYYY-MM-DD HH:MM:SS",
      "duration_seconds":  float,
      "total_operations":  int,
      "ops_per_second":    float,
      "num_threads":       int,
      "system": {
          "platform":            str,
          "processor_model":     str,
          "processor_frequency": str,
      },
      "file_path": str,
    }

``core/benchmark.py::_get_all_valid_scores`` validates the nested contract:
``'ops_per_second' in data and 'system' in data and 'processor_model' in data['system']``.

R-02 will introduce ``core/results.py`` with the real ``BenchmarkResult`` dataclass.
``FactoryResult`` below mirrors that planned public API (``cpu_model``, ``platform``,
``frequency``, ``when``, ``is_valid``, ``to_dict()``) so tests written against it keep
working when R-02 lands; R-02 should re-point ``make_result()`` at the real type.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any, Mapping

# ---------------------------------------------------------------------------
# Schema constants — the nested contract, asserted in one place.
# ---------------------------------------------------------------------------

#: Top-level keys of an authoritative result record.
RESULT_TOP_LEVEL_KEYS: tuple[str, ...] = (
    "timestamp",
    "duration_seconds",
    "total_operations",
    "ops_per_second",
    "num_threads",
    "system",
    "file_path",
)

#: Keys that must live INSIDE ``result["system"]`` — never at the top level.
SYSTEM_NESTED_KEYS: tuple[str, ...] = (
    "platform",
    "processor_model",
    "processor_frequency",
)

#: Keys the buggy flat readers used to look for at the TOP level (audit DATA_CONTRACT).
#: Asserted absent from a well-formed record by ``test_flat_keys_are_absent``.
LEGACY_FLAT_KEYS: tuple[str, ...] = SYSTEM_NESTED_KEYS

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"


def _default_timestamp(offset_seconds: int = 0) -> str:
    """A stable-format timestamp string, optionally shifted from now."""
    base = datetime.datetime(2026, 1, 1, 12, 0, 0) + datetime.timedelta(seconds=offset_seconds)
    return base.strftime(TIMESTAMP_FORMAT)


# ---------------------------------------------------------------------------
# make_result_dict — the authoritative nested on-disk shape
# ---------------------------------------------------------------------------


def make_result_dict(
    *,
    timestamp: str | None = None,
    duration_seconds: float = 15.0,
    total_operations: int = 12_345_678,
    ops_per_second: float = 823_045.2,
    num_threads: int = 1,
    platform: str = "linux",
    processor_model: str = "AMD Ryzen 9 5950X 16-Core Processor",
    processor_frequency: str = "3.4GHz",
    file_path: str = "benchmark_results/results_20260101_120000.json",
    **extra: Any,
) -> dict:
    """Build a result dict in the REAL nested shape ``core/`` produces.

    Any key not named above is merged at the top level via ``extra``.
    """
    record: dict[str, Any] = {
        "timestamp": timestamp if timestamp is not None else _default_timestamp(),
        "duration_seconds": duration_seconds,
        "total_operations": total_operations,
        "ops_per_second": ops_per_second,
        "num_threads": num_threads,
        "system": {
            "platform": platform,
            "processor_model": processor_model,
            "processor_frequency": processor_frequency,
        },
        "file_path": file_path,
    }
    record.update(extra)
    return record


# ---------------------------------------------------------------------------
# make_result — typed, immutable, mirrors the planned core/results.py API
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FactoryResult:
    """Frozen stand-in for the planned ``core.results.BenchmarkResult`` (R-02).

    Exposes the same accessor surface the UI is supposed to use, so no test (and
    later no screen) ever hand-rolls ``result["system"]["processor_model"]``.
    """

    timestamp: str
    duration_seconds: float
    total_operations: int
    ops_per_second: float
    num_threads: int
    platform: str
    processor_model: str
    processor_frequency: str
    file_path: str

    # -- convenience accessors (the UI uses THESE, never dict keys) ----------

    @property
    def cpu_model(self) -> str:
        return self.processor_model

    @property
    def frequency(self) -> str:
        return self.processor_frequency

    @property
    def when(self) -> datetime.datetime:
        """Parsed timestamp, for chronological sorting."""
        return datetime.datetime.strptime(self.timestamp, TIMESTAMP_FORMAT)

    @property
    def is_valid(self) -> bool:
        """True iff the record satisfies the nested contract core validates."""
        return bool(self.ops_per_second) and bool(self.processor_model) and bool(self.platform)

    def to_dict(self) -> dict:
        """Back to the authoritative nested on-disk shape (exporters only)."""
        return {
            "timestamp": self.timestamp,
            "duration_seconds": self.duration_seconds,
            "total_operations": self.total_operations,
            "ops_per_second": self.ops_per_second,
            "num_threads": self.num_threads,
            "system": {
                "platform": self.platform,
                "processor_model": self.processor_model,
                "processor_frequency": self.processor_frequency,
            },
            "file_path": self.file_path,
        }


def make_result(**overrides: Any) -> FactoryResult:
    """Build a typed :class:`FactoryResult` from ``make_result_dict`` overrides.

    Recognised override names are the keyword args of :func:`make_result_dict`
    (``platform``, ``processor_model``, ``ops_per_second``, ...). Unknown keys raise
    rather than being silently swallowed, so a typo cannot fabricate a flat record.
    """
    allowed = {
        "timestamp",
        "duration_seconds",
        "total_operations",
        "ops_per_second",
        "num_threads",
        "platform",
        "processor_model",
        "processor_frequency",
        "file_path",
    }
    unknown = set(overrides) - allowed
    if unknown:
        raise TypeError(
            f"make_result() got unexpected keyword argument(s): {sorted(unknown)}. "
            f"Allowed: {sorted(allowed)}"
        )
    record = make_result_dict(**overrides)
    system: Mapping[str, Any] = record["system"]
    return FactoryResult(
        timestamp=record["timestamp"],
        duration_seconds=record["duration_seconds"],
        total_operations=record["total_operations"],
        ops_per_second=record["ops_per_second"],
        num_threads=record["num_threads"],
        platform=system["platform"],
        processor_model=system["processor_model"],
        processor_frequency=system["processor_frequency"],
        file_path=record["file_path"],
    )


def make_results(count: int, *, cpu_model: str | None = None, **overrides: Any) -> list[FactoryResult]:
    """Build ``count`` results, optionally all sharing one ``cpu_model``.

    When ``cpu_model`` is None the results cycle across a small set of distinct
    models so grouping/ranking queries have something to group on.
    """
    models = [cpu_model] if cpu_model else [
        "AMD Ryzen 9 5950X 16-Core Processor",
        "Intel Core i9-13900K",
        "Apple M2 Pro",
    ]
    out: list[FactoryResult] = []
    for i in range(count):
        kwargs = dict(overrides)
        kwargs.setdefault("processor_model", models[i % len(models)])
        kwargs.setdefault("timestamp", _default_timestamp(offset_seconds=i * 3600))
        kwargs.setdefault(
            "ops_per_second", float(800_000 + i * 10_000)
        )
        out.append(make_result(**kwargs))
    return out


def make_invalid_result_dict(**overrides: Any) -> dict:
    """A record that FAILS ``_get_all_valid_scores`` validation (no ``ops_per_second``)."""
    record = make_result_dict(**overrides)
    record.pop("ops_per_second", None)
    return record
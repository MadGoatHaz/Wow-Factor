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

``core/results.py`` (R-02) now provides the real :class:`BenchmarkResult`.
``make_result()`` is re-pointed at it (as this module's R-00 note promised):
it builds the nested dict via :func:`make_result_dict` and runs it through
``core.results.parse_result`` — so every typed fixture in the suite is by
construction a record the real parser accepts. The ``FactoryResult`` stand-in
is deleted (audit C5: delete-or-wire); its accessor surface
(``cpu_model``, ``platform``, ``frequency``, ``when``, ``is_valid``,
``to_dict()``) is identical on the real type.
"""

from __future__ import annotations

import datetime
from typing import Any

from core.results import BenchmarkResult, parse_result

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
    total_operations: int | None = None,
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

    FIX-D11 (fixture honesty): ``total_operations`` is DERIVED from
    ``ops_per_second * duration_seconds`` when the caller does not supply it.

    WHY. ``core.benchmark.save_benchmark_results`` — the only writer that has
    ever produced a corpus record — always satisfies
    ``ops_per_second == total_operations / duration_seconds`` (up to the 2dp/4dp
    it stores). The old independent defaults (``12_345_678`` ops over ``15.0`` s
    at ``823_045.2`` ops/s) happened to be consistent, but the moment a fixture
    overrode ONE of the three the record became one the app could never have
    written — and ``core.results.is_plausible`` now checks exactly that
    consistency. Fixing it here means every fixture in the suite is a record the
    product could produce, instead of patching each call site.

    The default output is UNCHANGED: ``823_045.2 * 15.0 == 12_345_678`` exactly,
    so a no-argument ``make_result_dict()`` is byte-identical to before. Passing
    ``total_operations`` explicitly is still honoured, which is how a test
    deliberately builds a self-contradictory record (see
    ``tests/test_math_honesty_batch.py::TestD11PlausibilityCrossCheck``).
    """
    if total_operations is None:
        # Derive only when the inputs are actually numeric. A fixture that
        # deliberately passes a CORRUPT ``ops_per_second`` (e.g. the string
        # "not a number", used to exercise the unreadable-record path) must not
        # crash the factory — it falls back to the historical default, which is
        # irrelevant for a record that is meant to be invalid anyway.
        if (isinstance(ops_per_second, (int, float))
                and not isinstance(ops_per_second, bool)
                and isinstance(duration_seconds, (int, float))
                and not isinstance(duration_seconds, bool)):
            total_operations = int(round(ops_per_second * duration_seconds))
        else:
            total_operations = 12_345_678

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
# make_result — typed, immutable, the REAL core.results.BenchmarkResult
# ---------------------------------------------------------------------------


def make_result(**overrides: Any) -> BenchmarkResult:
    """Build a real :class:`core.results.BenchmarkResult` from overrides.

    Recognised override names are the keyword args of :func:`make_result_dict`
    (``platform``, ``processor_model``, ``ops_per_second``, ...). Unknown keys raise
    rather than being silently swallowed, so a typo cannot fabricate a flat record.
    The dict is run through ``core.results.parse_result`` — the same gate the
    screens use — so a fixture that does not parse is a test bug, not a silent
    ``None``.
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
        # R-17/R-18 additive provenance (the score-scale markers). Passed
        # through to make_result_dict's ``extra`` merge, so a fixture can be a
        # v2 (current-scale) record: schema_version=2 + wall/warmup seconds.
        "schema_version",
        "wall_time_seconds",
        "warmup_seconds",
    }
    unknown = set(overrides) - allowed
    if unknown:
        raise TypeError(
            f"make_result() got unexpected keyword argument(s): {sorted(unknown)}. "
            f"Allowed: {sorted(allowed)}"
        )
    record = make_result_dict(**overrides)
    result = parse_result(record)
    if result is None:  # pragma: no cover — defaults are always valid
        raise ValueError(
            f"make_result() overrides produced an unparseable record: {record!r}"
        )
    return result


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
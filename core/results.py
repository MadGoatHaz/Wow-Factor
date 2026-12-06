"""Typed, immutable benchmark result model — the ONLY schema-aware module for ``ui/``.

R-02 of ``work/plans/UI_REVAMP.md`` (§5.1) and audit constraint **C4**: the
nested-vs-flat result contract is fixed ONCE, here, behind typed accessors.
``ui/`` must import these types and functions and nothing else result-related;
no screen may hand-roll ``.get("processor_model")`` again (enforced by
``tests/test_result_contract.py``, an AST structural lint).

The authoritative on-disk shape is written by
``core.benchmark.save_benchmark_results`` and validated by
``core.benchmark._get_all_valid_scores``::

    {
      "timestamp":         "YYYY-MM-DD HH:MM:SS",
      "duration_seconds":  float,
      "total_operations":  int,
      "ops_per_second":    float,
      "num_threads":       int,
      "system": {                      # <- NESTED; never at the top level
          "platform":            str,
          "processor_model":     str,
          "processor_frequency": str,
      },
      "file_path": str,
    }

``is_valid_result`` mirrors that validator's contract exactly (presence of
``ops_per_second``, a mapping ``system`` holding ``processor_model``);
``parse_result`` additionally coerces field types and returns ``None`` —
never an exception — for records that cannot be represented.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping

#: Default results directory (resolved at CALL time so tests can repoint it).
BENCHMARK_DIR = "benchmark_results"

#: Timestamp format written by ``core.benchmark.save_benchmark_results``.
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"


# ---------------------------------------------------------------------------
# Typed model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SystemInfo:
    """The nested ``result["system"]`` block."""

    platform: str
    processor_model: str
    processor_frequency: str


@dataclass(frozen=True)
class BenchmarkResult:
    """Authoritative in-memory result. Mirrors ``save_benchmark_results``.

    The UI consumes the convenience accessors (``cpu_model``, ``platform``,
    ``frequency``, ``timestamp``, ``ops_per_second``, ``when``, ``is_valid``)
    and ``to_dict()`` (exporters only). It never reads ``system`` keys itself.
    """

    timestamp: str
    duration_seconds: float
    total_operations: int
    ops_per_second: float
    num_threads: int
    system: SystemInfo
    file_path: str

    # -- convenience accessors (the UI uses THESE, never dict keys) ----------

    @property
    def cpu_model(self) -> str:
        return self.system.processor_model

    @property
    def frequency(self) -> str:
        return self.system.processor_frequency

    @property
    def platform(self) -> str:
        return self.system.platform

    @property
    def when(self) -> datetime:
        """Parsed timestamp for chronological sorting.

        Malformed/missing timestamps never raise; they sort as ``datetime.min``
        (oldest), which keeps total ordering well-defined for partial data.
        """
        try:
            return datetime.strptime(self.timestamp, TIMESTAMP_FORMAT)
        except ValueError:
            return datetime.min

    @property
    def is_valid(self) -> bool:
        """Sanity property for hand-constructed instances.

        ``parse_result`` is the gate for on-disk records; this mirrors the same
        contract (numeric ``ops_per_second``, non-empty ``processor_model``).
        """
        ops = self.ops_per_second
        return (
            isinstance(ops, (int, float))
            and not isinstance(ops, bool)
            and bool(self.system.processor_model)
        )

    def to_dict(self) -> dict[str, Any]:
        """Back to the authoritative nested on-disk shape (exporters only)."""
        return {
            "timestamp": self.timestamp,
            "duration_seconds": self.duration_seconds,
            "total_operations": self.total_operations,
            "ops_per_second": self.ops_per_second,
            "num_threads": self.num_threads,
            "system": {
                "platform": self.system.platform,
                "processor_model": self.system.processor_model,
                "processor_frequency": self.system.processor_frequency,
            },
            "file_path": self.file_path,
        }


# ---------------------------------------------------------------------------
# parsing / validation
# ---------------------------------------------------------------------------


def is_valid_result(raw: Any) -> bool:
    """True iff ``raw`` satisfies the nested contract ``core/`` validates.

    Mirrors ``core.benchmark._get_all_valid_scores``: presence of
    ``ops_per_second``, a mapping ``system``, and ``processor_model`` inside
    that mapping. Deliberately a presence check (not a type check) so this
    module never silently rejects records ``core/`` would accept.
    """
    if not isinstance(raw, Mapping):
        return False
    if "ops_per_second" not in raw:
        return False
    system = raw.get("system")
    if not isinstance(system, Mapping):
        return False
    return "processor_model" in system


def parse_result(raw: Mapping[str, Any]) -> BenchmarkResult | None:
    """Return a typed result, or ``None`` if ``raw`` is malformed. Never raises.

    Applies the :func:`is_valid_result` contract, then coerces field types.
    A record that passes validation but cannot be coerced (e.g. a non-numeric
    ``ops_per_second``) also yields ``None``.
    """
    if not is_valid_result(raw):
        return None
    system: Mapping[str, Any] = raw["system"]
    try:
        return BenchmarkResult(
            timestamp=str(raw.get("timestamp", "")),
            duration_seconds=float(raw.get("duration_seconds", 0.0)),
            total_operations=int(raw.get("total_operations", 0)),
            ops_per_second=float(raw["ops_per_second"]),
            num_threads=int(raw.get("num_threads", 0)),
            system=SystemInfo(
                platform=str(system.get("platform", "")),
                processor_model=str(system["processor_model"]),
                processor_frequency=str(system.get("processor_frequency", "")),
            ),
            file_path=str(raw.get("file_path", "")),
        )
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# collection queries (replace every hand-rolled UI loop)
# ---------------------------------------------------------------------------


def unique_cpu_models(results: Iterable[BenchmarkResult]) -> list[str]:
    """Sorted distinct CPU model names (empty names skipped)."""
    return sorted({r.cpu_model for r in results if r.cpu_model})


def unique_platforms(results: Iterable[BenchmarkResult]) -> list[str]:
    """Sorted distinct platform names (empty names skipped)."""
    return sorted({r.platform for r in results if r.platform})


def group_by_cpu(
    results: Iterable[BenchmarkResult],
) -> dict[str, list[BenchmarkResult]]:
    """Group results by CPU model, preserving first-seen key order."""
    groups: dict[str, list[BenchmarkResult]] = {}
    for result in results:
        groups.setdefault(result.cpu_model, []).append(result)
    return groups


def best_per_cpu(results: Iterable[BenchmarkResult]) -> list[BenchmarkResult]:
    """One row per CPU: the best run, ranked by ``ops_per_second`` desc."""
    groups = group_by_cpu(results)
    best = [
        max(group, key=lambda r: r.ops_per_second)
        for group in groups.values()
        if group
    ]
    best.sort(key=lambda r: r.ops_per_second, reverse=True)
    return best


def rank_results(
    results: Iterable[BenchmarkResult],
) -> list[tuple[int, BenchmarkResult]]:
    """``(1-based rank, result)`` pairs ordered by ``ops_per_second`` desc."""
    ordered = sorted(results, key=lambda r: r.ops_per_second, reverse=True)
    return list(enumerate(ordered, start=1))


def filter_results(
    results: Iterable[BenchmarkResult], query: str
) -> list[BenchmarkResult]:
    """Case-insensitive substring search across CPU model, platform, timestamp.

    This is the single filter implementation the score screens use (audit
    DATA_CONTRACT: the old flat field lists never matched CPU/platform).
    An empty query returns everything.
    """
    pool = list(results)
    if not query:
        return pool
    needle = query.lower()
    return [
        r
        for r in pool
        if needle in r.cpu_model.lower()
        or needle in r.platform.lower()
        or needle in r.timestamp.lower()
    ]


# ---------------------------------------------------------------------------
# index (kills V-01/V18: repeated 3865-file rescans)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResultCounts:
    """Snapshot counts for status strips and data screens."""

    valid: int
    invalid: int
    corrupt: int
    unique_cpus: int
    unique_platforms: int
    last_timestamp: str | None


@dataclass(frozen=True)
class _CacheSlot:
    """One file's cached parse outcome, keyed by (mtime, size)."""

    mtime: float
    size: int
    result: BenchmarkResult | None
    corrupt: bool


class ResultIndex:
    """Thread-safe, mtime-keyed index of parsed benchmark results.

    ``refresh()`` stats every ``*.json`` file and re-parses only files whose
    mtime/size changed, so repeated calls are cheap even on the real
    3865-file corpus. Build it off the UI thread (R-05 workers call
    ``refresh()``); read ``all()``/``counts()`` from the UI thread.
    """

    def __init__(self, directory: str | None = None) -> None:
        self._directory = directory if directory is not None else BENCHMARK_DIR
        self._lock = threading.Lock()
        self._slots: dict[str, _CacheSlot] = {}
        self._results: list[BenchmarkResult] = []
        self._invalid = 0
        self._corrupt = 0

    @property
    def directory(self) -> str:
        return self._directory

    def refresh(self) -> int:
        """Rebuild the snapshot; return the count of VALID results.

        Files are classified: valid (parsed), invalid (JSON ok, contract
        failed), corrupt (JSON unreadable). Removed files drop out; new or
        modified files are (re)parsed.
        """
        with self._lock:
            directory = self._directory
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                names = []

            results: list[BenchmarkResult] = []
            invalid = 0
            corrupt = 0
            seen: set[str] = set()

            for name in names:
                if not name.endswith(".json"):
                    continue
                path = os.path.join(directory, name)
                try:
                    stat = os.stat(path)
                except OSError:
                    corrupt += 1
                    self._slots.pop(path, None)
                    continue
                seen.add(path)
                slot = self._slots.get(path)
                if (
                    slot is None
                    or slot.mtime != stat.st_mtime
                    or slot.size != stat.st_size
                ):
                    slot = self._load_slot(path, stat)
                    self._slots[path] = slot
                if slot.corrupt:
                    corrupt += 1
                elif slot.result is None:
                    invalid += 1
                else:
                    results.append(slot.result)

            for path in list(self._slots):
                if path not in seen:
                    del self._slots[path]

            self._results = results
            self._invalid = invalid
            self._corrupt = corrupt
            return len(results)

    @staticmethod
    def _load_slot(path: str, stat: os.stat_result) -> _CacheSlot:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, ValueError, UnicodeDecodeError):
            # ValueError covers json.JSONDecodeError.
            return _CacheSlot(stat.st_mtime, stat.st_size, None, True)
        result = parse_result(raw)
        return _CacheSlot(stat.st_mtime, stat.st_size, result, False)

    def all(self) -> list[BenchmarkResult]:
        """Snapshot of valid results from the last ``refresh()``."""
        with self._lock:
            return list(self._results)

    def counts(self) -> ResultCounts:
        """Snapshot counts; ``last_timestamp`` is the newest well-formed one."""
        with self._lock:
            results = list(self._results)
            invalid = self._invalid
            corrupt = self._corrupt
        newest = max(results, key=lambda r: r.when, default=None)
        return ResultCounts(
            valid=len(results),
            invalid=invalid,
            corrupt=corrupt,
            unique_cpus=len(unique_cpu_models(results)),
            unique_platforms=len(unique_platforms(results)),
            last_timestamp=newest.timestamp if newest else None,
        )


# Process-wide memo of indexes, keyed by ABSOLUTE directory so tests that
# repoint ``BENCHMARK_DIR`` (or chdir) get a fresh index automatically.
_INDEXES: dict[str, ResultIndex] = {}
_INDEXES_LOCK = threading.Lock()


def get_index(directory: str | None = None) -> ResultIndex:
    """Return the process-wide :class:`ResultIndex` for ``directory``."""
    resolved = directory if directory is not None else BENCHMARK_DIR
    key = os.path.abspath(resolved)
    with _INDEXES_LOCK:
        index = _INDEXES.get(key)
        if index is None:
            index = ResultIndex(resolved)
            _INDEXES[key] = index
        return index


def load_results(directory: str | None = None) -> list[BenchmarkResult]:
    """Refresh the index for ``directory`` and return its valid results.

    The screen-facing entry point: stat-scan + parse-changed makes repeat
    calls cheap, while new/modified result files are always picked up.
    """
    index = get_index(directory)
    index.refresh()
    return index.all()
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
      "schema_version":      int,       # v2 only; ABSENT on legacy v1 files
      "timestamp":         "YYYY-MM-DD HH:MM:SS",
      "duration_seconds":  float,       # MEASURED phase (v2) / whole run (v1)
      "wall_time_seconds": float,       # v2 only: measured + warmup + overhead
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

SCHEMA VERSIONS (R-17 / MATH-01)
--------------------------------
``schema_version`` is NOT a validity criterion: a v1 record is just as valid as
a v2 one and both must keep loading (the shipped ``benchmark_results/`` corpus
was 4056/4056 v1 when this was written and must never be silently dropped).
The versions differ in what ``duration_seconds`` MEANS, which is why they are
exposed on the model:

* **v1** (no ``schema_version`` key on disk — every legacy file):
  ``duration_seconds`` is the whole run wall time INCLUDING the 5 s warmup, and
  ``ops_per_second = total_operations / duration_seconds``. The headline score is
  therefore diluted by ``measured / (warmup + measured)`` — 0.167 at a 1 s
  request, 0.750 at 15 s, 0.923 at 60 s.
* **v2** (written from R-17 on): ``duration_seconds`` is the MEASURED phase only
  and ``ops_per_second`` is the true throughput; ``wall_time_seconds`` carries
  the total v1 stored in ``duration_seconds``.

**v1 and v2 scores are NOT comparable.** For identical hardware a v2 score is
``(warmup + measured) / measured`` times higher than the v1 score of the same
run. Legacy files are deliberately never rewritten: the corpus is heterogeneous
(1113 of 4056 files have ``duration_seconds < WARMUP_DURATION`` and cannot have
been produced by the warmup-inflating code path), so a blanket correction would
mis-state history. ``schema_version`` is what lets a consumer tell the two
scales apart instead of mixing them silently.
"""

from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping

from core import paths

#: Default results directory. FIX-D01 (DATA-INTEGRITY): anchored to the
#: PACKAGE ROOT via core.paths, not to ``os.getcwd()`` — launching the app from
#: another directory used to make every reader look at an empty
#: ``<cwd>/benchmark_results`` and report "NO RESULTS YET" while the user's real
#: corpus sat next to the code. Still a plain module attribute so tests can
#: repoint it (``monkeypatch.setattr(results, "BENCHMARK_DIR", tmp)``).
BENCHMARK_DIR = paths.corpus_dir()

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
    # --- R-17 additive provenance (declared LAST so historical 7-argument
    # --- positional construction keeps working; all three default to the legacy
    # --- v1 reading, so every pre-existing instance is unchanged) -----------
    #: On-disk schema version. ``1`` = legacy (``duration_seconds`` includes the
    #: warmup phase, so ``ops_per_second`` is diluted — MATH-01); ``2`` = the
    #: corrected scale. A record with no ``schema_version`` on disk is ``1``.
    #: v1 and v2 scores are NOT comparable — see the module docstring.
    schema_version: int = 1
    #: Total run wall time including warmup (v2 records only; ``None`` for
    #: legacy ones, where that total is what ``duration_seconds`` holds).
    wall_time_seconds: float | None = None
    #: Discarded warmup phase length (v2 records only; ``None`` for legacy
    #: ones, which did not record it). ``wall_time_seconds - duration_seconds``
    #: is warmup + teardown overhead.
    warmup_seconds: float | None = None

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

    @property
    def is_legacy_score(self) -> bool:
        """True for a v1 record, whose ``ops_per_second`` is warmup-diluted.

        R-17: a labelling aid for consumers that must keep the two score scales
        apart (leaderboards, exports, "your old results" notes). It is NOT a
        validity signal — a v1 record is a perfectly valid result and must keep
        loading and displaying.
        """
        return self.schema_version < 2

    def to_dict(self) -> dict[str, Any]:
        """Back to the authoritative nested on-disk shape (exporters only).

        R-17: the additive provenance keys (``schema_version``,
        ``wall_time_seconds``, ``warmup_seconds``) are emitted ONLY when set, so
        a legacy instance round-trips to exactly the historical 7-key shape that
        the suite and the exporters pin, while a v2 record keeps its provenance
        through a ``to_dict()`` -> ``parse_result()`` cycle.
        """
        record: dict[str, Any] = {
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
        if self.schema_version != 1:
            record["schema_version"] = self.schema_version
        if self.wall_time_seconds is not None:
            record["wall_time_seconds"] = self.wall_time_seconds
        if self.warmup_seconds is not None:
            record["warmup_seconds"] = self.warmup_seconds
        return record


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
            # R-17: additive provenance. Absent keys (every legacy v1 file)
            # coerce to the v1 reading, so old records parse exactly as before.
            schema_version=_coerce_schema_version(raw.get("schema_version")),
            wall_time_seconds=_coerce_optional_seconds(
                raw.get("wall_time_seconds")),
            warmup_seconds=_coerce_optional_seconds(raw.get("warmup_seconds")),
        )
    except (TypeError, ValueError):
        return None


def _coerce_schema_version(value: Any) -> int:
    """Schema version of a raw record; missing or malformed -> ``1`` (legacy).

    Never raises: an unparseable version is treated as the legacy scale rather
    than dropping the record, because dropping legacy results would silently
    delete the user's history (R-17 requirement: old scores keep loading).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 1
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):  # pragma: no cover
        return 1


def schema_version_of(raw: Mapping[str, Any]) -> int:
    """THE inference rule for a raw on-disk record's score scale (R-18).

    Single source of truth, documented once so no consumer re-guesses it:

    * a record that carries an explicit ``schema_version`` key (every file
      written from R-17 on — ``core.benchmark.save_benchmark_results`` emits
      ``"schema_version": 2`` unconditionally) is that version;
    * a record with NO ``schema_version`` key is **v1 (legacy)**. This is not a
      heuristic: the shipped corpus was verified at 0/4056 files carrying the
      key (work/scratch, R-18), and the key did not exist before R-17, so
      absence is unambiguous. Verified 2026-12-06.

    Malformed values (``"not-a-number"``, ``null``, ``NaN``) coerce to ``1``
    rather than dropping the record — history is never silently deleted.
    """
    return _coerce_schema_version(raw.get("schema_version"))


def schema_version_label(version: int) -> str:
    """Human-readable label for a score scale, used by every version indicator.

    ``1`` -> ``"v1 (legacy)"`` (warmup-diluted denominator, MATH-01);
    ``2`` -> ``"v2 (current)"`` (corrected measured-phase denominator).
    Any other integer renders as ``"v{n}"`` so a future schema bump is still
    labelled instead of silently rendered as legacy.
    """
    if version == 1:
        return "v1 (legacy)"
    if version == 2:
        return "v2 (current)"
    return f"v{version}"


def _coerce_optional_seconds(value: Any) -> float | None:
    """An optional duration field; missing/malformed/NaN -> ``None``.

    Never raises, and never invents ``0.0`` for an absent field — ``None`` is
    what tells a consumer "this record did not report it" (a legacy v1 file has
    no ``wall_time_seconds`` at all).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    seconds = float(value)
    if seconds != seconds:  # NaN
        return None
    return seconds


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


def group_by_version(
    results: Iterable[BenchmarkResult],
) -> dict[int, list[BenchmarkResult]]:
    """Group results by schema version, keys sorted DESC (current scale first).

    R-18: the segregation primitive. v1 and v2 ``ops_per_second`` values are
    NOT on one scale (a v2 score is ``(warmup + measured) / measured`` times a
    v1 score of the same run), so every ranking/comparison/trend consumer must
    partition by version BEFORE comparing scores. Keys descending means the
    current scale leads any version-major ordering built on this.
    """
    groups: dict[int, list[BenchmarkResult]] = {}
    for result in results:
        groups.setdefault(result.schema_version, []).append(result)
    return {version: groups[version] for version in sorted(groups, reverse=True)}


# ---------------------------------------------------------------------------
# plausibility (CLOSE-OUT §3.5) — MARK, NEVER MUTATE
# ---------------------------------------------------------------------------
# The corpus holds five records claiming 20-68 BILLION ops/sec with a measured
# window of 0.0-0.0001 s (commit fb5c0dd, 2026-07-12, "replace multiprocessing
# with threading"). They are physically impossible and they occupy the top two
# rows of the user's leaderboard, because ``is_valid_result`` is a pure PRESENCE
# check and performs no plausibility test.
#
# R-17 explicitly evaluated tightening that gate and rejected it: the gate
# dropping legacy records would silently delete the user's history. That
# reasoning is still correct, so this module adds a SEPARATE, READ-ONLY
# classifier instead of touching validation or scoring. Nothing here changes a
# stored score, a ranking input, or a file on disk.
#
# The point is disclosure: the user sees a "68040.93M" headline and is told it
# is suspect, rather than being shown a fabricated best and told nothing.

#: Ops/sec above which no shipped x86/ARM workload has ever measured. The
#: corpus's own plausible ceiling is ~3.2M (QA live runs on the same machine
#: gave 1.57M-3.17M); the smallest impossible record is 20.25 BILLION — a
#: 6,300x gap. The threshold sits in that gap, so it is insensitive to its
#: exact value: anything from 1e8 to 1e10 separates the two populations.
IMPLAUSIBLE_OPS_PER_SECOND: float = 1.0e9

#: A measured window shorter than this cannot have contained the counted work.
#: The R-17 collector records the longest worker window; real runs are >= 0.1 s.
IMPLAUSIBLE_DURATION_SECONDS: float = 1.0e-3


def is_plausible(result: BenchmarkResult) -> bool:
    """True iff ``result`` could plausibly have been measured.

    Read-only and side-effect free. Two independent tests, either of which
    marks a record suspect:

    * an absurd throughput (``> IMPLAUSIBLE_OPS_PER_SECOND``); or
    * a self-inconsistent measurement — ``total_operations`` counted over a
      measured window too short to contain it, i.e. the implied window
      (``ops / ops_per_second``) contradicts the recorded one.

    Returns ``True`` for everything it cannot disprove. This is deliberately
    permissive: a false "suspect" would accuse a genuine result, which is
    worse than the status quo.
    """
    ops = result.ops_per_second
    if not math.isfinite(ops):
        return False
    if ops < 0:
        return False
    if ops > IMPLAUSIBLE_OPS_PER_SECOND:
        return False
    # A non-zero score over a collapsed window is the fb5c0dd signature.
    if ops > 0 and 0.0 <= result.duration_seconds < IMPLAUSIBLE_DURATION_SECONDS:
        return False
    return True


def implausibility_reason(result: BenchmarkResult) -> str | None:
    """Why ``result`` is suspect, or ``None`` if it is plausible.

    The reason NAMES the evidence (a 68-billion rate, a 0.0000 s window) so the
    disclosure can be specific rather than a bare "invalid".
    """
    if is_plausible(result):
        return None
    ops = result.ops_per_second
    if not math.isfinite(ops) or ops < 0:
        return "non-finite or negative score"
    if ops > IMPLAUSIBLE_OPS_PER_SECOND:
        return (
            f"physically impossible rate ({ops:,.0f} ops/sec); "
            f"measured window was {result.duration_seconds:.4f}s"
        )
    return (
        f"collapsed measured window ({result.duration_seconds:.4f}s) "
        f"cannot contain {result.total_operations:,} operations"
    )


def split_plausible(
    results: Iterable[BenchmarkResult],
) -> tuple[list[BenchmarkResult], list[BenchmarkResult]]:
    """``(plausible, suspect)`` — partition WITHOUT reordering or dropping.

    Order within each half is preserved, so a caller can show the suspect rows
    separately (flagged) instead of silently hiding them.
    """
    plausible: list[BenchmarkResult] = []
    suspect: list[BenchmarkResult] = []
    for result in results:
        (plausible if is_plausible(result) else suspect).append(result)
    return plausible, suspect


def best_per_cpu(results: Iterable[BenchmarkResult]) -> list[BenchmarkResult]:
    """One row per (CPU, schema version): the best run of each scale.

    R-18: version-aware on purpose. A CPU with both legacy and current runs
    yields TWO rows — its best v1 and its best v2 — because merging them into
    one "best" would either hide the legacy result or let the (always higher)
    v2 score silently represent it. The returned list is ordered
    **version-major** (current scale first, then legacy), each version block
    ranked by ``ops_per_second`` desc, so no consumer can rank a v1 row
    against a v2 row by position alone.
    """
    best: list[BenchmarkResult] = []
    # group_by_version yields keys descending (current scale first), so the
    # blocks below are already version-major; within each block, best-first.
    for _version, version_results in group_by_version(results).items():
        groups = group_by_cpu(version_results)
        block = [
            max(group, key=lambda r: r.ops_per_second)
            for group in groups.values()
            if group
        ]
        block.sort(key=lambda r: r.ops_per_second, reverse=True)
        best.extend(block)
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
    #: CLOSE-OUT §3.3: how many results sit on each score scale, keyed by
    #: ``schema_version``. The main menu was the one place that stated a
    #: corpus size ("4056 runs") with no scale qualifier, so a user could not
    #: tell whether their number was on the legacy or the corrected scale.
    #: Defaults to empty so any existing positional construction still works.
    scales: Mapping[int, int] = field(default_factory=dict)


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
        scale_counts: dict[int, int] = {}
        for result in results:
            scale_counts[result.schema_version] = (
                scale_counts.get(result.schema_version, 0) + 1
            )
        return ResultCounts(
            valid=len(results),
            invalid=invalid,
            corrupt=corrupt,
            unique_cpus=len(unique_cpu_models(results)),
            unique_platforms=len(unique_platforms(results)),
            last_timestamp=newest.timestamp if newest else None,
            scales=dict(sorted(scale_counts.items())),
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
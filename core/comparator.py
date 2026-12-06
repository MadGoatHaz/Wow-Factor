#!/usr/bin/env python3
"""
Results comparison tool for WowFactor TUI.
Allows comparing two benchmark runs side-by-side with percentage differences.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from core import paths
from core.results import read_result_file

logger = logging.getLogger(__name__)


@dataclass
class ComparisonResult:
    """Result of comparing two benchmark runs."""
    run1_name: str
    run2_name: str
    metrics: dict[str, tuple[float, float, float]]

    def format_comparison(self) -> str:
        """Format comparison result as a readable string."""
        lines: list[str] = [
            "=" * 60,
            "RESULTS COMPARISON",
            "=" * 60,
            f"Run 1: {self.run1_name}",
            f"Run 2: {self.run2_name}",
            "",
            "METRIC              RUN 1           RUN 2           DIFF %",
        ]

        for metric, (val1, val2, diff) in self.metrics.items():
            if metric == "ops_per_second":
                line = f"{metric:20} {val1:>15,.0f}  {val2:>15,.0f}  {diff:+.1f}%"
            else:
                line = f"{metric:20} {val1:>15}  {val2:>15}  {diff:+.1f}%"
            lines.append(line)

        lines.extend([
            "",
            "=" * 60,
            "Legend: + = Run 2 is faster/better, - = Run 1 is faster/better",
            "=" * 60,
        ])

        return "\n".join(lines)


class ResultsComparator:
    """
    Compares benchmark results from different runs.

    Loads results from JSON files and provides comparison functionality.
    """

    def __init__(self, data_dir: str | None = None) -> None:
        # FIX-CORPUS-ISOLATION: the constructor used to ``os.makedirs`` its
        # data_dir — a read-only comparator silently CREATING the corpus
        # directory was one of the write paths into the user's
        # benchmark_results/ from tests (test_harness_all_paths constructs it
        # with the CWD-relative default). Every reader here already handles a
        # missing directory (get_available_results guards with os.path.exists,
        # load_result catches OSError), so the side effect is removed: a
        # comparator never creates anything.
        #
        # FIX-D01 (DATA-INTEGRITY): the default was the CWD-relative literal
        # ``"benchmark_results"``, i.e. the SAME corpus-split defect as
        # ``core.benchmark.BENCHMARK_DIR`` — found by the same grep, so it is
        # anchored here too rather than left as the last CWD-relative corpus
        # reference in the package. ``None`` resolves at CALL time through
        # ``core.paths`` (which is also what keeps a repointed
        # ``core.results.BENCHMARK_DIR`` working); the resolved value under
        # pytest is unchanged, because pytest runs from the project root.
        self.data_dir: str = data_dir if data_dir is not None else paths.corpus_dir()

    def get_available_results(self) -> list[str]:
        """Get list of available benchmark result files."""
        results: list[str] = []
        if os.path.exists(self.data_dir):
            for filename in sorted(os.listdir(self.data_dir)):
                if filename.endswith(".json"):
                    results.append(filename)
        return results

    @lru_cache(maxsize=128)  # noqa: B019
    def load_result(self, filename: str) -> dict[str, Any] | None:
        """Load a single benchmark result from file.

        FIX-D06: routed through :func:`core.results.read_result_file`, the
        package's single corpus-read contract. This reader used to catch
        ``(json.JSONDecodeError, OSError)`` — which misses ``UnicodeDecodeError``
        (a ``ValueError`` that is NOT a ``JSONDecodeError``), so a non-UTF-8
        corpus file would have crashed it too. Its own required-field check is
        deliberately KEPT: it is stricter than ``is_valid_result`` (it also
        wants ``duration_seconds`` and ``total_operations``) and narrowing it
        would change what this comparator reports.
        """
        filepath = os.path.join(self.data_dir, filename)
        data, error = read_result_file(filepath)
        if error is not None:
            return None

        # Validate required fields
        required_fields: list[str] = [
            "ops_per_second",
            "duration_seconds",
            "total_operations",
        ]
        if not isinstance(data, dict) or not all(
            field in data for field in required_fields
        ):
            return None

        return data

    def compare_runs(
        self,
        run1_file: str,
        run2_file: str,
    ) -> ComparisonResult | None:
        """
        Compare two benchmark runs.

        Args:
            run1_file: Filename of first benchmark result
            run2_file: Filename of second benchmark result

        Returns:
            ComparisonResult with metrics and percentage differences,
            or None if comparison failed
        """
        logger.info("Comparing runs: %s vs %s", run1_file, run2_file)
        data1 = self.load_result(run1_file)
        data2 = self.load_result(run2_file)

        if not data1 or not data2:
            logger.warning("Cannot compare: one or both results not found "
                           "(%s, %s)", run1_file, run2_file)
            return None

        # Extract metrics for comparison
        metrics: dict[str, tuple[float | str, float | str, float]] = {}

        # Operations per second (higher is better)
        ops1 = data1.get("ops_per_second", 0)
        ops2 = data2.get("ops_per_second", 0)
        if ops1 > 0:
            diff_pct = ((ops2 - ops1) / ops1) * 100
            metrics["ops_per_second"] = (ops1, ops2, diff_pct)

        # Duration (lower is better for same workload)
        dur1 = data1.get("duration_seconds", 0)
        dur2 = data2.get("duration_seconds", 0)
        if dur1 > 0:
            diff_pct = ((dur2 - dur1) / dur1) * 100
            metrics["duration_seconds"] = (dur1, dur2, diff_pct)

        # Total operations (higher is better)
        total1 = data1.get("total_operations", 0)
        total2 = data2.get("total_operations", 0)
        if total1 > 0:
            diff_pct = ((total2 - total1) / total1) * 100
            metrics["total_operations"] = (total1, total2, diff_pct)

        # Number of threads
        threads1 = data1.get("num_threads", 1)
        threads2 = data2.get("num_threads", 1)
        metrics["num_threads"] = (threads1, threads2, 0.0)

        # System info comparison
        sys1 = data1.get("system", {})
        sys2 = data2.get("system", {})

        cpu1 = sys1.get("processor_model", "Unknown")
        cpu2 = sys2.get("processor_model", "Unknown")
        metrics["cpu_model"] = (cpu1, cpu2, 0.0)

        # Platform comparison
        plat1 = sys1.get("platform", "Unknown")
        plat2 = sys2.get("platform", "Unknown")
        metrics["platform"] = (plat1, plat2, 0.0)

        return ComparisonResult(
            run1_name=run1_file,
            run2_name=run2_file,
            metrics=metrics,
        )

    def compare_multiple(
        self,
        files: list[str],
    ) -> dict[tuple[str, str], ComparisonResult | None]:
        """
        Compare multiple benchmark runs against each other.

        Args:
            files: List of filenames to compare

        Returns:
            Dictionary mapping (file1, file2) tuples to ComparisonResults
        """
        logger.info("Starting multi-comparison of %d files", len(files))
        results: dict[tuple[str, str], ComparisonResult | None] = {}

        for i in range(len(files)):
            for j in range(i + 1, len(files)):
                key = (files[i], files[j])
                results[key] = self.compare_runs(files[i], files[j])

        return results

    def get_best_run(self) -> str | None:
        """Get the filename of the best performing benchmark run."""
        results = self.get_available_results()
        if not results:
            return None

        best_ops = 0
        best_file: str | None = None

        for filename in results:
            data = self.load_result(filename)
            if data and data.get("ops_per_second", 0) > best_ops:
                best_ops = data["ops_per_second"]
                best_file = filename

        return best_file

    def get_stats_for_run(self, filename: str) -> dict[str, Any] | None:
        """Get statistics for a specific benchmark run."""
        data = self.load_result(filename)
        if not data:
            return None

        stats: dict[str, Any] = {
            "filename": filename,
            "timestamp": data.get("timestamp", "Unknown"),
            "ops_per_second": data.get("ops_per_second", 0),
            "duration_seconds": data.get("duration_seconds", 0),
            "total_operations": data.get("total_operations", 0),
            "num_threads": data.get("num_threads", 1),
            "cpu_model": data.get("system", {}).get("processor_model", "Unknown"),
        }

        return stats
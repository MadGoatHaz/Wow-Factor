"""R-02 — ``core/results.py`` typed model, collection queries, and index.

Plan §9 (R-02 done criteria): pure-Python tests, NO UI imports. Covers
``parse_result`` on the real nested shape, malformed inputs -> ``None``,
``filter_results`` across cpu/platform/timestamp, ``best_per_cpu`` ranking,
``ResultIndex.refresh`` counts — plus an agreement check of the index against
the REAL ``core.benchmark._get_all_valid_scores`` validator on whatever corpus
exists in the repo (the plan's "17 valid of 3865" criterion, asserted as
agreement rather than a machine-specific literal).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from core.results import (
    BENCHMARK_DIR,
    BenchmarkResult,
    ResultCounts,
    ResultIndex,
    SystemInfo,
    best_per_cpu,
    filter_results,
    get_index,
    group_by_cpu,
    is_valid_result,
    load_results,
    parse_result,
    rank_results,
    unique_cpu_models,
    unique_platforms,
)
from factories import (
    make_invalid_result_dict,
    make_result,
    make_result_dict,
    make_results,
)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_dir(tmp_path, monkeypatch):
    """Point core.results at an empty temp corpus directory."""
    target = tmp_path / "benchmark_results"
    target.mkdir()
    monkeypatch.setattr("core.results.BENCHMARK_DIR", str(target))
    return target


def write_json(directory, record, name):
    (directory / name).write_text(json.dumps(record), encoding="utf-8")


AMD = "AMD Ryzen 9 5950X 16-Core Processor"
INTEL = "Intel Core i9-13900K"


# ---------------------------------------------------------------------------
# model + parsing
# ---------------------------------------------------------------------------


class TestParseResult:
    def test_parses_the_real_nested_shape(self):
        record = make_result_dict(
            processor_model=AMD,
            platform="linux",
            ops_per_second=823_045.2,
            num_threads=8,
            timestamp="2026-01-01 12:00:00",
            file_path="benchmark_results/results_x.json",
        )
        result = parse_result(record)
        assert isinstance(result, BenchmarkResult)
        assert result.cpu_model == AMD
        assert result.platform == "linux"
        assert result.frequency == "3.4GHz"
        assert result.ops_per_second == pytest.approx(823_045.2)
        assert result.num_threads == 8
        assert result.timestamp == "2026-01-01 12:00:00"
        assert result.file_path == "benchmark_results/results_x.json"
        assert isinstance(result.system, SystemInfo)

    def test_to_dict_round_trips_to_nested_shape(self):
        result = make_result(processor_model=INTEL, platform="Windows")
        record = result.to_dict()
        assert set(record) == {
            "timestamp",
            "duration_seconds",
            "total_operations",
            "ops_per_second",
            "num_threads",
            "system",
            "file_path",
        }
        assert set(record["system"]) == {
            "platform",
            "processor_model",
            "processor_frequency",
        }
        assert parse_result(record) == result

    def test_result_is_frozen(self):
        result = make_result()
        with pytest.raises(Exception):
            result.ops_per_second = 1.0  # type: ignore[misc]

    @pytest.mark.parametrize(
        "raw",
        [
            None,
            42,
            "not a mapping",
            {},
            {"ops_per_second": 100.0},  # no system block
            {"ops_per_second": 100.0, "system": {}},  # no processor_model
            {"ops_per_second": 100.0, "system": "not-a-mapping"},
            # THE legacy flat shape — the bug this module exists to reject:
            {
                "timestamp": "2026-01-01 12:00:00",
                "ops_per_second": 100.0,
                "processor_model": AMD,
                "platform": "linux",
            },
        ],
    )
    def test_malformed_returns_none_never_raises(self, raw):
        assert parse_result(raw) is None
        assert is_valid_result(raw) is False

    def test_non_numeric_ops_is_rejected_by_coercion(self):
        raw = make_result_dict()
        raw["ops_per_second"] = "fast"
        assert parse_result(raw) is None

    def test_validity_mirrors_core_validator(self):
        """is_valid_result must accept exactly what _get_all_valid_scores accepts."""
        import core.benchmark

        nested = make_result_dict()
        flat = make_result_dict()
        flat["processor_model"] = flat["system"].pop("processor_model")

        # Run BOTH validators over the same two records in an isolated dir.
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "benchmark_results")
            os.makedirs(target)
            write_json(Path(target), nested, "nested.json")
            write_json(Path(target), flat, "flat.json")
            original_dir = core.benchmark.BENCHMARK_DIR
            original_cache = dict(core.benchmark._cache)
            try:
                core.benchmark.BENCHMARK_DIR = target
                core.benchmark._cache.clear()
                accepted = core.benchmark._get_all_valid_scores()
            finally:
                core.benchmark.BENCHMARK_DIR = original_dir
                core.benchmark._cache.clear()
                core.benchmark._cache.update(original_cache)

        assert [s["system"]["processor_model"] for s in accepted] == [
            nested["system"]["processor_model"]
        ]
        assert is_valid_result(nested) is True
        assert is_valid_result(flat) is False


class TestAccessors:
    def test_when_parses_timestamp(self):
        result = make_result(timestamp="2026-03-04 05:06:07")
        assert result.when == datetime(2026, 3, 4, 5, 6, 7)

    def test_when_malformed_sorts_oldest_never_raises(self):
        assert make_result(timestamp="garbage").when == datetime.min
        assert make_result(timestamp="").when == datetime.min

    def test_is_valid_on_wellformed(self):
        assert make_result().is_valid is True

    def test_frequency_and_platform_expose_system_block(self):
        result = make_result(platform="darwin", processor_frequency="3.2GHz")
        assert result.frequency == "3.2GHz"
        assert result.platform == "darwin"


# ---------------------------------------------------------------------------
# collection queries
# ---------------------------------------------------------------------------


class TestCollectionQueries:
    def test_unique_cpu_models_sorted_and_deduped(self):
        results = [
            make_result(processor_model=INTEL),
            make_result(processor_model=AMD),
            make_result(processor_model=AMD),
        ]
        assert unique_cpu_models(results) == sorted([AMD, INTEL])

    def test_unique_cpu_models_skips_empty_names(self):
        results = [make_result(processor_model=""), make_result(processor_model=AMD)]
        assert unique_cpu_models(results) == [AMD]

    def test_unique_platforms_sorted_and_deduped(self):
        results = [
            make_result(platform="Windows"),
            make_result(platform="linux"),
            make_result(platform="linux"),
        ]
        assert unique_platforms(results) == ["Windows", "linux"]

    def test_group_by_cpu(self):
        results = [
            make_result(processor_model=AMD, ops_per_second=100.0),
            make_result(processor_model=INTEL, ops_per_second=200.0),
            make_result(processor_model=AMD, ops_per_second=300.0),
        ]
        groups = group_by_cpu(results)
        assert set(groups) == {AMD, INTEL}
        assert [r.ops_per_second for r in groups[AMD]] == [100.0, 300.0]

    def test_best_per_cpu_one_row_per_cpu_ranked_desc(self):
        results = [
            make_result(processor_model=AMD, ops_per_second=100.0),
            make_result(processor_model=INTEL, ops_per_second=500.0),
            make_result(processor_model=AMD, ops_per_second=900.0),
            make_result(processor_model=AMD, ops_per_second=200.0),
        ]
        best = best_per_cpu(results)
        assert len(best) == 2
        assert [r.ops_per_second for r in best] == [900.0, 500.0]
        assert best[0].cpu_model == AMD

    def test_rank_results_pairs(self):
        results = [
            make_result(processor_model=AMD, ops_per_second=100.0),
            make_result(processor_model=INTEL, ops_per_second=300.0),
            make_result(processor_model="Third", ops_per_second=200.0),
        ]
        ranked = rank_results(results)
        assert [rank for rank, _ in ranked] == [1, 2, 3]
        assert [r.ops_per_second for _, r in ranked] == [300.0, 200.0, 100.0]

    def test_filter_matches_cpu_platform_and_timestamp(self):
        results = [
            make_result(processor_model=AMD, platform="linux", timestamp="2026-01-01 10:00:00"),
            make_result(processor_model=INTEL, platform="Windows", timestamp="2026-02-02 11:00:00"),
            make_result(processor_model="Other", platform="darwin", timestamp="2026-03-03 12:00:00"),
        ]
        # CPU substring (case-insensitive)
        assert [r.cpu_model for r in filter_results(results, "ryzen")] == [AMD]
        assert [r.cpu_model for r in filter_results(results, "intel")] == [INTEL]
        # Platform substring
        assert [r.platform for r in filter_results(results, "WINDOWS")] == ["Windows"]
        assert [r.platform for r in filter_results(results, "darwin")] == ["darwin"]
        # Timestamp substring
        assert len(filter_results(results, "2026-02-02")) == 1
        # No match
        assert filter_results(results, "zzz-nothing") == []
        # Empty query returns everything
        assert len(filter_results(results, "")) == 3

    def test_filter_does_not_mutate_input(self):
        results = make_results(4)
        snapshot = list(results)
        filter_results(results, "AMD")
        assert results == snapshot


# ---------------------------------------------------------------------------
# ResultIndex
# ---------------------------------------------------------------------------


class TestResultIndex:
    def test_refresh_counts_valid_invalid_corrupt(self, isolated_dir):
        write_json(isolated_dir, make_result_dict(), "a.json")
        write_json(isolated_dir, make_result_dict(processor_model=INTEL), "b.json")
        write_json(isolated_dir, make_invalid_result_dict(), "bad.json")
        (isolated_dir / "corrupt.json").write_text("{not json", encoding="utf-8")
        (isolated_dir / "notes.txt").write_text("ignored", encoding="utf-8")

        index = ResultIndex(str(isolated_dir))
        valid = index.refresh()
        assert valid == 2
        counts = index.counts()
        assert isinstance(counts, ResultCounts)
        assert counts.valid == 2
        assert counts.invalid == 1
        assert counts.corrupt == 1
        assert counts.unique_cpus == 2
        assert counts.unique_platforms == 1
        assert counts.last_timestamp is not None

    def test_all_returns_typed_results(self, isolated_dir):
        write_json(isolated_dir, make_result_dict(processor_model=AMD), "a.json")
        index = ResultIndex(str(isolated_dir))
        index.refresh()
        results = index.all()
        assert len(results) == 1
        assert isinstance(results[0], BenchmarkResult)
        assert results[0].cpu_model == AMD

    def test_new_file_appears_on_next_refresh(self, isolated_dir):
        index = ResultIndex(str(isolated_dir))
        assert index.refresh() == 0
        write_json(isolated_dir, make_result_dict(), "a.json")
        assert index.refresh() == 1
        assert index.counts().valid == 1

    def test_modified_file_is_reparsed(self, isolated_dir):
        write_json(isolated_dir, make_result_dict(ops_per_second=100.0), "a.json")
        index = ResultIndex(str(isolated_dir))
        index.refresh()
        assert index.all()[0].ops_per_second == pytest.approx(100.0)

        # Same size, different content: bump mtime explicitly so the
        # mtime+size key cannot mask the change on coarse filesystems.
        write_json(isolated_dir, make_result_dict(ops_per_second=999.0), "a.json")
        stat = os.stat(isolated_dir / "a.json")
        os.utime(isolated_dir / "a.json", (stat.st_atime, stat.st_mtime + 10))
        index.refresh()
        assert index.all()[0].ops_per_second == pytest.approx(999.0)

    def test_deleted_file_drops_out(self, isolated_dir):
        write_json(isolated_dir, make_result_dict(), "a.json")
        index = ResultIndex(str(isolated_dir))
        assert index.refresh() == 1
        (isolated_dir / "a.json").unlink()
        assert index.refresh() == 0
        assert index.all() == []

    def test_missing_directory_is_empty_not_an_error(self, tmp_path):
        index = ResultIndex(str(tmp_path / "does_not_exist"))
        assert index.refresh() == 0
        counts = index.counts()
        assert (counts.valid, counts.invalid, counts.corrupt) == (0, 0, 0)
        assert counts.last_timestamp is None

    def test_get_index_memoizes_per_absolute_directory(self, isolated_dir, tmp_path):
        first = get_index(str(isolated_dir))
        assert get_index(str(isolated_dir)) is first
        other = tmp_path / "other_results"
        other.mkdir()
        assert get_index(str(other)) is not first

    def test_load_results_reads_directory(self, isolated_dir):
        write_json(isolated_dir, make_result_dict(processor_model=AMD), "a.json")
        write_json(isolated_dir, make_result_dict(processor_model=INTEL), "b.json")
        results = load_results(str(isolated_dir))
        assert sorted(unique_cpu_models(results)) == sorted([AMD, INTEL])

    def test_load_results_default_uses_module_constant(self, isolated_dir):
        """load_results() with no argument resolves BENCHMARK_DIR at CALL time."""
        import core.results

        write_json(isolated_dir, make_result_dict(), "a.json")
        assert core.results.BENCHMARK_DIR == str(isolated_dir)
        assert len(load_results()) == 1


# ---------------------------------------------------------------------------
# agreement with the REAL core validator
# ---------------------------------------------------------------------------


class TestAgreementWithCoreValidator:
    """R-02 done criteria: the index must agree with core on the real corpus.

    The plan phrases this as "17 valid of 3865" — that count is machine-
    specific, so the durable assertion is AGREEMENT with
    ``core.benchmark._get_all_valid_scores`` (same files, same contract),
    which is what keeps the screens and the core helpers consistent.
    """

    def test_index_agrees_with_core_on_real_corpus(self):
        import core.benchmark
        from core.benchmark import _get_all_valid_scores

        if not os.path.isdir(BENCHMARK_DIR):
            pytest.skip("no benchmark_results/ corpus in this checkout")

        # Cache-polite: snapshot and restore core.benchmark's cache so this
        # test cannot leak real-corpus state into later tests.
        original_cache = dict(core.benchmark._cache)
        try:
            index = ResultIndex(BENCHMARK_DIR)
            valid_count = index.refresh()
            core_scores = _get_all_valid_scores()
        finally:
            core.benchmark._cache.clear()
            core.benchmark._cache.update(original_cache)

        assert valid_count == len(core_scores), (
            f"core.results accepted {valid_count} records but core.benchmark "
            f"accepted {len(core_scores)} — the two validators have diverged"
        )
        index_files = {r.file_path for r in index.all()}
        core_files = {s.get("file_path", "") for s in core_scores}
        # file_path is written by save_benchmark_results; compare on it when
        # both sides have it, else fall back to (model, timestamp) identity.
        if index_files and core_files:
            assert index_files == core_files
        else:
            index_ids = {(r.cpu_model, r.timestamp) for r in index.all()}
            core_ids = {
                (s["system"]["processor_model"], s.get("timestamp", ""))
                for s in core_scores
            }
            assert index_ids == core_ids
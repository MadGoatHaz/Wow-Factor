"""R-00 — the shared result fixtures must match the shape ``core/`` really produces.

Plan references: ``work/plans/UI_REVAMP.md`` §5.4, §8.2, §9 (R-00).

The old suite fabricated **flat** ``{"processor_model": ...}`` dicts. That is the
shape the buggy ``ui/`` readers asked for and the shape ``core/`` has never
produced, which is why the schema defect survived 866 green tests. These tests pin
the fixtures to the authoritative **nested** contract and — critically — prove the
difference against the real validator, ``core.benchmark._get_all_valid_scores``.
"""

from __future__ import annotations

import json

import pytest

from factories import (
    LEGACY_FLAT_KEYS,
    RESULT_TOP_LEVEL_KEYS,
    SYSTEM_NESTED_KEYS,
    make_invalid_result_dict,
    make_result,
    make_result_dict,
    make_results,
)


# ---------------------------------------------------------------------------
# shape
# ---------------------------------------------------------------------------


class TestNestedShape:
    def test_top_level_keys_are_exactly_the_contract(self):
        record = make_result_dict()
        assert set(record) == set(RESULT_TOP_LEVEL_KEYS)

    def test_system_block_holds_the_nested_keys(self):
        record = make_result_dict()
        assert isinstance(record["system"], dict)
        assert set(record["system"]) == set(SYSTEM_NESTED_KEYS)

    def test_no_legacy_flat_keys_at_top_level(self):
        """The defect this replaces: readers looked for these at the TOP level."""
        record = make_result_dict()
        for key in LEGACY_FLAT_KEYS:
            assert key not in record, (
                f"{key!r} must live inside record['system'], not at the top level"
            )

    def test_overrides_do_not_flatten_the_schema(self):
        record = make_result_dict(processor_model="Intel Core i9-13900K", num_threads=8)
        assert record["system"]["processor_model"] == "Intel Core i9-13900K"
        assert record["num_threads"] == 8
        assert set(record["system"]) == set(SYSTEM_NESTED_KEYS)

    def test_record_is_json_round_trippable(self):
        """``core/`` writes these to disk with ``json.dump``; they must survive it."""
        record = make_result_dict()
        assert json.loads(json.dumps(record)) == record

    def test_timestamp_format_matches_core(self):
        record = make_result_dict()
        # core/benchmark.py: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        import datetime

        parsed = datetime.datetime.strptime(record["timestamp"], "%Y-%m-%d %H:%M:%S")
        assert isinstance(parsed, datetime.datetime)


# ---------------------------------------------------------------------------
# typed factory
# ---------------------------------------------------------------------------


class TestTypedFactory:
    def test_make_result_returns_the_frozen_model(self):
        from core.results import BenchmarkResult

        result = make_result()
        # R-02 re-pointed the factory at the REAL type (no more stand-in).
        assert isinstance(result, BenchmarkResult)

    def test_accessors_mirror_the_dict(self):
        result = make_result(processor_model="Apple M2 Pro", platform="darwin")
        record = result.to_dict()
        assert result.cpu_model == record["system"]["processor_model"] == "Apple M2 Pro"
        assert result.platform == record["system"]["platform"] == "darwin"
        assert result.frequency == record["system"]["processor_frequency"]

    def test_to_dict_round_trips_to_the_nested_shape(self):
        result = make_result()
        assert set(result.to_dict()) == set(RESULT_TOP_LEVEL_KEYS)
        assert set(result.to_dict()["system"]) == set(SYSTEM_NESTED_KEYS)

    def test_well_formed_record_is_valid(self):
        assert make_result().is_valid is True

    def test_unknown_override_is_rejected_not_silently_dropped(self):
        """A typo must not be able to fabricate a flat record."""
        with pytest.raises(TypeError, match="unexpected keyword argument"):
            make_result(processor_mode="typo")

    def test_make_results_varies_cpu_models(self):
        results = make_results(6)
        assert len(results) == 6
        assert len({r.cpu_model for r in results}) > 1, "expected distinct CPU models"

    def test_make_results_single_cpu_mode(self):
        results = make_results(4, cpu_model="AMD Ryzen 9 5950X 16-Core Processor")
        assert {r.cpu_model for r in results} == {"AMD Ryzen 9 5950X 16-Core Processor"}


# ---------------------------------------------------------------------------
# cross-check against the REAL core validator
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_benchmark_dir(tmp_path, monkeypatch):
    """Point ``core.benchmark`` at an empty temp directory and clear its cache."""
    import core.benchmark as benchmark

    target = tmp_path / "benchmark_results"
    target.mkdir()
    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    return target


class TestAgainstRealValidator:
    """The decisive check: does ``core/`` actually ACCEPT these fixtures?"""

    def _write(self, directory, record, name="results_test.json"):
        (directory / name).write_text(json.dumps(record), encoding="utf-8")

    def test_nested_fixture_is_accepted_by_core(self, isolated_benchmark_dir):
        from core.benchmark import _get_all_valid_scores

        self._write(isolated_benchmark_dir, make_result_dict())
        scores = _get_all_valid_scores()
        assert len(scores) == 1, "core rejected the nested fixture — the shape is wrong"
        assert scores[0]["system"]["processor_model"]

    def test_invalid_fixture_is_rejected_by_core(self, isolated_benchmark_dir):
        from core.benchmark import _get_all_valid_scores

        self._write(isolated_benchmark_dir, make_invalid_result_dict())
        assert _get_all_valid_scores() == []

    def test_legacy_flat_fixture_is_rejected_by_core(self, isolated_benchmark_dir):
        """Proves the old fixtures were the bug, not a harmless shorthand.

        This is the exact shape the pre-revamp tests built and the exact shape the
        buggy ``ui/`` readers asked for. ``core/`` has never accepted it.
        """
        from core.benchmark import _get_all_valid_scores

        flat = {
            "timestamp": "2026-01-01 12:00:00",
            "duration_seconds": 15.0,
            "total_operations": 12345678,
            "ops_per_second": 823045.2,
            "num_threads": 1,
            "processor_model": "AMD Ryzen 9 5950X 16-Core Processor",
            "platform": "linux",
            "processor_frequency": "3.4GHz",
        }
        self._write(isolated_benchmark_dir, flat)
        assert _get_all_valid_scores() == [], (
            "core accepted a FLAT record — the nested contract asserted here is wrong"
        )

    def test_mixed_directory_reports_only_valid_records(self, isolated_benchmark_dir):
        from core.benchmark import _get_all_valid_scores

        self._write(isolated_benchmark_dir, make_result_dict(), "results_a.json")
        self._write(
            isolated_benchmark_dir, make_result_dict(processor_model="Intel Core i9-13900K"),
            "results_b.json",
        )
        self._write(isolated_benchmark_dir, make_invalid_result_dict(), "results_bad.json")
        scores = _get_all_valid_scores()
        assert len(scores) == 2
        assert {s["system"]["processor_model"] for s in scores} == {
            "AMD Ryzen 9 5950X 16-Core Processor",
            "Intel Core i9-13900K",
        }
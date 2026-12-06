"""R-07 — the export pipeline (plan §6.2/§8.4, audit D2/D23).

The pre-revamp suite tested ``ExportMenuScreen`` (unregistered, swallowed
errors, wrote fixed-name files into the CWD) and dead ``export_to_csv``
methods. Export now has ONE path — ``core.exporters.export_results`` — and
these tests drive it through the real ScoresScreen export button.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import pytest
import xml.etree.ElementTree as ET

import core.exporters as exporters
from conftest import NESTED_CORPUS_AMD, pause_until, pilot_app, wowfactor_app
from core.exporters import EXPORT_FORMATS, export_results
from factories import make_result_dict
from ui.screens.scores import ScoresScreen
from textual.widgets import Button, Select


def _sample_results(n: int = 2) -> list[dict]:
    return [
        make_result_dict(
            processor_model=NESTED_CORPUS_AMD,
            platform="linux",
            ops_per_second=123_456_789.0 + i,
            num_threads=8,
            timestamp=f"2026-01-0{i + 1} 12:00:00",
            file_path=f"benchmark_results/sample_{i}.json",
        )
        for i in range(n)
    ]


class TestExportResultsHelper:
    """The single core path every screen calls."""

    @pytest.mark.parametrize("fmt", EXPORT_FORMATS)
    def test_writes_all_four_formats_with_timestamped_names(self, tmp_path, fmt):
        """Names stay chronological AND carry the FIX-R3-02 uniqueness tail.

        The shape used to be ``unit_test_<YYYYmmdd>_<HHMMSS>.<ext>`` — SECOND
        resolution with nothing else, so two exports of one prefix inside a
        single second resolved to the SAME path and the second ``os.replace``
        silently destroyed the first. The name now mirrors the corpus writer's
        FIX-D20 rule: ``<prefix>_<stamp>_<pid>_<seq>.<ext>``. The timestamp is
        still the leading, fixed-width part, so ``sorted()`` over the directory
        is still chronological.
        """
        payload = _sample_results()
        path = export_results(payload, fmt, "unit_test", dest_dir=str(tmp_path))
        assert os.path.exists(path)
        assert os.path.basename(path).startswith("unit_test_")
        assert path.endswith(f".{fmt}")
        # Timestamp segments FIRST (YYYYmmdd_HHMMSS = 8 digits + 6 digits),
        # then the uniqueness tail (pid + monotonic seq). The prefix itself may
        # contain underscores, so the contract is checked on the TAIL.
        stem = os.path.basename(path)[: -len(fmt) - 1]
        segments = stem.split("_")
        assert len(segments) >= 4, segments
        date_seg, time_seg, pid_seg, seq_seg = segments[-4:]
        assert len(date_seg) == 8 and date_seg.isdigit(), segments
        assert len(time_seg) == 6 and time_seg.isdigit(), segments
        assert pid_seg.isdigit(), segments
        assert len(seq_seg) == 6 and seq_seg.isdigit(), segments

    def test_two_exports_in_one_second_never_replace_each_other(self, fmt="csv"):
        """FIX-R3-02 TEETH: both payloads must survive on disk.

        Pre-fix both calls produced one path and the first file's contents were
        gone with no trace.
        """
        import tempfile
        from datetime import datetime
        from unittest.mock import patch

        from core import exporters as exporters_module
        from factories import make_result_dict

        def one(ops: float) -> list[dict]:
            return [make_result_dict(ops_per_second=ops, num_threads=1)]

        frozen = datetime(2026, 12, 6, 10, 30, 0)
        with tempfile.TemporaryDirectory() as td:
            with patch.object(exporters_module, "datetime") as fake_dt:
                fake_dt.now.return_value = frozen
                fake_dt.strptime.side_effect = (
                    lambda v, f: datetime.strptime(v, f))
                first = export_results(one(111.0), fmt, "same", dest_dir=td)
                second = export_results(one(222.0), fmt, "same", dest_dir=td)

            assert first != second, "two exports in one second collided"
            written = sorted(p.name for p in Path(td).iterdir())
            assert len(written) == 2, written
            bodies = [p.read_text() for p in sorted(Path(td).iterdir())]
            assert any("111.0" in b for b in bodies), bodies
            assert any("222.0" in b for b in bodies), bodies

    def test_creates_missing_dest_dir(self, tmp_path):
        target = tmp_path / "nested" / "exports"
        export_results(_sample_results(1), "csv", "made_dir", dest_dir=str(target))
        assert target.is_dir()

    def test_bad_format_raises_value_error(self, tmp_path):
        with pytest.raises(ValueError):
            export_results([], "xlsx", "nope", dest_dir=str(tmp_path))

    def test_csv_round_trip(self, tmp_path):
        payload = _sample_results()
        path = export_results(payload, "csv", "rt", dest_dir=str(tmp_path))
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        # CsvExporter prefixes a '# export_timestamp=...' metadata line;
        # the rest is header + one row per record.
        data_rows = [r for r in rows if r and not r[0].startswith("#")]
        assert len(data_rows) == len(payload) + 1

    def test_json_round_trip(self, tmp_path):
        payload = _sample_results()
        path = export_results(payload, "json", "rt", dest_dir=str(tmp_path))
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        # JsonExporter wraps: {"metadata": {...}, "benchmarks": [...]}
        assert isinstance(data, dict) and "metadata" in data
        assert isinstance(data["benchmarks"], list)
        assert len(data["benchmarks"]) == len(payload)

    def test_xml_round_trip(self, tmp_path):
        payload = _sample_results(1)
        path = export_results(payload, "xml", "rt", dest_dir=str(tmp_path))
        tree = ET.parse(path)
        assert tree.getroot() is not None

    def test_yaml_round_trip(self, tmp_path):
        payload = _sample_results(1)
        path = export_results(payload, "yaml", "rt", dest_dir=str(tmp_path))
        text = open(path, encoding="utf-8").read()
        # YamlExporter writes a hand-rolled document: metadata comments +
        # a 'benchmarks:' block with cpu/score/timestamp/platform keys.
        assert "benchmarks:" in text
        assert "score: 123456789.0" in text
        assert "cpu:" in text


class TestScoresScreenExportButton:
    """The button drives the real pipeline; failures surface real text."""

    async def test_export_writes_file_and_restores_button(
        self, nested_results_corpus, tmp_path, monkeypatch
    ):
        export_dir = tmp_path / "exports"
        monkeypatch.setattr(exporters, "EXPORT_DIR", str(export_dir))

        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            button = screen.query_one("#export_button", Button)
            assert not button.disabled

            screen.action_export()
            # The worker writes off the UI thread; wait for the file.
            await pause_until(
                pilot, lambda: list(export_dir.glob("best_scores_*.csv"))
                if export_dir.exists() else []
            )
            written = list(export_dir.glob("best_scores_*.csv"))
            assert len(written) == 1
            await pilot.pause()
            assert button.disabled is False
            assert button.label == "Export"

    async def test_export_of_empty_dataset_warns_without_writing(
        self, tmp_path, monkeypatch
    ):
        import core.benchmark as benchmark
        import core.results as results

        export_dir = tmp_path / "exports"
        monkeypatch.setattr(exporters, "EXPORT_DIR", str(export_dir))
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(empty))
        monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
        monkeypatch.setattr(results, "BENCHMARK_DIR", str(empty))

        async with pilot_app(app=wowfactor_app(), screen=ScoresScreen()) as pilot:
            screen = pilot.app.screen
            await pause_until(pilot, lambda: screen._loaded)
            screen.action_export()
            await pilot.pause()
            assert not export_dir.exists(), "empty export wrote a file"
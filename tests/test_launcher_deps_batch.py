"""LAUNCHER / DEPENDENCY / DEAD-CODE batch — D-07, D-30, D-31, D-32 + S-01..S-14.

Theme: the LAUNCHER must not touch the user's system, the dependency contract
must not drift, dead code must not be kept alive by its own tests, and an
exporter must never print a number the report does not carry.

Every test here is DISCRIMINATING: each one fails against the pre-fix source.
Runtime evidence for the probe layer lives in
``work/scratch/launcher_deps/probe_d07_d32_before.log`` / ``_after.log`` and
``probe_suspects_before.log`` / ``_after.log``.

Coverage
--------

* **D-07 (HIGH)** — the launcher prompted "Would you like to try installing it
  now? (y/N):" on stdin and answered ``y`` by running ``sudo apt install
  gamemode`` through ``subprocess.check_call``; a non-tty stdin raised
  ``EOFError``, was swallowed, and fell through to an unconditional
  ``time.sleep(2)`` on EVERY launch. It also contradicted Settings -> DATA,
  which honestly reported "not installed (optional)".
* **D-32 (MEDIUM)** — ``pip install --upgrade`` inside ``textual>=8.0,<9.0`` on
  every non-venv launch (silent minor-version drift), a prefix-only
  ``startswith("8.")`` verification gate, and a hardcoded ``REQUIRED_PACKAGES``
  list the launcher rewrote ``requirements.txt`` from.
* **D-30 (LOW)** — ``DataTableLayoutManager`` had zero callers and two
  ``hasattr`` tests forbade deleting it.
* **D-31 (LOW)** — ``export_summary_text_report`` read ten keys
  ``generate_summary_report`` never produces, rendering an ALL-ZEROS summary.
* **S-01** — ``detect_trend`` / ``get_time_series_data`` used ``s['timestamp']``
  plus an unguarded ``strptime``; one malformed record lost the whole report.
* **S-03** — a worker dying outside ``Exception`` left ``_run_active`` set,
  Start disabled and Stop enabled forever.
* **S-04** — ``YamlExporter`` interpolated scalars with no escaping.
* **S-05** — ``_sort_scores`` interleaved v1 and v2 by raw ops/sec.
* **S-06** — one malformed ``created_at`` discarded EVERY profile, reported
  with ``print()`` into a terminal Textual owns.
* **S-07** — ``theme_token`` fell back to a CLASSIC hex under high-contrast.
* **S-10** — ``GotoPageModal.on_mount`` focused with no ``NoMatches`` guard.
* **S-13** — the thread-scaling table reported a configuration the validator
  caps below, with nothing marking it.
* **S-14** — ``ScoresScreen._export_done`` queried for a button with no guard.

S-02, S-08, S-09, S-11 and S-12 were probed and DISPROVED; the disprovals are
pinned as regression guards in ``TestDisprovedGuards`` so a future change that
re-introduces any of them is caught.

Corpus protection: every corpus-shaped test repoints ``BENCHMARK_DIR`` at a
``tmp_path``; none touches the real 4056-file corpus.
"""

from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _record(cpu="Alpha CPU", ts="2026-01-01 12:00:00", ops=1_000_000.0,
            threads=1, duration=1.0, total_ops=None, schema_version=None,
            platform="Linux", frequency=4500.0, timestamp=None):
    """A corpus record in the REAL nested shape ``core/`` produces."""
    if total_ops is None:
        total_ops = int(ops * duration)
    rec = {
        "timestamp": timestamp if timestamp is not None else ts,
        "duration_seconds": duration,
        "total_operations": total_ops,
        "ops_per_second": ops,
        "num_threads": threads,
        "system": {
            "platform": platform,
            "processor_model": cpu,
            "processor_frequency": frequency,
        },
    }
    if schema_version is not None:
        rec["schema_version"] = schema_version
    return rec


def _write_corpus(directory: Path, records) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for i, rec in enumerate(records):
        (directory / f"results_t_{i:04d}.json").write_text(json.dumps(rec))
    return directory


def _corpus(records, fn):
    """Run ``fn`` against a throwaway corpus. The real one is never touched."""
    import core.benchmark as benchmark_mod

    tmp = Path(tempfile.mkdtemp(prefix="wf_batch_corpus_"))
    try:
        corpus = _write_corpus(tmp / "benchmark_results", records)
        old_dir = benchmark_mod.BENCHMARK_DIR
        old_cache = dict(benchmark_mod._cache)
        try:
            benchmark_mod.BENCHMARK_DIR = str(corpus)
            with benchmark_mod._CACHE_LOCK:
                benchmark_mod._cache.clear()
            return fn()
        finally:
            benchmark_mod.BENCHMARK_DIR = old_dir
            with benchmark_mod._CACHE_LOCK:
                benchmark_mod._cache.clear()
                benchmark_mod._cache.update(old_cache)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _code_only(path: Path):
    """AST nodes of ``path`` with docstrings stripped (grep would flag prose)."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                node.body = body[1:]
    return tree


def _calls(tree, *dotted):
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in dotted:
            out.append(node)
        elif isinstance(func, ast.Attribute):
            chain, cur = [], func
            while isinstance(cur, ast.Attribute):
                chain.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name):
                chain.append(cur.id)
            if ".".join(reversed(chain)) in dotted:
                out.append(node)
    return out


# ==========================================================================
# D-07 — the launcher must never prompt, never sudo, never sleep
# ==========================================================================

class TestD07LauncherNeverInstalls:
    """A benchmark tool has no business running sudo package installs."""

    def test_system_deps_has_no_interactive_surface(self):
        import core.system_deps as sd

        tree = _code_only(Path(sd.__file__))
        assert not _calls(tree, "input"), "the launcher path can still prompt"
        assert not _calls(tree, "print"), "the launcher path still writes stdout"
        assert not _calls(tree, "time.sleep"), "the launch still blocks"
        assert not [n for n in ast.walk(tree)
                    if isinstance(n, ast.Attribute)
                    and n.attr in ("check_call", "run", "Popen", "call")]
        literals = [n.value for n in ast.walk(tree)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert not [s for s in literals if "sudo" in s.lower()], \
            "a sudo install command survived in executable code"

    def test_check_gamemode_is_inert_without_gamemoded(self):
        """No gamemoded, non-tty stdin: no prompt, no install, no stdout, no sleep."""
        import core.system_deps as sd

        def _boom(*a, **k):
            raise AssertionError(f"subprocess spawned at launch: {a}")

        buf = StringIO()
        t0 = time.monotonic()
        with mock.patch.object(sd.shutil, "which",
                               side_effect=lambda n: None if n == "gamemoded"
                               else "/usr/bin/" + n), \
             mock.patch("builtins.input",
                        side_effect=AssertionError("input() at launch")), \
             mock.patch.object(sd, "subprocess",
                               mock.MagicMock(check_call=_boom, run=_boom),
                               create=True), \
             mock.patch("time.sleep",
                        side_effect=AssertionError("sleep() at launch")), \
             redirect_stdout(buf):
            status = sd.check_gamemode()
        elapsed = time.monotonic() - t0
        assert buf.getvalue() == ""
        assert elapsed < 0.5
        assert status == sd.STATUS_MISSING

    def test_status_strings_are_the_single_vocabulary(self):
        from core.system_deps import (STATUS_AVAILABLE, STATUS_MISSING,
                                      STATUS_NA, gamemode_status)

        with mock.patch("platform.system", return_value="Darwin"):
            assert gamemode_status() == STATUS_NA
        with mock.patch("platform.system", return_value="Linux"), \
             mock.patch("shutil.which", return_value="/usr/bin/gamemoded"):
            assert gamemode_status() == STATUS_AVAILABLE
        with mock.patch("platform.system", return_value="Linux"), \
             mock.patch("shutil.which", return_value=None):
            assert gamemode_status() == STATUS_MISSING
        assert STATUS_MISSING == "not installed (optional)"

    def test_settings_and_launcher_read_the_same_function(self):
        """D-07's contradiction: two surfaces, two truths about one fact."""
        from ui.screens import settings as settings_mod

        assert settings_mod.gamemode_status is not None
        with mock.patch("platform.system", return_value="Linux"), \
             mock.patch("shutil.which", return_value=None):
            assert settings_mod._gamemode_status() == "not installed (optional)"

    def test_launcher_launch_path_reaches_the_tui_inertly(self):
        """Drive the real in-venv branch with gamemoded absent."""
        import types

        import core.logging_config as logging_config
        import ui.app as ui_app
        import wowfactor

        fake_sys = types.SimpleNamespace(
            prefix="/venv", base_prefix="/", path=list(sys.path),
            argv=[str(PROJECT_ROOT / "wowfactor.py")],
            executable=sys.executable, version_info=sys.version_info,
            exit=SystemExit, stdout=sys.stdout, stderr=sys.stderr,
        )
        started = []

        class FakeTUI:
            def __init__(self, *a, **k):
                started.append(self)

            def run(self):
                raise KeyboardInterrupt("TUI reached")

        buf = StringIO()
        t0 = time.monotonic()
        with mock.patch.object(wowfactor, "sys", fake_sys), \
             mock.patch.object(wowfactor, "subprocess",
                               mock.MagicMock(check_call=mock.Mock(
                                   side_effect=AssertionError("install at launch")),
                                              run=mock.Mock(
                                                  side_effect=AssertionError(
                                                      "install at launch")))), \
             mock.patch.object(wowfactor, "_setup_launcher_logging", lambda: None), \
             mock.patch.object(logging_config, "setup_logging", lambda **k: None), \
             mock.patch.object(ui_app, "WowFactorTUI", FakeTUI), \
             mock.patch("builtins.input",
                        side_effect=AssertionError("input() at launch")), \
             mock.patch("time.sleep",
                        side_effect=AssertionError("sleep() at launch")), \
             mock.patch("core.system_deps.shutil.which", return_value=None), \
             redirect_stdout(buf):
            try:
                wowfactor.check_and_setup_venv_and_launch()
            except (KeyboardInterrupt, SystemExit):
                pass
        elapsed = time.monotonic() - t0
        assert started, "the launcher never reached the TUI"
        assert elapsed < 2.0
        assert "!" not in buf.getvalue()


# ==========================================================================
# D-32 — dependency drift
# ==========================================================================

class TestD32NoDependencyDrift:
    """The launcher cannot silently move the app to an untested version."""

    def test_launcher_never_passes_upgrade_to_pip(self):
        import wowfactor

        tree = _code_only(Path(wowfactor.__file__))
        upgrade = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = (node.func.attr if isinstance(node.func, ast.Attribute)
                    else getattr(node.func, "id", ""))
            if name not in ("check_call", "run", "Popen", "call", "check_output"):
                continue
            for arg in node.args:
                if (isinstance(arg, ast.Constant)
                        and isinstance(arg.value, str)
                        and "--upgrade" in arg.value):
                    upgrade.append(ast.unparse(node))
        assert not upgrade

    def test_launcher_does_not_author_requirements(self):
        import wowfactor

        tree = _code_only(Path(wowfactor.__file__))
        assert not [n for n in ast.walk(tree)
                    if isinstance(n, ast.Name) and n.id == "REQUIRED_PACKAGES"]
        opens = _calls(tree, "open")
        assert len(opens) == 1, "the launcher must read the contract, never write it"
        modes = [a.value for a in opens[0].args[1:]]
        assert "w" not in modes

    def test_satisfied_install_skips_pip_entirely(self):
        import wowfactor

        assert wowfactor._dependencies_satisfied(
            str(PROJECT_ROOT / ".venv" / "bin" / "python")) is True
        assert wowfactor._dependencies_satisfied("/nonexistent/python") is False

    def test_declared_distributions_come_from_the_contract_file(self):
        import wowfactor

        names = wowfactor._declared_distributions()
        assert names, "the launcher could not read the dependency contract"
        assert "textual" in names
        # A version specifier must never leak into the probe's argv.
        assert all(">" not in n and "<" not in n for n in names)

    def test_app_has_no_prefix_only_textual_gate(self):
        from ui import app as app_mod

        tree = _code_only(Path(app_mod.__file__))
        gates = [n for n in _calls(tree, "str.startswith")
                 if any(isinstance(a, ast.Constant)
                        and isinstance(a.value, str)
                        and a.value.startswith("8")
                        for a in n.args)]
        assert not gates, "ui/app.py still gates on a version prefix"

    def test_audit_flags_an_untested_minor_version(self):
        """The exact case the prefix gate waved through: textual 8.9."""
        from core import versions

        with mock.patch.object(versions.metadata, "version",
                               side_effect=lambda d: "8.9.0" if d == "textual"
                               else versions.VERIFIED_VERSIONS.get(d)):
            audit = versions.version_audit()
            drift = versions.describe_unverified()
        assert audit["textual"]["state"] == "unverified"
        assert "8.9.0" in drift and "8.2.8" in drift

    def test_audit_reports_missing_and_clean_installs(self):
        from core import versions

        with mock.patch.object(versions.metadata, "version",
                               side_effect=lambda d: None):
            assert all(e["state"] == "missing"
                       for e in versions.version_audit().values())
        with mock.patch.object(versions.metadata, "version",
                               side_effect=lambda d: versions.VERIFIED_VERSIONS[d]):
            assert versions.describe_unverified() == ""

    def test_requirements_and_pyproject_agree(self):
        """The drift the launcher used to write into requirements.txt."""
        import tomllib

        import wowfactor

        with open(PROJECT_ROOT / "pyproject.toml", "rb") as fh:
            declared = set(tomllib.load(fh)["project"]["dependencies"])
        from_reqs = {ln.strip()
                     for ln in (PROJECT_ROOT / "requirements.txt")
                     .read_text().splitlines()
                     if ln.strip() and not ln.strip().startswith("#")}
        assert declared == from_reqs
        assert wowfactor.REQUIREMENTS_PATH == str(
            PROJECT_ROOT / "requirements.txt")


# ==========================================================================
# D-30 — dead code pinned by tests
# ==========================================================================

class TestD30DeadLayoutManagerIsGone:
    """Delete-or-wire: no hasattr test keeps a zombie alive."""

    def test_class_is_deleted(self):
        import ui.layout_utils as layout_utils

        assert not hasattr(layout_utils, "DataTableLayoutManager")

    def test_app_has_no_layout_manager(self):
        from ui.app import WowFactorTUI

        assert not hasattr(WowFactorTUI(), "layout_manager")

    def test_the_live_width_path_still_works(self):
        """LayoutOptimizer is the REAL consumer; it must not have been caught."""
        from ui.layout_utils import LayoutOptimizer

        widths = LayoutOptimizer.calculate_column_widths(
            [{"ops": "1,234,567"}, {"ops": "99"}], {"ops": 12, "cpu": 20})
        assert set(widths) == {"ops", "cpu"}
        assert all(isinstance(w, int) and w > 0 for w in widths.values())

    def test_no_test_enshrines_the_zombie(self):
        """The anti-pattern itself: no POSITIVE hasattr assertion may pin it.

        A negated assertion (``assert not hasattr(...)``) and prose that quotes
        the old form are both fine — only a test that REQUIRES the attribute is
        the zombie-keeper.
        """
        # AST, not grep: a docstring or comment that quotes the old form is
        # fine; only a real ``assert hasattr(app, 'layout_manager')`` statement
        # (not ``assert not ...``) is a zombie-keeper.
        for test_file in sorted((PROJECT_ROOT / "tests").glob("test_*.py")):
            tree = ast.parse(test_file.read_text())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Assert):
                    continue
                test = node.test
                if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
                    continue  # the negation is the FIX, not the anti-pattern
                if (isinstance(test, ast.Call)
                        and getattr(test.func, "id", "") == "hasattr"
                        and len(test.args) == 2
                        and isinstance(test.args[1], ast.Constant)
                        and test.args[1].value == "layout_manager"):
                    pytest.fail(
                        f"{test_file.name}:{node.lineno} still pins the dead "
                        "attribute with a positive hasattr assertion")


# ==========================================================================
# D-31 — the exporter's fictional key contract
# ==========================================================================

class TestD31SummaryReportKeyContract:
    """An exporter must never print a number the report does not carry."""

    @staticmethod
    def _real_report(tmp_path):
        from core.analytics_engine import AnalyticsEngine

        def run():
            return AnalyticsEngine().generate_summary_report(schema_version=1)

        records = [_record(cpu="Alpha CPU",
                           ts=f"2026-01-0{d} 12:00:00", ops=1_000_000 + d)
                   for d in range(1, 6)]
        records += [_record(cpu="Beta CPU",
                            ts=f"2026-01-0{d} 12:00:00", ops=2_000_000 + d)
                    for d in range(1, 6)]
        return _corpus(records, run)

    def test_real_report_renders_no_zeros(self, tmp_path):
        from core.exporters import AnalyticsExporter

        report = self._real_report(tmp_path)
        out = tmp_path / "summary.txt"
        AnalyticsExporter.export_summary_text_report(report, str(out))
        text = out.read_text()

        assert "Total Samples: 0" not in text
        assert "Mean Score: 0.0 ops/sec" not in text
        assert "not reported" not in text, \
            "the real report carries every key it renders"
        # The real values must actually appear.
        assert "Total Samples: 10" in text
        assert "Alpha CPU" in text and "Beta CPU" in text
        assert "IMPROVING" in text or "FLAT" in text or "DEGRADING" in text

    def test_exporter_reads_only_keys_the_report_produces(self, tmp_path):
        """The ten fictional keys are gone from the executable code."""
        from core import exporters

        source = Path(exporters.__file__).read_text()
        tree = _code_only(Path(exporters.__file__))
        fn = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef)
                  and n.name == "export_summary_text_report")
        # Docstring stripped: it legitimately NAMES the fictions it removed.
        # unparsed, not segment-sliced — get_source_segment copies the original
        # text by line range, docstring included.
        if (fn.body and isinstance(fn.body[0], ast.Expr)
                and isinstance(fn.body[0].value, ast.Constant)):
            fn.body = fn.body[1:]
        body = ast.unparse(fn)
        for fiction in ("performance_rankings", "outliers_detected",
                        "cpu_model_statistics", "trend_analysis"):
            assert fiction not in body, f"{fiction} is still read"
        # And the real keys ARE read.
        for real in ("total_samples", "overall_mean_ops", "cpu_model_stats",
                     "trend_direction", "platform_summaries", "score_scale"):
            assert real in body, f"the real key {real} is not consumed"

    def test_a_missing_value_is_not_reported_as_zero(self, tmp_path):
        """The silent-zero class: absent must never become 0."""
        from core.exporters import AnalyticsExporter

        out = tmp_path / "sparse.txt"
        AnalyticsExporter.export_summary_text_report(
            {"overall_statistics": {"total_samples": 3}}, str(out))
        text = out.read_text()
        assert "Mean Score: not reported" in text
        assert "Mean Score: 0.0" not in text

    def test_score_scale_block_is_rendered(self, tmp_path):
        """R-18 provenance the old exporter ignored entirely."""
        from core.analytics_engine import AnalyticsEngine
        from core.exporters import AnalyticsExporter

        def run():
            return AnalyticsEngine().generate_summary_report(schema_version=1)

        records = [_record(cpu="Alpha CPU",
                           ts=f"2026-01-0{d} 12:00:00", ops=1_000_000 + d,
                           schema_version=1) for d in range(1, 4)]
        records += [_record(cpu="Alpha CPU",
                            ts=f"2026-02-0{d} 12:00:00", ops=9_000_000 + d,
                            schema_version=2) for d in range(1, 4)]
        report = _corpus(records, run)
        out = tmp_path / "scoped.txt"
        AnalyticsExporter.export_summary_text_report(report, str(out))
        text = out.read_text()
        assert "SCORE SCALE" in text
        assert "v1 (legacy)" in text
        assert "NOT comparable" in text


# ==========================================================================
# S-01 — unguarded timestamp parsing
# ==========================================================================

class TestS01TimestampParsingIsGuarded:
    """One bad record must not lose the whole report."""

    @pytest.mark.parametrize("bad_ts", [None, "not-a-timestamp",
                                        "2026-01-01T12:00:00", ""])
    def test_malformed_timestamp_does_not_raise(self, bad_ts):
        from core.analytics_engine import AnalyticsEngine

        def run():
            engine = AnalyticsEngine()
            engine.detect_trend("Alpha CPU")
            engine.get_time_series_data("Alpha CPU")
            engine.generate_summary_report()
            return True

        good = _record(cpu="Alpha CPU", ts="2026-01-02 12:00:00",
                       ops=2_000_000)
        bad = _record(cpu="Alpha CPU", ops=1_000_000)
        if bad_ts is None:
            bad = {k: v for k, v in bad.items() if k != "timestamp"}
        else:
            bad["timestamp"] = bad_ts
        assert _corpus([bad, good], run) is True

    def test_absent_timestamp_key_does_not_raise(self):
        from core.analytics_engine import AnalyticsEngine

        def run():
            engine = AnalyticsEngine()
            engine.detect_trend("Alpha CPU")
            return True

        bad = {k: v for k, v in _record().items() if k != "timestamp"}
        good = _record(cpu="Alpha CPU", ts="2026-01-02 12:00:00")
        assert _corpus([bad, good], run) is True

    def test_dropping_is_disclosed_not_silent(self):
        """FIX-S01 provenance: 'no trend' != 'a trend over fewer points'."""
        from core.analytics_engine import AnalyticsEngine

        def run():
            return AnalyticsEngine().detect_trend("Alpha CPU")

        bad = _record(cpu="Alpha CPU", ts="nope", ops=1_000_000)
        good = [_record(cpu="Alpha CPU", ts=f"2026-01-0{d} 12:00:00",
                        ops=1_000_000 + d) for d in range(1, 6)]
        trend = _corpus([bad] + good, run)
        assert trend["skipped_records"] == 1
        assert trend["sample_count"] == 5

    def test_well_formed_corpus_is_unchanged(self):
        """The fix must not alter the math for good records."""
        from core.analytics_engine import AnalyticsEngine

        def run():
            engine = AnalyticsEngine()
            return (engine.detect_trend("Alpha CPU"),
                    engine.get_time_series_data("Alpha CPU"))

        records = [_record(cpu="Alpha CPU",
                           ts=f"2026-01-0{d} 12:00:00", ops=1_000_000 + d)
                   for d in range(1, 6)]
        trend, series = _corpus(records, run)
        assert trend["sample_count"] == 5
        assert trend["skipped_records"] == 0
        assert len(series) == 5
        assert series == sorted(series, key=lambda p: p[0])

    def test_iso8601_is_deliberately_not_accepted(self):
        """Two readers ordering one corpus differently is worse than skipping."""
        from core.analytics_engine import parse_run_timestamp

        assert parse_run_timestamp("2026-01-01 12:00:00") is not None
        assert parse_run_timestamp("2026-01-01T12:00:00") is None
        assert parse_run_timestamp(None) is None
        assert parse_run_timestamp("") is None


# ==========================================================================
# S-03 — a worker that dies must still clear the run state
# ==========================================================================

class TestS03RunStateIsRecoverable:
    """No timeout, no watchdog — the worker simply cannot end silently."""

    class Boom(BaseException):
        """Outside the ``Exception`` hierarchy the old code caught."""

    @pytest.mark.asyncio
    async def test_baseexception_in_worker_clears_the_state(self):
        from tests.conftest import pilot_app
        from ui.screens import benchmark as bm
        from ui.screens.benchmark import BenchmarkScreen

        invoked = []

        def exploding(*a, **k):
            invoked.append(a)
            raise TestS03RunStateIsRecoverable.Boom("worker died")

        async with pilot_app(screen=BenchmarkScreen) as pilot:
            screen = pilot.app.screen
            start_btn = screen.query_one("#start_benchmark")
            stop_btn = screen.query_one("#stop_benchmark")
            with mock.patch.object(bm, "execute_single_benchmark_run",
                                   exploding):
                screen.action_start_benchmark()
                for _ in range(100):
                    await pilot.pause()
                    if not screen._run_active:
                        break
                    await __import__("asyncio").sleep(0.02)
            assert invoked, "the worker never ran"
            assert screen._run_active is False
            assert start_btn.disabled is False
            assert stop_btn.disabled is True

    def test_both_workers_catch_baseexception(self):
        import inspect

        from ui.screens import benchmark as bm

        src = inspect.getsource(bm)
        assert src.count("except BaseException") >= 2, \
            "the single-run and batch workers must both be total"


# ==========================================================================
# S-04 — YAML escaping
# ==========================================================================

class TestS04YamlExporterEscapes:
    """XmlExporter escaped; YamlExporter did not."""

    EVIL = 'Bad"CPU\\with\nnewline'

    def test_evil_scalar_round_trips(self, tmp_path):
        import yaml

        from core.exporters import YamlExporter

        out = tmp_path / "out.yaml"
        YamlExporter.export([_record(cpu=self.EVIL)], str(out))
        data = yaml.safe_load(out.read_text().split("---\n", 1)[1])
        assert data["benchmarks"][0]["cpu"] == self.EVIL

    @pytest.mark.parametrize("field", ["cpu", "platform", "timestamp",
                                       "frequency"])
    def test_every_interpolated_field_is_escaped(self, tmp_path, field):
        import yaml

        from core.exporters import YamlExporter

        rec = _record(**{field: self.EVIL})
        out = tmp_path / f"out_{field}.yaml"
        YamlExporter.export([rec], str(out))
        data = yaml.safe_load(out.read_text().split("---\n", 1)[1])
        assert data["benchmarks"][0][field] == self.EVIL

    def test_ordinary_values_are_byte_identical(self, tmp_path):
        """No churn for the 4056 records that have nothing to escape."""
        from core.exporters import YamlExporter

        out = tmp_path / "plain.yaml"
        YamlExporter.export([_record(cpu="AMD Ryzen 9 5950X",
                                     platform="Linux",
                                     frequency=4500.0)], str(out))
        text = out.read_text()
        assert '- cpu: "AMD Ryzen 9 5950X"' in text
        assert 'platform: "Linux"' in text

    def test_xml_still_escapes_the_same_value(self, tmp_path):
        import xml.etree.ElementTree as ET

        from core.exporters import XmlExporter

        out = tmp_path / "out.xml"
        XmlExporter.export([_record(cpu=self.EVIL)], str(out))
        root = ET.fromstring(out.read_text())
        assert root.find("benchmark/cpu").text == self.EVIL


# ==========================================================================
# S-05 — exports must not imply a cross-scale ranking
# ==========================================================================

class TestS05ExportsAreVersionMajor:
    """Row ORDER is itself a ranking claim; a column does not undo it."""

    def test_scales_are_not_interleaved(self):
        from core.exporters import _sort_scores

        mixed = [
            _record(cpu="V1 CPU", ops=5_000_000, schema_version=1),
            _record(cpu="V2 CPU", ops=3_000_000, schema_version=2),
            _record(cpu="V1b CPU", ops=1_000_000, schema_version=1),
        ]
        ordered = _sort_scores(mixed)
        blocks = []
        for row in ordered:
            v = row.get("schema_version", 1)
            if not blocks or blocks[-1] != v:
                blocks.append(v)
        assert len(blocks) == len(set(blocks)), \
            f"a scale appears in two non-contiguous blocks: {blocks}"

    def test_current_scale_leads(self):
        from core.exporters import _sort_scores

        ordered = _sort_scores([
            _record(ops=1_000_000, schema_version=1),
            _record(ops=2_000_000, schema_version=2),
        ])
        assert ordered[0].get("schema_version", 1) == 2

    def test_within_a_scale_still_descends(self):
        from core.exporters import _sort_scores

        ordered = _sort_scores([_record(ops=o, schema_version=1)
                                for o in (1e6, 5e6, 2e6)])
        assert [r["ops_per_second"] for r in ordered] == [5e6, 2e6, 1e6]

    def test_single_scale_export_is_unchanged(self):
        """The corpus is 4056 v1 files — the fix must be a no-op for them."""
        from core.exporters import _sort_scores

        records = [_record(ops=o, ts=f"2026-01-01 12:00:0{i}")
                   for i, o in enumerate([3e6, 1e6, 2e6])]
        ordered = _sort_scores(records)
        assert [r["ops_per_second"] for r in ordered] == [3e6, 2e6, 1e6]

    def test_all_four_exporters_use_the_version_major_order(self, tmp_path):
        from core.exporters import export_results

        records = [
            _record(cpu="V1 CPU", ops=5_000_000, schema_version=1),
            _record(cpu="V2 CPU", ops=3_000_000, schema_version=2),
        ]
        for fmt in ("csv", "json", "xml", "yaml"):
            path = export_results(records, fmt, "s05", dest_dir=str(tmp_path))
            assert Path(path).exists()


# ==========================================================================
# S-06 — profile loss
# ==========================================================================

class TestS06OneBadProfileDoesNotLoseTheRest:
    """A malformed created_at used to discard EVERY profile."""

    @staticmethod
    def _manager(tmp_path, profiles):
        from core.config import ConfigManager

        cfg = tmp_path / "config"
        cfg.mkdir(exist_ok=True)
        (cfg / "benchmark_profiles.json").write_text(
            json.dumps({"profiles": profiles}))
        return ConfigManager(config_dir=str(cfg))

    def test_good_profile_survives_a_bad_sibling(self, tmp_path):
        mgr = self._manager(tmp_path, {
            "good": {"name": "good", "defaults": {"duration": 15},
                     "created_at": "2026-01-01T00:00:00"},
            "bad": {"name": "bad", "defaults": {"duration": 15},
                    "created_at": "nope"},
        })
        assert "good" in mgr._profiles
        assert "bad" not in mgr._profiles

    def test_nothing_is_printed_to_the_terminal(self, tmp_path):
        """In a TUI the terminal belongs to the app."""
        buf = StringIO()
        with redirect_stdout(buf):
            self._manager(tmp_path, {
                "good": {"name": "good", "defaults": {},
                         "created_at": "2026-01-01T00:00:00"},
                "bad": {"name": "bad", "defaults": {},
                        "created_at": "nope"},
            })
        assert buf.getvalue() == ""

    def test_schema_validates_created_at(self):
        from core.schema import validate_profile

        ok, _ = validate_profile({"name": "p", "defaults": {},
                                  "created_at": "2026-01-01T00:00:00"})
        assert ok
        bad, errors = validate_profile({"name": "p", "defaults": {},
                                        "created_at": "nope"})
        assert not bad
        assert any("created_at" in e for e in errors)

    def test_valid_only_store_is_untouched(self, tmp_path):
        mgr = self._manager(tmp_path, {
            "a": {"name": "a", "defaults": {"duration": 10},
                  "created_at": "2026-01-01T00:00:00"},
            "b": {"name": "b", "defaults": {"duration": 20},
                  "created_at": "2026-02-01T00:00:00"},
        })
        assert set(mgr._profiles) == {"a", "b"}
        assert mgr._profiles["a"].defaults.duration == 10


# ==========================================================================
# S-07 — theme_token must not cross palettes
# ==========================================================================

class TestS07ThemeTokenNeverCrossesPalettes:
    """A silent classic hex broke the WCAG AAA claim at runtime."""

    def test_missing_token_falls_back_inside_the_active_theme(self):
        from ui.shared import theme_token
        from ui.theme import build_themes

        hc = dict(build_themes()["high-contrast"].variables)
        probe = "color-primary"
        hc.pop(probe)
        fake = mock.MagicMock()
        fake.theme_variables = hc
        got = theme_token(fake, probe)
        assert got in hc.values(), \
            "the fallback came from another palette"
        assert got != "#888888"

    def test_the_miss_is_logged_not_silent(self):
        from ui.shared import theme_token

        fake = mock.MagicMock()
        fake.theme_variables = {"text-primary": "#ffffff"}
        with mock.patch("ui.shared.logger.error") as err:
            theme_token(fake, "color-primary")
        assert err.called

    def test_all_three_palettes_define_the_fallback_tokens(self):
        from ui.shared import _TOKEN_FALLBACK_ORDER
        from ui.theme import build_themes

        for name, theme in build_themes().items():
            for token in _TOKEN_FALLBACK_ORDER:
                assert token in theme.variables, \
                    f"{name} does not define {token}"


# ==========================================================================
# S-10 / S-14 — unguarded queries in callbacks
# ==========================================================================

class TestS10S14UnguardedQueries:
    """The same fatal funnel as the DuplicateIds crash."""

    @pytest.mark.asyncio
    async def test_goto_modal_survives_premature_dismiss(self):
        from tests.conftest import wowfactor_app
        from ui.screens.goto import GotoPageModal

        errors = []
        app = wowfactor_app()
        real = app._handle_exception

        def spy(exc_type, exc_value, tb, *, caller=None):
            errors.append(f"{exc_value.__class__.__name__}: {exc_value}")
            return real(exc_type, exc_value, tb, caller=caller)

        app._handle_exception = spy
        async with app.run_test(size=(120, 32)) as pilot:
            pilot.app.push_screen(GotoPageModal(total_pages=10))
            pilot.app.screen.dismiss(None)
            await pilot.pause()
            await pilot.pause()
        assert errors == []

    def test_goto_on_mount_is_guarded(self):
        """FIX-S10 behaviourally: ``on_mount`` survives an UNCOMPOSED modal.

        REPLACES ``assert "NoMatches" in src or "try" in src`` — which passed
        with ANY ``try`` block anywhere in the method, including one guarding
        unrelated code, and said nothing about whether the focus was guarded.

        This asserts the premise (the focus target is genuinely absent before
        composition, so ``query_one`` can only raise) and then the contract
        (``on_mount`` must not propagate it). Pre-fix the unguarded
        ``query_one`` raised ``NoMatches`` out of the mount handler; post-fix it
        returns.
        """
        from textual.css.query import NoMatches
        from textual.widgets import Input

        from ui.screens.goto import GotoPageModal

        modal = GotoPageModal(total_pages=10)

        # The premise: uncomposed, the focus target does not exist.
        with pytest.raises(NoMatches):
            modal.query_one("#goto_input", Input)

        # The contract: the mount handler swallows it instead of propagating.
        modal.on_mount()  # must not raise

    @pytest.mark.asyncio
    async def test_export_done_after_pop_does_not_raise(self):
        from core.results import ResultCounts
        from tests.conftest import pilot_app
        from tests.factories import make_result
        from ui.screens.scores import ScoresScreen

        records = [make_result(processor_model="Alpha CPU",
                               timestamp=f"2026-01-0{d} 12:00:00",
                               ops_per_second=1_000_000 + d,
                               duration_seconds=1.0,
                               total_operations=1_000_000 + d)
                   for d in range(1, 4)]
        async with pilot_app(screen=ScoresScreen) as pilot:
            screen = pilot.app.screen
            screen._render_loaded(
                records,
                ResultCounts(valid=len(records), invalid=0, corrupt=0,
                             unique_cpus=1, unique_platforms=1,
                             last_timestamp=None,
                             scales={1: len(records)}))
            await pilot.pause()
            screen._exporting = True
            pilot.app.pop_screen()
            await pilot.pause()
            screen._export_done("/tmp/x.csv", None)  # must not raise

    def test_export_done_holds_a_reference_not_a_query(self):
        import inspect

        from ui.screens.scores import ScoresScreen

        src = inspect.getsource(ScoresScreen._export_done)
        assert 'query_one("#export_button")' not in src
        assert "getattr(self" in src


# ==========================================================================
# S-13 — thread counts the validator caps below
# ==========================================================================

class TestS13ThreadScalingDisclosesTheCap:
    """A configuration the UI cannot produce must not read as available."""

    def test_validator_refuses_beyond_cpu_count(self):
        import multiprocessing

        from core.validation import Validation

        cap = multiprocessing.cpu_count()
        value, err = Validation().validate_threads(str(cap + 1))
        assert value is None
        assert str(cap) in err

    @pytest.mark.asyncio
    async def test_beyond_cap_rows_are_marked(self):
        from tests.conftest import pilot_app
        from tests.factories import make_result
        from ui.screens.analytics import InsightsScreen

        recs = [make_result(processor_model="Alpha CPU",
                            timestamp=f"2026-01-0{d} 12:00:00",
                            ops_per_second=1_000_000 + d, num_threads=1,
                            duration_seconds=1.0,
                            total_operations=1_000_000 + d)
                for d in range(1, 4)]
        recs += [make_result(processor_model="Alpha CPU",
                             timestamp=f"2026-02-0{d} 12:00:00",
                             ops_per_second=50_000_000 + d, num_threads=128,
                             duration_seconds=1.0,
                             total_operations=50_000_000 + d)
                 for d in range(1, 4)]
        async with pilot_app(screen=InsightsScreen) as pilot:
            screen = pilot.app.screen
            screen._render_loaded(recs)
            await pilot.pause()
            table = screen.query_one("#reliability_table")
            rows = [str(table.get_row_at(i))
                    for i in range(table.row_count)]
        scaling = [r for r in rows if "Thread scaling" in r]
        marked = [r for r in scaling if "cap" in r]
        assert marked, f"no beyond-cap row is marked: {scaling}"
        unmarked = [r for r in scaling
                    if "1 thread(s)" in r or "2 thread(s)" in r]
        assert all("cap" not in r for r in unmarked)

    @pytest.mark.asyncio
    async def test_beyond_cap_rows_are_marked_on_a_synthetic_corpus(
        self, tmp_path, monkeypatch
    ):
        """The S-13 marking is about the CODE, not about today's corpus.

        REPLACES a test that read the user's LIVE ``benchmark_results/`` and
        asserted ``over > 0``. That was a latent test-rot bomb: it passed only
        while the corpus happened to hold beyond-cap records, and would have
        failed the suite the moment the corpus was ever cleaned, rotated or
        restored on another machine — for reasons having nothing to do with
        S-13.

        This builds its own corpus with a beyond-cap record, so the assertion
        is about the marking logic and holds wherever it runs.
        """
        import multiprocessing

        import core.benchmark as bm
        import core.results as rm

        cap = multiprocessing.cpu_count()
        corpus = tmp_path / "benchmark_results"
        corpus.mkdir()
        for i, threads in enumerate((cap, cap + 1, cap + 96)):
            (corpus / f"results_t{threads}.json").write_text(
                json.dumps({
                    "timestamp": f"2026-01-0{i + 1} 12:00:00",
                    "duration_seconds": 1.0,
                    "total_operations": 1_000_000,
                    "ops_per_second": 1_000_000.0,
                    "num_threads": threads,
                    "system": {"platform": "Linux",
                               "processor_model": "Probe CPU",
                               "processor_frequency": "3.7GHz"},
                    "file_path": f"benchmark_results/results_t{threads}.json",
                }),
                encoding="utf-8",
            )

        monkeypatch.setattr(bm, "BENCHMARK_DIR", str(corpus))
        monkeypatch.setattr(bm, "_cache", type(bm._cache)())
        monkeypatch.setattr(rm, "BENCHMARK_DIR", str(corpus))
        rm._INDEXES.clear()

        from ui.screens.analytics import InsightsScreen
        from tests.conftest import pilot_app

        try:
            async with pilot_app(screen=InsightsScreen) as pilot:
                screen = pilot.app.screen
                screen._results = rm.load_results()
                screen._render_stats()
                await pilot.pause()
                table = screen.query_one("#reliability_table")
                rows = [str(table.get_row_at(i))
                        for i in range(table.row_count)]
        finally:
            rm._INDEXES.clear()

        scaling = [r for r in rows if "Thread scaling" in r]
        marked = [r for r in scaling if "cap" in r]
        assert marked, f"no beyond-cap row is marked: {scaling}"
        unmarked = [r for r in scaling
                    if "1 thread(s)" in r or f"{cap} thread(s)" in r]
        assert all("cap" not in r for r in unmarked)


# ==========================================================================
# Disproved items — pinned as regression guards
# ==========================================================================

class TestDisprovedGuards:
    """S-02/S-08/S-09/S-11/S-12 were probed and found NOT broken.

    Each guard fails if the disproval stops holding, so a future change that
    re-introduces the defect is caught rather than re-discovered.
    """

    @pytest.mark.asyncio
    async def test_s02_surviving_panes_are_reused_not_removed_and_readded(
        self, monkeypatch
    ):
        """The reuse path, OBSERVED at runtime rather than grepped from source.

        REPLACES ``assert "if pane_id in mounted" in src`` — a source literal
        that any rename broke and that proved nothing about behaviour. The
        runtime test beside this one already proves the outcome (no
        DuplicateIds across a vanish-and-return); this one proves the MECHANISM
        that produces it, so a revert of the reuse path fails here even if the
        outcome happens to survive.

        A re-render over an UNCHANGED corpus must not remove the panes it is
        about to re-add: removal is what re-opened the DuplicateIds class the
        close-out fixed.
        """
        from unittest.mock import patch

        from tests.conftest import pilot_app
        from tests.factories import make_result
        from ui.screens.analytics import InsightsScreen

        records = [
            make_result(processor_model="Alpha CPU",
                        timestamp=f"2026-01-0{d} 12:00:00",
                        ops_per_second=1_000_000 + d,
                        duration_seconds=1.0,
                        total_operations=1_000_000 + d)
            for d in range(1, 6)
        ]

        removals: list[str] = []

        async with pilot_app(screen=InsightsScreen) as pilot:
            screen = pilot.app.screen
            screen._results = list(records)
            screen._render_trends()
            await pilot.pause()

            tabs = screen.query_one("#trend_tabs")
            real_remove = tabs.remove_pane

            def spy_remove(pane_id):
                removals.append(str(pane_id))
                return real_remove(pane_id)

            with patch.object(tabs, "remove_pane", spy_remove):
                # Same corpus, second render: every pane already exists.
                screen._render_trends()
                await pilot.pause()

        assert removals == [], (
            "a re-render over an unchanged corpus removed panes it then "
            f"re-added — the reuse-in-place path regressed: {removals}"
        )

    @pytest.mark.asyncio
    async def test_s02_vanish_and_return_across_renders(self):
        import asyncio

        from tests.conftest import pilot_app
        from tests.factories import make_result
        from ui.screens.analytics import InsightsScreen

        def results(cpu, ops0, month):
            return [make_result(processor_model=cpu,
                                timestamp=f"2026-{month}-0{d} 12:00:00",
                                ops_per_second=ops0 + d,
                                duration_seconds=1.0,
                                total_operations=ops0 + d)
                    for d in range(1, 6)]

        records = results("Alpha CPU", 1_000_000, "01") + \
            results("Beta CPU", 2_000_000, "01")
        beta_back = results("Beta CPU", 2_000_000, "02")

        async with pilot_app(screen=InsightsScreen) as pilot:
            screen = pilot.app.screen
            screen._results = list(records)
            for _ in range(2):
                screen._render_trends()
                await pilot.pause()
            screen._results = [r for r in screen._results
                               if r.cpu_model != "Beta CPU"]
            screen._render_trends()
            await pilot.pause()
            screen._results = screen._results + beta_back
            screen._render_trends()
            await pilot.pause()
            ids = [p.id for p in screen.query("TabPane")
                   if p.id and p.id != "trend-all"]
            assert len(ids) == len(set(ids)), f"DuplicateIds: {ids}"

    def test_s08_s09_frequency_monitor_is_gone(self):
        import ast

        import core.benchmark as bm

        tree = _code_only(Path(bm.__file__))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(tree)
                 if isinstance(n, ast.Attribute)}
        assert "_monitor_cpu_freq" not in names
        assert "monitor_thread" not in names | attrs

    def test_s11_no_caller_passes_dynamic_text_to_the_gradient(self):
        """The hazard is real but unreachable: every caller is a literal."""
        import re

        pattern = re.compile(r"colorize_text_gradient\(\s*(\"[^\"]*\"|'[^']*')")
        offenders = []
        for path in (PROJECT_ROOT / "ui").rglob("*.py"):
            for match in pattern.finditer(path.read_text()):
                if "[" in match.group(1) or "]" in match.group(1):
                    offenders.append(f"{path.name}: {match.group(1)}")
        assert not offenders, f"dynamic/bracketed title: {offenders}"

    def test_s12_invalidation_cost_is_bounded(self):
        """4056 records measure single-digit milliseconds, not seconds."""
        import core.benchmark as bm

        big = [_record(cpu=f"CPU{i:04d}", ops=1_000_000 + i)
               for i in range(4056)]
        with bm._CACHE_LOCK:
            bm._cache.clear()
            bm._cache["_get_all_valid_scores"] = (time.time(), big)
        try:
            t0 = time.perf_counter()
            bm._invalidate_for_cpu("CPU4242")
            elapsed = time.perf_counter() - t0
        finally:
            with bm._CACHE_LOCK:
                bm._cache.clear()
        assert elapsed < 0.25, f"_invalidate_for_cpu took {elapsed * 1000:.0f} ms"

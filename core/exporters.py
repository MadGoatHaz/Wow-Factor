# core/exporters.py
# Export formatters for benchmark data in various formats.

import csv
import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from typing import List, Dict, Any, Tuple

from core import paths
from core.atomic_write import atomic_open
from core.results import schema_version_of

logger = logging.getLogger(__name__)

#: R-07 (plan §6.2): exports ALWAYS go here — never the CWD. Created on demand.
#: FIX-D01 (DATA-INTEGRITY): anchored to the PACKAGE ROOT, not ``os.getcwd()`` —
#: an export launched from a foreign directory used to scatter artefacts across
#: the filesystem and leave the user hunting for them. Still a plain module
#: attribute so tests can repoint ``EXPORT_DIR`` (read at CALL time).
EXPORT_DIR = paths.export_dir()

#: R-07: the four formats the old docstrings promised but the UI never exposed.
EXPORT_FORMATS: Tuple[str, ...] = ("csv", "json", "xml", "yaml")


# ===========================================================================
# ONE EXPORT NAME PER EXPORT (FIX-R3-02)
# ===========================================================================
#
# ``export_results`` built ``<prefix>_<YYYYmmdd_HHMMSS>.<ext>`` — SECOND
# resolution and nothing else. Two exports of the same prefix inside one second
# produced the SAME path, and the second ``os.replace`` silently REPLACED the
# first: the user clicked Export twice, got one file, and the first payload was
# gone with no trace.
#
# ``dfad0bc``/``2eb6189`` closed this for the CORPUS (``core.benchmark
# ._next_result_filename`` adds ``_<pid>_<seq>``), but the export path was left
# behind — the same defect class, fixed in one writer and not its sibling. The
# Insights report builder (``ui/screens/analytics.py``) hand-rolled the same
# second-resolution name and had the same hole.
#
# The shape deliberately mirrors the corpus fix:
#
#     <prefix>_<YYYYmmdd_HHMMSS>_<pid>_<seq>.<ext>
#
# * the timestamp prefix is unchanged and FIXED-WIDTH, so ``sorted()`` over the
#   export directory is still chronological and old suffix-free exports
#   interleave correctly with new ones;
# * ``pid`` separates concurrent processes, ``seq`` separates exports inside one
#   process, so two exports in the same second can no longer collide;
# * a defensive existence check adds a uuid tail rather than ever overwriting a
#   file that is already there, whatever the cause.
_export_path_lock = threading.Lock()
_export_path_seq = 0


def unique_export_path(
    dest_dir: str,
    prefix: str,
    ext: str,
    moment: datetime | None = None,
) -> str:
    """A unique, chronologically sortable path for ONE export (FIX-R3-02).

    Args:
        dest_dir: directory the export will be written to (created on demand).
        prefix: the caller's name prefix, e.g. ``"best_scores"``.
        ext: file extension WITHOUT the leading dot.
        moment: the instant to stamp. Defaults to now (local time, matching the
            historical ``export_results`` behaviour).

    Returns:
        The full path. It is never a path an earlier export already occupies.
    """
    global _export_path_seq
    with _export_path_lock:
        _export_path_seq += 1
        seq = _export_path_seq
    if moment is None:
        moment = datetime.now()
    stamp = moment.strftime("%Y%m%d_%H%M%S")
    base = f"{prefix}_{stamp}_{os.getpid()}_{seq:06d}"
    os.makedirs(dest_dir, exist_ok=True)
    candidate = os.path.join(dest_dir, f"{base}.{ext}")
    if os.path.exists(candidate):
        candidate = os.path.join(
            dest_dir, f"{base}_{uuid.uuid4().hex}.{ext}")
    return candidate


def _exporters() -> Dict[str, Any]:
    """Format -> exporter class. Resolved lazily: the exporter classes are
    defined below this helper in the module."""
    return {"csv": CsvExporter, "json": JsonExporter, "xml": XmlExporter, "yaml": YamlExporter}


def export_results(
    results: List[Dict[str, Any]],
    fmt: str,
    prefix: str,
    dest_dir: str | None = None,
    timestamp: str | None = None,
) -> str:
    """R-07: the ONE export path every screen calls (replaces DataExportMixin).

    Writes ``<prefix>_<YYYYmmdd_HHMMSS>_<pid>_<seq>.<ext>`` into ``dest_dir``
    (default ``data/exports/`` — never the CWD) and returns the written path.
    Raises on failure: callers surface the real exception, never
    ``except Exception: pass`` (audit D23).

    FIX-R3-02: the name used to be ``<prefix>_<YYYYmmdd_HHMMSS>.<ext>`` with NO
    process or sequence component, so two exports of the same prefix inside one
    second resolved to the SAME path and the second ``os.replace`` silently
    destroyed the first. The path now comes from :func:`unique_export_path`,
    which mirrors the corpus writer's FIX-D20 rule — one export, one file.

    ``dest_dir`` resolves at CALL time (not def time) so tests can repoint
    :data:`EXPORT_DIR`.
    """
    fmt = fmt.lower()
    if fmt not in EXPORT_FORMATS:
        raise ValueError(
            f"Unknown export format {fmt!r}; expected one of {list(EXPORT_FORMATS)}"
        )
    if dest_dir is None:
        dest_dir = EXPORT_DIR
    if timestamp is None:
        moment: datetime | None = None
    else:
        # An explicitly supplied stamp is honoured for the prefix, so a caller
        # that pins time still gets a readable name — uniqueness is NOT
        # delegated to the caller, which is what caused the collision.
        moment = _parse_export_stamp(timestamp)
    filename = unique_export_path(dest_dir, prefix, fmt, moment)
    _exporters()[fmt].export(results, filename)
    logger.info("export_results wrote %d record(s) to %s", len(results), filename)
    return filename


def _parse_export_stamp(timestamp: str) -> datetime | None:
    """Best-effort parse of a caller-supplied stamp; ``None`` on failure.

    The historical ``timestamp`` argument was a ``%Y%m%d_%H%M%S`` string. It is
    accepted so existing callers keep their readable prefix, but an unparseable
    value degrades to "now" rather than raising — a bad stamp must not lose the
    export, and it must not reintroduce the collision this function exists to
    prevent (an unparseable stamp would otherwise collapse every call onto one
    name).
    """
    for fmt in ("%Y%m%d_%H%M%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(timestamp, fmt)
        except (TypeError, ValueError):
            continue
    logger.warning(
        "export stamp %r is not a recognised timestamp; using now()", timestamp)
    return None


def _yaml_scalar(value: Any) -> str:
    """Render ``value`` as a YAML double-quoted scalar (FIX-S04).

    ``YamlExporter`` used to emit ``cpu: "{cpu}"`` by interpolation, so a name
    containing a double quote, a backslash, or a newline produced a document
    that no YAML parser could read. Probed at runtime
    (work/scratch/launcher_deps/probe_suspects_before.log, S-04): a CPU named
    ``Bad"CPU\\with<newline>`` made ``yaml.safe_load`` raise ``ParserError`` —
    the export was not merely ugly, it was unusable, while ``XmlExporter``
    escaped the SAME value correctly.

    ``json.dumps`` on a string produces exactly a YAML double-quoted scalar:
    YAML 1.2 double-quoted style is a superset of JSON's string escapes, so
    ``"``, ``\\\\``, and control characters come out as ``\\"``, ``\\\\``,
    ``\\n``. For an ordinary name the output is BYTE-IDENTICAL to the old
    interpolation (``json.dumps("AMD Ryzen 9 5950X")`` == ``'"AMD Ryzen 9 5950X"'``),
    so every existing export is unchanged.

    Non-string values are stringified first, preserving the old quoting of
    ``frequency`` (which may arrive as a float).
    """
    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def _sort_scores(scores: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Order export rows: VERSION-MAJOR, then ops_per_second descending.

    FIX-S05 (trust). The old sort was a single ``sorted(...)`` over raw
    ``ops_per_second`` across v1 AND v2. R-18 forbids that: a v2 score is
    ``(warmup + measured) / measured`` times a v1 score of the same run
    (MATH-01), so the two scales are not comparable — and adding a
    ``schema_version`` COLUMN does not undo the ranking, because ROW ORDER is
    itself a claim. Probed pre-fix (S-05): a v1 5,000,000 / v2 3,000,000 /
    v1 1,000,000 corpus exported as ``v1, v2, v1`` — two adjacent cross-scale
    pairs, i.e. a reader scrolling the file sees the scales interleaved and
    reasonably concludes the v2 run sits between two v1 runs on one leaderboard.

    Now the rows are partitioned by score scale FIRST (keys descending, the
    same version-major convention ``core.results.group_by_version`` uses, so
    the current scale leads), and ops_per_second is only ever compared WITHIN
    one scale. A single-scale export — every record today, the corpus is 4056
    v1 files — is therefore in exactly the order it was before.
    """
    groups: Dict[int, List[Dict[str, Any]]] = {}
    for score in scores:
        groups.setdefault(schema_version_of(score), []).append(score)
    ordered: List[Dict[str, Any]] = []
    for version in sorted(groups, reverse=True):
        ordered.extend(sorted(
            groups[version],
            key=lambda s: s.get('ops_per_second', 0),
            reverse=True,
        ))
    return ordered


def _build_metadata(source: str, record_count: int) -> Dict[str, Any]:
    """Build standard metadata for export."""
    return {
        'export_timestamp': datetime.now(timezone.utc).isoformat(),
        'source': source,
        'record_count': record_count
    }


def _csv_optional(value: Any) -> Any:
    """A CSV cell for an OPTIONAL engine statistic (FIX-R3-01).

    ``None`` means NOT COMPUTABLE — the engine returns it for a standard
    deviation derived from fewer than two samples (see
    :func:`core.analytics_engine.sample_std_dev`). Writing ``0`` there
    fabricated a "perfectly reproducible" claim out of a single measurement,
    which is the defect class ``dfad0bc`` closed for the engine and this closes
    for the export path.

    An EMPTY field is used rather than a text marker so the column keeps its
    numeric type for spreadsheet consumers; the row's own ``Sample Count``
    column states why there is nothing to measure.
    """
    return "" if value is None else value


class XmlExporter:
    """Exports benchmark scores as XML format."""

    @staticmethod
    def export(scores: List[Dict[str, Any]], filepath: str) -> None:
        """Export scores as XML to the specified file path."""
        sorted_scores = _sort_scores(scores)
        metadata = _build_metadata('WowFactor Benchmark', len(sorted_scores))
        logger.info("Exporting %d scores to XML: %s", len(sorted_scores), filepath)
        try:
            # FIX-D19: atomic replace — a crash mid-write can no longer leave a
            # half-written XML document at the destination.
            with atomic_open(filepath, 'w', encoding='utf-8') as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                ts = XmlExporter._escape_xml(metadata['export_timestamp'])
                src = XmlExporter._escape_xml(metadata['source'])
                cnt = metadata['record_count']
                f.write(
                    f'<benchmarks '
                    f'export_timestamp="{ts}" '
                    f'source="{src}" '
                    f'record_count="{cnt}">\n'
                )
                for idx, score in enumerate(sorted_scores, start=1):
                    system = score.get('system', {})
                    cpu = score.get(
                        'processor_model',
                        system.get('processor_model', 'Unknown'))
                    score_value = score.get('ops_per_second', 0)
                    timestamp = score.get('timestamp', '')
                    platform = score.get(
                        'platform',
                        system.get('platform', 'Unknown'))
                    frequency = score.get(
                        'processor_frequency',
                        system.get('processor_frequency', 'Unknown'))
                    threads = score.get('num_threads', 1)
                    f.write(f'  <benchmark id="{idx}">\n')
                    f.write(f'    <cpu>{XmlExporter._escape_xml(cpu)}</cpu>\n')
                    f.write(f'    <score>{score_value}</score>\n')
                    f.write(f'    <timestamp>{XmlExporter._escape_xml(timestamp)}</timestamp>\n')
                    f.write(f'    <platform>{XmlExporter._escape_xml(platform)}</platform>\n')
                    f.write(f'    <frequency>{XmlExporter._escape_xml(str(frequency))}</frequency>\n')
                    f.write(f'    <threads>{threads}</threads>\n')
                    # R-18: explicit score scale (v1 legacy / v2 current).
                    f.write(f'    <schema_version>{schema_version_of(score)}</schema_version>\n')
                    f.write('  </benchmark>\n')
                f.write('</benchmarks>\n')
        except IOError as e:
            logger.error("XML export failed for %s: %s", filepath, e)
            raise
        logger.info("XML export complete: %s", filepath)

    @staticmethod
    def _escape_xml(text: str) -> str:
        """Escape special XML characters."""
        return (text
                .replace('&', '&amp;')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('"', '&quot;')
                .replace("'", '&#39;'))


class YamlExporter:
    """Exports benchmark scores as YAML format."""

    @staticmethod
    def export(scores: List[Dict[str, Any]], filepath: str) -> None:
        """Export scores as YAML to the specified file path."""
        sorted_scores = _sort_scores(scores)
        metadata = _build_metadata('WowFactor Benchmark', len(sorted_scores))
        logger.info("Exporting %d scores to YAML: %s", len(sorted_scores), filepath)
        try:
            # FIX-D19: atomic replace (see XmlExporter.export).
            with atomic_open(filepath, 'w', encoding='utf-8') as f:
                # Metadata document
                f.write('# Benchmark Export Metadata\n')
                f.write(f'# export_timestamp: {metadata["export_timestamp"]}\n')
                f.write(f'# source: {metadata["source"]}\n')
                f.write(f'# record_count: {metadata["record_count"]}\n')
                f.write('---\n')
                f.write('benchmarks:\n')
                for score in sorted_scores:
                    system = score.get('system', {})
                    cpu = score.get(
                        'processor_model',
                        system.get('processor_model', 'Unknown'))
                    score_value = score.get('ops_per_second', 0)
                    timestamp = score.get('timestamp', '')
                    platform = score.get(
                        'platform',
                        system.get('platform', 'Unknown'))
                    frequency = score.get(
                        'processor_frequency',
                        system.get('processor_frequency', 'Unknown'))
                    threads = score.get('num_threads', 1)
                    # FIX-S04: every interpolated scalar goes through
                    # _yaml_scalar, so a quote/backslash/newline in a CPU,
                    # platform, timestamp or frequency can no longer emit a
                    # document that fails to parse.
                    f.write(f'  - cpu: {_yaml_scalar(cpu)}\n')
                    f.write(f'    score: {score_value}\n')
                    f.write(f'    timestamp: {_yaml_scalar(timestamp)}\n')
                    f.write(f'    platform: {_yaml_scalar(platform)}\n')
                    f.write(f'    frequency: {_yaml_scalar(frequency)}\n')
                    f.write(f'    threads: {threads}\n')
                    # R-18: explicit score scale (v1 legacy / v2 current).
                    f.write(f'    schema_version: {schema_version_of(score)}\n')
        except IOError as e:
            logger.error("YAML export failed for %s: %s", filepath, e)
            raise
        logger.info("YAML export complete: %s", filepath)


class CsvExporter:
    """Exports benchmark scores as CSV format with comprehensive metadata."""

    @staticmethod
    def export(scores: List[Dict[str, Any]], filepath: str) -> None:
        """Export scores as CSV to the specified file path."""
        sorted_scores = _sort_scores(scores)
        metadata = _build_metadata('WowFactor Benchmark', len(sorted_scores))
        logger.info("Exporting %d scores to CSV: %s", len(sorted_scores), filepath)
        try:
            # FIX-D19: atomic replace (see XmlExporter.export).
            with atomic_open(filepath, 'w', encoding='utf-8', newline='') as f:
                # Metadata comment row at top
                f.write(
                    f'# export_timestamp={metadata["export_timestamp"]}, '
                    f'source={metadata["source"]}, '
                    f'record_count={metadata["record_count"]}\n'
                )
                writer = csv.writer(f, quoting=csv.QUOTE_ALL)
                writer.writerow([
                    'id', 'cpu', 'score', 'timestamp',
                    'platform', 'frequency', 'threads',
                    'duration_seconds', 'total_operations', 'schema_version'
                ])
                for idx, score in enumerate(sorted_scores, start=1):
                    system = score.get('system', {})
                    cpu = score.get(
                        'processor_model',
                        system.get('processor_model', 'Unknown'))
                    score_value = score.get('ops_per_second', 0)
                    timestamp = score.get('timestamp', '')
                    platform = score.get(
                        'platform',
                        system.get('platform', 'Unknown'))
                    frequency = score.get(
                        'processor_frequency',
                        system.get('processor_frequency', 'Unknown'))
                    threads = score.get('num_threads', 1)
                    duration = score.get('duration_seconds', 0)
                    total_ops = score.get('total_operations', 0)
                    # R-18: the score scale is exported EXPLICITLY. A CSV row
                    # with no version column lets a v1 (warmup-diluted) and a
                    # v2 (corrected) score be compared as if equivalent later.
                    writer.writerow([
                        idx, cpu, score_value, timestamp,
                        platform, frequency, threads,
                        duration, total_ops, schema_version_of(score)
                    ])
        except IOError as e:
            logger.error("CSV export failed for %s: %s", filepath, e)
            raise
        logger.info("CSV export complete: %s", filepath)


class JsonExporter:
    """Exports benchmark scores as JSON format with metadata."""

    @staticmethod
    def export(scores: List[Dict[str, Any]], filepath: str) -> None:
        """Export scores as JSON to the specified file path."""
        sorted_scores = _sort_scores(scores)
        metadata = _build_metadata('WowFactor Benchmark', len(sorted_scores))
        logger.info("Exporting %d scores to JSON: %s", len(sorted_scores), filepath)
        try:
            output = {
                'metadata': metadata,
                'benchmarks': sorted_scores
            }
            # FIX-D19: atomic replace (see XmlExporter.export).
            with atomic_open(filepath, 'w', encoding='utf-8') as f:
                json.dump(output, f, indent=2)
        except IOError as e:
            logger.error("JSON export failed for %s: %s", filepath, e)
            raise
        logger.info("JSON export complete: %s", filepath)


class AnalyticsExporter:
    """Exports analytics summary reports in JSON format.

    Every method below writes through :func:`core.atomic_write.atomic_open`
    (FIX-D19): a crash or full disk mid-write leaves the previous artefact
    intact instead of a truncated file at the destination.
    """

    @staticmethod
    def export_analytics_report(
        analytics_data: Dict[str, Any],
        filepath: str
    ) -> None:
        """Export analytics summary report to JSON file."""
        metadata = _build_metadata('WowFactor Analytics', 1)
        logger.info("Exporting analytics report to JSON: %s", filepath)
        try:
            output = {
                'metadata': metadata,
                **analytics_data
            }
            with atomic_open(filepath, 'w', encoding='utf-8') as f:
                json.dump(output, f, indent=2)
            logger.info("Analytics JSON export complete: %s", filepath)
        except IOError as e:
            logger.error("Analytics JSON export failed for %s: %s",
                         filepath, e)
            raise

    @staticmethod
    def export_stats_per_cpu(
        stats_per_model: Dict[str, Dict[str, float]],
        filepath: str
    ) -> None:
        """Export statistics per CPU model to CSV format.

        FIX-R3-01: the ``Ops/Sec Std Dev`` column used to read
        ``ops_stats.get('std_dev', 0)``, so a CPU measured only once was
        exported with a std dev of ``0`` — a numeric cell asserting perfect
        reproducibility from one sample. It now reads the engine's value
        through :func:`_csv_optional`, which writes an EMPTY field for
        ``None`` (NOT COMPUTABLE) rather than a fabricated zero. The column
        stays numeric-typed for spreadsheet consumers; the adjacent
        ``Sample Count`` column says why there is nothing to measure.
        """
        # Sort by mean ops_per_second descending
        sorted_models = sorted(
            stats_per_model.items(),
            key=lambda item: item[1].get('ops_per_second', {}).get('mean', 0),
            reverse=True
        )
        metadata = _build_metadata('WowFactor Stats', len(sorted_models))
        logger.info("Exporting stats for %d CPUs to CSV: %s",
                    len(sorted_models), filepath)
        try:
            with atomic_open(filepath, 'w', encoding='utf-8', newline='') as f:
                f.write(
                    f'# export_timestamp={metadata["export_timestamp"]}, '
                    f'source={metadata["source"]}, '
                    f'record_count={metadata["record_count"]}\n'
                )
                writer = csv.writer(f)
                writer.writerow([
                    'CPU Model', 'Sample Count',
                    'Ops/Sec Mean', 'Ops/Sec Median',
                    'Ops/Sec Std Dev', 'Ops/Sec Min',
                    'Ops/Sec Max', 'Duration Mean (s)', 'Total Ops Mean'
                ])
                for cpu_model, stats in sorted_models:
                    ops_stats = stats.get('ops_per_second', {})
                    duration_stats = stats.get('duration_seconds', {})
                    total_ops_stats = stats.get('total_operations', {})
                    writer.writerow([
                        cpu_model,
                        stats.get('sample_count', 0),
                        ops_stats.get('mean', 0),
                        ops_stats.get('median', 0),
                        _csv_optional(ops_stats.get('std_dev')),
                        ops_stats.get('min', 0),
                        ops_stats.get('max', 0),
                        duration_stats.get('mean', 0),
                        total_ops_stats.get('mean', 0)
                    ])
        except IOError as e:
            logger.error("Stats CSV export failed for %s: %s",
                         filepath, e)
            raise
        logger.info("Stats CSV export complete: %s", filepath)

    @staticmethod
    def export_trend_data(
        trends: Dict[str, Dict[str, Any]],
        filepath: str
    ) -> None:
        """Export trend analysis data to CSV format."""
        metadata = _build_metadata('WowFactor Trends', len(trends))
        logger.info("Exporting trend data for %d entities to CSV: %s",
                    len(trends), filepath)
        try:
            with atomic_open(filepath, 'w', encoding='utf-8', newline='') as f:
                f.write(
                    f'# export_timestamp={metadata["export_timestamp"]}, '
                    f'source={metadata["source"]}, '
                    f'record_count={metadata["record_count"]}\n'
                )
                writer = csv.writer(f)
                writer.writerow([
                    'Entity', 'Trend Direction', 'Change Rate (%)',
                    'Volatility (CV)', 'R-Squared',
                    'First Value', 'Last Value'
                ])
                for entity, trend_data in trends.items():
                    writer.writerow([
                        entity,
                        trend_data.get('trend', ''),
                        trend_data.get('change_rate', 0),
                        trend_data.get('volatility', 0),
                        trend_data.get('r_squared', 0),
                        trend_data.get('first_value', 0),
                        trend_data.get('last_value', 0)
                    ])
        except IOError as e:
            logger.error("Trend CSV export failed for %s: %s",
                         filepath, e)
            raise
        logger.info("Trend CSV export complete: %s", filepath)

    @staticmethod
    def export_comparison_report(
        comparison_data: Dict[str, Any],
        filepath: str
    ) -> None:
        """Export pairwise comparison report to JSON format."""
        metadata = _build_metadata('WowFactor Comparison', 1)
        logger.info("Exporting comparison report to JSON: %s", filepath)
        try:
            output = {
                'metadata': metadata,
                **comparison_data
            }
            with atomic_open(filepath, 'w', encoding='utf-8') as f:
                json.dump(output, f, indent=2)
            logger.info("Comparison JSON export complete: %s", filepath)
        except IOError as e:
            logger.error("Comparison JSON export failed for %s: %s",
                         filepath, e)
            raise

    @staticmethod
    def export_rankings(
        rankings: List[Tuple[str, Dict]],
        filepath: str
    ) -> None:
        """Export CPU model rankings to CSV format.

        FIX-R3-01: ``Std Dev`` read ``stats.get('std_dev', 0)``. The rows come
        from ``get_stats_for_cpu``, which has returned ``None`` for a
        one-sample CPU since ``dfad0bc`` — so the ``0`` default never fired
        TODAY, but it was one contract change away from fabricating a zero
        spread in an exported ranking. It now reads through
        :func:`_csv_optional`, which writes an empty field for NOT COMPUTABLE.
        """
        # Sort by mean descending (rankings should be ordered by performance)
        sorted_rankings = sorted(
            rankings,
            key=lambda item: item[1].get('mean', 0),
            reverse=True
        )
        metadata = _build_metadata('WowFactor Rankings', len(sorted_rankings))
        logger.info("Exporting %d rankings to CSV: %s",
                    len(sorted_rankings), filepath)
        try:
            with atomic_open(filepath, 'w', encoding='utf-8', newline='') as f:
                f.write(
                    f'# export_timestamp={metadata["export_timestamp"]}, '
                    f'source={metadata["source"]}, '
                    f'record_count={metadata["record_count"]}\n'
                )
                writer = csv.writer(f)
                writer.writerow([
                    'Rank', 'CPU Model', 'Mean Ops/Sec',
                    'Median Ops/Sec', 'Std Dev',
                    'Min Ops/Sec', 'Max Ops/Sec', 'Sample Count'
                ])
                for rank, (model_name, stats) in enumerate(sorted_rankings, start=1):
                    writer.writerow([
                        rank, model_name,
                        stats.get('mean', 0),
                        stats.get('median', 0),
                        _csv_optional(stats.get('std_dev')),
                        stats.get('min', 0),
                        stats.get('max', 0),
                        stats.get('count', 0)
                    ])
        except IOError as e:
            logger.error("Rankings CSV export failed for %s: %s",
                         filepath, e)
            raise
        logger.info("Rankings CSV export complete: %s", filepath)

    @staticmethod
    def export_outliers(
        outliers: List[Dict],
        filepath: str
    ) -> None:
        """Export detected outliers to CSV format."""
        # Sort by ops_per_second descending
        sorted_outliers = sorted(
            outliers,
            key=lambda o: o.get('score', {}).get('ops_per_second', 0),
            reverse=True
        )
        metadata = _build_metadata('WowFactor Outliers', len(sorted_outliers))
        logger.info("Exporting %d outliers to CSV: %s",
                    len(sorted_outliers), filepath)
        try:
            with atomic_open(filepath, 'w', encoding='utf-8', newline='') as f:
                f.write(
                    f'# export_timestamp={metadata["export_timestamp"]}, '
                    f'source={metadata["source"]}, '
                    f'record_count={metadata["record_count"]}\n'
                )
                writer = csv.writer(f)
                writer.writerow([
                    'Timestamp', 'CPU Model', 'Score (Ops/Sec)',
                    'Z-Score', 'Deviation (%)'
                ])
                for outlier in sorted_outliers:
                    score_data = outlier.get('score', {})
                    model = score_data.get('system', {}).get(
                        'processor_model', 'Unknown')
                    writer.writerow([
                        score_data.get('timestamp', ''),
                        model,
                        score_data.get('ops_per_second', 0),
                        outlier.get('z_score', 0),
                        outlier.get('deviation_percent', 0)
                    ])
        except IOError as e:
            logger.error("Outliers CSV export failed for %s: %s",
                         filepath, e)
            raise
        logger.info("Outliers CSV export complete: %s", filepath)

    @staticmethod
    def export_summary_text_report(
        analytics_data: Dict[str, Any],
        filepath: str
    ) -> None:
        """Export a human-readable text summary report.

        FIX-D31 — the key contract was fictional. This method read TEN keys
        that :meth:`AnalyticsEngine.generate_summary_report` never produces:

        ============================  ====================================
        exporter read                 report actually produces
        ============================  ====================================
        ``overall_statistics.count``  ``total_samples``
        ``...mean``                   ``overall_mean_ops``
        ``...median``                 ``overall_median_ops``
        ``...std_dev``                ``overall_std_dev``
        ``...min`` / ``...max``       ``overall_min_ops`` / ``..._max_ops``
        ``cpu_model_statistics``      ``cpu_model_stats``
        ``trend_analysis``            ``trends``
        ``...direction``              ``...trend_direction``
        ``performance_rankings``      (never exists)
        ``outliers_detected``         (never exists)
        ============================  ====================================

        Wired to the real report every ``.get(key, 0)`` fell through to its
        default, so the file rendered an ALL-ZEROS summary — the silent-zero
        class this project has already fixed twice (F-3, D-12). It was only
        ever reachable through fabricated fixtures, which is why no test caught
        it. Two sections the report DOES produce (``platform_summaries`` and
        ``score_scale``) were ignored entirely.

        Now every section reads the real keys, and a missing value renders
        ``not reported`` instead of a fabricated 0 — a report that cannot say
        a number must not print one.
        """
        export_timestamp = datetime.now(timezone.utc).isoformat()
        logger.info("Exporting summary text report: %s", filepath)

        def num(value: Any, spec: str = ",.1f") -> str:
            """Format a number, or say plainly that there is none.

            FIX-D31: ``None``/absent is NOT zero. Printing 0 for a value the
            report does not carry is the exact fabrication this method used to
            do across the board.
            """
            if value is None:
                return "not reported"
            if isinstance(value, bool):
                return "not reported"
            if isinstance(value, (int, float)):
                try:
                    return format(value, spec)
                except (TypeError, ValueError):
                    return "not reported"
            return "not reported"

        try:
            with atomic_open(filepath, 'w', encoding='utf-8') as f:
                f.write('=' * 60 + '\n')
                f.write('WOWFACTOR BENCHMARK ANALYTICS SUMMARY REPORT\n')
                f.write('=' * 60 + '\n\n')
                f.write(f'Generated: {export_timestamp}\n')
                f.write(f"Report generated at: "
                        f"{analytics_data.get('generated_at', 'not reported')}\n")
                f.write('Source: WowFactor Benchmark Suite\n')
                f.write('Format: Summary Text Report\n\n')

                # R-18: the score scale the report was scoped to. Without this
                # block a reader cannot tell whether the numbers below cover
                # one scale or two, and v1/v2 ops/sec are NOT comparable.
                score_scale = analytics_data.get('score_scale')
                if score_scale:
                    f.write('-' * 40 + '\n')
                    f.write('SCORE SCALE\n')
                    f.write('-' * 40 + '\n')
                    f.write(f"Scale: {score_scale.get('label', 'not reported')}\n")
                    f.write(f"Excluded results (other scale): "
                            f"{score_scale.get('excluded_results', 'not reported')}\n")
                    note = score_scale.get('note')
                    if note:
                        f.write(f"Note: {note}\n")
                    f.write('\n')

                overall_stats = analytics_data.get('overall_statistics', {})
                if overall_stats:
                    f.write('-' * 40 + '\n')
                    f.write('OVERALL STATISTICS\n')
                    f.write('-' * 40 + '\n')
                    f.write(f"Total Samples: "
                            f"{overall_stats.get('total_samples', 'not reported')}\n")
                    f.write(f"Mean Score: "
                            f"{num(overall_stats.get('overall_mean_ops'))} ops/sec\n")
                    f.write(f"Median Score: "
                            f"{num(overall_stats.get('overall_median_ops'))} ops/sec\n")
                    f.write(f"Standard Deviation: "
                            f"{num(overall_stats.get('overall_std_dev'), ',.2f')}\n")
                    f.write(f"Range: "
                            f"{num(overall_stats.get('overall_min_ops'), ',.0f')} - "
                            f"{num(overall_stats.get('overall_max_ops'), ',.0f')} "
                            "ops/sec\n")
                    f.write(f"CPU models: "
                            f"{overall_stats.get('cpu_model_count', 'not reported')}\n")
                    f.write(f"Platforms: "
                            f"{overall_stats.get('platform_count', 'not reported')}\n\n")

                # A section the report produces that the old exporter ignored.
                platforms = analytics_data.get('platform_summaries', {})
                if platforms:
                    f.write('-' * 40 + '\n')
                    f.write('PLATFORM SUMMARIES\n')
                    f.write('-' * 40 + '\n\n')
                    for platform, stats in platforms.items():
                        f.write(f'{platform}:\n')
                        f.write(f"  Samples: "
                                f"{stats.get('total_samples', 'not reported')}\n")
                        f.write(f"  CPU models: "
                                f"{stats.get('cpu_count', 'not reported')}\n")
                        f.write(f"  Mean: "
                                f"{num(stats.get('mean_ops'))} ops/sec\n")
                        f.write(f"  Median: "
                                f"{num(stats.get('median_ops'))} ops/sec\n")
                        f.write(f"  Min/Max: "
                                f"{num(stats.get('min_ops'), ',.0f')}/"
                                f"{num(stats.get('max_ops'), ',.0f')} ops/sec\n\n")

                cpu_stats = analytics_data.get('cpu_model_stats', {})
                if cpu_stats:
                    f.write('-' * 40 + '\n')
                    f.write('CPU MODEL STATISTICS\n')
                    f.write('-' * 40 + '\n\n')
                    for model, stats in cpu_stats.items():
                        f.write(f'{model}:\n')
                        f.write(f"  Samples: {stats.get('count', 'not reported')}\n")
                        f.write(f"  Mean: {num(stats.get('mean'))} ops/sec\n")
                        f.write(f"  Median: {num(stats.get('median'))} ops/sec\n")
                        f.write(f"  Std Dev: {num(stats.get('std_dev'), ',.2f')}\n")
                        f.write(f"  Min/Max: "
                                f"{num(stats.get('min'), ',.0f')}/"
                                f"{num(stats.get('max'), ',.0f')} ops/sec\n\n")

                trends = analytics_data.get('trends', {})
                if trends:
                    f.write('-' * 40 + '\n')
                    f.write('TREND ANALYSIS\n')
                    f.write('-' * 40 + '\n\n')
                    for model, trend_data in trends.items():
                        direction = trend_data.get('trend_direction')
                        if not direction:
                            continue
                        f.write(f"{model}: {str(direction).upper()}\n")
                        f.write(f"  Change: "
                                f"{num(trend_data.get('change_percent'), '+.2f')}%\n")
                        f.write(f"  Confidence: "
                                f"{trend_data.get('confidence', 'not reported')}\n")
                        skipped = trend_data.get('skipped_records')
                        if skipped:
                            # FIX-S01 provenance: say when points were dropped.
                            f.write(f"  Skipped records (unparseable "
                                    f"timestamp): {skipped}\n")

                comparisons = analytics_data.get('comparisons') or {}
                if comparisons:
                    f.write('\n' + '-' * 40 + '\n')
                    f.write('COMPARISONS\n')
                    f.write('-' * 40 + '\n\n')
                    for key, value in comparisons.items():
                        f.write(f'{key}: {value}\n')

                f.write('\n' + '=' * 60 + '\n')
                f.write('END OF REPORT\n')
                f.write('=' * 60 + '\n')
        except IOError as e:
            logger.error("Summary text export failed for %s: %s",
                         filepath, e)
            raise
        logger.info("Summary text report export complete: %s", filepath)

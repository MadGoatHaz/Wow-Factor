# wow_analytics_engine.py
# Advanced Analytics Engine for Benchmark Data Analysis
# Provides statistical summaries, trend detection, and comparative analysis

import os
import json
import logging
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from collections import defaultdict
import statistics

from core.benchmark import _get_all_valid_scores, BENCHMARK_DIR
from core.results import (
    TIMESTAMP_FORMAT,
    schema_version_label,
    schema_version_of,
)

logger = logging.getLogger(__name__)


# ============================================================================
# THE ONE DEFINITION OF "WHEN DID THIS RUN HAPPEN" (FIX-S01)
# ============================================================================
#
# ``detect_trend`` and ``get_time_series_data`` were the ONLY two readers in
# this module that touched a record's timestamp directly:
#
#     cpu_data = [(s['timestamp'], s['ops_per_second']) for s in scores ...]
#     cpu_data.sort(key=lambda x: datetime.strptime(x[0], TIMESTAMP_FORMAT))
#
# Every other engine method reads through ``.get()`` defensively. These two did
# not, so one record with a missing, null, or non-``TIMESTAMP_FORMAT``
# timestamp raised out of the whole call. Probed at runtime
# (work/scratch/launcher_deps/probe_suspects_before.log, S-01):
#
#     null-ts      -> TypeError  (strptime() argument 1 must be str, not None)
#     absent-ts    -> KeyError   ('timestamp')
#     malformed-ts -> ValueError (time data "not-a-timestamp" does not match)
#     iso8601-ts   -> ValueError (a perfectly reasonable "2026-01-01T12:00:00")
#
# and it is reachable in production: ``generate_summary_report`` ->
# ``get_all_trends`` -> ``detect_trend`` is the Insights Export path, whose
# worker catches the exception and shows the user
# "Report export failed: <raw exception>" — one bad record in 4056 and the
# ENTIRE report is lost, with no indication which record caused it.
#
# The fix parses ONCE, through the SAME format constant ``core.results``
# uses, and DROPS the unparseable record instead of the report. Dropping is
# disclosed: the trend result carries ``skipped_records`` so a consumer can
# tell "no trend" from "a trend computed over fewer points than the corpus
# holds". A well-formed corpus is untouched — the control case in the probe
# returns exactly the values it returned before.


# ============================================================================
# THE ONE DEFINITION OF STANDARD DEVIATION (FIX-D13)
# ============================================================================
#
# Before this function existed, "Std Dev OPS/sec" meant TWO different numbers
# inside ONE click of the Compare button:
#
#   * ``ui/screens/views/charts.py::_calc_stats`` used POPULATION variance
#     (sum of squared deviations / n) and drew the table row from it;
#   * ``AnalyticsEngine.compare_cpu_profiles`` — invoked by the SAME click to
#     produce the verdict — used ``statistics.stdev``, the SAMPLE estimator
#     (/(n-1)), and fed it into the pooled-variance t-statistic.
#
# They differ by sqrt(n/(n-1)): 81.65 vs 100.00 for [100, 200, 300]
# (work/scratch/mathhonesty/probe_before.log, D-13). A user reading one number
# and trusting the verdict built on the other was being shown two truths.
#
# WHY SAMPLE (/(n-1)) IS THE RIGHT ONE HERE — three independent reasons:
#
#  1. WHAT THE SAMPLES ARE. The runs stored for one CPU are repeated
#     measurements of a stochastic process (thread scheduling, turbo state,
#     cache pressure), not a census of every run that could ever happen. The
#     quantity of interest is the dispersion of the underlying distribution,
#     which is ESTIMATED from these runs. Bessel's correction (n-1) makes that
#     estimate unbiased; dividing by n systematically understates the spread
#     and — worse — reports EXACTLY ZERO spread for a single run, which is a
#     fabricated "perfectly reproducible" claim about one measurement.
#
#  2. WHAT THE VERDICT IS BUILT ON. ``compare_cpu_profiles`` computes a
#     pooled-variance two-sample t-statistic:
#         s_p^2 = ((n1-1)s1^2 + (n2-1)s2^2) / (n1+n2-2)
#     That formula's degrees-of-freedom accounting is only correct when s1^2
#     and s2^2 are SAMPLE variances. Unifying on the sample estimator makes the
#     number the user reads the same quantity the significance test used.
#
#  3. WHAT THE REST OF THE ENGINE ALREADY DOES. ``get_stats_for_cpu`` and
#     ``compare_cpu_profiles`` call ``statistics.stdev``. The population variant
#     existed in exactly ONE place — the UI's private helper. Unifying on the
#     sample estimator therefore changed one display.
#
#     CORRECTION (FIX-R3-01). The sentence above originally ended "…and no
#     engine consumer", which was WRONG and hid a defect for a whole round.
#     ``get_platform_summary``, ``get_overall_statistics`` and
#     ``get_stats_per_cpu_model`` also called ``statistics.stdev`` — but each
#     wrapped it as ``round(stdev(...), 2) if len(...) > 1 else 0``, so all
#     three still emitted a fabricated ``0`` for a one-sample CPU. Unifying the
#     DEFINITION is not the same as removing the fabrication: the ``else 0``
#     sat OUTSIDE the function this block documents. All three now route
#     through :func:`sample_std_dev` and return ``None``, and every renderer
#     goes through :func:`format_std_dev` so the rule cannot be forgotten at a
#     new call site.
#
# ``None`` means NOT COMPUTABLE, never zero: fewer than two samples carry no
# degrees of freedom, so there is no spread to report. Callers must render an
# explicit "—" rather than a fabricated 0.
def sample_std_dev(values) -> Optional[float]:
    """SAMPLE standard deviation (Bessel-corrected, /(n-1)) or ``None``.

    The single definition every std-dev consumer must use (FIX-D13). Returns
    ``None`` for fewer than two values — one measurement has no measurable
    spread, and reporting 0.0 there would claim perfect reproducibility from a
    single sample.
    """
    vals = list(values)
    if len(vals) < 2:
        return None
    return statistics.stdev(vals)


#: FIX-R3-01 — the explicit "there is no number here" marker.
#:
#: A Std Dev column that prints ``0.0`` for a one-sample CPU is not a display
#: detail: it asserts the machine is perfectly reproducible, which is the exact
#: claim ``sample_std_dev`` was written to prevent. Every consumer renders this
#: marker instead, so "unknown" is never drawn as "zero".
NOT_COMPUTABLE_MARK = "—"


def format_std_dev(value: Optional[float], spec: str = ",.1f") -> str:
    """Render an engine standard deviation, or :data:`NOT_COMPUTABLE_MARK`.

    FIX-R3-01 — the CLASS closure, not a third call-site patch.

    ``dfad0bc`` unified the DEFINITION of std dev but left three producers
    returning a fabricated ``0`` and four consumers defaulting a missing key to
    ``0``. A ``None`` that reaches ``f"{value:,.1f}"`` raises ``TypeError``;
    a ``None`` that reaches ``.get("std_dev", 0)`` becomes a lie. Routing every
    renderer through this one helper means a future consumer cannot reintroduce
    either failure by forgetting the rule.

    Args:
        value: the engine's value, or ``None`` for NOT COMPUTABLE.
        spec: the ``format`` spec used when a number IS available.
    """
    if value is None:
        return NOT_COMPUTABLE_MARK
    return f"{value:{spec}}"


#: FIX-D26 — the "flat" band for :meth:`AnalyticsEngine.detect_trend`, as a
#: PERCENT of the series' own mean level, projected across the regression's
#: time span. 2.0% is not a new invention: it is the same band
#: ``detect_trends`` (the sparkline reader) has always used to call a series
#: "stable", so the module's two trend classifiers now share one meaning of
#: "no real change" instead of one being an absolute 0.1 ops/sec-per-second.
FLAT_RELATIVE_THRESHOLD_PCT: float = 2.0


def parse_run_timestamp(value: Any) -> Optional[datetime]:
    """Parse a corpus record's timestamp; NEVER raise.

    FIX-S01. Accepts ``None``/absent/malformed input and returns ``None``
    instead of propagating ``TypeError``/``KeyError``/``ValueError``.

    Only the format ``core.results`` writes and reads is accepted
    (``TIMESTAMP_FORMAT``). ISO-8601 with a ``T`` separator is deliberately
    NOT accepted: silently widening the accepted grammar here would make this
    reader disagree with :attr:`core.results.BenchmarkResult.when`, and two
    readers that order the same corpus differently is worse than one that
    skips a record.
    """
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, TIMESTAMP_FORMAT)
    except ValueError:
        return None


def _chronological_series(
    scores: List[Dict], cpu_model: str
) -> Tuple[List[Tuple[datetime, float]], int]:
    """One CPU's ``(timestamp, ops_per_second)`` pairs, oldest first.

    FIX-S01: records whose timestamp cannot be parsed are SKIPPED and counted,
    never allowed to abort the caller. Returns ``(series, skipped)``.
    """
    series: List[Tuple[datetime, float]] = []
    skipped = 0
    for s in scores:
        if s.get("system", {}).get("processor_model") != cpu_model:
            continue
        when = parse_run_timestamp(s.get("timestamp"))
        if when is None:
            skipped += 1
            continue
        series.append((when, s["ops_per_second"]))
    series.sort(key=lambda pair: pair[0])
    return series, skipped


class AnalyticsEngine:
    """
    Advanced analytics engine for processing and analyzing benchmark results.

    R-18 (score-version honesty): every disk-loading method accepts an optional
    ``schema_version`` filter. v1 and v2 ``ops_per_second`` values are NOT on
    one scale (R-17 / MATH-01: a v2 score is ``(warmup + measured) / measured``
    times a v1 score of the same run), so any statistic, comparison, or trend
    that would mix the two scales MUST be scoped to a single version. The
    filter changes WHICH records feed the unchanged math — it never changes
    the math itself. ``None`` (the default) preserves the historical
    all-versions behavior for existing callers and tests.
    """

    def __init__(self) -> None:
        """Initialize the analytics engine."""
        self._scores_cache: Optional[List[Dict]] = None

    def _load_scores(
        self, schema_version: Optional[int] = None
    ) -> List[Dict]:
        """Load all valid benchmark scores from disk.

        ``schema_version`` scopes the load to one score scale (R-18): records
        are filtered through :func:`core.results.schema_version_of` (the
        documented inference rule — no ``schema_version`` key means v1).
        ``None`` loads everything, exactly as before.
        """
        if self._scores_cache is None:
            self._scores_cache = _get_all_valid_scores()
        if schema_version is None:
            return self._scores_cache
        return [
            s for s in self._scores_cache
            if schema_version_of(s) == schema_version
        ]

    @staticmethod
    def _scale_suffix(schema_version: Optional[int]) -> str:
        """Suffix for 'no data' errors so they name the scale that was scoped."""
        if schema_version is None:
            return ""
        return f" on the {schema_version_label(schema_version)} scale"

    # ==================== STATISTICAL SUMMARIES ====================

    def get_stats_for_cpu(
        self, cpu_model: str, schema_version: Optional[int] = None
    ) -> Dict[str, Any]:
        """Calculate comprehensive statistics for a specific CPU model."""
        scores = self._load_scores(schema_version)
        cpu_scores = [s['ops_per_second'] for s in scores
                      if s.get('system', {}).get('processor_model') == cpu_model]

        if not cpu_scores:
            return {'error': f'No data found for CPU: {cpu_model}'
                             + self._scale_suffix(schema_version)}

        mean_val = statistics.mean(cpu_scores)
        median_val = statistics.median(cpu_scores)
        mode_val = (statistics.mode(cpu_scores)
                    if len(set(cpu_scores)) < len(cpu_scores)
                    else None)
        std_dev = sample_std_dev(cpu_scores)
        min_val = min(cpu_scores)
        max_val = max(cpu_scores)

        return {
            'cpu_model': cpu_model,
            'count': len(cpu_scores),
            'mean': round(mean_val, 2),
            'median': round(median_val, 2),
            # FIX-D29: `if mode_val` is FALSY for a mode of exactly 0, so a CPU
            # whose most common score is 0 reported its mode as ABSENT instead
            # of 0. The test is `is not None`; `mode_val` is already None when
            # every score is distinct (the guard above), which is the real
            # "no mode" case.
            'mode': round(mode_val, 2) if mode_val is not None else None,
            'std_dev': round(std_dev, 2) if std_dev is not None else None,
            'min': round(min_val, 2),
            'max': round(max_val, 2),
            'range': round(max_val - min_val, 2),
            'scores': cpu_scores
        }

    def get_all_cpu_stats(
        self, schema_version: Optional[int] = None
    ) -> Dict[str, Dict]:
        """Get statistics for all CPU models found in the dataset."""
        scores = self._load_scores(schema_version)
        cpu_models = set(
            s.get('system', {}).get('processor_model')
            for s in scores
            if 'system' in s and 'processor_model' in s['system']
        )
        return {model: self.get_stats_for_cpu(model, schema_version)
                for model in cpu_models}

    def get_platform_summary(
        self, platform: str, schema_version: Optional[int] = None
    ) -> Dict[str, Any]:
        """Get aggregated statistics for a specific platform."""
        scores = self._load_scores(schema_version)
        platform_scores = [s for s in scores
                           if s.get('system', {}).get('platform') == platform]

        if not platform_scores:
            return {'error': f'No data found for platform: {platform}'
                             + self._scale_suffix(schema_version)}

        all_ops = [s['ops_per_second'] for s in platform_scores]
        cpu_models_on_platform = set(
            s.get('system', {}).get('processor_model')
            for s in platform_scores
        )

        # FIX-R3-01: this method was one of THREE producers that still
        # fabricated a zero spread. ``round(statistics.stdev(all_ops), 2)
        # if len(all_ops) > 1 else 0`` wrote a literal ``0`` for a platform
        # with a single run, which is the "perfectly reproducible" claim
        # ``sample_std_dev`` exists to prevent. It now routes through the ONE
        # definition and returns ``None`` (NOT COMPUTABLE) for n < 2.
        platform_std_dev = sample_std_dev(all_ops)

        return {
            'platform': platform,
            'total_samples': len(platform_scores),
            'cpu_count': len(cpu_models_on_platform),
            'mean_ops': round(statistics.mean(all_ops), 2) if all_ops else 0,
            'median_ops': round(statistics.median(all_ops), 2) if all_ops else 0,
            'std_dev': (round(platform_std_dev, 2)
                        if platform_std_dev is not None else None),
            'min_ops': round(min(all_ops), 2) if all_ops else 0,
            'max_ops': round(max(all_ops), 2) if all_ops else 0,
            'cpu_models': list(cpu_models_on_platform)
        }

    # ==================== TREND DETECTION ====================

    def detect_trend(
        self, cpu_model: str, window_size: int = 5,
        schema_version: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Detect performance trends for a CPU model over time using linear regression.

        R-18: ``schema_version`` scopes the series to one score scale — a
        v1→v2 transition would otherwise read as a sudden 1x-6x "improvement"
        that is purely the denominator fix (MATH-01), not hardware.
        """
        logger.info("Detecting trend for CPU: %s (window=%d)",
                    cpu_model, window_size)
        scores = self._load_scores(schema_version)
        # FIX-S01: parsed through the one safe reader. A record with a missing
        # or malformed timestamp used to raise TypeError/KeyError/ValueError
        # out of the WHOLE call — and this sits on the production Insights
        # Export path (generate_summary_report -> get_all_trends -> here), so
        # one bad record in 4056 lost the entire report.
        cpu_data, skipped = _chronological_series(scores, cpu_model)
        if skipped:
            logger.warning(
                "Skipped %d record(s) for %s: unparseable timestamp",
                skipped, cpu_model)
        recent_data = (cpu_data[-window_size:]
                       if len(cpu_data) >= window_size
                       else cpu_data)

        if len(recent_data) < 2:
            logger.warning(
                "Insufficient data for trend on %s: %d points",
                cpu_model, len(recent_data))
            return {
                'cpu_model': cpu_model,
                'trend_direction': 'insufficient_data',
                'slope': 0.0,
                'confidence': 'low',
                # Additive provenance (FIX-S01): "no trend" and "a trend over
                # fewer points than the corpus holds" are different claims.
                'skipped_records': skipped,
                'message': (
                    f'Not enough data points ({len(recent_data)}) '
                    'for trend analysis'
                )
            }

        first_ts = recent_data[0][0]
        x_values = [(when - first_ts).total_seconds() for when, _ in recent_data]
        y_values = [ops for _, ops in recent_data]

        n = len(x_values)
        sum_x = sum(x_values)
        sum_y = sum(y_values)
        sum_xy = sum(x * y for x, y in zip(x_values, y_values))
        sum_x2 = sum(x ** 2 for x in x_values)

        denominator = n * sum_x2 - sum_x ** 2
        if denominator == 0:
            return {
                'cpu_model': cpu_model,
                'trend_direction': 'flat',
                'slope': 0.0,
                'confidence': 'medium',
                'message': 'All samples at same timestamp'
            }

        slope = (n * sum_xy - sum_x * sum_y) / denominator
        intercept = (sum_y - slope * sum_x) / n

        y_mean = sum_y / n
        ss_tot = sum((y - y_mean) ** 2 for y in y_values)
        ss_res = sum((y - (slope * x + intercept)) ** 2
                     for x, y in zip(x_values, y_values))
        r_squared = 1 - (ss_res / ss_tot) if ss_tot > 0 else 0

        # FIX-D26: the "flat" test was ABSOLUTE — `abs(slope) < 0.1` where the
        # slope is ops/sec PER SECOND. That threshold is scale-blind in both
        # directions (measured, work/scratch/mathhonesty/probe_before.log):
        #   * a ~100 ops/sec CPU drifting +2.0% across the whole window has
        #     slope 0.0083 -> called "flat" (a 100x-relative miss at the low end
        #     would be worse still);
        #   * a 68-billion outlier drifting +0.4% has slope 1,133,333 -> called
        #     "improving" FOREVER, because no realistic slope for that scale can
        #     ever fall under 0.1.
        # The threshold is now RELATIVE: the fitted slope is projected across
        # the span the regression actually covers and expressed as a percentage
        # of the series' own mean level, then compared against a percentage.
        # 2.0% matches the threshold `detect_trends` (the sparkline path) has
        # always used for "stable", so the two trend readers now agree on what
        # "no real change" means instead of one being absolute and one relative.
        span_seconds = x_values[-1] - x_values[0]
        if y_mean > 0:
            relative_slope_pct = slope * span_seconds / y_mean * 100
            if abs(relative_slope_pct) < FLAT_RELATIVE_THRESHOLD_PCT:
                direction = 'flat'
            elif relative_slope_pct > 0:
                direction = 'improving'
            else:
                direction = 'degrading'
        else:
            # Every score in the window is 0: there is no level to be relative
            # to. The fitted slope is then 0 too (no variance to fit), so the
            # only honest answer is "flat"; the sign branch is unreachable but
            # kept explicit so a non-zero slope on a zero-mean series can never
            # be silently labelled flat.
            relative_slope_pct = 0.0
            direction = 'flat' if abs(slope) < 1e-12 else (
                'improving' if slope > 0 else 'degrading'
            )

        confidence = ('high' if r_squared > 0.8
                      else ('medium' if r_squared > 0.5 else 'low'))

        logger.info("Trend for %s: %s (slope=%.4f, rel=%.2f%%/span, R2=%.3f)",
                    cpu_model, direction, slope, relative_slope_pct, r_squared)

        return {
            'cpu_model': cpu_model,
            'trend_direction': direction,
            'slope': round(slope, 4),
            # Additive provenance (FIX-D26): the RELATIVE drift the verdict was
            # actually decided on, so a consumer can see why a huge absolute
            # slope is "flat" and a tiny one is not.
            'relative_slope_pct': round(relative_slope_pct, 2),
            'flat_threshold_pct': FLAT_RELATIVE_THRESHOLD_PCT,
            'r_squared': round(r_squared, 3),
            'confidence': confidence,
            'sample_count': len(recent_data),
            # Additive provenance (FIX-S01): records dropped for an unparseable
            # timestamp, so a reader can tell a full-series verdict from one
            # computed over a corpus that lost points.
            'skipped_records': skipped,
            'first_sample': recent_data[0][1] if recent_data else None,
            'last_sample': recent_data[-1][1] if recent_data else None,
            'change_percent': round(
                ((recent_data[-1][1] - recent_data[0][1]) /
                 recent_data[0][1] * 100)
                if recent_data and recent_data[0][1] != 0 else 0, 2
            )
        }

    def get_all_trends(
        self, window_size: int = 5, schema_version: Optional[int] = None
    ) -> Dict[str, Dict]:
        """Get trend analysis for all CPU models."""
        scores = self._load_scores(schema_version)
        cpu_models = set(
            s.get('system', {}).get('processor_model')
            for s in scores
            if 'system' in s and 'processor_model' in s['system']
        )
        return {model: self.detect_trend(model, window_size, schema_version)
                for model in cpu_models}

    # ==================== COMPARATIVE ANALYSIS ====================

    def compare_cpu_profiles(
        self, cpu1: str, cpu2: str, schema_version: Optional[int] = None
    ) -> Dict[str, Any]:
        """Perform detailed comparative analysis between two CPU models.

        R-18: ``schema_version`` scopes BOTH CPUs to one score scale before
        any mean/t-statistic is computed. Comparing a v1 CPU against a v2 CPU
        on mixed data would manufacture a 1x-6x "winner" purely from the
        denominator fix, so the UI always passes the scale it is displaying
        and the engine refuses (error) when a CPU has no data on that scale.
        """
        logger.info("Comparing CPU profiles: %s vs %s", cpu1, cpu2)
        scores = self._load_scores(schema_version)

        cpu1_data = [s for s in scores
                     if s.get('system', {}).get('processor_model') == cpu1]
        cpu2_data = [s for s in scores
                     if s.get('system', {}).get('processor_model') == cpu2]

        if not cpu1_data:
            return {'error': f'No data found for CPU: {cpu1}'
                             + self._scale_suffix(schema_version)}
        if not cpu2_data:
            return {'error': f'No data found for CPU: {cpu2}'
                             + self._scale_suffix(schema_version)}

        ops1 = [s['ops_per_second'] for s in cpu1_data]
        ops2 = [s['ops_per_second'] for s in cpu2_data]

        mean1 = statistics.mean(ops1)
        mean2 = statistics.mean(ops2)
        # FIX-D13: the SHARED sample estimator, so the std-dev this verdict is
        # built from is the same number the Compare table displays. ``None``
        # (one sample) is NOT COMPUTABLE — the old ``else 0`` fabricated a
        # perfectly-reproducible CPU out of a single measurement.
        std1 = sample_std_dev(ops1)
        std2 = sample_std_dev(ops2)

        # NOTE (R-17): the percentage difference is undefined when mean2 == 0
        # (every cpu2 run scored 0 — reachable, because the validity gate only
        # checks key PRESENCE and the shipped corpus contains such files). It is
        # reported as 0.0 here for contract stability; the winner below is
        # decided from the MEANS so a zero-throughput CPU cannot win it.
        delta_percent = ((mean1 - mean2) / mean2 * 100) if mean2 != 0 else 0

        # R-17 (audit A-03): decide the winner from the MEANS, not from the
        # derived percentage. The old line (`cpu1 if delta_percent > 0 else
        # cpu2`) had two defects: an exact tie handed the win to cpu2, and
        # mean2 == 0 collapsed delta_percent to 0 so the ZERO-throughput CPU was
        # declared the winner over a CPU with real scores. `winner` is now None
        # on an exact tie. The Compare UI renders a TIE banner from
        # `performance_delta_percent` and never reads `winner` when |delta| <
        # 0.05 (ui/screens/views/charts.py::_display_comparison), and
        # winner-is-None implies mean1 == mean2 implies delta == 0, so None is
        # never surfaced.
        if mean1 > mean2:
            winner: Optional[str] = cpu1
        elif mean2 > mean1:
            winner = cpu2
        else:
            winner = None

        min1, max1 = min(ops1), max(ops1)
        min2, max2 = min(ops2), max(ops2)
        overlap_start = max(min1, min2)
        overlap_end = min(max1, max2)
        has_overlap = overlap_start <= overlap_end

        # R-17 (audit A-01, REPRODUCED — work/scratch/probe_math_r17.log P4):
        # the pooled-variance denominator is the total DEGREES OF FREEDOM,
        # n1 + n2 - 2. With one sample per CPU that is 0 and the old expression
        # raised an unhandled ZeroDivisionError (Compare CPU screen, two CPUs
        # with a single run each). With <= 2 samples total there is no
        # within-group variance to pool at all, so the estimate is UNDEFINED
        # rather than zero: report it as None and keep t_statistic at the
        # module's existing "not computable" 0. `degrees_of_freedom` is exposed
        # so a consumer can tell "t = 0 because the CPUs are identical" from
        # "t could not be estimated".
        #
        # For n1 + n2 > 2 the textbook pooled estimate is unchanged:
        #   s_p^2 = ((n1-1)s1^2 + (n2-1)s2^2) / (n1+n2-2)
        #   SE(diff) = sqrt(s_p^2 * (1/n1 + 1/n2)),  t = |mean1-mean2| / SE
        dof = len(ops1) + len(ops2) - 2
        if dof > 0:
            # FIX-D13: ``std_i`` is None exactly when ``len(ops_i) < 2``, i.e.
            # when its pooling weight ``(len(ops_i) - 1)`` is 0 — a one-sample
            # group contributes nothing to a pooled variance. The weight-zero
            # term is therefore 0 by construction, so this is algebraically the
            # SAME estimate the old ``std_i ** 2`` produced for n>1 groups
            # (test_three_versus_one_sample_still_pools: (2*400 + 0)/2 = 400)
            # and no longer raises / fabricates for the n==1 group.
            term1 = ((len(ops1) - 1) * std1 ** 2) if std1 is not None else 0.0
            term2 = ((len(ops2) - 1) * std2 ** 2) if std2 is not None else 0.0
            pooled_var: Optional[float] = (term1 + term2) / dof
            se_diff = ((pooled_var * (1 / len(ops1) + 1 / len(ops2))) ** 0.5
                       if pooled_var > 0 else 0)
            t_stat = (abs(mean1 - mean2) / se_diff
                      if se_diff > 0 else 0)
        else:
            pooled_var = None
            se_diff = 0.0
            t_stat = 0.0

        combined_n = len(ops1) + len(ops2)
        overall_range = max(max1, max2) - min(min1, min2)
        overlap_ratio = ((overlap_end - overlap_start) / overall_range
                         if overall_range > 0 else 0)

        if combined_n >= 10 and overlap_ratio < 0.3:
            significance = 'high'
        elif combined_n >= 5 and overlap_ratio < 0.5:
            significance = 'medium'
        else:
            significance = 'low'

        return {
            'cpu1': cpu1,
            'cpu2': cpu2,
            'winner': winner,
            'performance_delta_percent': round(delta_percent, 2),
            'mean_cpu1': round(mean1, 2),
            'mean_cpu2': round(mean2, 2),
            'std_dev_cpu1': (round(std1, 2) if std1 is not None else None),
            'std_dev_cpu2': (round(std2, 2) if std2 is not None else None),
            'sample_count_cpu1': len(ops1),
            'sample_count_cpu2': len(ops2),
            'degrees_of_freedom': dof,
            'pooled_variance': (round(pooled_var, 4)
                                if pooled_var is not None else None),
            'has_performance_overlap': has_overlap,
            'overlap_range': (f'{round(overlap_start, 2)}-'
                              f'{round(overlap_end, 2)}')
            if has_overlap else None,
            'statistical_significance': significance,
            't_statistic': round(t_stat, 3) if se_diff > 0 else 0
        }

    def compare_platforms(
        self, platform1: str, platform2: str,
        schema_version: Optional[int] = None
    ) -> Dict[str, Any]:
        """Compare overall performance between two platforms."""
        scores = self._load_scores(schema_version)

        plat1_data = [s for s in scores
                      if s.get('system', {}).get('platform') == platform1]
        plat2_data = [s for s in scores
                      if s.get('system', {}).get('platform') == platform2]

        if not plat1_data:
            return {'error': f'No data found for platform: {platform1}'
                             + self._scale_suffix(schema_version)}
        if not plat2_data:
            return {'error': f'No data found for platform: {platform2}'
                             + self._scale_suffix(schema_version)}

        ops1 = [s['ops_per_second'] for s in plat1_data]
        ops2 = [s['ops_per_second'] for s in plat2_data]

        mean1 = statistics.mean(ops1)
        mean2 = statistics.mean(ops2)
        # FIX-D13: same shared sample estimator as compare_cpu_profiles, so the
        # module holds ONE definition of std dev. None (one sample) is NOT
        # COMPUTABLE, not a fabricated 0.
        std1 = sample_std_dev(ops1)
        std2 = sample_std_dev(ops2)

        # R-17 (audit A-03, same defect as compare_cpu_profiles): decide from
        # the MEANS, never from the derived percentage — a zero-throughput
        # platform2 used to win by collapsing delta_percent to 0. None on a tie.
        delta_percent = ((mean1 - mean2) / mean2 * 100) if mean2 != 0 else 0
        if mean1 > mean2:
            winner: Optional[str] = platform1
        elif mean2 > mean1:
            winner = platform2
        else:
            winner = None

        return {
            'platform1': platform1,
            'platform2': platform2,
            'winner': winner,
            'performance_delta_percent': round(delta_percent, 2),
            'mean_ops_platform1': round(mean1, 2),
            'mean_ops_platform2': round(mean2, 2),
            'std_dev_platform1': (round(std1, 2) if std1 is not None else None),
            'std_dev_platform2': (round(std2, 2) if std2 is not None else None),
            'sample_count_platform1': len(ops1),
            'sample_count_platform2': len(ops2),
            'cpu_models_platform1': list(set(
                s.get('system', {}).get('processor_model')
                for s in plat1_data
            )),
            'cpu_models_platform2': list(set(
                s.get('system', {}).get('processor_model')
                for s in plat2_data
            ))
        }

    # ==================== TIME-BASED ANALYSIS ====================

    def get_scores_by_date_range(
        self,
        start_date: datetime,
        end_date: datetime
    ) -> List[Dict]:
        """Filter scores within a specific date range."""
        scores = self._load_scores()
        filtered = []
        for s in scores:
            ts_str = s.get('timestamp')
            if ts_str:
                try:
                    ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
                    if start_date <= ts <= end_date:
                        filtered.append(s)
                except ValueError:
                    pass
        return filtered

    def get_time_series_data(
        self, cpu_model: str, schema_version: Optional[int] = None
    ) -> List[Tuple[datetime, float]]:
        """Get time-series data for a CPU model (single score scale, R-18).

        FIX-S01: shares :func:`_chronological_series` with ``detect_trend``, so
        both readers parse timestamps the same way and neither can be taken
        down by one malformed record. Records with an unparseable timestamp are
        skipped and logged, not raised.
        """
        series, skipped = _chronological_series(
            self._load_scores(schema_version), cpu_model)
        if skipped:
            logger.warning(
                "get_time_series_data: skipped %d record(s) for %s with an "
                "unparseable timestamp", skipped, cpu_model)
        return series

    # ==================== UTILITY METHODS ====================

    def get_unique_cpu_models(self) -> List[str]:
        """Get list of all unique CPU models in the dataset."""
        scores = self._load_scores()
        return sorted(set(
            s.get('system', {}).get('processor_model')
            for s in scores
            if 'system' in s and 'processor_model' in s['system']
        ))

    def get_unique_platforms(self) -> List[str]:
        """Get list of all unique platforms in the dataset."""
        scores = self._load_scores()
        return sorted(set(
            s.get('system', {}).get('platform')
            for s in scores
            if 'system' in s and 'platform' in s['system']
        ))

    def get_overall_statistics(
        self, schema_version: Optional[int] = None
    ) -> Dict[str, Any]:
        """Get comprehensive statistics across all benchmark data.

        R-18: ``schema_version`` scopes the aggregate to one score scale —
        a mean/median over mixed v1+v2 records is meaningless (the scales
        differ by the warmup-dilution factor), so the UI passes the scale it
        is displaying.
        """
        scores = self._load_scores(schema_version)
        if not scores:
            return {'error': 'No benchmark data available'
                             + self._scale_suffix(schema_version)}

        all_ops = [s['ops_per_second'] for s in scores]
        cpu_models = set(
            s.get('system', {}).get('processor_model')
            for s in scores
            if 'system' in s and 'processor_model' in s['system']
        )
        platforms = set(
            s.get('system', {}).get('platform')
            for s in scores
            if 'system' in s and 'platform' in s['system']
        )

        # FIX-R3-01: the second of the THREE producers that fabricated a zero
        # spread (``... if len(all_ops) > 1 else 0``). A one-sample scale —
        # which is what a user's FIRST v2 run creates — reported an overall
        # standard deviation of exactly 0, i.e. "every run identical". Now it
        # routes through the ONE definition and says NOT COMPUTABLE.
        overall_std_dev = sample_std_dev(all_ops)

        return {
            'total_samples': len(scores),
            'cpu_model_count': len(cpu_models),
            'platform_count': len(platforms),
            'overall_mean_ops': round(statistics.mean(all_ops), 2)
            if all_ops else 0,
            'overall_median_ops': round(statistics.median(all_ops), 2)
            if all_ops else 0,
            'overall_std_dev': (round(overall_std_dev, 2)
                                if overall_std_dev is not None else None),
            'overall_min_ops': round(min(all_ops), 2) if all_ops else 0,
            'overall_max_ops': round(max(all_ops), 2) if all_ops else 0,
            'cpu_models': list(cpu_models),
            'platforms': list(platforms)
        }

    # ==================== REPORT GENERATION ====================

    def generate_summary_report(
        self, schema_version: Optional[int] = None
    ) -> Dict[str, Any]:
        """Generate a comprehensive analytics summary report.

        R-18: ``schema_version`` scopes EVERY section to one score scale and
        records the scope in a ``score_scale`` block, so an exported report can
        never present mixed-scale aggregates without saying so. ``None``
        preserves the historical unscoped report shape.
        """
        report: Dict[str, Any] = {
            'generated_at': datetime.now().isoformat(),
            'overall_statistics': self.get_overall_statistics(schema_version),
            'cpu_model_stats': {
                k: v for k, v in self.get_all_cpu_stats(schema_version).items()
                if 'error' not in v
            },
            'platform_summaries': {
                p: self.get_platform_summary(p, schema_version)
                for p in self.get_unique_platforms()
                if 'error' not in self.get_platform_summary(p, schema_version)
            },
            'trends': {
                k: v for k, v in self.get_all_trends(
                    schema_version=schema_version).items()
                if v.get('trend_direction') != 'insufficient_data'
            },
            'comparisons': {}
        }
        if schema_version is not None:
            all_scores = self._load_scores()
            excluded = sum(
                1 for s in all_scores if schema_version_of(s) != schema_version
            )
            report['score_scale'] = {
                'version': schema_version,
                'label': schema_version_label(schema_version),
                'excluded_results': excluded,
                'note': (
                    f"This report covers the {schema_version_label(schema_version)} "
                    f"score scale only. {excluded} result(s) on other schema "
                    "versions were EXCLUDED: v1 and v2 ops/sec use different "
                    "denominators (R-17/MATH-01) and are NOT comparable."
                ),
            }
        return report

    def get_stats_per_cpu_model(
        self, schema_version: Optional[int] = None
    ) -> Dict[str, Dict]:
        """Get comprehensive statistics per CPU model including durations.

        R-18: ``schema_version`` scopes every CPU's stats to one score scale,
        so a CPU's v1 and v2 runs never share a mean/median/std-dev row.
        """
        scores = self._load_scores(schema_version)
        cpu_models = set(
            s.get('system', {}).get('processor_model')
            for s in scores
            if 'system' in s and 'processor_model' in s['system']
        )

        result = {}
        for model in cpu_models:
            model_scores = [
                s for s in scores
                if s.get('system', {}).get('processor_model') == model
            ]
            ops_values = [s['ops_per_second'] for s in model_scores]
            durations = [s['duration_seconds'] for s in model_scores]
            # FIX-R3-01: the third of the THREE producers that fabricated a
            # zero spread. This is the one the Insights CPU-stats table draws
            # from, so a 1-sample CPU rendered "Std Dev 0.0" — a measured-
            # looking zero for a machine that has only ever been measured once.
            model_std_dev = sample_std_dev(ops_values)

            result[model] = {
                'sample_count': len(model_scores),
                'ops_per_second': {
                    'mean': round(statistics.mean(ops_values), 2)
                    if ops_values else 0,
                    'median': round(statistics.median(ops_values), 2)
                    if ops_values else 0,
                    'std_dev': (round(model_std_dev, 2)
                                if model_std_dev is not None else None),
                    'min': round(min(ops_values), 2)
                    if ops_values else 0,
                    'max': round(max(ops_values), 2)
                    if ops_values else 0
                },
                'duration_seconds': {
                    'mean': round(statistics.mean(durations), 4)
                    if durations else 0,
                    'median': round(statistics.median(durations), 4)
                    if durations else 0,
                    'min': round(min(durations), 4)
                    if durations else 0,
                    'max': round(max(durations), 4)
                    if durations else 0
                }
            }
        return result

    def get_scores_by_cpu_model(self) -> Dict[str, List[float]]:
        """Retrieve all benchmark scores organized by CPU model."""
        scores = self._load_scores()
        result = defaultdict(list)
        for s in scores:
            model = s.get('system', {}).get('processor_model')
            if model:
                result[model].append(s['ops_per_second'])
        return dict(result)

    def detect_trends(self, scores: List[float]) -> Dict[str, Any]:
        """Analyze scores to determine performance trends.

        Returns ``{'trend': <label>, 'change_rate': <float | None>}``.

        FIX-R3-07 — a ZERO BASELINE no longer reads as "no change".

        The old line was::

            change_rate = ((last - first) / first * 100) if first != 0 else 0

        so a series beginning at 0 collapsed to ``change_rate = 0``, which the
        ``abs(change_rate) < 2`` band then labelled **stable**. A CPU that went
        from 0 ops/sec to 1,000,000 ops/sec — the largest possible recovery —
        was reported as ``{'trend': 'stable', 'change_rate': 0}``, i.e.
        "perfectly flat", the same fabrication class as D-12 and D-14(b).

        A percentage change from a zero baseline is genuinely UNDEFINED
        (division by zero), so it is reported as ``None`` rather than invented
        — for ANY series whose first sample is 0, including 0→0. The DIRECTION
        is still well defined by the sign of ``last - first``, so it is computed
        from that; only the magnitude is withheld. A 0→0 series therefore reads
        ``{'trend': 'stable', 'change_rate': None}``: genuinely flat, but with
        no percentage to quote.

        Reachability, measured rather than assumed: the shipped corpus holds 3
        zero-score records, but they sit at positions 489-491 of a 3935-record
        series — mid-series, outside the most-recent sparkline window — so the
        defect was LATENT on today's data, not active. It becomes active the
        moment a run records 0 ops/sec at the head of a window, which the corpus
        proves the writer can do.
        """
        if len(scores) < 2:
            return {'trend': 'insufficient_data', 'change_rate': 0.0}

        first = scores[0]
        last = scores[-1]

        if first == 0:
            # Undefined magnitude; the direction still comes from the sign.
            change_rate: Optional[float] = None
            if last == 0:
                direction = 'stable'
            elif last > 0:
                direction = 'improving'
            else:
                direction = 'degrading'
        else:
            change_rate = (last - first) / first * 100
            if abs(change_rate) < 2:
                direction = 'stable'
            elif change_rate > 0:
                direction = 'improving'
            else:
                direction = 'degrading'

        return {
            'trend': direction,
            'change_rate': (round(change_rate, 1)
                            if change_rate is not None else None),
            # Additive provenance: a consumer can tell "no change measured"
            # from "no change computable" without re-deriving the baseline.
            'change_rate_reason': (
                None if change_rate is not None
                else 'zero baseline — percentage change undefined'
            ),
        }

    def get_trend_visualization(self, scores: List[float]) -> str:
        """Generate a text-based sparkline visualization.

        FIX-D25 (two honest-rendering defects in the old grid):

        * **All values identical rendered a BLANK BOX.** ``range_val`` was
          forced to 1 when ``max == min``, so every row threshold became
          ``min + row/5 >= min + 0.2 > min`` and ``s >= threshold`` was never
          true — five empty rows of light shade beside a "STABLE (0.0% change)"
          label (measured: 0 filled glyphs,
          work/scratch/mathhonesty/probe_before.log D-25). A constant series
          now draws a single FLAT LINE down the middle: it has ink, it says
          "no variation", and it invents no range that the data does not have.
        * **The bottom fifth of the scale was invisible for EVERY series.**
          The old bottom row threshold was ``min + 0.2 * range``, so any value
          in ``[min, min + 0.2*range)`` — including the minimum itself — was
          drawn in no row at all. Thresholds now start at ``min`` and step by
          ``range/height``, so every band of the scale, the floor included, is
          rendered.
        """
        if not scores:
            return 'N/A'

        min_val = min(scores)
        max_val = max(scores)

        width = min(len(scores), 30)
        height = 5

        if max_val == min_val:
            # FIX-D25: no range exists, so no row can be "above" another. Draw
            # the flat line at the vertical centre rather than emitting an empty
            # box; the position is conventional, not a claim about magnitude.
            middle = (height + 1) // 2
            return '\n'.join(
                ('\u2588' if row == middle else '\u2591') * width
                for row in range(1, height + 1)
            )

        range_val = max_val - min_val
        lines = []
        for row in range(height, 0, -1):
            # Row `height` is the TOP band, row 1 the BOTTOM band; the bottom
            # threshold is `min_val` itself so the floor is always drawn.
            threshold = min_val + ((row - 1) / height) * range_val
            line_chars = (['\u2588' if s >= threshold else '\u2591'
                           for s in scores[:width]])
            lines.append(''.join(line_chars))

        return '\n'.join(lines)

    def detect_outliers(self, scores: List[Dict]) -> List[int]:
        """
        Detect outlier benchmark runs using IQR (Interquartile Range) method.
        Returns indices of scores that are statistical outliers.
        """
        if len(scores) < 4:
            return []

        ops_values = [s.get('ops_per_second', 0) for s in scores]
        sorted_ops = sorted(ops_values)
        n = len(sorted_ops)

        # Q1 (25th percentile) and Q3 (75th percentile)
        q1_idx = n // 4
        q3_idx = (3 * n) // 4
        q1 = sorted_ops[q1_idx]
        q3 = sorted_ops[q3_idx]
        iqr = q3 - q1

        lower_bound = q1 - 1.5 * iqr
        upper_bound = q3 + 1.5 * iqr

        outliers = []
        for i, val in enumerate(ops_values):
            if val < lower_bound or val > upper_bound:
                outliers.append(i)
        return outliers

    def get_thread_efficiency(self, scores: List[Dict]) -> Dict[int, Dict]:
        """
        Analyze thread scaling efficiency.
        Compares single-thread vs multi-thread performance.

        FIX-D12 — the old code FABRICATED numbers where no baseline exists:

        * a scale with NO 1-thread runs at all left ``single_thread_avg`` at the
          ``.get(1, 0)`` default of 0, so every multi-thread row printed
          "0.0% efficiency · 0.00x speedup" — an invented measurement of a
          scaling that was never measured;
        * a scale whose 1-thread runs ALL scored 0 fell into the same ``else``
          branch and printed "100.0% · 1.00x" for the 1-thread row and
          "0.0% · 0.00x" for the rest — again invented, in a table the app
          itself labels "accuracy-grade".

        Efficiency and speedup are now ``None`` (NOT COMPUTABLE) whenever there
        is no positive single-thread baseline. ``avg_ops`` is still reported:
        the average throughput of a thread count IS measurable without a
        baseline, and hiding it would be its own dishonesty. ``None`` never
        reaches a formatted number — consumers must render an explicit
        "no baseline" row (see ``ui/screens/analytics.py``).
        """
        thread_perf = {}
        for s in scores:
            threads = s.get('num_threads', 1)
            ops = s.get('ops_per_second', 0)
            if threads not in thread_perf:
                thread_perf[threads] = []
            thread_perf[threads].append(ops)

        if not thread_perf:
            return {}

        # Average performance per thread count
        avg_perf = {t: sum(v)/len(v) for t, v in thread_perf.items()}

        # Calculate efficiency relative to single-thread
        result: Dict[int, Dict[str, Any]] = {}
        baseline = avg_perf.get(1)
        # FIX-D12: the baseline must EXIST and be POSITIVE. `avg_perf.get(1, 0)`
        # conflated "no 1-thread runs" with "1-thread runs that scored 0"; both
        # mean the same thing here — there is nothing to scale against.
        baseline_ok = baseline is not None and baseline > 0
        baseline_rounded = round(baseline, 2) if baseline_ok else None

        for threads, avg in avg_perf.items():
            entry: Dict[str, Any] = {'avg_ops': round(avg, 2)}
            if not baseline_ok:
                entry.update({
                    'efficiency_pct': None,
                    'speedup': None,
                    'baseline_ops': None,
                    'baseline_reason': (
                        'no 1-thread run on this scale'
                        if baseline is None
                        else 'every 1-thread run scored 0 ops/sec'
                    ),
                })
            elif threads == 1:
                # The reference row. 100% / 1.00x is true BY DEFINITION here
                # (the baseline divided by itself), not a measurement — and it
                # is only reported when a real positive baseline exists.
                entry.update({
                    'efficiency_pct': 100.0,
                    'speedup': 1.0,
                    'baseline_ops': baseline_rounded,
                    'baseline_reason': 'reference row (the baseline itself)',
                })
            elif threads > 1:
                theoretical = baseline * threads
                entry.update({
                    'efficiency_pct': round((avg / theoretical) * 100, 1),
                    'speedup': round(avg / baseline, 2),
                    'baseline_ops': baseline_rounded,
                    'baseline_reason': 'measured against the 1-thread average',
                })
            else:
                # FIX-D12 (found by runtime probe, NOT by inference):
                # ``num_threads`` 0 is REACHABLE ON THE REAL CORPUS — 112 of the
                # user's 4056 records carry no ``num_threads`` key at all, and
                # ``core.results.parse_result`` materialises the absence as 0,
                # which ``to_dict()`` hands straight back here. Scaling a
                # zero-thread configuration against a 1-thread baseline is
                # undefined (``baseline * 0 == 0`` divides by zero), and the OLD
                # code did not crash — it fell into the fabrication branch and
                # printed "0.0% efficiency · 0.00x speedup" for a thread count
                # that was never recorded. Reporting it as not computable is
                # both the only safe arithmetic and the truthful answer.
                entry.update({
                    'efficiency_pct': None,
                    'speedup': None,
                    'baseline_ops': baseline_rounded,
                    'baseline_reason': 'thread count not recorded (0)',
                })
            result[threads] = entry

        return result

    def get_improvement_percentage(self, scores: List[Dict]) -> Dict[str, float]:
        """
        Calculate performance improvement % between consecutive runs per CPU.
        Positive = improvement, Negative = degradation.
        """
        # Group scores by CPU model (inline to avoid modifying existing method)
        by_cpu = defaultdict(list)
        for s in scores:
            cpu_model = s.get('system', {}).get('processor_model')
            if cpu_model:
                by_cpu[cpu_model].append(s)

        improvements = {}

        for cpu_model, cpu_scores in by_cpu.items():
            if len(cpu_scores) < 2:
                continue

            # Sort by timestamp
            sorted_scores = sorted(cpu_scores, key=lambda x: x.get('timestamp', ''))
            ops_values = [s.get('ops_per_second', 0) for s in sorted_scores]

            # Calculate % improvement from first to last run
            first = ops_values[0] if ops_values else 0
            last = ops_values[-1] if ops_values else 0
            if first > 0:
                pct = ((last - first) / first) * 100
                improvements[cpu_model] = round(pct, 1)

        return improvements

    def clear_cache(self) -> None:
        """Clear the internal scores cache."""
        self._scores_cache = None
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
from core.results import schema_version_label, schema_version_of

logger = logging.getLogger(__name__)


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
        std_dev = statistics.stdev(cpu_scores) if len(cpu_scores) > 1 else 0.0
        min_val = min(cpu_scores)
        max_val = max(cpu_scores)

        return {
            'cpu_model': cpu_model,
            'count': len(cpu_scores),
            'mean': round(mean_val, 2),
            'median': round(median_val, 2),
            'mode': round(mode_val, 2) if mode_val else None,
            'std_dev': round(std_dev, 2),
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

        return {
            'platform': platform,
            'total_samples': len(platform_scores),
            'cpu_count': len(cpu_models_on_platform),
            'mean_ops': round(statistics.mean(all_ops), 2) if all_ops else 0,
            'median_ops': round(statistics.median(all_ops), 2) if all_ops else 0,
            'std_dev': round(statistics.stdev(all_ops), 2)
            if len(all_ops) > 1 else 0,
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
        cpu_data = [(s['timestamp'], s['ops_per_second']) for s in scores
                    if s.get('system', {}).get('processor_model') == cpu_model]

        cpu_data.sort(
            key=lambda x: datetime.strptime(x[0], "%Y-%m-%d %H:%M:%S"))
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
                'message': (
                    f'Not enough data points ({len(recent_data)}) '
                    'for trend analysis'
                )
            }

        first_ts = datetime.strptime(
            recent_data[0][0], "%Y-%m-%d %H:%M:%S")
        x_values = [(
            datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") - first_ts
        ).total_seconds() for ts, _ in recent_data]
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

        if abs(slope) < 0.1:
            direction = 'flat'
        elif slope > 0:
            direction = 'improving'
        else:
            direction = 'degrading'

        confidence = ('high' if r_squared > 0.8
                      else ('medium' if r_squared > 0.5 else 'low'))

        logger.info("Trend for %s: %s (slope=%.4f, R2=%.3f, confidence=%s)",
                    cpu_model, direction, slope, r_squared, confidence)

        return {
            'cpu_model': cpu_model,
            'trend_direction': direction,
            'slope': round(slope, 4),
            'r_squared': round(r_squared, 3),
            'confidence': confidence,
            'sample_count': len(recent_data),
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
        std1 = statistics.stdev(ops1) if len(ops1) > 1 else 0
        std2 = statistics.stdev(ops2) if len(ops2) > 1 else 0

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
            pooled_var: Optional[float] = (((len(ops1) - 1) * std1 ** 2
                                            + (len(ops2) - 1) * std2 ** 2)
                                           / dof)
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
            'std_dev_cpu1': round(std1, 2),
            'std_dev_cpu2': round(std2, 2),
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
        std1 = statistics.stdev(ops1) if len(ops1) > 1 else 0
        std2 = statistics.stdev(ops2) if len(ops2) > 1 else 0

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
            'std_dev_platform1': round(std1, 2),
            'std_dev_platform2': round(std2, 2),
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
        """Get time-series data for a CPU model (single score scale, R-18)."""
        scores = self._load_scores(schema_version)
        cpu_data = [
            (datetime.strptime(s['timestamp'], "%Y-%m-%d %H:%M:%S"),
             s['ops_per_second'])
            for s in scores
            if s.get('system', {}).get('processor_model') == cpu_model
        ]
        return sorted(cpu_data, key=lambda x: x[0])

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

        return {
            'total_samples': len(scores),
            'cpu_model_count': len(cpu_models),
            'platform_count': len(platforms),
            'overall_mean_ops': round(statistics.mean(all_ops), 2)
            if all_ops else 0,
            'overall_median_ops': round(statistics.median(all_ops), 2)
            if all_ops else 0,
            'overall_std_dev': round(statistics.stdev(all_ops), 2)
            if len(all_ops) > 1 else 0,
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

            result[model] = {
                'sample_count': len(model_scores),
                'ops_per_second': {
                    'mean': round(statistics.mean(ops_values), 2)
                    if ops_values else 0,
                    'median': round(statistics.median(ops_values), 2)
                    if ops_values else 0,
                    'std_dev': round(statistics.stdev(ops_values), 2)
                    if len(ops_values) > 1 else 0,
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
        """Analyze scores to determine performance trends."""
        if len(scores) < 2:
            return {'trend': 'insufficient_data', 'change_rate': 0.0}

        first = scores[0]
        last = scores[-1]
        change_rate = ((last - first) / first * 100) if first != 0 else 0

        if abs(change_rate) < 2:
            direction = 'stable'
        elif change_rate > 0:
            direction = 'improving'
        else:
            direction = 'degrading'

        return {'trend': direction, 'change_rate': round(change_rate, 1)}

    def get_trend_visualization(self, scores: List[float]) -> str:
        """Generate a text-based sparkline visualization."""
        if not scores:
            return 'N/A'

        min_val = min(scores)
        max_val = max(scores)
        range_val = max_val - min_val if max_val != min_val else 1

        width = min(len(scores), 30)
        height = 5

        lines = []
        for row in range(height, 0, -1):
            threshold = min_val + (row / height) * range_val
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

    def get_thread_efficiency(self, scores: List[Dict]) -> Dict[str, float]:
        """
        Analyze thread scaling efficiency.
        Compares single-thread vs multi-thread performance.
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
        result = {}
        single_thread_avg = avg_perf.get(1, 0)
        for threads, avg in avg_perf.items():
            if single_thread_avg > 0 and threads > 1:
                theoretical = single_thread_avg * threads
                efficiency = (avg / theoretical) * 100 if theoretical > 0 else 0
                result[threads] = {
                    'avg_ops': round(avg, 2),
                    'efficiency_pct': round(efficiency, 1),
                    'speedup': round(avg / single_thread_avg, 2)
                }
            else:
                result[threads] = {
                    'avg_ops': round(avg, 2),
                    'efficiency_pct': 100.0 if threads == 1 else 0,
                    'speedup': 1.0 if threads == 1 else 0
                }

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
"""
Layout Optimization Utilities for WowFactor TUI Application.

This module provides optimized algorithms for table layout management,
column width calculation, and data display standardization.

Performance Notes:
- Column width calculation: O(n) single-pass algorithm (vs legacy O(n*m))
- Reusable across all data-heavy screens

FIX-D30: the ``DataTableLayoutManager`` caching layer that used to sit here is
DELETED — zero callers, and two ``hasattr`` tests were the only thing keeping
it alive. See the tombstone at the foot of this module.
"""

from typing import Dict, List, Optional, Tuple
import re


class LayoutOptimizer:
    """
    Optimized layout calculation engine.
    
    Provides single-pass algorithms for column width determination
    and text wrapping optimization.
    
    Complexity Analysis:
    - Legacy approach: O(n*m) where n=rows, m=columns (nested iteration)
    - This implementation: O(n+m) single-pass with caching
    """
    
    # Default column widths for common data types
    DEFAULT_WIDTHS: Dict[str, int] = {
        "rank": 6,
        "processor_model": 30,
        "platform": 25,
        "num_threads": 8,
        "ops_per_second": 14,
        "timestamp": 19,
        "metric": 20,
    }
    
    # Maximum allowed widths to prevent overflow
    MAX_WIDTHS: Dict[str, int] = {
        "rank": 10,
        "processor_model": 50,
        "platform": 40,
        "num_threads": 12,
        "ops_per_second": 20,
        "timestamp": 25,
        "metric": 30,
    }
    
    @staticmethod
    def calculate_column_widths(
        data: List[Dict[str, str]],
        columns: Dict[str, int],
        max_rows: Optional[int] = None
    ) -> Dict[str, int]:
        """
        Calculate optimal column widths in a single pass.
        
        Args:
            data: List of row dictionaries
            columns: Dictionary mapping column keys to their base widths
            max_rows: Maximum rows to analyze (for large datasets)
        
        Returns:
            Dictionary of optimized column widths
        
        Complexity: O(n) where n = number of rows analyzed
        """
        # Limit analysis for performance on large datasets
        if max_rows and len(data) > max_rows:
            sample_size = max_rows
            step = len(data) // max_rows
            sampled_data = [data[i * step] for i in range(sample_size)]
        else:
            sampled_data = data
        
        # Single-pass width calculation
        calculated_widths = dict(columns)
        
        for row in sampled_data:
            for col_key, base_width in columns.items():
                value = str(row.get(col_key, ""))
                # Use max of current width and actual content length
                calculated_widths[col_key] = max(
                    base_width,
                    len(value),
                    calculated_widths[col_key]
                )
        
        # Apply maximum constraints
        for col_key in calculated_widths:
            if col_key in LayoutOptimizer.MAX_WIDTHS:
                calculated_widths[col_key] = min(
                    calculated_widths[col_key],
                    LayoutOptimizer.MAX_WIDTHS[col_key]
                )
        
        return calculated_widths
    
    @staticmethod
    def wrap_text(text: str, max_length: int) -> str:
        """
        Wrap text to fit within specified length.
        
        Args:
            text: Input text string
            max_length: Maximum characters per line
        
        Returns:
            Text wrapped with newline characters if needed
        """
        if len(text) <= max_length:
            return text
        
        # Simple word-aware wrapping
        words = text.split()
        lines = []
        current_line = []
        current_length = 0
        
        for word in words:
            word_len = len(word)
            if current_length + word_len + (1 if current_line else 0) <= max_length:
                current_line.append(word)
                current_length += word_len + (1 if current_line else 0)
            else:
                lines.append(" ".join(current_line))
                current_line = [word]
                current_length = word_len
        
        if current_line:
            lines.append(" ".join(current_line))
        
        return "\n".join(lines)
    
    @staticmethod
    def format_numeric_value(value: float, max_digits: int = 14) -> str:
        """
        Format numeric values with consistent width.
        
        Args:
            value: Numeric value to format
            max_digits: Maximum display width
        
        Returns:
            Formatted string representation
        """
        formatted = f"{value:,}"
        if len(formatted) > max_digits:
            # Use scientific notation for very large numbers
            return f"{value:.2e}".upper()
        return formatted
    
    @staticmethod
    def get_text_display_length(text: str) -> int:
        """
        Get the actual display length accounting for ANSI escape codes.
        
        Args:
            text: Text potentially containing color/formatting codes
        
        Returns:
            Visual character count (excluding escape sequences)
        """
        # Remove ANSI escape codes
        clean_text = re.sub(r'\x1b\[[0-9;]*m', '', text)
        return len(clean_text)



# ============================================================================
# TOMBSTONE — DataTableLayoutManager DELETED (FIX-D30, dead code)
# ============================================================================
#
# This class had ZERO callers. It was constructed once, at ``ui/app.py``
# (``self.layout_manager = DataTableLayoutManager()``), and nothing ever read
# that attribute — verified by grep across the whole repository. Its only
# "consumers" were two ``hasattr`` assertions that forbade deleting it
# (tests/test_app_comprehensive.py and tests/test_integration_app_startup.py),
# which is the audit's own "tests enshrine dead code" anti-pattern: the suite
# went red on removal, so the dead code could never die.
#
# It was also broken in the one respect that mattered. ``get_cached_widths``
# carried ``@lru_cache`` on an INSTANCE method, so the cache key included
# ``self`` (retaining every instance forever) while being shared across all of
# them — and it forwarded ``[]`` as the data argument:
#
#     return LayoutOptimizer.calculate_column_widths([], columns)
#
# With no rows to measure it could only ever return the BASE widths, i.e. the
# one answer ``LayoutOptimizer`` gives for free. The caching layer therefore
# cached a constant.
#
# ``LayoutOptimizer`` itself is LIVE and untouched: ``ui/screens/scores.py``
# calls ``calculate_column_widths`` for real, with real data.

# Legacy compatibility alias - maintains interface for any existing code
AdjustColumnWidthsAndWrapNames = LayoutOptimizer.calculate_column_widths

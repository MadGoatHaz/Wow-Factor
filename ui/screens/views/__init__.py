# ui/screens/views/__init__.py: Views package re-exports
#
# R-09 (plan §3.1): ViewBestScoresScreen and ViewAllScoresScreen merged into
# ui.screens.scores.ScoresScreen; ExportMenuScreen deleted (unregistered,
# swallowed errors, fixed filenames — audit D2/D23/C6). Only the repaired
# CompareCPUScreen remains in this package.

from .charts import CompareCPUScreen

__all__ = [
    'CompareCPUScreen',
]
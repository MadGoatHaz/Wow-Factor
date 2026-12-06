"""
Screen modules for WowFactor UI.

This package contains extracted screen classes that provide modular
dependency injection via the ScreenWithServices mixin.

R-04..R-13 (plan §3.1/§3.2): the consolidated screen set — 8 screens + 2
modals. The pre-revamp screens (RunSingle/RunBatch, ViewBest/ViewAll,
Analytics/Trends, ProfileSelection/ProfileCreation, ClearInvalid*,
LoadingOverlay, ExportMenuScreen) are merged or deleted; their imports are
gone from this package.
"""

from .base_screen import ScreenWithServices, BaseScreen
from .main_menu import MainMenuScreen
from .benchmark import BenchmarkScreen
from .scores import ScoresScreen
from .views import CompareCPUScreen
from .analytics import InsightsScreen
from .profiles import ProfilesScreen
from .settings import SettingsScreen
from .help import HelpScreen
from .confirmation import ConfirmModal
from .goto import GotoPageModal

__all__ = [
    'ScreenWithServices',
    'BaseScreen',
    'MainMenuScreen',
    'BenchmarkScreen',
    'ScoresScreen',
    'CompareCPUScreen',
    'InsightsScreen',
    'ProfilesScreen',
    'SettingsScreen',
    'HelpScreen',
    'ConfirmModal',
    'GotoPageModal',
]
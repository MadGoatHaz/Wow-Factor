"""
Pytest configuration for WowFactor test suite.
Adds project root to sys.path so tests can import from core and ui modules.
Initializes NavigationManager singleton for all tests.

R-00 (work/plans/UI_REVAMP.md §9) adds the shared ``pilot_app()`` harness helper
below. Every behaviour test in the revamp should drive the real UI through it
instead of asserting on ``inspect.getsource`` (plan §8.3/§8.4).
"""
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock
import pytest

# Add the project root directory to Python path
project_root = Path(__file__).parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))


class MockApp:
    """Minimal mock app for NavigationManager initialization.

    R-04..R-13: the SCREENS keys mirror the consolidated registry in
    ``ui.app.WowFactorTUI`` (the old ``loading_overlay`` key died with the
    overlay chunk — R-05).
    """

    SCREENS: dict = {
        "main_menu": MagicMock,
        "run": MagicMock,
        "scores": MagicMock,
        "compare": MagicMock,
        "insights": MagicMock,
        "profiles": MagicMock,
        "settings": MagicMock,
        "help": MagicMock,
        "confirm": MagicMock,
        "goto": MagicMock,
    }
    screen_stack: list = []
    current_screen = None

    @property
    def screen(self):
        """Return the top screen from the stack (matches Textual App.screen)."""
        return self.screen_stack[-1] if self.screen_stack else self.current_screen

    def push_screen(self, screen):
        self.screen_stack.append(screen)
        self.current_screen = screen


@pytest.fixture(scope="session", autouse=True)
def initialize_navigation_manager():
    """Session-scoped autouse fixture to initialize NavigationManager singleton."""
    from ui.navigation import NavigationManager

    mock_app = MockApp()
    Manager = NavigationManager()
    Manager.initialize(mock_app)

    yield Manager

    # Teardown: reset singleton state
    NavigationManager._instance = None
    NavigationManager._app = None


# ============================================================================
# R-00 — shared pilot harness
# ============================================================================
# Plan §8.4/§8.5: behaviour tests drive the REAL UI through `run_test()` instead of
# asserting on `inspect.getsource`. These helpers are that single entry point.

#: Canonical pilot size used across the revamp (plan §8.5).
TEST_SIZE: tuple[int, int] = (120, 32)


def bare_app():
    """A minimal Textual ``App`` with no CSS and no screens.

    ``CSS_PATH = None`` keeps the pilot off ``ui/styles.tcss`` so screen tests measure
    widget behaviour, not theme resolution. Use :func:`wowfactor_app` when the real
    themed app is under test.
    """
    from textual.app import App

    class _BareApp(App):
        CSS_PATH = None

    return _BareApp()


def wowfactor_app(config=None):
    """The real :class:`ui.app.WowFactorTUI` (themed, with the SCREENS registry).

    Pass an explicit ``config`` to keep a test off the developer's real
    ``~/.config/wowfactor`` store.
    """
    from ui.app import WowFactorTUI

    return WowFactorTUI(config=config) if config is not None else WowFactorTUI()


@asynccontextmanager
async def pilot_app(app=None, screen=None, *, size=TEST_SIZE, **run_test_kwargs):
    """Async context manager yielding a running Textual ``Pilot``.

    Args:
        app: App instance to run. Defaults to :func:`bare_app`.
        screen: A ``Screen`` instance **or class** pushed after boot and awaited once,
            so the caller observes a mounted screen rather than a mid-push stack.
        size: Pilot terminal size. Defaults to :data:`TEST_SIZE`.
        **run_test_kwargs: forwarded to ``App.run_test()`` (e.g. ``headless=True``,
            ``notifications=True`` — REQUIRED for tests that assert toasts,
            because ``run_test`` defaults to ``notifications=False``).

    Usage::

        async with pilot_app(ScoresScreen()) as pilot:
            assert pilot.app.screen.query_one("#pagination_info")
    """
    if app is None:
        app = bare_app()

    async with app.run_test(size=size, **run_test_kwargs) as pilot:
        if screen is not None:
            instance = screen() if isinstance(screen, type) else screen
            pilot.app.push_screen(instance)
            await pilot.pause()
        yield pilot


async def pause_until(pilot, predicate, *, timeout_s: float = 5.0):
    """Pause the pilot repeatedly until ``predicate()`` is True.

    R-05 screens load disk data on THREAD workers and deliver via
    ``call_from_thread``; a single ``pilot.pause()`` can observe the queue
    before the worker finished. This helper loops pause + short sleep so
    behaviour tests converge deterministically. Raises ``AssertionError`` on
    timeout (a hung worker is a failure, not a silent pass).
    """
    import asyncio
    import time

    deadline = time.monotonic() + timeout_s
    while not predicate():
        await pilot.pause()
        if time.monotonic() > deadline:
            raise AssertionError(
                "pause_until: predicate never became true within "
                f"{timeout_s}s — the worker did not deliver"
            )
        await asyncio.sleep(0.01)
    return True


@pytest.fixture
def pilot_app_fixture():
    """Expose :func:`pilot_app` to tests that prefer fixture injection."""
    return pilot_app


# ============================================================================
# R-03 — shared result-corpus + navigation fixtures (data-contract chunks)
# ============================================================================
# Plan §8.4/§8.5: behaviour tests for the nested-vs-flat fix drive the REAL
# screens against a REAL on-disk nested corpus. Both core readers must be
# repointed: ``core.benchmark`` (get_scores_for_cpu / get_best_score_per_machine
# / _get_all_valid_scores) and ``core.results`` (load_results / ResultIndex).


NESTED_CORPUS_AMD = "AMD Ryzen 9 5950X 16-Core Processor"
NESTED_CORPUS_INTEL = "Intel Core i9-13900K"
NESTED_CORPUS_APPLE = "Apple M2 Pro"


@pytest.fixture
def nested_results_corpus(tmp_path, monkeypatch):
    """Five nested result files on disk; both core readers point at them.

    Machines (``get_best_score_per_machine`` groups by model+platform):
    AMD/linux runs 900k & 950k ops/s, INTEL/Windows 880k, APPLE/darwin
    990k & 1M — so Best Scores has 3 ranked machines and All Scores has 5
    records with distinct timestamps.
    """
    import json

    import core.benchmark as benchmark
    import core.results as results
    from factories import make_result_dict

    target = tmp_path / "benchmark_results"
    target.mkdir()
    records = [
        make_result_dict(
            processor_model=NESTED_CORPUS_AMD, platform="linux",
            ops_per_second=900_000.0, timestamp="2026-01-01 10:00:00",
            file_path="benchmark_results/results_a.json",
        ),
        make_result_dict(
            processor_model=NESTED_CORPUS_AMD, platform="linux",
            ops_per_second=950_000.0, timestamp="2026-01-02 10:00:00",
            file_path="benchmark_results/results_b.json",
        ),
        make_result_dict(
            processor_model=NESTED_CORPUS_INTEL, platform="Windows",
            ops_per_second=880_000.0, timestamp="2026-01-03 10:00:00",
            file_path="benchmark_results/results_c.json",
        ),
        make_result_dict(
            processor_model=NESTED_CORPUS_APPLE, platform="darwin",
            ops_per_second=990_000.0, timestamp="2026-01-04 10:00:00",
            file_path="benchmark_results/results_d.json",
        ),
        make_result_dict(
            processor_model=NESTED_CORPUS_APPLE, platform="darwin",
            ops_per_second=1_000_000.0, timestamp="2026-01-05 10:00:00",
            file_path="benchmark_results/results_e.json",
        ),
    ]
    for i, record in enumerate(records):
        (target / f"results_{i}.json").write_text(
            json.dumps(record), encoding="utf-8"
        )

    monkeypatch.setattr(benchmark, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark, "_cache", type(benchmark._cache)())
    monkeypatch.setattr(results, "BENCHMARK_DIR", str(target))
    return target

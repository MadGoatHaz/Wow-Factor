#!/usr/bin/env python3
"""Final smoke checks on the real, post-consolidation modules.

CLOSE-OUT F-2 / item 4 — this file used to carry FOUR permanently-dead tests
(``test_imports``, ``test_screen_registration``, ``test_button_id_consistency``,
``test_message_classes``). Every one began with ``pytest.importorskip("wow_fixed")``
and then imported ``wow_fixed`` symbols that no longer exist:

  * ``wow_fixed`` exists NOWHERE in the repo (find-verified), so each test
    skipped forever and the suite reported a permanent "4 skipped" — a coverage
    number that was 4 too high;
  * even if the module existed, the tests imported PRE-REVAMP screen names the
    R-04..R-13 consolidation DELETED (``RunSingleBenchmarkScreen``,
    ``ViewBestScoresScreen``, ``ViewAllScoresScreen``, ``DataLoadComplete``,
    ``DataLoadError`` ...), so they could never pass.

They are deleted rather than repaired: their intent (imports resolve, screens
registered, message classes delivered) is already covered by LIVE tests —
``tests/test_import_hygiene.py``, ``tests/test_reachability.py``,
``tests/test_pilot_harness.py`` and ``tests/test_messages*.py``. The print-based
``run_all_tests()`` runner went with them: it swallowed exceptions per test and
reported "passed" on a ``skip``, which is how four dead tests read as green.

What remains is the two genuinely-live checks this file has always had.
"""

import sys
import os

# Add the current directory to Python path so core/ui imports resolve.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def test_core_functionality():
    """Test that core functions are accessible."""
    from core.benchmark import (
        setup_logging, get_cpu_info, execute_single_benchmark_run,
        _get_all_valid_scores, get_best_score_per_machine, get_scores_for_cpu,
        get_unique_cpu_models, cleanup_invalid_scores, format_large_number
    )
    assert callable(execute_single_benchmark_run)


def test_css_styling():
    """Test that styling tokens are referenced in styles.tcss and supplied
    at runtime by the theme system (ui/theme.py), per PLAN UX-2.

    Since UX-2, styles.tcss must NOT define file-level `$name: value;`
    variables: Textual's parser lets them shadow Theme.variables and
    silently block theme switching. Tokens are referenced as `$name` in
    rules and supplied at runtime by build_themes() (Theme.variables),
    with WowFactorTUI.get_theme_variable_defaults() as fallback pool.
    """
    import os
    import re
    repo_root = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".."
    )
    if os.path.abspath(repo_root) not in sys.path:
        sys.path.insert(0, os.path.abspath(repo_root))
    from ui.theme import THEME_NAMES, build_themes

    tcss_path = os.path.join(repo_root, "ui", "styles.tcss")
    assert os.path.exists(tcss_path), f"styles.tcss not found at {tcss_path}"
    with open(tcss_path, "r") as f:
        content = f.read()

    # Rules reference the runtime-supplied tokens.
    assert "$color-primary" in content, "TCSS rules should reference $color-primary"
    assert "$bg-dark" in content, "TCSS rules should reference $bg-dark"

    # Regression guard: file-level definitions would shadow Theme.variables.
    offenders = [
        line for line in content.splitlines()
        if re.match(r"^\s*\$[\w-]+\s*:", line)
    ]
    assert offenders == [], f"TCSS must not define variables at file level: {offenders}"

    # Runtime supply: every registered theme provides the token variables.
    themes = build_themes()
    assert set(themes) == set(THEME_NAMES), f"unexpected theme registry: {set(themes)}"
    for name, theme in themes.items():
        for token in ("color-primary", "bg-dark"):
            assert token in theme.variables, (
                f"theme '{name}' must supply runtime token '{token}'"
            )
        assert theme.variables["color-primary"], f"theme '{name}' token empty"

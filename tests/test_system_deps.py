"""Tests for core/system_deps.py — GameMode availability as a FACT.

FIX-D07 (LAUNCHER, HIGH — security/UX). This file used to have 20 tests, and
TEN of them pinned the defect that has now been deleted:

    test_detects_apt_package_manager      test_install_success_path
    test_detects_pacman_package_manager   test_install_failure_calledprocesserror
    test_detects_dnf_package_manager      test_user_declines_install
    test_detects_zypper_package_manager   test_non_interactive_eoferror_handled
    test_no_package_manager_detected      test_prints_missing_dependency_banner
    test_priority_order_apt_before_pacman test_install_generic_exception_handled

Those tests asserted that the launcher discovers a package manager, prints a
``MISSING DEPENDENCY`` banner to stdout, prompts on stdin, and — when the user
answers ``y`` — runs ``subprocess.check_call(['sudo', 'apt', 'install',
'gamemode'])``. They are DELETED, not repaired: they describe behaviour the
task requires to stop existing, and repairing them would mean re-implementing
the sudo install to keep them green. That is the "tests enshrine dead code"
anti-pattern in its most expensive form — the suite would go red on the fix.

What remains is the contract that replaced it: GameMode availability is ONE
string, resolved by ONE pure function, read by the launcher AND by
``Settings -> DATA`` so the two cannot disagree (they used to: the launcher
shouted about a missing dependency while the screen calmly said
"not installed (optional)").

Every test here is DISCRIMINATING — each fails against the pre-fix source.
Runtime evidence: work/scratch/launcher_deps/probe_d07_d32_before.log (8 FAIL)
and probe_d07_d32_after.log (28 PASS / 0 FAIL).
"""

from __future__ import annotations

import io
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from core.system_deps import (
    STATUS_AVAILABLE,
    STATUS_MISSING,
    STATUS_NA,
    check_gamemode,
    gamemode_status,
)

SOURCE = Path(__file__).resolve().parent.parent / "core" / "system_deps.py"


class TestGamemodeStatus(unittest.TestCase):
    """The single non-interactive fact resolver."""

    @patch('platform.system', return_value='Darwin')
    def test_non_linux_is_na(self, mock_system):
        self.assertEqual(gamemode_status(), STATUS_NA)

    @patch('platform.system', return_value='Windows')
    def test_windows_is_na(self, mock_system):
        self.assertEqual(gamemode_status(), STATUS_NA)

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which', return_value='/usr/bin/gamemoded')
    def test_gamemoded_present_is_available(self, mock_which, mock_system):
        self.assertEqual(gamemode_status(), STATUS_AVAILABLE)

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which', return_value=None)
    def test_gamemoded_absent_is_optional(self, mock_which, mock_system):
        """The exact string Settings -> DATA has always rendered (R-16)."""
        self.assertEqual(gamemode_status(), STATUS_MISSING)
        self.assertEqual(STATUS_MISSING, "not installed (optional)")

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which')
    def test_only_gamemoded_is_ever_looked_up(self, mock_which, mock_system):
        """No package-manager discovery survives — it fed the sudo install."""
        mock_which.return_value = None
        gamemode_status()
        self.assertEqual([c.args[0] for c in mock_which.call_args_list],
                         ['gamemoded'])

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which', return_value=None)
    def test_the_status_is_logged_not_printed(self, mock_which, mock_system):
        """The launch path writes to the log, never to the user's terminal."""
        captured = io.StringIO()
        with patch('core.system_deps.logger.info') as mock_info:
            with redirect_stdout(captured):
                status = check_gamemode()
        self.assertEqual(status, STATUS_MISSING)
        mock_info.assert_called_once()
        self.assertIn("GameMode", mock_info.call_args.args[0])
        self.assertEqual(captured.getvalue(), "")

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which', return_value='/usr/bin/gamemoded')
    def test_check_gamemode_returns_the_status(self, mock_which, mock_system):
        with patch('core.system_deps.logger.info'):
            self.assertEqual(check_gamemode(), STATUS_AVAILABLE)


class TestLauncherPathIsInert(unittest.TestCase):
    """D-07: nothing in the launch path may touch the system or the terminal."""

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which', return_value=None)
    def test_no_prompt_no_install_no_stdout_no_sleep(self, mock_which,
                                                     mock_system):
        """The pre-fix behaviour, asserted absent at runtime.

        Pre-fix this raised ``AssertionError: input() called at launch`` and
        then slept two seconds; the banner went to stdout.
        """
        import core.system_deps as sd

        def _no_subprocess(*a, **k):
            raise AssertionError(f"subprocess spawned at launch: {a}")

        captured = io.StringIO()
        started = time.monotonic()
        with patch('builtins.input',
                   side_effect=AssertionError("input() at launch")), \
             patch.object(sd, 'subprocess',
                          __import__('unittest.mock', fromlist=['MagicMock']
                                       ).MagicMock(check_call=_no_subprocess,
                                                   run=_no_subprocess),
                          create=True), \
             patch('time.sleep',
                   side_effect=AssertionError("sleep() at launch")), \
             redirect_stdout(captured):
            status = check_gamemode()
        elapsed = time.monotonic() - started
        self.assertEqual(captured.getvalue(), "")
        self.assertLess(elapsed, 0.5,
                        f"the launch blocked for {elapsed:.2f}s")
        self.assertEqual(status, STATUS_MISSING)

    def test_module_source_has_no_install_surface(self):
        """AST, not grep: the docstring legitimately NAMES the deleted defect."""
        import ast

        tree = ast.parse(SOURCE.read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
                body = getattr(node, "body", None)
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    node.body = body[1:]

        calls = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else getattr(func, "attr", ""))
                calls.append(name)
        for forbidden in ("input", "print"):
            self.assertNotIn(forbidden, calls,
                             f"{forbidden}() is callable from the launch path")
        self.assertNotIn("sleep", calls)

        literals = [n.value for n in ast.walk(tree)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertFalse([s for s in literals if "sudo" in s.lower()],
                         "a sudo install command survived in executable code")
        self.assertFalse(
            [n for n in ast.walk(tree)
             if isinstance(n, ast.Attribute)
             and n.attr in ("check_call", "run", "Popen", "call")],
            "the module still reaches subprocess")


class TestSettingsAgreesWithTheLauncher(unittest.TestCase):
    """D-07's contradiction: two surfaces, two truths about one fact."""

    def test_settings_reads_the_same_function(self):
        from ui.screens import settings as settings_mod

        self.assertTrue(hasattr(settings_mod, "gamemode_status"))
        self.assertIs(settings_mod.gamemode_status, gamemode_status)

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which', return_value=None)
    def test_settings_still_renders_the_honest_string(self, mock_which,
                                                      mock_system):
        from ui.screens.settings import _gamemode_status

        self.assertEqual(_gamemode_status(), STATUS_MISSING)

    @patch('platform.system', return_value='Linux')
    @patch('shutil.which', return_value='/usr/bin/gamemoded')
    def test_settings_renders_available_when_present(self, mock_which,
                                                     mock_system):
        from ui.screens.settings import _gamemode_status

        self.assertEqual(_gamemode_status(), STATUS_AVAILABLE)


if __name__ == '__main__':
    unittest.main()

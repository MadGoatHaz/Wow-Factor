"""R-15 — the honesty gap (plan §7.1, audit HONESTY GAP).

``core/schema.py::VALID_ALGORITHMS`` declares 22 algorithms but
``core/benchmark.py`` implements exactly ONE workload (``_cpu_workload``:
mixed float/int/bit arithmetic). The resolution is DISCLOSURE, not
implementation (plan §10: "the honesty gap is resolved by disclosure,
R-15, not by implementation"):

1. no algorithm selector, anywhere — an AST scan of every ``ui/`` module
   proves no ``Select``/``RadioSet``/``Input``/``RadioButton`` carries an
   id/label/placeholder/option string matching a schema algorithm name;
2. ``core/capabilities.py`` is the single source of truth: the rendered
   ``capability_summary()`` matches ``IMPLEMENTED_WORKLOADS`` and can never
   drift from the constants;
3. the Settings screen renders the summary VERBATIM in its DATA section —
   the app states plainly what it can run, with no marketing copy about
   "22 algorithms".
"""

from __future__ import annotations

import ast
from pathlib import Path

from core.capabilities import (
    IMPLEMENTED_WORKLOADS,
    SCHEMA_ALGORITHMS,
    capability_summary,
)
from core.schema import VALID_ALGORITHMS

UI_DIR = Path(__file__).resolve().parents[1] / "ui"

#: Widgets that could offer a workload choice. RadioButton is included: it
#: is the selectable child of a RadioSet.
_SELECTOR_WIDGETS = frozenset({"Select", "RadioSet", "Input", "RadioButton"})

#: Keyword args carrying user-visible text on those widgets.
_TEXT_KEYWORDS = frozenset({"id", "label", "placeholder", "value"})


def _selector_user_texts(tree: ast.AST):
    """Yield ``(node, widget_name, text)`` for user-visible selector text.

    Covers positional label args (``RadioButton("FFT")``), the keyword
    strings (``id=``, ``label=``, ``placeholder=``, ``value=``), and every
    nested string inside a ``Select([...])`` options list — an option whose
    value is an algorithm name would be a selector by the back door.
    """
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else (
            func.attr if isinstance(func, ast.Attribute) else None
        )
        if name not in _SELECTOR_WIDGETS:
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                yield node, name, arg.value
            elif isinstance(arg, (ast.List, ast.Tuple, ast.Set)):
                for inner in ast.walk(arg):
                    if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                        yield node, name, inner.value
        for kw in node.keywords:
            if (
                kw.arg in _TEXT_KEYWORDS
                and isinstance(kw.value, ast.Constant)
                and isinstance(kw.value.value, str)
            ):
                yield node, name, kw.value.value


class TestNoAlgorithmSelector:
    """Plan §7.1 rule 1: the UI must not render a workload choice."""

    def test_no_ui_widget_text_matches_a_schema_algorithm(self):
        algorithms = sorted(VALID_ALGORITHMS)
        offenders: list[str] = []
        for py_file in sorted(UI_DIR.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"),
                             filename=str(py_file))
            for node, widget, text in _selector_user_texts(tree):
                lowered = text.lower()
                for algo in algorithms:
                    if algo in lowered:
                        offenders.append(
                            f"{py_file.name}:{node.lineno} {widget} text "
                            f"{text!r} contains algorithm {algo!r}"
                        )
        assert not offenders, (
            "UI advertises an algorithm choice the engine cannot run "
            "(plan §7.1):\n" + "\n".join(offenders)
        )

    def test_the_one_implemented_workload_is_disclosed(self):
        """Plan §7.1 rule 2: capabilities.py names the real workload."""
        assert IMPLEMENTED_WORKLOADS == ("mixed-arithmetic",)
        assert SCHEMA_ALGORITHMS == frozenset(VALID_ALGORITHMS)
        # The schema vocabulary is validation-only, never a capability:
        # the implemented set must be a strict, tiny subset of it.
        assert set(IMPLEMENTED_WORKLOADS) & set(SCHEMA_ALGORITHMS) == set()


class TestCapabilitySummary:
    """Plan §7.1 rules 2-3: the summary is derived and rendered verbatim."""

    def test_summary_matches_the_constants(self):
        summary = capability_summary()
        for workload in IMPLEMENTED_WORKLOADS:
            assert workload in summary
        assert f"{len(IMPLEMENTED_WORKLOADS)} of {len(SCHEMA_ALGORITHMS)}" in summary

    def test_summary_pins_the_current_honest_statement(self):
        """The plan's done criterion, verbatim.

        If the schema vocabulary or the implemented set changes, this fails
        on purpose: the honest statement must be re-confirmed, not drifted.
        """
        assert capability_summary() == (
            "Engine: mixed-arithmetic (float/int/bit). "
            "1 of 22 schema algorithms implemented."
        )

    async def test_settings_renders_the_summary_verbatim(self, tmp_path):
        """Plan §7.1 rule 3: Settings → DATA shows capability_summary()."""
        from textual.widgets import Static

        from conftest import pilot_app, wowfactor_app
        from core.config import ConfigManager
        from ui.screens.settings import SettingsScreen

        app = wowfactor_app(config=ConfigManager(config_dir=str(tmp_path / "cfg")))
        async with pilot_app(app=app, screen=SettingsScreen()) as pilot:
            screen = pilot.app.screen
            await pilot.pause()
            capability = str(
                screen.query_one("#capability_display", Static).content
            )
            assert capability == capability_summary()
            gamemode = str(screen.query_one("#gamemode_display", Static).content)
            assert gamemode.startswith("GameMode: ")
            assert not gamemode.endswith("GameMode: ")
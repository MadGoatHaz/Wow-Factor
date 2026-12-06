"""R-00 — screen reachability enforcement (constraint C6).

Plan references: ``work/plans/UI_REVAMP.md`` §3.2 (registration rule C6), §9 (R-00,
R-06, R-07), and the audit's SCREENS / C6 findings.

C6: *every screen must appear in ``App.SCREENS`` **and** be reachable from
``menu``. A screen that is registered but unreachable joins the
``clear_invalid_result`` pile and is a build failure.*

WHY THIS IS AN AST TEST, NOT A TEXT GREP
----------------------------------------
Reachability cannot be observed at runtime without driving every button on every
screen, and a ``grep`` for a screen name would match comments, strings, and
unrelated identifiers. This test parses ``ui/**/*.py`` into an AST and follows the
actual navigation call sites:

* ``navigate_to("<name>")`` / ``push_screen("<name>")`` / ``switch_screen(...)``
  with a string-literal target → that registry key;
* ``push_screen(SomeScreenClass(...))`` → the class, mapped back to its registry key;
* the *owning* class of each call site becomes the graph edge's source.

The graph is then BFS'd from the app's entry point (``main_menu``, pushed by
``WowFactorTUI.on_mount``).

KNOWN-UNREACHABLE BASELINE
--------------------------
``clear_invalid_result`` is registered but nothing navigates to it (audit:
*"UNREACHABLE — nothing navigates to 'clear_invalid_result'"*). The plan kills it
in **R-06**; until then it is enumerated here rather than hidden. When R-06 lands,
this baseline empties and the test gets stronger for free.

``ExportMenuScreen`` is a ``Screen`` subclass that is **not in ``SCREENS`` at all**
— it is pushed directly from ``ViewBestScoresScreen``. The plan kills it in R-07.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from textual.screen import Screen

PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: Call names that move the screen stack.
NAVIGATION_CALLS = frozenset(
    {
        "navigate_to",
        "push_screen",
        "switch_screen",
        "replace_screen",
        "push_screen_override",
        "pop_screen",
    }
)

#: The app's entry point. ``WowFactorTUI.on_mount`` pushes this.
ENTRY_POINT = "main_menu"

#: Registered screens that nothing navigates to. R-06 empties this list.
KNOWN_UNREACHABLE: frozenset[str] = frozenset({"clear_invalid_result"})

#: ``Screen`` subclasses that are deliberately not in ``App.SCREENS``. R-07 empties this.
KNOWN_UNREGISTERED: frozenset[str] = frozenset({"ExportMenuScreen"})


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------


def _registry() -> dict[str, type]:
    from ui.app import WowFactorTUI

    return dict(WowFactorTUI.SCREENS)


def _ui_sources() -> list[Path]:
    return [
        p
        for p in sorted((PROJECT_ROOT / "ui").rglob("*.py"))
        if "__pycache__" not in p.parts
    ]


# ---------------------------------------------------------------------------
# AST navigation graph
# ---------------------------------------------------------------------------


def _target_of(call: ast.Call) -> str | None:
    """Resolve a navigation call's target to a registry key or class name."""
    if not call.args:
        return None
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    if isinstance(first, ast.Call):
        fn = first.func
        if isinstance(fn, ast.Attribute):
            return fn.attr
        if isinstance(fn, ast.Name):
            return fn.id
    return None


def _call_name(call: ast.Call) -> str | None:
    fn = call.func
    if isinstance(fn, ast.Attribute):
        return fn.attr
    if isinstance(fn, ast.Name):
        return fn.id
    return None


def _navigation_edges() -> dict[str, set[str]]:
    """Map owning-screen → set of navigation targets, from real call sites."""
    edges: dict[str, set[str]] = {}

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self._stack: list[str] = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self._stack.append(node.name)
            self.generic_visit(node)
            self._stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            if _call_name(node) in NAVIGATION_CALLS:
                target = _target_of(node)
                if target:
                    owner = self._stack[-1] if self._stack else "<module>"
                    edges.setdefault(owner, set()).add(target)
            self.generic_visit(node)

    for path in _ui_sources():
        _Visitor().visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return edges


def _reachable(registry: dict[str, type], edges: dict[str, set[str]]) -> set[str]:
    """BFS from the entry point over class-name → registry-key normalised edges."""
    cls_to_key = {cls.__name__: key for key, cls in registry.items()}

    def normalise(target: str) -> str | None:
        if target in registry:
            return target
        return cls_to_key.get(target)

    seen: set[str] = set()
    queue = [ENTRY_POINT]
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        for owner, targets in edges.items():
            owner_key = normalise(owner)
            if owner_key != current:
                continue
            for target in targets:
                key = normalise(target)
                if key and key not in seen:
                    queue.append(key)
    return seen


def _normalised_edges(registry: dict[str, type]) -> dict[str, set[str]]:
    """``edges`` re-keyed from owning *class name* to owning *registry key*.

    Call sites are attributed to the class that contains them (``MainMenuScreen``),
    while the registry and the reachability BFS speak registry keys
    (``main_menu``). Non-screen owners (``WowFactorTUI``, ``NavigationManager``)
    are dropped — they are not screens and cannot be navigated *to*.
    """
    cls_to_key = {cls.__name__: key for key, cls in registry.items()}
    out: dict[str, set[str]] = {}
    for owner, targets in _navigation_edges().items():
        owner_key = cls_to_key.get(owner)
        if owner_key is None:
            continue
        out.setdefault(owner_key, set()).update(targets)
    return out


def _abstract_screen_bases(registry: dict[str, type]) -> set[str]:
    """``Screen`` subclasses that only exist as bases of registered screens.

    ``BaseScreen`` is a template, not a navigable screen. Deriving the exclusion
    from the registry keeps this honest: anything that is a transitive base of a
    registered screen is structural, and anything that is not must be reported.
    """
    bases: set[str] = set()

    def _walk(cls: type) -> None:
        for base in cls.__mro__[1:]:
            if base is Screen or base is object:
                continue
            if base.__name__ not in bases:
                bases.add(base.__name__)
                _walk(base)

    for cls in registry.values():
        _walk(cls)
    return bases


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


class TestRegistryWellFormed:
    def test_every_registered_value_is_a_screen(self):
        registry = _registry()
        assert registry, "App.SCREENS is empty"
        for key, cls in registry.items():
            assert isinstance(key, str) and key, f"bad registry key {key!r}"
            assert inspect.isclass(cls), f"{key} maps to {cls!r}, not a class"
            assert issubclass(cls, Screen), f"{key} maps to {cls.__name__}, which is not a Screen"

    def test_registry_keys_are_unique_and_snake_case(self):
        registry = _registry()
        assert len(registry) == len(set(registry)), "duplicate registry keys"
        for key in registry:
            assert key == key.lower(), f"registry key {key!r} is not lower-case"

    def test_entry_point_is_registered(self):
        assert ENTRY_POINT in _registry(), (
            f"{ENTRY_POINT!r} is not in App.SCREENS — the app has no entry point"
        )

    def test_app_pushes_entry_point_on_mount(self):
        """``WowFactorTUI.on_mount`` must actually push the entry screen."""
        source = (PROJECT_ROOT / "ui" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        pushed = {
            n.args[0].value
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and _call_name(n) == "push_screen"
            and n.args
            and isinstance(n.args[0], ast.Constant)
        }
        assert ENTRY_POINT in pushed, (
            f"ui/app.py never pushes {ENTRY_POINT!r}; the app would boot to an empty stack"
        )


class TestReachability:
    def test_navigation_graph_is_non_trivial(self):
        registry = _registry()
        edges = _normalised_edges(registry)
        assert ENTRY_POINT in edges, (
            "no navigation call sites attributed to the entry screen — the AST walk is broken"
        )
        assert len(edges[ENTRY_POINT]) >= 5, (
            f"main menu only reaches {sorted(edges[ENTRY_POINT])}; the walk is under-reporting"
        )

    def test_unreachable_screens_match_known_baseline(self):
        """R-00 done criterion: the unreachable pile is enumerated, not hidden."""
        registry = _registry()
        reachable = _reachable(registry, _navigation_edges())
        unreachable = set(registry) - reachable
        assert unreachable == set(KNOWN_UNREACHABLE), (
            "the set of registered-but-unreachable screens changed.\n"
            f"  found:      {sorted(unreachable)}\n"
            f"  baseline:   {sorted(KNOWN_UNREACHABLE)}\n"
            "If a screen became unreachable, that is a C6 build failure — fix the "
            "navigation. If KNOWN_UNREACHABLE shrank (R-06 deleted a dead screen), "
            "update the baseline in this file."
        )

    def test_no_new_unreachable_screens(self):
        """Ratchet: a *newly* unreachable screen always fails, even if the baseline moved."""
        registry = _registry()
        unreachable = set(registry) - _reachable(registry, _navigation_edges())
        assert unreachable <= set(KNOWN_UNREACHABLE), (
            f"newly unreachable screen(s): {sorted(unreachable - set(KNOWN_UNREACHABLE))}"
        )

    def test_known_unreachable_entries_still_exist(self):
        """Guard against the baseline drifting out of sync with the registry."""
        registry = _registry()
        stale = set(KNOWN_UNREACHABLE) - set(registry)
        assert not stale, (
            f"KNOWN_UNREACHABLE lists {sorted(stale)} which are no longer in App.SCREENS"
        )

    def test_entry_screen_reaches_the_documented_set(self):
        """Pins exactly which screens the main menu links to, so a lost button fails."""
        registry = _registry()
        edges = _normalised_edges(registry)
        cls_to_key = {cls.__name__: key for key, cls in registry.items()}
        direct = {cls_to_key.get(t, t) for t in edges.get(ENTRY_POINT, set())}
        assert direct == {
            "run_single_benchmark",
            "run_batch_benchmark",
            "view_best_scores",
            "view_all_scores",
            "compare_cpu",
            "analytics",
            "trends_chart",
            "clear_invalid_confirm",
            "profile_selection",
        }, f"main menu links changed: {sorted(direct)}"


class TestUnregisteredScreens:
    def test_screen_subclasses_outside_the_registry(self):
        """``Screen`` subclasses that are not in ``App.SCREENS`` are enumerated."""
        registry = _registry()
        registered = {cls.__name__ for cls in registry.values()}
        structural = _abstract_screen_bases(registry)

        found: set[str] = set()
        for path in _ui_sources():
            mod_name = ".".join(path.relative_to(PROJECT_ROOT).with_suffix("").parts)
            if mod_name.endswith(".__init__"):
                continue
            import importlib

            try:
                module = importlib.import_module(mod_name)
            except Exception:  # pragma: no cover - surfaced by test_import_hygiene
                continue
            for name, obj in vars(module).items():
                if (
                    inspect.isclass(obj)
                    and issubclass(obj, Screen)
                    and obj is not Screen
                    and obj.__module__ == mod_name
                    and name not in registered
                    and name not in structural
                ):
                    found.add(name)

        assert found == set(KNOWN_UNREGISTERED), (
            "the set of unregistered Screen subclasses changed.\n"
            f"  found:    {sorted(found)}\n"
            f"  baseline: {sorted(KNOWN_UNREGISTERED)}\n"
            "R-07 deletes ExportMenuScreen; update this baseline when that lands."
        )

    def test_export_menu_screen_is_pushed_directly(self):
        """Documents *how* the unregistered screen is reached (audit: 'pushed directly')."""
        edges = _navigation_edges()
        pushed = {t for targets in edges.values() for t in targets}
        assert "ExportMenuScreen" in pushed, (
            "ExportMenuScreen is no longer pushed from anywhere — if it was deleted, "
            "remove it from KNOWN_UNREGISTERED"
        )
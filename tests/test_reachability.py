"""C6 reachability — every registered screen is reachable from the menu (plan §3.3, §8.3).

AST-based: it discovers ``navigation.navigate_to(...)`` / ``push_screen(...)``
call sites under ``ui/`` and proves the screen graph starting from the app's
entry point reaches every entry of ``WowFactorTUI.SCREENS``.

R-04..R-13 (plan §3.1/§3.2): the baselines are now EMPTY —
  * ``clear_invalid_result`` died with R-06 (the result screen is deleted;
    cleanup reports through ``app.notify`` on the calling screen);
  * ``export_menu`` was never registered (C6) and is deleted with R-07 —
    export runs through ``core.exporters.export_results`` from the scores
    screen;
  * the consolidated registry (8 screens + 2 modals) is fully reachable:
    the menu links run/scores/compare/insights/profiles/settings/help, and
    ``confirm`` is pushed from the menu (quit), settings (clear invalid),
    and profiles (delete); ``goto`` is pushed from scores.

A future screen that is pushed but not linked from the menu FAILS the
baseline test instead of silently joining a growing ignore list.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

UI_DIR = Path(__file__).resolve().parents[1] / "ui"

#: The app's entry screen (WowFactorTUI.on_mount pushes this).
ENTRY_POINT = "main_menu"

#: R-04..R-13: empty. Both former entries are deleted, not ignored.
KNOWN_UNREACHABLE: frozenset[str] = frozenset()

#: Screens referenced by push/navigate call sites but absent from the
#: registry. R-07 deleted ExportMenuScreen, so this is empty again.
KNOWN_UNREGISTERED: frozenset[str] = frozenset()


def _registry() -> dict[str, type]:
    from ui.app import WowFactorTUI

    return dict(WowFactorTUI.SCREENS)


def _class_to_key(registry: dict[str, type]) -> dict[str, str]:
    """Map screen class names to their registry keys."""
    return {cls.__name__: key for key, cls in registry.items()}


def _abstract_screen_bases() -> set[str]:
    """Class names that are structural bases, not registrable screens."""
    from ui.screens.base_screen import BaseScreen, ScreenWithServices

    names = {"BaseScreen", "ScreenWithServices", "Screen", "ModalScreen"}
    for base in (BaseScreen, ScreenWithServices):
        for klass in getattr(base, "__mro__", [base]):
            names.add(klass.__name__)
    return names


def _call_name(node: ast.Call) -> str | None:
    """'navigate_to' / 'push_screen' for a call node, else None."""
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr in {
        "navigate_to",
        "push_screen",
    }:
        return func.attr
    return None


def _target_of(node: ast.Call) -> str | None:
    """The first argument's class name (screen being pushed/navigated to)."""
    if not node.args:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.Call):
        fn = arg.func
        if isinstance(fn, ast.Name):
            return fn.id
        if isinstance(fn, ast.Attribute):
            return fn.attr
    if isinstance(arg, ast.Name):
        return arg.id
    return None


def _navigation_edges() -> dict[str, set[str]]:
    """owner class name -> set of navigation targets (class or registry key)."""
    edges: dict[str, set[str]] = {}
    for path in sorted(UI_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        # Attribute every call site to its enclosing CLASS (falls back to
        # <module> for module-level code, which is not a screen edge).
        for klass in (
            n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
        ):
            for node in ast.walk(klass):
                if isinstance(node, ast.Call) and _call_name(node):
                    target = _target_of(node)
                    if target:
                        edges.setdefault(klass.name, set()).add(target)
    return edges


def _normalised_edges(
    edges: dict[str, set[str]], cls_to_key: dict[str, str]
) -> dict[str, set[str]]:
    """Class names -> registry keys; drops non-screen owners/targets.

    A target is EITHER a screen class name (``push_screen(ConfirmModal())``)
    OR a registry key string (``navigate_to("run")``) — both forms appear in
    the codebase, so both must normalise to a registry key.
    """
    registry_keys = set(cls_to_key.values())
    out: dict[str, set[str]] = {}
    for owner, targets in edges.items():
        if owner not in cls_to_key:
            continue  # structural base or non-screen helper class
        # Owners normalise to their REGISTRY KEY (the graph is keyed by
        # registry key on both sides — BFS starts from ENTRY_POINT).
        bucket = out.setdefault(cls_to_key[owner], set())
        for target in targets:
            if target in cls_to_key:
                bucket.add(cls_to_key[target])
            elif target in registry_keys:
                bucket.add(target)
    return out


def _reachable_from(
    start: str, graph: dict[str, set[str]], registry: dict[str, type]
) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen or node not in registry:
            continue
        seen.add(node)
        stack.extend(graph.get(node, set()))
    return seen


class TestReachability:
    def test_no_screen_is_unreachable(self):
        """THE C6 GUARD: menu-reachable closure == the whole registry."""
        registry = _registry()
        cls_to_key = _class_to_key(registry)
        assert ENTRY_POINT in registry
        graph = _normalised_edges(_navigation_edges(), cls_to_key)
        reachable = _reachable_from(ENTRY_POINT, graph, registry)
        unreachable = set(registry) - reachable
        assert not unreachable, (
            f"screens not reachable from '{ENTRY_POINT}': {sorted(unreachable)}"
        )

    def test_unreachable_screens_match_known_baseline(self):
        """The known-unreachable baseline is exactly the allowed remainder."""
        registry = _registry()
        cls_to_key = _class_to_key(registry)
        graph = _normalised_edges(_navigation_edges(), cls_to_key)
        unreachable = set(registry) - _reachable_from(
            ENTRY_POINT, graph, registry
        )
        assert unreachable == KNOWN_UNREACHABLE, (
            f"unreachable set drifted from the baseline: {sorted(unreachable)} "
            f"vs {sorted(KNOWN_UNREACHABLE)}"
        )

    def test_entry_screen_reaches_the_documented_set(self):
        """Positive control: the menu's documented navigation targets."""
        registry = _registry()
        cls_to_key = _class_to_key(registry)
        graph = _normalised_edges(_navigation_edges(), cls_to_key)
        reachable = _reachable_from(ENTRY_POINT, graph, registry)
        # Every non-modal registered screen must be a menu target, plus the
        # confirm modal the menu pushes on quit-confirm (R-06/R-12 moved
        # Clear Invalid Scores under settings, but the menu's quit-confirm
        # still pushes ConfirmModal).
        expected = {
            "run", "scores", "compare", "insights", "profiles", "settings",
            "help", "confirm",
        }
        assert expected <= reachable, (
            f"menu lost navigation targets: {sorted(expected - reachable)}"
        )

    def test_known_unreachable_entries_still_exist(self):
        """Guard the guard: the baseline must name real registry entries."""
        registry = _registry()
        stale = KNOWN_UNREACHABLE - set(registry)
        assert not stale, (
            f"baseline names screens that no longer exist: {sorted(stale)}"
        )


class TestUnregisteredScreens:
    """Screens pushed/navigated to from code but missing from the registry."""

    def _unregistered_targets(self) -> set[str]:
        registry = _registry()
        cls_to_key = _class_to_key(registry)
        edges = _navigation_edges()
        targets: set[str] = set()
        for owner, tset in edges.items():
            if owner not in cls_to_key:
                continue
            for target in tset:
                if target not in cls_to_key and target not in registry:
                    targets.add(target)
        return targets

    def test_screen_subclasses_outside_the_registry(self):
        """Every concrete Screen subclass under ui/ is registered.

        Catches the ExportMenuScreen pattern (C6) structurally: a screen
        class that exists but is not in ``SCREENS`` can never be navigated
        to through the registry.
        """
        from textual.screen import ModalScreen, Screen

        abstract = _abstract_screen_bases()
        registry = _registry()
        registered_classes = {cls.__name__ for cls in registry.values()}

        unregistered: set[str] = set()
        for path in sorted(UI_DIR.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for klass in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
                if klass.name in abstract or klass.name in registered_classes:
                    continue
                bases = {
                    b.id for b in klass.bases if isinstance(b, ast.Name)
                } | {
                    b.attr for b in klass.bases if isinstance(b, ast.Attribute)
                }
                # Direct Screen/ModalScreen subclasses AND BaseScreen/
                # ScreenWithServices subclasses are both screen candidates;
                # the name-based `abstract` exclusion above keeps the
                # structural bases themselves out.
                if bases & {"Screen", "ModalScreen", "BaseScreen",
                            "ScreenWithServices"}:
                    unregistered.add(f"{path.name}:{klass.name}")
        assert not unregistered, (
            "Screen subclasses not in the SCREENS registry (C6): "
            f"{sorted(unregistered)}"
        )

    def test_no_navigation_target_is_unregistered(self):
        """navigate_to/push_screen targets resolve to registry entries."""
        unknown = self._unregistered_targets() - KNOWN_UNREGISTERED
        assert not unknown, (
            f"navigation targets missing from SCREENS: {sorted(unknown)}"
        )
"""R-00 / R-01 — import and annotation hygiene enforcement.

Plan references: ``work/plans/UI_REVAMP.md`` §9 (R-00, R-01), §8.4
(``test_import_hygiene.py``), and the audit's C7 / V2 finding.

WHY THIS FILE EXISTS
--------------------
``ui/screens/views/navigation.py`` annotated ``def compose(self) -> ComposeResult:``
without ever importing ``ComposeResult`` and without ``from __future__ import
annotations``. On CPython < 3.14 a return annotation is evaluated **eagerly at def
time**, so importing the module raised ``NameError`` and the app could not start.
``pyproject.toml`` declares ``requires-python = ">=3.12"`` and ``wowfactor.py``
gates on ``>=3.12``, so this was a shipped defect — it only survived because the
development venv happens to run CPython 3.14 (PEP 649 defers annotation
evaluation).

Two independent checks are enforced here, because they catch different things:

1. **Runtime check** — ``typing.get_type_hints()`` on every ``Screen.compose``.
   This is the plan's literal R-01 done-criterion. It works on *any* Python
   version: ``get_type_hints`` forces evaluation of the annotation even on 3.14,
   where the eager-evaluation hazard is otherwise invisible.

2. **Static AST check** — every annotation name referenced at module or class
   scope must be bound in the module's globals (or be a builtin, or be imported
   under ``if TYPE_CHECKING:``). This is the repo-wide guarantee: it catches the
   *eager* class of bug on 3.14 too, where importing the module succeeds and
   nothing else would ever notice. String (forward-reference) annotations are
   re-parsed so ``config: "ConfigManager | None"`` is not smuggled past the check.

Scope note: ``tests/`` and ``work/`` are excluded. ``work/`` holds scratch tooling,
and test modules legitimately annotate against mocks.
"""

from __future__ import annotations

import ast
import builtins
import importlib
import inspect
import typing
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: Shipped Python surface. Everything a user's install actually imports.
SCAN_ROOTS = ("ui", "core")

#: Extra shipped entry points outside the packages.
SCAN_FILES = ("wowfactor.py",)

BUILTIN_NAMES = frozenset(dir(builtins)) | {
    "__name__",
    "__file__",
    "__doc__",
    "__package__",
    "__spec__",
    "None",
}

# Names that are legal in an annotation but are not imported at module scope.
# Deliberately empty: anything added here must be justified in the PR description.
ALLOWED_UNBOUND: frozenset[str] = frozenset()


# ---------------------------------------------------------------------------
# discovery
# ---------------------------------------------------------------------------


def _iter_source_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        base = PROJECT_ROOT / root
        if base.is_dir():
            files.extend(
                p for p in sorted(base.rglob("*.py")) if "__pycache__" not in p.parts
            )
    for name in SCAN_FILES:
        p = PROJECT_ROOT / name
        if p.is_file():
            files.append(p)
    return files


def _module_names() -> list[str]:
    out = []
    for root in SCAN_ROOTS:
        base = PROJECT_ROOT / root
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if "__pycache__" in p.parts or p.name == "__init__.py":
                continue
            out.append(".".join(p.relative_to(PROJECT_ROOT).with_suffix("").parts))
    return out


def _screen_classes() -> list[tuple[str, type]]:
    """Every ``textual.screen.Screen`` subclass defined in ``ui/``."""
    from textual.screen import Screen

    found: dict[str, type] = {}
    for mod_name in _module_names():
        if not mod_name.startswith("ui."):
            continue
        try:
            mod = importlib.import_module(mod_name)
        except Exception:  # pragma: no cover - surfaced by the import test below
            continue
        for name, obj in vars(mod).items():
            if (
                inspect.isclass(obj)
                and issubclass(obj, Screen)
                and obj is not Screen
                and obj.__module__ == mod_name
            ):
                found[obj.__qualname__] = obj
    return sorted(found.items(), key=lambda kv: kv[0])


# ---------------------------------------------------------------------------
# static annotation analysis
# ---------------------------------------------------------------------------


def _bound_names(tree: ast.Module) -> set[str]:
    """Names resolvable from module globals at annotation-evaluation time.

    Includes ``if TYPE_CHECKING:`` imports — a guarded forward reference is the
    correct, idiomatic way to annotate against a type that would otherwise create
    an import cycle, and must not be reported as a hazard.
    """
    names: set[str] = set()

    def _bind(body: list[ast.stmt]) -> None:
        for node in body:
            if isinstance(node, ast.Import):
                for a in node.names:
                    names.add(a.asname or a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    names.add("*" if a.name == "*" else (a.asname or a.name))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name):
                            names.add(n.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
            elif isinstance(node, (ast.If, ast.Try)):
                _bind(getattr(node, "body", []) or [])
                _bind(getattr(node, "orelse", []) or [])
                for handler in getattr(node, "handlers", None) or []:
                    _bind(handler.body)
                _bind(getattr(node, "finalbody", []) or [])

    _bind(tree.body)
    return names


def _annotation_exprs(node: ast.AST):
    """Yield ``(label, expr)`` for each annotation slot of a def / AnnAssign."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args = node.args
        for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
            if arg.annotation is not None:
                yield f"parameter {arg.arg}", arg.annotation
        if args.vararg is not None and args.vararg.annotation is not None:
            yield "parameter *args", args.vararg.annotation
        if args.kwarg is not None and args.kwarg.annotation is not None:
            yield "parameter **kwargs", args.kwarg.annotation
        if node.returns is not None:
            yield "return", node.returns
    elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
        yield "attribute", node.annotation


def _names_in_annotation(expr: ast.expr) -> list[tuple[ast.Name, bool]]:
    """``(Name, inside_string_forward_ref)`` pairs inside an annotation.

    String forward references (PEP 484) are re-parsed so ``config: "ConfigManager |
    None"`` is not smuggled past the check. A name that only ever appears inside a
    string is *never* evaluated at def time, so it cannot be an import-time hazard
    regardless of ``from __future__ import annotations``.
    """
    out: list[tuple[ast.Name, bool]] = []

    def _walk(e: ast.expr, in_string: bool) -> None:
        if isinstance(e, ast.Constant) and isinstance(e.value, str):
            try:
                _walk(ast.parse(e.value, mode="eval").body, True)
            except SyntaxError:
                return
            return
        for sub in ast.walk(e):
            if isinstance(sub, ast.Name):
                out.append((sub, in_string))

    _walk(expr, False)
    return out


def _static_hazards(path: Path) -> list[dict]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    bound = _bound_names(tree)
    hazards: list[dict] = []

    has_future = any(
        isinstance(n, ast.ImportFrom)
        and n.module == "__future__"
        and any(a.name == "annotations" for a in n.names)
        for n in tree.body
    )

    def visit(body: list[ast.stmt], scope: str) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if scope == "top":
                    _report(node)
                # A def body only executes when called -> never an import-time hazard.
                visit(node.body, "nested")
            elif isinstance(node, ast.ClassDef):
                # A class body runs at import time, so its methods' annotations are
                # evaluated eagerly too. Stay in "top" scope.
                visit(node.body, scope)
            elif isinstance(node, ast.AnnAssign) and scope == "top":
                _report(node)
            elif isinstance(node, (ast.If, ast.Try)):
                visit(getattr(node, "body", []) or [], scope)
                visit(getattr(node, "orelse", []) or [], scope)
                for handler in getattr(node, "handlers", None) or []:
                    visit(handler.body, scope)
                visit(getattr(node, "finalbody", []) or [], scope)
            else:
                for field in ("body", "orelse", "finalbody"):
                    sub = getattr(node, field, None)
                    if isinstance(sub, list):
                        visit(sub, scope)
                for value in getattr(node, "values", None) or []:
                    if isinstance(value, list):
                        for v in value:
                            if isinstance(v, ast.stmt):
                                visit([v], scope)

    def _report(node: ast.AST) -> None:
        for label, expr in _annotation_exprs(node):
            for n, in_string in _names_in_annotation(expr):
                if n.id in bound or n.id in BUILTIN_NAMES or n.id in ALLOWED_UNBOUND:
                    continue
                # EAGER = evaluated at def time => NameError at import on CPython <3.14.
                #         Only possible for a non-string annotation in a module without
                #         `from __future__ import annotations`.
                # LAZY  = module imports fine, but typing.get_type_hints() raises.
                mode = "LAZY" if (has_future or in_string) else "EAGER"
                hazards.append(
                    {
                        "file": str(path.relative_to(PROJECT_ROOT)),
                        "line": n.lineno,
                        "owner": getattr(node, "name", "<module>"),
                        "slot": label,
                        "name": n.id,
                        "mode": mode,
                    }
                )

    visit(tree.body, "top")
    return hazards


def _type_checking_names(path: Path) -> set[str]:
    """Names imported under ``if TYPE_CHECKING:`` in this module.

    Those are legitimate annotation-only forward references (used to break import
    cycles or avoid import-time side effects). ``typing.get_type_hints()`` cannot
    resolve them at runtime, so they must be tolerated — but only when genuinely
    guarded, never as a blanket exemption.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    guarded: set[str] = set()

    def _is_type_checking(test: ast.expr) -> bool:
        if isinstance(test, ast.Name):
            return test.id == "TYPE_CHECKING"
        if isinstance(test, ast.Attribute):
            return test.attr == "TYPE_CHECKING"
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            for sub in ast.walk(node):
                if isinstance(sub, ast.ImportFrom):
                    for a in sub.names:
                        guarded.add(a.asname or a.name)
                elif isinstance(sub, ast.Import):
                    for a in sub.names:
                        guarded.add(a.asname or (a.name.split(".")[0]))
    return guarded


def _iter_callables(mod_name: str, module) -> list[tuple[str, object]]:
    """Every function/method *defined in* ``mod_name`` (not imported aliases)."""
    out: list[tuple[str, object]] = []
    for name, obj in vars(module).items():
        if name.startswith("__"):
            continue
        if inspect.isfunction(obj) and getattr(obj, "__module__", None) == mod_name:
            out.append((name, obj))
        elif inspect.isclass(obj) and obj.__module__ == mod_name:
            for attr_name, attr in vars(obj).items():
                if attr_name.startswith("__"):
                    continue
                if inspect.isfunction(attr) or inspect.ismethod(attr):
                    out.append((f"{name}.{attr_name}", attr))
    return out


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


class TestScreenComposeResolves:
    """R-01 done criterion: ``get_type_hints()`` resolves on every ``Screen.compose``."""

    def test_every_screen_class_is_discovered(self):
        screens = _screen_classes()
        assert screens, "no Screen subclasses discovered — discovery is broken"
        # Sanity: the registry's screens are all in here.
        names = {c.__name__ for _, c in screens}
        for expected in (
            "MainMenuScreen",
            "RunSingleBenchmarkScreen",
            "RunBatchBenchmarkScreen",
            "ViewBestScoresScreen",
            "ViewAllScoresScreen",
            "CompareCPUScreen",
            "AnalyticsScreen",
            "TrendsChartScreen",
            "ProfileSelectionScreen",
            "ProfileCreationScreen",
            "LoadingOverlay",
            "ClearInvalidScoresConfirmationScreen",
            "ClearInvalidScoresResultScreen",
        ):
            assert expected in names, f"{expected} not discovered"

    @pytest.mark.parametrize("screen_name", [n for n, _ in _screen_classes()], ids=lambda s: s)
    def test_compose_type_hints_resolve(self, screen_name):
        """``typing.get_type_hints`` must resolve on every Screen.compose.

        This is the check that catches the V2/C7 ``ComposeResult`` defect on ANY
        Python version — including 3.14, where PEP 649 hides the eager-evaluation
        NameError from a plain ``import``.
        """
        screens = dict(_screen_classes())
        cls = screens[screen_name]
        compose = getattr(cls, "compose", None)
        assert compose is not None, f"{screen_name} defines no compose()"
        try:
            hints = typing.get_type_hints(compose)
        except NameError as exc:
            pytest.fail(
                f"{cls.__module__}.{cls.__qualname__}.compose has an unresolvable "
                f"annotation: {type(exc).__name__}: {exc}. "
                f"Import the annotated name (or add `from __future__ import "
                f"annotations` AND import it, since get_type_hints still resolves "
                f"future-imported strings)."
            )
        assert "return" in hints, f"{screen_name}.compose has no resolvable return annotation"


class TestEveryUiAnnotationResolves:
    """R-01 generalised: EVERY annotation in ``ui/`` must resolve, not just ``compose``.

    ``ui/screens/analytics.py`` annotated a handler with ``TabbedContent.TabChanged``
    — an attribute that does not exist in Textual 8.2.8 (the real message is
    ``TabActivated``). On CPython < 3.14 that raised ``AttributeError`` while
    evaluating the *class body*, so ``ui.screens.analytics`` could not be imported
    and the app could not start on any Python ``pyproject.toml`` declares.

    A bare-name AST scan cannot see this: ``TabbedContent`` *is* imported, the
    attribute path is what is wrong. Resolving the hints at runtime is the only
    check that catches it, which is why this class exists alongside the static one.
    """

    @pytest.mark.parametrize(
        "mod_name", [m for m in _module_names() if m.startswith("ui.")]
    )
    def test_get_type_hints_resolves_for_every_callable(self, mod_name):
        module = importlib.import_module(mod_name)
        rel = mod_name.replace(".", "/") + ".py"
        guarded = _type_checking_names(PROJECT_ROOT / rel)

        failures: list[str] = []
        for label, fn in _iter_callables(mod_name, module):
            try:
                typing.get_type_hints(fn)
            except NameError as exc:
                if getattr(exc, "name", None) in guarded:
                    continue  # legitimate `if TYPE_CHECKING:` forward reference
                failures.append(f"{label}: NameError: {exc}")
            except Exception as exc:
                failures.append(f"{label}: {type(exc).__name__}: {exc}")

        assert not failures, (
            f"{mod_name} has {len(failures)} unresolvable annotation(s):\n  "
            + "\n  ".join(failures)
        )


class TestStaticAnnotationHygiene:
    """Repo-wide AST guarantee — catches the eager class of bug on every Python."""

    def test_no_unbound_annotation_names_in_shipped_code(self):
        hazards: list[dict] = []
        for path in _iter_source_files():
            hazards.extend(_static_hazards(path))

        if hazards:
            eager = [h for h in hazards if h["mode"] == "EAGER"]
            lines = [
                f"  {h['file']}:{h['line']}  {h['owner']}() [{h['slot']}] -> {h['name']}  ({h['mode']})"
                for h in sorted(hazards, key=lambda h: (h["file"], h["line"]))
            ]
            pytest.fail(
                f"{len(hazards)} unresolvable annotation name(s) "
                f"({len(eager)} would raise NameError at IMPORT time on CPython < 3.14, "
                f"which pyproject.toml declares as supported):\n" + "\n".join(lines)
            )

    @pytest.mark.parametrize(
        "path", _iter_source_files(), ids=lambda p: str(p.relative_to(PROJECT_ROOT))
    )
    def test_module_parses_and_has_no_hazard(self, path):
        """Per-file parametrization so a regression names the offending module."""
        hazards = _static_hazards(path)
        assert not hazards, (
            f"{path.relative_to(PROJECT_ROOT)} has unresolvable annotation name(s): "
            + ", ".join(f"{h['owner']}()[{h['slot']}] -> {h['name']} ({h['mode']})" for h in hazards)
        )


class TestModulesImport:
    """The shipped surface must import cleanly on the running interpreter."""

    @pytest.mark.parametrize("mod_name", _module_names())
    def test_module_imports(self, mod_name):
        try:
            importlib.import_module(mod_name)
        except Exception as exc:  # pragma: no cover - failure path
            pytest.fail(
                f"importing {mod_name} raised {type(exc).__name__}: {exc}. "
                f"On CPython < 3.14 an unresolvable annotation raises here at import time."
            )

    def test_app_imports(self):
        mod = importlib.import_module("ui.app")
        assert hasattr(mod, "WowFactorTUI")
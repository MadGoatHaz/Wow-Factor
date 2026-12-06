"""R-03 — structural enforcement of the result data contract (plan §5.3).

This is an AST lint, NOT a source-text grep: it parses every ``ui/**/*.py``
file and fails on

1. an ``ast.Subscript`` whose slice is a string constant in ``FORBIDDEN_KEYS``
   and whose chain root is a watched result variable,
2. a ``.get``/``.pop`` call whose first argument is one of those keys and whose
   chain root is a watched result variable,
3. an ``import json`` / ``from json import ...`` anywhere under ``ui/``
   (screens must never touch the result schema directly; export plumbing
   written before R-03 is allow-listed below with the chunk that removes it).

Precision (plan §5.3): the rules target *reads of a result mapping*, not
column-name strings. They must NOT flag ``ui/layout_utils.py``'s
``DEFAULT_WIDTHS``/``MAX_WIDTHS`` dict literals (``ast.Dict`` nodes keyed by
DataTable column key) nor ``add_column("CPU Model", key="processor_model")``
(a keyword argument). The walk is therefore scoped to subscript/``get`` chains
rooted at a name in ``WATCHED_NAMES`` — the variable names the buggy UI code
actually used — which keeps the lint meaningful rather than noisy.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

UI_DIR = Path(__file__).resolve().parents[1] / "ui"

#: Schema keys that must NEVER be read off a result mapping in ``ui/``.
#: They live nested under ``result["system"]`` (or are top-level fields the
#: typed accessors expose); a flat read of them is the audit's root-cause bug.
FORBIDDEN_KEYS = frozenset(
    {
        "processor_model",
        "processor_frequency",
        "platform",
        "system",
        "ops_per_second",
        "timestamp",
    }
)

#: Variable names the contract watches. A subscript/``get`` whose chain root
#: is one of these names AND a forbidden string key is a flat-read violation.
WATCHED_NAMES = frozenset({"score", "scores", "result", "results", "data", "raw"})

#: ``import json`` allow-list: (file relative to ui/, enclosing function or
#: "<module>"). Each entry is export/report plumbing owned by a LATER chunk
#: that deletes or rewires it — the lint fails on any NEW json import.
#:
#: R-07/R-08 emptied this list: ``DataExportMixin._write_json`` died with the
#: mixin (export now lives in ``core/exporters.export_results``), and the
#: hand-rolled ``analytics._generate_analytics_report`` json.dump died with
#: the AnalyticsScreen rewrite (reports go through ``AnalyticsExporter``).
#: No ``ui/`` module may import json again without a NEW, chunk-attributed
#: entry here.
JSON_ALLOWLIST: dict[tuple[str, str], str] = {}


def _root_name(node: ast.AST) -> str | None:
    """Return the base ``Name`` id of an expression chain, else None.

    Descends through ``Subscript.value`` and ``Attribute.value`` so that
    ``score['system']['platform']`` and ``score.get('system', {}).get(...)``
    both root at ``score``.
    """
    while True:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Subscript):
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.func
        else:
            return None


def _enclosing_function(tree: ast.AST, target: ast.AST) -> str:
    """Name of the innermost function containing ``target`` (or ``<module>``)."""
    best = "<module>"
    best_depth = -1

    def walk(node: ast.AST, depth: int) -> None:
        nonlocal best, best_depth
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if target in ast.walk(node) and depth >= best_depth:
                # nearest enclosing function wins; deeper definition beats
                # shallower when both contain the target
                best, best_depth = node.name, depth
            for child in ast.iter_child_nodes(node):
                walk(child, depth + 1)
            return
        for child in ast.iter_child_nodes(node):
            walk(child, depth)

    walk(tree, 0)
    return best


def _violations_in_tree(tree: ast.AST, rel: str) -> list[str]:
    """Apply the three contract rules to a parsed ``ui/`` module."""
    violations: list[str] = []

    for node in ast.walk(tree):
        # Rule 3 — json imports anywhere under ui/ (except the allow-list).
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "json":
                    func = _enclosing_function(tree, node)
                    if (rel, func) not in JSON_ALLOWLIST:
                        violations.append(
                            f"{rel}:{node.lineno}: `import json` in ui/ — "
                            f"screens must read results only through core.results "
                            f"(new json imports are forbidden)"
                        )
        elif isinstance(node, ast.ImportFrom):
            if node.module == "json":
                func = _enclosing_function(tree, node)
                if (rel, func) not in JSON_ALLOWLIST:
                    violations.append(
                        f"{rel}:{node.lineno}: `from json import ...` in ui/ — "
                        f"screens must read results only through core.results"
                    )

        # Rule 1 — flat schema subscripts on watched result variables.
        elif isinstance(node, ast.Subscript):
            sl = node.slice
            if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                if sl.value in FORBIDDEN_KEYS:
                    root = _root_name(node.value)
                    if root in WATCHED_NAMES:
                        violations.append(
                            f"{rel}:{node.lineno}: `{root}[{sl.value!r}]` — flat "
                            f"schema read in ui/; use the core.results typed "
                            f"accessor"
                        )

        # Rule 2 — flat schema .get/.pop on watched result variables.
        elif isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr in ("get", "pop")
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and node.args[0].value in FORBIDDEN_KEYS
            ):
                root = _root_name(func.value)
                if root in WATCHED_NAMES:
                    violations.append(
                        f"{rel}:{node.lineno}: `{root}.{func.attr}({node.args[0].value!r})` "
                        f"— flat schema read in ui/; use the core.results typed "
                        f"accessor"
                    )

    return violations


def _collect_violations(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    rel = path.relative_to(UI_DIR).as_posix()
    return _violations_in_tree(tree, rel)


def test_ui_tree_is_not_empty():
    """Guard against a silently-empty walk (renamed dir, wrong root)."""
    files = sorted(UI_DIR.rglob("*.py"))
    assert len(files) >= 10, f"expected a populated ui/ tree, found {len(files)}"


@pytest.mark.parametrize(
    "path", sorted(UI_DIR.rglob("*.py")), ids=lambda p: p.relative_to(UI_DIR).as_posix()
)
def test_no_flat_schema_reads_in_ui(path: Path):
    """Every ui/ module consumes results through core.results typed accessors."""
    violations = _collect_violations(path)
    assert not violations, "Result-contract violations:\n" + "\n".join(violations)


class TestLintItself:
    """The lint must actually catch the bug class it exists to prevent."""

    def _lint_source(self, source: str) -> list[str]:
        """Run the REAL rule engine against a virtual snippet."""
        tree = ast.parse(source)
        return _violations_in_tree(tree, "_probe.py")

    def test_catches_flat_subscript(self):
        # Both 'system' and 'platform' subscripts root at `score` -> 2 hits.
        hits = self._lint_source("x = score['system']['platform']")
        assert len(hits) == 2
        assert all("flat schema read" in h for h in hits)

    def test_catches_flat_get(self):
        hits = self._lint_source("x = score.get('processor_model', 'Unknown')")
        assert len(hits) == 1
        assert "score.get('processor_model'" in hits[0]

    def test_catches_chained_get(self):
        src = "x = score.get('system', {}).get('processor_model', 'Unknown')"
        assert len(self._lint_source(src)) == 2

    def test_catches_json_import(self):
        hits = self._lint_source("import json\n")
        assert len(hits) == 1
        assert "import json" in hits[0]

    def test_ignores_column_key_strings(self):
        """add_column(key=...) and dict literals are NOT schema reads."""
        src = (
            "table.add_column('CPU Model', key='processor_model')\n"
            "widths = {'rank': 6, 'processor_model': 30}\n"
        )
        assert self._lint_source(src) == []

    def test_ignores_unwatched_variable_names(self):
        """Only the watched result-variable names are flagged (plan §5.3)."""
        assert self._lint_source("x = row.get('platform', '')") == []

    def test_allowlist_entries_still_exist(self):
        """When R-07/R-08 delete an allow-listed site, the entry must go too."""
        for (rel, func), _reason in JSON_ALLOWLIST.items():
            path = UI_DIR / rel
            assert path.exists(), f"allow-listed file {rel} vanished — remove its entry"
            tree = ast.parse(path.read_text(encoding="utf-8"))
            found = any(
                isinstance(n, ast.Import) and any(a.name == "json" for a in n.names)
                or isinstance(n, ast.ImportFrom) and n.module == "json"
                for n in ast.walk(tree)
            )
            assert found, f"{rel} no longer imports json — remove its allow-list entry"
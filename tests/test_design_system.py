"""Design-system verification (work/plans/UI_REVAMP.md §2, chunk R-14).

Three layers, all runtime-honest:

1. **Token math** — WCAG contrast is *computed* from palette constants (the
   existing `ui.theme.contrast_ratio` math), never asserted by eye. AA floor
   on every text-grade token pair the app uses; the high-contrast theme is the
   AAA option. Delta/rank tokens are included: they are the redundant channel
   behind ▲/▼/─ and 1ST/2ND/3RD ▮ glyphs, so they must still clear AA.
2. **CSS coverage** — every class referenced in ui/ Python has a rule (in
   styles.tcss or a screen CSS block), and every styles.tcss class rule has a
   consumer or is a Textual-internal selector. This is the mechanical form of
   audit constraint C5 for CSS.
3. **Real pilots** — `run_test()` proves the CSS actually applies: the
   validation-error visibility bug is fixed end-to-end (error text painted),
   the header rainbow differs per theme *as painted*, spacing/weight tokens
   resolve in computed styles, and better/worse + rank cells carry glyphs.

Runtime facts this suite relies on (probed in work/scratch/
probe_design_system.log, Textual 8.2.8):
- Rich markup does NOT resolve theme variable names (`[color-success]` paints
  nothing); runtime hex from `app.theme_variables` is the only theme-aware
  markup path.
- `Widget.display` (attribute) is independent of CSS `visibility`; toggling
  `.display` against `visibility: hidden` leaves text unpainted (the bug).
- `display: none` + a `.visible { display: block }` class flip paints.
- DataTable has no per-cell style hook (`add_row` has no `style=`;
  `update_cell` takes a value only), so cell color must be markup.
- `:focus` pseudo-class borders apply to Button/Input.
"""

import re
from dataclasses import fields
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ui.theme import (
    ARCADE_THEME_VARIABLES,
    CLASSIC_THEME_VARIABLES,
    HIGH_CONTRAST_THEME_VARIABLES,
    SPACE_SCALE,
    STRUCTURAL_PALETTE_FIELDS,
    TOKEN_VARIABLE_MAP,
    THEME_NAMES,
    ArcadePalette,
    ColorPalette,
    HighContrastPalette,
    build_themes,
    contrast_ratio,
)

TCSS_PATH = Path(__file__).resolve().parent.parent / "ui" / "styles.tcss"

PALETTES = (ColorPalette, ArcadePalette, HighContrastPalette)

#: Text-grade tokens: any token that can end up painted as normal-size text.
TEXT_TOKENS = (
    "TEXT_PRIMARY", "TEXT_SECONDARY", "TEXT_MUTED",
    "SUCCESS_GREEN", "WARNING_YELLOW", "ERROR_RED", "INFO_BLUE",
    "DELTA_UP", "DELTA_DOWN", "DELTA_FLAT",
    "RANK_1", "RANK_2", "RANK_3",
)

#: Backgrounds text is actually painted on.
BG_TOKENS = ("BG_DARK", "BG_CARD")

#: Border-grade tokens (non-text): 3:1 floor per WCAG for UI components.
BORDER_TOKENS = ("BORDER_SUBTLE", "BORDER_DEFAULT", "BORDER_STRONG")


# ============================================================================
# 1. Token layer
# ============================================================================


class TestDesignSystemTokens:
    """R-14 §2.1: new tokens exist in ALL palettes with shared field names."""

    NEW_TOKEN_FIELDS = (
        "DELTA_UP", "DELTA_DOWN", "DELTA_FLAT",
        "RANK_1", "RANK_2", "RANK_3",
        "BG_INPUT", "SCANLINE",
        "SPACE_1", "SPACE_2", "SPACE_3", "SPACE_4", "SPACE_6", "SPACE_8",
        "FONT_WEIGHT_EMPHASIS",
    )

    @pytest.mark.parametrize("field", NEW_TOKEN_FIELDS)
    def test_field_present_in_every_palette(self, field):
        for palette_cls in PALETTES:
            assert hasattr(palette_cls, field), (
                f"{palette_cls.__name__} missing {field}"
            )
            assert field in TOKEN_VARIABLE_MAP

    def test_space_scale_values(self):
        for palette_cls in PALETTES:
            palette = palette_cls()
            values = [getattr(palette, f"SPACE_{n}") for n in (1, 2, 3, 4, 6, 8)]
            assert tuple(values) == SPACE_SCALE, palette_cls.__name__

    def test_font_weight_emphasis(self):
        for palette_cls in PALETTES:
            assert getattr(palette_cls(), "FONT_WEIGHT_EMPHASIS") == "bold"

    def test_structural_fields_identical_across_palettes(self):
        rows = []
        for palette_cls in PALETTES:
            palette = palette_cls()
            rows.append(tuple(getattr(palette, f) for f in STRUCTURAL_PALETTE_FIELDS))
        assert rows[0] == rows[1] == rows[2]

    def test_every_theme_supplies_every_new_token(self):
        themes = build_themes()
        required = {
            TOKEN_VARIABLE_MAP[f] for f in self.NEW_TOKEN_FIELDS
        }
        for name in THEME_NAMES:
            missing = required - set(themes[name].variables)
            assert not missing, f"theme {name!r} missing {missing}"

    def test_delta_and_rank_tokens_are_hex_colors(self):
        hex_re = re.compile(r"^#[0-9a-fA-F]{6}$")
        for palette_cls in PALETTES:
            palette = palette_cls()
            for field in ("DELTA_UP", "DELTA_DOWN", "DELTA_FLAT",
                          "RANK_1", "RANK_2", "RANK_3", "BG_INPUT"):
                assert hex_re.match(getattr(palette, field)), (
                    f"{palette_cls.__name__}.{field}"
                )

    def test_dead_spacing_typography_classes_deleted(self):
        """C5: delete-or-wire — the dead classes are gone, tokens replace them."""
        import ui.theme as theme_mod
        assert not hasattr(theme_mod, "SpacingScale")
        assert not hasattr(theme_mod, "Typography")


# ============================================================================
# 2. WCAG contrast — computed, not asserted
# ============================================================================


class TestContrastMatrix:
    """AA floor on every text-grade pair the app uses; AAA option in HC."""

    @pytest.mark.parametrize("palette_cls", PALETTES, ids=lambda c: c.__name__)
    @pytest.mark.parametrize("token", TEXT_TOKENS)
    @pytest.mark.parametrize("bg", BG_TOKENS)
    def test_text_tokens_meet_aa_on_every_background(self, palette_cls, token, bg):
        palette = palette_cls()
        ratio = contrast_ratio(getattr(palette, token), getattr(palette, bg))
        assert ratio >= 4.5, (
            f"{palette_cls.__name__}.{token} on {bg}: "
            f"{ratio:.2f}:1 < 4.5:1 (WCAG AA)"
        )

    @pytest.mark.parametrize("token", TEXT_TOKENS)
    @pytest.mark.parametrize("bg", BG_TOKENS)
    def test_high_contrast_is_the_aaa_option(self, token, bg):
        palette = HighContrastPalette()
        ratio = contrast_ratio(getattr(palette, token), getattr(palette, bg))
        assert ratio >= 7.0, (
            f"high-contrast {token} on {bg}: {ratio:.2f}:1 < 7:1 (AAA)"
        )

    # The 3:1 non-text floor is asserted for the two themes whose chrome is
    # designed (arcade + high-contrast), matching the plan's own precedent
    # (test_theme_tokens::test_arcade_borders_meet_3_to_1). 'classic' keeps
    # its historical border hexes verbatim — it is the byte-identical
    # regression fallback (PLAN UX-2), and its borders stay low-contrast by
    # that contract; the AA TEXT floor above still covers every palette.
    @pytest.mark.parametrize(
        "palette_cls", (ArcadePalette, HighContrastPalette),
        ids=lambda c: c.__name__,
    )
    @pytest.mark.parametrize("token", BORDER_TOKENS)
    def test_border_tokens_meet_3_to_1(self, palette_cls, token):
        palette = palette_cls()
        ratio = contrast_ratio(getattr(palette, token), palette.BG_DARK)
        assert ratio >= 3.0, f"{palette_cls.__name__}.{token}: {ratio:.2f}:1"

    def test_status_tokens_meet_aa_on_card(self):
        """R-04 replaced the custom ToastNotification (whose fg/bg pairs this
        test used to check) with Textual's native ``app.notify()`` — those
        toasts carry Textual's OWN severity colors, not our tokens, so the
        old pair test had no subject. The guarantee it protected — status/
        severity colors must be readable — now lives on the tokens the UI
        actually PAINTS as glyphs and inline errors: delta/rank/success/
        warning/error on ``bg-card``. AA floor (4.5:1) in every theme."""
        status_tokens = (
            "color-delta-up", "color-delta-down", "color-delta-flat",
            "color-rank-1", "color-rank-2", "color-rank-3",
            "color-success", "color-warning", "color-error",
        )
        for variables in (ARCADE_THEME_VARIABLES, HIGH_CONTRAST_THEME_VARIABLES,
                          CLASSIC_THEME_VARIABLES):
            bg = variables["bg-card"]
            for token in status_tokens:
                ratio = contrast_ratio(variables[token], bg)
                assert ratio >= 4.5, (
                    f"status token {token}: {ratio:.2f}:1 < 4.5:1 on bg-card "
                    f"({variables[token]} on {bg})"
                )

    def test_neon_accents_are_border_grade_not_body_grade(self):
        """Documented policy: neon accents ride borders/rules/glyphs; the AA
        body-text floor is carried by text-* tokens (PLAN §2.2)."""
        palette = ArcadePalette()
        for token in ("PRIMARY_CYAN", "ACCENT_MAGENTA", "ACCENT_PURPLE",
                      "ACCENT_YELLOW", "ACCENT_ORANGE"):
            ratio = contrast_ratio(getattr(palette, token), palette.BG_DARK)
            assert ratio >= 3.0, f"arcade accent {token}: {ratio:.2f}:1 < 3:1"


# ============================================================================
# 3. CSS coverage (C5 for stylesheets)
# ============================================================================

#: Textual-internal class selectors: the consumer is the built-in widget
#: itself (Select options, Footer bindings), not our Python.
FRAMEWORK_CLASS_ALLOWLIST = {
    "Select--overlay", "SelectCurrent", "SelectCurrent--expanded",
    "SelectOption", "SelectOption--highlight", "SelectOption--selected",
    "footer--bindings",
}


def _tcss_rule_classes(content: str) -> set[str]:
    stripped = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
    return set(re.findall(r"\.([A-Za-z][\w-]*)", stripped))


def _python_referenced_classes() -> set[str]:
    """AST scan: classes= kwargs, add/remove/toggle_class, classes={...}."""
    import ast
    root = Path(__file__).resolve().parent.parent / "ui"
    found: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "classes":
                        if isinstance(kw.value, ast.Constant) and isinstance(
                            kw.value.value, str
                        ):
                            found.update(kw.value.value.split())
                        elif isinstance(kw.value, (ast.List, ast.Tuple)):
                            for el in kw.value.elts:
                                if isinstance(el, ast.Constant):
                                    found.add(el.value)
                if isinstance(node.func, ast.Attribute) and node.func.attr in (
                    "add_class", "remove_class", "toggle_class"
                ):
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(
                            arg.value, str
                        ):
                            found.add(arg.value)
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr == "classes"
                        and isinstance(node.value, (ast.Set, ast.List, ast.Tuple))
                    ):
                        for el in node.value.elts:
                            if isinstance(el, ast.Constant):
                                found.add(el.value)
    return found


def _screen_css_classes() -> set[str]:
    """Classes ruled by per-screen CSS/DEFAULT_CSS blocks in ui/."""
    import ast
    root = Path(__file__).resolve().parent.parent / "ui"
    found: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr in ("CSS", "DEFAULT_CSS")
                        and isinstance(node.value, ast.Constant)
                        and isinstance(node.value.value, str)
                    ):
                        found |= _tcss_rule_classes(node.value.value)
    return found


class TestTCSSClassCoverage:
    """Every class in Python has a rule; every styles.tcss rule has a user."""

    def test_every_python_class_has_a_rule(self):
        rules = _tcss_rule_classes(TCSS_PATH.read_text(encoding="utf-8"))
        rules |= _screen_css_classes()
        orphans = sorted(_python_referenced_classes() - rules)
        assert not orphans, f"classes used in ui/ with no CSS rule: {orphans}"

    def test_every_tcss_class_rule_has_a_consumer(self):
        rules = _tcss_rule_classes(TCSS_PATH.read_text(encoding="utf-8"))
        used = _python_referenced_classes()
        dead = sorted(rules - used - FRAMEWORK_CLASS_ALLOWLIST)
        assert not dead, f"styles.tcss rules with no consumer: {dead}"

    def test_no_visibility_hidden_left_in_tcss(self):
        """The validation-error bug class: visibility:hidden can never be
        cleared by a display toggle (verified at runtime)."""
        content = re.sub(
            r"/\*.*?\*/", "", TCSS_PATH.read_text(encoding="utf-8"),
            flags=re.DOTALL,
        )
        assert "visibility: hidden" not in content
        assert ".validation-error.visible" in content
        assert ".form-error.visible" in content

    def test_no_hex_literals_or_file_level_defs(self):
        content = TCSS_PATH.read_text(encoding="utf-8")
        assert not re.search(r"#[0-9a-fA-F]{6}\b", content)
        offenders = [
            line for line in content.splitlines()
            if re.match(r"^\s*\$[\w-]+\s*:", line)
        ]
        assert offenders == []

    def test_every_referenced_variable_is_provided(self):
        content = TCSS_PATH.read_text(encoding="utf-8")
        stripped = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
        referenced = set(re.findall(r"\$([\w-]+)", stripped))
        unknown = referenced - set(CLASSIC_THEME_VARIABLES)
        assert not unknown, f"tokens missing from theme variables: {unknown}"


# ============================================================================
# 4. Real pilots — the CSS provably applies
# ============================================================================


class TestValidationVisibilityPilots:
    """The invisible-validation-error bug, fixed and observed painted."""

    async def test_inline_error_becomes_visible_and_paints(self):
        from conftest import pilot_app, wowfactor_app
        from core.validation import Validation
        from ui.screens.benchmark import BenchmarkScreen

        _, message = Validation().validate_duration("0")
        assert message, "validator must reject duration 0 for this pilot"

        # wowfactor_app: the real themed app, so ui/styles.tcss is loaded —
        # the bare pilot app has CSS_PATH=None and would prove nothing here.
        async with pilot_app(
            app=wowfactor_app(), screen=BenchmarkScreen()
        ) as pilot:
            screen = pilot.app.screen
            err = screen.query_one("#duration_error")
            assert "visible" not in err.classes
            assert err.styles.display == "none"
            before = pilot.app.export_screenshot()
            assert "greater" not in before

            screen.query_one("#duration_input").value = "0"
            await pilot.pause()
            # Drive the screen's REAL action — the Start button handler
            # (the @on(Button.Pressed) decorator) calls action_start_benchmark.
            screen.action_start_benchmark()
            await pilot.pause()

            assert "visible" in err.classes
            assert err.styles.display == "block"
            assert message in str(err.content)
            after = pilot.app.export_screenshot()
            assert "greater" in after, (
                "inline validation error is written but NOT painted — the "
                "visibility:hidden regression is back"
            )

    async def test_clearing_error_hides_it_again(self):
        from conftest import pilot_app, wowfactor_app
        from ui.screens.benchmark import BenchmarkScreen

        async with pilot_app(
            app=wowfactor_app(), screen=BenchmarkScreen()
        ) as pilot:
            screen = pilot.app.screen
            screen._show_inline_error("duration_error", "PROBE-ERR")
            await pilot.pause()
            err = screen.query_one("#duration_error")
            assert "PROBE-ERR" in pilot.app.export_screenshot()
            screen._clear_inline_errors()
            await pilot.pause()
            assert "PROBE-ERR" not in pilot.app.export_screenshot()
            assert "visible" not in err.classes


class TestThemeAwareRenderingPilots:
    """Header rainbow, token resolution, and glyph semantics, observed."""

    async def test_header_rainbow_differs_per_theme_as_painted(self):
        from conftest import pilot_app
        from ui.app import WowFactorTUI

        app = WowFactorTUI()
        async with pilot_app(app=app) as pilot:
            header = pilot.app.screen.query_one("#app-header")
            markups = {}
            for name in THEME_NAMES:
                app.theme = name
                await pilot.pause()
                markup = header._render_header("BENCHMARK INTERFACE")
                markups[name] = markup
                ramp = {
                    "arcade": ARCADE_THEME_VARIABLES,
                    "high-contrast": HIGH_CONTRAST_THEME_VARIABLES,
                    "classic": CLASSIC_THEME_VARIABLES,
                }[name]
                assert ramp["gradient-start"] in markup
                colors = set(re.findall(r"#([0-9a-fA-F]{6})", markup))
                # high-contrast is yellow+cyan ONLY by design (PLAN §2.6.3);
                # the other themes carry a full neon ramp.
                floor = 2 if name == "high-contrast" else 4
                assert len(colors) >= floor, f"{name}: rainbow collapsed"
            assert len(set(markups.values())) == 3, "header identical across themes"

            # Painted end-to-end: each theme paints its own accent hexes.
            app.theme = "arcade"
            await pilot.pause()
            svg = pilot.app.export_screenshot().lower()
            assert "#ff6ec7" in svg      # arcade accent-pink: header-only
            assert "#d946ef" not in svg  # classic accent-magenta
            app.theme = "classic"
            await pilot.pause()
            svg = pilot.app.export_screenshot().lower()
            assert "#d946ef" in svg
            assert "#ff6ec7" not in svg

    async def test_spacing_and_weight_tokens_resolve_in_css(self):
        from conftest import pilot_app, wowfactor_app
        from ui.screens.main_menu import MainMenuScreen

        async with pilot_app(
            app=wowfactor_app(), screen=MainMenuScreen()
        ) as pilot:
            container = pilot.app.screen.query_one(".main-menu-container")
            assert tuple(container.styles.padding)[:2] == (0, 2)  # 0 $space-2
            button = pilot.app.screen.query_one(".action-btn")
            assert button.styles.margin.bottom == 1  # $space-1
            banner = pilot.app.screen.query_one(".neon-title")
            assert banner.styles.text_style.bold  # font-weight-emphasis

    async def test_input_fill_uses_bg_input_token(self):
        from conftest import pilot_app, wowfactor_app
        from ui.screens.benchmark import BenchmarkScreen

        async with pilot_app(
            app=wowfactor_app(), screen=BenchmarkScreen()
        ) as pilot:
            inp = pilot.app.screen.query_one("#duration_input")
            token = ARCADE_THEME_VARIABLES["bg-input"]
            assert inp.styles.background.hex == token.lower()

    async def test_better_worse_cells_carry_glyphs_not_only_color(self, nested_results_corpus):
        from conftest import (
            NESTED_CORPUS_AMD,
            NESTED_CORPUS_INTEL,
            pause_until,
            pilot_app,
            wowfactor_app,
        )
        from textual.widgets import DataTable, Select
        from ui.screens.views.charts import CompareCPUScreen

        def table_rows(table: DataTable) -> list[dict[str, str]]:
            return [
                {key: str(table.get_cell(row_key, key)) for key in table.columns}
                for row_key in table.rows
            ]

        async with pilot_app(
            app=wowfactor_app(), screen=CompareCPUScreen()
        ) as pilot:
            screen = pilot.app.screen
            # R-05: the CPU selects populate from a threaded worker.
            await pause_until(pilot, lambda: screen.available_cpus != [])
            first = screen.query_one("#first_cpu_select", Select)
            second = screen.query_one("#second_cpu_select", Select)
            first.value = NESTED_CORPUS_AMD
            second.value = NESTED_CORPUS_INTEL
            await pilot.pause()
            await pilot.click("#compare_button")
            await pilot.pause()

            table = screen.query_one("#comparison_table")
            rows = table_rows(table)
            avg_row = next(r for r in rows if r["metric"] == "Average OPS/sec")
            count_row = next(r for r in rows if r["metric"] == "Sample Count")
            # glyph-first: the better side carries ▲, the worse side ▼
            assert "▲" in avg_row["cpu1"] and "▼" in avg_row["cpu2"]
            # color is the redundant channel: theme delta hex in the markup
            assert ARCADE_THEME_VARIABLES["color-delta-up"] in avg_row["cpu1"]
            assert ARCADE_THEME_VARIABLES["color-delta-down"] in avg_row["cpu2"]
            # D13: metadata row is never direction-flagged
            assert "▲" not in count_row["cpu1"]
            assert "▼" not in count_row["cpu2"]
            # no hardcoded markup colors left
            joined = "".join(str(v) for r in rows for v in r.values())
            assert "[dim]" not in joined and "[bold green]" not in joined

    async def test_rank_cells_carry_glyph_and_theme_color(self, nested_results_corpus):
        from conftest import pause_until, pilot_app, wowfactor_app
        from ui.screens.scores import ScoresScreen

        async with pilot_app(
            app=wowfactor_app(), screen=ScoresScreen()
        ) as pilot:
            screen = pilot.app.screen
            # R-05: the table populates from a threaded worker.
            await pause_until(pilot, lambda: screen._loaded)
            table = screen.query_one("#scores_table")
            assert table.row_count >= 3
            rows = [
                {key: str(table.get_cell(row_key, key)) for key in table.columns}
                for row_key in table.rows
            ]
            rank_cell = rows[0]["rank"]
            assert "1ST ▮" in rank_cell
            assert ARCADE_THEME_VARIABLES["color-rank-1"] in rank_cell


class TestReducedMotionPlumbing:
    """PLAN §2.6.4: the reduced-motion path is real plumbing, not a comment."""

    def test_property_reads_the_setting_live(self):
        from ui.app import REDUCED_MOTION_SETTING_KEY, WowFactorTUI

        config = MagicMock()
        config.get_setting.return_value = False
        app = WowFactorTUI(config=config)
        assert app.reduced_motion is False
        config.get_setting.assert_called_with(REDUCED_MOTION_SETTING_KEY, False)
        config.get_setting.return_value = True
        assert app.reduced_motion is True

    def test_motion_defaults_are_off(self):
        from ui.app import MOTION_SETTING_DEFAULTS
        assert all(value is False for value in MOTION_SETTING_DEFAULTS.values())
        assert set(MOTION_SETTING_DEFAULTS) == {
            "reduced_motion", "crt_overlay", "ceremony", "sound",
        }

    def test_no_visual_motion_apis_in_ui_today(self):
        """The contract is observable: ui/ schedules no VISUAL motion
        (animations, intervals, pulses), so reduced_motion has nothing to
        suppress yet — when CRT/ceremony land they must consult
        ``app.reduced_motion`` (the Settings switch writes the key).

        R-09 exception: ``set_timer`` in the scores screen's debounced search
        is INPUT COALESCING (plan §4.3 mandates ``Input.Changed`` +
        ``set_timer(0.25, ...)``), not a visual pulse — it schedules no
        repaint of its own and is therefore not a motion surface.
        """
        import ast
        root = Path(__file__).resolve().parent.parent / "ui"
        banned = {"set_interval", "animate"}
        for path in sorted(root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Attribute
                ):
                    assert node.func.attr not in banned, (
                        f"{path}:{node.lineno} uses {node.func.attr}() — a "
                        "motion surface that must honor app.reduced_motion"
                    )
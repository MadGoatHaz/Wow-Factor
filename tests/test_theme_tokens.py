"""Theme token tests (PLAN.md UX-1/UX-2).

Pure-math and static-audit tests: palette completeness, WCAG contrast
ratios (accessibility claims are tested math, not vibes), theme registry
shape, and TCSS hygiene (no hex literals and no file-level variable
definitions — those would shadow Theme.variables and block switching).
"""

import re
from dataclasses import fields
from pathlib import Path

import pytest

from ui.theme import (
    CLASSIC_THEME_VARIABLES,
    THEME_NAMES,
    TOKEN_VARIABLE_MAP,
    ArcadePalette,
    ColorPalette,
    HighContrastPalette,
    build_themes,
    contrast_ratio,
    palette_to_variables,
)

TCSS_PATH = Path(__file__).resolve().parent.parent / "ui" / "styles.tcss"
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class TestPaletteCompleteness:
    """UX-1: palettes are the single source of truth and stay in sync."""

    def test_all_palettes_share_identical_fields(self):
        classic = {f.name for f in fields(ColorPalette)}
        arcade = {f.name for f in fields(ArcadePalette)}
        high_contrast = {f.name for f in fields(HighContrastPalette)}
        assert classic == arcade == high_contrast

    def test_all_palette_values_are_valid_hex(self):
        """Color fields are #rrggbb; structural fields carry the scale."""
        from ui.theme import SPACE_SCALE, STRUCTURAL_PALETTE_FIELDS
        for palette_cls in (ColorPalette, ArcadePalette, HighContrastPalette):
            palette = palette_cls()
            for f in fields(palette_cls):
                value = getattr(palette, f.name)
                if f.name in STRUCTURAL_PALETTE_FIELDS:
                    if f.name == "FONT_WEIGHT_EMPHASIS":
                        assert value == "bold", value
                    else:
                        assert value in SPACE_SCALE, (
                            f"{palette_cls.__name__}.{f.name}={value!r} "
                            f"not in the spacing scale {SPACE_SCALE}"
                        )
                else:
                    assert HEX_RE.match(value), (
                        f"{palette_cls.__name__}.{f.name}={value!r} is not #rrggbb"
                    )

    def test_palette_to_variables_covers_full_token_map(self):
        from ui.theme import STRUCTURAL_PALETTE_FIELDS
        variables = palette_to_variables(ArcadePalette())
        assert set(variables) == set(TOKEN_VARIABLE_MAP.values())
        structural = {
            TOKEN_VARIABLE_MAP[f] for f in STRUCTURAL_PALETTE_FIELDS
        }
        hex_values = [
            v for name, v in variables.items() if name not in structural
        ]
        assert hex_values
        assert all(HEX_RE.match(v) for v in hex_values)


class TestClassicVerbatim:
    """UX-2: 'classic' preserves the pre-theme palette verbatim."""

    KNOWN_CLASSIC_VALUES = {
        "color-primary": "#06b6d4",
        "color-accent-magenta": "#d946ef",
        "color-success": "#22c55e",
        # R-14: bumped from the historical #ef4444 (3.9:1 on bg-card, below AA)
        "color-error": "#fb7185",
        "bg-dark": "#0f172a",
        "bg-card": "#1e293b",
        "text-primary": "#f8fafc",
        # R-14: bumped from the historical #64748b (measured 3.8:1 on bg-dark,
        # below WCAG AA for normal text) to slate-400 (7.1:1).
        "text-muted": "#94a3b8",
        "border-subtle": "#334155",
        "color-gold": "#eab308",
        "color-silver": "#a1a1aa",
        "color-bronze": "#cd7f32",
    }

    @pytest.mark.parametrize(
        "variable,value", sorted(KNOWN_CLASSIC_VALUES.items())
    )
    def test_classic_token_matches_historical_value(self, variable, value):
        assert CLASSIC_THEME_VARIABLES[variable] == value

    def test_classic_mirrors_builtin_textual_dark(self):
        """Built-in widgets must render as they do on the pre-theme app,
        which ran on Textual's default 'textual-dark' theme."""
        from textual.theme import BUILTIN_THEMES

        classic = build_themes()["classic"]
        dark = BUILTIN_THEMES["textual-dark"]
        for attr in (
            "primary",
            "secondary",
            "accent",
            "warning",
            "error",
            "success",
            "foreground",
        ):
            assert getattr(classic, attr) == getattr(dark, attr), attr


class TestThemeRegistry:
    def test_theme_names(self):
        assert set(build_themes()) == set(THEME_NAMES) == {
            "arcade",
            "high-contrast",
            "classic",
        }

    def test_every_theme_defines_every_token(self):
        themes = build_themes()
        required = set(CLASSIC_THEME_VARIABLES)
        for name, theme in themes.items():
            missing = required - set(theme.variables)
            assert not missing, f"theme {name!r} missing tokens: {missing}"

    def test_dead_to_tcss_variables_removed(self):
        """UX-2/T-02: the dead duplicate generator is gone; palettes feed
        Theme.variables and get_theme_variable_defaults() instead."""
        assert not hasattr(ColorPalette, "to_tcss_variables")


class TestWCAGContrast:
    """PLAN UX-1: accessibility claims are tested math, not vibes."""

    HC_AAA_TOKENS = (
        "TEXT_PRIMARY",
        "TEXT_SECONDARY",
        "TEXT_MUTED",
        "PRIMARY_CYAN",
        "ACCENT_PINK",
        "SUCCESS_GREEN",
        "ERROR_RED",
        "GOLD",
        "BRONZE",
    )

    @pytest.mark.parametrize("token", HC_AAA_TOKENS)
    def test_high_contrast_text_and_accents_meet_aaa(self, token):
        palette = HighContrastPalette()
        ratio = contrast_ratio(getattr(palette, token), palette.BG_DARK)
        assert ratio >= 7.0, f"{token}: {ratio:.2f}:1 < 7:1 (WCAG AAA)"

    ARCADE_AA_TOKENS = (
        "TEXT_PRIMARY",
        "TEXT_SECONDARY",
        "TEXT_MUTED",
        "PRIMARY_CYAN",
        "SUCCESS_GREEN",
        "ERROR_RED",
        "WARNING_YELLOW",
    )

    @pytest.mark.parametrize("token", ARCADE_AA_TOKENS)
    def test_arcade_text_and_semantics_meet_aa(self, token):
        palette = ArcadePalette()
        ratio = contrast_ratio(getattr(palette, token), palette.BG_DARK)
        assert ratio >= 4.5, f"{token}: {ratio:.2f}:1 < 4.5:1 (WCAG AA)"

    @pytest.mark.parametrize(
        "token", ("BORDER_SUBTLE", "BORDER_DEFAULT", "BORDER_STRONG")
    )
    def test_arcade_borders_meet_3_to_1(self, token):
        palette = ArcadePalette()
        ratio = contrast_ratio(getattr(palette, token), palette.BG_DARK)
        assert ratio >= 3.0, f"{token}: {ratio:.2f}:1 < 3:1 (non-text)"

    def test_contrast_ratio_known_values(self):
        assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0)
        assert contrast_ratio("#0d021e", "#0d021e") == pytest.approx(1.0)
        assert contrast_ratio("#ffffff", "#0d021e") == pytest.approx(
            contrast_ratio("#0d021e", "#ffffff")
        )


class TestTCSSHygiene:
    """UX-2 audit: tokens live only in ui/theme.py."""

    def test_no_hex_literals_in_tcss(self):
        content = TCSS_PATH.read_text(encoding="utf-8")
        assert not re.search(r"#[0-9a-fA-F]{6}\b", content), (
            "hex literals must live in ui/theme.py (single source of truth)"
        )

    def test_no_file_level_variable_definitions(self):
        """A `$name: value;` in the TCSS file would shadow Theme.variables
        (textual/css/parse.py::substitute_references) and block switching."""
        content = TCSS_PATH.read_text(encoding="utf-8")
        offenders = [
            line
            for line in content.splitlines()
            if re.match(r"^\s*\$[\w-]+\s*:", line)
        ]
        assert offenders == [], f"TCSS must not define variables: {offenders}"

    def test_every_referenced_variable_is_provided_by_themes(self):
        content = TCSS_PATH.read_text(encoding="utf-8")
        stripped = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
        referenced = set(re.findall(r"\$([\w-]+)", stripped))
        assert referenced, "TCSS must reference theme variables"
        unknown = referenced - set(CLASSIC_THEME_VARIABLES)
        assert not unknown, f"tokens missing from theme variables: {unknown}"
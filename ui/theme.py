"""
UI Theme System - Centralized Design Tokens

Provides a single source of truth for colors, spacing, and typography
to eliminate hardcoded values across the UI.

80s arcade theme architecture (PLAN.md §3.1, chunks UX-1..UX-3, verified
against Textual 8.2.8 in this repo's venv):

- The palettes below are the single source of truth for every hex value.
- ``build_themes()`` returns Textual ``Theme`` objects whose ``variables``
  override the TCSS tokens referenced by ``ui/styles.tcss`` at runtime.
- ``ui/styles.tcss`` must NOT define ``$name: value;`` pairs: Textual's
  parser lets file-level definitions shadow ``Theme.variables`` (see
  ``textual/css/parse.py::substitute_references``), silently blocking
  theme switching. Fallback values for every token are served by
  ``WowFactorTUI.get_theme_variable_defaults()`` (classic palette).
- Tokens named ``text-primary``/``text-secondary``/``text-muted`` collide
  with Textual ColorSystem variables, so every theme defines them
  explicitly in ``variables`` (theme variables win over the color system).
"""

from dataclasses import dataclass
from typing import Tuple

from textual.theme import Theme


@dataclass(frozen=True)
class ColorPalette:
    """
    Centralized color definitions using CSS-compatible hex codes.
    All colors are defined as named constants for consistency.
    """
    # Primary Brand Colors
    PRIMARY_CYAN: str = "#06b6d4"      # Cyan-500 equivalent
    PRIMARY_DARK: str = "#0891b2"      # Cyan-700 equivalent
    
    # Accent Colors
    PRIMARY_BLUE: str = "#3b82f6"      # Blue-500 - Primary blue variant
    ACCENT_MAGENTA: str = "#d946ef"    # Fuchsia-500 equivalent
    ACCENT_PINK: str = "#ec4899"       # Pink-500 equivalent
    ACCENT_PURPLE: str = "#a855f7"     # Purple-500 equivalent
    ACCENT_YELLOW: str = "#eab308"     # Yellow-500 - Accent yellow
    ACCENT_ORANGE: str = "#f97316"     # Orange-500 - Accent orange
    
    # Semantic Colors (Status Indicators)
    SUCCESS_GREEN: str = "#22c55e"     # Green-500
    WARNING_YELLOW: str = "#eab308"    # Yellow-500
    ERROR_RED: str = "#ef4444"         # Red-500
    INFO_BLUE: str = "#3b82f6"         # Blue-500
    
    # Neutral Colors (Grays)
    BG_DARK: str = "#0f172a"           # Slate-900 - Main background
    BG_DARKER: str = "#020617"         # Slate-950 - Deepest background
    BG_CARD: str = "#1e293b"           # Slate-800 - Card backgrounds
    BG_HOVER: str = "#334155"          # Slate-700 - Hover states
    
    # Text Colors
    TEXT_PRIMARY: str = "#f8fafc"      # Slate-50 - Main text
    TEXT_SECONDARY: str = "#cbd5e1"    # Slate-300 - Secondary text
    TEXT_MUTED: str = "#64748b"        # Slate-500 - Muted/disabled text
    TEXT_DARK: str = "#0f172a"         # Slate-900 - Dark text on light backgrounds
    
    # Border/Divider Colors
    BORDER_SUBTLE: str = "#334155"     # Slate-700 - Subtle borders
    BORDER_DEFAULT: str = "#475569"    # Slate-600 - Default borders
    BORDER_STRONG: str = "#94a3b8"     # Slate-400 - Strong borders
    
    # Gradient Endpoints (for gradient utilities)
    GRADIENT_START: str = "#06b6d4"    # Cyan start
    GRADIENT_END: str = "#d946ef"      # Fuchsia end

    # Medal Colors (mirror the historical styles.tcss $color-gold/silver/bronze)
    GOLD: str = "#eab308"              # Gold rank
    SILVER: str = "#a1a1aa"            # Silver rank
    BRONZE: str = "#cd7f32"            # Bronze rank
    
    @classmethod
    def get_rgb(cls, hex_color: str) -> Tuple[int, int, int]:
        """
        Convert a hex color string to RGB tuple.
        
        Args:
            hex_color: Hex color string (e.g., '#06b6d4')
            
        Returns:
            Tuple of (R, G, B) values
        """
        hex_color = hex_color.lstrip('#')
        return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))
    
    @classmethod
    def get_css_rgb(cls, hex_color: str) -> str:
        """
        Convert a hex color string to CSS rgb() format.

        Args:
            hex_color: Hex color string (e.g., '#06b6d4')

        Returns:
            CSS rgb() string (e.g., 'rgb(6, 182, 212)')
        """
        r, g, b = cls.get_rgb(hex_color)
        return f"rgb({r}, {g}, {b})"

@dataclass(frozen=True)
class SpacingScale:
    """
    Consistent spacing scale based on 2px base unit.
    All margins and paddings should use these values.
    """
    SPACING_XS: int = 1      # Extra small - minimal spacing
    SPACING_SM: int = 2      # Small - compact elements
    SPACING_MD: int = 4      # Medium - standard spacing
    SPACING_LG: int = 8      # Large - generous spacing
    SPACING_XL: int = 16     # Extra large - section dividers
    SPACING_2XL: int = 32    # Two extra large - major sections
    
    @classmethod
    def get(cls, size_name: str) -> int:
        """
        Get spacing value by name.
        
        Args:
            size_name: One of SPACING_XS, SPACING_SM, etc.
            
        Returns:
            Spacing value in pixels
        """
        return getattr(cls, size_name)
    
    @classmethod
    def double(cls, base_size: int) -> int:
        """
        Double a spacing value (useful for margins).
        
        Args:
            base_size: Base spacing value from SpacingScale
            
        Returns:
            Doubled spacing value
        """
        return base_size * 2


@dataclass(frozen=True)
class Typography:
    """
    Typography tokens for consistent text styling.
    """
    # Font Weights
    FONT_LIGHT: int = 300
    FONT_NORMAL: int = 400
    FONT_MEDIUM: int = 500
    FONT_SEMIBOLD: int = 600
    FONT_BOLD: int = 700
    FONT_EXTRABOLD: int = 800
    
    # Font Sizes (in pixels)
    TEXT_XS: int = 12        # Extra small - captions, hints
    TEXT_SM: int = 14        # Small - secondary text
    TEXT_MD: int = 16        # Medium - body text
    TEXT_LG: int = 18        # Large - headings
    TEXT_XL: int = 20        # Extra large - section headers
    TEXT_2XL: int = 24       # Two extra large - page titles
    TEXT_3XL: int = 30       # Three extra large - hero text
    
    @classmethod
    def get_weight(cls, weight_name: str) -> int:
        """
        Get font weight by name.
        
        Args:
            weight_name: One of FONT_LIGHT, FONT_NORMAL, etc.
            
        Returns:
            Font weight value
        """
        return getattr(cls, weight_name)
    
    @classmethod
    def get_size(cls, size_name: str) -> int:
        """
        Get font size by name.
        
        Args:
            size_name: One of TEXT_XS, TEXT_SM, etc.
            
        Returns:
            Font size in pixels
        """
        return getattr(cls, size_name)


# =============================================================================
# 80s ARCADE THEME SYSTEM (PLAN.md §3.1, chunks UX-1..UX-3)
# =============================================================================


@dataclass(frozen=True)
class ArcadePalette:
    """80s arcade palette: neon-on-black-violet CRT look (PLAN.md §3.1)."""

    # Primary Brand Colors
    PRIMARY_CYAN: str = "#ff2a6d"      # Neon magenta (primary action color)
    PRIMARY_DARK: str = "#d4145a"      # Dark magenta
    PRIMARY_BLUE: str = "#05d9e8"      # Electric cyan-blue

    # Accent Colors
    ACCENT_MAGENTA: str = "#ff2a6d"    # Neon magenta
    ACCENT_PINK: str = "#ff6ec7"       # Neon pink
    ACCENT_PURPLE: str = "#b026ff"     # Hot purple
    ACCENT_YELLOW: str = "#ffe600"     # Neon yellow
    ACCENT_ORANGE: str = "#ff9900"     # Neon orange

    # Semantic Colors (Status Indicators)
    SUCCESS_GREEN: str = "#39ff14"     # Neon green
    WARNING_YELLOW: str = "#ffe600"    # Neon yellow
    ERROR_RED: str = "#ff073a"         # Neon red
    INFO_BLUE: str = "#05d9e8"         # Electric cyan-blue

    # Neutral Colors (deep-space black-violet)
    BG_DARK: str = "#0d021e"           # Main background
    BG_DARKER: str = "#060111"         # Deepest background
    BG_CARD: str = "#1b0b36"           # Card backgrounds
    BG_HOVER: str = "#2e1457"          # Hover states

    # Text Colors (lavender-white family)
    TEXT_PRIMARY: str = "#f2eaff"      # Main text (17.2:1 on BG_DARK)
    TEXT_SECONDARY: str = "#cbb8f5"    # Secondary text (11.2:1)
    TEXT_MUTED: str = "#8578aa"        # Muted (5.0:1 — WCAG AA; the plan's
                                       # #7a6f9b measured 4.4:1, bumped for AA)
    TEXT_DARK: str = "#0d021e"         # Dark text on light backgrounds

    # Border/Divider Colors
    BORDER_SUBTLE: str = "#b026ff"     # Hot purple — panel borders (4.4:1, border-grade)
    BORDER_DEFAULT: str = "#05d9e8"    # Neon cyan — input borders
    BORDER_STRONG: str = "#ff2a6d"     # Neon magenta — strong borders

    # Gradient Endpoints (magenta -> cyan)
    GRADIENT_START: str = "#ff2a6d"    # Magenta start
    GRADIENT_END: str = "#05d9e8"      # Cyan end

    # Medal Colors
    GOLD: str = "#ffcc00"              # Gold rank
    SILVER: str = "#d8d8f0"            # Silver rank
    BRONZE: str = "#ff9e5e"            # Bronze rank


@dataclass(frozen=True)
class HighContrastPalette:
    """WCAG-AAA-oriented palette: pure #000/#fff with yellow+cyan accents.

    No dim-only states: every text token keeps >= 7:1 contrast on black
    (asserted in tests/test_theme_tokens.py). Redundant coding (glyphs,
    bold) is added by the UI chunks (UX-6/UX-15).
    """

    # Primary Brand Colors
    PRIMARY_CYAN: str = "#ffff00"      # Yellow primary (19.6:1 on black)
    PRIMARY_DARK: str = "#ffff00"      # No dim variants in high-contrast
    PRIMARY_BLUE: str = "#00ffff"      # Cyan (16.7:1)

    # Accent Colors (yellow + cyan only, per PLAN §3.1)
    ACCENT_MAGENTA: str = "#ffff00"
    ACCENT_PINK: str = "#00ffff"
    ACCENT_PURPLE: str = "#ffff00"
    ACCENT_YELLOW: str = "#ffff00"
    ACCENT_ORANGE: str = "#00ffff"

    # Semantic Colors
    SUCCESS_GREEN: str = "#00ff00"     # 15.3:1
    WARNING_YELLOW: str = "#ffff00"
    ERROR_RED: str = "#ff6e6e"         # 7.7:1 — the neon #ff073a only reaches 5.3:1
    INFO_BLUE: str = "#00ffff"

    # Neutral Colors
    BG_DARK: str = "#000000"
    BG_DARKER: str = "#000000"
    BG_CARD: str = "#0a0a0a"           # Panels separated by borders, not fills
    BG_HOVER: str = "#262626"          # Transient hover state only

    # Text Colors (no dim states)
    TEXT_PRIMARY: str = "#ffffff"      # 21:1
    TEXT_SECONDARY: str = "#ffffff"
    TEXT_MUTED: str = "#f0f0f0"        # 18.4:1 — "muted" stays readable
    TEXT_DARK: str = "#000000"

    # Border/Divider Colors
    BORDER_SUBTLE: str = "#ffffff"
    BORDER_DEFAULT: str = "#ffffff"
    BORDER_STRONG: str = "#ffff00"

    # Gradient Endpoints
    GRADIENT_START: str = "#ffff00"
    GRADIENT_END: str = "#00ffff"

    # Medal Colors
    GOLD: str = "#ffff00"              # Gold rank
    SILVER: str = "#ffffff"            # Silver rank
    BRONZE: str = "#ff9900"            # Bronze rank (9.8:1)


# Maps every palette attribute to its TCSS variable name (without '$').
# All three palettes share identical field names (asserted in tests).
TOKEN_VARIABLE_MAP: dict[str, str] = {
    "PRIMARY_CYAN": "color-primary",
    "PRIMARY_DARK": "color-primary-dark",
    "PRIMARY_BLUE": "color-primary-blue",
    "ACCENT_MAGENTA": "color-accent-magenta",
    "ACCENT_PINK": "color-accent-pink",
    "ACCENT_PURPLE": "color-accent-purple",
    "ACCENT_YELLOW": "color-accent-yellow",
    "ACCENT_ORANGE": "color-accent-orange",
    "SUCCESS_GREEN": "color-success",
    "WARNING_YELLOW": "color-warning",
    "ERROR_RED": "color-error",
    "INFO_BLUE": "color-info",
    "BG_DARK": "bg-dark",
    "BG_DARKER": "bg-darker",
    "BG_CARD": "bg-card",
    "BG_HOVER": "bg-hover",
    "TEXT_PRIMARY": "text-primary",
    "TEXT_SECONDARY": "text-secondary",
    "TEXT_MUTED": "text-muted",
    "TEXT_DARK": "text-dark",
    "BORDER_SUBTLE": "border-subtle",
    "BORDER_DEFAULT": "border-default",
    "BORDER_STRONG": "border-strong",
    "GRADIENT_START": "gradient-start",
    "GRADIENT_END": "gradient-end",
    "GOLD": "color-gold",
    "SILVER": "color-silver",
    "BRONZE": "color-bronze",
}


def palette_to_variables(
    palette: ColorPalette | ArcadePalette | HighContrastPalette,
) -> dict[str, str]:
    """Map a palette's attributes to TCSS variable names (no leading '$')."""
    return {
        TOKEN_VARIABLE_MAP[name]: getattr(palette, name)
        for name in TOKEN_VARIABLE_MAP
    }


# Structural (non-color) chrome tokens. These drive borders/rules that must
# differ per theme; 'classic' neutralizes them to the pre-theme appearance.
ARCADE_STRUCTURAL_VARIABLES: dict[str, str] = {
    "arc-frame": "heavy",              # Cabinet frame around every screen
    "arc-frame-color": "#ff2a6d",      # Neon magenta frame
    "arc-header-rule": "heavy",        # Rule under the shared app header
    "arc-header-rule-color": "#05d9e8",
    "arc-focus-frame": "heavy",        # Focus-visible border style
    "arc-focus": "#05d9e8",            # Neon cyan focus glow
    "arc-panel-frame": "double",       # .pixel-border / .neon-panel frames
    "arc-panel-color": "#b026ff",
    "arc-title": "#05d9e8",            # .neon-title color
}

CLASSIC_STRUCTURAL_VARIABLES: dict[str, str] = {
    "arc-frame": "none",               # Byte-identical to the pre-theme app
    "arc-frame-color": "#475569",
    "arc-header-rule": "none",
    "arc-header-rule-color": "#475569",
    "arc-focus-frame": "tall",         # Mirrors the built-in Input/Button focus
    # Nested variable refs (e.g. "$border") do NOT resolve inside the
    # pre-populated variable pool (single-pass substitution in
    # textual/css/parse.py), so this is the literal textual-dark $border.
    "arc-focus": "#0178D4",
    "arc-panel-frame": "heavy",
    "arc-panel-color": "#475569",
    "arc-title": "#f8fafc",
}

HIGH_CONTRAST_STRUCTURAL_VARIABLES: dict[str, str] = {
    "arc-frame": "heavy",
    "arc-frame-color": "#ffff00",
    "arc-header-rule": "heavy",
    "arc-header-rule-color": "#ffff00",
    "arc-focus-frame": "heavy",
    "arc-focus": "#00ffff",
    "arc-panel-frame": "double",
    "arc-panel-color": "#ffffff",
    "arc-title": "#ffff00",
}

CLASSIC_THEME_VARIABLES: dict[str, str] = {
    **palette_to_variables(ColorPalette()),
    **CLASSIC_STRUCTURAL_VARIABLES,
}
ARCADE_THEME_VARIABLES: dict[str, str] = {
    **palette_to_variables(ArcadePalette()),
    **ARCADE_STRUCTURAL_VARIABLES,
}
HIGH_CONTRAST_THEME_VARIABLES: dict[str, str] = {
    **palette_to_variables(HighContrastPalette()),
    **HIGH_CONTRAST_STRUCTURAL_VARIABLES,
}

THEME_NAMES: tuple[str, ...] = ("arcade", "high-contrast", "classic")
DEFAULT_THEME_NAME: str = "arcade"

# The 'classic' theme mirrors Textual's built-in "textual-dark" color system so
# built-in widgets (Header, Button variants, Footer, ProgressBar, ...) render
# byte-identically to the pre-theme app, which ran on DEFAULT_THEME=textual-dark.
_CLASSIC_COLOR_SYSTEM: dict[str, str] = {
    "primary": "#0178D4",
    "secondary": "#004578",
    "accent": "#ffa62b",
    "warning": "#ffa62b",
    "error": "#ba3c5b",
    "success": "#4EBF71",
    "foreground": "#e0e0e0",
}


def build_themes() -> dict[str, Theme]:
    """Build the three registered WowFactor themes (PLAN.md UX-1).

    Returns:
        Dict keyed by theme name: 'arcade' (default, 80s neon),
        'high-contrast' (WCAG-AAA-oriented), 'classic' (pre-theme palette,
        verbatim regression/a11y fallback).
    """
    return {
        "arcade": Theme(
            name="arcade",
            primary="#ff2a6d",         # Neon magenta
            secondary="#b026ff",       # Hot purple
            accent="#05d9e8",          # Neon cyan
            warning="#ffe600",         # Neon yellow
            error="#ff073a",           # Neon red
            success="#39ff14",         # Neon green
            foreground="#f2eaff",      # Lavender white
            background="#0d021e",      # Deep-space black-violet
            surface="#160829",
            panel="#1b0b36",
            dark=True,
            variables=dict(ARCADE_THEME_VARIABLES),
        ),
        "high-contrast": Theme(
            name="high-contrast",
            primary="#ffff00",         # Yellow
            secondary="#00ffff",       # Cyan
            accent="#00ffff",
            warning="#ffff00",
            error="#ff6e6e",           # AAA-safe red
            success="#00ff00",
            foreground="#ffffff",
            background="#000000",
            surface="#0a0a0a",
            panel="#0a0a0a",
            dark=True,
            variables=dict(HIGH_CONTRAST_THEME_VARIABLES),
        ),
        "classic": Theme(
            name="classic",
            dark=True,
            variables=dict(CLASSIC_THEME_VARIABLES),
            **_CLASSIC_COLOR_SYSTEM,
        ),
    }


# =============================================================================
# WCAG contrast math (pure functions — asserted in tests/test_theme_tokens.py)
# =============================================================================


def _srgb_channel(value: int) -> float:
    """Linearize an 8-bit sRGB channel value (WCAG 2.x definition)."""
    c = value / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    """Relative luminance of a #rrggbb color (WCAG 2.x)."""
    hex_color = hex_color.lstrip("#")
    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)
    return (
        0.2126 * _srgb_channel(r)
        + 0.7152 * _srgb_channel(g)
        + 0.0722 * _srgb_channel(b)
    )


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG contrast ratio between two #rrggbb colors (1.0 .. 21.0)."""
    lum_a = relative_luminance(foreground)
    lum_b = relative_luminance(background)
    lighter, darker = max(lum_a, lum_b), min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)

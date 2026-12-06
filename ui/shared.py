#!/usr/bin/env python3
"""
Shared UI components for WowFactor TUI Application.
This module contains reusable components that don't depend on other UI modules,
avoiding circular import issues.

R-14 (work/plans/UI_REVAMP.md §2): the theme-aware token consumption helpers
live here so screens can resolve design tokens from the ACTIVE theme at
runtime. Rich markup cannot resolve `$variable` names (verified at runtime:
`[color-success]` paints nothing), and Textual 8.2.8 has no per-cell style
hook for DataTable — so theme-aware colored text is built by reading hex
values out of ``app.theme_variables`` and emitting them as markup. The palette
in ui/theme.py remains the single source of truth; nothing here hardcodes a
color.
"""

from typing import List, Mapping

from textual.widgets import Static

# Import theme system for centralized design tokens
from ui.theme import CLASSIC_THEME_VARIABLES

# --- Gradient and Color Definitions (UI assets) ---
#: Token order for the header rainbow ramp. Resolved per active theme, so the
#: header visibly differs across arcade / high-contrast / classic (the old
#: module-level RETRO_GRADIENT_COLORS read classic hexes and was byte-identical
#: in all three themes — audit DESIGN_SYSTEM item 6).
GRADIENT_TOKEN_ORDER: tuple[str, ...] = (
    "gradient-start",
    "color-accent-magenta",
    "color-accent-purple",
    "color-accent-pink",
    "color-accent-orange",
    "gradient-end",
)


def gradient_ramp(variables: Mapping[str, str]) -> List[str]:
    """Ordered hex ramp for :func:`colorize_text_gradient` from theme vars.

    Args:
        variables: A theme variable mapping (``app.theme_variables`` or one of
            the ``*_THEME_VARIABLES`` dicts in :mod:`ui.theme`).

    Returns:
        Hex colors in ramp order; empty if the mapping has none of them.
    """
    return [variables[token] for token in GRADIENT_TOKEN_ORDER if token in variables]


def app_gradient_ramp(app) -> List[str]:
    """The header rainbow ramp for an app's CURRENTLY ACTIVE theme."""
    variables = getattr(app, "theme_variables", None) or {}
    return gradient_ramp(variables)


def theme_token(app, name: str) -> str:
    """Resolve one design token (``color-delta-up``, ``space-2``, ...) from the
    app's active theme, falling back to the classic pool then to the token map.

    This is the Python-side consumption path for the design system: markup and
    inline styles must never hardcode a hex that the palette already owns.
    """
    variables = getattr(app, "theme_variables", None) or {}
    if name in variables:
        return variables[name]
    return CLASSIC_THEME_VARIABLES.get(name, "#888888")


def colorize_text_gradient(text: str, colors: List[str]) -> str:
    """Simple colorize function for Textual's rich content."""
    if not colors:
        return text
    num_colors = len(colors)
    colored_chars = []
    for i, char in enumerate(text):
        if char.isspace():
            colored_chars.append(char)
        else:
            color = colors[i % num_colors]
            colored_chars.append(f"[{color}]{char}[/{color}]")
    return "".join(colored_chars)


class WowFactorHeader(Static):
    """
    Header widget displaying the application title and version.
    Used across multiple screens for consistent branding.

    The rainbow ramp is resolved from the active theme inside ``render()``, so
    the header re-resolves on EVERY render — switching ``app.theme`` repaints
    it without any screen cooperation (R-14 requirement: the header must
    actually differ per theme, verified in tests/test_design_system.py). The
    old implementation baked classic-palette hexes into the markup once at
    ``update_title()`` time, which made all three themes byte-identical.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._title = ""

    def _render_header(self, dynamic_text: str) -> str:
        ramp = app_gradient_ramp(self.app)
        gradient_text = colorize_text_gradient(dynamic_text, ramp)
        primary = theme_token(self.app, "color-primary")
        return f"[bold {primary}]WowFactor Benchmark Utility[/]  |  {gradient_text}"

    def update_title(self, new_title: str) -> None:
        self._title = new_title
        self.update(new_title)
        self.refresh()

    def render(self):
        # Re-resolve theme tokens per render (see class docstring).
        from rich.text import Text

        markup = self._render_header(self._title)
        return Text.from_markup(markup) if markup else Text("")
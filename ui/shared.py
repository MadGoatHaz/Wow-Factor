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

import logging
from typing import List, Mapping

from textual.widgets import Static

logger = logging.getLogger(__name__)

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

#: FIX-S07 — ordered fallbacks for :func:`theme_token`, tried IN THIS ORDER
#: against the ACTIVE theme only. Every entry is a token all three palettes
#: define (asserted by tests/test_launcher_deps_batch.py), so a miss can never
#: pull a colour from another theme's palette. ``text-primary`` leads because
#: it is the least semantically loaded: it is "some readable text colour",
#: which is the right answer for an arbitrary unresolved token.
_TOKEN_FALLBACK_ORDER: tuple[str, ...] = (
    "text-primary",
    "color-primary",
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
    """Resolve one design token from the app's ACTIVE theme.

    FIX-S07 — the fallback chain was a silent contrast lie. The old body was:

        variables = getattr(app, "theme_variables", None) or {}
        if name in variables:
            return variables[name]
        return CLASSIC_THEME_VARIABLES.get(name, "#888888")

    So under ``high-contrast`` — the theme whose whole purpose is to clear
    WCAG AAA — any token missing from the ACTIVE palette silently rendered a
    CLASSIC hex, or the hardcoded neutral ``#888888``. Probed at runtime
    (work/scratch/launcher_deps/probe_suspects_before.log, S-07): removing
    ``color-primary`` from the high-contrast palette made ``theme_token``
    return ``#06b6d4``, the classic value, with nothing logged and no test
    noticing. The palette-level AAA claim is measured on the palette, so a
    runtime substitution invalidates a guarantee the suite believes it holds.

    Now the ACTIVE theme is the only source. A miss is LOUD (an ERROR naming
    the token and the theme) and resolves to a token that demonstrably EXISTS
    in the active palette, so the rendered colour is always one the theme
    actually authored and always one the contrast suite measured. It never
    reaches into another theme's palette.
    """
    variables = getattr(app, "theme_variables", None) or {}
    if name in variables:
        return variables[name]
    # FIX-S07: never cross palettes. Pick a fallback that the ACTIVE theme
    # owns, so the colour is one the theme authored and the suite measured.
    for candidate in _TOKEN_FALLBACK_ORDER:
        if candidate in variables:
            logger.error(
                "theme_token(%r) is MISSING from the active theme; falling "
                "back to %r. This is a palette gap, not a design choice — the "
                "active theme must define every token ui/ consumes.",
                name, candidate)
            return variables[candidate]
    logger.error(
        "theme_token(%r) is MISSING from the active theme and the theme "
        "defines no known fallback token at all; returning an empty style.",
        name)
    return ""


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
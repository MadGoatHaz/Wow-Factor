"""MainMenuScreen — the front door (plan §4.1).

R-04..R-13 consolidation: the menu now links EVERY reachable screen (run /
scores / compare / insights / profiles / settings / help) — audit C6 requires
every registered screen to be reachable from here. The vestigial
``Awaiting command>`` Static (``#command_prompt``) is deleted; the status strip
replaces it with real data from the typed ``ResultIndex`` (threaded worker,
``SCANNING…`` until it resolves — R-05).

Empty state: zero valid results → the strip reads ``NO RESULTS YET — run a
benchmark to begin`` and the result-dependent VIEW/DATA buttons render
disabled with a ``requires ≥1 result`` hint (plan §4.1).

``escape`` opens the quit ``ConfirmModal`` (plan §4.1 bindings); ``q``/
``ctrl+q`` quit directly.
"""

from textual.app import ComposeResult
from textual.containers import Container, VerticalScroll
from textual.widgets import Button, Footer, Static

# Import shared components to avoid circular imports
from ui.shared import WowFactorHeader

# R-14: the front door banner uses the README figlet block as a Static
# (AsciiLogo does NOT exist in Textual 8.2.8 — runtime-verified ImportError).
_BANNER_FIGLET = r"""
 __      __               ___________              __
/  \    /  \______  _  __ \_   _____/____    _____/  |_  ___________
\   \/\/   /  _ \ \/ \/ /  |    __) \__  \ _/ ___\   __\/  _ \_  __ \
 \        (  <_> )     /   |     \   / __ \\  \___|  | (  <_> )  | \/
  \__/\  / \____/ \/\_/    \___  /  (____  /\___  >__|  \____/|__|
       \/                      \/        \/     \/
"""
BANNER_FIGLET = _BANNER_FIGLET.strip("\n")

#: CRT dither section rule (PLAN §2.5).
SCANLINE_RULE = "▓▒░" * 20

# R-03 (audit C4): invalid-file counting goes through the typed ResultIndex
# contract in core.results — no inline json scan, no hand-rolled schema check.
from core.results import get_index, schema_version_label

from .base_screen import BaseScreen
from .confirmation import ConfirmModal

#: Buttons that require at least one valid result (disabled when empty).
_RESULT_DEPENDENT_BUTTONS = ("nav_scores", "nav_compare", "nav_insights")


class MainMenuScreen(BaseScreen):
    #: ``b``/``escape`` open the quit confirm: the menu is the ROOT screen,
    #: so there is no "back" — the inherited ``b``→go_back binding is replaced
    #: (same-key subclass override, runtime-verified) to keep the footer
    #: honest about what the keys do.
    #:
    #: F-4 (CLOSE-OUT): this override is ALSO the load-bearing reason Textual's
    #: auto-pushed blank default screen (screen_stack[0], under the menu) is
    #: unreachable by user action — with no go_back binding here, nothing pops
    #: the menu onto the blank default. Do not add a go_back binding to this
    #: screen without re-running
    #: tests/test_closeout_fixes.py::TestF4BlankDefaultScreenUnreachable.
    BINDINGS = [
        ("ctrl+q", "quit_app", "Quit"),
        ("b", "quit_confirm", "Exit"),
        ("escape", "quit_confirm", "Exit"),
    ]

    def compose(self) -> ComposeResult:
        # VerticalScroll: the banner + 8 action buttons + section rules exceed
        # a 32-row terminal (the pre-revamp menu had the same latent overflow
        # — nothing ever clicked its lower buttons). Scrolling keeps every
        # action reachable at any terminal size.
        with VerticalScroll(classes="main-menu-container"):
            yield WowFactorHeader(id="app-header")
            with Container(classes="pixel-border"):
                yield Static(BANNER_FIGLET, classes="neon-title menu-banner")
            yield Static(SCANLINE_RULE, classes="scanline-rule")
            yield Static("SCANNING…", id="status_strip")
            # FIX-D10: class-toggled only. ``.form-error`` is ``display: none``
            # in styles.tcss until ``.visible`` flips it, and an inline style
            # attribute BEATS a class rule — the mount-time ``display = False``
            # this replaced made ``add_class("visible")`` a permanent no-op, so
            # the "requires ≥1 result" hint was written and never painted
            # (runtime-measured: probe_before2.log P2a).
            #
            # It also sits DIRECTLY BELOW the status strip it explains, not at
            # the foot of the menu. The menu is a VerticalScroll whose content
            # is ~74 rows in a 29-row viewport at 120x32 (measured), so a hint
            # at the bottom was reachable only by scrolling — un-hidden, but
            # still not seen. Adjacent to "NO RESULTS YET" it is in the fold.
            yield Static("", id="empty_hint", classes="form-error")
            # MENU-CENTER: the grid is wrapped in a full-width centering
            # container so the grid is its SOLE child. Textual only honours
            # ``align-horizontal: center`` on a max-width child when that child
            # has NO full-width siblings (runtime-measured:
            # work/scratch/menu_center/probe_grid_specs.py — with a full-width
            # sibling present the grid pinned to x=3 under any width spec). The
            # scroll's other children (header / banner / rules / status) are all
            # full width, so aligning the grid against them directly could never
            # center it; the wrapper isolates the grid so it centers on its own.
            with Container(classes="menu-grid-wrap"):
                with Container(classes="menu-grid neon-panel"):
                    yield Static("RUN", classes="section-title")
                    yield Button("Run Benchmark", id="nav_run", variant="primary",
                                 classes="action-btn")
                    yield Static(SCANLINE_RULE, classes="scanline-rule")
                    yield Static("VIEW", classes="section-title")
                    yield Button("Scores & Rankings", id="nav_scores",
                                 variant="primary", classes="action-btn")
                    yield Button("Compare CPUs", id="nav_compare", variant="primary",
                                 classes="action-btn")
                    yield Button("Insights (Distribution / Trend / Stats)",
                                 id="nav_insights", variant="primary",
                                 classes="action-btn")
                    yield Static(SCANLINE_RULE, classes="scanline-rule")
                    yield Static("DATA", classes="section-title")
                    yield Button("Profiles", id="nav_profiles", variant="primary",
                                 classes="action-btn")
                    yield Button("Settings", id="nav_settings", variant="primary",
                                 classes="action-btn")
                    yield Static(SCANLINE_RULE, classes="scanline-rule")
                    yield Static("SYSTEM", classes="section-title")
                    yield Button("Help", id="nav_help", variant="default",
                                 classes="action-btn")
                    yield Button("Quit", id="nav_quit", variant="default",
                                 classes="action-btn")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title(
            "BENCHMARK INTERFACE"
        )
        # R-05: threaded worker; the strip shows SCANNING… until it resolves.
        self.run_worker(
            self._load_counts, thread=True, group="data_loading", exclusive=True
        )

    def _load_counts(self) -> None:
        try:
            index = get_index()
            index.refresh()
            counts = index.counts()
        except Exception:
            self.app.call_from_thread(self._render_strip_error)
            return
        self.app.call_from_thread(self._render_strip, counts)

    def _render_strip_error(self) -> None:
        self.query_one("#status_strip", Static).update(
            "✘ Could not scan benchmark results"
        )

    def _render_strip(self, counts) -> None:
        strip = self.query_one("#status_strip", Static)
        hint = self.query_one("#empty_hint", Static)
        if counts.valid == 0:
            strip.update("NO RESULTS YET — run a benchmark to begin")
            # Empty state (plan §4.1): result-dependent sections disabled.
            for button_id in _RESULT_DEPENDENT_BUTTONS:
                self.query_one(f"#{button_id}", Button).disabled = True
            hint.update("Scores / Compare / Insights require ≥1 result")
            hint.add_class("visible")
            return
        # FIX-D10: the hint is hidden by REMOVING THE CLASS, never by setting
        # ``display`` — a re-scan that goes non-empty -> empty -> non-empty must
        # be able to hide it again, and an inline attribute could not.
        hint.remove_class("visible")
        last = counts.last_timestamp or "—"
        # CLOSE-OUT §3.3: the scale belongs in the front-door strip. Stating
        # "4056 runs" with no qualifier is the exact wording that lets a user
        # believe their hardware changed speed, because R-17 makes the two
        # scales 1.08x-6x apart for identical hardware.
        scales = getattr(counts, "scales", None) or {}
        if len(scales) > 1:
            scale_text = " · ".join(
                f"{count} {schema_version_label(version)}"
                for version, count in scales.items()
            )
        elif scales:
            version = next(iter(scales))
            scale_text = f"{scales[version]} {schema_version_label(version)}"
        else:
            scale_text = f"{counts.valid} runs"
        strip.update(
            f"{scale_text} · {counts.unique_cpus} CPUs · "
            f"{counts.unique_platforms} platforms · last run {last}"
        )

    # ------------------------------------------------------------ navigation

    def action_quit_confirm(self) -> None:
        """escape — the quit ConfirmModal (plan §4.1)."""
        self.app.push_screen(
            ConfirmModal(
                title="EXIT WOWFACTOR",
                body="Exit the application?",
                confirm_label="Exit",
                action="QUIT",
            )
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        event.stop()
        if button_id == "nav_run":
            self.navigation.navigate_to("run")
        elif button_id == "nav_scores":
            self.navigation.navigate_to("scores")
        elif button_id == "nav_compare":
            self.navigation.navigate_to("compare")
        elif button_id == "nav_insights":
            self.navigation.navigate_to("insights")
        elif button_id == "nav_profiles":
            self.navigation.navigate_to("profiles")
        elif button_id == "nav_settings":
            self.navigation.navigate_to("settings")
        elif button_id == "nav_help":
            self.navigation.navigate_to("help")
        elif button_id == "nav_quit":
            self.action_quit_app()
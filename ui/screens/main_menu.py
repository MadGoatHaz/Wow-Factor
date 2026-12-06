from textual.app import ComposeResult
from textual.widgets import Button, Footer, Static
from textual.containers import Container

# Import shared components to avoid circular imports
from ui.shared import WowFactorHeader

# R-14: the front door was entirely unstyled. Display-level banner uses the
# README figlet block (AsciiLogo does NOT exist in Textual 8.2.8 — verified at
# runtime: `from textual.widgets import AsciiLogo` raises ImportError), so the
# banner is a Static with the block lettering as content. Section separators
# are ▓▒░ dither rules (.scanline-rule), zero perf cost.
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
from core.results import get_index

from .base_screen import BaseScreen


class MainMenuScreen(BaseScreen):
    BINDINGS = [
        ("q", "quit_app", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        with Container(classes="main-menu-container"):
            yield WowFactorHeader(id="app-header")
            with Container(classes="pixel-border"):
                yield Static(BANNER_FIGLET, classes="neon-title menu-banner")
            yield Static(SCANLINE_RULE, classes="scanline-rule")
            with Container(classes="menu-grid neon-panel"):
                yield Button("Run New Benchmark", id="run_single_benchmark", variant="primary", classes="action-btn")
                yield Button("Run Batch Benchmark", id="run_batch_benchmark", variant="primary", classes="action-btn")
                yield Static(SCANLINE_RULE, classes="scanline-rule")
                yield Button("View Best Score per Machine", id="view_best_scores", variant="primary", classes="action-btn")
                yield Button("Compare a Specific CPU", id="compare_cpu", variant="primary", classes="action-btn")
                yield Button("View All Scores (Full List)", id="view_all_scores", variant="primary", classes="action-btn")
                yield Button("View Analytics", id="view_analytics", variant="primary", classes="action-btn")
                yield Button("View Trends", id="view_trends", variant="primary", classes="action-btn")
                yield Static(SCANLINE_RULE, classes="scanline-rule")
                yield Button("Clear Invalid Scores", id="clear_invalid_confirm", variant="error", classes="action-btn")
                yield Static(SCANLINE_RULE, classes="scanline-rule")
                yield Button("Manage Profiles", id="manage_profiles", variant="primary", classes="action-btn")
                yield Button("Quit", id="quit_app", variant="default", classes="action-btn")
            yield Static("Awaiting command>", id="command_prompt")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#app-header", WowFactorHeader).update_title("BENCHMARK INTERFACE")

    def action_quit_app(self) -> None:
        self.app.exit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button presses on this screen."""
        if event.button.id == "quit_app":
            self.action_quit_app()
        elif event.button.id == "run_single_benchmark":
            self.navigation.navigate_to("run_single_benchmark")
            event.stop() # Stop event propagation
        elif event.button.id == "run_batch_benchmark":
            self.navigation.navigate_to("run_batch_benchmark")
            event.stop() # Stop event propagation
        elif event.button.id == "view_best_scores":
            self.navigation.navigate_to("view_best_scores")
            event.stop() # Stop event propagation
        elif event.button.id == "view_all_scores":
            self.navigation.navigate_to("view_all_scores")
            event.stop() # Stop event propagation
        elif event.button.id == "clear_invalid_confirm":
            # Count invalid + corrupt files via the typed index contract
            # (R-03: replaces an inline json.load scan that hand-rolled the
            # nested schema check; repeat clicks are now mtime-cached).
            index = get_index()
            index.refresh()
            counts = index.counts()
            self.navigation.navigate_to(
                "clear_invalid_confirm",
                invalid_count=counts.invalid + counts.corrupt,
            )
            event.stop() # Stop event propagation
        elif event.button.id == "manage_profiles":
            from core.config import config_manager, BenchmarkProfile
            profiles = config_manager.get_all_profiles()
            profile_names = list(profiles.keys())
            
            if not profile_names:
                self.navigation.navigate_to("profile_selection", create_new=True)
            else:
                self.navigation.navigate_to("profile_selection", profiles=profile_names)
            event.stop() # Stop event propagation
        elif event.button.id == "compare_cpu":
            self.navigation.navigate_to("compare_cpu")
            event.stop() # Stop event propagation
        elif event.button.id == "view_analytics":
            self.navigation.navigate_to("analytics")
            event.stop()
        elif event.button.id == "view_trends":
            self.navigation.navigate_to("trends_chart")
            event.stop()
        else: # For other buttons, replace direct prompt update with notification service
            self.navigation.notify(f"Command: {event.button.label} selected", type="info")
            event.stop() # Stop event propagation for other buttons too

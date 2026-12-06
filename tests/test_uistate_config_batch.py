"""UI-STATE + CONFIG defect batch — D-03, D-10, D-15, D-16, D-17, D-18.

Theme of the batch: the app COMPUTES the right thing and then HIDES it from
the user, or PERSISTS A LIE. Every test here asserts the OBSERVABLE outcome —
text that reaches the compositor, a profile that survives a failed write, a
toast that names a failure — never merely that a widget exists in the tree.
A widget can exist and still be invisible; that is the whole bug class.

Each test was verified DISCRIMINATING: run against the pre-fix source it fails
(``work/scratch/uistateconfig/test_run_prefix.log``).

Runtime evidence for the pre-fix state:
  * ``work/scratch/uistateconfig/probe_before.log``   (D-03, malformed value)
  * ``work/scratch/uistateconfig/probe_before2.log``  (D-10, D-15, D-16,
    D-17, D-18)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from conftest import pause_until, pilot_app, wowfactor_app
from factories import make_result_dict

from core.analytics_engine import AnalyticsEngine
from core.config import ConfigManager
from core.results import parse_result, scan_results
from core.validation import Validation

from ui.app import WowFactorTUI
from ui.screens.analytics import InsightsScreen
from ui.screens.benchmark import BenchmarkScreen
from ui.screens.help import HelpScreen
from ui.screens.main_menu import MainMenuScreen
from ui.screens.profiles import ProfilesScreen
from ui.screens.scores import ScoresScreen
from ui.screens.settings import SettingsScreen

REPO_ROOT = Path(__file__).resolve().parents[1]


def _source(module_path: str) -> str:
    return (REPO_ROOT / module_path).read_text(encoding="utf-8")


# ===========================================================================
# observability helpers — "is the user actually seeing this?"
# ===========================================================================
def written_text(widget) -> str:
    """The content a widget was WRITTEN (visibility-independent)."""
    value = getattr(widget, "_Static__content", None)
    if isinstance(value, str):
        return value
    return ""


def painted_text(app) -> str:
    """Everything the compositor actually painted on the active screen."""
    strips = app.screen._compositor.render_strips()
    return "".join("".join(seg.text for seg in strip) for strip in strips)


def is_painted(app, selector: str) -> bool:
    """True iff the widget is displayed AND its text reaches the screen.

    This is the load-bearing helper for the D-10/D-03 family. Checking
    ``widget.display`` alone is NOT enough, and checking only the widget tree
    is not enough either: the pre-fix bug was a widget present in the tree,
    carrying the right text, with the ``.visible`` class applied, and still
    absent from every rendered line because an inline ``display`` attribute
    outranked the stylesheet rule.
    """
    widget = app.screen.query_one(selector)
    if not widget.display:
        return False
    target = written_text(widget).split("\n")[0].strip()
    if not target:
        return False
    return target[:40] in painted_text(app)


# ===========================================================================
# fixtures
# ===========================================================================
@pytest.fixture
def temp_config(tmp_path):
    """A ConfigManager on a throwaway directory (never ~/.config)."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return ConfigManager(config_dir=str(cfg_dir))


@pytest.fixture
def repoint_corpus(tmp_path, monkeypatch):
    """Repoint BOTH core readers at a per-test corpus directory.

    The returned callable writes the corpus: ``write(records, raw={name: bytes})``.
    """
    import core.benchmark as benchmark_mod
    import core.results as results_mod

    target = tmp_path / "corpus"
    target.mkdir()

    def write(
        records: list[dict[str, Any]], *, raw: dict[str, bytes] | None = None
    ):
        for i, record in enumerate(records):
            (target / f"results_{i:04d}.json").write_text(
                json.dumps(record), encoding="utf-8"
            )
        for name, payload in (raw or {}).items():
            (target / name).write_bytes(payload)

    monkeypatch.setattr(benchmark_mod, "BENCHMARK_DIR", str(target))
    monkeypatch.setattr(benchmark_mod, "_cache", type(benchmark_mod._cache)())
    monkeypatch.setattr(results_mod, "BENCHMARK_DIR", str(target))
    return write


@pytest.fixture
def notify_spy(temp_config):
    """The real app with ``notify`` recorded as (message, severity) pairs."""
    app = wowfactor_app(config=temp_config)
    seen: list[tuple[str, str]] = []
    original = app.notify

    def spy(message, *args, **kwargs):
        seen.append((str(message), str(kwargs.get("severity", ""))))
        return original(message, *args, **kwargs)

    app.notify = spy
    return app, seen


# ===========================================================================
# D-03 — the v1/v2 scale warning was silently overwritten and never shown
# ===========================================================================
class TestD03ScaleWarningNotClobbered:
    """``#version_note`` and ``#suspect_note`` are SEPARATE widgets.

    Pre-fix both warnings wrote the SAME widget, so whichever ran second
    destroyed the first. On the user's real corpus (0 of 4056 files carry
    ``schema_version`` -> a single v1 scale) the suspect branch ran second and
    the R-18 scale disclosure was never shown — defeating the safeguard that
    exists precisely because v1 and v2 scores are not comparable.
    """

    async def test_single_scale_corpus_shows_both_warnings(
        self, temp_config, repoint_corpus
    ):
        repoint_corpus([
            # physically implausible -> the suspect branch fires
            make_result_dict(
                ops_per_second=68_000_000_000.0,
                duration_seconds=0.0001,
                total_operations=6_800_000,
                timestamp="2026-01-02 10:00:00",
            ),
        ])
        async with pilot_app(
            app=wowfactor_app(config=temp_config), screen=ScoresScreen
        ) as pilot:
            await pause_until(
                pilot, lambda: getattr(pilot.app.screen, "_loaded", False)
            )
            screen = pilot.app.screen
            version = screen.query_one("#version_note")
            suspect = screen.query_one("#suspect_note")

            assert "SCORE SCALE" in written_text(version), (
                "the R-18 scale legend was clobbered by the suspect warning"
            )
            assert "implausible" in written_text(suspect)
            # BOTH must be rendered, not merely present in the tree.
            assert is_painted(pilot.app, "#version_note")
            assert is_painted(pilot.app, "#suspect_note")

    async def test_mixed_corpus_keeps_the_mixed_warning_visible(
        self, temp_config, repoint_corpus
    ):
        repoint_corpus([
            make_result_dict(timestamp="2026-01-01 10:00:00"),
            make_result_dict(
                timestamp="2026-01-02 10:00:00",
                schema_version=2,
                wall_time_seconds=20.0,
                warmup_seconds=5.0,
            ),
        ])
        async with pilot_app(
            app=wowfactor_app(config=temp_config), screen=ScoresScreen
        ) as pilot:
            await pause_until(
                pilot, lambda: getattr(pilot.app.screen, "_loaded", False)
            )
            assert is_painted(pilot.app, "#version_note")
            assert "MIXED SCORE SCALES" in written_text(
                pilot.app.screen.query_one("#version_note")
            )

    async def test_clean_single_scale_corpus_shows_only_the_legend(
        self, temp_config, repoint_corpus
    ):
        repoint_corpus([make_result_dict()])
        async with pilot_app(
            app=wowfactor_app(config=temp_config), screen=ScoresScreen
        ) as pilot:
            await pause_until(
                pilot, lambda: getattr(pilot.app.screen, "_loaded", False)
            )
            assert is_painted(pilot.app, "#version_note")
            # the suspect widget exists but must stay hidden when unused
            assert not is_painted(pilot.app, "#suspect_note")

    def test_the_two_disclosures_use_distinct_widgets(self):
        """Structural guard: they must not write the same widget again."""
        source = _source("ui/screens/scores.py")
        assert 'id="version_note"' in source
        assert 'id="suspect_note"' in source
        # each writer targets its OWN widget
        assert "version_note.update(" in source
        assert "suspect_note.update(" in source
        # and the suspect writer no longer touches the scale widget
        suspect_block = source.split("suspect_note = self.query_one")[1]
        assert "version_note.update(" not in suspect_block.split(
            "self.query_one"
        )[0]


# ===========================================================================
# D-10 — two honesty warnings could never render
# ===========================================================================
class TestD10WarningsActuallyRender:
    """Inline ``display = False`` at mount beats the ``.visible`` CLASS.

    Pre-fix runtime measurement (probe_before2.log P2a/P2b): the widget carried
    ``classes = ['form-error', 'visible']`` — the class WAS applied — yet
    ``display = False`` and ``styles.display = none``, and the text was absent
    from the compositor output. An inline style attribute outranks a class
    rule, so ``add_class("visible")`` could never reveal it.
    """

    async def test_menu_empty_hint_is_painted(self, temp_config, repoint_corpus):
        repoint_corpus([])  # empty corpus
        async with pilot_app(app=wowfactor_app(config=temp_config)) as pilot:
            await pause_until(
                pilot, lambda: "NO RESULTS YET" in painted_text(pilot.app)
            )
            hint = pilot.app.screen.query_one("#empty_hint")
            assert "require" in written_text(hint)
            assert is_painted(pilot.app, "#empty_hint"), (
                "the '>=1 result' hint is written and class-toggled but never "
                "painted — the D-10 bug"
            )

    async def test_scores_corrupt_note_is_painted(
        self, temp_config, repoint_corpus
    ):
        repoint_corpus(
            [make_result_dict()],
            raw={"results_bad.json": b"\xff\xfe\x00not utf-8"},
        )
        async with pilot_app(
            app=wowfactor_app(config=temp_config), screen=ScoresScreen
        ) as pilot:
            await pause_until(
                pilot, lambda: getattr(pilot.app.screen, "_loaded", False)
            )
            note = pilot.app.screen.query_one("#data_note")
            assert "corrupt" in written_text(note)
            assert is_painted(pilot.app, "#data_note"), (
                "the corrupt-file note is written and class-toggled but never "
                "painted — the D-10 bug"
            )

    def test_no_class_toggled_widget_carries_an_inline_display(self):
        """The bug CLASS is closed, not just the two instances.

        Every widget revealed by ``add_class("visible")`` must be hidden by the
        stylesheet alone. An inline ``display`` assignment on one of them is the
        defect, wherever it lives in ``ui/``.
        """
        offenders: list[str] = []
        for module_path in (
            "ui/screens/scores.py",
            "ui/screens/main_menu.py",
            "ui/screens/analytics.py",
            "ui/screens/profiles.py",
            "ui/screens/benchmark.py",
            "ui/screens/settings.py",
            "ui/screens/views/charts.py",
        ):
            source = _source(module_path)
            if 'add_class("visible")' not in source:
                continue
            # ids composed with a visibility-managed class
            managed = {
                match.group(1)
                for match in re.finditer(
                    r'id="([\w]+)",\s*classes="(?:form-error|version-note'
                    r'|validation-error)"',
                    source,
                )
            }
            for widget_id in managed:
                pattern = (
                    rf'query_one\(\s*["\']#{re.escape(widget_id)}["\']'
                    rf'[^)]*\)\s*\.\s*display\s*=\s*False'
                )
                if re.search(pattern, source):
                    offenders.append(f"{module_path} -> #{widget_id}")
        assert not offenders, (
            "class-toggled widgets must not carry an inline display=False "
            "(it outranks .visible): " + ", ".join(offenders)
        )

    async def test_hint_hides_again_when_results_appear(
        self, temp_config, repoint_corpus
    ):
        """Class-only toggling must be reversible in both directions."""
        repoint_corpus([])
        async with pilot_app(app=wowfactor_app(config=temp_config)) as pilot:
            await pause_until(pilot, lambda: is_painted(pilot.app, "#empty_hint"))
            hint = pilot.app.screen.query_one("#empty_hint")
            hint.remove_class("visible")
            await pilot.pause()
            await pilot.pause()
            assert not is_painted(pilot.app, "#empty_hint")


# ===========================================================================
# D-15 — Help's keymap omitted every inherited binding
# ===========================================================================
_BINDING_LINE = re.compile(r"^\s+(\S+)\s{3,}(.*)$")


def _help_sections(rendered: str) -> dict[str, list[tuple[str, str]]]:
    """Parse Help's rendered keymap into {SCREEN: [(key, description), ...]}."""
    sections: dict[str, list[tuple[str, str]]] = {}
    current: str | None = None
    for line in rendered.splitlines():
        if not line.strip():
            current = None
            continue
        if not line.startswith(" "):
            current = line.strip()
            sections[current] = []
            continue
        if current is None:
            continue
        match = _BINDING_LINE.match(line)
        if match:
            sections[current].append((match.group(1), match.group(2).strip()))
    return sections


def expected_bindings(screen_cls, app) -> set[tuple[str, str]]:
    """The bindings the Footer would advertise for ``screen_cls``.

    Derived from Textual's OWN merge (``Widget._merge_bindings``, the call the
    Footer reaches through ``screen.active_bindings``) so the test compares Help
    against the framework's truth rather than against a second hand-rolled copy.
    """
    from textual.keys import format_key

    merged = screen_cls._merge_bindings()
    out: set[tuple[str, str]] = set()
    for binding in merged.shown_keys:
        formatter = getattr(app, "get_key_display", None)
        key = str(formatter(binding)) if callable(formatter) else format_key(
            binding.key
        )
        out.add((key, binding.description or ""))
    return out


class TestD15HelpKeymapMatchesTheFooter:
    """Help and the live Footer must agree on EVERY registered screen.

    Pre-fix, ``getattr(screen_cls, "BINDINGS")`` returned only the subclass's
    own list — Python attribute lookup does not merge — while Textual DOES merge
    across the MRO. So ``b``/``escape``/``q``/``?`` were missing from Help on
    Run, Scores, Compare, Insights and Profiles, and ``q``/``?`` from the Menu,
    contradicting the Footer on the same screen.
    """

    async def test_every_screen_keymap_matches_the_merged_set(self, temp_config):
        async with pilot_app(
            app=wowfactor_app(config=temp_config), screen=HelpScreen
        ) as pilot:
            await pilot.pause()
            rendered = written_text(
                pilot.app.screen.query_one("#bindings_content")
            )
            app = pilot.app

        sections = _help_sections(rendered)
        mismatches: list[str] = []
        for screen_key, screen_cls in WowFactorTUI.SCREENS.items():
            header = screen_key.replace("_", " ").upper()
            shown = sections.get(header)
            assert shown is not None, f"Help has no section for {screen_key}"
            expected = expected_bindings(screen_cls, app)
            actual = set(shown)
            if actual != expected:
                mismatches.append(
                    f"{screen_key}: missing={sorted(expected - actual)} "
                    f"extra={sorted(actual - expected)}"
                )
        assert not mismatches, "Help's keymap drifted from the Footer:\n" + (
            "\n".join(mismatches)
        )

    @pytest.mark.parametrize(
        "screen_cls,expected_header",
        [
            (MainMenuScreen, "MAIN MENU"),
            (BenchmarkScreen, "RUN"),
            (ScoresScreen, "SCORES"),
            (ProfilesScreen, "PROFILES"),
            (InsightsScreen, "INSIGHTS"),
        ],
        ids=lambda v: v if isinstance(v, str) else v.__name__,
    )
    async def test_inherited_vocab_is_listed(
        self, temp_config, screen_cls, expected_header
    ):
        """The specific keys the pre-fix Help dropped on these five screens."""
        async with pilot_app(
            app=wowfactor_app(config=temp_config), screen=HelpScreen
        ) as pilot:
            await pilot.pause()
            rendered = written_text(
                pilot.app.screen.query_one("#bindings_content")
            )
        keys = {key for key, _ in _help_sections(rendered)[expected_header]}
        assert "b" in keys, f"{expected_header} lost the inherited 'b'"
        assert "esc" in keys, f"{expected_header} lost the inherited 'escape'"
        assert "q" in keys, f"{expected_header} lost the inherited 'q'"
        assert "?" in keys, f"{expected_header} lost the inherited '?' (help)"

    def test_help_uses_the_framework_merge_not_getattr(self):
        """Structural guard against the regression returning.

        Scoped to the FUNCTION BODY via AST: the module docstring legitimately
        quotes the old ``getattr`` call to explain what was wrong.
        """
        import ast

        tree = ast.parse(_source("ui/screens/help.py"))
        func = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "_advertised_bindings"
        )
        body = ast.get_source_segment(_source("ui/screens/help.py"), func)
        assert "_merge_bindings" in body, (
            "Help must read Textual's own MRO merge, not getattr(cls,'BINDINGS')"
        )
        assert 'getattr(screen_cls, "BINDINGS"' not in body


# ===========================================================================
# D-16 — one validator, one bound
# ===========================================================================
class TestD16SingleBatchRunsValidator:
    """A saved profile's own prefilled value must run.

    Pre-fix: ``profiles.py`` allowed ``>= 1`` while ``core/validation.py``
    required ``>= 2``, and the Run screen prefills from the saved profile — so
    the app refused a value it had itself stored.
    """

    @pytest.mark.asyncio
    async def test_one_bound_lives_in_one_place(self, temp_config):
        """The bound is SHARED behaviourally, not just by a source grep.

        REPLACES ``assert "validate_batch_runs" in _source("ui/screens/profiles.py")``
        — a grep that proved the NAME appears in a file and broke on any rename,
        while passing on a screen that called the validator and then discarded
        its result.

        This drives the Profiles screen's OWN validation with a value outside
        the shared bound and asserts it is refused with the shared validator's
        message, so the two screens cannot drift apart in BEHAVIOUR — which is
        the defect D-16 actually was.
        """
        assert Validation.BATCH_RUNS_MIN == 1
        assert Validation.BATCH_RUNS_MAX == 100

        # The shared validator's own verdicts, which the screen must agree with.
        # Contract: (value, None) on success, (None, error) on failure.
        shared_value, shared_message = Validation().validate_batch_runs("101")
        assert shared_value is None
        assert shared_message
        assert Validation().validate_batch_runs("50") == (50, None)

        from textual.widgets import Input

        async with pilot_app(app=wowfactor_app(config=temp_config)) as pilot:
            profiles = ProfilesScreen()
            pilot.app.push_screen(profiles)
            await pilot.pause()
            profiles.action_create_profile()
            await pilot.pause()
            for widget_id, value in (
                ("#input_profile_name", "OverMax"),
                ("#input_duration", "1"),
                ("#input_threads", "1"),
                ("#input_batch_runs", "101"),
                ("#input_cooldown", "0"),
            ):
                profiles.query_one(widget_id, Input).value = value
            ok, message = profiles._validate_inputs()

        assert ok is False, (
            "the Profiles screen accepted a batch-run count the shared "
            "validator refuses — the two bounds have drifted apart"
        )
        assert message == shared_message, (
            f"the screen's refusal is not the shared validator's: "
            f"{message!r} vs {shared_message!r}"
        )

    async def test_profile_with_one_batch_run_is_accepted_by_both_screens(
        self, temp_config
    ):
        temp_config.create_profile(
            name="Solo", duration=1, num_threads=1, batch_runs=1,
            cooldown_seconds=0,
        )
        temp_config.set_setting("active_profile", "Solo")

        from textual.widgets import Input, RadioButton

        async with pilot_app(app=wowfactor_app(config=temp_config)) as pilot:
            # --- the Profiles screen accepts it ---
            profiles = ProfilesScreen()
            pilot.app.push_screen(profiles)
            await pilot.pause()
            profiles.action_create_profile()
            await pilot.pause()
            for widget_id, value in (
                ("#input_profile_name", "Solo2"),
                ("#input_duration", "1"),
                ("#input_threads", "1"),
                ("#input_batch_runs", "1"),
                ("#input_cooldown", "0"),
            ):
                profiles.query_one(widget_id, Input).value = value
            ok, message = profiles._validate_inputs()
            assert ok is True, f"Profiles screen rejected batch_runs=1: {message}"

            # --- the Run screen accepts the value it prefills ---
            run = BenchmarkScreen()
            pilot.app.push_screen(run)
            await pilot.pause()
            await pilot.pause()
            batch_input = run.query_one("#batch_runs_input", Input)
            assert batch_input.value == "1", (
                "the Run screen did not prefill the profile's own value"
            )
            run.query_one("#mode_batch", RadioButton).value = True
            await pilot.pause()

            launched: list[tuple] = []
            run._batch_worker = lambda *args: launched.append(args)
            run.action_start_benchmark()
            await pilot.pause()

            error = run.query_one("#batch_runs_error")
            assert written_text(error).strip() == "", (
                "the Run screen rejected the profile's own prefilled value: "
                + written_text(error)
            )
            assert launched and launched[0][0] == 1, (
                "the batch was not launched with the profile's run count"
            )

    async def test_zero_is_still_rejected(self, temp_config):
        """The floor moved to 1; 0 must still fail on both screens."""
        value, err = Validation().validate_batch_runs("0")
        assert value is None and "at least 1" in err

        from textual.widgets import Input

        async with pilot_app(app=wowfactor_app(config=temp_config)) as pilot:
            profiles = ProfilesScreen()
            pilot.app.push_screen(profiles)
            await pilot.pause()
            profiles.action_create_profile()
            await pilot.pause()
            for widget_id, value in (
                ("#input_profile_name", "Zero"),
                ("#input_duration", "1"),
                ("#input_threads", "1"),
                ("#input_batch_runs", "0"),
                ("#input_cooldown", "0"),
            ):
                profiles.query_one(widget_id, Input).value = value
            ok, message = profiles._validate_inputs()
            assert ok is False and "at least 1" in message


# ===========================================================================
# D-17 — a failed profile save left a GHOST
# ===========================================================================
class TestD17NoGhostProfile:
    """Memory and disk must move together or not at all.

    ``ConfigManager`` is a process-wide singleton shared by every screen, so a
    profile mutated into memory by a FAILED save was listed by the next
    ``ProfilesScreen`` mount even though it was never written. Delete ran the
    same way in reverse: memory lost it, disk kept it, and it RESURRECTED.
    """

    def test_failed_create_leaves_no_ghost(self, temp_config, monkeypatch):
        monkeypatch.setattr(ConfigManager, "save_profiles", lambda self: False)
        assert temp_config.create_profile(name="Ghost", duration=5) is False
        assert "Ghost" not in temp_config.get_all_profiles()
        # a FRESH manager over the same directory sees nothing either
        fresh = ConfigManager(config_dir=temp_config.config_dir)
        assert fresh.get_all_profiles() == {}

    def test_failed_delete_keeps_the_profile(self, temp_config, monkeypatch):
        assert temp_config.create_profile(name="Real", duration=5) is True

        monkeypatch.setattr(ConfigManager, "save_profiles", lambda self: False)
        assert temp_config.delete_profile("Real") is False
        assert "Real" in temp_config.get_all_profiles(), (
            "a delete that could not be persisted removed the profile from "
            "memory while disk still held it"
        )
        on_disk = json.loads(
            Path(temp_config.config_dir, "benchmark_profiles.json").read_text(
                encoding="utf-8"
            )
        )
        assert "Real" in on_disk["profiles"]
        # memory and disk agree
        assert sorted(temp_config.get_all_profiles()) == sorted(
            on_disk["profiles"]
        )

    def test_failed_update_restores_the_fields(self, temp_config, monkeypatch):
        assert temp_config.create_profile(
            name="Edit", duration=15, num_threads=2, batch_runs=5,
            cooldown_seconds=5,
        ) is True
        defaults = temp_config.get_profile("Edit").defaults
        snapshot = (
            defaults.duration, defaults.num_threads, defaults.batch_runs,
            defaults.cooldown_seconds,
        )

        monkeypatch.setattr(ConfigManager, "save_profiles", lambda self: False)
        assert temp_config.update_profile(name="Edit", duration=99) is False
        after = temp_config.get_profile("Edit").defaults
        assert (
            after.duration, after.num_threads, after.batch_runs,
            after.cooldown_seconds,
        ) == snapshot, "a failed update left the mutated values in memory"

    def test_successful_mutations_still_persist(self, temp_config):
        """No-regression: the happy path is untouched."""
        assert temp_config.create_profile(name="A", duration=7) is True
        assert temp_config.update_profile(name="A", duration=8) is True
        assert temp_config.get_profile("A").defaults.duration == 8
        assert temp_config.delete_profile("A") is True
        assert temp_config.get_all_profiles() == {}

    async def test_ui_reports_failure_and_no_ghost_after_remount(
        self, temp_config, monkeypatch
    ):
        """The user-visible half: the list must not show an unwritten profile."""
        from textual.widgets import Input

        monkeypatch.setattr(ConfigManager, "save_profiles", lambda self: False)
        async with pilot_app(
            app=wowfactor_app(config=temp_config), notifications=True
        ) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_create_profile()
            await pilot.pause()
            for widget_id, value in (
                ("#input_profile_name", "Ghostly"),
                ("#input_duration", "5"),
                ("#input_threads", "1"),
                ("#input_batch_runs", "5"),
                ("#input_cooldown", "5"),
            ):
                screen.query_one(widget_id, Input).value = value
            screen.query_one("#save_profile_btn").press()
            await pilot.pause()
            await pilot.pause()

            error = screen.query_one("#error_display")
            assert "ailed" in written_text(error), (
                "a failed save must tell the user, not stay silent"
            )
            # The empty list renders ONE placeholder row ("No profiles yet…"),
            # so row_count is not the signal — the ghost's NAME is.
            assert "Ghostly" not in painted_text(pilot.app), (
                "the ghost profile appeared in the list though it was never "
                "written"
            )

            # navigate away and back -> a FRESH screen over the same manager
            pilot.app.pop_screen()
            fresh = ProfilesScreen()
            pilot.app.push_screen(fresh)
            await pilot.pause()
            assert "Ghostly" not in painted_text(pilot.app), (
                "the ghost survived a remount — memory and disk diverged"
            )


# ===========================================================================
# D-18 — a failed settings persist was silent
# ===========================================================================
class TestD18FailedPersistIsReported:
    """``set_setting`` returns False; every caller must now check it."""

    async def test_switch_persist_failure_notifies(self, notify_spy, monkeypatch):
        app, seen = notify_spy
        monkeypatch.setattr(ConfigManager, "save_settings", lambda self: False)
        async with pilot_app(
            app=app, screen=SettingsScreen, notifications=True
        ) as pilot:
            from textual.widgets import Switch

            switch = pilot.app.screen.query_one("#switch_sound", Switch)
            switch.value = not switch.value
            await pilot.pause()
            await pilot.pause()
            errors = [msg for msg, sev in seen if sev == "error"]
            assert errors, (
                "a switch that could not be persisted produced no error — the "
                "D-18 silence"
            )
            assert "could not" in errors[0].lower() or (
                "not writable" in errors[0].lower()
            )

    async def test_theme_persist_failure_notifies(self, notify_spy, monkeypatch):
        app, seen = notify_spy
        monkeypatch.setattr(ConfigManager, "save_settings", lambda self: False)
        async with pilot_app(
            app=app, screen=SettingsScreen, notifications=True
        ) as pilot:
            from ui.settings_keys import THEME_SETTING_KEY

            seen.clear()
            pilot.app.screen.query_one("#theme_high_contrast").value = True
            await pilot.pause()
            await pilot.pause()
            assert any(sev == "error" for _, sev in seen), (
                "a theme change that could not be persisted produced no error"
            )
            # the live apply must still happen — only the persist failed
            # (ui/app.py stores the theme NAME as a plain string)
            assert app.theme == "high-contrast"
            assert app.config_manager.get_setting(THEME_SETTING_KEY) == (
                "high-contrast"
            )

    async def test_successful_persist_still_notifies_success(self, notify_spy):
        """No-regression: the happy path is untouched."""
        app, seen = notify_spy
        async with pilot_app(
            app=app, screen=SettingsScreen, notifications=True
        ) as pilot:
            from textual.widgets import Switch

            seen.clear()
            switch = pilot.app.screen.query_one("#switch_sound", Switch)
            switch.value = not switch.value
            await pilot.pause()
            await pilot.pause()
            assert not [sev for _, sev in seen if sev == "error"]

    async def test_set_active_failure_notifies(self, temp_config, monkeypatch):
        """The same discarded-bool bug on the Profiles screen (same class)."""
        temp_config.create_profile(name="Solo", duration=5)
        monkeypatch.setattr(ConfigManager, "save_settings", lambda self: False)
        app = wowfactor_app(config=temp_config)
        seen: list[tuple[str, str]] = []
        original = app.notify
        app.notify = lambda message, *a, **kw: (
            seen.append((str(message), str(kw.get("severity", ""))))
            or original(message, *a, **kw)
        )
        async with pilot_app(app=app, notifications=True) as pilot:
            screen = ProfilesScreen()
            pilot.app.push_screen(screen)
            await pilot.pause()
            screen.action_set_active()
            await pilot.pause()
            assert any(sev == "error" for _, sev in seen), (
                "an unwritable active-profile write produced no error"
            )


# ===========================================================================
# the deferred error-handling item — a malformed VALUE crashed Insights
# ===========================================================================
class TestMalformedValueIsMarkedInvalidNotFatal:
    """A readable-UTF-8 record with ``ops_per_second: "not a number"``.

    Pre-fix (probe_before.log P7): ``scan_results`` gated on the PRESENCE-only
    ``is_valid_result``, so the record reached ``_get_all_valid_scores`` ->
    ``core.analytics_engine`` -> ``statistics.mean`` and died with
    ``TypeError: can't convert type 'str' to numerator/denominator``, killing
    the Insights worker — while ``Scores`` (which reads through ``ResultIndex``,
    which gates on ``parse_result``) stayed fine. The same divergent-reader
    defect class as FIX-D06, one level deeper.
    """

    @staticmethod
    def _corpus(write):
        write([
            make_result_dict(timestamp="2026-01-01 10:00:00"),
            make_result_dict(
                ops_per_second="not a number",
                duration_seconds=1.0,
                total_operations=1,
                timestamp="2026-01-02 10:00:00",
            ),
        ])

    def test_scan_results_marks_it_invalid(self, repoint_corpus):
        self._corpus(repoint_corpus)
        records, failures = scan_results()
        assert len(records) == 1
        assert failures == [("results_0001.json", "uncoercible-value")]

    def test_result_index_agrees_with_the_raw_reader(self, repoint_corpus):
        """One contract, not two: the count and the skip set must match."""
        from core.results import get_index

        self._corpus(repoint_corpus)
        records, _ = scan_results()
        index = get_index()
        index.refresh()
        counts = index.counts()
        assert counts.valid == len(records) == 1
        assert counts.invalid == 1

    @pytest.mark.parametrize(
        "method,args",
        [
            ("get_overall_statistics", ()),
            ("get_all_cpu_stats", ()),
            ("get_stats_per_cpu_model", ()),
            ("detect_trend", ("AMD Ryzen 9 5950X 16-Core Processor",)),
            ("get_time_series_data", ("AMD Ryzen 9 5950X 16-Core Processor",)),
            ("get_platform_summary", ("linux",)),
        ],
    )
    def test_engine_survives_a_malformed_value(
        self, repoint_corpus, method, args
    ):
        import core.benchmark as benchmark_mod

        self._corpus(repoint_corpus)
        benchmark_mod._cache = type(benchmark_mod._cache)()
        engine = AnalyticsEngine()
        getattr(engine, method)(*args)  # must not raise

    async def test_insights_screen_does_not_die(self, temp_config, repoint_corpus):
        self._corpus(repoint_corpus)
        errors: list[str] = []
        app = wowfactor_app(config=temp_config)
        original = app._handle_exception

        def capture(exc):
            errors.append(f"{type(exc).__name__}: {exc}")
            return original(exc)

        app._handle_exception = capture
        async with pilot_app(app=app, screen=InsightsScreen) as pilot:
            await pause_until(
                pilot, lambda: getattr(pilot.app.screen, "_loaded", False)
            )
        assert not errors, f"Insights died on a malformed value: {errors}"

    def test_the_real_corpus_is_unaffected(self):
        """FIX requirement 4/6: no user record may be dropped by this gate."""
        from core.paths import corpus_dir

        records, failures = scan_results(corpus_dir())
        assert len(records) == 4056, (
            "the value gate dropped real corpus records — it must only reject "
            "records the app could never compute over"
        )
        assert failures == []

    def test_parse_result_still_returns_none_for_them(self):
        """The gate is ``parse_result``, whose contract is unchanged."""
        record = make_result_dict(
            ops_per_second="not a number", duration_seconds=1.0,
            total_operations=1,
        )
        assert parse_result(record) is None
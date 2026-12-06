#!/usr/bin/env python3
"""
Configuration management for WowFactor TUI.
Handles loading, saving, and validating application settings.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from core.atomic_write import atomic_open

logger = logging.getLogger(__name__)
from core.schema import validate_config, validate_profile

CONFIG_DIR: str = os.path.expanduser("~/.config/wowfactor")
DEFAULTS_FILE: str = os.path.join(CONFIG_DIR, "defaults.json")
PROFILES_FILE: str = os.path.join(CONFIG_DIR, "benchmark_profiles.json")


@dataclass
class BenchmarkDefaults:
    """Default settings for benchmark runs."""
    duration: int = 15
    num_threads: int = 1
    batch_runs: int = 5
    cooldown_seconds: int = 5

    def to_dict(self) -> dict[str, Any]:
        return {
            "duration": self.duration,
            "num_threads": self.num_threads,
            "batch_runs": self.batch_runs,
            "cooldown_seconds": self.cooldown_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'BenchmarkDefaults':
        return cls(
            duration=data.get("duration", 15),
            num_threads=data.get("num_threads", 1),
            batch_runs=data.get("batch_runs", 5),
            cooldown_seconds=data.get("cooldown_seconds", 5),
        )


@dataclass
class BenchmarkProfile:
    """Named benchmark profile with custom settings."""
    name: str
    defaults: BenchmarkDefaults
    created_at: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "defaults": self.defaults.to_dict(),
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'BenchmarkProfile':
        return cls(
            name=data.get("name", "Unnamed"),
            defaults=BenchmarkDefaults.from_dict(data.get("defaults", {})),
            created_at=datetime.fromisoformat(
                data.get("created_at", datetime.now().isoformat())
            ),
        )


class ConfigManager:
    """
    Manages application configuration including defaults and profiles.

    Configuration is stored in JSON files under ~/.config/wowfactor/
    """

    def __init__(self, config_dir: str | None = None) -> None:
        self.config_dir: str = config_dir or CONFIG_DIR
        self.defaults_file: str = os.path.join(self.config_dir, "defaults.json")
        self.profiles_file: str = os.path.join(self.config_dir, "benchmark_profiles.json")
        self.settings_file: str = os.path.join(self.config_dir, "settings.json")

        # Ensure config directory exists
        os.makedirs(self.config_dir, exist_ok=True)

        # Load defaults
        self._defaults: BenchmarkDefaults = self._load_defaults()

        # Load profiles
        self._profiles: dict[str, BenchmarkProfile] = self._load_profiles()

        # Load generic settings (theme preference per PLAN UX-3; later UX-17
        # toggles for ceremony/sound/motion/scanlines will live here too)
        self._settings: dict[str, Any] = self._load_settings()

    def _load_defaults(self) -> BenchmarkDefaults:
        """Load default settings from file or use built-in defaults."""
        try:
            if os.path.exists(self.defaults_file):
                with open(self.defaults_file) as f:
                    data = json.load(f)
                    logger.info("Loaded defaults from %s", self.defaults_file)
                    return BenchmarkDefaults.from_dict(data.get("defaults", {}))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Could not load defaults file %s: %s",
                           self.defaults_file, e)

        # Return fresh defaults if file doesn't exist or is invalid
        return BenchmarkDefaults()

    def _load_profiles(self) -> dict[str, BenchmarkProfile]:
        """Load benchmark profiles from file.

        Validates loaded JSON against the schema. Malformed configs
        produce a warning and empty profile dict; valid data is
        deserialized into BenchmarkProfile instances.

        FIX-S06 — TWO defects, both about losing user data:

        1. **One bad profile destroyed the whole file.** The per-profile loop
           sat inside a ``try`` whose ``except Exception`` returned the
           (empty) accumulator, so a single profile whose ``created_at`` could
           not be parsed by ``datetime.fromisoformat`` discarded EVERY profile
           in the file. Probed at runtime
           (work/scratch/launcher_deps/probe_suspects_before.log, S-06): a
           two-profile store with one ``"created_at": "nope"`` loaded **1 of
           2**. Each profile is now deserialized in its own ``try``, so a
           malformed entry costs that entry and nothing else.
        2. **The failure was reported with ``print()``.** In a Textual app the
           terminal belongs to the app; a bare ``print`` writes over the
           alternate screen buffer the TUI owns and the user never sees it.
           Both warnings here go to the logger instead, which the app's own
           logging config captures.
        """
        profiles: dict[str, BenchmarkProfile] = {}
        try:
            if os.path.exists(self.profiles_file):
                with open(self.profiles_file) as f:
                    data = json.load(f)

                # FIX-S06: the FILE-level structural gate only. Per-profile
                # validation used to run inside ``validate_config``, whose
                # failure returned the empty accumulator and threw away every
                # profile in the file. Structural problems (not a dict, no
                # 'profiles' key, 'profiles' not a dict) genuinely do invalidate
                # the whole file; one malformed profile does not.
                if (not isinstance(data, dict)
                        or "profiles" not in data
                        or not isinstance(data["profiles"], dict)):
                    _ok, errors = validate_config(data)
                    logger.warning(
                        "Profiles file failed structural validation, no "
                        "profiles loaded from %s: %s",
                        self.profiles_file, "; ".join(errors))
                    return profiles

                # FIX-S06: per-profile isolation — a profile that cannot be
                # validated or deserialized is skipped and named, never allowed
                # to take the rest of the file with it.
                store: dict[str, Any] = data["profiles"]
                for name, profile_data in store.items():
                    valid, errors = validate_profile(profile_data)
                    if not valid:
                        logger.warning(
                            "Skipping profile %r in %s — failed schema "
                            "validation (%s). The other %d profile(s) were kept.",
                            name, self.profiles_file, "; ".join(errors),
                            len(store) - 1)
                        continue
                    try:
                        profiles[name] = BenchmarkProfile.from_dict(profile_data)
                    except (ValueError, TypeError, AttributeError, KeyError) as e:
                        logger.warning(
                            "Skipping profile %r in %s — could not be loaded "
                            "(%s: %s). The other %d profile(s) were kept.",
                            name, self.profiles_file, type(e).__name__, e,
                            len(store) - 1)
                logger.info("Loaded %d profiles from %s",
                            len(profiles), self.profiles_file)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Could not load profiles file %s: %s",
                           self.profiles_file, e)
        except Exception as e:
            # Last resort only: the per-profile loop above already contains
            # the failures that used to land here.
            logger.warning("Unexpected error loading profiles from %s: %s",
                           self.profiles_file, e)

        return profiles

    def _load_settings(self) -> dict[str, Any]:
        """Load generic settings from file or return an empty store."""
        try:
            if os.path.exists(self.settings_file):
                with open(self.settings_file) as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    logger.info("Loaded %d settings from %s",
                                len(data), self.settings_file)
                    return data
                logger.warning("Settings file %s is not a JSON object; ignoring",
                               self.settings_file)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("Could not load settings file %s: %s",
                           self.settings_file, e)
        return {}

    def save_settings(self) -> bool:
        """Save current settings to configuration file.

        FIX-D19 (DATA-INTEGRITY): written through :func:`atomic_open`, so a
        crash / full disk / SIGKILL mid-write can no longer truncate
        ``settings.json``. Reproduced before the fix: a valid
        ``{"theme": "high-contrast"}`` store was reduced to ``{\\n `` and the
        next start silently fell back to defaults — total preference loss.
        """
        try:
            with atomic_open(self.settings_file, "w", encoding="utf-8") as f:
                json.dump(self._settings, f, indent=2)
            logger.info("Saved settings to %s", self.settings_file)
            return True
        except OSError as e:
            logger.error("Error saving settings to %s: %s",
                         self.settings_file, e)
            return False

    def get_setting(self, key: str, default: Any = None) -> Any:
        """Get a generic setting value (e.g. 'theme')."""
        return self._settings.get(key, default)

    def set_setting(self, key: str, value: Any) -> bool:
        """Set a generic setting value and persist to disk."""
        self._settings[key] = value
        return self.save_settings()

    def save_defaults(self) -> bool:
        """Save current defaults to configuration file (atomic — FIX-D19)."""
        try:
            data = {"defaults": self._defaults.to_dict()}
            with atomic_open(self.defaults_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            logger.info("Saved defaults to %s", self.defaults_file)
            return True
        except OSError as e:
            logger.error("Error saving defaults to %s: %s",
                         self.defaults_file, e)
            return False

    def validate_config(self) -> tuple[bool, list[str]]:
        """Validate the current in-memory configuration against the schema.

        Checks every profile dict (via BenchmarkProfile.to_dict()) against
        the schema. Returns (valid, errors).

        Returns:
            Tuple of (is_valid, list_of_error_strings).
        """
        data = {
            "profiles": {
                name: profile.to_dict()
                for name, profile in self._profiles.items()
            }
        }
        return validate_config(data)

    def save_profiles(self) -> bool:
        """Save all profiles to configuration file.

        Validates the configuration against the schema before writing.
        Returns False without writing if validation fails.
        """
        # Validate before writing
        is_valid, errors = self.validate_config()
        if not is_valid:
            # FIX-S06: logger, never print() — in a Textual app the terminal
            # belongs to the app and a bare print writes over the screen it owns.
            logger.error(
                "Profiles failed schema validation — not saving: %s",
                "; ".join(errors))
            return False

        try:
            data = {
                "profiles": {name: profile.to_dict()
                             for name, profile in self._profiles.items()}
            }
            # FIX-D19 (DATA-INTEGRITY): atomic replace — see save_settings.
            with atomic_open(self.profiles_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            logger.info("Saved %d profiles to %s",
                        len(self._profiles), self.profiles_file)
            return True
        except OSError as e:
            logger.error("Error saving profiles to %s: %s",
                         self.profiles_file, e)
            return False

    def get_defaults(self) -> BenchmarkDefaults:
        """Get current default settings."""
        return self._defaults

    def set_defaults(
        self,
        duration: int | None = None,
        num_threads: int | None = None,
        batch_runs: int | None = None,
        cooldown_seconds: int | None = None
    ) -> bool:
        """Update default settings and save to file."""
        if duration is not None:
            self._defaults.duration = duration
        if num_threads is not None:
            self._defaults.num_threads = num_threads
        if batch_runs is not None:
            self._defaults.batch_runs = batch_runs
        if cooldown_seconds is not None:
            self._defaults.cooldown_seconds = cooldown_seconds

        return self.save_defaults()

    def get_profile(self, name: str) -> BenchmarkProfile | None:
        """Get a specific profile by name."""
        return self._profiles.get(name)

    def get_all_profiles(self) -> dict[str, BenchmarkProfile]:
        """Get all saved profiles."""
        return self._profiles

    def _snapshot_profiles(self) -> dict[str, BenchmarkProfile]:
        """A shallow copy of the profile map, for FIX-D17 rollback.

        The profiles themselves are NOT deep-copied: every mutation this class
        performs replaces a map ENTRY or rewrites the four scalar fields of a
        ``BenchmarkDefaults``, and :meth:`_restore_profiles` rewrites those
        scalars back from a copy of the defaults. A deep copy would also work
        but would detach the restored objects from the ones any caller is
        still holding.
        """
        snapshot: dict[str, BenchmarkProfile] = {}
        for name, profile in self._profiles.items():
            snapshot[name] = BenchmarkProfile(
                name=profile.name,
                defaults=BenchmarkDefaults(
                    duration=profile.defaults.duration,
                    num_threads=profile.defaults.num_threads,
                    batch_runs=profile.defaults.batch_runs,
                    cooldown_seconds=profile.defaults.cooldown_seconds,
                ),
                created_at=profile.created_at,
            )
        return snapshot

    def _restore_profiles(self, snapshot: dict[str, BenchmarkProfile]) -> None:
        """Put ``self._profiles`` back to ``snapshot``, IN PLACE.

        In-place on purpose: :meth:`get_all_profiles` hands out the live dict,
        so rebinding ``self._profiles`` would leave every existing caller
        looking at a stale map.
        """
        self._profiles.clear()
        self._profiles.update(snapshot)

    def _save_profiles_or_rollback(
        self, snapshot: dict[str, BenchmarkProfile], action: str, subject: str
    ) -> bool:
        """Persist, and roll the in-memory map back if the write failed.

        FIX-D17 (D-17): ``create_profile`` / ``update_profile`` /
        ``delete_profile`` each mutated ``self._profiles`` BEFORE calling
        ``save_profiles()`` and returned the save's bool without undoing
        anything. On a failed save the UI correctly said "Failed to create
        profile" and skipped its refresh — but the profile was already in
        memory, and ``ConfigManager`` is a process-wide singleton shared by
        every screen, so navigating away and back mounted a fresh
        ``ProfilesScreen`` over the SAME manager and listed a profile that was
        never written. For delete the divergence runs the other way: memory
        lost the profile, disk kept it, and the "deleted" profile RESURRECTED
        on the next start. Both directions are closed here — memory and disk
        now move together or not at all.
        """
        if self.save_profiles():
            logger.info("%s profile '%s' persisted", action, subject)
            return True
        self._restore_profiles(snapshot)
        logger.error(
            "Could not persist %s of profile '%s' — in-memory state rolled "
            "back to match disk", action, subject,
        )
        return False

    def create_profile(
        self,
        name: str,
        duration: int = 15,
        num_threads: int = 1,
        batch_runs: int = 5,
        cooldown_seconds: int = 5,
    ) -> bool:
        """Create a new benchmark profile.

        Returns False — with NO in-memory trace of the new profile — when the
        write fails (FIX-D17).
        """
        if name in self._profiles:
            logger.warning("Profile '%s' already exists", name)
            return False

        defaults = BenchmarkDefaults(
            duration=duration,
            num_threads=num_threads,
            batch_runs=batch_runs,
            cooldown_seconds=cooldown_seconds,
        )

        snapshot = self._snapshot_profiles()
        self._profiles[name] = BenchmarkProfile(name=name, defaults=defaults)
        return self._save_profiles_or_rollback(snapshot, "created", name)

    def delete_profile(self, name: str) -> bool:
        """Delete a benchmark profile.

        Returns False — with the profile STILL PRESENT — when the write fails
        (FIX-D17), so a delete that could not be persisted never leaves memory
        and disk disagreeing.
        """
        if name not in self._profiles:
            logger.warning("Profile '%s' does not exist", name)
            return False

        snapshot = self._snapshot_profiles()
        del self._profiles[name]
        return self._save_profiles_or_rollback(snapshot, "deleted", name)

    def update_profile(
        self,
        name: str,
        duration: int | None = None,
        num_threads: int | None = None,
        batch_runs: int | None = None,
        cooldown_seconds: int | None = None
    ) -> bool:
        """Update an existing profile.

        The four fields are rewritten in place on the live ``BenchmarkDefaults``
        (so callers holding the profile see the change), which is exactly why
        the rollback has to restore the FIELD VALUES and not merely the map —
        FIX-D17.
        """
        if name not in self._profiles:
            logger.warning("Profile '%s' does not exist", name)
            return False

        snapshot = self._snapshot_profiles()
        profile = self._profiles[name]

        if duration is not None:
            profile.defaults.duration = duration
        if num_threads is not None:
            profile.defaults.num_threads = num_threads
        if batch_runs is not None:
            profile.defaults.batch_runs = batch_runs
        if cooldown_seconds is not None:
            profile.defaults.cooldown_seconds = cooldown_seconds

        return self._save_profiles_or_rollback(snapshot, "updated", name)


config_manager: ConfigManager = ConfigManager()
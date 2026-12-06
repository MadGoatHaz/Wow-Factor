"""Setting-store keys shared by the app and the Settings screen (R-12).

Single source of truth so ``ui/app.py`` and ``ui/screens/settings.py`` never
import each other (a screen importing the app module is a circular-import
trap). ``ui.app`` re-exports these names for backwards compatibility —
``tests/test_theme_switching.py`` and ``tests/test_design_system.py`` import
``THEME_ENV_VAR`` / ``REDUCED_MOTION_SETTING_KEY`` / ``MOTION_SETTING_DEFAULTS``
from ``ui.app``.
"""

from __future__ import annotations

#: Theme resolution policy (PLAN UX-3): WOWFACTOR_THEME env wins over the
#: persisted 'theme' setting, which wins over DEFAULT_THEME_NAME ('arcade').
THEME_ENV_VAR = "WOWFACTOR_THEME"
THEME_SETTING_KEY = "theme"

#: Motion / presentation preferences (PLAN §2.6.4, §4.7). All default OFF; the
#: Settings screen writes them through the same JSON store. The reduced-motion
#: path is the CONTRACT these keys carry: when ``reduced_motion`` is true,
#: screens must skip CRT overlay, flicker/blink, ceremony animation and any
#: set_timer-driven visual pulse.
REDUCED_MOTION_SETTING_KEY = "reduced_motion"
CRT_OVERLAY_SETTING_KEY = "crt_overlay"
CEREMONY_SETTING_KEY = "ceremony"
SOUND_SETTING_KEY = "sound"

#: Env override (promised by the Settings screen label since R-12): when
#: ``WOWFACTOR_NO_CEREMONY`` is set to a truthy value, the effective ceremony
#: preference is OFF regardless of the stored setting. Resolved by
#: ``ui.app.WowFactorTUI.ceremony_enabled`` (the real consumer of this var —
#: the label was a lie until R-16 wired it).
CEREMONY_ENV_VAR = "WOWFACTOR_NO_CEREMONY"

#: Truthy values honoured for the ceremony env override.
_CEREMONY_TRUTHY = frozenset({"1", "true", "yes", "on"})


def ceremony_env_forced_off() -> bool:
    """True when ``WOWFACTOR_NO_CEREMONY`` is set to a truthy value.

    Lives here (not in ``ui.app``) so screens and tests can consult the env
    override without importing the app module.
    """
    import os

    return os.environ.get(CEREMONY_ENV_VAR, "").strip().lower() in _CEREMONY_TRUTHY
MOTION_SETTING_DEFAULTS: dict[str, bool] = {
    REDUCED_MOTION_SETTING_KEY: False,
    CRT_OVERLAY_SETTING_KEY: False,
    CEREMONY_SETTING_KEY: False,
    SOUND_SETTING_KEY: False,
}

#: Active benchmark profile (R-11, plan §4.6): written by ProfilesScreen,
#: read by the run screen on mount for prefill.
ACTIVE_PROFILE_SETTING_KEY = "active_profile"
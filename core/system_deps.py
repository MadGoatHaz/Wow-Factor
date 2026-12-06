"""GameMode availability — a static FACT, never an action.

FIX-D07 (LAUNCHER, HIGH — security/UX):

This module used to be an interactive installer sitting in the launch path. On
any Linux box without ``gamemoded`` it printed a wall of ``!!!!`` to stdout,
prompted ``Would you like to try installing it now? (y/N):`` on **stdin**, and
answered ``y`` by running ``sudo apt install gamemode`` through
``subprocess.check_call``. With a non-tty stdin the prompt raised ``EOFError``,
was swallowed by ``except EOFError: pass``, and execution fell through to an
unconditional ``time.sleep(2)`` — so EVERY launch paid two seconds and every
terminal launch saw the banner.

Three reasons that is unacceptable, in order of weight:

1. A benchmark tool has no business executing ``sudo`` package installs. The
   user asked for a benchmark, not for a system mutation, and the prompt gave
   no way to see what would run before it ran.
2. It contradicted the app's own honest reporting. ``Settings -> DATA`` has
   always rendered ``"not installed (optional)"`` (R-16, honesty rule §7.2),
   while the launcher shouted about a missing dependency and offered to fix it.
   Two surfaces, two different truths about the same fact.
3. GameMode is genuinely OPTIONAL here. ``core/power.py``'s
   ``PowerPlanManager`` is a tested core-library utility with no UI caller; the
   run path does not read ``gamemoded`` at all (R-16 removed its dead import
   from ``core/benchmark.py``). Advertising an install for it implied a
   performance benefit the measured path cannot deliver.

So the install path is DELETED, not merely gated: no ``input()``, no
``subprocess``, no ``print()``, no ``sleep()``, no package-manager discovery,
and no ``sudo`` command string anywhere in this module. What remains answers
exactly one question — *is ``gamemoded`` on PATH?* — and returns it as a
string, so the launcher and ``Settings -> DATA`` read the SAME fact from the
SAME function instead of maintaining two answers that can drift.

The package-manager discovery table (apt/dnf/pacman/zypper -> ``sudo ...``)
went with it. It existed solely to feed the prompt and the command it offered to
execute; with the installer gone it had no consumer, and keeping an inert
``sudo`` string in a security-sensitive module only invites someone to wire it
back up.
"""

from __future__ import annotations

import logging
import platform
import shutil

logger = logging.getLogger(__name__)

#: The daemon the optional GameMode integration looks for.
GAMEMODED_EXECUTABLE = "gamemoded"

#: Status strings — the single vocabulary both consumers render.
STATUS_NA = "n/a (Linux-only)"
STATUS_AVAILABLE = "available (gamemoded detected)"
STATUS_MISSING = "not installed (optional)"


def gamemode_status() -> str:
    """Return GameMode availability as one human-readable string.

    Pure and non-interactive: it reads ``platform.system()`` and PATH, and
    performs no I/O beyond ``shutil.which``. Never prompts, never installs,
    never writes to stdout, never blocks.

    Returns:
        :data:`STATUS_NA` off Linux, :data:`STATUS_AVAILABLE` when
        ``gamemoded`` is on PATH, else :data:`STATUS_MISSING`.
    """
    if platform.system() != "Linux":
        return STATUS_NA
    if shutil.which(GAMEMODED_EXECUTABLE):
        return STATUS_AVAILABLE
    return STATUS_MISSING


def check_gamemode() -> str:
    """Log GameMode availability once at launch and return the status string.

    Kept as the launcher's entry point (the name is part of the launch
    contract) but reduced to logging: the fix for D-07 is that the launch path
    can no longer do anything to the user's system or their terminal.

    Returns:
        The same string :func:`gamemode_status` produces.
    """
    status = gamemode_status()
    logger.info("GameMode: %s", status)
    return status
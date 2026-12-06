"""The dependency contract: what WowFactor is VERIFIED against, and what it runs on.

FIX-D32 (DEPENDENCY, MEDIUM — uncontrolled drift):

Two separate failures were stacked here.

1. The launcher ran ``pip install --upgrade -r requirements.txt`` on EVERY
   non-venv launch. ``--upgrade`` inside a range pin such as
   ``textual>=8.0,<9.0`` means a minor-version jump (8.2 -> 8.9) lands
   silently, with no user action and no record.
2. ``ui/app.py`` then "verified" the install with ``textual.__version__
   .startswith("8.")`` — a PREFIX check. 8.9 passes that gate and is reported
   as verified against 8.x despite never having been run.

So the app claimed verification it had not performed, and the launcher created
the unverified version that made the claim false.

The fix is a single, explicit KNOWN-GOOD list here — the exact distribution
versions this build was actually run against — plus one resolver both consumers
share. ``ui/app.py`` imports :func:`version_audit` so the warning it prints is
derived from the same table the launcher checks, and a prefix-only gate cannot
come back.

Deliberately NOT a hard pin: a range in ``requirements.txt`` /
``pyproject.toml`` still governs what pip MAY install. This module reports the
distance between "allowed" and "verified"; it does not forbid a newer patch.
Blocking on a mismatch would be worse than the drift it prevents — it would
turn a working install into a failed launch over a difference nobody measured.
"""

from __future__ import annotations

import logging
from importlib import metadata
from typing import Dict, Optional

logger = logging.getLogger(__name__)

#: Distribution -> the EXACT version WowFactor was run and tested against.
#: Source: ``.venv`` of this repository (CPython 3.14.10), cross-checked
#: against the CPython 3.12.16 build used for the boot gate.
VERIFIED_VERSIONS: Dict[str, str] = {
    "textual": "8.2.8",
    "rich": "14.3.3",
    "psutil": "7.2.2",
    "py-cpuinfo": "9.0.0",
    "textual-plotext": "1.0.1",
    "plotext": "5.3.2",
}

#: Distributions that are genuinely optional. Absence is reported, never fatal.
OPTIONAL_DISTRIBUTIONS: frozenset[str] = frozenset()


def installed_version(distribution: str) -> Optional[str]:
    """Return the installed version of ``distribution``, or ``None``.

    ``None`` means "not installed" — it is never conflated with an empty
    string, so a caller can tell missing from present-but-unknown.
    """
    try:
        return metadata.version(distribution)
    except metadata.PackageNotFoundError:
        return None


def version_audit() -> Dict[str, Dict[str, Optional[str]]]:
    """Compare the install against :data:`VERIFIED_VERSIONS`.

    Returns one entry per verified distribution:

    ``{"verified": "8.2.8", "installed": "8.2.8" | None,
       "state": "verified" | "unverified" | "missing"}``

    ``unverified`` means present at a DIFFERENT version — the case the old
    ``startswith("8.")`` prefix gate waved through.
    """
    audit: Dict[str, Dict[str, Optional[str]]] = {}
    for distribution, verified in VERIFIED_VERSIONS.items():
        installed = installed_version(distribution)
        if installed is None:
            state = "missing"
        elif installed == verified:
            state = "verified"
        else:
            state = "unverified"
        audit[distribution] = {
            "verified": verified,
            "installed": installed,
            "state": state,
        }
    return audit


def unverified_distributions() -> Dict[str, Dict[str, Optional[str]]]:
    """Only the distributions that are NOT at their verified version."""
    return {
        name: entry
        for name, entry in version_audit().items()
        if entry["state"] != "verified"
    }


def describe_unverified() -> str:
    """One-line, human-readable summary of the drift (empty when all verified).

    Used by both the launcher log and ``ui/app.py`` so the two never phrase
    the same fact differently.
    """
    drift = unverified_distributions()
    if not drift:
        return ""
    parts = []
    for name, entry in sorted(drift.items()):
        installed = entry["installed"] or "not installed"
        parts.append(f"{name} {installed} (verified against {entry['verified']})")
    return "; ".join(parts)


def log_version_audit() -> Dict[str, Dict[str, Optional[str]]]:
    """Log the audit at the right level and return it.

    ``missing`` is a warning (the app may not import); ``unverified`` is a
    warning too — that is exactly the silent minor-version jump D-32 is about.
    A fully verified install logs at INFO.
    """
    audit = version_audit()
    drift = describe_unverified()
    if drift:
        logger.warning(
            "Dependency drift — not the verified install: %s. "
            "WowFactor is tested against the versions in core.versions.VERIFIED_VERSIONS.",
            drift,
        )
    else:
        logger.info("Dependencies verified: %s",
                    ", ".join(f"{k}=={v['verified']}"
                              for k, v in sorted(audit.items())))
    return audit
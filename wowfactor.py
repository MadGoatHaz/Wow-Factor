#!/usr/bin/env python3
"""WowFactor launcher — sets up venv and launches the TUI application."""

import sys
import os
import re
import subprocess
import platform
import logging

VERSION = "1.1.1"

VENV_DIR = ".venv"
REQUIREMENTS_FILE = "requirements.txt"
# FIX-D01 (DATA-INTEGRITY): the launcher's log was the CWD-relative "logs/" —
# `cd /tmp && .../wowfactor.py` appended to /tmp/logs/wowfactor.log instead of
# the project's log, so launch failures looked like they had no history. This
# module runs BEFORE sys.path is configured, so core.paths cannot be imported
# here; the root is derived from __file__ the same way (and matches
# core.paths.PROJECT_ROOT, which the in-venv process uses).
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(PROJECT_ROOT, "logs")
LOG_FILE = os.path.join(LOG_DIR, "wowfactor.log")
# FIX-D01: requirements.txt is part of the SHIPPED contract (git-tracked), so
# it is resolved against the package root, never the CWD — the same bug class
# as the log path above.
REQUIREMENTS_PATH = os.path.join(PROJECT_ROOT, REQUIREMENTS_FILE)
# FIX-D32 (DEPENDENCY): the launcher no longer AUTHORSHIP the dependency
# contract. It used to carry a hardcoded REQUIRED_PACKAGES list and rewrite
# requirements.txt from it on every launch, so the file could silently drift
# from pyproject.toml (which declares the same dependencies) and from any local
# edit. Both files are now the single contract and the launcher only READS them;
# tests/test_launcher_contract.py pins that they agree.
#: Leading distribution name of a bare PEP 508 requirement line.
_REQUIREMENT_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")
#
# The known-good versions live in core.versions.VERIFIED_VERSIONS — the exact
# set this build was run against — and ui/app.py reads the SAME table, so the
# "verified against" claim is derived from one list instead of a version prefix.


def _ensure_requirements_file() -> None:
    """Verify the shipped requirements file is present. NEVER author it.

    FIX-D32: the old launcher created ``requirements.txt`` from a hardcoded
    ``REQUIRED_PACKAGES`` list whenever it was missing. That list could drift
    from ``pyproject.toml`` (which declares the same dependencies independently)
    and from the user's own edits, and the drift was written to disk on every
    launch. The file is git-tracked and shipped; if it is absent the install is
    broken, and the honest response is to say so rather than invent a contract.
    """
    if os.path.exists(REQUIREMENTS_PATH):
        logging.info("Using shipped %s.", REQUIREMENTS_FILE)
        return
    logging.critical(
        "Fatal: %s is missing from the project root. It is a shipped, "
        "git-tracked file — restore it (e.g. `git checkout -- %s`) rather "
        "than regenerating it from a hardcoded list.",
        REQUIREMENTS_FILE, REQUIREMENTS_FILE,
    )
    sys.exit(1)


def _dependencies_satisfied(venv_python: str) -> bool:
    """True when every declared distribution is already installed.

    FIX-D32: this is what removes the drift. The old launcher ran
    ``pip install --upgrade`` on EVERY non-venv launch, so a minor-version jump
    inside a range pin (``textual>=8.0,<9.0`` -> 8.2 becomes 8.9) landed
    silently. A satisfied install now skips pip entirely: no network, no
    resolution, no silent upgrade, and a launch that cannot move the app's
    dependencies under it.
    """
    probe = (
        "import importlib.metadata as m, sys\n"
        "want = sys.argv[1:]\n"
        "missing = []\n"
        "for d in want:\n"
        "    try:\n"
        "        m.version(d)\n"
        "    except m.PackageNotFoundError:\n"
        "        missing.append(d)\n"
        "sys.exit(1 if missing else 0)\n"
    )
    # The declared distributions are read FROM the contract file, so this list
    # cannot drift from it either.
    dists = _declared_distributions()
    if not dists:
        return False
    try:
        result = subprocess.run(
            [venv_python, "-c", probe, *dists],
            capture_output=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logging.warning("Could not probe installed dependencies: %s", exc)
        return False
    return result.returncode == 0


def _declared_distributions() -> list:
    """Distribution names declared by the shipped requirements file.

    Parsed here rather than imported from ``core``: the launcher runs this
    BEFORE the venv exists, so it must not depend on the venv's packages.
    Comment lines and option lines (``-r``, ``-e``, ``--index-url``) are
    skipped; only the leading distribution name of a bare requirement is
    extracted (``textual>=8.0,<9.0`` -> ``textual``).
    """
    names = []
    try:
        with open(REQUIREMENTS_PATH, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.split("#", 1)[0].strip()
                if not line or line.startswith("-"):
                    continue
                match = _REQUIREMENT_NAME.match(line)
                if match:
                    names.append(match.group(1))
    except OSError as exc:
        logging.warning("Could not read %s: %s", REQUIREMENTS_FILE, exc)
    return names



def _setup_launcher_logging() -> None:
    """Simple logging for the venv launcher (pre-venv)."""
    os.makedirs(LOG_DIR, exist_ok=True)
    for handler in logging.root.handlers[:]:
        logging.root.removeHandler(handler)
        handler.close()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, mode="a"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def check_and_setup_venv_and_launch() -> None:
    """Ensure a virtual environment exists and launch the TUI inside it."""
    _setup_launcher_logging()

    # FIX-D32: verify the shipped contract exists; never author it.
    _ensure_requirements_file()

    venv_path = os.path.join(PROJECT_ROOT, VENV_DIR)
    venv_python_executable = os.path.join(venv_path, "Scripts", "python.exe") if platform.system() == "Windows" else os.path.join(venv_path, "bin", "python")

    # Check if running within a virtual environment
    if sys.prefix == sys.base_prefix:
        logging.info("Not running in a virtual environment. Starting setup...")

        if not os.path.exists(venv_path):
            logging.info("Creating virtual environment at %s ...", venv_path)
            try:
                subprocess.check_call([sys.executable, "-m", "venv", venv_path])
                logging.info("Virtual environment created successfully.")
            except Exception as e:
                logging.critical("Fatal: Error creating virtual environment: %s", e)
                sys.exit(1)
        else:
            logging.info("Virtual environment already exists at %s.", venv_path)

        # FIX-D32: install ONLY what is missing, and never with --upgrade.
        # The old `pip install --upgrade -r requirements.txt` ran on every
        # launch and silently moved the app to a newer minor version inside
        # its own range pin; ui/app.py's prefix-only "8." gate then reported
        # that untested version as verified.
        if _dependencies_satisfied(venv_python_executable):
            logging.info(
                "All declared dependencies are already installed — "
                "skipping pip (no dependency drift on this launch)."
            )
        else:
            logging.info(
                "Installing missing dependencies from %s (no --upgrade) ...",
                REQUIREMENTS_FILE,
            )
            try:
                subprocess.check_call(
                    [venv_python_executable, "-m", "pip", "install", "-r",
                     REQUIREMENTS_PATH]
                )
                logging.info("Dependencies installed successfully.")
            except Exception as e:
                logging.critical("Fatal: Dependency installation failed: %s", e)
                sys.exit(1)

        logging.info("Setup complete. Launching application inside the virtual environment...")
        print("\n" + "=" * 80 + "\nSETUP COMPLETE. LAUNCHING APPLICATION...\n" + "=" * 80)

        # Re-launch THIS script inside the virtual environment
        try:
            os.execlp(venv_python_executable, venv_python_executable, os.path.abspath(__file__), *sys.argv[1:])
        except Exception as e:
            logging.critical("Fatal: Error re-launching in virtual environment: %s", e)
            sys.exit(1)
    else:
        # Running inside the virtual environment — launch the TUI
        if PROJECT_ROOT not in sys.path:
            sys.path.insert(0, PROJECT_ROOT)

        # Initialise structured logging BEFORE importing core modules
        from core.logging_config import setup_logging as init_logging
        init_logging(level="INFO", log_file=LOG_FILE)

        logging.info("Running in a virtual environment. Launching WowFactor TUI ...")

        # FIX-D32: report drift against the KNOWN-GOOD list (core.versions),
        # not against a version prefix. This replaces the startswith("8.")
        # check in ui/app.py, which passed 8.9 untested.
        try:
            from core.versions import log_version_audit
            log_version_audit()
        except ImportError:
            logging.warning("Could not import the dependency version audit.")

        # FIX-D07 (HIGH): report GameMode as a FACT. This used to be an
        # interactive prompt that offered to run `sudo apt install gamemode`
        # and then slept two seconds on every launch. core.system_deps is now
        # pure: no stdin, no subprocess, no stdout, no sleep — and it returns
        # the same string Settings -> DATA renders, so the two cannot disagree.
        try:
            from core.system_deps import check_gamemode
            check_gamemode()
        except ImportError:
            logging.warning("Could not import the GameMode status checker.")

        try:
            import textual
            logging.info("Textual %s loaded.", textual.__version__)

            from ui.app import WowFactorTUI

            app = WowFactorTUI()
            app.run()

        except ImportError as e:
            logging.critical("FATAL: Required module cannot be imported: %s", e)
            sys.exit(1)
        except Exception as e:
            logging.critical("Unexpected error launching WowFactor TUI", exc_info=True)
            sys.exit(1)


if __name__ == "__main__":
    # Python Version Check (MUST BE FIRST)
    if sys.version_info < (3, 12):
        print("=" * 80 + "\nFATAL ERROR: INCOMPATIBLE PYTHON VERSION\n" + "=" * 80)
        print(f"This script requires Python 3.12 or newer. You are using {sys.version.split()[0]}.")
        print("Please update your Python installation from https://www.python.org/downloads/")
        sys.exit(1)

    check_and_setup_venv_and_launch()
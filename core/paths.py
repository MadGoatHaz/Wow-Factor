#!/usr/bin/env python3
"""Package-root-anchored filesystem paths (D-01 / DATA-INTEGRITY).

ROOT CAUSE this module exists
-----------------------------
``BENCHMARK_DIR``, ``EXPORT_DIR`` and ``LOG_FILE`` used to be CWD-RELATIVE
string constants (``"benchmark_results"``, ``"data/exports"``, ``"logs/..."``).
Every one of them therefore resolved against the directory the user happened
to launch the app from:

    cd /tmp && /path/to/WowFactor/.venv/bin/python /path/to/WowFactor/wowfactor.py

...created ``/tmp/benchmark_results/`` and ``/tmp/logs/`` and showed the main
menu's "NO RESULTS YET" status strip, because the 4056-file corpus sitting next
to the code was never looked at. The user's history looked deleted; it had
merely been split by the CWD. ``wowfactor.py`` already computed the project
root — it only ever inserted it into ``sys.path`` and never used it for data.

THE FIX
-------
Every data path is derived from ``__file__`` (the PACKAGE ROOT), never from
``os.getcwd()``. ``os.chdir`` is deliberately NOT used as the fix: chdir would
silently change the meaning of every relative path in the process — including
paths a caller passes on purpose — so anchoring the constants is both narrower
and more honest.

TEST REDIRECTABILITY (preserved from commit 07afe92 / FIX-CORPUS-ISOLATION)
---------------------------------------------------------------------------
The consumers keep these as plain MODULE ATTRIBUTES whose *default* comes from
here::

    # core/benchmark.py
    BENCHMARK_DIR = corpus_dir()

so a test can still do ``monkeypatch.setattr(benchmark, "BENCHMARK_DIR", tmp)``
and the core write-redirect guard (``core.benchmark._resolve_write_dir``) still
compares ``os.path.realpath(BENCHMARK_DIR)`` against the guarded corpus. Only
the DEFAULT moved; the indirection is untouched.

LIMITATION (disclosed, not hidden)
----------------------------------
``PROJECT_ROOT`` is "the directory containing the ``core`` package". That is
the repository root when the app is run from a checkout (the only supported
mode — ``wowfactor.py`` is the entry point). If the package were ever installed
into ``site-packages``, these paths would anchor to the site directory instead
of a user data directory; that packaging mode does not exist here.
"""

from __future__ import annotations

import os

#: Absolute path of the directory that CONTAINS the ``core`` package.
#: ``core/paths.py`` -> dirname -> ``core/`` -> dirname -> repository root.
PROJECT_ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: The user's benchmark corpus. NEVER created by a read path.
CORPUS_DIRNAME = "benchmark_results"

#: Export artefacts (R-07 / plan §6.2): exports never go to the CWD.
EXPORT_DIRNAME = os.path.join("data", "exports")

#: Rotating application log.
LOG_DIRNAME = "logs"
LOG_FILENAME = "wowfactor.log"


def corpus_dir() -> str:
    """Absolute path of the benchmark corpus (``<root>/benchmark_results``)."""
    return os.path.join(PROJECT_ROOT, CORPUS_DIRNAME)


def export_dir() -> str:
    """Absolute path of the export directory (``<root>/data/exports``)."""
    return os.path.join(PROJECT_ROOT, EXPORT_DIRNAME)


def log_dir() -> str:
    """Absolute path of the log directory (``<root>/logs``)."""
    return os.path.join(PROJECT_ROOT, LOG_DIRNAME)


def log_file() -> str:
    """Absolute path of the rotating log file (``<root>/logs/wowfactor.log``)."""
    return os.path.join(log_dir(), LOG_FILENAME)
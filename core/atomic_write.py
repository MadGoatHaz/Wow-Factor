#!/usr/bin/env python3
"""Atomic file replacement (D-19 / DATA-INTEGRITY).

THE DEFECT
----------
Every persistent write in this project was ``open(path, "w")`` followed by a
multi-step payload write. ``open(..., "w")`` TRUNCATES the destination
immediately, so a crash, a SIGKILL, or a full disk anywhere between the
truncate and the final flush leaves the destination holding a ZERO-BYTE or
TRUNCATED file:

* ``benchmark_results/results_*.json`` — a permanently corrupt corpus record.
  ``core.results.ResultIndex`` classifies it "corrupt" forever and the score is
  gone with no trace of what it was (reproduced: a 10-byte fragment,
  ``work/scratch/dataintegrity/probe_dataintegrity_before.py`` P3);
* ``~/.config/wowfactor/settings.json`` — TOTAL preference loss. The same probe
  reduced a valid ``{"theme": "high-contrast"}`` store to ``{\\n `` and the next
  start silently fell back to defaults;
* the four export formats — a half-written CSV/XML/YAML/JSON artefact.

THE FIX
-------
Write the payload to a temporary file **in the same directory** (so the final
step is a same-filesystem rename), flush + ``fsync`` it, then ``os.replace`` it
onto the destination. ``os.replace`` is atomic on POSIX and on Windows, so a
reader ever sees either the complete old file or the complete new file — never
a fragment. On ANY error the temporary file is unlinked and the original error
propagates, so the destination is left exactly as it was.

Temp-file naming keeps the scratch file invisible to every reader in this
project: it is dot-prefixed, ``.tmp``-suffixed and therefore never matches the
``name.endswith(".json")`` filters in ``core.benchmark._get_all_valid_scores``,
``core.benchmark.cleanup_invalid_scores`` or ``core.results.ResultIndex``.

ORPHANED SCRATCH FILES (FIX-R3-03)
----------------------------------
That invisibility has a cost the original docstring did not disclose: the
error paths unlink the scratch file, but a SIGKILL, a power cut or an
interpreter abort between ``mkstemp`` and ``os.replace`` cannot be caught, and
nothing in the repository ever removed what those left behind. Orphans
accumulated forever, one per crash.

:func:`sweep_orphan_temps` now removes them, and ``atomic_open`` calls it once
per directory per process. It is deliberately narrow — shape, age, kind and
place are all constrained (see the block above the function) — so a live
writer's scratch file, a symlink, or a user's own ``.something.tmp`` is never
touched. Visibility is unchanged: the sweeper only ever sees the dot-prefixed
``.tmp`` names no reader matches.

SCOPE NOTE
----------
This closes TRUNCATION, not power-loss durability of the directory entry. The
file's own data is fsynced before the rename; the directory entry itself is not
fsynced (a power cut in that window can still lose the rename on some
filesystems). That is the correct trade for an interactive TUI and is stated
here rather than implied.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import re
import tempfile
import threading
import time
from typing import Iterator, Optional

logger = logging.getLogger(__name__)

#: Suffix for the scratch file. Never ``.json`` — see the module docstring.
_TMP_SUFFIX = ".tmp"

_MODE_LOCK = threading.Lock()
_process_default_mode: Optional[int] = None


# ============================================================================
# ORPHANED SCRATCH FILES (FIX-R3-03)
# ============================================================================
#
# ``atomic_open`` unlinks its scratch file on every ERROR path it can see:
# ``fdopen`` failure, a body exception, a failed ``os.replace``, even a
# ``BaseException`` such as ``KeyboardInterrupt``. What it cannot see is a
# SIGKILL, a power cut, or an interpreter abort between ``mkstemp`` and
# ``os.replace``. Those leave ``.{destination}.{random}.tmp`` behind, and
# NOTHING in this repository ever removed them — a repo-wide grep for ``.tmp``
# found no reference outside this module. They accumulate forever, one per
# crash, in the corpus, the export and the config directories.
#
# THE FIX is a conservative sweeper. It is deliberately narrow, because the
# cost of deleting a file that is NOT ours is far worse than the cost of an
# orphan surviving one more launch:
#
#   1. SHAPE — the name must match ``_ORPHAN_TMP_RE``: dot-prefixed, ending in
#      ``.tmp``, with the 8-character ``[0-9A-Za-z_]`` random segment
#      ``tempfile.mkstemp`` inserts (measured on CPython 3.14: exactly 8
#      characters from ``0-9a-z_``). A user's ``notes.txt`` or ``data.csv``
#      never matches.
#   2. AGE — the file must be untouched for ``ORPHAN_TMP_MAX_AGE_SECONDS``.
#      A live atomic write holds its scratch file for milliseconds; an hour of
#      silence means no writer owns it. This is the same heuristic every
#      ``/tmp`` cleaner uses, and it is what makes the sweep safe against a
#      slow or paused writer.
#   3. KIND — a regular file only. Symlinks, directories and sockets are
#      skipped, so the sweeper cannot be turned into a deletion vector by a
#      planted link.
#   4. PLACE — it only ever runs on a directory this module is actively
#      writing to, reached through ``atomic_open``. Arbitrary paths are never
#      swept.
#
# Visibility is unchanged: the scratch name is dot-prefixed and ``.tmp``-
# suffixed, so it never matches the ``name.endswith(".json")`` filters in
# ``core.benchmark`` or ``core.results``. Readers never see it, and the sweeper
# never sees a reader's file.
#
# TRIGGER — the sweep runs at most ONCE PER DIRECTORY PER PROCESS, on the first
# ``atomic_open`` into that directory. A directory that is never written keeps
# its orphans until the first write; that is stated here rather than hidden,
# and it bounds accumulation to "one launch" instead of "forever".
_ORPHAN_TMP_RE = re.compile(r"^\..+\.[0-9A-Za-z_]{8}\.tmp$")

#: Seconds a scratch file must sit untouched before it is considered orphaned.
#: One hour is generous: the slowest write this project makes (a multi-megabyte
#: CSV export) completes in well under a second.
ORPHAN_TMP_MAX_AGE_SECONDS: float = 3600.0

_swept_directories: set[str] = set()
_sweep_lock = threading.Lock()


def sweep_orphan_temps(
    directory: str,
    max_age_seconds: float = ORPHAN_TMP_MAX_AGE_SECONDS,
    *,
    now: Optional[float] = None,
) -> int:
    """Remove orphaned ``atomic_open`` scratch files from ``directory``.

    Args:
        directory: a directory this project writes to. Missing directories are
            a no-op (nothing to clean).
        max_age_seconds: how long a scratch file must have been untouched to
            count as orphaned. ``0`` sweeps every shaped file regardless of
            age — for tests and maintenance, not for the lazy hook.
        now: injectable clock, for deterministic tests.

    Returns:
        How many files were removed. Never raises: a sweep is best-effort
        housekeeping and must not be able to break a write.
    """
    if not os.path.isdir(directory):
        return 0

    cutoff = (time.time() if now is None else now) - max_age_seconds
    removed = 0
    try:
        entries = list(os.scandir(directory))
    except OSError as exc:
        logger.debug("orphan sweep skipped %s: %s", directory, exc)
        return 0

    for entry in entries:
        try:
            if not _ORPHAN_TMP_RE.match(entry.name):
                continue
            # Regular files only — never a symlink, directory or socket.
            if not entry.is_file(follow_symlinks=False):
                continue
            if entry.stat(follow_symlinks=False).st_mtime > cutoff:
                continue
            os.unlink(entry.path)
            removed += 1
        except OSError as exc:
            # A file that vanished, or one we cannot unlink: skip it. The sweep
            # is housekeeping and must never surface as a write failure.
            logger.debug("orphan sweep skipped %s: %s", entry.path, exc)
            continue

    if removed:
        logger.info(
            "Removed %d orphaned atomic-write scratch file(s) from %s",
            removed, directory,
        )
    return removed


def _maybe_sweep(directory: str) -> int:
    """Sweep ``directory`` at most once per process (memoised by realpath)."""
    try:
        key = os.path.realpath(directory)
    except OSError:  # pragma: no cover - exotic filesystems
        key = directory
    with _sweep_lock:
        if key in _swept_directories:
            return 0
        _swept_directories.add(key)
    return sweep_orphan_temps(directory)


def reset_sweep_memo() -> None:
    """Forget which directories have been swept (test hook)."""
    with _sweep_lock:
        _swept_directories.clear()

#: ``fsync`` errnos that mean "this filesystem cannot do it" rather than "the
#: data did not land". Those are tolerated — a network mount or an exotic fd
#: would otherwise make every write fail. Everything else, above all ENOSPC and
#: EIO (the actual disk-full signals), PROPAGATES: swallowing them would report
#: a successful write on a full disk, which is the D-02 defect class.
_UNSUPPORTED_FSERRNOS = frozenset(
    name for name in ("ENOSYS", "EINVAL", "EOPNOTSUPP", "ENOTSUP", "EBADF", "EPERM")
    if hasattr(errno, name)
)


def _fsync_unsupported(exc: OSError) -> bool:
    """True when ``exc`` says the filesystem cannot fsync (not that data was lost)."""
    return getattr(exc, "errno", None) in {
        getattr(errno, name, None) for name in _UNSUPPORTED_FSERRNOS
    }


def _default_file_mode() -> int:
    """The mode ``open(path, "w")`` would have given a new file (0o666 & ~umask).

    ``tempfile.mkstemp`` creates 0600 files, so without this an atomic rewrite
    would silently tighten the permissions of every rewritten file. The umask is
    probed once under a lock (``os.umask`` is process-global and not atomic with
    respect to other threads).
    """
    global _process_default_mode
    with _MODE_LOCK:
        if _process_default_mode is None:
            try:
                mask = os.umask(0)
                os.umask(mask)
            except (OSError, AttributeError):  # pragma: no cover - exotic platforms
                mask = 0o022
            _process_default_mode = 0o666 & ~mask
        return _process_default_mode


def _target_mode(path: str) -> int:
    """Preserve the destination's mode when it exists, else the process default."""
    try:
        return os.stat(path).st_mode & 0o777
    except OSError:
        return _default_file_mode()


def _unlink_quietly(path: str) -> None:
    with contextlib.suppress(OSError):
        os.unlink(path)


@contextlib.contextmanager
def atomic_open(
    path: str,
    mode: str = "w",
    encoding: Optional[str] = None,
    newline: Optional[str] = None,
    fsync: bool = True,
) -> Iterator:
    """Atomically replace ``path`` with whatever is written inside the block.

    Usage::

        with atomic_open(dest, "w", encoding="utf-8") as fh:
            fh.write(payload)

    On a clean exit the temporary file is renamed onto ``path``. On ANY
    exception the temporary file is removed and the exception propagates — the
    caller sees the real error and ``path`` keeps its previous content (or stays
    absent).

    Args:
        path: destination file. Its parent directory is created if missing.
        mode: text mode; only write modes make sense (``"w"``).
        encoding: forwarded to ``open``.
        newline: forwarded to ``open`` (needed for ``csv`` writers).
        fsync: flush + fsync the payload before the rename (default True).
    """
    if "r" in mode:
        raise ValueError(f"atomic_open requires a write mode, got {mode!r}")

    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    # FIX-R3-03: clean up scratch files a PREVIOUS crash left behind. Once per
    # directory per process, and only ever in a directory we are writing to.
    _maybe_sweep(directory)

    # Same directory as the destination => os.replace is a same-filesystem
    # rename, which is what makes it atomic (a cross-device rename would fail).
    base = os.path.basename(path)
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{base}.", suffix=_TMP_SUFFIX, dir=directory
    )
    try:
        with contextlib.suppress(OSError, AttributeError):
            os.fchmod(fd, _target_mode(path))
        handle = os.fdopen(fd, mode, encoding=encoding, newline=newline)
    except BaseException:
        # fdopen failed and still owns (or leaked) the descriptor — close it
        # explicitly, then drop the scratch file.
        with contextlib.suppress(OSError):
            os.close(fd)
        _unlink_quietly(tmp_path)
        raise

    try:
        with handle as fh:
            yield fh
            fh.flush()
            if fsync:
                try:
                    os.fsync(fh.fileno())
                except OSError as exc:
                    if not _fsync_unsupported(exc):
                        # ENOSPC / EIO / EDQUOT: the payload did NOT land.
                        # Fail loudly — the caller must not report success.
                        raise
                    logger.debug("fsync(%s) unsupported (%s); continuing",
                                 tmp_path, exc)
                except ValueError:  # pragma: no cover - invalid descriptor
                    logger.debug("fsync(%s) skipped: invalid descriptor", tmp_path)
        os.replace(tmp_path, path)
    except BaseException:
        # The destination was NEVER touched: the payload lived in tmp_path.
        _unlink_quietly(tmp_path)
        logger.error("atomic write to %s failed; %s removed, destination intact",
                     path, tmp_path)
        raise


def atomic_write_bytes(path: str, data: bytes, fsync: bool = True) -> None:
    """Atomically write ``data`` to ``path`` (convenience wrapper)."""
    with atomic_open(path, "wb", fsync=fsync) as fh:
        fh.write(data)


def atomic_write_text(
    path: str, text: str, encoding: str = "utf-8", fsync: bool = True
) -> None:
    """Atomically write ``text`` to ``path`` (convenience wrapper)."""
    with atomic_open(path, "w", encoding=encoding, fsync=fsync) as fh:
        fh.write(text)
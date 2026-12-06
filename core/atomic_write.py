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
import tempfile
import threading
from typing import Iterator, Optional

logger = logging.getLogger(__name__)

#: Suffix for the scratch file. Never ``.json`` — see the module docstring.
_TMP_SUFFIX = ".tmp"

_MODE_LOCK = threading.Lock()
_process_default_mode: Optional[int] = None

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
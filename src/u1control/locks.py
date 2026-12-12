"""Locks between OrcaSlicer windows (separate processes) on files they share, through a sidecar `<file>.lock`
opened by path. flock on macOS/Linux, msvcrt.locking on Windows; both are released by the OS when the process ends."""

import contextlib
import os
import threading
import time

try:
    import fcntl
except ImportError:   # Windows
    fcntl = None
    import msvcrt

WAIT = 2.0   # how long a save waits for another window's save; then the caller refuses to write

_held = {}   # lock path -> open file: session locks this process holds (claim)
_held_lock = threading.Lock()


def _try(f):
    """Take the exclusive lock on open file f without waiting; False when another holder has it."""
    try:
        if fcntl:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def _unlock(f):
    with contextlib.suppress(OSError):
        if fcntl:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        else:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def _open(path):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    return open(path, "a+b")


@contextlib.contextmanager
def exclusive(path, wait=None):
    """Yields True holding the lock on `path` (a .lock file), or False without it: the folder can't hold a lock
    file, or another window kept it longer than `wait` seconds. The caller must not write the file on False."""
    wait = WAIT if wait is None else wait
    try:
        f = _open(path)
    except OSError:
        yield False
        return
    try:
        deadline, got = time.monotonic() + wait, _try(f)
        while not got and time.monotonic() < deadline:
            time.sleep(0.01)
            got = _try(f)
        try:
            yield got
        finally:
            if got:
                _unlock(f)
    finally:
        f.close()


def replace(src, dst, tries=20):
    """os.replace, retried briefly: on Windows it is refused while another window reads or replaces the same file."""
    for n in range(tries):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if n == tries - 1:
                raise
            time.sleep(0.025)


def remove(path, tries=20):
    """os.remove, retried briefly as replace() is; a file already gone is fine."""
    for n in range(tries):
        try:
            return os.remove(path)
        except FileNotFoundError:
            return None
        except PermissionError:
            if n == tries - 1:
                raise
            time.sleep(0.025)


def claim(path):
    """Hold the lock on `path` for the rest of this process (or until release): True when this process holds it,
    False when another window does. Claiming again in the same process is True."""
    path = _key(path)
    with _held_lock:
        if path in _held:
            return True
        try:
            f = _open(path)
        except OSError:
            return False
        if not _try(f):
            f.close()
            return False
        _held[path] = f
        return True


def _key(path):
    """One spelling per file: Windows takes / and \\ and any letter case for the same lock."""
    return os.path.normcase(os.path.abspath(path))


def release(path):
    path = _key(path)
    with _held_lock:
        f = _held.pop(path, None)
    if f is not None:
        _unlock(f)
        f.close()

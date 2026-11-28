"""Small stdlib-only re-entrant advisory file locks for cross-process state updates."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Dict


class InterProcessFileLock:
    """Serialize cooperating processes and threads using one persistent lock file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        self._thread_lock = threading.RLock()
        self._local = threading.local()

    def __enter__(self) -> "InterProcessFileLock":
        self._thread_lock.acquire()
        depth = getattr(self._local, "depth", 0)
        if depth:
            self._local.depth = depth + 1
            return self

        handle = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
            handle = os.fdopen(fd, "r+b", buffering=0)
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            self._local.handle = handle
            self._local.depth = 1
            return self
        except BaseException:
            if handle is not None:
                handle.close()
            self._thread_lock.release()
            raise

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        depth = getattr(self._local, "depth", 0)
        try:
            if depth > 1:
                self._local.depth = depth - 1
            elif depth == 1:
                handle = self._local.handle
                try:
                    if os.name == "nt":
                        import msvcrt

                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                finally:
                    handle.close()
                    del self._local.handle
                    del self._local.depth
        finally:
            self._thread_lock.release()
        return False


_registry_guard = threading.Lock()
_registry: Dict[str, InterProcessFileLock] = {}


def get_file_lock(path: Path) -> InterProcessFileLock:
    """Return the process-local shared lock object for a canonical lock-file path."""
    canonical = os.path.normcase(str(Path(path).resolve()))
    with _registry_guard:
        lock = _registry.get(canonical)
        if lock is None:
            lock = InterProcessFileLock(Path(canonical))
            _registry[canonical] = lock
        return lock

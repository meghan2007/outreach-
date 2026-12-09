from __future__ import annotations

import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl

BASE_DIR = Path(__file__).resolve().parent
IS_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
SCRATCH_DIR = (
    Path(tempfile.gettempdir()) / "recruiter_outreach_scratch"
    if IS_VERCEL
    else BASE_DIR.parent / "scratch"
)
LOCK_FILE_PATH = SCRATCH_DIR / ".word_com.lock"

_THREAD_LOCK = threading.Lock()


@contextmanager
def word_com_lock(timeout_seconds: float = 60.0) -> Iterator[None]:
    """Serialize Microsoft Word COM access across threads and processes."""
    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    acquired_thread = _THREAD_LOCK.acquire(timeout=timeout_seconds)
    if not acquired_thread:
        raise TimeoutError("Timed out waiting for in-process Word COM lock.")

    file_handle = None
    locked_file = False
    deadline = time.monotonic() + timeout_seconds

    try:
        file_handle = open(LOCK_FILE_PATH, "a+", encoding="utf-8")
        while True:
            try:
                if os.name == "nt":
                    file_handle.seek(0)
                    msvcrt.locking(file_handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(file_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked_file = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for file-based Word COM lock.")
                time.sleep(0.1)

        yield
    finally:
        if locked_file and file_handle is not None:
            try:
                if os.name == "nt":
                    file_handle.seek(0)
                    msvcrt.locking(file_handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(file_handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        if file_handle is not None:
            file_handle.close()
        _THREAD_LOCK.release()

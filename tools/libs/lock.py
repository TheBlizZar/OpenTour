from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

WAIT_S = 120

def _try_lock(handle) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False

@contextlib.contextmanager
def publishing(out_setting: Path, wait: float = WAIT_S):
    out_setting.parent.mkdir(parents=True, exist_ok=True)
    with (out_setting.parent / ".publish.lock").open("a+b") as handle:
        until = time.monotonic() + wait
        while not _try_lock(handle):
            if time.monotonic() > until:
                raise SystemExit("another publication is running")
            time.sleep(0.5)
        yield

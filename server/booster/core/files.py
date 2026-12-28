from __future__ import annotations

import functools
import time
from pathlib import Path

CHECK_EVERY = 1.0

def signature(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size

def reloading(path: Path):
    def wrap(read):
        box = {"seen": None, "at": 0.0, "value": None, "full": False}

        @functools.wraps(read)
        def value():
            t = time.monotonic()
            if box["full"] and t - box["at"] < CHECK_EVERY:
                return box["value"]
            seen = signature(path)
            if not box["full"] or seen != box["seen"]:
                try:
                    box["value"] = read()
                except Exception as exc:
                    if not box["full"]:
                        raise
                    print(f"[files] {path.name} unreadable, previous version kept: {type(exc).__name__}: {exc}")
                box["seen"], box["full"] = seen, True
            box["at"] = t
            return box["value"]
        return value
    return wrap

def derived(*parents):
    def wrap(build):
        box: dict = {"from": None, "value": None}

        @functools.wraps(build)
        def value():
            now = tuple(parent() for parent in parents)
            last = box["from"]
            if last is None or any(a is not b for a, b in zip(now, last)):
                try:
                    box["value"] = build()
                except Exception as exc:
                    if last is None:
                        raise
                    print(f"[files] {build.__name__} kept as it was: {type(exc).__name__}: {exc}")
                box["from"] = now
            return box["value"]
        return value
    return wrap

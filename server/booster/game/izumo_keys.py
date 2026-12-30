from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from booster.core.files import signature, write_private

try:
    import fcntl
except ImportError:
    fcntl = None

KEY_TTL = 48 * 3600
KEYS_PER_PLAYER = 8
PUBLIC_SLICE = slice(32, 44)

@contextmanager
def _exclusive(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as handle:
        if fcntl is None:
            yield
            return
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)

class IzumoKeyStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._keys: dict[str, dict] = {}

    @contextmanager
    def _changing(self):
        with self._lock, _exclusive(self.path):
            stored = json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}
            now = time.time()
            keys = {p: k for p, k in stored.items() if now - k["created"] < KEY_TTL}
            yield keys
            write_private(self.path, json.dumps(keys))

    def issue(self, player_id: str, key: bytes, friends: list[str]) -> None:
        with self._changing() as keys:
            mine = sorted((p for p, k in keys.items() if k["player"] == player_id), key=lambda p: keys[p]["created"])
            for public in mine[:max(0, len(mine) + 1 - KEYS_PER_PLAYER)]:
                del keys[public]
            for public in mine[-KEYS_PER_PLAYER + 1:]:
                keys[public]["friends"] = friends
            keys[key[PUBLIC_SLICE].hex()] = {"player": player_id, "key": key.hex(), "created": int(time.time()),
                                             "friends": friends}

    def share_friends(self, friends: dict[str, list[str]]) -> None:
        with self._changing() as keys:
            for entry in keys.values():
                if entry["player"] in friends:
                    entry["friends"] = friends[entry["player"]]

    def entry(self, public_part: bytes, player_id: str) -> dict | None:
        seen = signature(self.path)
        if seen != self._seen:
            try:
                self._keys = json.loads(self.path.read_text(encoding="utf-8")) if seen else {}
                self._seen = seen
            except (OSError, ValueError):
                pass
        entry = self._keys.get(public_part.hex())
        if entry is None or entry["player"] != player_id or time.time() - entry["created"] >= KEY_TTL:
            return None
        return entry

    def lookup(self, public_part: bytes, player_id: str) -> bytes | None:
        entry = self.entry(public_part, player_id)
        return bytes.fromhex(entry["key"]) if entry else None

    def friends(self, public_part: bytes, player_id: str) -> frozenset[int] | None:
        listed = (self.entry(public_part, player_id) or {}).get("friends")
        return None if listed is None else frozenset(int.from_bytes(bytes.fromhex(p), "little") for p in listed)

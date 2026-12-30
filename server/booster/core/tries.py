from __future__ import annotations

import ipaddress
import threading
import time

WINDOW_S = 15 * 60
SLOW_S = 2.0
LOOPBACK = ("127.0.0.1", "::1")

def address_of(http) -> str:
    peer = http.client_address[0]
    try:
        found = ipaddress.ip_address(http.headers.get("X-Real-IP", "").strip() if peer in LOOPBACK else peer)
    except ValueError:
        return peer
    if found.version == 6:
        return str(found.ipv4_mapped or ipaddress.ip_network((found, 64), strict=False))
    return str(found)

class Tries:
    def __init__(self, per_address: int, slow_after: int):
        self.per_address, self.slow_after = per_address, slow_after
        self._tries: list[tuple[float, str, str]] = []
        self._lock = threading.Lock()

    def begin(self, address: str, subject: str = "") -> int:
        now = time.monotonic()
        with self._lock:
            self._tries = [t for t in self._tries if now - t[0] < WINDOW_S]
            mine = [at for at, who, _what in self._tries if who == address]
            if len(mine) >= self.per_address:
                return int(WINDOW_S - (now - mine[-self.per_address])) + 1
            slow = sum(what == subject for _at, _who, what in self._tries) >= self.slow_after
            self._tries.append((now, address, subject))
        if slow:
            time.sleep(SLOW_S)
        return 0

    def forgive(self, address: str, subject: str = "") -> None:
        with self._lock:
            self._tries = [t for t in self._tries if t[1:] != (address, subject)]

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie

ENV = "OPENTOUR_PANEL_PASSWORD"
COOKIE = "opentour_panel"
MIN_LENGTH = 12
SESSION_S = 12 * 3600
IDLE_S = 2 * 3600
WINDOW_S = 15 * 60
PER_ADDRESS, OVERALL = 5, 40
MAX_SESSIONS = 32

def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).digest()

@dataclass
class PanelSession:
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    opened: float = field(default_factory=time.monotonic)
    used: float = field(default_factory=time.monotonic)

    def alive(self, now: float) -> bool:
        return now - self.opened < SESSION_S and now - self.used < IDLE_S

class Guard:
    def __init__(self, password: str | None = None):
        password = os.environ.get(ENV, "") if password is None else password
        self.too_short = 0 < len(password) < MIN_LENGTH
        self._expected = _digest(password) if len(password) >= MIN_LENGTH else None
        self._sessions: dict[bytes, PanelSession] = {}
        self._failures: list[tuple[float, str]] = []
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._expected is not None

    def _blocked(self, address: str, now: float) -> int:
        self._failures = [(at, who) for at, who in self._failures if now - at < WINDOW_S]
        mine = [at for at, who in self._failures if who == address]
        limits = [(mine, PER_ADDRESS), ([at for at, _who in self._failures], OVERALL)]
        return max((int(WINDOW_S - (now - found[-count])) + 1 for found, count in limits if len(found) >= count), default=0)

    def sign_in(self, password: str, address: str) -> tuple[str | None, int]:
        now = time.monotonic()
        with self._lock:
            wait = self._blocked(address, now)
            if wait:
                return None, wait
            if self._expected is None or not hmac.compare_digest(_digest(password), self._expected):
                self._failures.append((now, address))
                return None, 0
            self._failures = [(at, who) for at, who in self._failures if who != address]
            self._sessions = {k: s for k, s in self._sessions.items() if s.alive(now)}
            while len(self._sessions) >= MAX_SESSIONS:
                self._sessions.pop(min(self._sessions, key=lambda k: self._sessions[k].used))
            token = secrets.token_urlsafe(32)
            self._sessions[_digest(token)] = PanelSession()
            return token, 0

    def session(self, cookie_header: str) -> PanelSession | None:
        token = token_of(cookie_header)
        if not token:
            return None
        now = time.monotonic()
        with self._lock:
            found = self._sessions.get(_digest(token))
            if found is None or not found.alive(now):
                self._sessions.pop(_digest(token), None)
                return None
            found.used = now
            return found

    def sign_out(self, cookie_header: str) -> None:
        with self._lock:
            self._sessions.pop(_digest(token_of(cookie_header)), None)

def token_of(cookie_header: str) -> str:
    try:
        morsel = SimpleCookie(cookie_header or "").get(COOKIE)
    except CookieError:
        return ""
    return morsel.value if morsel else ""

def cookie(token: str, secure: bool) -> str:
    return (f"{COOKIE}={token}; Path=/panel; Max-Age={SESSION_S if token else 0}; HttpOnly; SameSite=Strict"
            + ("; Secure" if secure else ""))

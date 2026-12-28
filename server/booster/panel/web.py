from __future__ import annotations

import hmac
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from booster.core import hosts, settings
from booster.game import lotteries
from booster.panel import bulletin
from booster.panel.errors import Refused
from booster.panel.guard import COOKIE, ENV, MIN_LENGTH, Guard, cookie
from booster.panel.jobs import ITEMS, Jobs
from booster.panel.players import Players

STATIC = Path(__file__).resolve().parent / "static"
FILES = {"": ("index.html", "text/html; charset=utf-8"), "panel.css": ("panel.css", "text/css; charset=utf-8"),
         **{name: (name, "text/javascript; charset=utf-8") for name in ("panel.js", "ui.js", "pages.js")},
         "icon.svg": ("icon.svg", "image/svg+xml"),
         **{f"fonts/{name}.woff2": (f"fonts/{name}.woff2", "font/woff2")
            for name in ("hanken-500", "hanken-600", "hanken-700", "unbounded-700")}}
MAX_BODY = 128 * 1024
SECURITY = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
            "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
            "X-Robots-Tag": "noindex, nofollow",
            "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                                       "img-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'; "
                                       "frame-ancestors 'none'"}
LOOPBACK = ("127.0.0.1", "::1")
_ADDRESS = re.compile(r"^[0-9A-Fa-f:.]{2,45}$")
_PLAYER = re.compile(r"^players/(?P<id>[0-9a-f]{16})(?:/(?P<action>[a-z_]{1,16}))?$")
PLAYER_ACTIONS = {"rename": "rename", "username": "username", "ban": "ban", "unban": "unban", "gift": "gift",
                  "sign_out": "sign_out", "rubies": "rubies", "reset": "reset", "delete": "delete"}

class Panel:
    def __init__(self, routes, auth, na, guard: Guard | None = None):
        self.routes = routes
        self.guard = guard or Guard()
        self.jobs = Jobs()
        self.players = Players(routes, auth, na, self.jobs.names)
        self.started = int(time.time())

    def start_worker(self) -> None:
        if self.guard.enabled:
            print("[*] panneau   : /panel/")
        elif self.guard.too_short:
            print(f"[*] panneau   : désactivé, {ENV} doit faire {MIN_LENGTH} caractères ou plus")
        self.jobs.start_worker()

    @staticmethod
    def owns(target: str) -> bool:
        path = target.split("?", 1)[0]
        return path == "/panel" or path.startswith("/panel/")

    def handle(self, http) -> None:
        secure = http.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https"
        try:
            status, headers, body = self._route(http, secure)
        except Refused as refused:
            http.close_connection = True
            status, headers = refused.status, dict(refused.headers)
            body = {"error": refused.message, **({"field": refused.field} if refused.field else {})}
        except settings.SettingError as exc:
            status, headers, body = 400, {}, {"error": exc.message, "field": exc.key}
        except Exception as exc:
            print(f"[panel] {type(exc).__name__}: {exc}")
            http.close_connection = True
            status, headers, body = 500, {}, {"error": "Something went wrong"}
        if http.close_connection:
            headers["Connection"] = "close"
        http._reply(status, {**SECURITY, "Cache-Control": "no-store", **headers}, body)

    def _route(self, http, secure: bool) -> tuple[int, dict, object]:
        url = urlsplit(http.path)
        path = url.path.removeprefix("/panel")
        if not self.guard.enabled:
            return 404, {"Content-Type": "text/plain"}, b"Not found"
        if not path:
            return 302, {"Location": "/panel/"}, b""
        path = path[1:]
        if not path.startswith("api/"):
            return self._static(http.command, path)
        return self._api(http, path[4:], dict(parse_qsl(url.query)), secure)

    @staticmethod
    def _static(method: str, name: str) -> tuple[int, dict, object]:
        found = FILES.get(name)
        if found is None or method != "GET":
            return 404, {"Content-Type": "text/plain"}, b"Not found"
        cache = {"Cache-Control": "public, max-age=604800"} if name.startswith("fonts/") else {"Cache-Control": "no-cache"}
        return 200, {"Content-Type": found[1], **cache}, (STATIC / found[0]).read_bytes()

    @staticmethod
    def _address(http) -> str:
        peer = http.client_address[0]
        told = http.headers.get("X-Real-IP", "").strip()
        return told if peer in LOOPBACK and _ADDRESS.match(told) else peer

    @staticmethod
    def _body(http) -> dict:
        if http.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            raise Refused(415, "JSON expected")
        try:
            length = int(http.headers.get("Content-Length") or 0)
        except ValueError:
            raise Refused(400, "Bad request") from None
        if not 0 <= length <= MAX_BODY:
            raise Refused(413, "Too large")
        try:
            body = json.loads(http.rfile.read(length) or b"{}")
        except (ValueError, RecursionError):
            raise Refused(400, "Bad request") from None
        if not isinstance(body, dict):
            raise Refused(400, "Bad request")
        return body

    @staticmethod
    def _same_site(http) -> None:
        origin, site = http.headers.get("Origin"), http.headers.get("Sec-Fetch-Site")
        try:
            ours = urlsplit(f"//{http.headers.get('Host', '')}").hostname
            theirs = ours if origin is None else urlsplit(origin).hostname
        except ValueError:
            raise Refused(403, "Refused") from None
        if theirs != ours or site not in (None, "same-origin"):
            raise Refused(403, "Refused")

    def _api(self, http, name: str, query: dict, secure: bool) -> tuple[int, dict, object]:
        cookies = http.headers.get("Cookie", "")
        session = self.guard.session(cookies)
        write = http.command == "POST"
        if write:
            self._same_site(http)
        if name == "session":
            if not write:
                return 200, {}, {"signed_in": session is not None, "csrf": session.csrf if session else None}
            return self._sign_in(http, secure)
        if session is None:
            raise Refused(401, "Sign in")
        if not write:
            return 200, {}, self._read(name, query)
        if not self.guard_token(http.headers.get("X-CSRF-Token", ""), session.csrf):
            raise Refused(403, "Refused")
        body = self._body(http)
        if name == "sign_out":
            self.guard.sign_out(cookies)
            return 200, {"Set-Cookie": cookie("", secure)}, {"signed_in": False}
        return 200, {}, self._write(name, body)

    @staticmethod
    def guard_token(given: str, expected: str) -> bool:
        return hmac.compare_digest(given.encode("utf-8", "replace"), expected.encode())

    def _sign_in(self, http, secure: bool) -> tuple[int, dict, object]:
        password = self._body(http).get("password")
        token, wait = self.guard.sign_in(password if isinstance(password, str) else "", self._address(http))
        if token is None:
            if wait:
                raise Refused(429, f"Too many attempts, {-(-wait // 60)} min", "password", {"Retry-After": str(wait)})
            raise Refused(401, "Wrong password", "password")
        session = self.guard.session(f"{COOKIE}={token}")
        return 200, {"Set-Cookie": cookie(token, secure)}, {"signed_in": True, "csrf": session.csrf}

    def _read(self, name: str, query: dict) -> object:
        if name == "state":
            return self.state()
        if name == "names":
            return self.names()
        if name == "job":
            return {**self.jobs.state(), "waiting": self.jobs.waiting()}
        if name == "players":
            page = query.get("page", "1")
            return self.players.search(query.get("q", ""), int(page) if page.isdigit() and len(page) < 7 else 1,
                                       query.get("banned") == "1")
        if (m := _PLAYER.match(name)) and m.group("action") is None:
            return self.players.detail(m.group("id"))
        if name == "news":
            return bulletin.listing()
        if name == "feedback":
            return bulletin.feedback(self.routes.state.players)
        raise Refused(404, "Not found")

    def _write(self, name: str, body: dict) -> object:
        if name == "settings":
            changes = body.get("changes")
            if not isinstance(changes, dict) or not changes:
                raise Refused(400, "Nothing to save")
            settings.STORE.update(changes, self._verify)
            print(f"[panel] settings saved: {', '.join(sorted(changes))}")
            return self.state()
        if name in ("publish", "names", "items"):
            if not self.jobs.start(name):
                raise Refused(409, "Already running")
            return self.jobs.state()
        if name == "gift_all":
            return self.players.gift_all(body)
        if (m := _PLAYER.match(name)) and m.group("action") in PLAYER_ACTIONS:
            print(f"[panel] {m.group('action')} {m.group('id')}")
            return getattr(self.players, PLAYER_ACTIONS[m.group("action")])(m.group("id"), body)
        if name == "news":
            return bulletin.save(body)
        if name == "news/delete":
            return bulletin.delete(str(body.get("key", "")))
        if name == "feedback/clear":
            return bulletin.clear_feedback(body)
        raise Refused(404, "Not found")

    def _verify(self, values: dict, changed: set[str]) -> None:
        for key, counts in values["economy.pipes"].items() if "economy.pipes" in changed else ():
            found = lotteries.problem(key, counts)
            if found:
                raise settings.SettingError("economy.pipes", found)
        names = self.jobs.names()
        if names is None:
            return
        challenges = {c[0] for c in names["challenges"]}
        cups = {c["id"] for c in names["cups"]}
        known = {"challenges.fixed": (values["challenges.fixed"].values(), challenges),
                 "rally.matchups": (values["rally.matchups"], {r[0] for r in names["rallies"]}),
                 "ranked.cup": ([] if values["ranked.cup"] is None else [values["ranked.cup"]],
                                {c["id"] for c in names["cups"] if c["ranked"]})}
        for key, (chosen, allowed) in known.items():
            if key in changed and not set(chosen) <= allowed:
                raise settings.SettingError(key, "Unknown choice")
        if "challenges.fixed" in changed and not {int(c) for c in values["challenges.fixed"]} <= cups:
            raise settings.SettingError("challenges.fixed", "Unknown cup")
        if values["rally.period_days"] < names["rally_min_days"]:
            raise settings.SettingError("rally.period_days", f"{names['rally_min_days']} days or more")

    def state(self) -> dict:
        published = self.jobs.published()
        return {"settings": settings.STORE.all(),
                "defaults": {key: f.default for key, f in settings.FIELDS.items()},
                "publish": [key for key, f in settings.FIELDS.items() if f.scope == settings.PUBLISH],
                "limits": {key: {"low": f.low, "high": f.high, "step": f.step, "options": f.options}
                           for key, f in settings.FIELDS.items()},
                "waiting": self.jobs.waiting(), "job": self.jobs.state(),
                "published": [{k: e.get(k) for k in ("date", "revision", "at", "today")} for e in published[-10:]][::-1],
                "server": {**self.players.counts(), "address": hosts.API_HOST, "started": self.started,
                           "now": int(time.time()), "items": ITEMS.is_file(), "names": self.jobs.names() is not None,
                           "ghosts": len(self.routes.ghosts.index),
                           "pool": sum(map(len, self.routes.ghosts.pool.get("courses", {}).values()))}}

    def names(self) -> dict:
        names = self.jobs.names() or {"items": [], "cups": [], "challenges": [], "pipes": {}, "rallies": []}
        pipes = []
        for path in sorted(lotteries.LOTTERIES_DIR.glob("boxreward_*.bin"), key=lambda p: int(p.stem.split("_")[1])):
            tiers = lotteries.shipped_tiers(path.stem)
            pipes.append({"key": path.stem, "name": names["pipes"].get(path.stem) or f"Pipe {path.stem.split('_')[1]}",
                          "tiers": [[name, count] for name, count, _lots in tiers] if len(tiers) > 1 else []})
        return {**{k: names[k] for k in ("items", "cups", "challenges", "rallies")}, "pipes": pipes}

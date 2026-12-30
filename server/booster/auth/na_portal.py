from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from booster.auth import mii_qr, mii_ver4
from booster.core import hosts, settings
from booster.core.files import write_private
from booster.core.tries import Tries

NA_CLIENT_ID = "5dbf84c0c704b31b"
CODE_TTL = 300
SESSION_TOKEN_TTL = 2 * 365 * 86400
ID_TOKEN_TTL = 900
ADULT_BIRTHDAY = "1990-01-01"
AUTHORIZE_PATH = "/connect/1.0.0/authorize"
MII_RENDERER = "https://mii-unsecure.ariankordi.net"

Response = tuple[int, dict[str, str], Any]

NICK_MAX = 10
PASSWORD_MIN, PASSWORD_MAX = 8, 128
SCRYPT = {"n": 1 << 14, "r": 8, "p": 1, "dklen": 32}
PER_ADDRESS, SLOW_AFTER = 10, 20

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{name}</title></head>
<body>
<form method="post" action="{action}">
<h1>{name}</h1>
{hidden}
{message}<p>Username</p>
<input name="local_nickname" maxlength="{nick_max}" value="{value}" autocomplete="username" required autofocus>
<p>Password</p>
<input name="local_password" type="password" minlength="{low}" maxlength="{high}" autocomplete="current-password" required>
<p>A new username keeps the password you type here.</p>
{code}<button type="submit">OK</button>
</form>
</body></html>
"""

CODE_FIELD = """<p>Code for a new username</p>
<input name="local_code" maxlength="32" autocomplete="off">
"""

JSQR = "https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js"
JSQR_INTEGRITY = "sha384-b5Ya4Bq3qCyz39m2ISh+4DxjAIljdeFwK/BsXLuj9gugaNwAcj/ia15fxNZL9Nlx"

MII_SCRIPT = """
document.forms[0].onsubmit = function (e) {
  e.preventDefault();
  var form = this, img = new Image();
  img.onload = function () {
    var c = document.createElement("canvas");
    c.width = img.naturalWidth;
    c.height = img.naturalHeight;
    var g = c.getContext("2d");
    g.drawImage(img, 0, 0);
    var code = jsQR(g.getImageData(0, 0, c.width, c.height).data, c.width, c.height);
    if (!code) return alert("No QR code found");
    form.qr.value = btoa(String.fromCharCode.apply(null, code.binaryData));
    form.submit();
  };
  img.src = URL.createObjectURL(form.querySelector("input[type=file]").files[0]);
};
"""

PAGE_POLICY = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
MII_POLICY = (f"{PAGE_POLICY}; img-src blob:; script-src {JSQR} "
              f"'sha256-{base64.b64encode(hashlib.sha256(MII_SCRIPT.encode()).digest()).decode()}'")

MII_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mii</title>
<script src="{library}" integrity="{integrity}" crossorigin="anonymous"></script></head>
<body>
<form method="post" action="{action}">
{hidden}
{message}
{username}
<p>Mii QR code</p>
<input type="file" accept="image/*" required>
<input type="hidden" name="qr">
<button type="submit">OK</button>
</form>
<script>{script}</script>
</body></html>
"""

MII_USERNAME = """<p>Enter username</p>
<input name="username" maxlength="{nick_max}" value="{value}" autocomplete="username" required autofocus>
<p>Password</p>
<input name="password" type="password" maxlength="{high}" autocomplete="current-password" required>"""

MII_SAVED = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mii</title></head>
<body>
<p>Mii saved: {name}</p>
</body></html>
"""

class SignInRefused(Exception):
    pass

_HASHING = threading.BoundedSemaphore(4)

def _scrypt(password: str, salt: bytes) -> bytes:
    with _HASHING:
        return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, **SCRYPT)

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"

def password_matches(password: str, stored: str) -> bool:
    salt, _, digest = stored.partition(":")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(digest))

class LocalAccounts:
    def __init__(self, directory: Path):
        self.path = directory / ".local_accounts.json"
        self._lock = threading.Lock()
        self._tries = Tries(PER_ADDRESS, SLOW_AFTER)
        self.accounts: dict[str, dict[str, str]] = {}
        if self.path.is_file():
            self.accounts = json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self) -> None:
        write_private(self.path, json.dumps(self.accounts, indent=1, ensure_ascii=False))

    @staticmethod
    def _may_register(count: int, code: str) -> None:
        mode, limit = settings.get("accounts.registration"), settings.get("accounts.limit")
        if mode == "closed":
            raise SignInRefused("New usernames are closed")
        if limit and count >= limit:
            raise SignInRefused("This server is full")
        if mode == "code" and not hmac.compare_digest(code.strip().encode(), settings.get("accounts.code").encode()):
            raise SignInRefused("Wrong code" if code.strip() else "A new username needs the code of this server")

    def rename(self, account_id: str, username: str) -> bool:
        username = " ".join(username.split())[:NICK_MAX]
        with self._lock:
            if account_id not in self.accounts or not username or any(
                    a != account_id and acc.get("username", "").casefold() == username.casefold()
                    for a, acc in self.accounts.items()):
                return False
            self.accounts[account_id]["username"] = username
            self._save()
        return True

    def remove(self, account_id: str) -> bool:
        with self._lock:
            if self.accounts.pop(account_id, None) is None:
                return False
            self._save()
        return True

    def has_password(self, account_id: str | None) -> bool:
        return bool((self.accounts.get(account_id) or {}).get("password"))

    def set_password(self, account_id: str, password: str) -> bool:
        hashed = hash_password(password)
        with self._lock:
            if account_id not in self.accounts:
                return False
            self.accounts[account_id]["password"] = hashed
            self._save()
        return True

    def sign_in(self, nickname: str, password: str, address: str, code: str = "", create: bool = True) -> str:
        nickname = " ".join(nickname.split())[:NICK_MAX]
        if not nickname or not password:
            raise SignInRefused("Enter a username and a password")
        key = nickname.casefold()
        wait = self._tries.begin(address, key)
        if wait:
            raise SignInRefused(f"Too many attempts, try again in {-(-wait // 60)} min")
        account_id = self._check(nickname, password[:PASSWORD_MAX], code, create)
        self._tries.forgive(address, key)
        return account_id

    def _check(self, nickname: str, password: str, code: str, create: bool) -> str:
        account_id = self._find(nickname)
        if account_id is not None:
            stored = self.accounts[account_id].get("password")
            if not stored:
                raise SignInRefused("This username has no password yet, ask the owner of this server to set one")
            if not password_matches(password, stored):
                raise SignInRefused("Wrong password")
            return account_id
        if not create:
            raise SignInRefused("Unknown username")
        self._may_register(len(self.accounts), code)
        if not settings.allowed_name(nickname):
            raise SignInRefused("This username is not allowed")
        if len(password) < PASSWORD_MIN:
            raise SignInRefused(f"The password needs {PASSWORD_MIN} characters or more")
        hashed, account_id = hash_password(password), secrets.token_hex(8)
        with self._lock:
            if self._find(nickname) is not None:
                raise SignInRefused("Username already taken")
            self._may_register(len(self.accounts), code)
            self.accounts[account_id] = {"username": nickname, "password": hashed}
            self._save()
        return account_id

    def _find(self, nickname: str) -> str | None:
        key = nickname.casefold()
        return next((a for a, acc in list(self.accounts.items()) if acc.get("username", "").casefold() == key), None)

    def set_mii(self, account_id: str, store: bytes, studio: bytes, name: str) -> None:
        with self._lock:
            self.accounts[account_id].update({"mii_data": base64.b64encode(store).decode("ascii"),
                                              "mii_studio_data": studio.hex(), "mii_name": name})
            self._save()

    def page(self, action: str, query: dict[str, str], message: str = "") -> bytes:
        hidden = "\n".join(f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">'
                           for k, v in query.items() if not k.startswith("local_"))
        return PAGE.format(action=html.escape(action), hidden=hidden, nick_max=NICK_MAX,
                           name=html.escape(settings.get("server.name")),
                           value=html.escape(query.get("local_nickname", "")[:NICK_MAX]),
                           low=PASSWORD_MIN, high=PASSWORD_MAX,
                           message=f"<p>{html.escape(message)}</p>\n" if message else "",
                           code=CODE_FIELD if settings.get("accounts.registration") == "code" else "").encode("utf-8")

def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

def core_data(payload: dict) -> str:
    studio = payload.get("mii_studio_data")
    if not studio:
        return ""
    try:
        raw = mii_ver4.from_studio(bytes.fromhex(studio), payload.get("mii_name") or "")
    except (ValueError, mii_ver4.MiiFormatError):
        return ""
    return base64.b64encode(raw).decode() if len(raw) == mii_ver4.CORE_DATA_SIZE else ""

def mii_etag(mii_data: str, studio: str | None = None) -> str:
    return hashlib.sha256((mii_data + (studio or "")).encode()).hexdigest()[:16]

def _html(status: int, body: bytes, policy: str = PAGE_POLICY) -> Response:
    return status, {"Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": policy,
                    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}, body

def mii_page(action: str, hidden: dict[str, str], message: str = "", username: str | None = None) -> bytes:
    fields = "\n".join(f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">'
                       for k, v in hidden.items())
    ask = "" if username is None else MII_USERNAME.format(nick_max=NICK_MAX, high=PASSWORD_MAX, value=html.escape(username))
    return MII_PAGE.format(action=html.escape(action), hidden=fields, username=ask,
                           library=JSQR, integrity=JSQR_INTEGRITY, script=MII_SCRIPT,
                           message=f"<p>{html.escape(message)}</p>" if message else "").encode("utf-8")

class NaPortal:
    def __init__(self, auth):
        self.auth = auth
        self._codes: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._renders: dict[tuple, bytes] = {}
        self.local = LocalAccounts(auth.links.path.parent)

    def authorize(self, method: str, query: dict[str, str], address: str) -> Response:
        client_id = query.get("client_id", "")
        redirect_uri = query.get("redirect_uri", "")
        challenge = query.get("session_token_code_challenge", "")
        if (client_id != NA_CLIENT_ID or not challenge or redirect_uri != f"npf{client_id}://auth"
                or query.get("response_type") != "session_token_code"
                or query.get("session_token_code_challenge_method") != "S256"):
            return 400, {}, {"error": "invalid_request"}

        if method != "POST":
            return _html(200, self.local.page("authorize", query))
        try:
            account_id = self.local.sign_in(query.get("local_nickname", ""), query.get("local_password", ""), address,
                                            query.get("local_code", ""))
        except SignInRefused as refused:
            return _html(200, self.local.page("authorize", query, str(refused)))

        account = self.local.accounts.get(account_id) or {}
        code = secrets.token_urlsafe(32)
        grant = {"account_id": account_id, "nickname": account.get("username") or "",
                 "email": account.get("email") or "", "challenge": challenge}
        with self._lock:
            now = time.monotonic()
            self._codes = {c: v for c, v in self._codes.items() if v["expires"] > now}
            self._codes[code] = {**grant, "expires": now + CODE_TTL}
        fragment = urllib.parse.urlencode({"state": query.get("state", ""),
                                           "session_token_code": code})
        return 302, {"Location": f"{redirect_uri}#{fragment}"}, b""

    def session_token(self, form: dict[str, str]) -> Response:
        with self._lock:
            pending = self._codes.pop(form.get("session_token_code", ""), None)
        if pending is None or pending["expires"] < time.monotonic():
            return 400, {}, {"error": "invalid_grant"}
        verifier = form.get("session_token_code_verifier", "")
        if not secrets.compare_digest(_b64url(hashlib.sha256(verifier.encode()).digest()),
                                      pending["challenge"]):
            return 400, {}, {"error": "invalid_grant"}

        now = int(time.time())
        claims = {"sub": pending["account_id"], "nickname": pending["nickname"],
                  "email": pending.get("email", ""),
                  "aud": form.get("client_id", ""), "iat": now}
        token = self.auth.sign_na({**claims, "typ": "session_token", "exp": now + SESSION_TOKEN_TTL})
        code = self.auth.sign_na({**claims, "typ": "code", "exp": now + CODE_TTL})
        return 200, {}, {"session_token": token, "code": code}

    def gateway_token(self, body: dict[str, Any]) -> Response:
        claims = self.auth.verify_na(body.get("session_token", ""), typ="session_token")
        if not claims:
            return 401, {}, {"error": "invalid_token"}
        account_id = claims["sub"]
        now = int(time.time())
        country, language = settings.get("server.country"), settings.get("server.language")
        id_token = self.auth.sign_na({"sub": account_id, "aud": body.get("client_id", ""),
                                      "typ": "id_token", "country": country, "iat": now,
                                      "exp": now + ID_TOKEN_TTL})
        user: dict[str, Any] = {"id": account_id, "nickname": claims.get("nickname") or "Player",
                                "isChild": False, "birthday": ADULT_BIRTHDAY,
                                "gender": "unknown", "country": country, "language": language}
        if claims.get("email"):
            user["email"] = claims["email"]
        mii = self.mii_object(account_id)
        if mii:
            user["mii"] = mii
        return 200, {}, {"accessToken": self.auth.sign_na({"sub": account_id, "typ": "token",
                                                            "iat": now, "exp": now + ID_TOKEN_TTL}),
                         "idToken": id_token, "expiresIn": ID_TOKEN_TTL, "user": user}

    def import_qr(self, account_id: str, encoded: str) -> str:
        try:
            store, studio, name = mii_qr.read_qr(base64.b64decode(encoded, validate=True))
        except ValueError as exc:
            return str(exc) if isinstance(exc, mii_ver4.MiiFormatError) else "This QR code could not be read."
        self.local.set_mii(account_id, store, studio, name)
        return ""

    def mii(self, method: str, form: dict[str, str], address: str) -> Response:
        if method != "POST":
            return _html(200, mii_page("mii", {}, username=""), MII_POLICY)
        username = form.get("username", "")
        try:
            account_id = self.local.sign_in(username, form.get("password", ""), address, create=False)
            error = self.import_qr(account_id, form.get("qr", ""))
        except SignInRefused as refused:
            error = str(refused)
        if error:
            return _html(400, mii_page("mii", {}, error, username), MII_POLICY)
        name = self.local.accounts[account_id]["mii_name"]
        return _html(200, MII_SAVED.format(name=html.escape(name)).encode("utf-8"))

    def mii_studio(self, method: str, query: dict[str, str]) -> Response:
        client_id = query.get("client_id", "")
        redirect_uri = query.get("redirect_uri", "")
        if client_id != NA_CLIENT_ID or redirect_uri != f"npf{client_id}://mii_studio":
            return 400, {}, {"error": "invalid_request"}
        claims = self.auth.verify_na(query.get("id_token_hint", ""), typ="id_token", allow_expired=True)
        if not claims or claims["sub"] not in self.local.accounts:
            return 403, {}, {"error": "access_denied"}
        hidden = {k: query[k] for k in ("client_id", "redirect_uri", "id_token_hint")}
        if method != "POST":
            return _html(200, mii_page("mii_studio", hidden), MII_POLICY)
        error = self.import_qr(claims["sub"], query.get("qr", ""))
        if error:
            return _html(400, mii_page("mii_studio", hidden, error), MII_POLICY)
        return 302, {"Location": redirect_uri}, b""

    def mii_object(self, account_id: str) -> dict[str, Any] | None:
        payload = self.local.accounts.get(account_id) or {}
        data = payload.get("mii_data")
        if not data:
            return None
        return {"imageUriTemplate": f"https://{hosts.API_HOST}/baas/mii/{{id}}/{{etag}}.{{format}}?x",
                "id": account_id, "imageOrigin": hosts.API_HOST,
                "etag": mii_etag(data, payload.get("mii_studio_data")),
                "storeData": {"3": data}, "coreData": {"4": core_data(payload)}}

    def mii_image(self, account_id: str, fmt: str, query: str) -> Response:
        payload = self.local.accounts.get(account_id) or {}
        data = payload.get("mii_data")
        if fmt not in ("png", "tga") or not data:
            return 404, {}, b""
        studio = payload.get("mii_studio_data")
        key = (account_id, mii_etag(data, studio), fmt, query)
        body = self._renders.get(key)
        if body is None:
            for source in [s for s in (studio, data) if s]:
                url = f"{MII_RENDERER}/miis/image.{fmt}?data={urllib.parse.quote(source, safe='')}"
                if query:
                    url += "&" + query
                try:
                    with urllib.request.urlopen(url, timeout=8) as resp:
                        body = resp.read()
                    break
                except (urllib.error.URLError, TimeoutError, OSError):
                    continue
            if body is None:
                return 404, {}, b""
            if len(self._renders) > 256:
                self._renders.clear()
            self._renders[key] = body
        return 200, {"Content-Type": "image/png" if fmt == "png" else "image/tga"}, body

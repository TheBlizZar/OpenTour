from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

PATH = Path(os.environ.get("OPENTOUR_SETTINGS") or Path(__file__).resolve().parents[2] / "data" / "settings.json")
LIVE, PUBLISH = "live", "publish"
UTC = dt.timezone.utc
FLIP_HOUR = 6
MIN_SEASON_DAYS = 2
LAST_DAY = dt.date(2088, 12, 31)

COUNTRIES = ("AR", "AT", "AU", "BE", "BR", "CA", "CH", "CL", "CO", "CZ", "DE", "DK", "ES", "FI", "FR", "GB", "GR", "HK",
             "HU", "IE", "IT", "JP", "KR", "MX", "NL", "NO", "NZ", "PE", "PL", "PT", "RU", "SE", "SG", "TW", "US", "ZA")
LANGUAGES = ("de-DE", "en-GB", "en-US", "es-ES", "es-MX", "fr-CA", "fr-FR", "it-IT", "ja-JP", "ko-KR", "nl-NL", "pt-BR",
             "pt-PT", "ru-RU", "zh-CN", "zh-TW")
ENGINES = ("50", "100", "150", "200")
DECORATIONS = ("calendar", "none", "NewYear", "Easter", "Halloween", "Holiday")
LAKITU = ("calendar", "none", "Spring", "Summer", "Halloween", "Holiday")
COINS = 90001
REWARD_ITEMS = (COINS, 90005, 90500, 90307, 90311, 90315, 90404, 90408, 90412, 90607, 90611, 90615)
LOGIN_REWARDS = ((90001, 500), (90404, 3), (90408, 3), (90412, 3), (90001, 1000), (90500, 1), (90307, 1))
MAX_COINS, MAX_TICKETS = 999_999, 999
_PIPE = re.compile(r"^boxreward_\d{1,4}$")
_TIER = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_KEY_DIGITS = re.compile(r"^\d{1,9}$")

class SettingError(ValueError):
    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key, self.message = key, message

@dataclass(frozen=True)
class Field:
    kind: str
    default: object
    scope: str = LIVE
    options: tuple = ()
    low: int = 0
    high: int = 0
    step: int = 1
    limits: dict = field(default_factory=dict)

def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default

FIELDS: dict[str, Field] = {
    "server.name": Field("text", "OpenTour", low=1, high=30),
    "server.contact": Field("text", "", high=300),
    "server.country": Field("choice", os.environ.get("BOOSTER_NA_COUNTRY") or "US", options=COUNTRIES),
    "server.language": Field("choice", os.environ.get("BOOSTER_NA_LANGUAGE") or "en-US", options=LANGUAGES),
    "server.busy_seconds": Field("int", _env_int("OPENTOUR_ACCOUNT_BUSY_S", 60), high=3600),
    "server.maintenance": Field("bool", False),
    "server.maintenance_end": Field("instant", None),
    "accounts.registration": Field("choice", "open", options=("open", "code", "closed")),
    "accounts.code": Field("text", "", high=32),
    "accounts.limit": Field("int", 0, high=100_000),
    "accounts.blocked_words": Field("text", "", high=4000),
    "economy.unlimited_rubies": Field("bool", True),
    "economy.start_rubies": Field("int", 0, high=99_999),
    "economy.unlock_all": Field("bool", True),
    "economy.unlimited_tickets": Field("bool", True),
    "economy.tickets": Field("int", MAX_TICKETS, low=1, high=MAX_TICKETS),
    "economy.login_bonus": Field("bool", True),
    "economy.login_rewards": Field("rewards", [list(r) for r in LOGIN_REWARDS], options=REWARD_ITEMS),
    "economy.pipes": Field("pipes", {}),
    "ghosts.players": Field("bool", True),
    "ghosts.pool": Field("bool", True),
    "ranked.two_laps": Field("bool", True),
    "news.shop_banners": Field("bool", True),
    "publish.daily": Field("bool", False),
    "publish.keep": Field("int", 14, low=2, high=90),
    "season.name": Field("text", "OpenTour", PUBLISH, low=1, high=30),
    "season.last_day": Field("date", None, PUBLISH),
    "season.decoration": Field("choice", "calendar", PUBLISH, options=DECORATIONS),
    "season.lakitu": Field("choice", "calendar", PUBLISH, options=LAKITU),
    "gifts.enabled": Field("bool", False, PUBLISH),
    "gifts.max_points": Field("int", 3600, PUBLISH, low=340, high=9_000, step=20),
    "gifts.coins": Field("int", 1, PUBLISH, low=1, high=10),
    "shop.price": Field("int", 100, PUBLISH, low=1, high=500),
    "shop.limit": Field("int", 0, PUBLISH, high=99),
    "challenges.mode": Field("choice", "daily", PUBLISH, options=("daily", "official")),
    "challenges.every_days": Field("int", 1, PUBLISH, low=1, high=30),
    "challenges.fixed": Field("id_map", {}, PUBLISH, high=32),
    "matches.mode": Field("choice", "rotation", PUBLISH, options=("rotation", "official")),
    "matches.engines": Field("choices", ["100", "150"], PUBLISH, options=ENGINES),
    "rally.enabled": Field("bool", True, PUBLISH),
    "rally.first_day": Field("date", "2026-10-07", PUBLISH),
    "rally.period_days": Field("int", 28, PUBLISH, low=16, high=120),
    "rally.matchups": Field("ids", [], PUBLISH, high=40),
    "ranked.enabled": Field("bool", True, PUBLISH),
    "ranked.cup": Field("optional_id", None, PUBLISH),
}

def _text(key: str, f: Field, value) -> str:
    if not isinstance(value, str):
        raise SettingError(key, "Text expected")
    value = value.strip()
    if f.high > 100:
        value = "\n".join(line.strip() for line in value.replace("\r", "").split("\n"))
    if any(not c.isprintable() and c != "\n" for c in value) or (f.high <= 100 and "\n" in value):
        raise SettingError(key, "Unsupported character")
    if not f.low <= len(value) <= f.high:
        raise SettingError(key, f"{f.low} to {f.high} characters" if f.low else f"{f.high} characters at most")
    return value

def _int(key: str, value, low: int, high: int, step: int = 1) -> int:
    if type(value) is not int:
        raise SettingError(key, "Whole number expected")
    if not low <= value <= high:
        raise SettingError(key, f"From {low} to {high}")
    if (value - low) % step:
        raise SettingError(key, f"Steps of {step}")
    return value

def _date(key: str, value) -> str | None:
    if value is None:
        return None
    try:
        day = dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise SettingError(key, "Date expected") from None
    if not dt.date(2026, 1, 1) <= day <= LAST_DAY:
        raise SettingError(key, "Date out of range")
    return day.isoformat()

def _instant(key: str, value) -> str | None:
    if value is None:
        return None
    try:
        at = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        raise SettingError(key, "Date expected") from None
    at = (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(UTC)
    if not 2026 <= at.year <= LAST_DAY.year:
        raise SettingError(key, "Date out of range")
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")

def _ids(key: str, f: Field, value) -> list[int]:
    if not isinstance(value, list) or any(type(x) is not int or not 0 <= x < 1 << 31 for x in value):
        raise SettingError(key, "List expected")
    if len(value) > f.high:
        raise SettingError(key, f"{f.high} at most")
    if len(set(value)) != len(value):
        raise SettingError(key, "Listed twice")
    return list(value)

def _id_map(key: str, f: Field, value) -> dict[str, int]:
    if not isinstance(value, dict) or len(value) > f.high or any(
            not isinstance(k, str) or not _KEY_DIGITS.match(k) or type(v) is not int or not 0 <= v < 1 << 31
            for k, v in value.items()):
        raise SettingError(key, "List expected")
    return {k: value[k] for k in sorted(value, key=int)}

def _rewards(key: str, value) -> list[list[int]]:
    if not isinstance(value, list) or len(value) != len(LOGIN_REWARDS):
        raise SettingError(key, f"{len(LOGIN_REWARDS)} rewards expected")
    out = []
    for row in value:
        if not isinstance(row, list) or len(row) != 2 or type(row[0]) is not int or row[0] not in REWARD_ITEMS:
            raise SettingError(key, "Unknown reward")
        out.append([row[0], _int(key, row[1], 1, MAX_COINS if row[0] == COINS else MAX_TICKETS)])
    return out

def _pipes(key: str, value) -> dict[str, dict[str, int]]:
    if not isinstance(value, dict) or len(value) > 64:
        raise SettingError(key, "List expected")
    out = {}
    for pipe, tiers in value.items():
        if not isinstance(pipe, str) or not _PIPE.match(pipe) or not isinstance(tiers, dict) or len(tiers) > 32:
            raise SettingError(key, "Unknown pipe")
        for tier in tiers:
            if not isinstance(tier, str) or not _TIER.match(tier):
                raise SettingError(key, "Unknown pipe")
        out[pipe] = {tier: _int(key, count, 0, 100_000) for tier, count in sorted(tiers.items())}
    return dict(sorted(out.items()))

def check(key: str, value):
    f = FIELDS.get(key)
    if f is None:
        raise SettingError(key, "Unknown setting")
    if f.kind == "text":
        return _text(key, f, value)
    if f.kind == "bool":
        if type(value) is not bool:
            raise SettingError(key, "Yes or no expected")
        return value
    if f.kind == "int":
        return _int(key, value, f.low, f.high, f.step)
    if f.kind == "choice":
        if not isinstance(value, str) or value not in f.options + (f.default,):
            raise SettingError(key, "Unknown choice")
        return value
    if f.kind == "choices":
        if not isinstance(value, list) or not value or any(not isinstance(x, str) or x not in f.options for x in value) \
                or len(set(value)) != len(value):
            raise SettingError(key, "Choose at least one")
        return [x for x in f.options if x in value]
    if f.kind == "date":
        return _date(key, value)
    if f.kind == "instant":
        return _instant(key, value)
    if f.kind == "ids":
        return _ids(key, f, value)
    if f.kind == "id_map":
        return _id_map(key, f, value)
    if f.kind == "optional_id":
        return None if value is None else _int(key, value, 0, 1 << 30)
    if f.kind == "rewards":
        return _rewards(key, value)
    if f.kind == "pipes":
        return _pipes(key, value)
    raise SettingError(key, "Unknown setting")

def season_end(last_day: str | None) -> int | None:
    if last_day is None:
        return None
    day = dt.date.fromisoformat(last_day) + dt.timedelta(days=1)
    return int(dt.datetime(day.year, day.month, day.day, FLIP_HOUR, tzinfo=UTC).timestamp()) - 1

def check_together(values: dict, changed: set[str], now: float | None = None) -> None:
    if values["accounts.registration"] == "code" and len(values["accounts.code"]) < 6:
        raise SettingError("accounts.code", "6 characters or more")
    if values["rally.first_day"] is None:
        raise SettingError("rally.first_day", "Date expected")
    if "season.last_day" in changed and values["season.last_day"] is not None:
        today = dt.datetime.fromtimestamp(now, UTC).date() if now is not None else dt.datetime.now(UTC).date()
        if dt.date.fromisoformat(values["season.last_day"]) < today + dt.timedelta(days=MIN_SEASON_DAYS):
            raise SettingError("season.last_day", f"At least {MIN_SEASON_DAYS} days from today")

class Settings:
    def __init__(self, path: Path = PATH):
        self.path = path
        self._lock = threading.RLock()
        self._signature: object = ()
        self._stored: dict = {}

    def _read(self) -> dict:
        try:
            stat = self.path.stat()
            signature: object = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            signature = None
        with self._lock:
            if signature == self._signature:
                return self._stored
            stored = {}
            if signature is not None:
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))["settings"]
                    items = list(raw.items())
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    print(f"[settings] {self.path.name} unreadable, previous settings kept: {type(exc).__name__}")
                    self._signature = signature
                    return self._stored
                for key, value in items:
                    try:
                        stored[key] = check(key, value)
                    except SettingError as exc:
                        print(f"[settings] {key} ignored: {exc}")
            self._stored, self._signature = stored, signature
            return stored

    def get(self, key: str):
        stored = self._read()
        return stored[key] if key in stored else FIELDS[key].default

    def all(self) -> dict:
        stored = self._read()
        return {key: stored.get(key, f.default) for key, f in FIELDS.items()}

    def changed(self, scope: str) -> dict:
        return {key: value for key, value in self.all().items()
                if FIELDS[key].scope == scope and value != FIELDS[key].default}

    def update(self, changes: dict, verify=None) -> dict:
        with self._lock:
            values = {**self.all(), **{key: check(key, value) for key, value in changes.items()}}
            check_together(values, set(changes))
            if verify is not None:
                verify(values, set(changes))
            kept = {key: value for key, value in values.items() if value != FIELDS[key].default}
            write(self.path, json.dumps({"version": 1, "settings": kept}, indent=1, ensure_ascii=False) + "\n")
            self._signature = ()
            return values

def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(path.name + ".new")
    staged.write_text(text, encoding="utf-8", newline="\n")
    os.replace(staged, path)

def allowed_name(name: str) -> bool:
    folded = "".join(name.casefold().split())
    words = ("".join(line.casefold().split()) for line in get("accounts.blocked_words").split("\n"))
    return not any(word and word in folded for word in words)

def digest(values: dict) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]

STORE = Settings()
get = STORE.get

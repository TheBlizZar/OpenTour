from __future__ import annotations

import html
import json
import re
import secrets
import threading
import time

from booster.core import settings
from booster.panel.errors import Refused
from booster.support import news, site

TITLES = {"emergency_opeinfo_title": "Message", "emergency_update_title": "Update",
          "emergency_maintenance_title": "Maintenance", "emergency_knownissue_title": "Known issue",
          "emergency_survey_title": "Survey"}
BANNERS = {"": "None", "common_banner_010": "Message, Mario", "common_banner_013": "Message, Peach",
           "common_banner_012": "Message, plain", "common_banner_011": "News", "common_banner_020": "Maintenance",
           "common_banner_030": "Update 1", "common_banner_031": "Update 2", "common_banner_040": "Known issue 1",
           "common_banner_041": "Known issue 2", "common_banner_070": "Survey", "common_banner_110": "Ranked Cup"}
CATEGORIES = ("Important", "Present", "Event", "Update", "NewComer", "Maintenance", "Campaign", "Others")
MAX_NEWS, MAX_TITLE, MAX_TEXT, MAX_FEEDBACK = 50, 80, 4000, 200
FORCE_PRIORITY = 100
_KEY = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_TAGS = re.compile(r"<[^>]+>")
_PICTURE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d{1,5})?/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*$")
_LOCK = threading.RLock()

def _raw() -> dict:
    path = news.OWN_FILE if news.OWN_FILE.is_file() else news.NEWS_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {"news": list(raw.get("news", []))}
    except (OSError, ValueError, AttributeError):
        raise Refused(500, "The news file cannot be read") from None

def _save(raw: dict) -> None:
    for entry in raw["news"]:
        news.News.from_json(entry)
    settings.write(news.OWN_FILE, json.dumps(raw, indent=1, ensure_ascii=False) + "\n")

def _plain(paragraphs: list[str]) -> str:
    out = []
    for paragraph in paragraphs:
        text = re.sub(r"<br\s*/?>", "\n", paragraph)
        text = re.sub(r'<span class="(?:em )?bold">(.*?)</span>', r"**\1**", text, flags=re.S)
        out.append(html.unescape(_TAGS.sub("", text)))
    return "\n\n".join(out)

def _paragraphs(text: str) -> list[str]:
    out = []
    for block in re.split(r"\n\s*\n", text):
        block = "<br>".join(html.escape(line.strip()) for line in block.strip().split("\n"))
        if block:
            out.append(_BOLD.sub(r'<span class="bold">\1</span>', block))
    return out

def listing() -> dict:
    with _LOCK:
        entries = _raw()["news"]
    now = int(time.time())
    out = []
    for entry in entries:
        n = news.News.from_json(entry)
        state = "ended" if n.closed_at is not None and now >= n.closed_at else "live" if n.visible(now) else "planned"
        out.append({"key": n.key, "state": state, "opened_at": entry["opened_at"], "closed_at": entry.get("closed_at"),
                    "category": n.category, "title_label": n.title_label, "banner": n.game_banner,
                    "at_launch": n.is_force_display and n.priority > 0, "picture": n.web_banner.get("en", ""),
                    "title": n.title.get("en") or n.text(n.title, "en") or "",
                    "title_fr": n.title.get("fr", ""),
                    "text": _plain(n.body.get("en") or n.text(n.body, "en") or []),
                    "text_fr": _plain(n.body.get("fr", []))})
    out.sort(key=lambda e: e["opened_at"], reverse=True)
    return {"news": out, "titles": TITLES, "banners": BANNERS, "categories": CATEGORIES}

def _string(body: dict, name: str, high: int, required: bool = False) -> str:
    value = body.get(name) or ""
    if not isinstance(value, str) or any(not c.isprintable() and c not in "\r\n" for c in value):
        raise Refused(400, "Unsupported character", name)
    value = value.replace("\r", "").strip()
    if len(value) > high:
        raise Refused(400, f"{high} characters at most", name)
    if required and not value:
        raise Refused(400, "Required", name)
    return value

def _moment(body: dict, name: str) -> str | None:
    try:
        return settings._instant(name, body.get(name) or None)
    except settings.SettingError as exc:
        raise Refused(400, exc.message, name) from None

def save(body: dict) -> dict:
    key = body.get("key") or ""
    if key and (not isinstance(key, str) or not _KEY.match(key)):
        raise Refused(400, "Unknown news")
    title, text = _string(body, "title", MAX_TITLE, True), _string(body, "text", MAX_TEXT, True)
    title_fr, text_fr = _string(body, "title_fr", MAX_TITLE), _string(body, "text_fr", MAX_TEXT)
    if "\n" in title + title_fr:
        raise Refused(400, "One line only", "title")
    if bool(title_fr) != bool(text_fr):
        raise Refused(400, "Fill both or none", "title_fr" if not title_fr else "text_fr")
    opened, closed = _moment(body, "opened_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), _moment(body, "closed_at")
    if closed is not None and closed <= opened:
        raise Refused(400, "Must be after the start", "closed_at")
    for name, known in (("title_label", TITLES), ("banner", BANNERS), ("category", CATEGORIES)):
        if body.get(name, "") not in known:
            raise Refused(400, "Unknown choice", name)
    picture = _string(body, "picture", 300)
    if picture and not _PICTURE.match(picture):
        raise Refused(400, "An https:// address", "picture")
    if type(body.get("at_launch", False)) is not bool:
        raise Refused(400, "Yes or no expected", "at_launch")
    entry = {"key": key or f"ANNOUNCEMENT_{secrets.token_hex(6)}", "opened_at": opened,
             "category": body["category"], "priority": FORCE_PRIORITY if body.get("at_launch") else 0,
             "is_force_display": True, "title_label": body["title_label"], "game_banner": body["banner"],
             "web_banner": {"en": picture} if picture else {},
             "title": {"en": title, **({"fr": title_fr} if title_fr else {})},
             "body": {"en": _paragraphs(text), **({"fr": _paragraphs(text_fr)} if text_fr else {})}}
    if closed is not None:
        entry["closed_at"] = closed
    with _LOCK:
        raw = _raw()
        index = next((i for i, e in enumerate(raw["news"]) if e.get("key") == key), None) if key else None
        if key and index is None:
            raise Refused(404, "Unknown news")
        if index is None:
            if len(raw["news"]) >= MAX_NEWS:
                raise Refused(400, f"{MAX_NEWS} news at most")
            raw["news"].append(entry)
        else:
            raw["news"][index] = entry
        _save(raw)
    return listing()

def delete(key: str) -> dict:
    with _LOCK:
        raw = _raw()
        kept = [e for e in raw["news"] if e.get("key") != key]
        if len(kept) == len(raw["news"]):
            raise Refused(404, "Unknown news")
        _save({"news": kept})
    return listing()

def feedback(players) -> dict:
    kinds = {value: label for value, label in site.texts.OPINION_TYPES["en"]}
    try:
        lines = site.OPINIONS.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    out = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
            out.append({"at": int(row["at"]), "kind": kinds.get(row.get("type"), "Other"),
                        "text": str(row["content"])[:1000], "player": row.get("player_id")})
        except (ValueError, KeyError, TypeError):
            continue
        if len(out) == MAX_FEEDBACK:
            break
    return {"feedback": out}

def clear_feedback(body: dict) -> dict:
    if body.get("confirm") is not True:
        raise Refused(400, "Confirmation missing")
    site.OPINIONS.unlink(missing_ok=True)
    return {"feedback": []}

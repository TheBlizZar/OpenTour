from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from booster.core import settings
from booster.core.files import signature
from booster.game.masters import GENERATED_DIR
from booster.panel.guard import ENV

REPO = Path(__file__).resolve().parents[3]
NAMES = REPO / "server" / "data" / "names.json"
ITEMS = REPO / "server" / "booster" / "game" / "all_items_ids.json"
JOURNAL = GENERATED_DIR / "rotations.json"
COMMANDS = {"publish": ("rotate.py",), "names": ("panel_names.py",), "items": ("prepare_data.py",)}
TIMEOUT_S = 900
RETRY_S = 3600
OUTPUT = 4000

class Jobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._state: dict = {"name": None, "running": False, "ok": None, "output": "", "started": 0, "ended": 0}
        self._names: tuple = ((), {})
        self._last_try = 0.0

    def state(self) -> dict:
        with self._lock:
            return dict(self._state)

    def start(self, name: str) -> bool:
        with self._lock:
            if self._state["running"]:
                return False
            self._state = {"name": name, "running": True, "ok": None, "output": "", "started": int(time.time()), "ended": 0}
        threading.Thread(target=self._run, args=(name,), name=f"panel-{name}", daemon=True).start()
        return True

    def _run(self, name: str) -> None:
        script, *rest = COMMANDS[name]
        env = {k: v for k, v in os.environ.items() if k != ENV}
        env["PYTHONIOENCODING"] = "utf-8"
        env["OPENTOUR_SETTINGS"] = str(settings.STORE.path)
        try:
            done = subprocess.run([sys.executable, str(REPO / "tools" / script), *rest], cwd=REPO, env=env,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=TIMEOUT_S)
            ok, output = done.returncode == 0, done.stdout.decode("utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired) as exc:
            ok, output = False, type(exc).__name__
        print(f"[panel] {name}: {'done' if ok else 'failed'}")
        with self._lock:
            self._state.update(running=False, ok=ok, output=output[-OUTPUT:].replace(str(REPO), "").strip(),
                               ended=int(time.time()))

    def names(self) -> dict | None:
        seen = signature(NAMES)
        if seen is None:
            return None
        if self._names[0] != seen:
            try:
                self._names = (seen, json.loads(NAMES.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return None
        return self._names[1]

    def published(self) -> list[dict]:
        try:
            return json.loads(JOURNAL.read_text(encoding="utf-8"))["published"]
        except (OSError, ValueError, KeyError):
            return []

    def waiting(self) -> list[str]:
        wanted = settings.STORE.changed(settings.PUBLISH)
        published = self.published()
        serving = published[-1].get("settings", {}) if published else {}
        return sorted(k for k in set(wanted) | set(serving) if wanted.get(k) != serving.get(k))

    def daily(self) -> None:
        if not settings.get("publish.daily") or self.state()["running"]:
            return
        today = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=settings.FLIP_HOUR, minutes=1)).date().isoformat()
        published = self.published()
        if published and published[-1]["date"] >= today:
            return
        if time.monotonic() - self._last_try < RETRY_S and self._last_try:
            return
        self._last_try = time.monotonic()
        self.start("publish")

    def start_worker(self) -> None:
        def loop():
            while True:
                time.sleep(20)
                try:
                    self.daily()
                except Exception as exc:
                    print(f"[panel] daily publication: {type(exc).__name__}: {exc}")
        threading.Thread(target=loop, name="panel-daily", daemon=True).start()

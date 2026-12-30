from __future__ import annotations

import json
import time

from booster.auth.na_portal import NICK_MAX, PASSWORD_MAX, PASSWORD_MIN
from booster.core import settings
from booster.core.state import friend_code
from booster.game import account_reset, economy
from booster.game.unlock_items import dump_save, parse_save, save_fields
from booster.panel.errors import Refused

PUBLIC_ACCOUNT, PUBLIC_NICKNAME = "PublicAccount", 42
PAGE = 50
MAX_BAN_DAYS = 3650
MAX_PARTS, MAX_RUBIES, MAX_PIPES = 50, 99_999, 100

class Players:
    def __init__(self, routes, auth, na, names):
        self.state, self.rankings, self.ghosts = routes.state, routes.rankings, routes.ghosts
        self.links, self.local, self.names = auth.links, na.local, names

    def _account(self, player_id: str) -> str | None:
        account = self.links.account_of(player_id)
        return account if account in self.local.accounts else None

    def _username(self, player_id: str) -> str:
        account = self._account(player_id)
        return self.local.accounts[account].get("username", "") if account else ""

    def _listed(self) -> list:
        gone = self.state.deactivated_ids()
        return [p for p in self.state.players.values() if p.player_id not in gone
                and self.links.canonical_player(p.player_id) == p.player_id
                and (not p.is_new or self._account(p.player_id))]

    def _find(self, player_id: str):
        player = self.state.players.get(player_id)
        if player is None or player not in self._listed():
            raise Refused(404, "Unknown player")
        return player

    def _row(self, player, sessions: dict[str, int]) -> dict:
        ban = self.state.ban_of(player.player_id)
        seen = max(sessions.get(player.player_id, 0), int(player.last_login_bonus or 0))
        return {"id": player.player_id, "nickname": account_reset.nickname(player),
                "username": self._username(player.player_id), "friend_code": friend_code(player.player_id),
                "created": player.created_at, "seen": seen or None, "banned": ban is not None}

    def _sessions(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for token, session in self.state.sessions.items():
            if session.alive:
                at = max(session.created_at, self.state.last_seen.get(token, 0))
                out[session.player_id] = max(out.get(session.player_id, 0), at)
        return out

    def counts(self) -> dict:
        with self.state.lock:
            recent = int(time.time()) - 300
            listed = {p.player_id for p in self._listed()}
            return {"players": len(listed),
                    "online": sum(at >= recent for pid, at in self._sessions().items() if pid in listed),
                    "banned": len([pid for pid in self.state.bans if self.state.ban_of(pid)])}

    def search(self, text: str, page: int, banned: bool) -> dict:
        needle = " ".join(text.split()).casefold()[:64]
        digits = "".join(c for c in needle if c.isdigit())
        with self.state.lock:
            sessions = self._sessions()
            rows = [self._row(p, sessions) for p in self._listed()]
        if banned:
            rows = [r for r in rows if r["banned"]]
        if needle:
            rows = [r for r in rows if needle in r["nickname"].casefold() or needle in r["username"].casefold()
                    or needle == r["id"] or (len(digits) >= 4 and digits in r["friend_code"])]
        rows.sort(key=lambda r: (-(r["seen"] or r["created"]), r["id"]))
        pages = max(1, -(-len(rows) // PAGE))
        page = min(max(page, 1), pages)
        return {"total": len(rows), "page": page, "pages": pages, "players": rows[(page - 1) * PAGE:page * PAGE]}

    def detail(self, player_id: str) -> dict:
        with self.state.lock:
            player = self._find(player_id)
            ban = self.state.ban_of(player_id)
            return {**self._row(player, self._sessions()), "friends": len(player.friends),
                    "gift_box": len(player.inventories), "miis": len(player.miis),
                    "ghosts": sum(e["player"] == player_id for e in self.ghosts.index.values()),
                    "rubies": None if economy.unlimited() else int(player.currencies.get(economy.VC_KEY, 0)),
                    "has_username": self._account(player_id) is not None,
                    "has_password": self.local.has_password(self._account(player_id)),
                    "ban": {"until": ban.get("until"), "reason": ban.get("reason", "")} if ban else None}

    @staticmethod
    def _name(value) -> str:
        name = " ".join(value.split()) if isinstance(value, str) else ""
        if not 1 <= len(name) <= NICK_MAX or not name.isprintable():
            raise Refused(400, f"1 to {NICK_MAX} characters")
        return name

    def rename(self, player_id: str, body: dict) -> dict:
        name = self._name(body.get("nickname"))
        with self.state.lock:
            player = self._find(player_id)
            if "__nickname" not in player.storages:
                raise Refused(409, "This player has no nickname yet")
            raw = player.storages.get(PUBLIC_ACCOUNT)
            if raw:
                try:
                    node, wrapped = parse_save(bytes.fromhex(raw))
                    field = save_fields(node).get(PUBLIC_NICKNAME)
                    if field is not None and isinstance(field.value, str):
                        field.set(name)
                        player.put_storage(PUBLIC_ACCOUNT, dump_save(node, wrapped))
                except ValueError:
                    raise Refused(409, "This save cannot be read") from None
            player.put_storage("__nickname", name.encode("utf-8"))
            self.state.retire_sessions(player_id)
            self.state.save()
        return self.detail(player_id)

    def username(self, player_id: str, body: dict) -> dict:
        name = self._name(body.get("username"))
        with self.state.lock:
            self._find(player_id)
            account = self._account(player_id)
            if account is None:
                raise Refused(409, "This player has no username")
            if not self.local.rename(account, name):
                raise Refused(409, "Username already taken")
        return self.detail(player_id)

    def password(self, player_id: str, body: dict) -> dict:
        password = body.get("password")
        if not isinstance(password, str) or not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
            raise Refused(400, f"{PASSWORD_MIN} to {PASSWORD_MAX} characters")
        with self.state.lock:
            self._find(player_id)
            account = self._account(player_id)
        if account is None or not self.local.set_password(account, password):
            raise Refused(409, "This player has no username")
        return self.detail(player_id)

    def ban(self, player_id: str, body: dict) -> dict:
        days, reason = body.get("days"), body.get("reason", "")
        if days is not None and (type(days) is not int or not 1 <= days <= MAX_BAN_DAYS):
            raise Refused(400, f"1 to {MAX_BAN_DAYS} days")
        if not isinstance(reason, str) or len(reason) > 200 or not reason.replace("\n", " ").isprintable():
            raise Refused(400, "200 characters at most")
        now = int(time.time())
        with self.state.lock:
            self._find(player_id)
            self.state.bans[player_id] = {"at": now, "until": None if days is None else now + days * 86_400,
                                          "reason": reason.strip()}
            self.state.retire_sessions(player_id)
            self.state.save()
        return self.detail(player_id)

    def unban(self, player_id: str, body: dict) -> dict:
        with self.state.lock:
            self._find(player_id)
            if self.state.bans.pop(player_id, None) is not None:
                self.state.save()
        return self.detail(player_id)

    def sign_out(self, player_id: str, body: dict) -> dict:
        with self.state.lock:
            self._find(player_id)
            self.state.retire_sessions(player_id)
            self.state.save()
        return self.detail(player_id)

    def rubies(self, player_id: str, body: dict) -> dict:
        amount = body.get("amount")
        if economy.unlimited():
            raise Refused(409, "Rubies are unlimited")
        if type(amount) is not int or not 0 <= amount <= MAX_RUBIES:
            raise Refused(400, f"0 to {MAX_RUBIES}")
        with self.state.lock:
            self._find(player_id).currencies[economy.VC_KEY] = amount
            self.state.save()
        return self.detail(player_id)

    def _reward(self, body: dict) -> dict:
        kind, amount = body.get("kind"), body.get("amount")
        names = self.names() or {}
        if type(amount) is not int or amount < 1:
            raise Refused(400, "Enter an amount")
        if kind == "rubies":
            if economy.unlimited():
                raise Refused(409, "Rubies are unlimited")
            if amount > MAX_RUBIES:
                raise Refused(400, f"{MAX_RUBIES} at most")
            return {1: 2, 3: economy.VC_KEY, 4: economy.zz(amount)}
        if kind == "pipe":
            if body.get("id") not in names.get("pipes", {}):
                raise Refused(400, "Choose a pipe")
            if amount > MAX_PIPES:
                raise Refused(400, f"{MAX_PIPES} at most")
            spec = {"booster_server_controlled_resource_type": "booster_rarity_box_lottery_ticket",
                    "rarity_box_lottery_key": body["id"], "amount": amount}
            return {1: 3, 2: json.dumps(spec, separators=(",", ":"))}
        if kind != "item" or type(body.get("id")) is not int:
            raise Refused(400, "Choose a gift")
        kinds = {row[0]: row[2] for row in names.get("items", [])}
        family = kinds.get(body["id"], "ticket" if body["id"] in settings.REWARD_ITEMS else None)
        if family is None:
            raise Refused(400, "Unknown item")
        limit = {"coins": settings.MAX_COINS, "ticket": settings.MAX_TICKETS}.get(family, MAX_PARTS)
        if amount > limit:
            raise Refused(400, f"{limit} at most")
        items = {"Items": [{"ItemId": body["id"], "Level": 1, "Num": amount}]}
        return {1: 1, 2: json.dumps(items, separators=(",", ":"))}

    def gift(self, player_id: str, body: dict) -> dict:
        reward = self._reward(body)
        with self.state.lock:
            economy.new_inventory(self._find(player_id), reward, economy.SOURCE_ACHIEVEMENT)
            self.state.save()
        return self.detail(player_id)

    def gift_all(self, body: dict) -> dict:
        reward = self._reward(body)
        with self.state.lock:
            listed = self._listed()
            for player in listed:
                economy.new_inventory(player, reward, economy.SOURCE_ACHIEVEMENT)
            self.state.save()
        return {"sent": len(listed)}

    @staticmethod
    def _confirmed(player_id: str, body: dict) -> None:
        if body.get("confirm") != player_id:
            raise Refused(400, "Confirmation missing")

    def reset(self, player_id: str, body: dict) -> dict:
        self._confirmed(player_id, body)
        with self.state.lock:
            self._find(player_id)
            account_reset.deactivate(self.state, self.links, player_id, actor="panel")
            self.state.save()
        return {"done": True}

    def delete(self, player_id: str, body: dict) -> dict:
        self._confirmed(player_id, body)
        with self.state.lock:
            self._find(player_id)
            account = self._account(player_id)
            result = account_reset.deactivate(self.state, self.links, player_id, actor="panel")
            for record in self.state.deactivation_log:
                if record.get("id") == result["record"]["id"]:
                    record["account_id"], record["detail"] = None, {}
            self.state.players.pop(player_id, None)
            self.state.bans.pop(player_id, None)
            self.state.ranking.get("statistics", {}).get("players", {}).pop(player_id, None)
            self.state.save()
            self.ghosts.forget(player_id)
            if account is not None:
                self.local.remove(account)
        return {"done": True}

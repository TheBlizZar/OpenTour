from __future__ import annotations

import json

from booster.core import settings
from booster.game import economy

GRANT = "tickets_999"
RUBIES = "start_rubies"
TICKETS = (90307, 90311, 90315, 90607, 90611, 90615, 90404, 90408, 90412)

def apply(player) -> int:
    return _tickets(player) + _rubies(player)

def _rubies(player) -> int:
    amount = settings.get("economy.start_rubies")
    if RUBIES in player.grants or not amount or economy.unlimited():
        return 0
    player.currencies[economy.VC_KEY] = player.currencies.get(economy.VC_KEY, 0) + amount
    player.grants.append(RUBIES)
    return 1

def _tickets(player) -> int:
    if GRANT in player.grants or not settings.get("economy.unlimited_tickets"):
        return 0
    amount = settings.get("economy.tickets")
    for item_id in TICKETS:
        economy.new_inventory(player, {1: 1, 2: json.dumps({"Items": [{"ItemId": item_id, "Level": 1, "Num": amount}]},
                                                           separators=(",", ":"))}, economy.SOURCE_ACHIEVEMENT)
    player.grants.append(GRANT)
    return len(TICKETS)

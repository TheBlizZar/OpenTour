from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "tools"), str(REPO / "server"), str(REPO / "server" / "tools")]

import cup_challenges as C
import festival_schedule as FS
from booster.core import settings
from libs import new_dv, rotation as R
from season_title import msbt_texts

OUT = REPO / "server" / "data" / "names.json"
TABLES = {"driver": 0, "kart": 1, "glider": 2, "balloon": 18}
_VARIANT = re.compile(r"^item(\d{5})_\d+_\d+$")
PACKS = ("Message_USen", "Message_Offline_USen")
FILES = ("/Item_msbt.bytes", "/Course_msbt.bytes", "/Event_msbt.bytes", "/Cup_msbt.bytes", "/TreasureBox_msbt.bytes")
COURSE_KEY = 1

def read_texts(source) -> dict[str, str]:
    out: dict[str, str] = {}
    for pack_id, _file_id, data in new_dv.members(source, "Message_", FILES):
        if pack_id in PACKS:
            for label, text in msbt_texts(data).items():
                if text:
                    named = _VARIANT.match(label)
                    out.setdefault(f"item{named.group(1)}" if named else label, " ".join(text.split()))
    return out

def build(source) -> dict:
    tree, texts = source.tree, read_texts(source)
    items = [[row[0], texts.get(f"item{row[0]:05d}") or f"{kind.capitalize()} {row[0]}", kind]
             for kind, index in TABLES.items() for row in tree[2][index]]
    items += [[i, texts.get(f"item{i:05d}") or str(i), "coins" if i == settings.COINS else "ticket"]
              for i in settings.REWARD_ITEMS]
    season = R.season_row(tree)
    course = lambda key: texts.get(key) or key
    cups = [{"id": cup[C.CUP_ID], "name": texts.get(f"season_cup_{cup[C.CUP_ID]:03d}") or f"Cup {cup[C.CUP_ID]}",
             "courses": [course(x[COURSE_KEY]) for x in cup[C.CUP_COURSES]],
             "ranked": not any(str(x[COURSE_KEY]).startswith("Battle_") for x in cup[C.CUP_COURSES])}
            for cup in season[R.S_CUPS]]
    pool, _coins = C.build_pools(tree, new_dv.catalog_paths(source.catalog))
    challenges = [[e["event_id"], texts.get(f"event-{e['event_id']}") or e["name"], course(e["reference"])] for e in pool]
    number = lambda key: key.rsplit("_", 1)[1]
    all_clear = {k for k in (row[0] for row in tree[8][0])
                 if texts.get(f"treasurebox_reward_{number(k)}", "").lower() not in ("", "pipe")}
    pipes = {row[0]: f"{'All-Clear Pipe' if row[0] in all_clear else 'Pipe'} {number(row[0])}" for row in tree[8][0]}
    fests = FS.build(source)["festivals"]["festivals"]
    latest = FS.latest_per_matchup(fests)
    rallies = [[f["id"], FS.title(f, "USen")] for i in latest for f in fests if f["id"] == i]
    return {"version": 1, "source": source.block.data_version, "items": items, "cups": cups, "challenges": challenges,
            "pipes": pipes, "rallies": rallies, "rally_min_days": FS.shortest_period([f for f in fests if f["id"] in latest])}

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Names shown in the panel, read from your own download")
    ap.add_argument("--cdn", type=Path, default=new_dv.CDN_DIR)
    ap.add_argument("--setting", type=Path, default=new_dv.SHIPPED_SETTING)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    data = build(new_dv.load_source(args.cdn, args.setting))
    settings.write(args.out, json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    print({key: len(value) for key, value in data.items() if isinstance(value, (list, dict))}, "->", args.out)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

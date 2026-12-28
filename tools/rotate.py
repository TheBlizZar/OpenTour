from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "tools"), str(REPO / "server"), str(REPO / "server" / "tools")]

import cup_challenges as C
import festival_master as FM
import festival_schedule as FS
import pvp_rules as P
import season_title as ST
import seasonal as SE
import shop_rotation as S
import tour_gifts as TG
import weekly_rankings as WR
from booster.core import settings
from libs import new_dv, rotation as R
from libs.lock import publishing
from libs.setting_master import parse_setting

FEATURES = ("shop", "challenges", "pvp", "festivals", "seasonal", "title", "rankings", "gifts")
OPTIONAL = ("gifts",)
TAGGED = ("season.name", "gifts.enabled", "gifts.max_points")
JOURNAL = "rotations.json"

def revision_for(source_revision: int, opened_at: int, now: int) -> int:
    return source_revision + 1 + R.day_offset(opened_at, now)

def choices(args) -> dict:
    values = {key: value for key, value in settings.STORE.all().items() if settings.FIELDS[key].scope == settings.PUBLISH}
    if args.title is not None:
        values["season.name"] = args.title
    if args.gifts:
        values["gifts.enabled"] = True
    if args.max_points is not None:
        values["gifts.max_points"] = args.max_points
    return values

def changed_from_default(values: dict) -> dict:
    return {key: value for key, value in values.items() if value != settings.FIELDS[key].default}

def key_for(date, features, values: dict) -> str:
    parts = [f"rotate:{date.isoformat()}", ",".join(f for f in FEATURES if f in features)]
    if "title" in features:
        parts.append(ST.tag(values["season.name"]))
    if "gifts" in features:
        parts.append(f"gifts:{values['gifts.max_points']}")
    others = {key: value for key, value in changed_from_default(values).items() if key not in TAGGED}
    if others:
        parts.append(f"settings:{settings.digest(others)}")
    return ":".join(parts)

def editor(steps, lines: list[str]):
    done: list[bool] = []

    def edit(node):
        out = [step(node) for step in steps]
        if not done:
            lines.extend(line for line in out if line)
            done.append(True)
    return edit

def _start(day: str) -> int:
    date = dt.date.fromisoformat(day)
    return int(dt.datetime(date.year, date.month, date.day, R.FLIP_HOUR, tzinfo=R.UTC).timestamp())

def plan(source, date, features, values: dict) -> dict:
    tree = source.tree
    opened = R.opened_at(tree)
    now = R.instant(date)
    day = R.day_offset(opened, now)
    configs: dict[Path, str] = {}
    steps = []
    today: dict = {}
    if "shop" in features:
        offers, price, limit = S.build_pool(tree), values["shop.price"], values["shop.limit"]
        source_text = f"dv {source.block.data_version}" + (f" at {price}%" if price != 100 else "")
        configs[S.CATALOG] = S.catalog_text(S.build_catalog(tree, price, limit), source_text)
        configs[S.BANNERS] = S.banners_text(S.build_banners(tree, new_dv.catalog_paths(source.catalog)),
                                            source.block.data_version)

        def shop(node):
            S.customise(node, price, limit)
            return S.describe(S.apply(node, now, opened, offers))
        steps.append(shop)
    if "challenges" in features:
        challenges, coins = C.build_pools(tree, new_dv.catalog_paths(source.catalog))
        cups, turn = C.cups_config(), day // values["challenges.every_days"]
        daily = values["challenges.mode"] == "daily"

        def challenge(node):
            info = C.apply(node, challenges, turn, cups, values["challenges.fixed"], daily)
            today["challenges"] = info["by_cup"]
            return C.describe(info, C.apply_coin_rush(node, coins, turn) if daily else None)
        steps.append(challenge)
    if "pvp" in features and values["matches.mode"] == "rotation":
        engines = values["matches.engines"]
        today["engine"] = P.engine_for_day(day, engines)
        steps.append(lambda node: (P.apply(node, engines), P.describe(opened, now, engines))[1])
    if "seasonal" in features:
        looks = (values["season.decoration"], values["season.lakitu"])
        today["seasonal"] = SE.live(now, *looks)
        steps.append(lambda node: (SE.apply(R.season_node(node), now, *looks), SE.describe(now, *looks))[1])
    if "festivals" in features:
        fest = FS.build(source, start=_start(values["rally.first_day"]), period_days=values["rally.period_days"],
                        enabled=values["rally.enabled"], matchups=values["rally.matchups"])
        configs.update({FS.FESTIVALS: FS.text(fest["festivals"]), FS.TEAMS: FS.text(fest["teams"]),
                        FS.SCHEDULE: FS.text(fest["schedule"])})

        def festivals(node):
            with FS.using(fest):
                info = FM.apply(node, now)
                coming = info["festival"] or next((e for e in FS.F.around(now) if e.opened > now), None)
            if coming is not None:
                today["rally"] = {"id": coming.id, "opened": coming.opened, "closed": coming.closed}
            return FM.describe(info)
        steps.append(festivals)
    if "rankings" in features:
        terms, config = WR.build(tree, now, known=WR.known_cups(WR.CONFIG, now), cup=values["ranked.cup"],
                                 enabled=values["ranked.enabled"])
        configs[WR.CONFIG] = WR.text(config)
        term = WR.current(terms, now)
        if term is not None:
            today["ranked"] = {"cup": term["cup"], "opened": term["opened"], "closed": term["closed"]}
        steps.append(lambda node: WR.describe(WR.apply(node, terms), now))
    if "gifts" in features:
        gifts = TG.config_for(TG.official_rows(tree), values["gifts.max_points"], values["gifts.coins"])
        configs[TG.T.PATH] = TG.render(gifts)
        steps.append(lambda node: TG.describe(TG.append_tiers(node, gifts)))
    if "title" in features:
        steps.append(lambda node: (ST.retitle(node), f"season title: {values['season.name']}")[1])
    end = settings.season_end(values["season.last_day"])
    if end is not None:
        if end <= now + R.DAY:
            raise SystemExit(f"the season ends {values['season.last_day']}: choose a later last day, nothing published")
        steps.append(lambda node: f"season end: {R.stamp(end)} UTC, {new_dv.close_season(node, end)} deadlines moved")
    lines: list[str] = []
    title = values["season.name"]
    packs = (lambda catalog, read: ST.title_packs(catalog, read, ST.LABEL, title)) if "title" in features else None
    return {"date": date, "now": now, "day": day, "opened": opened, "configs": configs, "lines": lines,
            "edit": editor(steps, lines), "packs": packs, "today": today, "ends_at": end,
            "settings": changed_from_default(values), "key": key_for(date, features, values),
            "revision": revision_for(source.block.revision, opened, now)}

def write_configs(configs: dict[Path, str], setting: tuple[Path, Path] | None) -> list[Path]:
    before = {p: p.read_bytes() if p.is_file() else None for p in configs}
    changed = [p for p, text in configs.items() if before[p] != text.encode("utf-8")]
    staged = {p: p.with_name(p.name + ".new") for p in changed}
    done = []
    try:
        for path, new in staged.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            new.write_bytes(configs[path].encode("utf-8"))
        for path, new in staged.items():
            os.replace(new, path)
            done.append(path)
        if setting is not None:
            os.replace(*setting)
    except BaseException:
        for path in done:
            if before[path] is None:
                path.unlink(missing_ok=True)
            else:
                settings.write(path, before[path].decode("utf-8"))
        for new in staged.values():
            new.unlink(missing_ok=True)
        raise
    return changed

def read_journal(journal: Path) -> dict:
    return json.loads(journal.read_text(encoding="utf-8")) if journal.is_file() else {"published": []}

def record(journal: Path, cdn: Path, entry: dict, keep: int, protect: set[str]) -> list[str]:
    state = read_journal(journal)
    state["published"].append(entry)
    live = [e for e in state["published"] if not e.get("pruned")]
    pruned = []
    for old in live[:-keep] if keep > 0 else []:
        old["pruned"] = entry["date"]
        if old["data_version"] in protect:
            continue
        path = cdn / "assets" / "product" / old["data_version"]
        if path.is_dir():
            shutil.rmtree(path)
            pruned.append(old["data_version"])
    settings.write(journal, json.dumps(state, indent=1) + "\n")
    return pruned

def target(source, p: dict, out: Path) -> tuple[str, bool]:
    current = parse_setting(out.read_bytes()) if out.is_file() else None
    published = read_journal(out.parent / JOURNAL)["published"]
    last = published[-1] if published else None
    tag, source_dv = p["key"], source.block.data_version
    if current is not None:
        serving = last is not None and last["data_version"] == current.data_version
        if serving and last["date"] > p["date"].isoformat():
            raise SystemExit(f"{out} serves the game day {last['date']}, after {p['date']}: a data version never goes "
                             "back, nothing published")
        if serving and last.get("key") == p["key"]:
            p.update(tag=last["tag"], revision=last["revision"])
            return current.data_version, True
        if (current.data_version, current.revision) == (new_dv.new_data_version(tag, source_dv), p["revision"]):
            p["tag"] = tag
            return current.data_version, True
        if not serving and current.revision > p["revision"]:
            raise SystemExit(f"{out} serves revision {current.revision} (dv {current.data_version[:16]}), not below "
                             f"{p['revision']}: a data version never goes back, nothing published")
        if current.revision >= p["revision"]:
            p["revision"] = current.revision + 1
            tag += f":r{p['revision']}"
    p["tag"] = tag
    return new_dv.new_data_version(tag, source_dv), False

def install(source, p: dict, args) -> list[Path]:
    out = args.out_setting
    dv, same = target(source, p, out)
    print(f"game day {p['day']} ({p['date']}), revision {p['revision']}")
    staged = out if same else out.with_name(out.name + ".new")
    if not same:
        staged.unlink(missing_ok=True)
    new_dv.publish(p["tag"], p["edit"], p["packs"], cdn=args.cdn, setting=args.setting, out_setting=staged,
                   revision=p["revision"], ends_at=p["ends_at"])
    if same:
        return write_configs(p["configs"], None)
    if out.is_file():
        old = out.parent / "old"
        old.mkdir(exist_ok=True)
        shutil.copy2(out, old / f"{out.stem}.{parse_setting(out.read_bytes()).revision}{out.suffix}")
    changed = write_configs(p["configs"], (staged, out))
    entry = {"date": p["date"].isoformat(), "data_version": dv, "revision": p["revision"], "key": p["key"],
             "tag": p["tag"], "at": int(dt.datetime.now(R.UTC).timestamp()), "settings": p["settings"],
             "today": p["today"]}
    keep = settings.get("publish.keep") if args.keep is None else args.keep
    pruned = record(out.parent / JOURNAL, args.cdn, entry, keep, {dv, source.block.data_version})
    print(f"served: dv {dv[:16]} revision {p['revision']}; old data versions removed: {len(pruned)}")
    return changed

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Publish the rotations of one game day as a single new data version")
    ap.add_argument("--date", type=R.date_arg, default=None,
                    help="game day YYYY-MM-DD, starting 06:00 UTC (default: the game day in progress)")
    ap.add_argument("--skip", nargs="*", default=[], choices=[f for f in FEATURES if f not in OPTIONAL])
    ap.add_argument("--gifts", action="store_true", help="extend the Tour Gifts ladder, whatever the settings say")
    ap.add_argument("--max-points", type=int, default=None, help="default: from the settings")
    ap.add_argument("--title", default=None, help="default: from the settings")
    ap.add_argument("--keep", type=int, default=None,
                    help="rotation data versions kept on the CDN (0: all, default: from the settings)")
    ap.add_argument("--dry-run", action="store_true", help="compute and print, write nothing")
    ap.add_argument("--cdn", type=Path, default=new_dv.CDN_DIR, help="downloaded CDN tree (read and written)")
    ap.add_argument("--setting", type=Path, default=new_dv.SHIPPED_SETTING, help="source Setting.bin")
    ap.add_argument("--out-setting", type=Path, default=new_dv.GENERATED_SETTING)
    args = ap.parse_args(argv)
    values = choices(args)
    if not values["season.name"] or "\0" in values["season.name"]:
        raise SystemExit("invalid --title")
    features = {f for f in FEATURES if f not in args.skip and (f != "gifts" or values["gifts.enabled"])}
    source = new_dv.load_source(args.cdn, args.setting)
    if args.dry_run:
        p = plan(source, args.date or R.today(), features, values)
        dv, _same = target(source, p, args.out_setting)
        print(f"game day {p['day']} ({p['date']}), features {sorted(features)}")
        p["edit"](new_dv.roundtrip(source.plain))
        if p["packs"]:
            p["packs"](source.catalog, source.read)
        print("\n".join(p["lines"]))
        print(f"dv {dv[:16]} revision {p['revision']} not published (dry run)")
        return 0
    with publishing(args.out_setting):
        p = plan(source, args.date or R.today(), features, values)
        for path in install(source, p, args):
            print(f"wrote {path}")
    print("\n".join(p["lines"]))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

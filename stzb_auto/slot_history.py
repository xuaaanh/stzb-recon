"""持久化槽位证据。战报和地图可乱序到达，只保存关联所需字段，不恢复地图成员。"""
from collections import defaultdict

from . import army_links, stack, watcher
from .vendor import gamedata

SCHEMA = """
CREATE TABLE IF NOT EXISTS slot_names (
    uid INTEGER PRIMARY KEY, player TEXT NOT NULL, seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS slot_seen (
    uid INTEGER, army INTEGER, classes TEXT, units TEXT, instances TEXT, seen REAL,
    PRIMARY KEY(uid,army,classes,units,instances));
CREATE TABLE IF NOT EXISTS slot_events (
    army INTEGER, bid INTEGER, side TEXT, at INTEGER, wid INTEGER,
    PRIMARY KEY(army,bid,side));
CREATE TABLE IF NOT EXISTS slot_attacks (
    uid INTEGER, army INTEGER, at INTEGER, wid INTEGER, classes TEXT,
    PRIMARY KEY(uid,army,at,wid,classes));
CREATE TABLE IF NOT EXISTS slot_instances (
    bid INTEGER, side TEXT, instances TEXT, PRIMARY KEY(bid,side));
CREATE TABLE IF NOT EXISTS slot_lineups (
    uid INTEGER, army INTEGER, player TEXT, bid INTEGER, side TEXT, source TEXT,
    classes TEXT, units TEXT, instances TEXT, verified REAL,
    PRIMARY KEY(uid,army));
"""


def classes(key):
    parts = key.split(",")
    if len(parts) == 3 and all(p.isdecimal() and int(p) % 10 in gamedata.CLASSES for p in parts):
        return "".join(sorted(gamedata.CLASSES[int(p) % 10] for p in parts))
    return ""


def signature(one):
    if one.unit_ids:
        return classes(one.units_key)
    if len(one.units) == 3 and all(u in gamedata.CLASSES.values() for u in one.units):
        return "".join(sorted(one.units))
    return ""


def collect(db, mid, record):
    t, body = record.get("t"), record.get("body")
    if record.get("d") == "C" or not isinstance(t, (int, float)) or not body:
        return
    if mid in (10, 92):
        index = army_links.Index()
        index.reports(body)
        db.executemany("INSERT OR IGNORE INTO slot_instances VALUES (?,?,?)",
                       ((b.bid, b.side, ",".join(map(str, ids)))
                        for ids, matches in index.by_instances.items() for b in matches.values()))
        return
    if mid == watcher.ONE_ARMY:
        armies = [stack.from_detail(body, t)]
    elif mid in (watcher.MAP_ENTITIES, watcher.TILE_ENTITIES) and isinstance(body, list):
        if len(body) > 1 and isinstance(body[1], dict):
            db.executemany(
                "INSERT INTO slot_names VALUES (?,?,?) ON CONFLICT(uid) DO UPDATE SET "
                "player=excluded.player,seen=excluded.seen WHERE excluded.seen>seen",
                ((int(uid), v[0], t) for uid, v in body[1].items()
                 if str(uid).isdigit() and len(str(uid)) <= 18 and isinstance(v, list)
                 and v and isinstance(v[0], str) and v[0]))
        db.executemany("INSERT OR IGNORE INTO slot_events VALUES (?,?,?,?,?)",
                       ((aid, b.bid, b.side, b.at, b.wid) for aid, b in army_links._events(body)))
        armies = watcher.Watcher._map_armies(body, t, mid)
    else:
        return
    for one in armies:
        if not one or not one.id or not one.user:
            continue
        key = signature(one)
        if not key:
            continue
        db.execute("INSERT INTO slot_seen VALUES (?,?,?,?,?,?) ON CONFLICT DO UPDATE "
                   "SET seen=excluded.seen WHERE excluded.seen>seen",
                   (one.user, one.id, key, one.units_key, ",".join(map(str, one.instances)), t))
        if (one.map_state == 1 and one.home != one.target and one.target
                and one.arrive and one.arrive >= int(t)):
            db.execute("INSERT OR IGNORE INTO slot_attacks VALUES (?,?,?,?,?)",
                       (one.user, one.id, one.arrive, one.target, key))


def rebuild(db):
    """由已入库战报重新核对。迟到的同秒行军也能撤销原本唯一的推测。"""
    names = dict(db.execute("SELECT uid,player FROM slot_names"))
    seen = defaultdict(list)
    owners = defaultdict(set)
    for uid, aid, key, units, ids, t in db.execute("SELECT * FROM slot_seen"):
        seen[uid, aid].append((key, units, ids, t))
        owners[aid, names.get(uid)].add(uid)
    events = {(bid, side): (aid, at, wid) for aid, bid, side, at, wid
              in db.execute("SELECT * FROM slot_events")}
    instances = {}
    arrivals = defaultdict(set)
    candidates = defaultdict(list)
    for bid, side, player, units, lineup, at, wid, ids in db.execute("""
        SELECT o.battle_id,o.side,o.player,o.units_key,o.lineup_key,r.time,r.wid,i.instances
        FROM lineup_obs o JOIN reports r USING(battle_id)
        LEFT JOIN slot_instances i ON i.bid=o.battle_id AND i.side=o.side"""):
        key = classes(units)
        if not key or not player or len(lineup.split("/")) != 3:
            continue
        report = (at, bid, side, key, units, ids or "")
        if ids:
            instances[player, ids] = max(report, instances.get((player, ids), ()))
        event = events.get((bid, side))
        if event and event[1:] == (at, wid):
            aid = event[0]
            users = owners[aid, player]
            if len(users) == 1:
                candidates[next(iter(users)), aid].append((at, 3, report))
        if side == "attack":
            arrivals[player, at, wid, key].add((lineup, report))

    marches = defaultdict(set)
    for uid, aid, at, wid, key in db.execute("SELECT * FROM slot_attacks"):
        marches[names.get(uid), at, wid, key].add((uid, aid))
    for key, slots in marches.items():
        matches = arrivals.get(key, ())
        if len(slots) == 1 and len({name for name, _ in matches}) == 1:
            report = max(r for _, r in matches)
            if (report[1], "attack") not in events:
                candidates[next(iter(slots))].append((report[0], 1, report))

    rows = {}
    for slot, observations in seen.items():
        player = names.get(slot[0])
        for key, units, ids, t in observations:
            match = instances.get((player, ids))
            if match and match[3] == key:
                # 战报可以晚到，但不能把旧实例的观测时间推到换将之后。
                candidates[slot].append((t, 2, match))
        if not candidates[slot]:
            continue
        # 只有到达时间相符的推测不能覆盖未失效的交战或实例证据。
        # A→B→A 也要重新确认，不能仅检查最后一帧。新实例号覆盖旧阵容。
        ordered = sorted(candidates[slot], key=lambda row: (row[1] > 1, row), reverse=True)
        for verified, rank, (_, bid, side, key, units, ids) in ordered:
            if not any(t >= verified and (k != key or (u and u != units) or (i and i != ids))
                       for k, u, i, t in observations):
                break
        else:
            continue
        source = {3: "交战", 2: "实例", 1: "到达推测"}[rank]
        rows[slot] = (*slot, player, bid, side, source, key, units, ids, verified)
    old = {(r[0], r[1]): tuple(r) for r in db.execute("SELECT * FROM slot_lineups")}
    db.executemany("DELETE FROM slot_lineups WHERE uid=? AND army=?", old.keys() - rows.keys())
    changed = [row for slot, row in rows.items() if old.get(slot) != row]
    db.executemany("INSERT OR REPLACE INTO slot_lineups VALUES (?,?,?,?,?,?,?,?,?,?)", changed)
    return len(changed) + len(old.keys() - rows.keys())

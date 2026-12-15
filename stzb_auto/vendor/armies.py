"""复制自 `stzb-warroom`（solo@211279d，GPL-3.0）——armies.py。

本项目与 stzb-warroom 互相独立：这是**副本**，改动只发生在这里，原仓库不动。
"""
"""The armies the game sends: one army's whole state, and where it is going.

Two forms of the same object were captured and read (2026-11-21):

  0x003C  request  [地块 id, 部队 id, 0, 0, 0, 0]
          answer   a 147-field dict with the field names in the clear (armyid, userid, is_stay,
                   reside_wid, target_wid, end_time, army_hero_type, shiqi, speed …)
  0x13A4  answer   positional slots; slot 1 is the players on the tile ({玩家 id: [...]}) and
                   slot 6 the armies ({部队 id: [.. the same columns ..]}). This is what tells
                   the client which armies stand on a tile — filled once that tile is looked at.

What the army does NOT carry is the three heroes' game ids: `*_heroid_u` are the server's own
instance ids (885291 …), not 100xxx. What it does carry is `army_hero_type`, three
"基础兵种,二级兵种" pairs ("1,11;3,53;3,13;" = 长弓兵 / 象兵 / 重骑兵) — the same three unit
types a battle report shows, which is what the original tool matched against its report library.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import gamedata

GAME_TZ = timezone(timedelta(hours=8))  # the game's and the players' clock
STAY = 1  # is_stay: the army is garrisoned where it is
TARGET_KINDS = {14: "地块"}


def pairs(text):
    """[(基础兵种 id, 二级兵种 id)] from "1,11;3,53;3,13;" (three heroes)."""
    found = []
    for pair in (text or "").strip(";").split(";"):
        parts = pair.split(",")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            continue
        found.append((int(parts[0]), int(parts[1])))
    return found


def units(text):
    """[兵种名, ...] of the three heroes."""
    return [gamedata.unit(second) or gamedata.CLASSES.get(base) or str(second)
            for base, second in pairs(text)]


def unit_ids(text):
    """[二级兵种 id, ...]: what the battle reports can be matched against. A value of 1, 2 or 3
    means that hero was not advanced, so only its class is known."""
    return [second for _base, second in pairs(text)]


def tile(wid):
    """(x, y) of a tile id."""
    return wid // 10000, wid % 10000


def clock(when):
    if not isinstance(when, (int, float)) or when <= 0:
        return "--:--:--"
    return datetime.fromtimestamp(when, GAME_TZ).strftime("%H:%M:%S")


def army(body):
    """One army, from a 0x003C body; None if it is something else."""
    if not isinstance(body, dict) or not body.get("armyid"):
        return None
    staying = body.get("is_stay") == STAY
    one = one_army(body.get("armyid"), body.get("userid"), body.get("reside_wid"),
                   body.get("target_wid"), body.get("begin_time"), body.get("end_time"),
                   body.get("army_hero_type"), body.get("speed"), body.get("shiqi"),
                   body.get("target_type"))
    one["staying"] = staying
    return one


# The same object, compactly: 0x13A4's army slot holds 33 columns, none of them named. Each
# index below was found by aligning this array with the 0x003C dict of the same army.
COMPACT = {"userid": 1, "reside_wid": 2, "target_wid": 3, "begin_time": 4, "end_time": 5,
           "target_type": 9, "army_hero_type": 16, "reside_time": 23}


def one_army(army_id, user, home, target, begin, arrive, hero_type, speed=0, morale=0, kind=None):
    home, target = home or 0, target or home or 0
    return {
        "id": army_id,
        "user": user,
        "staying": None,  # decided by is_stay (0x003C) or by the arrival time
        "home": home,
        "target": target,
        "begin": begin or 0,
        "arrive": arrive or 0,
        "units": units(hero_type),
        "unit_ids": unit_ids(hero_type),
        "speed": speed or 0,
        "morale": morale or 0,
        "kind": TARGET_KINDS.get(kind, kind),
    }


def from_compact(army_id, row, now=0):
    """One army from a 33-column row of 0x13A4's army slot; `now` decides 行军 or 驻守."""
    def at(name):
        index = COMPACT[name]
        return row[index] if len(row) > index else 0

    try:
        army_id = int(army_id)
    except (TypeError, ValueError):
        pass
    one = one_army(army_id, at("userid"), at("reside_wid"), at("target_wid"), at("begin_time"),
                   at("end_time"), at("army_hero_type"), kind=at("target_type"))
    one["staying"] = not (one["arrive"] and now and one["arrive"] > now + 5)
    return one


def state(one):
    """驻守 / 行军 — None when nothing said so."""
    if one["staying"] is None:
        return "状态未知"
    return "正在驻守" if one["staying"] else "行军中"


def describe(one):
    """Lines for one army."""
    x, y = tile(one["target"])
    lines = [f"  部队 {one['id']}   {who(one)}   {state(one)}"]
    where = f"位置 ({x},{y})"
    if not one["staying"]:
        where += f"   到达 {clock(one['arrive'])}"
    lines.append("    " + where)
    extra = []
    if isinstance(one["kind"], str) and one["kind"]:
        extra.append(f"目标 {one['kind']}")
    if one["morale"]:
        extra.append(f"士气 {one['morale']}")
    if one["speed"]:
        extra.append(f"速度 {one['speed']}")
    if extra:
        lines.append("    " + "   ".join(extra))
    lines.append("    三将兵种 " + (" / ".join(one["units"]) or "—"))
    return lines


def players(folder):
    """{玩家 id: 名字} from the player slot of 0x13A4."""
    found = {}
    path = Path(folder) / "messages" / "0x13A4.jsonl"
    if not path.is_file():
        return found
    with path.open(encoding="utf-8") as handle:
        for raw in handle:
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            body = record.get("body")
            if not isinstance(body, list) or len(body) < 2 or not isinstance(body[1], dict):
                continue
            for key, value in body[1].items():
                if isinstance(value, list) and value and isinstance(value[0], str):
                    found[int(key)] = value[0]
    return found


def read(folder):
    """{部队 id: army} from everything the capture holds about armies.

    Two sources, merged: 0x13A4's army slot (the list — several armies at a time, and the only
    place a marching army shows up) and 0x003C (one army's whole state, which is the only place
    that says outright whether it is garrisoned).
    """
    found, names = {}, players(folder)
    messages = Path(folder) / "messages"
    path = messages / "0x13A4.jsonl"
    if path.is_file():
        with path.open(encoding="utf-8") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw)
                except ValueError:
                    continue
                body = record.get("body")
                if not isinstance(body, list) or len(body) < 7 or not isinstance(body[6], dict):
                    continue
                for army_id, row in body[6].items():
                    if isinstance(row, list) and row:
                        found[str(army_id)] = from_compact(army_id, row, record.get("t") or 0)
    path = messages / "0x003C.jsonl"
    if path.is_file():
        with path.open(encoding="utf-8") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw)
                except ValueError:
                    continue
                one = army(record.get("body"))
                if one:
                    found[str(one["id"])] = one  # its is_stay is worth more than a guess
    for one in found.values():
        one["name"] = names.get(one["user"], "")
    return found


def who(found):
    """The army's player: the name when one was seen, else the id."""
    return found.get("name") or found.get("user")


def listing(folder):
    """Lines for every army the capture holds, marching first."""
    found = read(folder)
    if not found:
        return ["  没有记录到部队"]
    rows = sorted(found.values(), key=lambda item: (bool(item["staying"]), item["id"]))
    lines = []
    for one in rows:
        x, y = tile(one["target"])
        mark = "驻守" if one["staying"] else ("行军" if one["staying"] is False else "未知")
        when = "" if one["staying"] else f" 到达 {clock(one['arrive'])}"
        lines.append(f"  {one['id']:>10}  {who(one)!s:<10} {mark} ({x},{y}){when:<16} "
                     + " / ".join(one["units"]))
    lines.append(f"  （共 {len(found)} 支）")
    return lines

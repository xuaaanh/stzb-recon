"""复制自 `stzb-warroom`（solo@211279d，GPL-3.0）——reports.py。

本项目与 stzb-warroom 互相独立：这是**副本**，改动只发生在这里，原仓库不动。
"""
"""The battle reports the game sends, read out of a capture.

The server sends them with their field names in the clear, so nothing here is guessed. What
each field was checked against, over the whole capture (91 reports, 2026-11-21):

  attack_all_hero_info / defend_all_hero_info   "武将 id,等级,兵力,?,?" per line; the three
                                                兵力 add up to attack_hp / defend_hp in every
                                                one of them (108/108 sides)
  all_skill_info                                six slots: 1-3 the attacker's three heroes in
                                                the same order, 4-6 the defender's three in
                                                reverse; a slot's first skill is that hero's
                                                main skill in the game's own hero table
                                                (273/273 each side)
  *​_hero_type                                    the same three heroes' unit types, offset by
                                                one for the attacker and reversed for the
                                                defender (93% agree; the rest are unit ids the
                                                local table does not name yet)
  wid                                           x * 10000 + y, the tile
  time                                          the game's clock, epoch seconds

Ids are turned into names by `gamedata`; an id that is not in the tables is shown as itself.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import gamedata

SIDES = (("attack", "攻"), ("defend", "守"))
GAME_TZ = timezone(timedelta(hours=8))  # the game's and the players' clock


def found(value, into=None):
    """Every battle report inside a decoded body."""
    into = into if into is not None else []
    if isinstance(value, dict):
        if value.get("battle_id") and "attack_name" in value and "defend_name" in value:
            into.append(value)
        else:
            for item in value.values():
                found(item, into)
    elif isinstance(value, list):
        for item in value:
            found(item, into)
    return into


def read(folder):
    """{battle id: report} for every report recorded under a probe folder."""
    reports = {}
    messages = Path(folder) / "messages"
    if not messages.is_dir():
        return reports
    for path in sorted(messages.glob("*.jsonl")):
        with path.open(encoding="utf-8") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw)
                except ValueError:
                    continue
                value = record.get("body")
                if value is None:
                    continue
                for report in found(value):
                    reports.setdefault(int(report["battle_id"]), report)
    return reports


def tile(report):
    """(x, y) of the tile the report is about."""
    wid = report.get("wid") or 0
    return wid // 10000, wid % 10000


def _slots(report):
    """{slot number: [skill name, ...]} of all_skill_info."""
    slots = {}
    for text in (report.get("all_skill_info") or "").strip(";").split(";"):
        parts = text.split(",")
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        names = []
        for index in range(1, len(parts) - 1, 2):
            if parts[index] in ("0", ""):
                continue
            sid = int(parts[index])
            names.append(gamedata.skill_name(sid) or str(sid))
        slots[int(parts[0])] = names
    return slots


def _unit(report, side, position):
    """The unit type id of one hero, from *_hero_type (attacker offset by one, defender reversed)."""
    ids = [x for x in (report.get(f"{side}_hero_type") or "").strip(",").split(",") if x]
    if len(ids) < 4:
        return None
    try:
        return int(ids[position + 1 if side == "attack" else 2 - position])
    except (IndexError, ValueError):
        return None


def unit_ids(report, side):
    """The three heroes' unit type ids, in the same order as `army` returns them.

    An id of 1, 2 or 3 is a hero whose unit was not advanced: only its class is known, which is
    why a team of unadvanced heroes cannot be told apart from another of the same classes.
    """
    heroes = army(report, side)
    return [_unit(report, side, position) for position in range(len(heroes))]


def lineup(report, side):
    """The three heroes by name, sorted: what a unit combination is matched against."""
    return tuple(sorted(hero["name"] for hero in army(report, side)))


def army(report, side):
    """[{"name", "level", "troops", "unit", "skills"}] for one side, in the report's own order."""
    heroes, slots = [], _slots(report)
    for position, text in enumerate((report.get(f"{side}_all_hero_info") or "").strip(";").split(";")):
        if not text:
            continue
        parts = text.split(",")
        try:
            hero_id = int(parts[0])
        except ValueError:
            continue
        if not hero_id:
            continue
        known = gamedata.hero(hero_id)
        unit_id = _unit(report, side, position)
        unit = gamedata.unit(unit_id) if unit_id else None
        if not unit and unit_id in gamedata.CLASSES:
            unit = gamedata.CLASSES[unit_id]
        heroes.append({
            "name": known[0] if known else str(hero_id),
            "level": int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0,
            "troops": int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0,
            "unit": unit or (gamedata.CLASSES.get(known[4]) if known else "") or "",
            "skills": slots.get(position + 1 if side == "attack" else 6 - position, []),
        })
    return heroes


def _when(report):
    when = report.get("time")
    if isinstance(when, (int, float)) and when > 0:
        return datetime.fromtimestamp(when, GAME_TZ).strftime("%H:%M:%S")
    return "--:--:--"


def listing(folder, limit=60):
    """One line per report, newest first."""
    reports = read(folder)
    if not reports:
        return ["  这个抓包里没有战报"]
    rows = sorted(reports.values(), key=lambda r: r.get("time") or 0, reverse=True)
    lines = [f"  {'战报 id':>8}  {'时间':8}  {'地块':16}  {'攻方':22}{'守方':22}"]
    for report in rows[:limit]:
        x, y = tile(report)
        where = f"({x},{y}) {report.get('wid_name') or ''}"
        attacker = f"{report.get('attack_name')}·{report.get('attack_union_name') or '无盟'}"
        defender = f"{report.get('defend_name')}·{report.get('defend_union_name') or '无盟'}"
        lines.append(f"  {report['battle_id']:>8}  {_when(report):8}  {where:16}  {attacker:22}{defender:22}")
    lines.append(f"  （共 {len(rows)} 份，r <战报 id> 看详情）")
    return lines


def detail(folder, battle_id):
    """Both armies of one report: heroes, levels, troops, units and skills."""
    report = read(folder).get(int(battle_id))
    if report is None:
        return [f"  没有 {battle_id} 这份战报"]
    x, y = tile(report)
    lines = [f"  {report['battle_id']}  {_when(report)}  ({x},{y}) {report.get('wid_name') or ''}"]
    for side, mark in SIDES:
        heroes = army(report, side)
        name = report.get(f"{side}_name")
        union = report.get(f"{side}_union_name") or "无盟"
        total = report.get(f"{side}_hp")
        lines.append(f"    {mark} {name} · {union}   兵力 {total}")
        for hero in heroes:
            skills = " / ".join(hero["skills"][:3]) or "—"
            lines.append(f"       {hero['name']:<8}{hero['level']:>3}级 {hero['troops']:>6}  "
                         f"{hero['unit']:<6} {skills}")
    return lines

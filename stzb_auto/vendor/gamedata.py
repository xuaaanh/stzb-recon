"""复制自 `stzb-warroom`（solo@211279d，GPL-3.0）——gamedata.py。

本项目与 stzb-warroom 互相独立：这是**副本**，改动只发生在这里，原仓库不动。
"""
"""What a number in the traffic is, from the game's own tables.

`data/gamedata.json` is built offline from the game's configuration export by
`scripts/build_gamedata.py`: 947 heroes (hero_id -> name, country, quality, cost, unit class,
attack range, main skill), 515 skills, 17 unit types. It is a dictionary, not a parser — nothing
here decides what a message means, it only puts a name next to a number.

Only hero and skill ids are explained: they live in their own six-digit ranges (1xxxxx, 2xxxxx),
so a hit is almost certainly right. Unit ids are two or three digits and would match any small
number (a level, a count); `unit()` is there for a parser that already knows the field.
"""

import json
from pathlib import Path

TABLES = None
CLASSES = {1: "弓", 2: "步", 3: "骑"}


def tables():
    global TABLES
    if TABLES is None:
        path = Path(__file__).with_name("data") / "gamedata.json"
        try:
            TABLES = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # no tables: everything still works, just unlabelled
            TABLES = {}
    return TABLES


def hero(hero_id):
    """[name, country, quality, cost, class, attack range, main skill] or None."""
    return tables().get("hero", {}).get(str(hero_id))


def skill_name(skill_id):
    return tables().get("skill", {}).get(str(skill_id))


def unit(unit_id):
    return tables().get("unit", {}).get(str(unit_id))


def label(number):
    """What one number is: "吕布" / "战法·金吾飞将", else None."""
    if isinstance(number, bool) or not isinstance(number, int):
        return None
    found = hero(number)
    if found:
        return found[0]
    name = skill_name(number)
    return f"战法·{name}" if name else None


def numbers(value, found=None):
    """Every integer inside a decoded body."""
    found = found if found is not None else []
    if isinstance(value, dict):
        for item in value.values():
            numbers(item, found)
    elif isinstance(value, list):
        for item in value:
            numbers(item, found)
    elif isinstance(value, int) and not isinstance(value, bool):
        found.append(value)
    return found


def explain(value, limit=40):
    """{"100003": "吕布", ...} for the numbers in a body that name a hero or a skill."""
    found = {}
    for number in numbers(value):
        name = label(number)
        if name:
            found[str(number)] = name
            if len(found) >= limit:
                break
    return found

"""战报档案化：把一份 `0x005C` 战报里我们关心的字段，解析成结构化的「阵容档案」。

只做**翻译**，不做判断：这里不查引擎、不猜缺项、不改数值。
每个数字来自哪个字段、第几个下标，都在下面的常量与注释里写死，方便对账。

字段口径（PLAN §3.1，全部实测过；2026-11-21 的 181 份战报）：

    {side}_all_hero_info       "武将id,等级,兵力,兵力,?" 每行一将，行序 大营/中军/前锋
    all_skill_info             "槽号,(战法id,战法等级)×3;" 槽 1-3 = 攻方三将，
                               槽 4-6 = 守方三将**倒序**（6 = 守方大营）
    {side}_gear_info           "宝物id,宝物等级,词条编码;" 首条 `0,0,0` 是空槽，其后三将
    {side}_hero_type           "0,兵种id,兵种id,兵种id," 首位 0 是空槽（攻方）；
                               守方为三位**倒序**（同 all_skill_info 的口径）
    {side}_hero_type_advance   "0,0/1,0/1,0/1," 兵种进阶，排布同上
    {side}_advance             首行 `0,...` 是空槽；其后三行第 1 列 = 该将红度（攻方口径）
    {side}_hp                  三将兵力之和（181/181 都对）

守方 `*_advance` 的行序还没锁死（PLAN §3.2），所以行序做成参数 `defend_order`，
由 `profiles`/`settings` 决定，并用 `gaps --redness` 观测两种行序哪个更贴合兵力反推。
"""

from __future__ import annotations

from .vendor import gamedata

SIDES = (("attack", "攻"), ("defend", "守"))
POSITIONS = ("大营", "中军", "前锋")


def npc_battle(report: dict, sides: dict | None = None) -> bool:
    """占地者的昵称也可能出现在 NPC 战报，不能用昵称或同盟判断。"""
    for key in ("npc", "is_ai", "world_npc_army"):
        value = report.get(key)
        if value and str(value).strip().lower() not in ("", "0", "false", "0,0,0,0", "[]"):
            return True
    # 部分旧帧没有标志。只看武将字段，不对昵称做关键词过滤。
    guards = {"守城精兵", "守城军士", "贼酋", "山贼", "悍匪", "强盗"}
    return any(h.get("name") in guards for heroes in (sides or {}).values() for h in heroes)

#: 红度合法区间
REDNESS_RANGE = (0, 5)
#: 三将兵力上限公式（与引擎 `troopCapacity` 一致），用于兵力反推红度
TROOP_BASE = 5000
TROOP_PER_LEVEL = 100
TROOP_PER_REDNESS = 200


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------

def _text(report: dict, key: str) -> str:
    value = report.get(key)
    return value if isinstance(value, str) else ""


def _side_text(report: dict, stem: str, side: str) -> str:
    """取某侧字段。游戏的命名不统一：`attack_all_hero_info` 用 attack，
    `attacker_gear_info` 用 attacker —— 两种都试，取先有值的那种。"""
    other = "attacker" if side == "attack" else "defender"
    if stem == "gear_info":
        candidates = (f"{other}_gear_info", f"{side}_gear_info")
    else:
        candidates = (f"{side}_{stem}", f"{other}_{stem}")
    for key in candidates:
        text = _text(report, key)
        if text:
            return text
    return ""


def _grouped(text: str) -> list[list[str]]:
    """`"a,b; c,d;"` → `[["a","b"],["c","d"]]`（空段丢弃）。"""
    rows = []
    for chunk in text.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        rows.append([part.strip() for part in chunk.split(",")])
    return rows


def _flat(text: str) -> list[int]:
    """`"0,23,172,13,"` → `[0,23,172,13]`（非数字丢弃）。"""
    out = []
    for part in text.split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.append(int(part))
    return out


def _int(parts: list[str], index: int) -> int | None:
    if index < len(parts):
        piece = parts[index].strip()
        if piece.lstrip("-").isdigit():
            return int(piece)
    return None


# --------------------------------------------------------------------------
# 各字段
# --------------------------------------------------------------------------

def skill_slots(report: dict) -> dict[int, list[dict]]:
    """`all_skill_info` → `{槽号: [{"id","level","name"}, ×3]}`（保留原始 0 值槽为空）。"""
    slots: dict[int, list[dict]] = {}
    for parts in _grouped(_text(report, "all_skill_info")):
        slot = _int(parts, 0)
        if slot is None:
            continue
        skills = []
        for index in range(1, len(parts) - 1, 2):
            skill_id = _int(parts, index)
            if not skill_id:
                continue
            level = _int(parts, index + 1)
            skills.append({
                "id": skill_id,
                "name": gamedata.skill_name(skill_id) or str(skill_id),
                "level": 10 if level is None else level,
            })
        slots[slot] = skills
    return slots


def _slot_of(side: str, position: int) -> int:
    """某侧第 `position` 位武将对应 `all_skill_info` 的槽号（守方倒序，实测口径）。"""
    return position + 1 if side == "attack" else 6 - position


def _pick(ids: list[int], position: int, side: str) -> int | None:
    """`*_hero_type` 的下标：攻方首位是空槽（4 位时后移一位），守方三位倒序。

    守方实测既有 3 位（`前锋,中军,大营`）也有 4 位（尾部多一位）两种长度，
    两种都按 `ids[2-position]` 取；攻方 3 位（没有空槽）时按 `ids[position]`。
    """
    if side == "attack":
        index = position + 1 if len(ids) >= 4 else position
    else:
        index = 2 - position
    return ids[index] if 0 <= index < len(ids) else None


def unit_ids(report: dict, side: str) -> list[int | None]:
    """三将二级兵种 id，顺序同档案（大营/中军/前锋）。"""
    ids = _flat(_side_text(report, "hero_type", side))
    return [_pick(ids, position, side) for position in range(3)]


def unit_advance(report: dict, side: str) -> list[int | None]:
    """三将兵种进阶（0/1），口径同 `unit_ids`。"""
    ids = _flat(_side_text(report, "hero_type_advance", side))
    return [_pick(ids, position, side) for position in range(3)]


def unit_name(unit_id: int | None, hero_id: int | None = None) -> str:
    """二级兵种 id → 名字；未进阶只有弓/步/骑时退回基础兵种名。"""
    if unit_id is None:
        return ""
    named = gamedata.unit(unit_id)
    if named:
        return named
    if unit_id in gamedata.CLASSES:
        return gamedata.CLASSES[unit_id]
    if hero_id:
        known = gamedata.hero(hero_id)
        if known:
            return gamedata.CLASSES.get(known[4], "") if len(known) > 4 else ""
    return ""


def gear_entries(report: dict, side: str) -> list[dict | None]:
    """`{side}_gear_info` → 三将宝物 `{"id","level","code"}`；首条空槽 `0,0,0` 会被去掉。"""
    rows = _grouped(_side_text(report, "gear_info", side))
    # 守方与兵种同序。真实四槽是前锋、中军、大营、空位，旧版样本则在首位留空。
    if len(rows) == 4 and side == "defend" and not _int(rows[3], 0):
        rows = rows[2::-1]
    elif len(rows) == 4 and (_int(rows[0], 0) in (None, 0)):
        rows = rows[1:]
    out: list[dict | None] = []
    for position in range(3):
        if position >= len(rows):
            out.append(None)
            continue
        parts = rows[position]
        treasure_id = _int(parts, 0)
        if not treasure_id:
            out.append(None)  # 没带宝物
            continue
        out.append({
            "id": treasure_id,
            "level": _int(parts, 1) if _int(parts, 1) is not None else 0,
            "code": _int(parts, 2) or 0,
        })
    return out


def advance_rows(report: dict, side: str) -> list[list[int]]:
    """`{side}_advance` → 三行数字（首行 `0,...` 空槽已去掉）。"""
    rows = [[int(piece) for piece in parts if piece.lstrip("-").isdigit()]
            for parts in _grouped(_side_text(report, "advance", side))]
    if len(rows) == 4:
        # 11315842 等战报与截图逐将确认。丢首行会把前锋红度丢掉。
        rows = rows[2::-1] if side == "defend" and not any(rows[3]) else rows[1:]
    return rows


def redness_from_advance(report: dict, side: str, order: str = "direct") -> list[int | None]:
    """协议里的红度三值；`order="reverse"` 用于守方行序待锁的情况。"""
    rows = advance_rows(report, side)
    values: list[int | None] = []
    for position in range(3):
        value = rows[position][0] if position < len(rows) and rows[position] else None
        if value is not None and not (REDNESS_RANGE[0] <= value <= REDNESS_RANGE[1]):
            value = None
        values.append(value)
    if order == "reverse":
        values.reverse()
    return values


def redness_from_troops(level: int | None, troops: int | None) -> int | None:
    """兵力反推：`(兵力 − (等级×100+5000)) / 200` 是 0~5 整数才可信（仅满编成立）。"""
    if not level or not troops:
        return None
    extra = troops - (level * TROOP_PER_LEVEL + TROOP_BASE)
    if extra < 0 or extra % TROOP_PER_REDNESS:
        return None
    value = extra // TROOP_PER_REDNESS
    return value if REDNESS_RANGE[0] <= value <= REDNESS_RANGE[1] else None


def troop_capacity(level: int, redness: int) -> int:
    """满编兵力上限（与引擎 `troopCapacity` 同一公式）。"""
    return level * TROOP_PER_LEVEL + TROOP_BASE + redness * TROOP_PER_REDNESS


# --------------------------------------------------------------------------
# 一整份战报
# --------------------------------------------------------------------------

def heroes(report: dict, side: str, defend_order: str = "direct") -> list[dict]:
    """一侧的三将档案（不含引擎 id；引擎解析在 `profiles`）。

    每个将：
        hero_id / name / level / troops / unit_id / unit
        skills      [{id, name, level}]（槽 1 起，最多 3 个）
        gear        {id, level, code} 或 None
        redness / redness_src       战报 / 兵力 / 假设
        advance     兵种进阶 0/1（None = 没这个字段）
    """
    rows = _grouped(_side_text(report, "all_hero_info", side))
    slots = skill_slots(report)
    units = unit_ids(report, side)
    advances = unit_advance(report, side)
    gears = gear_entries(report, side)
    # 守方行序待锁（PLAN §3.2）；攻方永远是直读
    protocol_red = redness_from_advance(report, side, defend_order if side == "defend" else "direct")

    out = []
    for position, parts in enumerate(rows[:3]):
        hero_id = _int(parts, 0)
        if not hero_id:
            continue
        known = gamedata.hero(hero_id)
        level = _int(parts, 1) or 0
        troops = _int(parts, 2) or 0
        unit_id = units[position] if position < len(units) else None
        protocol_value = protocol_red[position] if position < len(protocol_red) else None
        if protocol_value is not None:
            redness, source = protocol_value, "战报"
        else:
            derived = redness_from_troops(level, troops)
            if derived is not None:
                redness, source = derived, "兵力"
            else:
                redness, source = 3, "假设"
        out.append({
            "hero_id": hero_id,
            "name": known[0] if known else str(hero_id),
            "level": level,
            "troops": troops,
            "remaining": _int(parts, 3),
            "wounded": _int(parts, 4),
            "unit_id": unit_id,
            "unit": unit_name(unit_id, hero_id),
            "skills": list(slots.get(_slot_of(side, position), [])),
            "gear": gears[position] if position < len(gears) else None,
            "redness": redness,
            "redness_src": source,
            "advance": advances[position] if position < len(advances) else None,
        })
    return out


def parse(report: dict, defend_order: str = "direct") -> dict:
    """一份战报 → 我们存进库里的档案（含双方、地块、时间、比分）。"""
    return {
        "battle_id": int(report["battle_id"]),
        "wid": report.get("wid") or 0,
        "wid_name": report.get("wid_name") or "",
        "time": int(report.get("time") or 0),
        "result": report.get("result"),
        "fight_type": report.get("fight_type"),
        "attack_name": report.get("attack_name") or "",
        "attack_union": report.get("attack_union_name") or "",
        "attack_hp": report.get("attack_hp") or 0,
        "defend_name": report.get("defend_name") or "",
        "defend_union": report.get("defend_union_name") or "",
        "defend_hp": report.get("defend_hp") or 0,
        "sides": {
            "attack": heroes(report, "attack", defend_order),
            "defend": heroes(report, "defend", defend_order),
        },
        #: 红度原始证据（每侧三行数字），守方行序待锁时靠它复核
        "advance": {
            "attack": advance_rows(report, "attack"),
            "defend": advance_rows(report, "defend"),
        },
    }


def check_totals(parsed: dict, report: dict) -> list[str]:
    """三将兵力之和 vs `{side}_hp`；对不上就返回提示（不修正）。"""
    problems = []
    for side, _mark in SIDES:
        heroes_list = parsed["sides"][side]
        summed = sum(hero["troops"] for hero in heroes_list)
        stated = report.get(f"{side}_hp")
        if isinstance(stated, int) and stated and heroes_list and summed != stated:
            problems.append(f"{side} 兵力合计 {summed} ≠ {side}_hp {stated}")
    return problems


def found(value, into: list | None = None) -> list[dict]:
    """一份帧体里包着的全部战报（口径同 warroom `reports.found`）。"""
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

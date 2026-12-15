"""加点（自由属性）：默认方向、按武将缓存、模拟时询问、把点数落到队伍上。

口径（2026-12-16 修订，PLAN §4.5 的「加点」一行）：

  · 我方队伍：`slot.add` 自定义（JSON 四值；向导问「全投哪一项」，按当时等级/红度写满预算）。
  · 双方按武将先保留手填点数，模拟时补齐余点。全零和留空都自动加满。
  · 余点优先投给本队该武将的 `pointStat`，未指定时按武将查缓存（`point_fix` 表）；没缓存就取默认方向 ——
    引擎 `DEFAULT_POINT_STAT` 里有的将用它（曹操→谋略、张辽→速度…），其余取四维成长最高的一项。
  · 交互模式逐将问一次，答完立刻缓存；同一武将下次直接默认，不再问。
  · 非交互模式不问：用缓存 → 默认 → 都没有就 0 点，来源标「假设/缺成长」。
  · 预算 = `floor(等级/10) × (女 15 / 男 10) + 红度 × 10`（与引擎 `freePointBudget` 同口径，
    等级/红度取队伍里的原值，不按引擎的 40~50 夹边界重算）。

为什么不自己定「加哪一项」：加点是玩家自己的选择，协议和战报里都没有；
所以默认值只用引擎已有的两份数据（`DEFAULT_POINT_STAT` 预设 + `growth*` 成长值），其余一律标「假设」。
"""

from __future__ import annotations

import copy

from . import profiles

POSITIONS = ("大营", "中军", "前锋")
STATS = ("attack", "defense", "strategy", "speed")
DEFAULT_LEVEL = 40
STAT_NAMES = {"attack": "攻击", "defense": "防御", "strategy": "谋略", "speed": "速度"}
#: 显示用：来源
SOURCE_NAMES = {"指定": "指定", "缓存": "缓存", "本次": "本次", "假设": "假设", "缺成长": "未加"}

_ALIASES = {
    "1": "attack", "攻": "attack", "攻击": "attack", "attack": "attack", "a": "attack",
    "2": "defense", "防": "defense", "防御": "defense", "defense": "defense", "d": "defense",
    "3": "strategy", "谋": "strategy", "谋略": "strategy", "strategy": "strategy", "s": "strategy",
    "4": "speed", "速": "speed", "速度": "speed", "speed": "speed", "v": "speed",
}


# --------------------------------------------------------------------------
# 基础
# --------------------------------------------------------------------------

def _int(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _float(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_stat(text: str) -> str | None:
    """`1` / `攻` / `attack` / `谋略` → 内部键；认不出返回 None。"""
    return _ALIASES.get(str(text).strip().lower())


def stat_name(stat: str | None) -> str:
    return STAT_NAMES.get(stat or "", "自定义")


def budget(hero: dict, level, redness) -> int:
    """自由属性总额（引擎 `freePointBudget` 同口径；没填等级按引擎默认 40）。"""
    lv = _int(level)
    lv = DEFAULT_LEVEL if lv is None or lv <= 0 else lv
    red = max(0, _int(redness) or 0)
    per = 15 if hero.get("female") else 10
    return lv // 10 * per + red * 10


def default_stat(hero: dict) -> tuple[str | None, str]:
    """默认方向 + 依据：**引擎预设优先**，名单外取四维成长最高的一项。

    引擎 `DEFAULT_POINT_STAT` 只有 10 个将（曹操→谋略、张辽→速度…），是人工标过的；
    不在名单里的才按成长值推。成长值相同时按 `attack → defense → strategy → speed` 取第一个。
    """
    preset = hero.get("defaultStat")
    if preset in STATS:
        return preset, "引擎预设"
    growth = hero.get("growth") or {}
    values = {stat: _float(growth.get(stat)) for stat in STATS}
    if all(value is None for value in values.values()):
        return None, "引擎表缺成长值"
    best = STATS[0]
    for stat in STATS[1:]:
        if (values[stat] or 0) > (values[best] or 0):
            best = stat
    return best, "最高成长"


def automatic_stat(hero: dict, cache: dict[str, str]) -> tuple[str | None, str]:
    """编辑器预览、全自动加点和手动余点共用同一方向。"""
    cached = cache.get(hero["id"])
    if cached in STATS:
        return cached, "缓存"
    return default_stat(hero)


def add_summary(add) -> tuple[str | None, int, str]:
    """已有 `add` → `(单一属性|null, 总点数, 展示文本)`。"""
    if not isinstance(add, dict):
        return None, 0, "无效"
    numbers = {stat: _int(add.get(stat)) or 0 for stat in STATS}
    total = sum(numbers.values())
    used = [stat for stat, value in numbers.items() if value]
    if not used:
        return None, 0, "自动加点"
    if len(used) == 1:
        return used[0], total, STAT_NAMES[used[0]]
    return None, total, "自定义"


# --------------------------------------------------------------------------
# 询问
# --------------------------------------------------------------------------

def ask_stat(ask, tell, hero: dict, level, redness, default: str | None,
             basis: str = "", where: str = "") -> str | None:
    """回车选择提示方向，0 表示由模拟时的自动规则分配。"""
    points = budget(hero, level, redness)
    lv = _int(level)
    lv = DEFAULT_LEVEL if lv is None or lv <= 0 else lv
    red = max(0, _int(redness) or 0)
    while True:
        prompt = (f"? {where}{hero.get('name')}（{lv}级{red}红，"
                  f"{points} 点）加哪一项？1攻 2防 3谋 4速 0自动加满")
        if default:
            prompt += f"（回车={STAT_NAMES[default]}·{basis}）"
        prompt += ": "
        raw = ask(prompt).strip()
        if not raw:
            if default:
                return default
            tell("  引擎表里没有成长值，请选 1~4。")
            continue
        if raw == "0":
            return None
        stat = parse_stat(raw)
        if stat:
            return stat
        tell("  输入 1~4（或 攻/防/谋/速），输入 0 自动加满。")


def ask_slot_add(ask, tell, hero: dict, level, redness, where: str = "") -> dict | None:
    """选择方向时写满预算，0 则省略 add，模拟时按最新缓存和预算加满。"""
    default, basis = default_stat(hero)
    stat = ask_stat(ask, tell, hero, level, redness, default, basis, where=where)
    if stat is None:
        return None
    return {stat: budget(hero, level, redness)}


# --------------------------------------------------------------------------
# 落到队伍上
# --------------------------------------------------------------------------

def apply_team(team: dict, tables: profiles.Tables, cache: dict[str, str],
               save=None, ask=None, tell=None, interactive: bool = False,
               label: str = "") -> tuple[dict, list[dict]]:
    """给一支队伍补齐加点，返回 `(新队伍, 每个将的说明)`。

    先保留手填点数，余点按本队设置 → 缓存 → 引擎预设 → 四维成长最高补齐。只有交互模式、且没有手填、指定方向或缓存时
    才问；问完通过 `save(hero_id, stat)` 落缓存。
    """
    out = copy.deepcopy(team)
    infos: list[dict] = []
    for index, slot in enumerate(out.get("slots") or []):
        hero = tables.hero(slot.get("heroId"))
        if not hero:
            infos.append({"slot": POSITIONS[index] if index < 3 else "?", "heroId": slot.get("heroId"),
                          "name": str(slot.get("heroName") or slot.get("heroId") or "?"),
                          "stat": None, "statName": "未知", "points": 0, "source": "缺成长",
                          "basis": "引擎没有这个武将"})
            continue
        level, redness = slot.get("level"), slot.get("redness")
        add = slot.get("add")
        limit = budget(hero, level, redness)
        info = {"slot": POSITIONS[index] if index < 3 else "?", "heroId": hero["id"],
                "name": hero["name"]}
        stat = slot.get("pointStat")
        if stat in STATS:
            source, basis = "队伍指定", ""
        else:
            stat, basis = automatic_stat(hero, cache)
            source = "缓存" if basis == "缓存" else "假设"
        final_stat, used, text = add_summary(add)
        if used:
            if stat and 0 < used < limit:
                # 不能覆盖该项已有的手填值，也不能将自动补入的点数写回原队伍。
                remaining = limit - used
                info.update(autoStat=stat, autoPoints=remaining, manual=add)
                slot["add"] = {**add, stat: (_int(add.get(stat)) or 0) + remaining}
                final_stat, used, text = add_summary(slot["add"])
            else:
                source, basis = "指定", ""
            infos.append(dict(info, stat=final_stat, statName=text, points=used, source=source, basis=basis))
            continue

        if add is None and source == "假设" and interactive and ask:
            choice = ask_stat(ask, tell or (lambda _line: None), hero, level, redness,
                              stat, basis, where=f"{label}{POSITIONS[index]}·")
            if choice:
                stat, source = choice, "本次"
                if save:
                    save(hero["id"], stat)
                cache[hero["id"]] = stat
        if not stat:
            infos.append(dict(info, stat=None, statName="未加点", points=0, source="缺成长", basis=basis))
            continue
        slot["add"] = {stat: limit}
        infos.append(dict(info, stat=stat, statName=STAT_NAMES[stat], points=limit, source=source, basis=basis))
    return out, infos


def line(label: str, infos: list[dict]) -> str | None:
    """一行摘要：`加点 对手 荀彧→谋略(缓存) 司马懿→谋略(假设)`；全是「指定」就不打。"""
    if not infos or all(info["source"] == "指定" for info in infos):
        return None
    parts = []
    for info in infos:
        name = info["statName"]
        if info.get("autoPoints"):
            manual = "、".join(f"{STAT_NAMES[k]}{info['manual'][k]}点" for k in STATS
                              if _int(info["manual"].get(k)))
            name = f"手填{manual}，自动补{STAT_NAMES[info['autoStat']]}{info['autoPoints']}点"
        if info["source"] == "假设":
            name += f"·{info['basis']}"
        parts.append(f"{info['name']}→{name}({SOURCE_NAMES.get(info['source'], info['source'])})")
    return f"  加点 {label} " + " ".join(parts)

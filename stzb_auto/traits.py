"""战报兵种特性（PLAN §9）。只处理已解析的将位，无协议下标。预设独立于原始档案。"""
from __future__ import annotations

import json

from . import teams

SETTING = "hero_trait_presets"
PENDING = "待选择"
PRESET = "武将预设"
OWN = "我的队伍"


def valid(values, pool):
    return (isinstance(values, list) and len(values) <= 2
            and all(isinstance(v, str) and v in pool for v in values)
            and len(set(values)) == len(values))


def pending(team):
    return [s for s in team["slots"] if s.get("traitSource") == PENDING]


def pending_targets(targets):
    """驻守栈内同一武将只询问一次。"""
    return list({slot["heroId"]: slot for target in targets if target.team
                 for slot in pending(target.team)}.values())


def summary(team, tables):
    parts = []
    for slot in team["slots"]:
        source = slot.get("traitSource")
        if not source:
            continue
        name = (tables.hero(slot.get("heroId")) or {}).get("name", "?")
        value = "、".join(slot.get("traits") or []) or ("不带" if source == PRESET else "未指定")
        parts.append(f"{name} {value}（{source}）")
    return "兵种特性 · " + " / ".join(parts)


def _identity(slots):
    return [(s.get("heroId"), s.get("secondaryTroop")) for s in slots]


class TraitBook:
    def __init__(self, db, tables, configured=None, player=None):
        self.db = db
        self.tables = tables
        self.player = player or db.setting("personal_player", "")
        self.configured = configured if configured is not None else teams.load_all()
        self.presets = self._read()

    def _read(self):
        data = json.loads(self.db.setting(SETTING, "{}"))
        if not isinstance(data, dict):
            raise ValueError("本地兵种特性预设格式错误")
        return data

    def save(self, changes):
        """先校验整批再提交。空列表是不带，null 恢复为待选择。"""
        if not isinstance(changes, list) or not changes:
            raise ValueError("请选择武将的兵种特性")
        presets, seen = self._read(), set()
        for item in changes:
            if not isinstance(item, dict) or "traits" not in item:
                raise ValueError("缺少武将的兵种特性")
            hero, troop = item.get("heroId"), item.get("secondaryTroop")
            if not isinstance(hero, str) or not self.tables.hero(hero) or not isinstance(troop, str):
                raise ValueError("请核对武将和兵种")
            pool = self.tables.troop_traits.get(troop)
            values = item["traits"]
            if not pool or (values is not None and not valid(values, pool)):
                raise ValueError(f"{troop} 请选择至多两个不同的本兵种特性")
            if hero in seen:
                raise ValueError("同一武将请只选择一次")
            seen.add(hero)
            if values is None:
                presets.pop(hero, None)
            else:
                presets[hero] = list(values)
        self.db.set_setting(SETTING, json.dumps(presets, ensure_ascii=False))
        self.presets = presets

    def matching_teams(self, slots):
        """本人战报仅匹配同将、同位、同兵种的完整队伍。"""
        if len(slots) != 3:
            return []
        key = _identity(slots)
        return [t for t in self.configured if _identity(t.get("slots", [])) == key]

    def apply(self, team, owner):
        """只写新构造的模拟副本。本人按整队同将同位同兵种匹配，其他玩家按引擎武将 ID。"""
        slots = team["slots"]
        mine = bool(self.player) and owner == self.player
        matches = [t["slots"] for t in self.matching_teams(slots)] if mine else []
        for i, slot in enumerate(slots):
            hero = slot.get("heroId")
            pool = self.tables.troop_traits.get(slot.get("secondaryTroop"))
            if "traits" in slot:
                slot["traitSource"] = "战报"
            elif not pool or not hero:
                slot["traitSource"] = "无可选特性"
            elif mine:
                # 多份同阵容配置若互相矛盾，不按文件顺序随意选取。
                values = [t[i].get("traits", []) for t in matches]
                if (values and values[0] and valid(values[0], pool)
                        and all(valid(v, pool) and set(v) == set(values[0]) for v in values)):
                    slot.update(traits=list(values[0]), traitSource=OWN)
                else:
                    slot["traitSource"] = "本人配置未匹配"
            elif valid(self.presets.get(hero), pool):
                slot.update(traits=list(self.presets[hero]), traitSource=PRESET)
            else:
                slot["traitSource"] = PENDING
        return team

    def archive(self, heroes, name, owner):
        team, notes = teams.from_archive(heroes, self.tables, name)
        self.apply(team, owner)
        notes.append(summary(team, self.tables))
        return team, notes

    def ask_missing(self, team, ask, tell):
        """交互式终端从现有输入队列读取。整队确认后再保存。"""
        changes = []
        for slot in pending(team):
            hero, troop = slot["heroId"], slot["secondaryTroop"]
            name = self.tables.hero(hero)["name"]
            pool = self.tables.troop_traits[troop]
            tell(f"  {name} · {troop} 缺少兵种特性，选择后保存为该武将预设")
            tell("  " + "  ".join(f"{i} {v}" for i, v in enumerate(pool, 1)))
            options = {str(i): v for i, v in enumerate(pool, 1)}
            while True:
                raw = ask("? 输入最多两个序号，空格分隔，0 不带，q 返回: ").strip()
                if raw.lower() == "q":
                    return False
                tokens = raw.split()
                if raw == "0":
                    values = []
                elif 1 <= len(tokens) <= 2 and all(x in options for x in tokens):
                    values = [options[x] for x in tokens]
                else:
                    continue
                if valid(values, pool):
                    break
            changes.append(dict(heroId=hero, secondaryTroop=troop, traits=values))
        if changes:
            self.save(changes)
            for slot in pending(team):
                slot.update(traits=self.presets[slot["heroId"]], traitSource=PRESET)
        return True

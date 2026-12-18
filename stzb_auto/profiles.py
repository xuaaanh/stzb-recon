"""阵容档案的「后半段」：名字桥 + 宝物词条解码 + 缺口登记 + 红度来源统计。

`protocol` 只管把协议翻成人话（武将 id、战法 id、词条编码…）；
这里负责把它们对到**引擎**那一侧（`h24` / `quhu_tunlang` / 宝物 id），对不上的地方如实登记成缺口。

引擎能力来自`state/catalog.json`（`python -m stzb_auto catalog --out state/catalog.json`
导出，内容是引擎自己的武将/战法/兵种/宝物/词条）。文件不在就直接问桥要，宝物和词条的官方快照由 affixes 叠加。
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import affixes, paths
from .vendor import gamedata

#: 游戏兵种代码 → 引擎 `troopType`
TROOP_TYPES = {1: "archer", 2: "infantry", 3: "cavalry"}


# --------------------------------------------------------------------------
# 引擎表
# --------------------------------------------------------------------------

@dataclass
class Tables:
    """引擎侧的全部字典（只读）。"""

    heroes: list[dict]
    skills: list[dict]
    main_skills: list[dict] = field(default_factory=list)
    troops: list[str] = field(default_factory=list)
    treasures: list[dict] = field(default_factory=list)
    affix_groups: dict[int, list[str]] = field(default_factory=dict)
    affixes: dict[str, dict] = field(default_factory=dict)
    troop_traits: dict[str, list[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._hero_by_name: dict[str, list[dict]] = defaultdict(list)
        self._hero_by_id: dict[str, dict] = {}
        for hero in self.heroes:
            self._hero_by_name[str(hero.get("name") or "")].append(hero)
            self._hero_by_id[str(hero.get("id"))] = hero
        self._skill_by_name: dict[str, list[dict]] = defaultdict(list)
        self._skill_by_id: dict[str, dict] = {}
        for skill in list(self.skills) + list(self.main_skills):
            self._skill_by_name[str(skill.get("name") or "")].append(skill)
            self._skill_by_id[str(skill.get("id"))] = skill
        self._treasure_by_id = {int(t["id"]): t for t in self.treasures}
        self._troop_set = set(self.troops)
        self._affix_groups = {int(k): list(v) for k, v in self.affix_groups.items()}

    # ---- 装载 ---------------------------------------------------------

    @classmethod
    def from_dict(cls, data: dict) -> "Tables":
        if data.get("treasures"):
            data = affixes.catalog(data)
        return cls(
            heroes=list(data.get("heroes") or []),
            skills=list(data.get("skills") or []),
            main_skills=list(data.get("mainSkills") or []),
            troops=list(data.get("troops") or []),
            troop_traits=dict(data.get("troopTraits") or {}),
            treasures=list(data.get("treasures") or []),
            affix_groups={int(k): list(v) for k, v in (data.get("affixGroups") or {}).items()},
            affixes={str(k): dict(v) for k, v in (data.get("affixes") or {}).items()},
        )

    @classmethod
    def load(cls, path: Path | None = None) -> "Tables":
        """先读 `state/catalog.json`，没有就现场问桥要（两者内容都由引擎生成）。"""
        target = Path(path or paths.STATE_DIR / "catalog.json")
        if target.is_file():
            data = json.loads(target.read_text(encoding="utf-8"))
            # 旧目录没有典藏等级上限，自动加载时向当前引擎刷新。显式指定的离线表仍可用。
            if path is not None or all("maxLevel" in s for s in data.get("skills", [])):
                return cls.from_dict(data)
        from . import bridge

        return cls.from_dict(bridge.shared().catalog())

    # ---- 武将 ---------------------------------------------------------

    def playable(self, heroes: list[dict]) -> bool:
        """三个将位都要命中五星卡和本地引擎版本，不能仅凭同名通过。"""
        if len(heroes) != 3:
            return False
        for h in heroes:
            card = gamedata.hero(h.get("hero_id"))
            if (not card or card[2] != 5 or card[0] != h.get("name")
                    or not self.resolve_hero(h["hero_id"])["engine"]):
                return False
        return True

    def resolve_hero(self, hero_id: int) -> dict:
        """游戏武将 id → 引擎 heroId。

        游戏表里同一个名字有多个版本（100024 荀彧魏骑 / 100794 荀彧汉步…），引擎里也有同名多将，
        所以**只靠名字不够**。判据按强弱来：

          1. 主战法名 + 名字都对上，且唯一 → 定
          2. 主战法名对不上的，只有在「费用 / 射程 / 兵种」三项全对上时才接受（换皮同名）
          3. 其余一律报歧义，交给 `gaps` 列候选 —— 宁可不算，不拿别的将顶替（PLAN 铁律）

        返回 `{"engine": str|None, "why": str, "candidates": [{"id","name"}]}`。
        """
        known = gamedata.hero(hero_id)
        if not known:
            return {"engine": None, "why": "游戏武将表里没有这个 id", "candidates": []}
        name = known[0]
        # 游戏表省略 XP 前缀。仅接受对应卡号、姓名及自带战法全部一致的版本。
        # 姜维沿用引擎早期的非数字 ID，不能把所有同名卡都归到 XP。
        card_id = int(hero_id)
        xp_id = "xp_jiangwei" if card_id == 100806 else f"h{card_id - 100000}"
        xp = self._hero_by_id.get(xp_id)
        if xp and xp.get("name") == "XP" + name:
            if len(known) > 6 and xp.get("mainSkillName") and xp["mainSkillName"] == gamedata.skill_name(known[6]):
                return {"engine": xp_id, "why": "XP 卡号 + 姓名 + 主战法", "candidates": _brief([xp])}
            return {"engine": None, "why": f"XP{name} 主战法不符", "candidates": _brief([xp])}
        pool = self._hero_by_name.get(name) or []
        if not pool:
            return {"engine": None, "why": f"引擎没有「{name}」", "candidates": []}

        main_name = gamedata.skill_name(known[6]) if len(known) > 6 else None
        cost = known[3] if len(known) > 3 else None
        range_ = known[5] if len(known) > 5 else None
        troop_type = TROOP_TYPES.get(known[4]) if len(known) > 4 else None

        def same_cost(hero: dict) -> bool:
            return cost is not None and abs(float(hero.get("cost") or -1) - float(cost)) < 1e-6

        if main_name:
            hit = [hero for hero in pool if hero.get("mainSkillName") == main_name]
            if len(hit) == 1:
                return {"engine": hit[0]["id"], "why": "同名 + 主战法", "candidates": _brief(pool)}
            if len(hit) > 1:
                narrowed = [hero for hero in hit
                            if same_cost(hero) and hero.get("attackRange") == range_
                            and hero.get("troopType") == troop_type]
                if len(narrowed) == 1:
                    return {"engine": narrowed[0]["id"], "why": "同名 + 主战法 + 费用/射程/兵种",
                            "candidates": _brief(hit)}
                return {"engine": None,
                        "why": f"主战法「{main_name}」对上 {len(hit)} 个同名将，判据不够",
                        "candidates": _brief(hit)}

        full = [hero for hero in pool
                if same_cost(hero) and hero.get("attackRange") == range_
                and hero.get("troopType") == troop_type]
        if len(full) == 1:
            why = "同名 + 费用/射程/兵种" if not main_name else \
                  f"同名 + 费用/射程/兵种（主战法「{main_name}」引擎没有）"
            return {"engine": full[0]["id"], "why": why, "candidates": _brief(pool)}
        if not main_name and len(pool) == 1:
            return {"engine": pool[0]["id"], "why": "名字唯一（游戏表里没有主战法名）",
                    "candidates": _brief(pool)}
        detail = "、".join(f"{hero['id']}（{hero.get('mainSkillName') or '无主战法'}）" for hero in pool)
        return {"engine": None,
                "why": f"同名将判据不足：{detail}；游戏这边主战法「{main_name or '未知'}」",
                "candidates": _brief(pool)}

    # ---- 战法 ---------------------------------------------------------

    def resolve_skill(self, skill_id: int) -> dict:
        """游戏战法 id → 引擎战法 id（只能靠名字；重名战法如实报歧义）。"""
        name = gamedata.skill_name(skill_id)
        if not name:
            return {"engine": None, "why": "游戏战法表里没有这个 id", "candidates": []}
        pool = self._skill_by_name.get(name) or []
        if not pool:
            return {"engine": None, "why": f"引擎没有「{name}」", "candidates": []}
        if len(pool) == 1:
            return {"engine": pool[0]["id"], "why": "名字唯一", "candidates": _brief(pool)}
        return {
            "engine": None,
            "why": f"引擎里「{name}」有 {len(pool)} 个同名战法（{pool[0].get('type')}…），"
                   f"协议里没有可区分的字段",
            "candidates": _brief(pool),
        }

    # ---- 兵种 ---------------------------------------------------------

    def resolve_troop(self, unit_id: int | None, hero_id: int | None = None) -> dict:
        from . import protocol

        name = protocol.unit_name(unit_id, hero_id)
        if not name:
            return {"engine": None, "why": f"兵种 id {unit_id} 不在游戏兵种表", "candidates": []}
        if name in ("弓", "步", "骑"):
            return {"engine": None,
                    "why": f"未进阶，只有基础兵种「{name}」；引擎要二级兵种名",
                    "candidates": []}
        if name not in self._troop_set:
            return {"engine": None, "why": f"引擎没有二级兵种「{name}」", "candidates": []}
        return {"engine": name, "why": "二级兵种", "candidates": []}

    # ---- 按 id 直查（模拟前的校验用，PLAN §4.5）--------------------------

    def hero(self, hero_id) -> dict | None:
        """引擎 heroId（`h24`）→ 武将行；没有返回 None。"""
        return self._hero_by_id.get(str(hero_id)) if hero_id else None

    def skill(self, skill_id) -> dict | None:
        """引擎战法 id（含主战法）→ 战法行；`id@7` 这种变体不是合法输入，按未知处理。"""
        return self._skill_by_id.get(str(skill_id)) if skill_id else None

    def troop(self, name) -> str | None:
        """二级兵种名 → 原样返回；引擎表里没有返回 None。"""
        return name if name in self._troop_set else None

    def affix(self, name) -> dict | None:
        return self.affixes.get(str(name)) if name else None

    # ---- 宝物 ---------------------------------------------------------

    def treasure(self, treasure_id: int) -> dict | None:
        return self._treasure_by_id.get(int(treasure_id))

    def decode_affix(self, code: int | None) -> dict:
        """按完整编码取官方品质档与满级标记，保留原始后缀和实效来源。"""
        if not code:
            return {"affix": None, "note": "无词条（编码 0）"}
        if isinstance(code, str) and code.isascii() and code.isdigit() and len(code) <= 6:
            code = int(code)
        if type(code) is not int:
            return {"affix": None, "note": "词条编码无效"}
        group, rest = divmod(code, 10000)
        index, grade = divmod(rest, 100)
        names = self._affix_groups.get(group)
        if not names:
            note = "内政类词条（12xxxx），不参与战斗" if group == 12 else f"词条组 {group} 不存在"
            return {"affix": None, "note": note}
        if not 1 <= index <= len(names):
            return {"affix": None, "note": f"组 {group} 只有 {len(names)} 条词条，序号 {index} 越界"}
        name = names[index - 1]
        defn = self.affixes.get(name) or {}
        variant = affixes.VARIANTS.get(code)
        if not variant or variant["name"] != name:
            return {"affix": dict(name=name, code=code, group=group, index=index, grade=grade,
                                  suffix=grade, quality=None, advance=None, unit=defn.get("unit"),
                                  value=None, value_in_range=False, mapping="未收录"),
                    "note": f"{name} 编码 {code} 未收录（后缀 {grade:02d}）"}
        affix = dict(variant)
        note = ""
        if group == 12:
            note = "内政类词条，不参与战斗"
        elif not defn.get("supported", True):
            note = f"{name} 已收录，引擎尚未支持"
        elif affix["value"] is None:
            note = f"{name} 编码 {code} 为品质 {affix['quality']} 档，实效待核"
        return {"affix": affix, "note": note}


    # ---- 概览 ---------------------------------------------------------

    def summary(self) -> str:
        return (f"引擎表：{len(self.heroes)} 将 / {len(self.skills) + len(self.main_skills)} 战法 / "
                f"{len(self.troops)} 兵种 / {len(self.treasures)} 宝物 / "
                f"{len(self.affixes)} 词条")


def _brief(rows: list[dict]) -> list[dict]:
    return [{"id": row.get("id"), "name": row.get("name"), "type": row.get("type")} for row in rows]


# --------------------------------------------------------------------------
# 一份档案：入库口径 + 引擎解析
# --------------------------------------------------------------------------

def archive(parsed: dict, tables: Tables) -> dict:
    """`protocol.parse` 的结果 → 入库口径（协议字段 + 词条解码），不含引擎 id。

    引擎 id 一律在**读**的时候解析（`resolve_hero_row`），这样引擎补了新武将/宝物，
    旧库不用重导也不会骗人。
    """
    sides: dict[str, list[dict]] = {}
    for side, heroes in parsed["sides"].items():
        rows = []
        for hero in heroes:
            row = dict(hero)
            gear = None
            if hero.get("gear"):
                gear = dict(hero["gear"])
                treasure = tables.treasure(gear["id"])
                decoded = tables.decode_affix(gear.get("code"))
                gear["affix"] = decoded["affix"]
                gear["note"] = decoded["note"]
                gear["name"] = treasure["name"] if treasure else None
            row["gear"] = gear
            rows.append(row)
        sides[side] = rows
    return {"heroes": sides}


def resolve_hero_row(hero: dict, tables: Tables) -> dict:
    """一个武将档案 → 引擎侧 `{"hero","why","skills","troop","gaps"}`。"""
    gaps = []
    hero_res = tables.resolve_hero(hero["hero_id"])
    if not hero_res["engine"]:
        gaps.append({"kind": "hero", "id": hero["hero_id"], "name": hero["name"],
                     "why": hero_res["why"], "candidates": hero_res["candidates"]})
    skills = []
    for index, skill in enumerate(hero.get("skills") or []):
        res = tables.resolve_skill(skill["id"])
        skills.append(res["engine"])
        if not res["engine"]:
            gaps.append({"kind": "skill", "id": skill["id"], "name": skill["name"],
                         "why": res["why"], "slot": index + 1,
                         "candidates": res["candidates"]})
    gear = hero.get("gear")
    treasure = tables.treasure(gear["id"]) if gear else None
    if gear and (not treasure or not treasure.get("supported", True)):
        gaps.append({"kind": "treasure", "id": gear["id"], "name": gear.get("name"),
                     "why": "本地引擎表缺此宝物或尚未适配特殊效果", "candidates": []})
    troop = tables.resolve_troop(hero.get("unit_id"), hero["hero_id"])
    if not troop["engine"]:
        gaps.append({"kind": "unit", "id": hero.get("unit_id"), "name": hero.get("unit"),
                     "why": troop["why"], "candidates": []})
    return {
        "hero": hero_res["engine"],
        "why": hero_res["why"],
        "skills": skills,
        "troop": troop["engine"],
        "gaps": gaps,
    }


# --------------------------------------------------------------------------
# 缺口 / 红度统计（读库）
# --------------------------------------------------------------------------

def collect_gaps(store, tables: Tables) -> dict:
    """把库里所有档案过一遍，按「缺什么」归类（同一 id 只报一次，带出现次数与样例）。"""
    heroes: dict[int, dict] = {}
    skills: dict[int, dict] = {}
    treasures: dict[int, dict] = {}
    units: dict[int, dict] = {}
    notes: Counter = Counter()

    for row in store.observations():
        for hero in row["heroes"]:
            res = tables.resolve_hero(hero["hero_id"])
            if not res["engine"]:
                item = heroes.setdefault(hero["hero_id"], {
                    "name": hero["name"], "count": 0, "why": res["why"],
                    "candidates": res["candidates"], "sample": [],
                })
                item["count"] += 1
                if len(item["sample"]) < 3:
                    item["sample"].append(f"{row['battle_id']}/{row['side']}")
            for skill in hero.get("skills") or []:
                res = tables.resolve_skill(skill["id"])
                if not res["engine"]:
                    item = skills.setdefault(skill["id"], {
                        "name": skill["name"], "count": 0, "why": res["why"],
                        "candidates": res["candidates"], "sample": [],
                    })
                    item["count"] += 1
                    if len(item["sample"]) < 3:
                        item["sample"].append(f"{row['battle_id']}/{row['side']}")
            gear = hero.get("gear")
            if gear:
                treasure = tables.treasure(gear["id"])
                if not treasure or not treasure.get("supported", True):
                    item = treasures.setdefault(gear["id"], {"name": gear.get("name"), "count": 0, "sample": []})
                    item["count"] += 1
                    if len(item["sample"]) < 3:
                        item["sample"].append(f"{row['battle_id']}/{hero['name']}")
                decoded = tables.decode_affix(gear.get("code"))
                if decoded["note"]:
                    notes[decoded["note"]] += 1
                elif decoded["affix"] and decoded["affix"]["mapping"] == "档表存疑":
                    notes["词条档位表存在重复值，待核实"] += 1
            res = tables.resolve_troop(hero.get("unit_id"), hero["hero_id"])
            if not res["engine"]:
                item = units.setdefault(hero.get("unit_id") or 0, {
                    "name": hero.get("unit") or "", "count": 0, "why": res["why"], "sample": [],
                })
                item["count"] += 1
                if len(item["sample"]) < 3:
                    item["sample"].append(f"{row['battle_id']}/{hero['name']}")
    return {"heroes": heroes, "skills": skills, "treasures": treasures,
            "units": units, "notes": notes}


def redness_stats(store) -> dict:
    """红度三来源分布 + 守方两种行序与兵力反推的吻合率（用于锁行序）。"""
    from . import protocol

    sources: dict[str, Counter] = {"attack": Counter(), "defend": Counter()}
    agree = {"direct": [0, 0], "reverse": [0, 0]}  # [吻合, 可比]
    for row in store.observations():
        for hero in row["heroes"]:
            sources[row["side"]][hero.get("redness_src") or "?"] += 1
        rows = row.get("advance") or []
        if len(rows) != 3:
            continue
        for order in ("direct", "reverse"):
            values = [line[0] if line else None for line in rows]
            if order == "reverse":
                values = list(reversed(values))
            for hero, value in zip(row["heroes"], values):
                derived = protocol.redness_from_troops(hero.get("level"), hero.get("troops"))
                if derived is None or value is None:
                    continue
                agree[order][1] += 1
                if int(value) == derived:
                    agree[order][0] += 1
    return {"sources": sources, "agree": agree}

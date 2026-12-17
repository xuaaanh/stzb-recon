"""本人战报建队、忽略记录与已有队伍同步（PLAN §9、M8）。仅读解析后的档案，无协议下标。"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json

from . import teams, traits, validate
from .vendor import gamedata


def owner(team):
    # 旧版本从本人战报建队时已记录角色名。
    source = team.get("source")
    return team.get("owner") or (source.get("player") if isinstance(source, dict) else None)


def belongs(team, player):
    return not player or not owner(team) or owner(team) == player


def identity(team):
    slots = team.get("slots") or []
    ids = [s.get("heroId") for s in slots if isinstance(s, dict)]
    if len(ids) == 3 and all(isinstance(i, str) and i for i in ids) and len(set(ids)) == 3:
        return ",".join(sorted(ids))
    return None


def multiple_keys(configured):
    counts = Counter(identity(t) for t in configured)
    return {key for key, count in counts.items() if key and count > 1}


def variant(team):
    """多支同三将时逐将比较站位、学习战法。等级和两个学习槽的先后不影响匹配。"""
    return tuple((s["heroId"], tuple(sorted(x.get("id") or "" for x in s.get("skills") or [])))
                 for s in team["slots"])


@dataclass
class Observation:
    player: str
    battle: int
    side: str
    at: int
    heroes: list

    @property
    def version(self):
        return [self.at, self.battle, self.side]

    @property
    def source(self):
        role = "攻方" if self.side == "attack" else "守方"
        return {"battle": self.battle, "side": self.side, "player": self.player,
                "note": f"来自 {self.player} 的战报 {self.battle}（{role}）"}


def merge(team, obs, fresh, tables):
    """按武将带走手填点数、加点方向和兼容特性。缺失、未适配字段不覆盖有效配置。"""
    previous = {s["heroId"]: s for s in team["slots"]}
    slots = []
    for i, (raw, new) in enumerate(zip(obs.heroes, fresh["slots"])):
        slot = previous[new["heroId"]]
        report = validate.Report("")
        validate.check_slot(new, i, tables, report)
        invalid = {issue.kind for issue in report.errors}
        if "skill" not in invalid and not any(w.kind == "skill" for w in report.warnings):
            for field in ("skills", "mainSkillLevel"):
                if field in new:
                    slot[field] = new[field]
        if type(new.get("redness")) is int and 0 <= new["redness"] <= 5:
            slot["redness"] = new["redness"]
        if "treasure" in new and "treasure" not in invalid:
            slot["treasure"] = new["treasure"]
        if "secondaryTroop" in new or raw.get("unit_id") in gamedata.CLASSES:
            troop = new.get("secondaryTroop")
            if troop:
                slot["secondaryTroop"] = troop
            else:
                slot.pop("secondaryTroop", None)
            pool = tables.troop_traits.get(troop, [])
            if traits.valid(new.get("traits"), pool):
                slot["traits"] = new["traits"]
            elif slot.get("traits") and not traits.valid(slot["traits"], pool):
                slot.pop("traits")
        slots.append(slot)
    team.update(slots=slots, source=obs.source, owner=obs.player, reportSync=obs.version)


class PersonalReports:
    def __init__(self, db, tables, player, configured):
        self.db, self.tables, self.player = db, tables, player
        self.setting = "lineup_decisions:" + player
        self.decisions = json.loads(db.setting(self.setting, "{}"))
        self.levels = {}
        self.latest = {}
        self.counts = Counter()
        self.variants = {}
        self.multiple = multiple_keys(configured)
        # 一次可能读到多场。旧队只保留上次同步以来的新记录，按时间正序逐份合并。
        self.updates = defaultdict(list)
        since = {}
        for team in configured:
            key = identity(team)
            if key and team.get("reportSync"):
                cursor = team["reportSync"]
                since[key] = min(since.get(key, cursor), cursor)
        resolved = {}
        for battle, side, at, heroes in db.personal_observations(player):
            ids = []
            for hero in heroes:
                card, level = hero.get("hero_id"), hero.get("level")
                if type(card) is not int:
                    continue
                if card not in resolved:
                    resolved[card] = tables.resolve_hero(card)["engine"]
                if resolved[card]:
                    ids.append(resolved[card])
                    if type(level) is int and 1 <= level <= 50:
                        self.levels.setdefault(resolved[card], level)
            if len(set(ids)) != 3 or not tables.playable(heroes):
                continue
            key = ",".join(sorted(ids))
            self.counts[key] += 1
            obs = Observation(player, battle, side, at, heroes)
            self.latest.setdefault(key, obs)
            match = key
            if key in self.multiple:
                fresh, _ = teams.from_archive(heroes, tables, "", observed_only=True)
                if not all("skills" in s and all(x.get("id") for x in s["skills"]) for s in fresh["slots"]):
                    continue
                match = variant(fresh)
                self.variants.setdefault(match, obs)
            if key in since and obs.version > since[key]:
                self.updates[match].append(obs)

    def update(self, team):
        if not isinstance(team, dict) or not belongs(team, self.player):
            return False
        key = identity(team)
        obs = self.latest.get(key)
        match = key
        if key in self.multiple and obs:
            match = variant(team)
            obs = self.variants.get(match)
            # 不能用其他配置的最近等级，也不能把历史匹配的等级写回刚编辑过的队伍。
            if not obs or obs.version <= team.get("reportSync", []):
                return False
            levels = {s["heroId"]: h["level"] for s, h in zip(team["slots"], obs.heroes)
                      if type(h.get("level")) is int and 1 <= h["level"] <= 50}
        else:
            levels = self.levels
        changed = teams.apply_levels(team, levels)
        if not obs or obs.version <= team.get("reportSync", []):
            return changed
        pending = reversed(self.updates[match]) if team.get("reportSync") else [obs]
        for item in pending:
            if item.version <= team.get("reportSync", []):
                continue
            fresh, _ = teams.from_archive(item.heroes, self.tables, "", observed_only=True)
            merge(team, item, fresh, self.tables)
        return True

    def drafts(self, book, all_teams):
        names = {t["name"].casefold() for t in all_teams}
        drafts = []
        for key, obs in self.latest.items():
            base = "·".join(h["name"] for h in obs.heroes)
            name, number = base, 2
            while name.casefold() in names:
                name = f"{base}（{number}）"
                number += 1
            names.add(name.casefold())
            team, notes = book.archive(obs.heroes, name, self.player)
            teams.apply_levels(team, self.levels)
            for slot in team["slots"]:
                slot.pop("troops", None)
            team["source"] = obs.source
            saved = [t["name"] for t in all_teams if belongs(t, self.player) and identity(t) == key]
            decision = self.decisions.get(key)
            status = ("saved" if saved else "ignored" if decision == "ignore" else
                      "skipped" if decision == obs.version else "pending")
            drafts.append({"team": team, "times": self.counts[key], "lastAt": obs.at,
                           "saved": saved, "status": status, "token": [self.player, key, *obs.version],
                           "notes": notes + validate.validate_team(team, self.tables).lines()})
        return drafts

    def decide(self, token, action):
        key = token[1]
        decisions = self.decisions.copy()
        if action == "restore":
            decisions.pop(key, None)
        elif action == "skip":
            decisions[key] = self.latest[key].version
        elif action == "ignore":
            decisions[key] = "ignore"
        else:
            raise ValueError("请选择不建队、忽略此队或恢复提示")
        self.db.set_setting(self.setting, json.dumps(decisions))
        self.decisions = decisions

"""认队：优先核对玩家、部队号和当次编队，再按兵种查战报（PLAN §9）。

敌方部队包里**没有武将 id / 战法 / 兵力**（`*_heroid_u` 是服务器实例号），所以「这支部队是谁」
先用同一部队的地图战斗事件或详情实例号查战报。没有关联时才回落到兵种索引。

判据的强弱沿用 `vendor/lineups.guess`（与 warroom 同口径，顺序即可信度）：

    1. 人工确认过的（`lineup_fix`：玩家 + 三兵种 → 阵容，一劳永逸）
    2. 这个玩家在这三兵种下只用过一队（比全局统计可靠得多）
    3. 全局同兵种组合唯一
    4. 兵种部分相同或对应多种阵容时，保留未知，不自动拿去测算

新地图仅有弓步骑时，先核对同一部队的旧兵种，再查该玩家基础兵种组合。
第 1 条之外的都只是「推测」，`-v` 里会写明依据与见过几次。
连一个候选都没有时**不编**：返回原因（兵种没进阶 / 库里没有相近阵容），由渲染层标 `[未观测]`。
"""

from __future__ import annotations

from . import slot_history
from .vendor import gamedata, lineups

#: 一次最多给几个候选（第一个是主推断）
LIMIT = 3


def _classes(units_key):
    """实测战报兵种个位为弓步骑。62 也在实抓战报中出现，旧兵种表尚未收录。"""
    parts = units_key.split(",")
    if len(parts) != 3 or not all(n.isdecimal() for n in parts):
        return None
    ids = [int(n) for n in parts]
    if any(n % 10 not in gamedata.CLASSES or
           (n not in lineups.BASE and n != 62 and not gamedata.unit(n)) for n in ids):
        return None
    return tuple(sorted(gamedata.CLASSES[n % 10] for n in ids))


class Library:
    """缓存战报索引和人工确认表，调用 `refresh` 后纳入新战报。"""

    def __init__(self, store):
        self.store = store
        self.refresh()

    def refresh(self) -> "Library":
        self.known, self.by_player, self.by_player_units = self.store.lineup_index()
        self.fixed = self.store.fixed_lineups()
        self.by_player_classes = {}
        for (player, key), lineups_seen in self.by_player_units.items():
            classes = _classes(key)
            if classes:
                self.by_player_classes.setdefault((player, classes), {})[key] = lineups_seen
        return self

    def resolve(self, one, limit: int = LIMIT) -> dict:
        """一支部队 → `{player, units_key, unit_names, candidates, basis, profile, why}`。

        `profile` 是主推断那一队**最近一次**在战报里的完整档案（三将、战法等级、宝物词条、
        红度、兵力都在里面），渲染层直接拿它出单行；没有候选时为 None。
        """
        ids = tuple(one.unit_ids)
        player = one.who
        result = {
            "army_id": one.id,
            "player": player,
            "units_key": one.units_key,
            "unit_names": list(one.units),
            "candidates": [],
            "basis": "",
            "profile": None,
            "why": "",
        }
        slot = one.slot
        live = slot and (slot.user, slot.army) == (one.user, one.id)
        signature = slot_history.signature(one)
        if one.user and one.id and one.name and signature:
            saved = self.store.slot_lineup(one.user, one.id, one.name)
            if saved and one.seen_at and int(saved["verified"]) > int(one.seen_at):
                saved = None
            # 当前直接证据优先。原始日志轮转后，仍可用已存的同一组三将实例。
            if live and (slot.battle or (slot.instances and (
                    (slot.reports or {}).get(one.name) or not saved
                    or saved["instances"] != ",".join(map(str, slot.instances))))):
                return self._resolve_slot(one, result)
            if saved:
                if saved["classes"] != signature or (ids and saved["units"] != one.units_key):
                    result["why"] = "该槽位兵种已变化，等待新战报核对"
                    return result
                if not (live and slot.previous and slot.previous.at > saved["verified"]):
                    return self._linked_profile(one, result, saved["bid"], saved["side"],
                                                "槽位 ID 历史" + saved["source"])
        if not ids and one.units:
            return self._resolve_classes(one, result)
        if len(ids) != 3 or not all(ids):
            result["why"] = "未收到完整三兵种"
            return result
        rows, why = lineups.guess(ids, self.known, player, self.by_player, limit=max(2, limit),
                                  fixed=self.fixed, by_player_units=self.by_player_units)
        if rows and rows[0][2] not in ("已确认", "这人用过", "兵种全对"):
            rows, why = [], "只有部分兵种相符，阵容未知"
        elif len(rows) > 1:
            rows, why = [], "同兵种对应多支队伍，阵容未知"
        if not rows:
            result["why"] = why
            return result
        lineup, _count, _how = rows[0]
        result.update(candidates=rows, basis=_how)
        units = None if _how == "已确认" else one.units_key
        result["profile"] = self._profile(player, lineup, units) or self._profile(None, lineup, units)
        if result["profile"] is None:
            result.update(why="没有匹配的五星队伍", candidates=[], basis="")
        return result

    def _resolve_classes(self, one, result):
        """只取同一玩家、同一基础兵种组合的完整档案。保留二级兵种约束。"""
        if len(one.units) != 3 or "未知" in one.units:
            result["why"] = "未收到完整三兵种"
            return result
        slot = one.slot
        if slot and (slot.user, slot.army) == (one.user, one.id) and (
                slot.battle or slot.instances or slot.previous):
            return self._resolve_slot(one, result)
        groups = self.by_player_classes.get((one.name, tuple(sorted(one.units))))
        if not groups:
            result["why"] = "仅收到基础兵种，该玩家暂无对应战报"
            return result
        if one.prior_units_key and _classes(one.prior_units_key) == tuple(sorted(one.units)):
            key = one.prior_units_key
            basis = "同部队历史兵种推测"
            if key not in groups:
                result["why"] = "同部队历史兵种与现有战报不符，阵容待核对"
                return result
        elif len(groups) == 1:
            key = next(iter(groups))
            basis = "同玩家基础兵种推测"
        else:
            key = None
        if key not in groups or len(groups[key]) != 1:
            result["why"] = "该玩家有多支相同基础兵种的队伍，无法确定阵容"
            return result
        lineup, count = next(iter(groups[key].items()))
        profile = self._profile(one.name, lineup, key)
        if profile:
            result.update(candidates=[(lineup, count, basis)], basis=basis, profile=profile)
        else:
            result["why"] = "没有匹配的五星队伍"
        return result

    def _resolve_slot(self, one, result):
        """只取关联战报的对应一侧，不能用另一支相同基础兵种的队伍顶替。"""
        slot = one.slot
        link = slot.battle
        basis = "部队 ID 关联交战战报"
        if not link and slot.previous:
            link = slot.previous
            basis = "同部队 ID 历史战报推测"
        if not link:
            link = (slot.reports or {}).get(one.name)
            basis = "部队 ID 与三将实例匹配"
        if not link:
            result["why"] = "该部队三将实例暂无匹配战报"
            return result
        return self._linked_profile(one, result, link.bid, link.side, basis, link)

    def _linked_profile(self, one, result, bid, side, basis, link=None):
        report = self.store.report(bid)
        if not report:
            result["why"] = f"部队已关联战报 {bid}，等待战报入库"
            return result
        heroes = report["sides"][side]
        units = sorted(h["unit_id"] for h in heroes if h.get("unit_id"))
        key = ",".join(map(str, units))
        if (not one.name or report[side + "_name"] != one.name
                or (link and (report["time"], report["wid"]) != (link.at, link.wid))
                or not _classes(key) or slot_history.classes(key) != slot_history.signature(one)
                or (one.unit_ids and key != one.units_key)):
            result["why"] = "部队关联战报与当前玩家、时间、地块或阵容不符，待核对"
            return result
        if not self.store.playable(heroes):
            result["why"] = f"部队已关联战报 {bid}，未匹配到可测算的五星阵容"
            return result
        lineup = tuple(sorted(h["name"] for h in heroes))
        profile = dict(battle_id=bid, side=side, player=one.name, at=report["time"], heroes=heroes)
        result.update(candidates=[(lineup, 0, basis)], basis=basis, profile=profile)
        return result

    def _profile(self, player: str | None, lineup: tuple, units=None) -> dict | None:
        row = self.store.newest_lineup("/".join(lineup), player, units)
        if not row:
            return None
        return row


def describe(result: dict) -> str:
    """一行依据：`这人用过（见过 2 次）` / `只有 1/3 个武将进阶过，分辨不出阵容`。"""
    if not result["candidates"]:
        return result["why"] or "没有候选"
    lineup, count, how = result["candidates"][0]
    text = f"{how}（见过 {count} 次）" if count else how
    if len(result["candidates"]) > 1:
        others = "、".join("/".join(row[0]) for row in result["candidates"][1:])
        text += f"；次选 {others}"
    return text

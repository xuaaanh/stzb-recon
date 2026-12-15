"""认队：`(玩家, 三兵种)` → 候选阵容 + 依据。

敌方部队包里**没有武将 id / 战法 / 兵力**（`*_heroid_u` 是服务器实例号），所以「这支部队是谁」
只能拿本地战报库反查：同一玩家、同样三个二级兵种的阵容，以前在战报里长什么样。

判据的强弱沿用 `vendor/lineups.guess`（与 warroom 同口径，顺序即可信度）：

    1. 人工确认过的（`lineup_fix`：玩家 + 三兵种 → 阵容，一劳永逸）
    2. 这个玩家在这三兵种下只用过一队（比全局统计可靠得多）
    3. 全局同兵种组合唯一
    4. 兵种部分相同或对应多种阵容时，保留未知，不自动拿去测算

第 1 条之外的都只是「推测」，`-v` 里会写明依据与见过几次。
连一个候选都没有时**不编**：返回原因（兵种没进阶 / 库里没有相近阵容），由渲染层标 `[未观测]`。
"""

from __future__ import annotations

from .vendor import lineups

#: 一次最多给几个候选（第一个是主推断）
LIMIT = 3


class Library:
    """战报库的三个索引 + 人工确认表；建一次，点击时零查询（`refresh` 后生效）。"""

    def __init__(self, store):
        self.store = store
        self.refresh()

    def refresh(self) -> "Library":
        self.known, self.by_player, self.by_player_units = self.store.lineup_index()
        self.fixed = self.store.fixed_lineups()
        return self

    def resolve(self, one, limit: int = LIMIT) -> dict:
        """一支部队 → `{player, units_key, unit_names, candidates, basis, profile, why}`。

        `profile` 是主推断那一队**最近一次**在战报里的完整档案（三将、战法等级、宝物词条、
        红度、兵力都在里面），渲染层直接拿它出单行；没有候选时为 None。
        """
        ids = tuple(one.unit_ids)
        player = one.who
        rows, why = lineups.guess(ids, self.known, player, self.by_player, limit=max(2,limit),
                                  fixed=self.fixed, by_player_units=self.by_player_units)
        if rows and rows[0][2] != "已确认":
            if len(ids) != 3 or any(not i for i in ids):
                rows, why = [], "未收到完整三兵种"
            elif rows[0][2] not in ("这人用过", "兵种全对"):
                rows, why = [], "只有部分兵种相符，阵容未知"
            elif len(rows) > 1:
                rows, why = [], "同兵种对应多支队伍，阵容未知"
        result = {
            "army_id": one.id,
            "player": player,
            "units_key": one.units_key,
            "unit_names": list(one.units),
            "candidates": rows,
            "basis": rows[0][2] if rows else "",
            "profile": None,
            "why": why,
        }
        if not rows:
            return result
        lineup, _count, _how = rows[0]
        units = None if _how == "已确认" else one.units_key
        result["profile"] = self._profile(player, lineup, units) or self._profile(None, lineup, units)
        if result["profile"] is None:
            result.update(why="没有匹配的五星队伍", candidates=[], basis="")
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

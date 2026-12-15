"""复制自 `stzb-warroom`（solo@211279d，GPL-3.0）——lineups.py。

本项目与 stzb-warroom 互相独立：这是**副本**，改动只发生在这里，原仓库不动。
"""
"""Which team a unit combination is, learned from the battle reports already captured.

Not a cookie: nothing travels back and forth. This is a local index — the reports are the
dictionary, a combination of three unit types is the key, the lineup is the answer.

The key is the **secondary** unit id, not 弓/步/骑. Measured over 91 reports (71 distinct
lineups, 2026-11-21):

    按基础兵种分组      10 组，平均每组 9.4 个阵容   （骑/骑/骑 一组就有 18 个）
    按二级兵种 id 分组   56 组，平均每组 1.8 个阵容

So a team whose units were not advanced cannot be told apart from another of the same three
classes — which is exactly why the original tool calls those "新队伍" and only guesses for
teams whose units were all advanced. Same limit here, and it is a property of the data, not of
the matching.
"""

import hashlib
from collections import Counter
from pathlib import Path

from . import reports

BASE = (1, 2, 3)  # 未进阶的武将只给基础兵种 id，无法区分阵容
CACHE = {}  # folder -> (指纹, 索引): 抓包还在长，指纹变了才重算


def learn(source):
    """({三兵种 id 组合: {阵容: 次数}}, {玩家: {阵容: 次数}}).

    `source` is a local history (store.Store, which keeps everything ever captured) or a probe
    folder (read on the spot, for a capture that has not been imported yet).
    """
    if hasattr(source, "lineup_index"):
        return source.lineup_index()
    folder = source
    mark = _fingerprint(folder)
    held = CACHE.get(str(folder))
    if held and held[0] == mark:
        return held[1]
    by_units, by_player, by_player_units = {}, {}, {}
    for report in reports.read(folder).values():
        for side in ("attack", "defend"):
            lineup = reports.lineup(report, side)
            if len(lineup) != 3:
                continue
            player = report.get(f"{side}_name") or ""
            units = tuple(sorted(unit for unit in reports.unit_ids(report, side) if unit))
            by_units.setdefault(units, Counter())[lineup] += 1
            if player:
                by_player.setdefault(player, Counter())[lineup] += 1
                by_player_units.setdefault((player, key_of(units)), Counter())[lineup] += 1
    CACHE[str(folder)] = (mark, (by_units, by_player, by_player_units))
    return by_units, by_player, by_player_units


def _fingerprint(folder):
    """Cheap stand-in for "did the capture change": the report files' sizes and names."""
    digest = hashlib.sha256()
    for path in sorted(Path(folder).glob("messages/*.jsonl")):
        digest.update(f"{path.name}:{path.stat().st_size};".encode())
    return digest.hexdigest()


def advanced(ids):
    """How many of the three units are advanced (a secondary unit, not just a class)."""
    return sum(1 for unit in ids if unit and unit not in BASE)


def shared(one, other):
    """How many unit ids two combinations have in common."""
    return sum((Counter(one) & Counter(other)).values())


def key_of(ids):
    """The 三兵种 as a stable string, e.g. "3,3,23"."""
    return ",".join(str(unit) for unit in sorted(ids))


def guess(ids, known, player=None, by_player=None, limit=3, fixed=None, by_player_units=None):
    """[(阵容, 次数, 依据)] most likely first, for a three-unit combination.

    Checked in this order, strongest first:

      1. 人工确认过的（fixed）：玩家 + 三兵种 -> 阵容，一劳永逸
      2. 这个玩家在这三兵种下只用过一队（by_player_units）：比全局统计可靠得多
      3. 全局同兵种组合唯一（known）
      4. 兵种部分相同的候选，按次数排
    """
    ids = tuple(ids)
    key = key_of(ids)
    if player:
        confirmed = (fixed or {}).get((player, key))
        if confirmed:
            return [(tuple(confirmed.split("/")), 0, "已确认")], ""
    if player and by_player_units:
        theirs = by_player_units.get((player, key))
        if theirs and len(theirs) == 1:
            lineup, count = next(iter(theirs.items()))
            return [(lineup, count, "这人用过")], ""
        if theirs:
            rows = sorted(((lineup, n, "这人用过") for lineup, n in theirs.items()),
                          key=lambda row: -row[1])
            return rows[:limit], ""
    if advanced(ids) < 3:  # 没进阶的兵种只到「弓/步/骑」，全局看没有区分度
        return [], f"只有 {advanced(ids)}/3 个武将进阶过，分辨不出阵容"
    exact = known.get(tuple(sorted(ids)))
    if exact:
        rows = [(lineup, count, "兵种全对") for lineup, count in exact.items()]
    else:
        scored = []
        for key, lineups in known.items():
            same = shared(ids, key)
            if same >= 2:
                scored += [(lineup, count, f"兵种 {same}/3") for lineup, count in lineups.items()]
        rows = scored
    if not rows:
        return [], "战报库里没有兵种相近的阵容"
    # 本项目修正（211279d 的遗留）：上游把 `mine = (by_player or {}).get(player or "", {})` 那行
    # 删掉了（「这人用过」已经在上面单独成档，这一档不再需要它），却留着下面那句引用，
    # 于是玩家不在库里时走到这里必崩（NameError: mine）。这里按 211279d 文档写明的口径
    # ——「兵种部分相同的候选，按次数排」—— 只保留次数排序。
    rows.sort(key=lambda row: -row[1])
    return rows[:limit], ""


def lines(ids, folder, player=None, limit=3):
    """What to show beside one army: its likely lineups, or why there are none."""
    known, by_player, by_player_units = learn(folder)
    rows, why = guess(ids, known, player, by_player, limit, by_player_units=by_player_units)
    if why:
        return [f"    推断 {why}"]
    out = []
    for index, (lineup, count, how) in enumerate(rows):
        mark = "推断" if index == 0 else "次选"
        out.append(f"    {mark} {' / '.join(lineup)}　（{how}，见过 {count} 次）")
    return out


def summary(folder):
    """A line about what the index was built from."""
    known, by_player = learn(folder)
    lineups = {lineup for group in known.values() for lineup in group}
    return (f"  索引：{len(lineups)} 个阵容，{len(known)} 种兵种组合，"
            f"{len(by_player)} 名玩家")

"""§1.3 的单行格式与 `-v` 展开。

默认就是**一支部队一行**（PLAN §1.3 的模板，逐字段对得上）：

    <栈位>  <大营> <中军> <前锋>  兵力 <总兵力>  红度 <大营>/<中军>/<前锋>

每个将块 = `武将名+等级` `宝物` `战法×3`；宝物写 `宝物名+Lv等级·词条名+数值`，没有写 `—`；
战法等级不是 10 就写成 `名称+等级`，一眼能看出这次算的是不是满级。

约定（都在 PLAN §1.3 里）：

    栈位从 0 起          0 = 栈顶 = 最先接敌
    红度写三个值          读不到写 `?`
    待命/出发/来袭       同样一行，行首用 `-`（这三组没有站内先后），行尾补玩家与到达时间
    缺数据               行尾标 `[本次未回数据·上次见到]` 或 `[未观测]`，不静默补
    `-v`                 只追加细节行，默认那几行一个字都不改

对齐按**东亚宽字符**算（汉字两列），否则中英混排会歪。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from . import resolver as resolver_module
from . import affixes, stack

POSITIONS = ("大营", "中军", "前锋")
#: 没有阵容时的占位（占住三个将块的位置，好让后面的「兵力」列还是齐的）
UNKNOWN = "（阵容未知：{units}）"
#: 行尾标记（PLAN §1.3 的原话）
MARK_STALE = "[本次未回数据·上次见到]"
MARK_UNSEEN = "[未观测]"


# --------------------------------------------------------------------------
# 宽度
# --------------------------------------------------------------------------

def width(text: str) -> int:
    """终端列宽：汉字/全角算 2。"""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in str(text))


def pad(text: str, columns: int) -> str:
    """按列宽右补空格（不够长就原样）。"""
    return str(text) + " " * max(0, columns - width(text))


# --------------------------------------------------------------------------
# 一个将 / 一行
# --------------------------------------------------------------------------

def treasure_cell(gear: dict | None) -> str:
    """`游飘Lv10·筹算3`；有宝物没词条 → `游飘Lv10·—`；没宝物 → `—`。"""
    if not gear:
        return "—"
    name = gear.get("name") or gear.get("id")
    level = gear.get("level")
    piece = f"{name}Lv{level}" if level is not None else str(name)
    affix = gear.get("affix")
    if affix:
        return f"{piece}·{affixes.label(affix)}"
    return f"{piece}·—"


def skill_cell(hero: dict) -> str:
    """`驱虎吞狼/河内世泽/众谋不懈`；等级不是 10 就带等级。"""
    cells = []
    for skill in hero.get("skills") or []:
        level = skill.get("level", 10)
        name = skill.get("name") or skill.get("id")
        cells.append(str(name) if level == 10 else f"{name}{level}")
    return "/".join(cells) or "—"


def hero_cell(hero: dict) -> str:
    """一个将块：`荀彧41 游飘Lv10·筹算3 驱虎吞狼/河内世泽/众谋不懈`。"""
    return f"{hero.get('name') or '?'}{hero.get('level') or '?'} {treasure_cell(hero.get('gear'))} {skill_cell(hero)}"


def hero_detail(hero: dict, position: int) -> str:
    """`-v` 里一个将一行：红度来源、战法等级、宝物编码。"""
    gear = hero.get("gear")
    if gear:
        affix = gear.get("affix")
        code = (f"（组 {affix['group']} 序 {affix['index']} 编码 {gear.get('code')} {affixes.grade_label(affix)}）" if affix
                else f"（编码 {gear.get('code')}，{gear.get('note') or '没解出词条'}）")
        treasure = f"{treasure_cell(gear)}{code}"
    else:
        treasure = "—"
    redness = f"{hero.get('redness')}（{hero.get('redness_src') or '?'}）"
    return (f"{POSITIONS[position]} {hero.get('name')}{hero.get('level')}"
            f"  红度 {redness}  战法 {skill_cell(hero)}  宝物 {treasure}")


@dataclass
class Row:
    """一支部队要打印的那一行（外加 `-v` 的细节）。"""

    label: str
    blocks: list[str] | None
    troops: str
    redness: str
    suffix: str = ""
    detail: list[str] = field(default_factory=list)
    unknown: str = ""


def _army_row(one: stack.Army, result: dict, label: str, suffix: str = "") -> Row:
    if one.slot and one.slot.warning:
        suffix += "  ⚠ " + one.slot.warning
    heroes = (result.get("profile") or {}).get("heroes") or []
    if len(heroes) == 3:
        blocks = [hero_cell(hero) for hero in heroes]
        troops = str(sum(int(hero.get("troops") or 0) for hero in heroes))
        redness = "/".join("?" if hero.get("redness") is None else str(hero.get("redness"))
                           for hero in heroes)
        detail = [
            f"部队 {one.id}  三兵种 {one.units_text or '?'}（id {one.units_key or '?'}）"
            f"  {_state_text(one)}",
            f"阵容 {'/'.join(str(hero.get('name')) for hero in heroes)}"
            f"  依据 {resolver_module.describe(result)}"
            + (f"  档案来自战报 {result['profile']['battle_id']}"
               f"（{_clock(result['profile'].get('at'))}）" if result.get("profile") else ""),
        ]
        detail += [hero_detail(hero, index) for index, hero in enumerate(heroes)]
        return Row(label=label, blocks=blocks, troops=troops, redness=redness,
                   suffix=suffix, detail=detail)

    reason = result.get("why") or "没有候选"
    unknown = UNKNOWN.format(units="/".join(one.unit_slots))
    detail = [
        f"部队 {one.id}  三兵种 {one.units_text or '?'}（id {one.units_key or '?'}）"
        f"  {_state_text(one)}",
        f"未识别阵容：{reason}",
    ]
    return Row(label=label, blocks=None, troops="?", redness="?/?/?",
               suffix=f"  {MARK_UNSEEN}{suffix}", detail=detail, unknown=unknown)


def _state_text(one: stack.Army) -> str:
    """`-v` 里的状态：在路上的写「行军中」，停着的写驻守/停留，后面跟证据来源。"""
    if one.home != one.target:
        state = "行军中"
    elif one.draw_until:
        state = "平局"
    elif one.staying is None:
        state = "状态未知"
    elif one.staying:
        state = "驻守"
    else:
        state = "停留（未驻守）"
    when = ""
    if one.home != one.target and one.arrive:
        when = f"  到达 {_clock(one.arrive)}"
    elif one.order_time:
        when = f"  {one.time_source} {_clock(one.order_time)}"
    if one.stale and one.seen_at:
        when += f"  上次见到 {_clock(one.seen_at)}"
    return f"状态 {state}·{one.state_src}{when}"


def _clock(when) -> str:
    from .watcher import clock

    return clock(when) if isinstance(when, (int, float)) else "--:--:--"


# --------------------------------------------------------------------------
# 一次点击
# --------------------------------------------------------------------------

def header(click, groups: dict[str, list[stack.Army]], stale: bool = False) -> str:
    """`[19:42:10] 点击 (686,378) 战场   测试丨角色甲 · 示例同盟甲   耐久 84/250   驻守栈 深 3`"""
    head = f"[{click.clock}] 点击 ({click.x},{click.y})"
    tile = click.tile or {}
    if tile.get("name"):
        head += f" {tile['name']}"
    parts = []
    owner = " · ".join(part for part in (tile.get("owner"), tile.get("union")) if part)
    if owner:
        parts.append(owner)
    if tile.get("duran") and tile["duran"][1]:
        parts.append(f"耐久 {tile['duran'][0]}/{tile['duran'][1]}")
    if groups.get(stack.GARRISON):
        parts.append(f"驻守栈 深 {len(groups[stack.GARRISON])}")
    if stale:
        parts.append("（本次没回部队数据）")
    return head + "".join(f"   {part}" for part in parts)


def rows_for(groups: dict[str, list[stack.Army]], library: resolver_module.Library,
             stale: bool = False) -> list[tuple[str, list[Row]]]:
    """四组 → [(组名, 行列表)]；驻守栈的行首是栈位，其余三组是 `-`。"""
    blocks: list[tuple[str, list[Row]]] = []
    for index, one in enumerate(groups.get(stack.GARRISON) or []):
        result = library.resolve(one)
        suffix = f"  {MARK_STALE}" if stale or one.stale else ""
        blocks.append((stack.GARRISON, [_army_row(one, result, stack.position(groups[stack.GARRISON], index), suffix)]))
    for name in (stack.DRAW, stack.STANDBY, stack.OUTGOING, stack.INCOMING):
        for one in groups.get(name) or []:
            result = library.resolve(one)
            suffix = f"  ←{one.who}"
            if name == stack.DRAW:
                suffix += f"  {_clock(one.draw_until)} 再战"
            elif one.arrive and name != stack.STANDBY:
                suffix += f"  {_clock(one.arrive)} 到"
            if stale or one.stale:
                suffix += f"  {MARK_STALE}"
            blocks.append((name, [_army_row(one, result, "-", suffix)]))
    # 同一组的多行放在一起，免得组标题重复
    merged: list[tuple[str, list[Row]]] = []
    for name, rows in blocks:
        if merged and merged[-1][0] == name:
            merged[-1][1].extend(rows)
        else:
            merged.append((name, rows))
    return merged


def _emit(rows: list[Row], widths: list[int]) -> list[str]:
    lines = []
    total = sum(widths) + 4  # 三个将块之间的两道间隔
    for row in rows:
        if row.blocks:
            cells = "  ".join(pad(block, widths[index])
                              for index, block in enumerate(row.blocks))
        else:
            cells = pad(row.unknown, total)
        lines.append(f"{row.label}  {cells}  兵力 {row.troops}  红度 {row.redness}{row.suffix}")
    return lines


def prepare(click, store=None) -> tuple[dict[str, list[stack.Army]], bool]:
    """一次点击 → `(四组, 是不是从库里翻出来的)`。

    当次增量优先，同格其他部队保留历史标记。整组回落时额外提示。
    """
    groups = stack.view(click.armies.values(), click.wid, click.last)
    if store is None:
        return groups, False
    rows = store.armies_at(click.wid)
    if not rows:
        return groups, False
    older = [stack.from_row(row) for row in rows if row["army_id"] not in click.armies
             and (row["last_seen"] or 0) <= click.last]
    click.history_ids = {one.id for one in older}
    combined = stack.view([*click.armies.values(), *older], click.wid, click.last)
    return combined, bool(older and not any(groups.values()) and any(combined.values()))


def render(click, groups: dict[str, list[stack.Army]], library: resolver_module.Library,
           verbose: bool = False, stale: bool = False, armies=None) -> list[str]:
    """一次点击的完整输出（默认一行一支部队；`verbose` 只往后追加细节）。"""
    blocks = rows_for(groups, library, stale)
    all_rows = [row for _name, rows in blocks for row in rows]
    widths = [0, 0, 0]
    for row in all_rows:
        if row.blocks:
            for index, block in enumerate(row.blocks):
                widths[index] = max(widths[index], width(block))

    lines = [header(click, groups, stale)]
    if click.observed_count is not None:
        lines.append(f"  当时游戏记录驻守 {click.observed_count} 支，在途 {click.observed_incoming} 支。仅列收到的明细。")
    if not all_rows:
        if click.observed_count is None:
            lines.append("  本次未观测到部队，驻守情况未知。")
        return lines
    for name, rows in blocks:
        if name != stack.GARRISON:
            lines.append(f"{name} {len(rows)} 支（按到达时间）")
        lines += _emit(rows, widths)
        if verbose:
            for row in rows:
                lines += [f"      · {piece}" for piece in row.detail]

    if verbose:
        if click.truncated:
            lines.append("  ! 这一次点击还没结算就又点了，数据可能混在一起")
        if stale:
            lines.append(f"  ! {MARK_STALE}：客户端不重复查询同一块地，这次没回部队数据")
    return lines

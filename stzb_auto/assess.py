"""点击 → 胜率表（M4）：这块地的驻守栈逐支拿去和我方队伍跑蒙特卡罗。

口径来自 PLAN §1.5（点一次出栈，**再按 f 才测算**）与 §4.8（fight 默认战报实际兵力）：

  · 只算**驻守栈**（栈位 0 = 最先接敌，按栈位顺序出表）；待命/出发/来袭不参与。
  · 敌方队伍来自本地战报库：`resolver` 认出阵容 → 该阵容最近一份档案 → `teams.from_archive`。
    认不出、或档案不足三将 → 这一支标 `[不可模拟]` 并写原因，**不猜**。
  · 兵力 `actual`：驻守那队用战报里的实际兵力；我方 JSON 没有战报兵力，按满编并在输出里点名。
  · **串行**（调用方传 `jobs=1`）：按键测算要快，也不额外起 node 进程。

两个出口共用这一份：fight 模式的 `f` 键、`stack --measure` 的离线重放。
这里只读库、不问加点 —— fight 运行中没人应答（加点方向走 `point_fix` 缓存）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import profiles, resolver, sim, stack
from . import traits


@dataclass
class Target:
    """一个可测算的目标：驻守栈里的一支部队，或它的「算不了」原因。"""

    pos: str
    label: str
    team: dict | None
    notes: list[str] = field(default_factory=list)
    error: str = ""


def targets(groups: dict[str, list[stack.Army]], library: resolver.Library,
            tables: profiles.Tables, stale: bool = False, *, book=None) -> list[Target]:
    """驻守栈 → `[(栈位, 队伍)]`；认不出阵容的那支带 `error`，仍然占一个位置。"""
    found: list[Target] = []
    book = book or traits.TraitBook(library.store, tables)
    for index, one in enumerate(groups.get(stack.GARRISON) or []):
        pos = stack.position(groups[stack.GARRISON], index)
        label = f"驻守#{pos} {one.who}"
        result = library.resolve(one)
        profile = result.get("profile") or {}
        if profile.get("battle_id"):
            label += f"·战报{profile['battle_id']}"
        if stale or one.stale:
            label += "（上次见到）"
        heroes = profile.get("heroes") or []
        if len(heroes) != 3:
            why = result.get("why") or resolver.describe(result)
            found.append(Target(pos=pos, label=label, team=None,
                                error=f"阵容未知（三兵种 {one.units_text or '?'}）：{why}"))
            continue
        team, notes = book.archive(heroes, label, one.who)
        found.append(Target(pos=pos, label=label, team=team, notes=notes))
    return found


def lines_for(target: Target, mine: list[dict], options: sim.Options,
              tables: profiles.Tables, store, cache: dict[str, str], tell=None) -> list[str]:
    """一支驻守部队 × 我方全部队伍 → 胜率表（`sim.report_lines` 的格式）。"""
    if not mine:
        return ["  没有我方队伍：fight 里按 t 换队伍，或 python -m stzb_auto team 新建"]
    if target.error:
        return [f"  [不可模拟] {target.label}：{target.error}"]

    entries = sim.prepare_batch(mine, (target.team, target.label, list(target.notes)),
                                options, tables, store, cache, interactive=False,
                                tell=tell or (lambda _line: None))
    payloads = [entry["payload"] for entry in entries if "payload" in entry]
    if not payloads:  # 全被校验拦下：逐条把原因打出来
        lines: list[str] = []
        for entry in entries:
            lines += [line for line in str(entry.get("error") or "").splitlines() if line]
        return lines or ["  [不可模拟] 这支队伍过不了校验"]
    stats = sim.measure(payloads, options.runs, options.seed, options.jobs)
    results = sim.finish_batch(entries, stats, options.seed)
    lines = [f"  注意：{note}" for note in target.notes]
    lines += sim.report_lines(results, options.seed, 1)
    return lines


def run(groups: dict[str, list[stack.Army]], library: resolver.Library, mine: list[dict],
        options: sim.Options, tables: profiles.Tables, store, cache: dict[str, str],
        stale: bool = False, tell=None) -> list[str]:
    """整次点击：每个驻守目标一段表；一支部队都没驻守就直说。"""
    found = targets(groups, library, tables, stale=stale)
    if not found:
        return ["  尚未观测到驻守部队（测算只算驻守栈；待命/出发/来袭不算）"]
    lines: list[str] = []
    for target in found:
        lines.append("")
        lines += lines_for(target, mine, options, tables, store, cache, tell=tell)
    return lines

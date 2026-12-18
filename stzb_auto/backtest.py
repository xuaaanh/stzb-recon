"""个人战报回测。2026-12-13 战报 11316331 的将位列 2/3/4 = 战前、战后、本场伤兵。
只在相同的合格样本上对比。真实双方攻守不交换，胜负以大营存活判定。
"""
from __future__ import annotations

import json
import os
import statistics
from collections import Counter
from pathlib import Path

from . import bridge, paths, profiles, protocol, sim, store, teams, traits
from .vendor import reports


def losses(side):
    if len(side) != 3:
        raise ValueError("非三将阵容")
    total = 0
    for h in side:
        initial, left, hurt = (h.get(k) for k in ("troops", "remaining", "wounded"))
        if (not initial or left is None or hurt is None or min(left, hurt) < 0
                or left + hurt > initial):
            raise ValueError("兵力或伤兵数据不完整")
        total += initial - left - hurt
    return total


def ratio(enemy, own):
    return enemy / own if own else None


def fmt(v):
    return "—" if v is None else f"{v:.2f}"


def analyze(report, player, tables, db, configured, runs, seed, engine):
    side = "attack" if report["attack_name"] == player else "defend"
    other = "defend" if side == "attack" else "attack"
    if protocol.npc_battle(report) or not report.get(other + "_name"):
        raise ValueError("非玩家对战")
    parsed = protocol.parse(report)
    if protocol.npc_battle(report, parsed["sides"]):
        raise ValueError("非玩家对战")
    if protocol.check_totals(parsed, report):
        raise ValueError("战前兵力合计不符")
    sides = profiles.archive(parsed, tables)["heroes"]
    own, enemy = losses(sides[side]), losses(sides[other])
    a, b = sides["attack"], sides["defend"]
    if not all(tables.playable(h) for h in (a, b)):
        raise ValueError("双方未全部匹配本地五星武将库")
    if min(h["level"] for h in a + b) < 40 or max(h["level"] for h in a + b) > 50:
        raise ValueError("等级超出引擎支持范围")
    if not a[0]["remaining"] and not b[0]["remaining"]:
        raise ValueError("双方同时失去大营")
    actual = 1 if not b[0]["remaining"] else -1 if not a[0]["remaining"] else 0
    if {0: -1, 1: 1, 2: 1, 6: 0}.get(report.get("result")) != actual:
        raise ValueError("胜负编码与大营存活不一致或未识别")
    sign = 1 if side == "attack" else -1
    attack, anotes = teams.from_archive(a, tables, "攻方")
    defend, dnotes = teams.from_archive(b, tables, "守方")
    if anotes or dnotes:
        raise ValueError("档案无法完整还原 · " + " ".join(anotes + dnotes))
    book = traits.TraitBook(db, tables, configured, player)
    book.apply(attack, report.get("attack_name"))
    book.apply(defend, report.get("defend_name"))
    slots = (attack if sign == 1 else defend)["slots"]
    same = any(h.get("traitSource") == traits.OWN for h in slots)
    row = sim.prepare_batch([attack], (defend, "守方", []), sim.Options(troops="actual"),
                            tables, db, db.point_fixes())[0]
    if row.get("error"):
        raise ValueError("；".join(s.strip() for s in row["error"].splitlines()
                                 if not s.startswith("[") and not s.strip().startswith("注意")))
    samples = engine.request("backtest", **row["payload"], runs=runs, seed=seed)["samples"]
    results = Counter(trial[0] * sign for trial in samples)
    own_dead = [r[1 if sign == 1 else 2] for r in samples]
    foe_dead = [r[2 if sign == 1 else 1] for r in samples]
    swaps = sorted(y/x for x, y in zip(own_dead, foe_dead) if x)
    return dict(actual=actual*sign, own=own, enemy=enemy, exchange=ratio(enemy, own),
                ownMean=statistics.mean(own_dead), enemyMean=statistics.mean(foe_dead),
                predicted=ratio(sum(foe_dead), sum(own_dead)),
                interval=[swaps[int((len(swaps)-1)*k)] for k in (.05,.95)] if swaps else [],
                team="/".join(h["name"] for h in sides[side]), opponent=parsed[other+"_name"],
                side=side, traits=bool(same), seed=seed,
                win=results[1]/runs, draw=results[0]/runs, loss=results[-1]/runs,
                warnings=row["warnings"]+row["enemy_warnings"],
                traitDetails=[traits.summary(team, tables) for team in (attack, defend)])


def summary(rows):
    if not rows:
        return {}
    n = len(rows)
    return dict(n=n, real=[sum(r["actual"] == k for r in rows) for k in (1, 0, -1)],
                expected=[sum(r[k] for r in rows) for k in ("win", "draw", "loss")],
                actualRatio=ratio(sum(r["enemy"] for r in rows), sum(r["own"] for r in rows)),
                predictedRatio=ratio(sum(r["enemyMean"] for r in rows), sum(r["ownMean"] for r in rows)),
                ownMAE=statistics.mean(abs(r["own"]-r["ownMean"]) for r in rows),
                enemyMAE=statistics.mean(abs(r["enemy"]-r["enemyMean"]) for r in rows))


def run(args):
    if not 1 <= args.runs <= 2000:
        print("每场模拟次数应为 1~2000")
        return 2
    raw = {}
    for folder in args.probe or [paths.PROBE_DIR]:
        raw.update(reports.read(folder))
    tables = profiles.Tables.load()
    configured = teams.load_all()
    valid, skipped = [], []
    with store.Store() as db:
        for bid, report in sorted(raw.items()):
            if args.player not in (report.get("attack_name"),report.get("defend_name")):
                continue
            if args.battle and bid not in args.battle:
                continue
            try:
                data = analyze(report,args.player,tables,db,configured,args.runs,
                               sim.SEED_DEFAULT + bid * 2000,bridge.shared())
            except (ValueError,bridge.BridgeError) as exc:
                skipped.append(dict(id=bid,reason=str(exc)))
                print(f"{bid}  跳过 · {exc}",flush=True)
                continue
            valid.append(dict(id=bid,**data))
            print(f"{bid} {data['team']} 对 {data['opponent']} "
                  f"实战{'负平胜'[data['actual']+1]} · 模拟胜/平/负 "
                  f"{data['win']:.1%}/{data['draw']:.1%}/{data['loss']:.1%} "
                  f"· 交换比 实际 {fmt(data['exchange'])} 模拟 {fmt(data['predicted'])}",flush=True)
    totals = summary(valid)
    print(f"共 {len(valid)+len(skipped)} 份 · 可比 {len(valid)} · 排除 {len(skipped)}")
    if valid:
        print(f"实际胜/平/负 {totals['real']} · 模拟期望场数 {[round(x,2) for x in totals['expected']]}"
              f" · 总交换比 {fmt(totals['actualRatio'])} / {fmt(totals['predictedRatio'])}")
    try:
        level = float(os.getenv("STZB_LEVEL1_RATIO","1"))
    except ValueError:
        level = 1
    setting = f"战法一级系数 {level:g}" if 0 < level < 1 else "战法默认 10 级，典藏 11～15 级按实际等级"
    setting += "（面和心阋依等级） · 战报词条按档表推定"
    data = dict(player=args.player,runs=args.runs,setting=setting,summary=totals,
                rows=valid,skipped=skipped)
    if args.out:
        Path(args.out).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    if args.html:
        from .review import export
        export(data,args.html)
    return 0 if valid else 1

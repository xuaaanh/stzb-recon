"""命令行入口：

    python -m stzb_auto            启动（先问队伍，再问模式）
    python -m stzb_auto doctor     环境体检
    python -m stzb_auto web        本地网页（--replay 目录可离线重放）
    python -m stzb_auto backtest --player 昵称   个人战报回测（按净战损统计）
    python -m stzb_auto ping       引擎桥自检
    python -m stzb_auto catalog    导出武将/战法/兵种/宝物/词条表（给脚本或人工核对用）
    python -m stzb_auto import     把抓包目录里的战报落进本地库（M1）
    python -m stzb_auto show       看库里有哪些战报 / 一份战报的完整档案（M1）
    python -m stzb_auto players    玩家与队伍：本地战报库里见过的（--teams 看明细，--rebuild 重建）（M4.5）
    python -m stzb_auto gaps       缺口清单：缺武将/缺战法/缺宝物/兵种/词条（M1）
    python -m stzb_auto stack      离线重放抓包里的点击，打印驻守栈/待命/出发/来袭（M2）
                                   加 --measure 顺带出胜率表（M4）
    python -m stzb_auto fix        人工确认「玩家 + 三兵种 → 阵容」（认队优先级最高）（M2）
    python -m stzb_auto team       我方队伍：交互式新建 / 列表（M3）
    python -m stzb_auto sim        纯模拟器：选对手 → 校验 → 胜率表（M3）
    python -m stzb_auto point      加点缓存：查看 / 设置 / 删除（按武将）（M3）
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from pathlib import Path

from . import (__version__, affixes, assess, bridge, cli, doctor, paths, points, profiles, protocol,
               render, resolver, sim as sim_module, store,
               teams as teams_module, watcher)


def _cmd_doctor(_args: argparse.Namespace) -> int:
    return doctor.run()


def _cmd_ping(_args: argparse.Namespace) -> int:
    try:
        info = bridge.shared().ping()
    except bridge.BridgeError as exc:
        print(f"✗ {exc}")
        return 1
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def _cmd_catalog(args: argparse.Namespace) -> int:
    try:
        data = bridge.shared().catalog()
    except bridge.BridgeError as exc:
        print(f"✗ {exc}")
        return 1
    if args.out:
        paths.STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
        print(f"已写入 {args.out}（武将 {len(data.get('heroes', []))}、"
              f"战法 {len(data.get('skills', []))}、兵种 {len(data.get('troops', []))}、"
              f"宝物 {len(data.get('treasures', []))}、词条 {len(data.get('affixes', {}))}、词条编码 {len(data.get('affixGrades', {}))}）")
        return 0
    print(json.dumps(data, ensure_ascii=False)[:2000])
    return 0


# --------------------------------------------------------------------------
# M1：战报进库 / 看档案 / 缺口
# --------------------------------------------------------------------------

def _width(text: str) -> int:
    """东亚宽字符按 2 列算，用于对齐（正式的渲染在 M2 的 render.py）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: str, columns: int) -> str:
    return text + " " * max(0, columns - _width(text))


def _tables() -> profiles.Tables:
    return profiles.Tables.load()


def _cmd_import(args: argparse.Namespace) -> int:
    folder = Path(args.probe or paths.PROBE_DIR)
    tables = _tables()
    with store.Store(args.db) as db:
        if args.defend_order:
            db.set_setting(store.SETTING_DEFEND_ORDER, args.defend_order)
        result = db.ingest(folder, tables)
        stats = db.stats()
    print(f"读 {folder}")
    print(f"  {tables.summary()}")
    print(f"  新增战报 {len(result['reports'])} 份｜档案 {result['observations']} 条"
          f"｜跳过重复 {result['skipped']}｜排除 NPC {result['npc']}")
    if result["problems"]:
        print(f"  告警 {len(result['problems'])} 条：")
        for line in result["problems"][:10]:
            print(f"    ! {line}")
    print(f"  库里现在：{stats['reports']} 份战报｜{stats['observations']} 条档案"
          f"｜{stats['players']} 个玩家｜{stats['teams']} 支队伍")
    return 0


def _cmd_players(args: argparse.Namespace) -> int:
    """玩家与队伍（派生表）：`--rebuild` 从战报重建，`--teams` 看队伍明细。"""
    with store.Store(args.db) as db:
        if args.rebuild:
            counts = db.rebuild_teams()
            print(f"  已从 {db.stats()['reports']} 份战报重建：玩家 {counts['players']} 人"
                  f"｜队伍 {counts['teams']} 支")
        players = db.player_rows()
        if not players:
            print("  库里还没有玩家（先 python -m stzb_auto import，或在 fight 里按 b 读同盟战报）")
            return 0 if args.rebuild else 1
        print("  玩家（按最近见到排；队伍 = 库里见过的不同阵容数）")
        print("  " + _pad("玩家", 18) + "  " + _pad("同盟", 14) + "  " + _pad("战报", 4)
              + "  " + _pad("队伍", 4) + "  最近")
        for row in players:
            print(f"  {_pad(row['player'], 18)}  {_pad(row['union_name'] or '—', 14)}  "
                  f"{row['reports']:>4}  {row['teams']:>4}  {_stamp(row['last_seen'])}")
        if args.teams:
            rows = db.team_rows(args.player)
            print("\n  队伍（玩家 · 三兵种 → 阵容）")
            if not rows:
                print("    （没有带完整三将的战报，所以没有队伍；只有摘要的战报只记玩家）")
            for row in rows:
                side = "攻" if row["side"] == "attack" else "守"
                print(f"  {_pad(row['player'], 18)}  {_pad(row['units_key'], 12)}  "
                      f"{row['lineup_key']}  ×{row['times']}  "
                      f"最近 战报{row['battle_id']}（{side}）{_stamp(row['last_at'])}")
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    tables = _tables()
    with store.Store(args.db) as db:
        if args.battle_id:
            data = db.report(int(args.battle_id))
            if not data:
                print(f"  库里没有 {args.battle_id} 这份战报（先 import？）")
                return 1
            for side, heroes in data["sides"].items():
                if not tables.playable(heroes):
                    data["sides"][side] = []
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=1))
                return 0
            _print_report(data, tables, verbose=args.verbose)
            return 0
        rows = db.reports(args.limit)
        stats = db.stats()
    if not rows:
        print("  库里还没有战报（先 python -m stzb_auto import）")
        return 1
    print("  " + _pad("战报 id", 9) + "  " + _pad("时间", 8) + "  " + _pad("地块", 18)
          + "  " + _pad("攻方", 22) + "守方")
    for row in rows:
        x, y = (row["wid"] or 0) // 10000, (row["wid"] or 0) % 10000
        where = f"({x},{y}) {row['wid_name'] or ''}"
        attacker = f"{row['attack_name']}·{row['attack_union'] or '无盟'}"
        defender = f"{row['defend_name']}·{row['defend_union'] or '无盟'}"
        print(f"  {row['battle_id']:>9}  {_clock(row['time']):8}  {_pad(where, 18)}  "
              f"{_pad(attacker, 22)}  {defender}")
    print(f"  （共 {stats['reports']} 份，python -m stzb_auto show <战报 id> 看档案）")
    return 0


def _clock(when: int | None) -> str:
    from datetime import datetime, timedelta, timezone

    if not when:
        return "--:--:--"
    return datetime.fromtimestamp(when, timezone(timedelta(hours=8))).strftime("%H:%M:%S")


def _hero_line(hero: dict, tables: profiles.Tables) -> str:
    """一个将：`荀彧41 重骑兵 游飘Lv10·筹算3 驱虎吞狼/河内世泽/众谋不懈 5红·战报`"""
    gear = hero.get("gear")
    if gear:
        affix = gear.get("affix")
        if affix:
            piece = f"{gear.get('name') or gear['id']}Lv{gear['level']}·{affixes.label(affix)}"
        else:
            piece = f"{gear.get('name') or gear['id']}Lv{gear['level']}·—"
    else:
        piece = "—"
    skills = []
    for skill in hero.get("skills") or []:
        level = skill.get("level", 10)
        skills.append(skill["name"] if level == 10 else f"{skill['name']}{level}")
    res = profiles.resolve_hero_row(hero, tables)
    marks = []
    if not res["hero"]:
        marks.append(f"引擎无此将（{res['why']}）")
    missing = [gap["name"] for gap in res["gaps"] if gap["kind"] == "skill"]
    if missing:
        marks.append("引擎无战法：" + "、".join(missing))
    if gear and not tables.treasure(gear["id"]):
        marks.append("引擎无宝物")
    tail = f"  [{'；'.join(marks)}]" if marks else ""
    return (f"{hero['name']}{hero['level']} {hero['unit'] or '?'} {piece} "
            f"{'/'.join(skills) or '—'} {hero['redness']}红·{hero['redness_src']}{tail}")


def _print_report(data: dict, tables: profiles.Tables, verbose: bool = False) -> None:
    x, y = (data["wid"] or 0) // 10000, (data["wid"] or 0) % 10000
    print(f"  {data['battle_id']}  {_clock(data['time'])}  ({x},{y}) {data['wid_name'] or ''}")
    labels = {"attack": "攻", "defend": "守"}
    for side in ("attack", "defend"):
        heroes = data["sides"][side]
        name = data[f"{side}_name"]
        union = data[f"{side}_union"] or "无盟"
        print(f"    {labels[side]} {name} · {union}   兵力 {data[f'{side}_hp']}")
        for position, hero in enumerate(heroes):
            prefix = protocol.POSITIONS[position] if position < 3 else "?"
            print(f"      {prefix} {_hero_line(hero, tables)}")
            if verbose:
                res = profiles.resolve_hero_row(hero, tables)
                print(f"          引擎 {res['hero'] or '—'}（{res['why']}）"
                      f"｜战法 {res['skills']}｜兵种 {res['troop'] or '—'}"
                      f"｜兵种进阶 {hero.get('advance')}")
                gear = hero.get("gear")
                if gear:
                    affix = gear.get("affix")
                    decoded = (f"组 {affix['group']} 序号 {affix['index']} {affixes.grade_label(affix)}" if affix
                               else "没解出词条")
                    note = f"｜{gear['note']}" if gear.get("note") else ""
                    print(f"          宝物编码 {gear.get('code')} → {decoded}{note}")


def _cmd_gaps(args: argparse.Namespace) -> int:
    tables = _tables()
    with store.Store(args.db) as db:
        stats = db.stats()
        if not stats["observations"]:
            print("  库里还没有档案（先 python -m stzb_auto import）")
            return 1
        gaps = profiles.collect_gaps(db, tables)
        redness = profiles.redness_stats(db) if args.redness else None

    total = (len(gaps["heroes"]) + len(gaps["skills"]) + len(gaps["treasures"]) + len(gaps["units"]))
    print(f"  库：{stats['reports']} 份战报｜{stats['observations']} 条档案"
          f"｜{tables.summary()}")
    print(f"  缺口：武将 {len(gaps['heroes'])} / 战法 {len(gaps['skills'])} / "
          f"宝物 {len(gaps['treasures'])} / 兵种 {len(gaps['units'])}")

    def block(title: str, items: dict, extra=None) -> None:
        if not items:
            return
        print(f"\n  {title}")
        for key, item in sorted(items.items(), key=lambda kv: -kv[1]["count"]):
            label = item.get("name") or "未知"
            if label == str(key):
                label = "未知"
            line = f"    {label}({key})  ×{item['count']}"
            if item.get("why"):
                line += f"  ← {item['why']}"
            if item.get("candidates"):
                line += "  候选：" + "、".join(f"{c['id']}" for c in item["candidates"])
            if item.get("sample"):
                line += f"  例 {'、'.join(item['sample'])}"
            print(line)
            if extra:
                extra(key, item)

    block("缺武将（引擎里没有：无法模拟）", gaps["heroes"])
    block("缺战法（引擎里没有：无法模拟）", gaps["skills"])
    block("兵种定不下来（无法模拟）", gaps["units"])
    block("宝物无法模拟（引擎未支持）" if args.treasures else
          "缺宝物（加 --treasures 看明细）",
          gaps["treasures"] if args.treasures else {})
    if gaps["notes"]:
        print("\n  词条解码备注")
        for note, count in gaps["notes"].most_common():
            print(f"    {note}  ×{count}")
    if args.redness and redness:
        print("\n  红度来源（PLAN §3.2 三来源）")
        for side, label in (("attack", "攻"), ("defend", "守")):
            row = redness["sources"][side]
            total_side = sum(row.values()) or 1
            detail = "、".join(f"{src} {count}（{count * 100 // total_side}%）"
                              for src, count in row.most_common())
            print(f"    {label}  {detail or '—'}")
        print("  守方行序与兵力反推的吻合率（用来锁定行序）")
        for order, label in (("direct", "直读"), ("reverse", "倒序")):
            hit, both = redness["agree"][order]
            rate = f"{hit * 100 // both}%" if both else "—"
            print(f"    {label}  {hit}/{both}  {rate}")
    if total == 0:
        print("\n  ✓ 全部能对上引擎（剩下的只是词条数值口径）")
    return 0


def _cmd_stack(args: argparse.Namespace) -> int:
    """离线重放：把抓包里每一次点击走一遍「累积 → 分组 → 认队 → 单行」，不碰游戏。

    `--measure` 顺带给每次点击的驻守栈出一张胜率表（与 fight 里按 `f` 同一条路，
    M4 的离线验收就走这条）。
    """
    folder = Path(args.probe or paths.PROBE_DIR)
    tables = _tables()
    clicks = 0
    stats = {}
    mine: list[dict] = []
    options = None
    if args.measure:
        mine = ([team for name in args.mine
                 if (team := teams_module.load(name, args.teams_dir))] if args.mine
                else teams_module.load_all(args.teams_dir))
        options = sim_module.Options(db=args.db, teams_dir=args.teams_dir, runs=args.runs,
                                     troops="full", jobs=1)
    with store.Store(args.db) as db:
        result = db.ingest(folder, tables)
        library = resolver.Library(db)
        print(f"读 {folder}（新增战报 {len(result['reports'])} 份｜档案 {result['observations']} 条）")
        print(f"  {tables.summary()}")
        if args.measure and not mine:
            print("  没有我方队伍：--measure 至少要一支（python -m stzb_auto team 新建，"
                  "或用 --mine 指定；队伍目录 --teams-dir）")
        for click in watcher.replay(folder, db=db):
            clicks += 1
            db.put_armies(click.armies.values())
            groups, stale = render.prepare(click, db)
            print()
            for line in render.render(click, groups, library, verbose=args.verbose, stale=stale):
                print(line)
            if args.measure and mine:
                for line in assess.run(groups, library, mine, options, tables, db,
                                       db.point_fixes(), stale=stale):
                    print(line)
        stats = db.stats()
    if not clicks:
        print("\n  这份抓包里没有点击（0x0015 的 [x, y] 请求）")
        return 1
    print(f"\n  共 {clicks} 次点击｜库 {stats['reports']} 战报 / {stats['armies']} 部队")
    return 0


def _cmd_fix(args: argparse.Namespace) -> int:
    """人工确认「这个玩家这三兵种就是这个阵容」，之后认队按它算（优先级最高）。"""
    with store.Store(args.db) as db:
        if args.list or not (args.player and args.units and args.lineup):
            fixed = db.fixed_lineups()
            if not fixed:
                print("  还没有人工确认过的阵容。")
                print("  用法：python -m stzb_auto fix --player 玩家名 --units 11,23,23"
                      " --lineup \"张辽/曹操/诸葛亮\"")
                return 0 if args.list else 2
            print("  已确认的阵容（玩家 + 三兵种 → 阵容）")
            for (player, units), lineup in sorted(fixed.items()):
                print(f"    {player}  {units}  →  {lineup}")
            return 0
        names = [piece.strip() for piece in args.lineup.replace("/", " ").split() if piece.strip()]
        if len(names) != 3:
            print(f"  ✗ 阵容要三个将（大营/中军/前锋），收到 {len(names)} 个：{names}")
            return 2
        units = ",".join(str(piece.strip()) for piece in args.units.split(",") if piece.strip())
        db.set_fix(args.player, units, names)
    print(f"  已确认：{args.player}  {units}  →  {'/'.join(sorted(names))}")
    return 0


def _stamp(when: int | None) -> str:
    from datetime import datetime, timedelta, timezone

    if not when:
        return "—"
    return datetime.fromtimestamp(when, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def _cmd_point(args: argparse.Namespace) -> int:
    """加点缓存：按武将记「默认全加哪一项」，模拟对手时自动用（M3）。"""
    tables = _tables()
    code = 0
    with store.Store(args.db) as db:
        for item in args.set or []:
            token, sep, raw = str(item).partition("=")
            if not sep:
                print(f"  ✗ 「{item}」要写成 武将=属性，例如 荀彧=谋略")
                code = 2
                continue
            hero, why = teams_module.find_hero(tables, token.strip())
            stat = points.parse_stat(raw)
            if not hero:
                print(f"  ✗ {token.strip()}：{why}")
                code = 2
                continue
            if not stat:
                print(f"  ✗ {raw.strip()}：加点只能是 攻/防/谋/速（或 1~4）")
                code = 2
                continue
            db.set_point_fix(hero["id"], stat)
            print(f"  已记下：{hero['name']}({hero['id']}) → {points.STAT_NAMES[stat]}")
        for token in args.remove or []:
            hero, why = teams_module.find_hero(tables, token.strip())
            if not hero:
                print(f"  ✗ {token.strip()}：{why}")
                code = 2
                continue
            if db.remove_point_fix(hero["id"]):
                print(f"  已删除：{hero['name']}({hero['id']})")
            else:
                print(f"  没有缓存：{hero['name']}({hero['id']})")

        rows = db.point_fix_rows()
        if not rows:
            if code == 0:
                print("  加点缓存是空的。模拟对手时问过一次就会记在这里；")
                print('  也可以直接记：python -m stzb_auto point --set "h24=谋略"')
            return code
        print("  加点缓存（按武将；模拟对手时自动用）")
        for row in rows:
            hero = tables.hero(row["hero_id"]) or {}
            name = hero.get("name") or row["hero_id"]
            stat = points.STAT_NAMES.get(row["stat"], row["stat"])
            print(f"    {row['hero_id']:>6} {name}  → {stat}  {_stamp(row['updated_at'])}")
    return code


def _cmd_team(args: argparse.Namespace) -> int:
    """我方队伍：`--list` 看摘要，不带参数进入交互式新建（M3）。"""
    if args.list:
        rows = teams_module.load_all(args.teams_dir)
        folder = Path(args.teams_dir or paths.TEAMS_DIR)
        if not rows:
            print(f"  {folder} 里还没有队伍。新建：python -m stzb_auto team")
            return 0
        print(f"  我方队伍（{folder}）")
        try:
            tables = profiles.Tables.load()
        except bridge.BridgeError:
            tables = None
        for index, team in enumerate(rows, start=1):
            print(f"    {index} {teams_module.describe(team, tables)}")
        return 0
    team = teams_module.wizard(folder=args.teams_dir)
    return 0 if team else 1


def _cmd_sim(args: argparse.Namespace) -> int:
    """纯模拟器：手输 / 挑库里阵容 / 读 JSON 三条路都走这里（M3）。"""
    options = sim_module.Options(
        db=args.db, teams_dir=args.teams_dir, runs=args.runs, seed=args.seed,
        troops=args.troops, jobs=args.jobs, enemy_json=args.enemy_json,
        enemy_battle=args.enemy_battle, enemy_side=args.enemy_side,
        as_json=args.as_json, list_only=args.list_only)
    return sim_module.run(args.mine or [], options)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stzb_auto", description="率土 Auto", add_help=True)
    parser.add_argument("--version", action="version", version=f"stzb-auto {__version__}")
    sub = parser.add_subparsers(dest="command")
    from . import web
    from . import backtest
    audit = sub.add_parser("backtest", help="按原始攻守回测个人战报，扣除可恢复伤兵")
    audit.add_argument("--player", required=True)
    audit.add_argument("--probe", action="append", help="抓包目录，可重复")
    audit.add_argument("--battle", type=int, action="append", help="只比较指定战报，可重复")
    audit.add_argument("--runs", type=int, default=300, choices=None)
    audit.add_argument("--out", help="保存回测明细 JSON")
    audit.add_argument("--html", help="保存可离线打开的个人回测网页")
    audit.set_defaults(func=backtest.run)
    site = sub.add_parser("web", help="本地网页：战场、队伍和模拟")
    site.add_argument("--port", type=int, default=8778)
    site.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    site.add_argument("--replay", type=Path, help="用临时库重放抓包目录，不启动监听")
    site.set_defaults(func=web.run)
    sub.add_parser("doctor", help="环境体检（引擎/tsx/node/dumpcap/库/队伍）").set_defaults(func=_cmd_doctor)
    sub.add_parser("ping", help="引擎桥自检").set_defaults(func=_cmd_ping)
    catalog = sub.add_parser("catalog", help="导出武将/战法/兵种/宝物/词条表")
    catalog.add_argument("--out", help="写到文件（缺省打到屏幕）")
    catalog.set_defaults(func=_cmd_catalog)

    importer = sub.add_parser("import", help="把抓包目录里的战报落进本地库")
    importer.add_argument("--probe", help=f"抓包目录（默认 {paths.PROBE_DIR}）")
    importer.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    importer.add_argument("--defend-order", choices=("direct", "reverse"),
                          help="守方红度行序（默认沿用库里的 settings）")
    importer.set_defaults(func=_cmd_import)

    shower = sub.add_parser("show", help="看战报列表 / 一份战报的档案")
    shower.add_argument("battle_id", nargs="?", help="战报 id（缺省=列表）")
    shower.add_argument("--limit", type=int, default=30, help="列表条数（默认 30）")
    shower.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    shower.add_argument("-v", "--verbose", action="store_true", help="展开：引擎解析与词条编码")
    shower.add_argument("--json", action="store_true", help="原样输出 JSON")
    shower.set_defaults(func=_cmd_show)

    gaps = sub.add_parser("gaps", help="缺口清单：缺武将/战法/宝物/兵种/词条")
    gaps.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    gaps.add_argument("--treasures", action="store_true", help="列出缺的宝物 id")
    gaps.add_argument("--redness", action="store_true", help="红度来源分布与守方行序吻合率")
    gaps.set_defaults(func=_cmd_gaps)

    players = sub.add_parser("players", help="玩家与队伍：本地战报库里见过的（派生表，可重建）")
    players.add_argument("--teams", action="store_true", help="连队伍明细一起打印")
    players.add_argument("--player", help="只看某个玩家的队伍（配 --teams）")
    players.add_argument("--rebuild", action="store_true", help="从现有战报重建这两张表")
    players.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    players.set_defaults(func=_cmd_players)

    stacker = sub.add_parser("stack", help="离线重放抓包里的点击：驻守栈/待命/出发/来袭")
    stacker.add_argument("--probe", help=f"抓包目录（默认 {paths.PROBE_DIR}）")
    stacker.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    stacker.add_argument("-v", "--verbose", action="store_true",
                         help="展开：状态来源、认队依据、每将的红度/战法/宝物")
    stacker.add_argument("--measure", action="store_true",
                         help="同时测算驻守栈 × 我方队伍的胜率（M4；fight 里按 f 的离线版）")
    stacker.add_argument("--mine", action="append", metavar="队伍名",
                         help="--measure 用哪支我方队伍（可多次；缺省=teams/ 里全部）")
    stacker.add_argument("--teams-dir", help=f"队伍目录（默认 {paths.TEAMS_DIR}）")
    stacker.add_argument("--runs", type=int, default=sim_module.RUNS_DEFAULT,
                         help=f"--measure 的场次（默认 {sim_module.RUNS_DEFAULT}）")
    stacker.set_defaults(func=_cmd_stack)

    fixer = sub.add_parser("fix", help="人工确认「玩家 + 三兵种 → 阵容」")
    fixer.add_argument("--player", help="玩家名（与战报里的写法一致）")
    fixer.add_argument("--units", help="三兵种 id，升序逗号分隔，如 11,23,23")
    fixer.add_argument("--lineup", help="三个将，斜杠分隔：张辽/曹操/诸葛亮")
    fixer.add_argument("--list", action="store_true", help="看已确认的")
    fixer.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    fixer.set_defaults(func=_cmd_fix)

    team_cmd = sub.add_parser("team", help="我方队伍：交互式新建 / 列表")
    team_cmd.add_argument("--list", action="store_true", help="只看摘要")
    team_cmd.add_argument("--teams-dir", help=f"队伍目录（默认 {paths.TEAMS_DIR}）")
    team_cmd.set_defaults(func=_cmd_team)

    sim_cmd = sub.add_parser("sim", help="纯模拟器：选对手 → 校验 → 胜率表")
    sim_cmd.add_argument("--mine", action="append", metavar="队伍名",
                         help="我方队伍（可多次；缺省=teams/ 里全部，交互式会让你挑）")
    sim_cmd.add_argument("--enemy-json", help="对手队伍 JSON（或 teams/ 里的队伍名）")
    sim_cmd.add_argument("--enemy-battle", type=int, help="从库里这份战报挑对手")
    sim_cmd.add_argument("--enemy-side", choices=("attack", "defend"), default="attack",
                         help="战报里挑哪一侧当对手（默认 attack）")
    sim_cmd.add_argument("--runs", type=int, default=sim_module.RUNS_DEFAULT,
                         help=f"场次（默认 {sim_module.RUNS_DEFAULT}，{sim_module.RUNS_RANGE[0]}"
                              f"~{sim_module.RUNS_RANGE[1]}）")
    sim_cmd.add_argument("--seed", type=int, default=sim_module.SEED_DEFAULT,
                         help=f"随机种子（默认 {sim_module.SEED_DEFAULT}；同种子同结果）")
    sim_cmd.add_argument("--troops", type=sim_module.checked_troops, help="双方满编（默认 full）或指定每队总兵力（整数，至少 3）")
    sim_cmd.add_argument("--jobs", type=int, default=0,
                         help="并行桥进程数（0=自动，最多 4；同种子结果不变）")
    sim_cmd.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    sim_cmd.add_argument("--teams-dir", help=f"队伍目录（默认 {paths.TEAMS_DIR}）")
    sim_cmd.add_argument("--list", action="store_true", dest="list_only",
                         help="只列队伍与库里的阵容，不测算")
    sim_cmd.add_argument("--json", action="store_true", dest="as_json",
                         help="只输出 JSON（不打印表格）")
    sim_cmd.set_defaults(func=_cmd_sim)

    point_cmd = sub.add_parser("point", help="加点缓存：查看 / 设置 / 删除（按武将）")
    point_cmd.add_argument("--set", nargs="+", metavar="武将=属性",
                           help='记下默认加点，可多组：--set "h24=谋略" "h807=strategy"（重名将用 hXX）')
    point_cmd.add_argument("--remove", nargs="+", metavar="武将",
                           help="删除某个武将的加点缓存")
    point_cmd.add_argument("--list", action="store_true", help="只看缓存（默认行为）")
    point_cmd.add_argument("--db", help=f"库文件（默认 {paths.DB_PATH}）")
    point_cmd.set_defaults(func=_cmd_point)

    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        try:
            return cli.main()
        finally:
            bridge.close_shared()
    try:
        return args.func(args)
    finally:
        bridge.close_shared()


if __name__ == "__main__":
    sys.exit(main())

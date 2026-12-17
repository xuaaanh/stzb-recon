"""fight 模式：抓包 → 在游戏里点地块 → 打印驻守栈 →（按 f）测算这块地。

M2 的展示链路不变：点击驱动（`watcher`）→ 认队（`resolver`）→ 单行输出（`render`）。
M4 在这条链上加「按键测算」：`f` 把当前这块地的**驻守栈**逐支拿去和我方队伍跑蒙特卡罗
（`assess`，兵力按 PLAN §4.8 的 fight 默认 = 双方满编）。

测算**在后台线程里跑**：引擎慢，点击不能等（PLAN §1.5「点击路径永远不等模拟」）。
主线程只负责攒库、显示、收键；算完的结果从队列里取出来打印。后台线程用自己的
SQLite 连接（连接不跨线程），加点只读缓存、不问人。

键：`f` 测算　`b` 立即同步（个人与同盟战报自动同步）　`t` 换队伍　`s` / `m` 切到 sim　`r` 刷新库　`?` 帮助　`q` 退出。
只做三件事：旁听（不发包、不改游戏）、攒库（战报快/慢两条路径）、显示（点击快路径）。
"""

from __future__ import annotations

import queue
import threading
import time

from . import assess, cli, paths, profiles, render, sim, store, traits, watcher
from . import teams as teams_module

HELP = ("  f 测算这块地　b 立即同步（个人与同盟战报自动同步）　t 换队伍　"
        "s/m 切到 sim　r 刷新库　? 帮助　q 退出")


def _load(names: list[str], folder=None) -> list[dict]:
    return [team for name in names if (team := teams_module.load(name, folder))]


def _top_frames(frames, limit: int = 6) -> str:
    """帧统计里最忙的几个消息 id —— 同盟战报没读到时，用它找该盯哪条消息。"""
    if frames is None:
        return ""
    try:
        items = sorted(frames.stats.items(), key=lambda item: -item[1].get("count", 0))[:limit]
    except (AttributeError, RuntimeError):  # 抓包线程正在改这个 dict
        return ""
    return "、".join(f"0x{mid:04X}×{item['count']}" for mid, item in items if item.get("count"))


def read_reports(db, tables, library, frames=None) -> list[str]:
    """`b`：把抓包目录里新写出来的战报读进库（游戏里打开同盟战报后按一下），给出统计与缺口。

    这是 `db.ingest` 的「人话版」：看到几份 / 新入库几份 / 重复几份 / 玩家和队伍各加了几个；
    只读到摘要（缺三将）的战报单独点名 —— 那种能存玩家、存不了队伍，必须能一眼看出来。
    """
    result = db.ingest(paths.PROBE_DIR, tables)
    library.refresh()
    stats = db.stats()
    lines = [
        f"  读战报：新帧 {result['frames']} 条 → 里面 {result['seen']} 份战报"
        f"｜新入库 {len(result['reports'])} 份｜重复 {result['skipped']}"
        f"｜排除 NPC {result['npc']}｜库共 {stats['reports']} 份",
        f"  档案 {stats['observations']} 条｜玩家 {stats['players']} 人（+{result['players']}）"
        f"｜队伍 {stats['teams']} 支（+{result['teams']}）",
    ]
    if result["partial"]:
        ids = "、".join(str(battle) for battle in result["partial"][:5])
        more = f" 等 {len(result['partial'])} 份" if len(result["partial"]) > 5 else ""
        lines.append(f"  只读到摘要（缺三将，存了玩家、没存队伍）：{ids}{more}")
    if result["problems"]:
        lines.append(f"  ! 兵力合计对不上 {len(result['problems'])} 条（照原样存，见 gaps）")
    if not result["frames"]:
        lines.append("  没有新帧：抓包没在写，或这批已经读过了"
                     "（游戏里打开同盟战报后等一两秒再按 b）")
    elif not result["seen"]:
        lines.append("  新帧里没有战报（认的是带 battle_id + attack_name/defend_name 的帧体）")
        tops = _top_frames(frames)
        if tops:
            lines.append(f"  本会话见过的消息 id：{tops}")
    return lines


def measure_worker(found: list[assess.Target], mine: list[dict], options: sim.Options,
                    tables: profiles.Tables, db_path: str, cache: dict[str, str],
                    outbox: queue.Queue) -> None:
    """后台测算：逐支驻守部队出一段表，结果放队列（打印留在主线程，避免和点击输出插花）。"""
    own = None
    try:
        own = store.Store(db_path)
        total = len(found)
        for index, target in enumerate(found, start=1):
            outbox.put(("progress", f"\n  测算中 {index}/{total}：{target.label}"))
            outbox.put(("lines", assess.lines_for(target, mine, options, tables, own, cache)))
        outbox.put(("done", f"  （测算完 {total} 支）"))
    except Exception as exc:  # 桥挂了 / 库出错：一句话报出来，不往点击输出里甩 traceback
        outbox.put(("lines", [f"  ✗ 测算中断：{exc}"]))
        outbox.put(("done", ""))
    finally:
        if own is not None:
            own.close()


def run(team_names: list[str], interface: str | None = None,
        options: sim.Options | None = None, inbox: queue.Queue | None = None,
        ask=None) -> tuple[int, str | None, list[str]]:
    """跑 fight 模式；返回 `(退出码, 下一个模式, 当前队伍名)`。

    `下一个模式` 是 `"sim"`（按了 `s`/`m`）或 `None`（自己退出），由 `cli` 决定还去不去别的模式。
    `inbox` / `ask` 由 `cli` 传入（整个会话共用一个读键线程，见 `cli.keys`）。
    """
    from . import dashboard, listen

    paths.ensure_dirs()
    tables = profiles.Tables.load()
    db = store.Store()
    app = dashboard.Dashboard(db, tables)
    library = app.library
    tracks = app.track
    tracks.load_players(paths.PROBE_DIR)
    mine = _load(team_names)
    opts = options or sim.Options(db=str(db.path), troops="full", jobs=1)

    frames = listen.Frames(paths.PROBE_DIR)
    events = queue.SimpleQueue()
    frames.listeners.append(lambda *item: events.put(item))
    try:
        capture = listen.GameCapture(frames.feed, interface)
        capture.start()
    except (RuntimeError, OSError) as exc:
        frames.close()
        app.close()
        print(f"  ✗ 抓包起不来：{exc}")
        print("    先 python -m stzb_auto doctor 看 dumpcap / Npcap 那一项。")
        print("    没有抓包也能验（离线重放同一份抓包）：python -m stzb_auto stack --measure")
        db.close()
        return 1, None, team_names

    stats = db.stats()
    print()
    print(f"  [抓包] {paths.PROBE_DIR}")
    print(f"  库 {stats['reports']} 战报 / {stats['armies']} 部队｜"
          f"我方队伍 {'、'.join(team_names) if team_names else '（未选，只展示）'}")
    print("  在游戏里点一个地块……")
    print(HELP)
    print()

    inbox = inbox or cli.keys()
    ask = ask or cli.asker(inbox)
    outbox: queue.Queue = queue.Queue()
    worker: threading.Thread | None = None
    last = None            # 最近一次点击（f 测算它）
    last_groups: dict = {}
    last_stale = False
    switching: str | None = None
    harvested = 0.0
    printed = {}

    def update_recommendations():
        app.click, app.groups, app.stale = last, last_groups, last_stale
        app.describe()

    def print_recommendations():
        if not app.tile or tracks.click:
            return
        app.suggestions()
        for row in app.tile["rows"]:
            monte = row.get("monte")
            if row.get("needsTraits") and "record" in row:
                monte = {"error": "缺兵种特性，按 f 测算驻守或切到模拟模式选择预设"}
            if not monte:
                continue
            record = row["record"]
            def score(rows):
                if not rows:
                    return "暂无数据"
                r = rows[0]
                ratio = "我方零损" if r["exchange"] is None and r["enemyDead"] else (
                    "—" if r["exchange"] is None else f'{r["exchange"]:.2f}')
                return (f'{r["mine"]} {r["runs"]}场 {r["win"]}胜/{r["loss"]}负/{r["draw"]}平 '
                        f'胜率{r["winRate"]:.1%} 战损比{ratio}')
            history = score(record["exact"]) if record["exact"] else "暂无该阵容对局"
            text = (f'  {row["player"]} #{row["armyId"]} · {row["group"]} · {row["source"]}'
                    f' ｜ 全库同阵容同站位历史推荐 · {history}'
                    f' ｜ 蒙特卡洛（双方满编） {score(monte.get("rows")) if monte.get("rows") else monte.get("error") or "测算中"}')
            if printed.get(row["armyId"]) != text:
                print(text)
                printed[row["armyId"]] = text

    def start_measure() -> None:
        nonlocal worker
        if worker is not None and worker.is_alive():
            print("  上一次测算还在跑，等它出完再按 f")
            return
        if tracks.click or last is None:
            print("  先在游戏里点一个地块（还没有可测算的目标）")
            return
        if not mine:
            print("  没有我方队伍 —— 按 t 换队伍，或 s 切到 sim 里新建")
            return
        eligible = {k: [u for u in units if app.relation(u)[0] not in ("盟友", "本人")]
                    for k, units in last_groups.items()}
        found = assess.targets(eligible, library, tables, stale=last_stale, book=app.book)
        missing = traits.pending_targets(found)
        if missing:
            if not app.book.ask_missing({"slots": missing}, ask, print):
                return
            app.describe(refresh_all=True)
            found = assess.targets(eligible, library, tables, stale=last_stale, book=app.book)
        if not found:
            print("  尚未观测到驻守部队（测算只算驻守栈；待命/出发/来袭不算）")
            return
        print(f"  测算 {len(found)} 支驻守部队 × 我方 {len(mine)} 队"
              f"（{opts.runs} 场，串行；算完自动打表，期间可以继续点地块）")
        worker = threading.Thread(
            target=measure_worker, daemon=True,
            args=(found, list(mine), opts, tables, str(db.path), db.point_fixes(), outbox))
        worker.start()

    try:
        while True:
            capture.check()
            while not events.empty():
                tracks.feed(*events.get())
            if tracks.persist_pending(db, last):
                last_groups, last_stale = render.prepare(last)
                update_recommendations()
                print(f"  地块增量更新 {watcher.clock(last.last)}")
                print("\n".join(render.render(last, last_groups, library, stale=last_stale)))
            now = time.time()
            for click in tracks.drain(now):
                db.put_armies(click.observations())
                groups, stale = render.prepare(click)
                print()
                print("\n".join(render.render(click, groups, library, stale=stale)))
                last, last_groups, last_stale = click, groups, stale
                printed.clear()
                update_recommendations()
            while not outbox.empty():  # 后台测算的结果（打印只在主线程做）
                kind, payload = outbox.get()
                if kind == "progress":
                    print(payload)
                elif kind == "lines":
                    print("\n".join(payload))
                elif kind == "done" and payload:
                    print(payload)
                    print()
            if now - harvested >= 3:  # 战报慢路径：只入库、不打断点击
                app.ingest()
                harvested = now
            print_recommendations()
            while not inbox.empty():
                key = inbox.get()
                if key in ("q", "quit", "exit"):
                    raise KeyboardInterrupt
                if key == "f":
                    start_measure()
                elif key == "b":
                    for line in read_reports(db, tables, library, frames):
                        print(line)
                    app.report_unions = app.matchups = None
                    update_recommendations()
                elif key == "t":
                    team_names = cli.choose_teams(ask=ask, tell=print)
                    mine = _load(team_names)
                    print(f"  我方队伍 {'、'.join(team_names) if team_names else '（未选，只展示）'}")
                elif key in ("s", "sim", "m"):
                    if worker is not None and worker.is_alive():
                        print("  ! 后台测算还没出完，切过去就看不到这次结果了")
                    switching = "sim"
                    raise KeyboardInterrupt
                elif key == "r":
                    library.refresh()
                    stats = db.stats()
                    print(f"  库已刷新：{stats['reports']} 战报 / {stats['armies']} 部队")
                elif key == "?":
                    print(HELP)
            time.sleep(0.2)
    except RuntimeError as exc:
        print(f"  监听中断，重新选择网卡后再试。{exc}")
        return 1, None, team_names
    except KeyboardInterrupt:
        pass
    finally:
        capture.close()
        frames.close()
        app.close()
        db.ingest(paths.PROBE_DIR, tables)
        stats = db.stats()
        print(f"\n  库：{stats['reports']} 战报 / {stats['armies']} 部队")
        db.close()
    return 0, switching, team_names

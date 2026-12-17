"""sim 模式：纯模拟器（PLAN §1.5 / §4.5 / §4.6 / §4.8；M3）。

三种对手来源（PLAN §1.5 的三条路）：

    1. 手输       —— 按 大营/中军/前锋 现场问，名字对不上当场给候选
    2. 挑库里阵容 —— 从本地战报库「见过的阵容」里选一份最近的档案
    3. 读 JSON    —— 与 `teams/*.json` 同构的队伍文件

兵力口径（PLAN §4.8）：sim 默认**满编**（`等级/红度` → 引擎公式），
`--troops 27000` 按满编比例摊到三将，只有回测沿用战报实际兵力。

校验（PLAN §4.5）：先过 `validate`（缺将/缺战法/缺宝物全量列出），再过桥；
两层都只报错、不修正。同种子同结果；多支队伍时默认并行（每个进程一个桥，最多 4 个）。

交互里按 `m` 可以切到 fight（`run(..., switch=True)` 时返回 `SWITCH_FIGHT`），
fight 的 `s`/`m` 也会切回来 —— 两个模式共用同一份队伍与库（PLAN §1.5）。
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from . import bridge, paths, points, profiles, store as store_module
from . import teams as teams_module
from . import traits, validate
from .render import pad, width

RUNS_DEFAULT = 300
RUNS_RANGE = (1, 2000)
SEED_DEFAULT = 20261127
JOBS_MAX = 4
#: 交互里按 `m` 切到 fight（M4）；`run(..., switch=True)` 时作为返回值而不是退出码
SWITCH_FIGHT = "fight"


@dataclass
class Options:
    """一次 sim 的口径；交互与非交互共用。"""

    db: Path | str | None = None
    teams_dir: Path | str | None = None
    runs: int = RUNS_DEFAULT
    seed: int = SEED_DEFAULT
    #: 默认双方满编。actual 仅供回测内部使用。
    troops: str | None = None
    #: 并行进程数；0 = 自动（队伍数，最多 4）
    jobs: int = 0
    enemy_json: str | None = None
    enemy_battle: int | None = None
    enemy_side: str = "attack"
    as_json: bool = False
    list_only: bool = False
    enemy_troops: str | None = None  # 未单独指定时沿用 troops


# --------------------------------------------------------------------------
# 对手
# --------------------------------------------------------------------------

def _side_label(side: str) -> str:
    return "攻" if side == "attack" else "守"


def enemy_from_report(store, tables: profiles.Tables, battle_id: int,
                      side: str = "attack", *, book=None, opponent=False) -> tuple[dict, str, list[str]] | None:
    """从库里挑一份战报 → 敌方队伍。"""
    data = store.report(int(battle_id))
    if not data:
        return None
    heroes = data["sides"].get(side) or []
    if not tables.playable(heroes):
        return None
    player = data.get(f"{side}_name") or "?"
    label = f"战报{battle_id}·{player}（{_side_label(side)}）"
    book = book or traits.TraitBook(store, tables)
    team, notes = book.archive(heroes, label, None if opponent else player)
    return team, label, notes


def enemy_from_json(path_or_name: str, tables: profiles.Tables) -> tuple[dict, str, list[str]]:
    """读一份队伍 JSON；找不到文件就当成 `teams/` 里的队伍名。"""
    path = Path(path_or_name).expanduser()
    if not path.is_file():
        team = teams_module.load(path_or_name)
        if team is None:
            raise FileNotFoundError(f"没有这个文件，teams/ 里也没有「{path_or_name}」")
        return team, f"队伍 {team.get('name')}", []
    try:
        team = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path} 不是合法 JSON：{exc}") from None
    if not isinstance(team, dict):
        raise ValueError(f"{path} 里应该是一个队伍对象")
    teams_module.refresh_gear(team, tables)
    team.setdefault("name", path.stem)
    return team, f"JSON {path.name}", []


def _ask_enemy(tables: profiles.Tables, store, ask, tell, allow_switch: bool = False, teams_dir=None):
    """交互式选对手；返回 `(队伍, 标签, 说明)`，q 返回 None，m 返回 `SWITCH_FIGHT`。"""
    while True:
        catalog = store.lineup_catalog()
        hint = "；m=切到 fight" if allow_switch else ""
        raw = ask(f"? 对手从哪来（1=手输 2=挑库里的阵容 3=读 JSON；q=返回{hint}）: ").strip().lower()
        if raw in ("q", "quit", "exit"):
            return None
        if raw == "m" and allow_switch:
            return SWITCH_FIGHT
        if raw in ("1", "手输"):
            team = teams_module.ask_team(tables, ask=ask, tell=tell, name="手输对手",
                                         save_it=False, ask_points=False)
            if team is None:
                continue
            return team, "手输对手", []
        if raw in ("2", "库", "库里的阵容"):
            if not catalog:
                tell("  库里还没有战报阵容（先 python -m stzb_auto import）")
                continue
            for index, item in enumerate(catalog, start=1):
                names = "/".join(hero.get("name") or "?" for hero in item["heroes"])
                tell(f"  {index} 战报 {item['battle_id']} · {item['player'] or '?'}"
                     f"（{_side_label(item['side'])}）  {names}  ×{item['count']}")
            pick = ask("? 挑一个（序号；q=返回）: ").strip()
            if pick.lower() in ("q", "quit", "exit"):
                continue
            if not pick.isdigit() or not 1 <= int(pick) <= len(catalog):
                tell("  序号不对。")
                continue
            item = catalog[int(pick) - 1]
            label = f"战报{item['battle_id']}·{item['player'] or '?'}（{_side_label(item['side'])}）"
            book = traits.TraitBook(store, tables, teams_module.load_all(teams_dir))
            team, notes = teams_module.from_archive(item["heroes"], tables, label)
            book.apply(team, item["player"])
            if not book.ask_missing(team, ask, tell):
                continue
            notes.append(traits.summary(team, tables))
            return team, label, notes
        if raw in ("3", "json", "读 json"):
            path = ask("? 队伍 JSON 路径（或 teams/ 里的队伍名；q=返回）: ").strip()
            if path.lower() in ("q", "quit", "exit"):
                continue
            try:
                return enemy_from_json(path, tables)
            except (FileNotFoundError, ValueError) as exc:
                tell(f"  {exc}")
                continue
        tell("  输入 1 / 2 / 3。")


def _enemy(opts: Options, tables: profiles.Tables, store, ask, tell, allow_switch: bool = False):
    if opts.enemy_json:
        return enemy_from_json(opts.enemy_json, tables)
    if opts.enemy_battle is not None:
        found = enemy_from_report(store, tables, opts.enemy_battle, opts.enemy_side,
                                  book=traits.TraitBook(store, tables, teams_module.load_all(opts.teams_dir)))
        if not found:
            tell(f"  库里没有战报 {opts.enemy_battle}（或这一侧没有三将档案）")
            return None
        return found
    return _ask_enemy(tables, store, ask, tell, allow_switch=allow_switch, teams_dir=opts.teams_dir)


# --------------------------------------------------------------------------
# 兵力口径
# --------------------------------------------------------------------------

def checked_troops(value) -> str:
    """模拟界面与命令行共用。每将至少分到 1 兵。"""
    raw = str(value).strip().lower()
    if raw == "full":
        return raw
    if raw.isascii() and raw.isdigit() and int(raw) >= 3:
        return str(int(raw))
    raise ValueError("请选择满编或输入至少 3 兵的整数总兵力")


def _troop_mode(value) -> tuple[str, int | None]:
    if value == "actual":
        return "actual", None
    raw = checked_troops("full" if value is None else value)
    return ("full", None) if raw == "full" else ("total", int(raw))


def _short_troops(info: dict) -> str:
    label = {"full": "满编", "actual": "实际", "total": "总计"}.get(info.get("mode"), "兵力")
    return f"{label} {'/'.join(map(str, info.get('troops') or []))}"


# --------------------------------------------------------------------------
# 测算（可选并行）
# --------------------------------------------------------------------------

def _jobs(jobs: int, count: int) -> int:
    if count <= 1:
        return 1
    wanted = jobs or min(JOBS_MAX, count)
    return max(1, min(int(wanted), JOBS_MAX, count))


def _start_bridge() -> bridge.Bridge | None:
    try:
        one = bridge.Bridge()
        one.start()
        return one
    except bridge.BridgeError:
        return None


def _simulate(payload: dict, runs: int, seed: int, engine: bridge.Bridge) -> dict:
    try:
        return engine.simulate(payload["mine"], payload["enemy"], runs=runs, seed=seed)
    except bridge.BridgeError as exc:
        return {"error": str(exc)}


def measure(payloads: list[dict], runs: int, seed: int, jobs: int = 0,
            progress=None) -> list[dict]:
    """一批 `(我方, 敌方)` 开打；`jobs` > 1 时每个线程一个独立桥。"""
    wanted = _jobs(jobs, len(payloads))
    if wanted <= 1:
        engine = bridge.shared()
        results = []
        for payload in payloads:
            results.append(_simulate(payload, runs, seed, engine))
            if progress:
                progress(len(results), len(payloads))
        return results

    local = threading.local()
    created: list[bridge.Bridge] = []
    lock = threading.Lock()

    def work(payload: dict) -> dict:
        engine = getattr(local, "engine", None)
        if engine is None:
            engine = _start_bridge() or bridge.shared()
            local.engine = engine
            if engine is not bridge.shared():
                with lock:
                    created.append(engine)
        return _simulate(payload, runs, seed, engine)

    try:
        with ThreadPoolExecutor(max_workers=wanted) as pool:
            pending = {pool.submit(work, p): i for i, p in enumerate(payloads)}
            results = [{} for _ in payloads]
            for count, future in enumerate(as_completed(pending), 1):
                results[pending[future]] = future.result()
                if progress:
                    progress(count, len(results))
            return results
    finally:
        for engine in created:
            engine.close()


# --------------------------------------------------------------------------
# 一批结果
# --------------------------------------------------------------------------

def prepare_batch(mine: list[dict], enemy: tuple[dict, str, list[str]],
                  opts: Options, tables: profiles.Tables, store, cache: dict[str, str],
                  interactive: bool = False, ask=input, tell=print) -> list[dict]:
    """校验 / 加点 / 兵力 —— **不碰引擎**：每支我方队伍一条 entry。

    entry 两种形状：`{"mine", "enemy", "error"}`（这支算不了），
    或者带 `payload`（`warnings` / `troops` / `points` 都在里面，`finish_batch` 并进结果）。

    为什么拆开：fight 的按键测算要复用「校验 → 加点 → 兵力」这一段，不想复制第二遍；
    它又跑在后台线程里（自己的 SQLite 连接），所以把这一段与「跑引擎」分成两半，
    两边都按 prepare → measure → finish 拼起来。sim 自己就是 `_run_batch` 一条龙。
    """
    enemy_team, enemy_label, _notes = enemy
    enemy_report = validate.validate_team(enemy_team, tables, label=f"敌方 {enemy_label}")
    if not enemy_report.ok:
        return [{"mine": team.get("name") or "?", "enemy": enemy_label,
                 "error": "\n".join(enemy_report.lines())} for team in mine]

    try:
        mine_mode = _troop_mode(opts.troops)
        enemy_mode = mine_mode if opts.enemy_troops is None else _troop_mode(opts.enemy_troops)
    except ValueError as exc:
        return [{"mine": team.get("name") or "?", "enemy": enemy_label, "error": str(exc)}
                for team in mine]

    entries: list[dict] = []
    valid: list[tuple[dict, dict, str, validate.Report]] = []
    for team in mine:
        name = team.get("name") or "?"
        entry = {"mine": name, "enemy": enemy_label}
        entries.append(entry)
        report = validate.validate_team(team, tables, label=f"我方 {name}")
        if not report.ok:
            entry["error"] = "\n".join(report.lines())
            continue
        valid.append((entry, team, name, report))
    if not valid:
        return entries

    # 对手的加点只问一次（同一批里多支我方队伍共用）；问完即写 point_fix 缓存
    enemy_ready, enemy_points = points.apply_team(
        enemy_team, tables, cache, save=store.set_point_fix, ask=ask, tell=tell,
        interactive=interactive, label=f"对手{enemy_label}·")

    for entry, team, name, report in valid:
        mine_ready, mine_points = points.apply_team(
            team, tables, cache, save=store.set_point_fix,
            interactive=False, label=f"我方{name}·")
        try:
            mine_team, mine_info = teams_module.apply_troops(mine_ready, *mine_mode)
            enemy_final, enemy_info = teams_module.apply_troops(enemy_ready, *enemy_mode)
        except ValueError as exc:
            entry["error"] = str(exc)
            continue
        entry.update({
            "warnings": [issue.text for issue in report.warnings],
            "enemy_warnings": [issue.text for issue in enemy_report.warnings],
            "troops": {"mine": mine_info, "enemy": enemy_info},
            "points": {"mine": mine_points, "enemy": enemy_points},
            "payload": {"mine": mine_team, "enemy": enemy_final},
        })
    return entries


def finish_batch(entries: list[dict], stats: list[dict], seed: int) -> list[dict]:
    """把引擎结果按顺序并进 `prepare_batch` 的 entry；出错的那支单独成一条。"""
    stream = iter(stats)
    results: list[dict] = []
    for entry in entries:
        if "payload" not in entry:
            results.append(entry)
            continue
        one = next(stream)
        if one.get("error"):
            results.append({"mine": entry["mine"], "enemy": entry["enemy"], "error": one["error"]})
            continue
        results.append({**{key: value for key, value in entry.items() if key != "payload"},
                        **one, "seed": seed})
    return results


def _run_batch(mine: list[dict], enemy: tuple[dict, str, list[str]],
               opts: Options, tables: profiles.Tables, store, cache: dict[str, str],
               interactive: bool = False, ask=input, tell=print,
               progress=None) -> list[dict]:
    entries = prepare_batch(mine, enemy, opts, tables, store, cache,
                            interactive=interactive, ask=ask, tell=tell)
    payloads = [entry["payload"] for entry in entries if "payload" in entry]
    if not payloads:
        return entries
    stats = measure(payloads, opts.runs, opts.seed, opts.jobs, progress=progress)
    return finish_batch(entries, stats, opts.seed)


def report_lines(results: list[dict], seed: int, jobs: int = 1) -> list[str]:
    """胜率表：对手一行 + 每支我方队伍一行；错误单独成块。"""
    lines: list[str] = []
    for result in results:
        if result.get("error"):
            lines += result["error"].splitlines()
    valid = [result for result in results if not result.get("error")]
    if not valid:
        return lines

    first = valid[0]
    lines.append(f"  对手 {first['enemy']}   兵力 {_short_troops(first['troops']['enemy'])}")
    enemy_points = points.line("对手", (first.get("points") or {}).get("enemy") or [])
    if enemy_points:
        lines.append(enemy_points)
    header = ["我方队伍", "兵力", "胜率", "胜 / 负 / 平", "兵力优势", "回合"]
    rows = [[
        result["mine"],
        _short_troops(result["troops"]["mine"]),
        f"{result['winRate'] * 100:.1f}%±{result['halfWidth'] * 100:.1f}%",
        f"{result['win']} / {result['loss']} / {result['draw']}",
        f"{result.get('troopAdvantage', 0):.2f}",
        f"{result.get('avgRounds', 0):.2f}",
    ] for result in valid]
    columns = [width(cell) for cell in header]
    for row in rows:
        for index, cell in enumerate(row):
            columns[index] = max(columns[index], width(cell))
    lines.append("  " + "  ".join(pad(cell, columns[index]) for index, cell in enumerate(header)))
    for row in rows:
        lines.append("  " + "  ".join(pad(cell, columns[index]) for index, cell in enumerate(row)))

    for result in valid:
        for note in result.get("warnings") or []:
            lines.append(f"  注意：{result['mine']} {note}")
        text = (result.get("troops") or {}).get("mine", {}).get("text", "")
        if "没有战报兵力" in text:
            lines.append(f"  注意：{result['mine']} {text}")
        mine_points = points.line(result["mine"], (result.get("points") or {}).get("mine") or [])
        if mine_points:
            lines.append(mine_points)
    for note in first.get("enemy_warnings") or []:
        lines.append(f"  注意：对手 {note}")
    enemy_text = (first.get("troops") or {}).get("enemy", {}).get("text", "")
    if "没有战报兵力" in enemy_text:
        lines.append(f"  注意：对手 {enemy_text}")
    if jobs > 1:
        lines.append(f"  并行 {jobs} 个桥进程")
    lines.append(f"  场次 {first.get('runs')} · 种子 {seed}"
                 " · 胜率 = 胜场 ÷ 总场次，平局只计入总场次"
                 " · 兵力 full=满编（引擎公式）/ 数字=按满编比例摊"
                 " · 保留手填加点，余点优先按队伍指定方向，未指定时依次按武将缓存、引擎预设、最高成长分配"
                 " · 引擎口径，仅供参考")
    return lines


# --------------------------------------------------------------------------
# 列表 / 入口
# --------------------------------------------------------------------------

def _print_list(tables: profiles.Tables, store, opts: Options, tell) -> None:
    folder = Path(opts.teams_dir or paths.TEAMS_DIR)
    teams = teams_module.load_all(opts.teams_dir)
    tell(f"  我方队伍（{folder}）")
    if not teams:
        tell("    （空）新建：python -m stzb_auto team")
    for index, team in enumerate(teams, start=1):
        tell(f"    {index} {teams_module.describe(team, tables)}")
    catalog = store.lineup_catalog()
    tell("  库里的阵容（sim 挑对手用）")
    if not catalog:
        tell("    （空）先 python -m stzb_auto import")
    for index, item in enumerate(catalog, start=1):
        names = "/".join(hero.get("name") or "?" for hero in item["heroes"])
        tell(f"    {index} 战报 {item['battle_id']} · {item['player'] or '?'}"
             f"（{_side_label(item['side'])}）  {names}  ×{item['count']}")
    fixes = store.point_fixes()
    if fixes:
        tell("  加点缓存（按武将；模拟对手时自动用）")
        for hero_id, stat in sorted(fixes.items()):
            hero = tables.hero(hero_id) or {}
            tell(f"    {hero.get('name') or hero_id} → {points.STAT_NAMES.get(stat, stat)}")
    tell(f"  {tables.summary()}")


def _mine_teams(team_names: list[str], opts: Options, ask, tell) -> list[dict]:
    if team_names:
        found = []
        for name in team_names:
            team = teams_module.load(name, opts.teams_dir)
            if team:
                found.append(team)
            else:
                tell(f"  没有队伍「{name}」（{Path(opts.teams_dir or paths.TEAMS_DIR)}）")
        return found
    available = teams_module.load_all(opts.teams_dir)
    if not available:
        tell("  还没有我方队伍 —— 模拟器至少要一支。")
        tell("  新建：python -m stzb_auto team（交互式），或把 JSON 放进 teams/。")
        return []
    from . import cli

    names = cli.choose_teams(opts.teams_dir, ask=ask, tell=tell)
    return [team for name in names if (team := teams_module.load(name, opts.teams_dir))]


def run(team_names: list[str] | None = None, options: Options | None = None,
        ask=input, tell=print, switch: bool = False) -> int | str:
    """跑一轮 sim；正常返回退出码。

    `switch=True`（只有 `cli` 启动器会这么传）时，交互里按 `m` 不退出、返回 `SWITCH_FIGHT`，
    由启动器切到 fight 模式 —— 两个模式共用同一份队伍与库（PLAN §1.5）。
    """
    opts = options or Options()
    if not RUNS_RANGE[0] <= opts.runs <= RUNS_RANGE[1]:
        tell(f"  场次要 {RUNS_RANGE[0]}~{RUNS_RANGE[1]}（收到 {opts.runs}）")
        return 2
    if opts.as_json and not (opts.enemy_json or opts.enemy_battle is not None):
        tell("  --json 要配 --enemy-json 或 --enemy-battle（否则就得现场选对手）")
        return 2
    tables = profiles.Tables.load()
    store = store_module.Store(opts.db)
    cache = store.point_fixes()
    interactive = not (opts.enemy_json or opts.enemy_battle is not None or opts.as_json)
    try:
        if opts.list_only:
            _print_list(tables, store, opts, tell)
            return 0
        mine = (teams_module.load_all(opts.teams_dir) if not interactive and not team_names
                else _mine_teams(team_names or [], opts, ask, tell))
        if not mine:
            return 2
        if not opts.as_json:
            tell(f"  {tables.summary()}")
        while True:
            enemy = _enemy(opts, tables, store, ask, tell, allow_switch=switch)
            if enemy is SWITCH_FIGHT:
                return SWITCH_FIGHT
            if enemy is None:
                return 2 if not interactive else 0
            if not opts.as_json:
                for note in enemy[2]:
                    tell(f"  注意：{note}")
            progress = (lambda done, total: tell(f"  测算中 {done}/{total}…")) if interactive else None
            results = _run_batch(mine, enemy, opts, tables, store, cache,
                                 interactive=interactive, ask=ask, tell=tell,
                                 progress=progress)
            if opts.as_json:
                print(json.dumps({"seed": opts.seed, "runs": opts.runs, "results": results, "notes": enemy[2]},
                                 ensure_ascii=False, indent=1))
                return 0
            lines = report_lines(results, opts.seed, _jobs(opts.jobs, len(mine)))
            tell("")
            for line in lines:
                tell(line)
            tell("")
            if not interactive:
                return 0
            hint = "，m=切到 fight" if switch else ""
            again = ask(f"? 再来一次？（回车=是{hint}，q=退出）: ").strip().lower()
            if again == "m" and switch:
                return SWITCH_FIGHT
            if again in ("q", "quit", "exit"):
                return 0
    finally:
        store.close()

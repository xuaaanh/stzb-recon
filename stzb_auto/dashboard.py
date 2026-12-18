"""本机网页业务（PLAN §1、§4.4、M8）。主循环收帧写库，工作线程仅做模拟。"""
from __future__ import annotations

import queue
from dataclasses import dataclass
from functools import lru_cache
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import affixes, recommend, assess, bridge, listen, paths, points, profiles, render, resolver, sim, stack, teams, team_sync, traits, validate, watcher
from .listen import GameCapture as Capture

AUTO_RUNS = 100


def checked_runs(value):
    if type(value) is not int or not 1 <= value <= 2000:
        raise ValueError("场次应为 1 至 2000 的整数")
    return value


@lru_cache(maxsize=2048)
def search_key(name):
    from pypinyin import lazy_pinyin
    syllables = lazy_pinyin(name, errors="ignore")
    if name.endswith("乐进"):
        syllables[-2] = "yue"
    if name.endswith("刘禅"):
        syllables[-1] = "shan"
    return " ".join((name, "".join(syllables), "".join(part[0] for part in syllables))).lower()


def check_team(team, tables):
    if not isinstance(team, dict):
        raise ValueError("请选择三名武将")
    report = validate.validate_team(team, tables)
    if not report.ok:
        raise ValueError("\n".join(report.lines()))
    for pos, slot in zip(teams.POSITIONS, team["slots"]):
        if "add" in slot:
            add = slot["add"]
            budget = points.budget(tables.hero(slot["heroId"]), slot.get("level"), slot.get("redness"))
            if (not isinstance(add, dict) or not set(add).issubset(points.STATS)
                    or any(type(x) is not int or x < 0 for x in add.values()) or sum(add.values()) > budget):
                raise ValueError(f"{pos} 加点应为非负整数，合计不能超过 {budget}")
    return report.lines()


def save_team(team, original, tables):
    warnings = check_team(team, tables)
    name = str(team.get("name", "")).strip()
    if (not name or len(name) > 64 or name.endswith(".") or Path(name).is_reserved()
            or any(ch in '<>:"/\\|?*' or ord(ch) < 32 for ch in name)):
        raise ValueError("请使用有效的 Windows 文件名作为队名，最多 64 字")
    path = paths.TEAMS_DIR / f"{name}.json"
    if path.is_symlink() or path.resolve().parent != paths.TEAMS_DIR.resolve():
        raise ValueError("队伍只能保存在 teams 目录")
    if path.exists() and original != name:
        raise ValueError("队名已存在。请改名，或从队伍列表进入编辑。")
    for slot in team["slots"]:
        slot.pop("traitSource", None)
        slot.pop("troops", None)  # 我方独立于战报身份
    team["name"] = name
    teams.save(team)
    return {"warnings": warnings, "name": name}


def field_stats(payload, runs, seed, defending, engine=None):
    """与个人战报使用同一种攻守和净损口径，始终转换为我方视角。"""
    mine, enemy = payload["mine"], payload["enemy"]
    if defending:
        mine, enemy = enemy, mine
    try:
        engine = engine or bridge.shared()
        trials = []
        for offset in range(0, runs, 100):
            trials.extend(engine.request("backtest", mine=mine, enemy=enemy,
                                         runs=min(runs-offset, 100), seed=seed+offset)["samples"])
    except bridge.BridgeError as exc:
        return {"error":str(exc)}
    sign = -1 if defending else 1
    win = sum(r[0] == sign for r in trials)
    loss = sum(r[0] == -sign for r in trials)
    rate = win/runs
    own = sum(r[2 if defending else 1] for r in trials)
    foe = sum(r[1 if defending else 2] for r in trials)
    return dict(runs=runs, winRate=rate, win=win, loss=loss, draw=runs-win-loss,
                halfWidth=1.96*(rate*(1-rate)/runs)**.5, ownDead=own/runs, enemyDead=foe/runs,
                exchange=foe/own if own else None, avgRounds=sum(r[3] for r in trials)/runs,
                troopAdvantage=sign*sum(r[4] for r in trials)/runs)


def calculate(batches, opts, defending=None, *, progress=None):
    out = []
    completed = 0

    def report(count, total):
        if progress is not None:
            progress.put(completed + count)

    for label, notes, entries in batches:
        payloads = [e["payload"] for e in entries if "payload" in e]
        if defending is not None:
            stats = []
            for p in payloads:
                stats.append(field_stats(p, opts.runs, opts.seed, defending))
                report(len(stats), len(payloads))
        else:
            stats = sim.measure(payloads, opts.runs, opts.seed, opts.jobs, progress=report) if payloads else []
        completed += len(payloads)
        rows = sim.finish_batch(entries, stats, opts.seed)
        out.append({"label": label, "notes": notes, "rows": rows,
                    "details": sim.report_lines(rows, opts.seed, opts.jobs)})
    return out


def auto_rank(entries, opts, defending, *, engine=None, progress=None):
    rows, errors = [], []
    for entry in entries:
        result = (field_stats(entry["payload"], opts.runs, opts.seed, defending, engine)
                  if "payload" in entry else entry)
        if "error" in result:
            errors.append(entry["mine"] + " · " + result["error"])
        else:
            rows.append(dict(result, mine=entry["mine"]))
        if progress:
            progress.put({"done": len(rows)+len(errors), "total": len(entries),
                          "rows": recommend.rank(rows), "error": "\n".join(errors)})
    return {"rows": recommend.rank(rows), "error": "\n".join(errors)}


@dataclass
class TileBlock:
    tile: dict
    groups: dict
    matches: dict
    click: watcher.Click
    stale: bool


class Dashboard:
    def __init__(self, db, tables=None, replay=None):
        self.db = db
        self.tables = tables or profiles.Tables.load()
        db.refresh_xp_index(self.tables)
        self.library = resolver.Library(db)
        self.events = queue.SimpleQueue()
        self.track = watcher.Watcher(live_map=not replay)
        self.frames = self.capture = self.click = None
        self.groups = {}
        self.stale = False
        self.tile = None
        self.blocks: dict[int, TileBlock] = {}
        self.revision = 0
        self.stats_at = float("-inf")
        self.last_read = 0
        self.problem = ""
        self.capture_missing = []
        self.simulation_only = not replay and db.setting("simulation_only") == "1"
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.auto_engine = bridge.Bridge(timeout=45)
        self.progress = queue.SimpleQueue()
        self.partial = None
        self.future = None
        self.job_progress = queue.SimpleQueue()
        self.job = {}
        self.history = []
        self.report_unions = None
        self.player = db.setting("personal_player", "")
        try:
            self.auto_runs = checked_runs(int(db.setting("auto_runs", str(AUTO_RUNS))))
        except (TypeError, ValueError):
            self.auto_runs = AUTO_RUNS
        self.matchups = None
        self.mine = self.current_teams()
        self.book = traits.TraitBook(db, self.tables, self.mine, self.player)
        self.trait_revision = 0
        self.auto = None
        self.cache = {}
        self.replay = replay
        self.levels = {}
        self.level_errors = []
        self.personal = None
        self.team_revision = 0
        if replay:
            self.db.ingest(replay, self.tables)
            self.library.refresh()
            for click in watcher.replay(replay, db=db, tracker=self.track):
                self.present(click)
                self.history.append((self.tile, self.groups, self.stale, click))
        self.sync_levels()

    def current_teams(self):
        return [t for t in teams.load_all() if team_sync.belongs(t, self.player)]

    def sync_levels(self):
        """启动、切换角色及战报入库后，同步本人等级与已保存的整队配置。"""
        # 离线重放的样本不能改写实战队伍。
        if self.replay:
            return
        mine = self.current_teams()
        self.personal = team_sync.PersonalReports(self.db, self.tables, self.player, mine)
        self.levels = self.personal.levels
        self.level_errors = []
        if mine and (self.levels or self.personal.latest):
            updated, self.level_errors = teams.update_files(self.personal.update)
            if updated:
                mine = self.current_teams()
        if mine != self.mine:
            self.mine = self.book.configured = mine
            self.reset_suggestions()
        self.team_revision += 1

    def present(self, click, *, preview=False):
        if not preview:
            self.db.put_armies(click.observations())
        self.click = click
        self.groups, self.stale = render.prepare(click, self.db if self.replay else None)
        self.describe()

    def union_of(self, name):
        if self.report_unions is None:
            self.report_unions = {}
            rows = self.db.db.execute("""
                SELECT attack_name, attack_union, defend_name, defend_union, time
                FROM reports ORDER BY time DESC, battle_id DESC
            """)
            for a, au, d, du, when in rows:
                for who, union in ((a, au), (d, du)):
                    if who and union:
                        self.report_unions.setdefault(who, (when or 0, union))
        observed = self.track.unions.get(name, (0, ""))
        report = self.report_unions.get(name, (0, ""))
        return (observed if observed[0] >= report[0] else report)[1]

    def relation(self, one):
        name = self.track.names.get(one.user) or one.name
        mine, theirs = self.union_of(self.player), self.union_of(name)
        if self.player and name == self.player:
            return "本人", mine
        if not mine or not theirs:
            return "待确认", theirs
        return ("盟友" if mine == theirs else "对手"), theirs

    def describe(self, *, refresh_all=False):
        if not self.click:
            return
        if refresh_all:
            for wid, old in self.blocks.items():
                if wid != self.click.wid:
                    self.blocks[wid] = self.block(old.click, old.groups, old.stale)
        current = self.block(self.click, self.groups, self.stale)
        self.blocks.pop(self.click.wid, None)
        self.blocks[self.click.wid] = current
        self.tile = current.tile
        self.revision += 1

    def block(self, click, groups, stale):
        rows, matches = [], {}
        for group, units in groups.items():
            for i, one in enumerate(units):
                if one.user in self.track.names:
                    one.name = self.track.names[one.user]
                relation, union = self.relation(one)
                info = self.library.resolve(one)
                profile = info.get("profile") or {}
                heroes = profile.get("heroes") or []
                enemy, notes = self.book.archive(heroes, one.who, one.who) if heroes else ({"slots":[]}, [])
                matches[one.id] = heroes, enemy, notes
                cached = self.track.latest.get(one.id)
                in_session = one.stale and cached and cached.seen_at == one.seen_at
                source = "本轮缓存" if in_session else "上次记录" if one.stale else one.state_src
                if not self.replay and one.seen_at < click.at:
                    source = "地图 " + watcher.clock(one.seen_at)
                rows.append({"index": stack.position(units, i) if group == stack.GARRISON else "–", "group": group,
                             "relation": relation, "union": union,
                             "armyId": one.id, "historical": one.stale and not in_session, "player": one.who,
                             "speedWarning": one.slot.warning if one.slot else "",
                             "speedText": one.slot.speed_text if one.slot else "",
                             "units": "/".join(one.unit_slots), "match": info["basis"],
                             "deadline": one.draw_until or (one.arrive if group in (stack.INCOMING, stack.OUTGOING) else 0),
                             "arrival": watcher.clock(one.draw_until or one.arrive), "reside": watcher.clock(one.order_time),
                             "timeSource": one.time_source, "seen": watcher.clock(one.seen_at),
                             "source": source,
                             "basis": resolver.describe(info), "battle": profile.get("battle_id"),
                             "side": profile.get("side"),
                             "owner": profile.get("player"), "heroes": [render.hero_cell(h) for h in heroes],
                             "members": [{"name": h["name"], "unit": h.get("unit"), "level": h["level"],
                                          "skills": render.skill_cell(h), "gear": render.treasure_cell(h.get("gear")),
                                          **{key: slot.get(key) for key in ("heroId", "secondaryTroop", "traits", "traitSource")}}
                                         for h, slot in zip(heroes, enemy["slots"])],
                             "needsTraits": bool(traits.pending(enemy)),
                             "red": [str(h["redness"]) for h in heroes],
                             "redSource": [h.get("redness_src") for h in heroes],
                             "troops": sum(h["troops"] for h in heroes) if heroes else None})
        observed = click.observed_count
        tile = {"incompleteMap": click.incomplete_map, "wid": click.wid, "union": self.union_of(self.player), "id": click.at, "x": click.x, "y": click.y, "time": click.clock,
                     "observed": observed, "incoming": click.observed_incoming, "updated": watcher.clock(click.last),
                     "info": click.tile or {}, "rows": rows, "stale": stale and all(r["historical"] for r in rows),
                     "truncated": click.truncated}
        return TileBlock(tile, groups, matches, click, stale)

    def reset_suggestions(self):
        self.cache.clear()
        if self.auto:
            self.auto[1].cancel()
            self.auto = None
        self.partial = None
        self.revision += 1
        for block in self.blocks.values():
            for row in block.tile["rows"]:
                row.pop("monte", None)

    def suggestions(self):
        """最新地块优先。旧格保留观测时的分组，按战报侧和攻守复用结果。"""
        if self.auto:
            key, future = self.auto
            while not self.progress.empty():
                self.partial = self.progress.get()
            if future.done():
                try:
                    self.cache[key] = future.result()
                except Exception as exc:
                    self.cache[key] = {"error": str(exc)}
                self.auto = self.partial = None
        for block in reversed(self.blocks.values()):
            for row in sorted(block.tile["rows"], key=lambda r: bool(r["historical"])):
                if (row["historical"] and not self.replay) or not row["battle"] or row["relation"] in ("本人", "盟友"):
                    continue
                if "record" in row and "monte" in row and "total" not in row["monte"]:
                    continue
                heroes, enemy, notes = block.matches[row["armyId"]]
                defending = row["group"] == stack.INCOMING
                signature = tuple(tuple(s.get("traits", [])) for s in enemy["slots"])
                key = (row["battle"], row["side"], defending, self.auto_runs, signature)
                if "record" not in row:
                    if self.matchups is None:
                        self.matchups = recommend.Matchups(self.db, self.tables)
                    row["record"] = self.matchups.compare(self.mine, heroes)
                    self.revision += 1
                if row["needsTraits"]:
                    continue
                if key in self.cache:
                    result = self.cache[key]
                elif self.auto and self.auto[0] == key:
                    result = self.partial
                elif self.auto or (block.click is self.track.click):
                    continue
                elif not self.mine:
                    result = {"error": "请先保存我方队伍"}
                else:
                    try:
                        opts = sim.Options(runs=self.auto_runs, troops="full", jobs=1)
                        entries = sim.prepare_batch(self.mine, (enemy, row["player"], notes), opts,
                                                    self.tables, self.db, self.db.point_fixes())
                    except Exception as exc:
                        self.cache[key] = result = {"error": str(exc)}
                    else:
                        self.progress = queue.SimpleQueue()
                        self.partial = result = {"done": 0, "total": len(entries)}
                        self.auto = key, self.pool.submit(auto_rank, entries, opts, defending,
                                                          engine=self.auto_engine, progress=self.progress)
                if row.get("monte") is not result:
                    row["monte"] = result
                    self.revision += 1

    def start(self, *, manual=False):
        if self.replay:
            raise ValueError("重放窗口不能启动实时监听")
        if self.capture or (self.simulation_only and not manual):
            return
        self.capture_missing = listen.missing_components()
        if self.capture_missing:
            self.problem = ""
            return
        frames = listen.Frames(paths.PROBE_DIR)
        frames.listeners.append(lambda *item: self.events.put(item))
        cap = None
        try:
            cap = Capture(frames.feed)
            cap.start()
        except Exception:
            if cap:
                cap.close()
            frames.close()
            raise
        self.capture, self.frames, self.problem = cap, frames, ""
        if self.simulation_only:
            self.db.set_setting("simulation_only", "0")
            self.simulation_only = False
        self.last_read = float("-inf")
        self.track = watcher.Watcher(live_map=True)
        self.track.load_players(paths.PROBE_DIR)
        self.blocks.clear()
        self.revision += 1
        self.tile = self.click = None
        self.groups = {}

    def stop(self):
        if self.capture:
            self.capture.close()
            self.frames.close()
            self.capture = self.frames = None
            self.consume(flush=True)
            self.ingest()

    def close(self):
        self.stop()
        self.pool.shutdown()
        self.auto_engine.close()

    def consume(self, flush=False):
        revision = self.track.player_revision
        received = not self.events.empty()
        while not self.events.empty():
            item = self.events.get()
            for click in self.track.drain(item[0] - 1e-6):
                self.present(click)
            self.track.feed(*item)
        if self.track.persist_pending(self.db, self.click):
            self.groups, self.stale = render.prepare(self.click)
            self.describe(refresh_all=revision != self.track.player_revision)
        elif revision != self.track.player_revision and self.click:
            self.describe(refresh_all=True)
        for click in (self.track.flush() if flush else self.track.drain(time.time())):
            self.present(click)
        # 展示与结算分离。一个批次只预览最新点击，结算时再写库。
        if received and self.track.click:
            self.present(self.track.click, preview=True)
        if self.capture and self.click and not self.track.click:
            now = time.time()
            if any(0 < (u.draw_until or u.arrive) <= now for key in (stack.INCOMING, stack.OUTGOING, stack.DRAW)
                   for u in self.groups.get(key, ())):
                # 行军计时结束只能说明不再在途，等本格驻守回包再计入驻守。
                self.click.last = now
                self.groups, self.stale = render.prepare(self.click)
                self.describe()

    def ingest(self):
        result = self.db.ingest(self.replay or paths.PROBE_DIR, self.tables)
        if result["reports"] or result.get("slot_changes"):
            self.report_unions = None
            self.matchups = None
            self.library.refresh()
            self.sync_levels()
            self.describe(refresh_all=True)
        self.stats_at = float("-inf")
        self.last_read = time.monotonic()
        return result

    def tick(self):
        if self.capture:
            try:
                self.capture.check()
                self.consume()
                if time.monotonic() - self.last_read >= 3:
                    self.ingest()
            except Exception as exc:
                self.problem = f"监听中断，请检查网卡。{exc}"
                self.stop()
        if self.tile:
            try:
                self.suggestions()
            except Exception as exc:
                self.problem = f"推荐计算失败，监听仍可单独使用。{exc}"
        while not self.job_progress.empty():
            self.job["done"] = self.job_progress.get()
        if self.future and self.future.done():
            try:
                self.job["result"] = self.future.result()
                self.job["done"] = self.job["total"]
            except Exception as exc:
                self.job["error"] = str(exc)
            self.future = None

    def report(self, data):
        side = data.get("side")
        if side not in ("attack", "defend"):
            raise ValueError("请选择战报的攻方或守方")
        enemy = sim.enemy_from_report(self.db, self.tables, int(data["battle_id"]), side,
                                      book=self.book, opponent=data.get("fieldOpponent") is True)
        if not enemy:
            raise ValueError("战报中没有对应阵容")
        return enemy

    def my_lineups(self, all_teams=None):
        if not self.player:
            return []
        # 离线重放仍允许手选草稿，不参与自动提示或同步。
        reports = self.personal or team_sync.PersonalReports(self.db, self.tables, self.player, self.mine)
        return reports.drafts(self.book, teams.load_all() if all_teams is None else all_teams)

    def candidate(self, token, status="pending"):
        if self.personal:
            for row in self.my_lineups():
                if row["token"] == token and row["status"] == status:
                    return row
        raise ValueError("角色、战报或队伍已变化，请重新查看待确认队伍")

    def save(self, data):
        team, original = data["team"], data.get("original")
        if not isinstance(team, dict):
            raise ValueError("请选择三名武将")
        if "player" in data and data["player"] != self.player:
            raise ValueError("角色已切换，请重新打开队伍")
        if data.get("candidate") is not None:
            row = self.candidate(data["candidate"])
            if original or team_sync.identity(team) != team_sync.identity(row["team"]):
                raise ValueError("待确认队伍的三将已改变，请通过手动新建保存其他阵容")
            team["source"] = row["team"]["source"]
        if original:
            old = teams.load(original)
            if old and not team_sync.belongs(old, self.player):
                raise ValueError("请切换到这支队伍所属的角色后再编辑")
            if old and "reportSync" in data and data["reportSync"] != old.get("reportSync"):
                raise ValueError("编辑期间收到了新战报，请重新打开队伍，核对最新配置后再保存")
        team.pop("reportSync", None)
        team.pop("owner", None)
        if self.personal and self.player:
            team["owner"] = self.player
            obs = self.personal.latest.get(team_sync.identity(team))
            if obs:
                # 记录保存时已知的战报，重启或重复入库不能冲掉刚刚手动调整的配置。
                team["reportSync"] = obs.version
        multiple = original and team_sync.identity(team) in team_sync.multiple_keys(self.mine)
        synced = not multiple and teams.apply_levels(team, self.levels)
        result = save_team(team, original, self.tables)
        if synced:
            result["warnings"].append("已按本人最新战报同步武将等级")
        self.mine = self.book.configured = self.current_teams()
        self.trait_revision += 1
        self.team_revision += 1
        self.reset_suggestions()
        self.describe(refresh_all=True)
        return result

    def measure(self, data):
        if self.future:
            raise ValueError("上次模拟还在进行")
        mine = [teams.load(name) for name in data["names"]]
        if not mine or not all(t and team_sync.belongs(t, self.player) for t in mine):
            raise ValueError("请先保存并选中我方队伍")
        runs = checked_runs(data["runs"])
        live = data["mode"] == "fight"
        edits = data.get("overrides", {})
        if not isinstance(edits, dict) or (live and edits) or edits.keys() - set(data["names"]):
            raise ValueError("临时调整只适用于模拟界面已选中的队伍")
        for i, name in enumerate(data["names"]):
            if name in edits:
                check_team(edits[name], self.tables)
                mine[i] = dict(edits[name], name=name + "（临时）")
        mine_strength = "full" if live else sim.checked_troops(data.get("troops", "full"))
        enemy_strength = "full" if live else sim.checked_troops(data.get("enemyTroops", mine_strength))
        opts = sim.Options(runs=runs, troops=mine_strength, enemy_troops=enemy_strength, jobs=1 if live else 0)
        defending = None
        if live:
            block = self.blocks.get(data.get("wid", self.click.wid if self.click else None))
            if not block or block.tile["id"] != data["tile"]:
                raise ValueError("地块已更新，请查看后再测算")
            defending = False
            if data.get("armyId") is not None:
                row = next((r for r in block.tile["rows"] if r["armyId"] == data["armyId"]
                            and r["group"] == data.get("group") and r["battle"] == data.get("battle")), None)
                if row and row["relation"] in ("本人", "盟友"):
                    raise ValueError("实战测算已排除本人和盟友")
                if not row or not row["battle"]:
                    raise ValueError("部队状态或阵容已更新，请重新选择")
                unit = next(u for u in block.groups[row["group"]] if u.id == row["armyId"])
                profile = self.library.resolve(unit)["profile"]
                if not profile or profile["battle_id"] != row["battle"]:
                    raise ValueError("战报匹配已更新，请重新选择")
                defending = row["group"] == stack.INCOMING
                title = f"{unit.who} · 部队 {unit.id} · {row['match']} · 战报 {row['battle']}"
                team, notes = self.book.archive(profile["heroes"], title, unit.who)
                targets = [assess.Target("", title, team, notes)]
            else:
                ids = {r["armyId"] for r in block.tile["rows"] if not r["historical"] and r["relation"] not in ("本人", "盟友")}
                current = [u for u in block.groups.get(stack.GARRISON, []) if u.id in ids]
                targets = assess.targets({stack.GARRISON:current}, self.library, self.tables, book=self.book)
            if not targets:
                raise ValueError("未观测到可测算的驻守部队")
            label = f"({block.tile['x']},{block.tile['y']}) · {block.tile['updated']}"
            label += " · 假设我方防守" if defending else " · 假设我方进攻"
        else:
            if "team" not in data and "battle_id" in data:
                enemy, name, notes = self.report(data)
            else:
                enemy = data["team"]
                check_team(enemy, self.tables)
                name, notes = enemy.get("name") or "自定义对手", []
                if data.get("editedEnemy"):
                    name += "（临时）"
            targets = [assess.Target("", name, enemy, notes)]
            mode = data.get("direction", "swap")
            if mode not in ("swap", "attack", "defend"):
                raise ValueError("请选择攻守方式")
            if mode != "swap":
                defending = mode == "defend"
            label = {"swap": "纯模拟 · 轮换攻守", "attack": "模拟 · 我方进攻", "defend": "模拟 · 我方防守"}[mode]
        if live or "team" not in data:
            missing = traits.pending_targets(targets)
            if missing:
                return {"traitChoices": missing}
        batches = []
        for target in targets:
            if target.error:
                entries = [{"error": target.error, "mine": "—"}]
            else:
                entries = sim.prepare_batch(mine, (target.team, target.label, target.notes), opts,
                                            self.tables, self.db, self.db.point_fixes())
            batches.append((target.label, target.notes, entries))
        self.job_progress = queue.SimpleQueue()
        left, right = ("满编" if n == "full" else f"{n} 兵" for n in (mine_strength, enemy_strength))
        strength = "双方满编" if left == right == "满编" else f"我方 {left} · 对方 {right}"
        self.job = {"label": f"{label} · {strength}", "runs": runs, "at": time.time(), "field": defending is not None,
                    "done": 0, "total": sum("payload" in e for _, _, entries in batches for e in entries)}
        self.future = self.pool.submit(calculate, batches, opts, defending, progress=self.job_progress)

    def api(self, action, data):
        if action == "review":
            from . import review
            return review.page(int(data.get("index", 0)))
        if action == "status":
            # 等待 HTTP 请求期间可能刚收到点击，避免返回上一格再等一轮轮询。
            if self.capture and not self.events.empty():
                self.consume()
            now = time.monotonic()
            if now - self.stats_at >= 1:
                self.stats = self.db.stats()
                self.stats_at = now
            return {"player": self.player, "levelErrors": self.level_errors, "autoRuns": self.auto_runs, "active": bool(self.capture), "error": self.problem, "tile": self.tile,
                    "revision": self.revision, "traitRevision": self.trait_revision, "teamRevision": self.team_revision,
                    "tiles": ([b.tile for b in reversed(self.blocks.values())]
                              if data.get("revision") != self.revision else None),
                    "pending": bool(self.track.click), "stats": self.stats, "job": self.job,
                    "adapter": getattr(self.capture, "adapter_label", ""),
                    "frames": self.frames.total if self.frames else 0}
        if action == "import-team":
            team = data["team"]
            teams.refresh_gear(team, self.tables)
            return team
        if action == "catalog":
            t = self.tables
            return {"captureMissing": self.capture_missing, "simulationOnly": self.simulation_only,
                    "mainNames": {s["id"]: s["name"] for s in t.main_skills},
                    "search": {x["name"]: search_key(x["name"]) for x in (*t.heroes, *t.skills)},
                    "heroes": t.heroes, "skills": t.skills, "troops": t.troops, "traits": t.troop_traits,
                    "treasures": t.treasures, "affixes": t.affixes, "affixGrades": affixes.VARIANTS,
                    "history": [f"{x['time']} · ({x['x']},{x['y']})" for x, *_ in self.history]}
        if action == "my-lineups":
            return {"player": self.player, "lineups": self.my_lineups()}
        if action == "lineup-decision":
            choice = data.get("choice")
            row = self.candidate(data.get("token"), "ignored" if choice == "restore" else "pending")
            if choice == "confirm":
                return self.save({"team": row["team"]})
            self.personal.decide(row["token"], choice)
            self.team_revision += 1
            return {}
        if action == "lists":
            cache = self.db.point_fixes()
            all_teams = teams.load_all()
            mine = [t for t in all_teams if team_sync.belongs(t, self.player)]
            multiple = team_sync.multiple_keys(mine)
            return {"player": self.player, "levels": self.levels,
                    "teamRevision": self.team_revision,
                    "variantTeams": [t["name"] for t in mine if team_sync.identity(t) in multiple],
                    "candidates": [r for r in self.my_lineups(all_teams) if r["status"] in ("pending", "ignored")]
                                  if self.personal else [],
                    "pointStats": {h["id"]: points.automatic_stat(h, cache)[0] for h in self.tables.heroes},
                    "teams": [{k: v for k, v in team.items() if not k.startswith("_")}
                              for team in mine], "reports": self.db.team_rows()}
        if action == "read":
            return self.ingest()
        if action == "auto-runs":
            runs = checked_runs(data.get("runs"))
            if runs != self.auto_runs:
                self.db.set_setting("auto_runs", str(runs))
                self.auto_runs = runs
                self.reset_suggestions()
            return {"runs": runs}
        if action == "trait-presets":
            self.book.save(data.get("changes"))
            self.trait_revision += 1
            # 新特性组合使用新的缓存键，其他对局和进行中的计算可继续复用。
            self.describe(refresh_all=True)
            return {"traitRevision": self.trait_revision}
        if action == "check-team":
            return {"warnings": check_team(data["team"], self.tables)}
        if action == "save":
            return self.save(data)
        if action == "player":
            name = str(data.get("name") or "").strip()
            if not name or len(name) > 64:
                raise ValueError("请填写游戏中的角色名")
            self.db.set_setting("personal_player", name)
            self.player = self.book.player = name
            self.sync_levels()
            self.trait_revision += 1
            self.matchups = None
            self.describe(refresh_all=True)
            return {}
        if action == "report":
            team, label, notes = self.report(data)
            return {"team": team, "label": label, "notes": notes + validate.validate_team(team, self.tables).lines()}
        if action == "history":
            self.tile, self.groups, self.stale, self.click = self.history[int(data["index"])]
            self.describe()
        elif action == "start":
            self.start(manual=True)
            return {"captureMissing": self.capture_missing}
        elif action == "skip-setup":
            if self.capture or self.replay:
                raise ValueError("当前无需跳过安装，请刷新页面。")
            self.db.set_setting("simulation_only", "1")
            self.simulation_only = True
            self.capture_missing = []
            self.problem = ""
        elif action == "stop":
            self.stop()
        elif action == "measure":
            return self.measure(data) or {}
        else:
            raise ValueError("无此操作")
        return {}

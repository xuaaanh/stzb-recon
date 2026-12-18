"""本地库：把抓到的战报落成 SQLite（PLAN §5 的表结构）。

为什么要有库：认队伍靠的是「以前见过这支队伍」，所以要能一直攒、能离线查、能反复用。
抓包目录只是流水，库才是资产 —— 读过的位置记在 `cursors` 里，重跑不会重复入库。

    reports      一份战报一行（地块、时间、双方、兵力合计）
    lineup_obs   一侧的阵容档案一行（三将 + 战法等级 + 宝物词条 + 红度 + 来源）
    players      玩家（出现过的名字 / 同盟 / 见过几份战报 / 首次·最近见到）
    teams        队伍（玩家 + 三兵种 + 阵容；只认三将齐全 → 见过几次、最近哪份战报）
    armies       部队的当前状态（M2：每次点击收到就写，认队回落就靠它）
    army_history 部队轨迹（每见一次一行）
    lineup_fix   人工确认过的「玩家+三兵种 → 阵容」
    point_fix    加点缓存：武将 → 默认全加哪一项（M3 追加）
    cursors      每个抓包文件（按**绝对路径**）读到哪了
    settings     我们的口径开关（如守方红度行序）

`players` / `teams` 是**派生表**：只由 `reports` + `lineup_obs` 算出来，`rebuild_teams()` 随时可重建，
不手工维护（这样旧库补数据、改口径都不需要迁移）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path

from . import paths, profiles, protocol, slot_history, stack

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    battle_id    INTEGER PRIMARY KEY,
    wid          INTEGER,
    wid_name     TEXT,
    time         INTEGER,
    result       INTEGER,
    fight_type   INTEGER,
    attack_name  TEXT, attack_union TEXT, attack_hp INTEGER,
    defend_name  TEXT, defend_union TEXT, defend_hp INTEGER
);
CREATE TABLE IF NOT EXISTS lineup_obs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    battle_id   INTEGER NOT NULL,
    side        TEXT NOT NULL,
    player      TEXT,
    units_key   TEXT,
    lineup_key  TEXT,
    at          INTEGER,
    heroes_json TEXT NOT NULL,
    advance_json TEXT,
    UNIQUE (battle_id, side)
);
CREATE TABLE IF NOT EXISTS armies (
    army_id     INTEGER PRIMARY KEY,
    user_id     INTEGER, user_name TEXT, staying INTEGER,
    home        INTEGER, target INTEGER, begin INTEGER, arrive INTEGER,
    reside_time INTEGER, reside_seen INTEGER,
    units_key   TEXT, units_text TEXT,
    first_seen  INTEGER, last_seen INTEGER
);
CREATE TABLE IF NOT EXISTS players (
    player      TEXT PRIMARY KEY,
    union_name  TEXT,
    reports     INTEGER NOT NULL DEFAULT 0,
    first_seen  INTEGER,
    last_seen   INTEGER
);
CREATE TABLE IF NOT EXISTS teams (
    player      TEXT NOT NULL,
    units_key   TEXT NOT NULL,
    lineup_key  TEXT NOT NULL,
    times       INTEGER NOT NULL DEFAULT 0,
    battle_id   INTEGER,
    side        TEXT,
    last_at     INTEGER,
    PRIMARY KEY (player, units_key, lineup_key)
);
CREATE TABLE IF NOT EXISTS army_history (
    army_id INTEGER, seen_at INTEGER,
    staying INTEGER, home INTEGER, target INTEGER, arrive INTEGER, reside_time INTEGER
);
CREATE TABLE IF NOT EXISTS local_stays (
    army_id INTEGER PRIMARY KEY, wid INTEGER, arrived INTEGER, observed REAL
);
CREATE TABLE IF NOT EXISTS lineup_fix (
    player TEXT NOT NULL, units_key TEXT NOT NULL, lineup_key TEXT NOT NULL, slots_json TEXT,
    PRIMARY KEY (player, units_key)
);
CREATE TABLE IF NOT EXISTS point_fix (
    hero_id TEXT PRIMARY KEY, stat TEXT NOT NULL, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

#: 抓包游标：键是**抓包文件的绝对路径**（G9：以前只记文件名，换目录会读错位置）
CURSORS_SCHEMA = ("CREATE TABLE IF NOT EXISTS cursors ("
                  "path TEXT PRIMARY KEY, offset INTEGER NOT NULL);")

#: 守方红度行序（`direct` = 与攻方同口径；`reverse` = 按守方倒序），待真实战报锁定
SETTING_DEFEND_ORDER = "redness.defend_order"
DEFAULT_DEFEND_ORDER = "direct"


def _cursor_key(path: Path) -> str:
    """游标的键：抓包文件的**绝对路径**（Windows 上按大小写不敏感归一）。

    以前用文件名当键（G9）：换一个抓包目录、文件名又都叫 `0x005C.jsonl` 时，会接着
    另一个目录的偏移读，把新目录开头的帧整段漏掉。绝对路径让两个目录各记各的。
    """
    return os.path.normcase(str(Path(path).resolve()))


class Store:
    """一个 SQLite 库：`ingest` 抓包目录，然后随便问。"""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or paths.DB_PATH)
        self._tables = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA + slot_history.SCHEMA)
        self.db.executescript(CURSORS_SCHEMA)
        self._migrate_cursors()
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ---- settings ------------------------------------------------------

    def setting(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        self.db.commit()

    def defend_order(self) -> str:
        value = self.setting(SETTING_DEFEND_ORDER, DEFAULT_DEFEND_ORDER)
        return value if value in ("direct", "reverse") else DEFAULT_DEFEND_ORDER

    # ---- 读抓包 --------------------------------------------------------

    def ingest(self, folder: Path | str, tables: profiles.Tables,
               defend_order: str | None = None) -> dict:
        """把 `folder/messages/*.jsonl` 里没读过的部分入库；返回统计与告警。

        返回值里的 `frames` 是这次**新读到**的帧数（文件没长就没有），`seen` 是这些帧里看到几份战报
        （含重复），`partial` 是其中「有一侧不是三将」（只读到摘要 / 缺档案）的战报 id ——
        打开同盟战报读不到队伍时，先看这三个数就知道是没抓新帧、抓到了但只有摘要、还是结构不对。
        `players` / `teams` 是两张派生表的新增条数（增量入库时才有值）。
        """
        order = defend_order or self.defend_order()
        messages = Path(folder) / "messages"
        added_reports, added_obs, skipped, problems, partial = [], 0, 0, [], []
        self._tables = tables
        seen = frames = excluded = 0
        if not messages.is_dir():
            return {"reports": [], "observations": 0, "skipped": 0, "frames": 0, "seen": 0,
                    "partial": [], "players": 0, "teams": 0, "npc": 0,
                    "problems": [f"{messages} 不存在（抓包目录里没有 messages/）"]}

        for path in sorted(messages.glob("*.jsonl")):
            for record in self._tail(path):
                frames += 1
                body = record.get("body")
                if body is None:
                    continue
                for report in protocol.found(body):
                    seen += 1
                    battle_id = int(report["battle_id"])
                    if protocol.npc_battle(report):
                        excluded += 1
                        continue
                    if self.db.execute("SELECT 1 FROM reports WHERE battle_id=?",
                                       (battle_id,)).fetchone():
                        skipped += 1
                        continue
                    parsed = protocol.parse(report, order)
                    if protocol.npc_battle(report, parsed["sides"]):
                        excluded += 1
                        continue
                    problems += [f"{battle_id}: {text}"
                                 for text in protocol.check_totals(parsed, report)]
                    if any(len(parsed["sides"][side]) != 3 for side in ("attack", "defend")):
                        partial.append(battle_id)
                    # 只有带三将的那一侧才写 `lineup_obs`（空的一侧 `_put_report` 会跳过），计数要同口径
                    sides = sum(1 for heroes in parsed["sides"].values() if heroes)
                    self._put_report(parsed, profiles.archive(parsed, tables))
                    added_reports.append(battle_id)
                    added_obs += sides
        slot_changes = self.sync_slots(folder, force=bool(added_reports))
        self.db.commit()

        new_players = new_teams = 0
        if added_reports or added_obs:
            before = self.counts()
            self.rebuild_teams()
            after = self.counts()
            new_players, new_teams = after["players"] - before["players"], \
                after["teams"] - before["teams"]
        return {"slot_changes": slot_changes, "reports": added_reports, "observations": added_obs, "skipped": skipped,
                "frames": frames, "seen": seen, "partial": partial, "npc": excluded,
                "players": new_players, "teams": new_teams, "problems": problems}

    def sync_slots(self, folder, *, force=False):
        """独立游标兼容已经入库的旧战报。可单独回填，不推进战报游标。"""
        before = self.db.total_changes
        for path in sorted((Path(folder) / "messages").glob("*.jsonl")):
            if path.stem.upper() not in {"0X13A2", "0X13A4", "0X003C", "0X000A", "0X005C"}:
                continue
            for record in self._tail(path, prefix="slots:"):
                if isinstance(record, dict):
                    slot_history.collect(self.db, int(path.stem, 16), record)
        if force or self.db.total_changes != before:
            return slot_history.rebuild(self.db)
        return 0

    def slot_lineup(self, user, army, player):
        return self.db.execute(
            "SELECT * FROM slot_lineups WHERE uid=? AND army=? AND player=?",
            (user, army, player)).fetchone()

    def _tail(self, path: Path, prefix=""):
        """从一个抓包文件里读游标之后**完整**的行（写了一半的行留到下次）。"""
        key = prefix + _cursor_key(path)
        offset = self._cursor(key)
        with path.open("rb") as handle:
            handle.seek(offset)
            chunk = handle.read()
        if not chunk:
            return []
        text = chunk.decode("utf-8", "replace")
        keep = text.rfind("\n") + 1
        if keep == 0:
            return []
        moved = offset + len(text[:keep].encode("utf-8"))
        records = []
        for line in text[:keep].splitlines():
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
        self._move_cursor(key, moved)
        return records

    def _cursor(self, key: str) -> int:
        row = self.db.execute("SELECT offset FROM cursors WHERE path=?", (key,)).fetchone()
        return row["offset"] if row else 0

    def _move_cursor(self, key: str, offset: int) -> None:
        self.db.execute(
            "INSERT INTO cursors (path, offset) VALUES (?,?) "
            "ON CONFLICT(path) DO UPDATE SET offset=excluded.offset", (key, offset))

    def _migrate_cursors(self) -> bool:
        """把老的 `cursors(file, offset)` 换成 `cursors(path, offset)`（G9）。

        老键只有文件名、没有目录，**没法**知道它属于哪个抓包目录。与其把偏移错挂到别的目录上，
        不如丢掉这些游标、让对应目录整份重读一遍：战报按 `battle_id` 去重（重复的只计 `skipped`），
        `lineup_obs` 是 `INSERT OR REPLACE`，都不会重复入库。返回是否真的迁移过。
        """
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(cursors)")}
        if "path" in columns:
            return False
        self.db.execute("DROP TABLE IF EXISTS cursors")
        self.db.execute(CURSORS_SCHEMA)
        return True

    def _put_report(self, parsed: dict, archived: dict) -> None:
        self.db.execute(
            "INSERT INTO reports (battle_id, wid, wid_name, time, result, fight_type,"
            " attack_name, attack_union, attack_hp, defend_name, defend_union, defend_hp)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (parsed["battle_id"], parsed["wid"], parsed["wid_name"], parsed["time"],
             parsed["result"], parsed["fight_type"], parsed["attack_name"], parsed["attack_union"],
             parsed["attack_hp"], parsed["defend_name"], parsed["defend_union"], parsed["defend_hp"]))
        for side in ("attack", "defend"):
            heroes = archived["heroes"][side]
            if not heroes:
                continue
            # 与 warroom `lineups.key_of` 一致：排序后原样拼接（保留重复的三兵种）
            units = sorted(hero["unit_id"] for hero in heroes if hero.get("unit_id"))
            names = sorted(hero["name"] for hero in heroes)
            self.db.execute(
                "INSERT OR REPLACE INTO lineup_obs (battle_id, side, player, units_key,"
                " lineup_key, at, heroes_json, advance_json) VALUES (?,?,?,?,?,?,?,?)",
                (parsed["battle_id"], side, parsed.get(f"{side}_name") or "",
                 ",".join(str(unit) for unit in units), "/".join(names), parsed["time"],
                 json.dumps(heroes, ensure_ascii=False),
                 json.dumps(parsed.get("advance", {}).get(side, []), ensure_ascii=False)))

    # ---- 玩家 / 队伍（派生表，随时可重建）-------------------------------

    def playable(self, heroes):
        if self._tables is None:
            self._tables = profiles.Tables.load()
        return self._tables.playable(heroes)

    def clean_npc(self, raw):
        """按原始战报标志核对旧库，并处理缺少原始帧的已知 NPC 将。调用前备份。"""
        ids = {r["battle_id"] for r in self.db.execute("SELECT battle_id FROM reports")
               if protocol.npc_battle(raw.get(r["battle_id"], {}))}
        for obs in self.observations():
            if protocol.npc_battle({}, {obs["side"]: obs["heroes"]}):
                ids.add(obs["battle_id"])
        with self.db:
            for bid in ids:
                self.db.execute("DELETE FROM lineup_obs WHERE battle_id=?", (bid,))
                self.db.execute("DELETE FROM reports WHERE battle_id=?", (bid,))
            self.rebuild_teams()
        return sorted(ids)

    def counts(self) -> dict:
        """玩家数 / 队伍数（`ingest` 算增量、`players` 命令都用它）。"""
        players = self.db.execute("SELECT count(*) AS n FROM players").fetchone()["n"]
        teams = self.db.execute("SELECT count(*) AS n FROM teams").fetchone()["n"]
        return {"players": players, "teams": teams}

    def refresh_xp_index(self, tables):
        """升级后即使没有新战报，也让历史 XP 队伍进入玩家队伍索引。"""
        self._tables = tables
        if not self.setting("xp_index_v1") and tables.resolve_hero(100787)["engine"] == "h787":
            self.rebuild_teams()
            self.set_setting("xp_index_v1", "1")

    def rebuild_teams(self) -> dict:
        """从 `reports` + `lineup_obs` 重建 `players` / `teams`；返回重建后的条数。

        - **players** 从战报双方的名字来（只有摘要的战报也算一个人），同盟取最近一次有值的；
        - **teams** 只认**三将齐全**的 `lineup_obs`（2 将守军、空要塞这种对局只记玩家），
          按 `(玩家, 三兵种, 阵容)` 去重，记「见过几次」与「最近一次是哪份战报的哪一侧」。
        两张表都是派生数据，删掉重建不丢东西 —— 旧库补数据/改口径都不用迁移。
        """
        players: dict[str, dict] = {}
        for row in self.db.execute(
                "SELECT time, attack_name, attack_union, defend_name, defend_union FROM reports"):
            when = row["time"] or 0
            for name, union in ((row["attack_name"], row["attack_union"]),
                                (row["defend_name"], row["defend_union"])):
                name = (name or "").strip()
                if not name:
                    continue
                item = players.setdefault(
                    name, {"union_name": "", "reports": 0, "first_seen": 0, "last_seen": 0})
                if union:
                    item["union_name"] = union
                item["reports"] += 1
                if when:
                    item["first_seen"] = min(item["first_seen"] or when, when)
                    item["last_seen"] = max(item["last_seen"], when)

        teams: dict[tuple, dict] = {}
        for row in self.db.execute(
                "SELECT player, units_key, lineup_key, heroes_json, battle_id, side, at"
                " FROM lineup_obs WHERE player IS NOT NULL AND player <> ''"
                " ORDER BY at, battle_id, side"):
            try:
                if not self.playable(json.loads(row["heroes_json"] or "[]")):
                    continue
            except ValueError:  # 坏档案不该让整表重建失败
                continue
            key = (row["player"], row["units_key"] or "", row["lineup_key"] or "")
            item = teams.get(key)
            if item is None:
                teams[key] = {"times": 1, "battle_id": row["battle_id"],
                              "side": row["side"], "last_at": row["at"]}
            else:
                item["times"] += 1
                item["battle_id"], item["side"], item["last_at"] = (
                    row["battle_id"], row["side"], row["at"])

        self.db.execute("DELETE FROM players")
        self.db.execute("DELETE FROM teams")
        self.db.executemany(
            "INSERT INTO players (player, union_name, reports, first_seen, last_seen)"
            " VALUES (?,?,?,?,?)",
            [(name, item["union_name"], item["reports"], item["first_seen"], item["last_seen"])
             for name, item in players.items()])
        self.db.executemany(
            "INSERT INTO teams (player, units_key, lineup_key, times, battle_id, side, last_at)"
            " VALUES (?,?,?,?,?,?,?)",
            [(key[0], key[1], key[2], item["times"], item["battle_id"], item["side"],
              item["last_at"]) for key, item in teams.items()])
        self.db.commit()
        return {"players": len(players), "teams": len(teams)}

    def player_rows(self) -> list[dict]:
        """玩家表（按最近见到排），带「这个人在库里见过几支队伍」。"""
        rows = self.db.execute(
            "SELECT p.player, p.union_name, p.reports, p.first_seen, p.last_seen,"
            " (SELECT count(*) FROM teams t WHERE t.player = p.player) AS teams"
            " FROM players p ORDER BY p.last_seen DESC, p.player")
        return [dict(row) for row in rows]

    def team_rows(self, player: str | None = None) -> list[dict]:
        """队伍表；给了 `player` 就只看这个人。"""
        sql = ("SELECT player, units_key, lineup_key, times, battle_id, side, last_at"
               " FROM teams")
        args: list = []
        if player:
            sql += " WHERE player = ?"
            args.append(player)
        sql += " ORDER BY last_at DESC, player, lineup_key"
        return [dict(row) for row in self.db.execute(sql, args)]

    def personal_observations(self, player):
        """本人攻守档案按战报时间倒序。保留残队供同步等级，跳过损坏的旧档案。"""
        if not player:
            return
        rows = self.db.execute(
            "SELECT battle_id, side, at, heroes_json FROM lineup_obs WHERE player=? "
            "AND side IN ('attack','defend') ORDER BY at DESC, battle_id DESC, side", (player,))
        for row in rows:
            try:
                heroes = json.loads(row["heroes_json"] or "[]")
            except ValueError:
                continue
            if isinstance(heroes, list) and all(isinstance(h, dict) for h in heroes):
                yield row["battle_id"], row["side"], row["at"] or 0, heroes

    # ---- 问库 ----------------------------------------------------------

    def _read_heroes(self, raw):
        """以原编码重解历史档案，避免旧库把档位当作数值。"""
        heroes = json.loads(raw)
        for hero in heroes:
            gear = hero.get("gear")
            if gear:
                if self._tables is None:
                    self._tables = profiles.Tables.load()
                treasure = self._tables.treasure(gear["id"])
                if treasure:
                    gear["name"] = treasure["name"]
                if gear.get("code"):
                    gear.update(self._tables.decode_affix(gear["code"]))
        return heroes

    def observations(self):
        """所有阵容档案（按战报时间倒序），`heroes` 已解成对象。"""
        for row in self.db.execute(
                "SELECT * FROM lineup_obs ORDER BY at DESC, battle_id DESC, side"):
            yield {
                "battle_id": row["battle_id"],
                "side": row["side"],
                "player": row["player"],
                "units_key": row["units_key"],
                "lineup_key": row["lineup_key"],
                "at": row["at"],
                "heroes": self._read_heroes(row["heroes_json"]),
                "advance": json.loads(row["advance_json"] or "[]"),
            }

    def reports(self, limit: int = 60) -> list[dict]:
        rows = self.db.execute(
            "SELECT * FROM reports ORDER BY time DESC, battle_id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    def report(self, battle_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM reports WHERE battle_id=?", (battle_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["sides"] = {}
        for side in ("attack", "defend"):
            obs = self.db.execute(
                "SELECT * FROM lineup_obs WHERE battle_id=? AND side=?", (battle_id, side)).fetchone()
            data["sides"][side] = self._read_heroes(obs["heroes_json"]) if obs else []
        return data

    def lineup_index(self) -> tuple[dict, dict, dict]:
        """`vendor.lineups.learn(store)` 需要的那三个索引（口径与 warroom 版一致）。"""
        by_units: dict[tuple, Counter] = defaultdict(Counter)
        by_player: dict[str, Counter] = defaultdict(Counter)
        by_player_units: dict[tuple, Counter] = defaultdict(Counter)
        for obs in self.observations():
            heroes = obs["heroes"]
            if not self.playable(heroes):
                continue
            lineup = tuple(sorted(hero["name"] for hero in heroes))
            units = tuple(sorted(hero["unit_id"] for hero in heroes if hero.get("unit_id")))
            by_units[units][lineup] += 1
            if obs["player"]:
                by_player[obs["player"]][lineup] += 1
                by_player_units[(obs["player"], obs["units_key"])][lineup] += 1
        return dict(by_units), dict(by_player), dict(by_player_units)

    def newest_lineup(self, lineup_key: str, player: str | None = None, units_key=None) -> dict | None:
        """某个阵容**最近一次**在战报里的完整档案（`player` 给了就先找这个玩家的）。"""
        sql = ("SELECT battle_id, side, player, at, heroes_json FROM lineup_obs"
               " WHERE lineup_key=?")
        args: list = [lineup_key]
        if player:
            sql += " AND player=?"
            args.append(player)
        if units_key is not None:
            sql += " AND units_key=?"
            args.append(units_key)
        sql += " ORDER BY at DESC, battle_id DESC"
        for row in self.db.execute(sql, args):
            heroes = self._read_heroes(row["heroes_json"])
            if self.playable(heroes):
                return {"battle_id": row["battle_id"], "side": row["side"], "player": row["player"],
                        "at": row["at"], "heroes": heroes}
        return None

    def lineup_catalog(self, limit: int = 40) -> list[dict]:
        """库里见过的阵容（按 `lineup_key` 去重），最近见到的在前 —— sim 挑对手用。

        每条带 `count`（见过几次）与最近一份的完整档案（三将、战法等级、宝物词条）。
        """
        rows = self.db.execute(
            "SELECT lineup_key, sum(times) AS times, max(last_at) AS last_at FROM teams"
            " WHERE lineup_key IS NOT NULL AND lineup_key <> ''"
            " GROUP BY lineup_key ORDER BY last_at DESC LIMIT ?", (limit,)).fetchall()
        catalog = []
        for row in rows:
            newest = self.newest_lineup(row["lineup_key"])
            if not newest:
                continue
            catalog.append({**newest, "lineup_key": row["lineup_key"], "count": row["times"]})
        return catalog

    # ---- 人工确认的阵容（M2 起可用）--------------------------------------

    def fixed_lineups(self) -> dict[tuple, str]:
        """`{(玩家, 三兵种): "将A/将B/将C"}`，`vendor.lineups.guess` 直接吃这个形状。"""
        rows = self.db.execute("SELECT player, units_key, lineup_key FROM lineup_fix")
        return {(row["player"], row["units_key"]): row["lineup_key"] for row in rows}

    def set_fix(self, player: str, units_key: str, names: list[str]) -> None:
        """人工确认「这个玩家这三兵种就是这个阵容」，此后优先级最高。"""
        lineup_key = "/".join(sorted(names))
        self.db.execute(
            "INSERT OR REPLACE INTO lineup_fix (player, units_key, lineup_key, slots_json)"
            " VALUES (?,?,?,?)",
            (player, units_key, lineup_key, json.dumps(list(names), ensure_ascii=False)))
        self.db.commit()

    # ---- 加点缓存（按武将，M3 追加）------------------------------------

    def point_fixes(self) -> dict[str, str]:
        """`{heroId: stat}` —— 模拟对手时直接用，没有的再按默认/询问。"""
        rows = self.db.execute("SELECT hero_id, stat FROM point_fix")
        return {row["hero_id"]: row["stat"] for row in rows}

    def set_point_fix(self, hero_id: str, stat: str, at: float | None = None) -> None:
        """记下「这个将默认全加哪一项」；同一武将只保留最新一条。"""
        self.db.execute(
            "INSERT INTO point_fix (hero_id, stat, updated_at) VALUES (?,?,?)"
            " ON CONFLICT(hero_id) DO UPDATE SET stat=excluded.stat, updated_at=excluded.updated_at",
            (str(hero_id), str(stat), int(at if at is not None else time.time())))
        self.db.commit()

    def remove_point_fix(self, hero_id: str) -> bool:
        cursor = self.db.execute("DELETE FROM point_fix WHERE hero_id=?", (str(hero_id),))
        self.db.commit()
        return cursor.rowcount > 0

    def point_fix_rows(self) -> list[dict]:
        """带更新时间的明细（`point --list` 用）。"""
        rows = self.db.execute(
            "SELECT hero_id, stat, updated_at FROM point_fix ORDER BY hero_id")
        return [dict(row) for row in rows]

    # ---- 部队（M2）-----------------------------------------------------

    def put_armies(self, armies, seen_at: float | None = None) -> int:
        """把这次点击收到的部队写进库：`armies` 是本次状态，`army_history` 是流水。"""
        count = 0
        for one in armies:
            when = seen_at if seen_at is not None else one.seen_at
            old = self.db.execute("SELECT * FROM armies WHERE army_id=?", (one.id,)).fetchone()
            here = one.home == one.target and one.staying is True
            if old and (old["last_seen"] or 0) > when:
                continue
            same = old and old["user_id"] == one.user and old["target"] == one.target
            if (same and old["home"] == one.home and not one.unit_ids and not one.units
                    and (old["units_key"] or old["units_text"]) and one.user):
                cached = stack.from_row(dict(old))
                one.unit_ids, one.units = cached.unit_ids, cached.units
            if here and one.local_stay and one.local_stay == one.arrive:
                self.db.execute("INSERT OR REPLACE INTO local_stays VALUES (?,?,?,?)",
                                (one.id, one.home, one.arrive, when))
            elif not here or not same:
                self.db.execute("DELETE FROM local_stays WHERE army_id=?", (one.id,))
            elif (old["home"] and old["home"] != one.home and old["arrive"]
                  and old["last_seen"] < old["arrive"] <= when):
                # 曾确实观测到指向本格的行军，且到达秒一致。仅见一帧不能补时间。
                if one.arrive == old["arrive"]:
                    self.db.execute("INSERT OR REPLACE INTO local_stays VALUES (?,?,?,?)",
                                    (one.id, one.home, one.arrive, when))
                    one.local_stay = one.arrive
            elif (old["home"] == one.home and old["staying"] and one.arrive and old["arrive"]
                  and old["arrive"] != one.arrive):
                self.db.execute("DELETE FROM local_stays WHERE army_id=?", (one.id,))
            elif old["home"] == one.home and old["staying"]:
                if not one.reside_time:
                    one.reside_time = old["reside_time"]
                local = self.db.execute("SELECT arrived FROM local_stays WHERE army_id=?", (one.id,)).fetchone()
                one.local_stay = local[0] if local else None
            if old and old["user_id"] == one.user and not one.name:
                one.name = old["user_name"] or ""
            staying = None if one.staying is None else int(bool(one.staying))
            self.db.execute(
                "INSERT INTO armies (army_id, user_id, user_name, staying, home, target,"
                " begin, arrive, reside_time, reside_seen, units_key, units_text,"
                " first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(army_id) DO UPDATE SET"
                " user_id=excluded.user_id, user_name=excluded.user_name,"
                " staying=excluded.staying,"
                " home=excluded.home, target=excluded.target, begin=excluded.begin,"
                " arrive=excluded.arrive,"
                " reside_time=excluded.reside_time, reside_seen=excluded.reside_seen,"
                " units_key=excluded.units_key, units_text=excluded.units_text,"
                " last_seen=excluded.last_seen WHERE excluded.last_seen >= armies.last_seen",
                (one.id, one.user, one.name or "", staying, one.home, one.target,
                 one.begin, one.arrive, one.reside_time if here else None,
                 when if here and one.reside_time else None,
                 one.units_key, one.units_text, when, when))
            self.db.execute(
                "INSERT INTO army_history (army_id, seen_at, staying, home, target, arrive,"
                " reside_time) VALUES (?,?,?,?,?,?,?)",
                (one.id, when, staying, one.home, one.target, one.arrive, one.reside_time))
            count += 1
        self.db.commit()
        return count

    def armies_at(self, wid: int, size: int = 1) -> list[dict]:
        """库里和这块地有关的部队（自己停在这 / 目标是这里），最近见到的在前。

        `size` > 1 时连周围 `size×size` 一起算（九宫格用）。
        """
        places = [cell for _x, _y, cell in stack.ring(wid, size)] if size > 1 else [wid]
        marks = ",".join("?" * len(places))
        rows = self.db.execute(
            f"SELECT armies.*, local_stays.arrived AS local_stay FROM armies LEFT JOIN local_stays USING(army_id)"
            f" WHERE home IN ({marks}) OR target IN ({marks})"
            " ORDER BY last_seen DESC", (*places, *places))
        return [dict(row) for row in rows]

    def stats(self) -> dict:
        reports = self.db.execute("SELECT count(*) AS n FROM reports").fetchone()["n"]
        obs = self.db.execute("SELECT count(*) AS n FROM lineup_obs").fetchone()["n"]
        armies = self.db.execute("SELECT count(*) AS n FROM armies").fetchone()["n"]
        return {"reports": reports, "observations": obs, "armies": armies, **self.counts()}

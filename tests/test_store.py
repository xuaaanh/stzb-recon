"""进库：游标增量、幂等、档案内容、与 warroom 参照实现一致（PLAN §7.1）。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from stzb_auto import protocol, stack, store
from stzb_auto.vendor import lineups as vendor_lineups
from stzb_auto.vendor import reports as vendor_reports

from . import support


class IngestTest(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db = support.temp_store(self._tmp.name)

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def test_xp_upgrade_rebuilds_existing_index_only_once(self):
        tables = support.tables()
        self.db.ingest(support.PROBE, tables)
        old = self.db.counts()
        self.db.db.execute("DELETE FROM teams")
        self.db.refresh_xp_index(tables)
        self.assertEqual(self.db.counts(), old)
        before = self.db.db.total_changes
        self.db.refresh_xp_index(tables)
        self.assertEqual(self.db.db.total_changes, before)

    def test_counts_and_schema(self) -> None:
        result = self.db.ingest(support.PROBE, support.tables())
        self.assertEqual(sorted(result["reports"]), [6274068, 6274069, 6274070, 6274071])
        self.assertEqual(result["observations"], 8)
        self.assertEqual(result["problems"], [])
        self.assertEqual(self.db.stats(),
                         {"reports": 4, "observations": 8, "armies": 0, "players": 4, "teams": 6})
        tables = {row[0] for row in self.db.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"reports", "lineup_obs", "armies", "army_history",
                         "lineup_fix", "cursors", "settings", "players", "teams"} <= tables)

    def test_ingest_reports_frames_seen_and_deltas(self) -> None:
        first = self.db.ingest(support.PROBE, support.tables())
        self.assertGreater(first["frames"], 0)
        self.assertEqual(first["seen"], 4)          # 新帧里 4 份战报
        self.assertEqual(first["partial"], [])      # 样本两侧都是三将
        self.assertEqual((first["players"], first["teams"]), (4, 6))
        again = self.db.ingest(support.PROBE, support.tables())
        self.assertEqual((again["frames"], again["seen"], again["reports"],
                          again["players"], again["teams"]), (0, 0, [], 0, 0))

    def test_second_run_is_a_no_op(self) -> None:
        self.db.ingest(support.PROBE, support.tables())
        again = self.db.ingest(support.PROBE, support.tables())
        self.assertEqual(again["reports"], [])
        self.assertEqual(again["observations"], 0)
        self.assertEqual(self.db.stats()["observations"], 8)

    def test_cursor_only_reads_new_lines(self) -> None:
        folder = self.tmp / "probe"
        (folder / "messages").mkdir(parents=True)
        source = support.PROBE / "messages" / "0x005C.jsonl"
        lines = source.read_text(encoding="utf-8").splitlines(keepends=True)
        target = folder / "messages" / "0x005C.jsonl"
        target.write_text(lines[0], encoding="utf-8")

        first = self.db.ingest(folder, support.tables())
        self.assertEqual(len(first["reports"]), 2)

        with target.open("a", encoding="utf-8") as handle:
            handle.write(lines[1])
        second = self.db.ingest(folder, support.tables())
        self.assertEqual(len(second["reports"]), 2)
        self.assertEqual(self.db.stats()["reports"], 4)

    def test_cursor_is_per_directory(self) -> None:
        """G9：两个目录里的同名抓包文件各记各的偏移（以前会接着另一个目录读）。"""

        def write(folder: Path, battle_id: int) -> None:
            (folder / "messages").mkdir(parents=True)
            report = {"battle_id": battle_id, "wid": 686378, "time": 1700000000,
                      "attack_name": f"甲{battle_id}", "defend_name": f"乙{battle_id}"}
            (folder / "messages" / "0x005C.jsonl").write_text(
                json.dumps({"t": 1700000000, "id": "0x005C", "d": "S", "body": report},
                           ensure_ascii=False) + "\n", encoding="utf-8")

        first, second = self.tmp / "dump_a", self.tmp / "dump_b"
        write(first, 7000011)
        write(second, 7000022)
        self.assertEqual(self.db.ingest(first, support.tables())["reports"], [7000011])
        # 同名文件、不同目录：第二次若还按文件名记，会从 dump_a 的偏移接着读 → 读到空
        self.assertEqual(self.db.ingest(second, support.tables())["reports"], [7000022])

    def test_legacy_cursor_table_is_recreated(self) -> None:
        """老库（`cursors(file, offset)`）打开时换成 path 键，旧偏移丢弃 → 整份重读一遍。"""
        legacy = self.tmp / "legacy.sqlite"
        raw = sqlite3.connect(str(legacy))
        raw.execute("CREATE TABLE cursors (file TEXT PRIMARY KEY, offset INTEGER NOT NULL)")
        raw.execute("INSERT INTO cursors VALUES ('0x005C.jsonl', 999999)")
        raw.commit()
        raw.close()

        db = store.Store(legacy)
        try:
            columns = [row["name"] for row in db.db.execute("PRAGMA table_info(cursors)")]
            self.assertEqual(columns, ["path", "offset"])
            self.assertEqual(
                db.db.execute("SELECT count(*) AS n FROM cursors").fetchone()["n"], 0)
            result = db.ingest(support.PROBE, support.tables())  # 从 0 读，不会被 999999 跳过
            self.assertEqual(len(result["reports"]), 4)
        finally:
            db.close()

    def test_half_written_line_waits(self) -> None:
        folder = self.tmp / "probe"
        (folder / "messages").mkdir(parents=True)
        source = support.PROBE / "messages" / "0x005C.jsonl"
        text = source.read_text(encoding="utf-8")
        first, second = text.splitlines(keepends=True)
        target = folder / "messages" / "0x005C.jsonl"
        cut = len(second) // 2
        target.write_text(first + second[:cut], encoding="utf-8")

        self.assertEqual(len(self.db.ingest(folder, support.tables())["reports"]), 2)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(second[cut:])
        self.assertEqual(len(self.db.ingest(folder, support.tables())["reports"]), 2)
        self.assertEqual(self.db.stats()["reports"], 4)

    def test_missing_messages_folder(self) -> None:
        result = self.db.ingest(self.tmp / "nope", support.tables())
        self.assertEqual(result["reports"], [])
        self.assertTrue(result["problems"])

    def test_report_payload(self) -> None:
        self.db.ingest(support.PROBE, support.tables())
        data = self.db.report(6274068)
        self.assertIsNotNone(data)
        self.assertEqual(data["attack_name"], "测试丨角色甲")
        self.assertEqual(data["attack_union"], "示例同盟甲")
        self.assertEqual(len(data["sides"]["attack"]), 3)
        self.assertEqual(len(data["sides"]["defend"]), 3)
        self.assertEqual(data["sides"]["attack"][0]["hero_id"], 100024)
        self.assertEqual(data["sides"]["attack"][0]["gear"]["affix"]["name"], "筹算")

    def test_reports_list_is_newest_first(self) -> None:
        self.db.ingest(support.PROBE, support.tables())
        self.assertEqual([row["battle_id"] for row in self.db.reports()],
                         [6274071, 6274070, 6274069, 6274068])

    def test_defend_order_setting(self) -> None:
        self.db.set_setting(store.SETTING_DEFEND_ORDER, "reverse")
        self.assertEqual(self.db.defend_order(), "reverse")
        self.db.ingest(support.PROBE, support.tables())
        data = self.db.report(6274068)
        self.assertEqual([hero["redness"] for hero in data["sides"]["defend"]], [0, 2, 3])
        self.assertEqual([hero["redness"] for hero in data["sides"]["attack"]], [5, 0, 0])

    def test_observations_keep_advance_evidence(self) -> None:
        self.db.ingest(support.PROBE, support.tables())
        obs = {(row["battle_id"], row["side"]): row for row in self.db.observations()}
        # 存的是去掉空槽后的三行原始数字（守方行序待锁时靠它复核）
        self.assertEqual([row[0] for row in obs[(6274068, "attack")]["advance"]], [5, 0, 0])
        self.assertEqual([row[0] for row in obs[(6274068, "defend")]["advance"]], [3, 2, 0])


class VendorParityTest(unittest.TestCase):
    """与 warroom 的读取结果逐将比对：名字/等级/兵力/兵种（PLAN M1 验收）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db = support.temp_store(cls._tmp.name)
        cls.db.ingest(support.PROBE, support.tables())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        cls._tmp.cleanup()

    def test_heroes_match_reference_implementation(self) -> None:
        raw = vendor_reports.read(support.PROBE)
        for battle_id, report in raw.items():
            data = self.db.report(battle_id)
            for side in ("attack", "defend"):
                ours = [(hero["name"], hero["level"], hero["troops"], hero["unit"])
                        for hero in data["sides"][side]]
                theirs = [(hero["name"], hero["level"], hero["troops"], hero["unit"])
                          for hero in vendor_reports.army(report, side)]
                self.assertEqual(ours, theirs, f"{battle_id}/{side}")

    def test_skills_match_reference_implementation(self) -> None:
        raw = vendor_reports.read(support.PROBE)
        for battle_id, report in raw.items():
            data = self.db.report(battle_id)
            for side in ("attack", "defend"):
                ours = [[skill["name"] for skill in hero["skills"]]
                        for hero in data["sides"][side]]
                theirs = [hero["skills"] for hero in vendor_reports.army(report, side)]
                self.assertEqual(ours, theirs, f"{battle_id}/{side}")

    def test_lineup_index_matches_reference(self) -> None:
        by_units, by_player, by_player_units = self.db.lineup_index()
        ref_units, ref_player, ref_player_units = vendor_lineups.learn(support.PROBE)
        # 上游保留全部三将。应用只纳入能唯一匹配本地五星库的队伍。
        for index in (ref_units, ref_player, ref_player_units):
            for key, entries in list(index.items()):
                for lineup in list(entries):
                    if "程昱" in lineup or "100823" in lineup:
                        del entries[lineup]
                if not entries:
                    del index[key]
        self.assertEqual(set(by_units), set(ref_units))
        for key, counter in ref_units.items():
            self.assertEqual(dict(by_units[key]), dict(counter), f"兵种组合 {key}")
        self.assertEqual(set(by_player), set(ref_player))
        for key, counter in ref_player.items():
            self.assertEqual(dict(by_player[key]), dict(counter), f"玩家 {key}")
        self.assertEqual(set(by_player_units), set(ref_player_units))

    def test_army_units_and_hp_agree(self) -> None:
        raw = vendor_reports.read(support.PROBE)
        for battle_id, report in raw.items():
            parsed = protocol.parse(report)
            for side in ("attack", "defend"):
                ours = [hero["unit_id"] for hero in parsed["sides"][side]]
                # 6292852 中军空缺。vendor.unit_ids 按有效人数截断，丢了前锋。
                # 逐原始将位取参考值，保留中间空槽的下标。
                positions = [i for i, text in enumerate(
                    (report.get(f"{side}_all_hero_info") or "").strip(";").split(";"))
                    if text and int(text.split(",")[0])]
                theirs = [vendor_reports._unit(report, side, i) for i in positions]
                # 参照实现在守方只有 3 位时会给 None（它要求 4 位），那种情况只比我们非空的
                if all(value is not None for value in theirs):
                    self.assertEqual(ours, theirs, f"{battle_id}/{side}")
                else:
                    self.assertTrue(ours, f"{battle_id}/{side} 我们应能读出兵种")
            self.assertEqual(protocol.check_totals(parsed, report), [], battle_id)

    def test_empty_middle_keeps_front_unit(self):
        report = {"attack_all_hero_info": "100841,44,6241,0,3529;0,0,0,0,0;100703,44,3481,0,1950;",
                  "attack_hero_type": "0,23,0,32,"}
        self.assertEqual([h["unit_id"] for h in protocol.heroes(report, "attack")], [23, 32])


class ArmyStoreTest(unittest.TestCase):
    """部队进库、回落查询、人工确认阵容（M2）。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = support.temp_store(self._tmp.name)

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def _army(self, army_id: int, user: int, home: int, is_stay: int | None = 1) -> stack.Army:
        row = [0] * 33
        row[1] = user
        row[2] = home
        row[3] = home
        row[5] = 100
        row[9] = 14
        row[16] = "3,23;2,32;3,23;"
        row[23] = 90
        one = stack.from_compact(army_id, row, 200.0)
        if is_stay is not None:
            one.staying, one.state_src = bool(is_stay), stack.STATE_IS_STAY
        return one

    def test_put_armies_writes_state_and_history(self) -> None:
        self.assertEqual(self.db.put_armies([self._army(1, 101, 6860378)], 200.0), 1)
        rows = self.db.armies_at(6860378)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["units_key"], "23,23,32")
        self.assertEqual(rows[0]["units_text"], "轻骑兵/禁卫/轻骑兵")
        self.assertEqual(rows[0]["reside_time"], 90)
        self.assertEqual(rows[0]["staying"], 1)
        self.assertEqual(self.db.stats()["armies"], 1)

        self.db.put_armies([self._army(1, 101, 6860378)], 260.0)  # 再见一次
        self.assertEqual(self.db.stats()["armies"], 1)             # 状态表只有一行
        history = self.db.db.execute("SELECT count(*) AS n FROM army_history").fetchone()["n"]
        self.assertEqual(history, 2)                               # 流水两行
        self.assertEqual(self.db.armies_at(6860378)[0]["last_seen"], 260.0)

    def test_armies_at_only_returns_related_tiles(self) -> None:
        self.db.put_armies([self._army(1, 101, 6860378), self._army(2, 102, 5120233)], 200.0)
        self.assertEqual([row["army_id"] for row in self.db.armies_at(6860378)], [1])
        self.assertEqual([row["army_id"] for row in self.db.armies_at(5120233)], [2])
        self.assertEqual(self.db.armies_at(1), [])

    def test_fixed_lineups(self) -> None:
        self.assertEqual(self.db.fixed_lineups(), {})
        self.db.set_fix("测试丨戊队", "11,23,23", ["张辽", "曹操", "诸葛亮"])
        self.assertEqual(self.db.fixed_lineups(),
                         {("测试丨戊队", "11,23,23"): "张辽/曹操/诸葛亮"})


class PlayerTeamTest(unittest.TestCase):
    """玩家 / 队伍两张派生表（M4.5：同盟战报读进来以后「谁有几支队」能直接查）。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db = support.temp_store(self._tmp.name)
        self.db.ingest(support.PROBE, support.tables())

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def test_players_and_teams_come_from_reports(self) -> None:
        players = {row["player"]: row for row in self.db.player_rows()}
        self.assertEqual(players["测试丨角色甲"]["union_name"], "示例同盟甲")
        self.assertEqual(players["测试丨角色甲"]["reports"], 1)
        self.assertEqual(players["角色乙"]["reports"], 3)

        teams = self.db.team_rows("角色乙")
        self.assertEqual(len(teams), 2)   # 程昱混队不进五星索引
        newest = teams[0]                                     # 按最近见到排
        self.assertEqual((newest["units_key"], newest["lineup_key"]),
                         ("11,23,23", "张辽/曹操/诸葛亮"))
        self.assertEqual((newest["battle_id"], newest["side"]), (6274071, "attack"))

    def test_two_hero_side_counts_as_player_but_not_team(self) -> None:
        """2 将守军 / 空要塞这种对局：记玩家，不算一支「队伍」（与 resolver 同口径）。"""
        self.db.db.execute(
            "INSERT INTO reports (battle_id, time, attack_name, defend_name)"
            " VALUES (7000002, 1700000000, '张三', '李四')")
        for side, player, names, units in (
                ("attack", "张三", ["荀彧", "司马懿", "曹操"], "11,23,23"),
                ("defend", "李四", ["丁", "戊"], "11,23")):
            self.db.db.execute(
                "INSERT INTO lineup_obs (battle_id, side, player, units_key, lineup_key, at,"
                " heroes_json) VALUES (7000002, ?, ?, ?, ?, 1700000000, ?)",
                (side, player, units, "/".join(names),
                 json.dumps(self.db.report(6274068)["sides"]["attack"][:len(names)], ensure_ascii=False)))
        self.db.db.commit()
        self.db.rebuild_teams()

        self.assertEqual(self.db.counts()["teams"], 7)        # 六支五星样本 + 合格攻方
        self.assertEqual(len(self.db.team_rows("张三")), 1)
        self.assertEqual(self.db.team_rows("李四"), [])
        self.assertIn("李四", [row["player"] for row in self.db.player_rows()])

    def test_rebuild_is_idempotent(self) -> None:
        first = self.db.rebuild_teams()
        second = self.db.rebuild_teams()
        self.assertEqual(first, {"players": 4, "teams": 6})
        self.assertEqual(second, first)

    def test_summary_only_report_keeps_the_player_but_no_team(self) -> None:
        folder = self.tmp / "summary"
        (folder / "messages").mkdir(parents=True)
        report = {"battle_id": 7000001, "wid": 686378, "wid_name": "战场", "time": 1700000000,
                  "result": 1, "fight_type": 1,
                  "attack_name": "只露过脸的甲", "attack_union_name": "同盟A",
                  "defend_name": "只露过脸的乙", "defend_union_name": "同盟B"}
        # 文件名随便：`found` 是按结构认战报的，不看消息 id
        (folder / "messages" / "0x00AA.jsonl").write_text(
            json.dumps({"t": 1700000000, "id": "0x00AA", "d": "S", "body": report},
                       ensure_ascii=False) + "\n", encoding="utf-8")

        result = self.db.ingest(folder, support.tables())
        self.assertEqual(result["partial"], [7000001])        # 只有摘要，没有三将
        self.assertEqual(result["observations"], 0)            # 两侧都没有三将 → 没有档案行
        self.assertEqual((result["players"], result["teams"]), (2, 0))
        names = [row["player"] for row in self.db.player_rows()]
        self.assertIn("只露过脸的甲", names)                   # 玩家照样记下
        self.assertEqual([row for row in self.db.team_rows() if row["battle_id"] == 7000001], [])


if __name__ == "__main__":
    unittest.main()

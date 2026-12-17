"""sim 模式（M3）：同种子同结果、镜像保留平局、三条对手入口、并行、缺口报错。

需要引擎桥；没有引擎时整类跳过（与 `test_skilllevels` 同口径）。
"""

from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from stzb_auto import bridge, sim, store, teams

from . import support


def make_team(name: str = "甲") -> dict:
    """荀彧魏骑（与 6274068 攻方同三将）：全部对得上引擎。"""
    def slot(hero: str, skills: list[str], troop: str, redness: int = 0) -> dict:
        return {"heroId": hero, "level": 41, "redness": redness, "secondaryTroop": troop,
                "skills": [{"id": skill, "level": 10} for skill in skills],
                "mainSkillLevel": 10}

    return {"name": name, "morale": 120, "slots": [
        slot("h24", ["heneishize", "zhongmou_buxie"], "轻骑兵", 5),
        slot("h807", ["jiuzhan_shumou", "shenbing_tianjiang"], "禁卫"),
        slot("h23", ["yifudangguan", "fanji_zhence"], "轻骑兵"),
    ]}


def no_ask(_prompt: str) -> str:
    raise AssertionError("非交互模式不该问问题")


class SimTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        try:
            bridge.shared().ping()
        except bridge.BridgeError as exc:
            raise unittest.SkipTest(f"引擎桥不可用：{exc}") from None
        cls.tables = support.tables()

    @classmethod
    def tearDownClass(cls) -> None:
        bridge.close_shared()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.db = self.folder / "stzb.sqlite"
        self.name = "甲"
        teams.save(make_team(self.name), self.folder)
        self.enemy_path = self.folder / "敌队.json"
        self.enemy_path.write_text(json.dumps(make_team("敌队"), ensure_ascii=False), encoding="utf-8")
        with store.Store(self.db) as db:
            db.ingest(support.PROBE, self.tables)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ---- 工具 ---------------------------------------------------------

    def options(self, **kwargs) -> sim.Options:
        base = dict(db=self.db, teams_dir=self.folder, runs=60)
        base.update(kwargs)
        return sim.Options(**base)

    def results(self, mine: list[str] | None = None, **kwargs) -> list[dict]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = sim.run(mine or [self.name], self.options(as_json=True, **kwargs), ask=no_ask)
        self.assertEqual(code, 0, buffer.getvalue())
        return json.loads(buffer.getvalue())["results"]

    # ---- 口径 ---------------------------------------------------------

    def test_same_seed_gives_the_same_numbers(self) -> None:
        first = self.results(enemy_json=str(self.enemy_path), runs=80)
        second = self.results(enemy_json=str(self.enemy_path), runs=80)
        self.assertNotIn("error", first[0], first[0])
        for key in ("win", "loss", "draw", "winRate", "avgRounds"):
            self.assertEqual(first[0][key], second[0][key], key)

    def test_partial_points_reach_both_sides_without_changing_saved_team(self) -> None:
        t = make_team()
        t["slots"][2].update(level=50, add={"speed": 5})
        with store.Store(self.db) as db:
            row, = sim.prepare_batch([t], (t, "镜像", []), self.options(), self.tables, db, {})
        for side in ("mine", "enemy"):
            self.assertEqual(row["payload"][side]["slots"][2]["add"], {"speed": 5, "strategy": 45})
        self.assertEqual(t["slots"][2]["add"], {"speed": 5})

    def test_saved_direction_stays_local_to_team_in_mirror_match(self) -> None:
        mine = make_team()
        mine["slots"][2].update(level=50, add={"speed": 5})
        enemy = copy.deepcopy(mine)
        mine["slots"][2]["pointStat"] = "defense"
        teams.save(mine, self.folder)
        loaded = teams.load(mine["name"], self.folder)
        with store.Store(self.db) as db:
            row, = sim.prepare_batch([loaded], (enemy, "镜像", []), self.options(), self.tables, db, {})
            self.assertEqual(db.point_fixes(), {})
        self.assertEqual(row["payload"]["mine"]["slots"][2]["add"], {"speed": 5, "defense": 45})
        self.assertEqual(row["payload"]["enemy"]["slots"][2]["add"], {"speed": 5, "strategy": 45})

    def test_mirror_match_preserves_engine_draws(self) -> None:
        result = self.results(enemy_json=str(self.enemy_path), runs=200)[0]
        self.assertNotIn("error", result, result)
        self.assertEqual(result["runs"], 200)
        self.assertEqual(result["win"] + result["loss"] + result["draw"], 200)
        self.assertEqual((result["win"], result["loss"], result["draw"]), (66, 84, 50))
        self.assertEqual(result["winRate"], 66 / 200)

    def test_rotating_rounds_use_raw_outcomes_and_our_side(self) -> None:
        mine, enemy = make_team(), make_team()
        enemy["slots"][0]["troops"] = 1100
        engine = bridge.shared()
        runs, seed = 13, 109
        results = engine.request("simulate", mine=mine, enemy=enemy, runs=runs, seed=seed)
        outcomes = []
        for index in range(runs):
            left, right = (mine, enemy) if index % 2 == 0 else (enemy, mine)
            row, = engine.request("backtest", mine=left, enemy=right, runs=1, seed=seed+index)["samples"]
            outcomes.append(row[0] if index % 2 == 0 else -row[0])
        self.assertEqual([results[k] for k in ("win", "loss", "draw")],
                         [outcomes.count(x) for x in (1, -1, 0)])
        self.assertEqual(results["winRate"], outcomes.count(1) / runs)

    # ---- 三条入口 -----------------------------------------------------

    def test_enemy_from_json_file(self) -> None:
        result = self.results(enemy_json=str(self.enemy_path))[0]
        self.assertEqual(result["mine"], self.name)
        self.assertEqual(result["enemy"], "JSON 敌队.json")
        self.assertGreater(result["winRate"], 0.0)
        self.assertEqual(result["troops"]["mine"]["mode"], "full")

    def test_enemy_from_library_report(self) -> None:
        result = self.results(enemy_battle=6274068, enemy_side="attack")[0]
        self.assertNotIn("error", result, result)
        self.assertIn("战报6274068", result["enemy"])
        self.assertIn("测试丨角色甲", result["enemy"])

    def test_enemy_points_default_to_one_stat_and_are_marked(self) -> None:
        result = self.results(enemy_battle=6274068)[0]
        infos = {info["heroId"]: info for info in result["points"]["enemy"]}
        self.assertEqual(infos["h24"]["stat"], "strategy")       # 成长最高
        self.assertEqual(infos["h24"]["points"], 90)             # 41 级 5 红男
        self.assertEqual(infos["h23"]["stat"], "strategy")       # 曹操：引擎预设谋略
        self.assertEqual(infos["h23"]["basis"], "引擎预设")
        self.assertTrue(all(info["source"] == "假设" for info in infos.values()))

    def test_point_cache_overrides_the_default(self) -> None:
        with store.Store(self.db) as db:
            db.set_point_fix("h24", "attack")
        result = self.results(enemy_battle=6274068)[0]
        h24 = next(info for info in result["points"]["enemy"] if info["heroId"] == "h24")
        self.assertEqual((h24["stat"], h24["source"], h24["points"]), ("attack", "缓存", 90))

    def test_enemy_from_library_keeps_report_troops_with_actual(self) -> None:
        result = self.results(enemy_battle=6274068, troops="actual")[0]
        self.assertEqual(result["troops"]["enemy"]["mode"], "actual")
        self.assertEqual(result["troops"]["enemy"]["troops"], [10100, 9100, 9100])
        self.assertIn("没有战报兵力", result["troops"]["mine"]["text"])

    def test_custom_troop_totals_are_independent_and_default_full(self) -> None:
        other = make_team()
        other["slots"][0]["troops"] = 123
        with store.Store(self.db) as db:
            for mine, enemy in [("full", "full"), ("full", "9000"), ("12000", "full"), ("20000", "18000")]:
                row, = sim.prepare_batch([other], (other, "对手", []),
                                         self.options(troops=mine, enemy_troops=enemy), self.tables, db, {})
                for side, strength in [("mine", mine), ("enemy", enemy)]:
                    slots = row["payload"][side]["slots"]
                    if strength == "full":
                        self.assertFalse(any("troops" in s for s in slots))
                    else:
                        self.assertEqual(sum(s["troops"] for s in slots), int(strength))
            self.assertEqual(other["slots"][0]["troops"], 123)
        for invalid in ("actual", 0, 2, -1, 4.5):
            with self.assertRaises(ValueError):
                sim.checked_troops(invalid)

    def test_enemy_hand_entered(self) -> None:
        answers = iter([
            "1",                                                  # 对手来源：手输
            "h24", "", "", "轻骑兵", "河内世泽 众谋不懈", "", "",
            "h807", "", "", "禁卫", "久战熟谋 神兵天降", "", "",
            "h23", "", "", "轻骑兵", "一夫当关 反计之策", "", "",
            "",                                                   # 士气
            "1", "2", "3",                                        # 三个将的加点方向
            "q",                                                  # 不再来一次
        ])
        said: list[str] = []
        with redirect_stdout(io.StringIO()):
            code = sim.run([self.name], self.options(runs=40),
                           ask=lambda _prompt: next(answers), tell=said.append)
        self.assertEqual(code, 0)
        text = "\n".join(said)
        self.assertIn("对手 手输对手", text)
        self.assertIn("胜率", text)
        self.assertIn("胜 / 负 / 平", text)

    # ---- 校验 / 并行 --------------------------------------------------

    def test_missing_hero_blocks_before_the_engine(self) -> None:
        broken = make_team("坏队")
        broken["slots"][0]["heroId"] = "h9999"
        teams.save(broken, self.folder)
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = sim.run(["坏队"], self.options(as_json=True,
                                                  enemy_json=str(self.enemy_path)), ask=no_ask)
        self.assertEqual(code, 0, buffer.getvalue())
        result = json.loads(buffer.getvalue())["results"][0]
        self.assertIn("缺武将：h9999", result["error"])
        self.assertIn("[不可模拟]", result["error"])

    def test_parallel_matches_serial(self) -> None:
        teams.save(make_team("乙"), self.folder)
        serial = self.results(mine=["甲", "乙"], enemy_json=str(self.enemy_path), runs=40, jobs=1)
        parallel = self.results(mine=["甲", "乙"], enemy_json=str(self.enemy_path), runs=40, jobs=2)
        by_name = {result["mine"]: result for result in parallel}
        self.assertEqual(len(parallel), 2)
        for result in serial:
            other = by_name[result["mine"]]
            for key in ("win", "loss", "draw", "winRate"):
                self.assertEqual(result[key], other[key], f"{result['mine']} {key}")

    # ---- 模式互切（M4）-----------------------------------------------

    def test_m_switches_to_fight(self) -> None:
        answers = iter(["m"])
        with redirect_stdout(io.StringIO()):
            code = sim.run([self.name], self.options(), ask=lambda _prompt: next(answers),
                           tell=lambda _line: None, switch=True)
        self.assertEqual(code, sim.SWITCH_FIGHT)

    def test_m_without_switch_is_not_a_switch(self) -> None:
        answers = iter(["m", "q"])   # 不认识 m → 重问 → q 退出
        said: list[str] = []
        with redirect_stdout(io.StringIO()):
            code = sim.run([self.name], self.options(), ask=lambda _prompt: next(answers),
                           tell=said.append, switch=False)
        self.assertEqual(code, 0)
        self.assertIn("输入 1 / 2 / 3。", "\n".join(said))


class BridgeValidationTest(unittest.TestCase):
    """桥侧最后一道闸：未知 id 整批列出，不静默丢（PLAN §4.6）。"""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            bridge.shared().ping()
        except bridge.BridgeError as exc:
            raise unittest.SkipTest(f"引擎桥不可用：{exc}") from None

    @classmethod
    def tearDownClass(cls) -> None:
        bridge.close_shared()

    def test_all_unknown_ids_are_listed_together(self) -> None:
        good = make_team()
        bad = copy.deepcopy(good)
        bad["slots"][0]["heroId"] = "h9999"
        bad["slots"][1]["skills"][0] = {"id": "no_such_skill", "level": 10}
        bad["slots"][2]["treasure"] = {"treasureId": 99999, "level": 10}
        with self.assertRaises(bridge.BridgeError) as caught:
            bridge.shared().simulate(bad, good, runs=10)
        text = str(caught.exception)
        for piece in ("缺武将：h9999", "缺战法：no_such_skill", "缺宝物：99999", "3 项"):
            self.assertIn(piece, text)

    def test_runs_out_of_range_is_rejected(self) -> None:
        good = make_team()
        with self.assertRaises(bridge.BridgeError) as caught:
            bridge.shared().simulate(good, good, runs=0)
        self.assertIn("场次", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

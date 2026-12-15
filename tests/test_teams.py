"""队伍：交互式新建、战报档案 → 队伍、兵力口径（PLAN §4.7 / §4.8）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from stzb_auto import profiles, protocol, teams, validate

from . import support


def scripted(answers: list[str]):
    """按顺序喂答案的假 `input`。"""
    iterator = iter(answers)

    def ask(_prompt: str) -> str:
        return next(iterator)

    return ask


def hero_block(hero: str, skills: str = "", troop: str = "", treasure: str = "",
               points_answer: str = "3") -> list[str]:
    """向导里一个将的固定 8 个问题：武将/等级/红度/加点/兵种/战法/主战法等级/宝物。"""
    return [hero, "", "", points_answer, troop, skills, "", treasure]


class WizardTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = support.tables()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_wizard_builds_and_saves_a_valid_team(self) -> None:
        answers = ["测试队"]
        answers += hero_block("h24", "河内世泽 众谋不懈", "轻骑兵")  # 宝物留空
        answers += hero_block("h807", "久战熟谋 神兵天降", "禁卫")
        answers += hero_block("h23", "一夫当关 反计之策", "轻骑兵")
        answers += ["120"]                                        # 士气
        said: list[str] = []
        team = teams.wizard(tables=self.tables, ask=scripted(answers),
                            tell=said.append, folder=self.folder)

        self.assertIsNotNone(team)
        self.assertEqual(team["morale"], 120)
        self.assertEqual([slot["heroId"] for slot in team["slots"]], ["h24", "h807", "h23"])
        self.assertEqual(team["slots"][0]["skills"],
                         [{"id": "heneishize", "level": 10},
                          {"id": "zhongmou_buxie", "level": 10}])
        self.assertEqual(team["slots"][0]["secondaryTroop"], "轻骑兵")
        self.assertEqual(team["slots"][0]["add"], {"strategy": 40})  # 40 级男 = 4×10
        self.assertNotIn("treasure", team["slots"][0])
        self.assertTrue((self.folder / "测试队.json").is_file())
        self.assertTrue(validate.validate_team(team, self.tables).ok)
        self.assertIn("荀彧40(0红)", teams.describe(team, self.tables))
        self.assertTrue(any("已保存" in line for line in said))

    def test_wizard_accepts_treasure_with_affix(self) -> None:
        answers = ["带宝物"]
        answers += hero_block("h24", "河内世泽", "轻骑兵", "游飘") + ["", "筹算", "10"]
        answers += hero_block("h807", "", "禁卫")
        answers += hero_block("h23", "", "轻骑兵")
        answers += [""]
        team = teams.wizard(tables=self.tables, ask=scripted(answers),
                            tell=lambda _line: None, folder=self.folder)
        self.assertEqual(team["slots"][0]["treasure"],
                         {"treasureId": 1051, "level": 10,
                          "affix": {"name": "筹算", "value": 10}})

    def test_ambiguous_hero_name_asks_for_id(self) -> None:
        # 「荀彧」在引擎里有两个（h24 魏 / h794 汉），必须给候选并重问
        answers = ["歧义队"]
        answers += ["荀彧", "h24", "", "", "3", "轻骑兵", "", "", ""]
        answers += hero_block("h807", "", "禁卫")
        answers += hero_block("h23", "", "轻骑兵")
        answers += [""]
        said: list[str] = []
        team = teams.wizard(tables=self.tables, ask=scripted(answers),
                            tell=said.append, folder=self.folder)
        self.assertEqual(team["slots"][0]["heroId"], "h24")
        self.assertTrue(any("同名将" in line and "h794" in line for line in said))

    def test_find_hero_by_game_id_resolves_skin(self) -> None:
        hero, why = teams.find_hero(self.tables, "100024")
        self.assertEqual(hero["id"], "h24")
        self.assertIn("主战法", why)


class ArchiveToTeamTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = support.tables()
        cls.parsed = profiles.archive(protocol.parse(support.report(6274068)), cls.tables)

    def test_attack_side_becomes_a_simulatable_team(self) -> None:
        team, notes = teams.from_archive(self.parsed["heroes"]["attack"], self.tables, "敌")
        self.assertEqual([slot["heroId"] for slot in team["slots"]], ["h24", "h807", "h23"])
        # 主战法（驱虎吞狼）不进 extras，等级另存
        first = team["slots"][0]
        self.assertNotIn("quhu_tunlang", [skill["id"] for skill in first["skills"]])
        self.assertEqual(first["mainSkillLevel"], 10)
        self.assertEqual(first["treasure"]["treasureId"], 1051)
        self.assertEqual(first["treasure"]["affix"]["name"], "筹算")
        self.assertEqual(first["treasure"]["affix"]["grade"], 3)
        self.assertEqual(first["treasure"]["affix"]["value"], 7)
        self.assertEqual(first["troops"], 10100)
        self.assertEqual(len(first["skills"]), 2)
        self.assertEqual(notes, [])
        report = validate.validate_team(team, self.tables, label="敌方")
        self.assertTrue(report.ok, report.lines())
        self.assertFalse(any("不在官方区间" in w.text for w in report.warnings))

    def test_missing_hero_is_reported_by_name(self) -> None:
        defend = protocol.parse(support.report(6274071))["sides"]["defend"]
        team, _notes = teams.from_archive(defend, self.tables, "敌")
        report = validate.validate_team(team, self.tables, label="敌方")
        self.assertFalse(report.ok)
        self.assertIn("100823", "\n".join(report.lines()))

    def test_defend_slots_without_main_skill_are_trimmed_with_a_note(self) -> None:
        defend = protocol.parse(support.report(6274071))["sides"]["defend"]
        team, notes = teams.from_archive(defend, self.tables, "敌")
        for slot in team["slots"]:
            self.assertLessEqual(len(slot["skills"]), 2)
        self.assertTrue(any("没有主战法" in note for note in notes), notes)


class TroopsTest(unittest.TestCase):

    def setUp(self) -> None:
        self.team = {"name": "甲", "slots": [
            {"heroId": "h24", "level": 41, "redness": 5, "troops": 10100},
            {"heroId": "h807", "level": 41, "redness": 0, "troops": 9100},
            {"heroId": "h23", "level": 41, "redness": 0, "troops": 9100},
        ]}

    def test_full_drops_troops_so_engine_computes_capacity(self) -> None:
        ready, info = teams.apply_troops(self.team, "full")
        self.assertTrue(all("troops" not in slot for slot in ready["slots"]))
        self.assertEqual(info["mode"], "full")
        self.assertEqual(info["troops"], [10100, 9100, 9100])
        self.assertIn("满编 10100/9100/9100", info["text"])
        # 原队伍不被改
        self.assertIn("troops", self.team["slots"][0])

    def test_actual_keeps_report_numbers_and_fills_the_missing(self) -> None:
        self.team["slots"][2].pop("troops")
        ready, info = teams.apply_troops(self.team, "actual")
        self.assertEqual(info["troops"], [10100, 9100, 9100])
        self.assertNotIn("troops", ready["slots"][2])
        self.assertIn("前锋 没有战报兵力", info["text"])

    def test_total_is_split_by_capacity(self) -> None:
        ready, info = teams.apply_troops(self.team, "full", 27000)
        numbers = [slot["troops"] for slot in ready["slots"]]
        self.assertEqual(sum(numbers), 27000)
        self.assertGreaterEqual(numbers[0], numbers[1])  # 大营满编最多，摊得也最多
        self.assertEqual(info["troops"], numbers)

    def test_bad_total_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            teams.apply_troops(self.team, "full", 0)


class SaveTest(unittest.TestCase):

    def test_save_strips_private_keys_and_uses_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            team = {"name": "有/斜杠", "_path": "x", "slots": []}
            path = teams.save(team, tmp)
            self.assertEqual(path.name, "有_斜杠.json")
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            self.assertNotIn("_path", data)
            self.assertEqual(data["name"], "有_斜杠")


if __name__ == "__main__":
    unittest.main()

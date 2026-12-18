"""名字桥：游戏 id ↔ 引擎 id（同名多将必须靠主战法/费用/射程/兵种消歧，消不了就报歧义）。"""

from __future__ import annotations

import unittest

from stzb_auto import profiles

from . import support


class HeroBridgeTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables: profiles.Tables = support.tables()

    def test_same_name_different_version(self) -> None:
        # 荀彧：100024（魏骑·驱虎吞狼）与 100794（汉步·举贤决机）必须分到不同的引擎将
        self.assertEqual(self.tables.resolve_hero(100024)["engine"], "h24")
        self.assertEqual(self.tables.resolve_hero(100794)["engine"], "h794")
        self.assertNotEqual(self.tables.resolve_hero(100024)["engine"],
                            self.tables.resolve_hero(100794)["engine"])

    def test_three_way_ambiguity_resolved_by_main_skill(self) -> None:
        self.assertEqual(self.tables.resolve_hero(100807)["engine"], "h807")  # 司马懿·其徐如林
        self.assertEqual(self.tables.resolve_hero(100472)["engine"], "h472")  # 司马懿·破凰
        self.assertEqual(self.tables.resolve_hero(100023)["engine"], "h23")   # 曹操·魏武之世

    def test_xp_id_name_and_main_skill_must_match(self):
        xp = dict(id="h787", name="XP程昱", mainSkillName="审时定计")
        tables = profiles.Tables(heroes=[xp], skills=[])
        self.assertEqual(tables.resolve_hero(100787)["engine"], "h787")
        for changed in (dict(id="h788"), dict(mainSkillName="其他"), dict(name="XP周瑜")):
            bad = profiles.Tables(heroes=[{**xp, **changed}], skills=[])
            self.assertIsNone(bad.resolve_hero(100787)["engine"])

    def test_xp_jiangwei_is_distinct_from_normal(self):
        tables = profiles.Tables(heroes=[
            dict(id="h74", name="姜维", mainSkillName="列营守险"),
            dict(id="xp_jiangwei", name="XP姜维", mainSkillName="九伐中原")], skills=[])
        self.assertEqual(tables.resolve_hero(100074)["engine"], "h74")
        self.assertEqual(tables.resolve_hero(100806)["engine"], "xp_jiangwei")

    def test_missing_hero_reports_why(self) -> None:
        result = profiles.Tables(heroes=[], skills=[]).resolve_hero(100787)
        self.assertIsNone(result["engine"])
        self.assertIn("程昱", result["why"])

    def test_unknown_id_is_not_invented(self) -> None:
        result = self.tables.resolve_hero(100823)
        self.assertIsNone(result["engine"])
        self.assertIn("游戏武将表", result["why"])

    def test_different_version_is_not_substituted(self) -> None:
        """100050 张辽（4 星·神速奔袭）与引擎里的 5 星张辽不是同一个将，不能顶替。"""
        result = self.tables.resolve_hero(100050)
        self.assertIsNone(result["engine"])
        self.assertIn("判据不足", result["why"])
        self.assertTrue(result["candidates"])


class SkillBridgeTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables: profiles.Tables = support.tables()

    def test_known_skills(self) -> None:
        cases = {200024: "quhu_tunlang", 200847: "heneishize", 200800: "zhongmou_buxie",
                 200282: "qixu_rulin", 200023: "weiwu_zhishi"}
        for skill_id, engine in cases.items():
            with self.subTest(skill=skill_id):
                self.assertEqual(self.tables.resolve_skill(skill_id)["engine"], engine)

    def test_missing_skill(self) -> None:
        result = self.tables.resolve_skill(200049)  # 神速奔袭
        self.assertIsNone(result["engine"])
        self.assertIn("神速奔袭", result["why"])

    def test_unknown_skill_id(self) -> None:
        result = self.tables.resolve_skill(299999)
        self.assertIsNone(result["engine"])
        self.assertIn("游戏战法表", result["why"])

    def test_duplicate_engine_names_are_ambiguous(self) -> None:
        """引擎里同名战法（现有 5 组「百家争鸣」类）协议没有区分字段 → 报歧义、不挑一个。

        用引擎表**加一条同名战法**来触发这条分支：引擎现在这 5 组重名战法在游戏战法表里
        没有对应名字，走不到这里，但逻辑上必须挡住。
        """
        base = {
            "heroes": self.tables.heroes,
            "skills": list(self.tables.skills) + [{"id": "heneishize_b", "name": "河内世泽",
                                                  "type": "active"}],
            "mainSkills": self.tables.main_skills,
            "troops": self.tables.troops,
            "treasures": self.tables.treasures,
            "affixGroups": self.tables.affix_groups,
            "affixes": self.tables.affixes,
        }
        tables = profiles.Tables.from_dict(base)
        result = tables.resolve_skill(200847)
        self.assertIsNone(result["engine"])
        self.assertIn("同名", result["why"])
        self.assertEqual(len(result["candidates"]), 2)


class TroopBridgeTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables: profiles.Tables = support.tables()

    def test_secondary_troops(self) -> None:
        self.assertEqual(self.tables.resolve_troop(23)["engine"], "轻骑兵")
        self.assertEqual(self.tables.resolve_troop(32)["engine"], "禁卫")

    def test_base_class_is_not_a_secondary_troop(self) -> None:
        result = self.tables.resolve_troop(1)
        self.assertIsNone(result["engine"])
        self.assertIn("未进阶", result["why"])

    def test_unknown_unit(self) -> None:
        result = self.tables.resolve_troop(999)
        self.assertIsNone(result["engine"])
        self.assertIn("999", result["why"])


class TablesTest(unittest.TestCase):

    def test_tables_come_from_engine(self) -> None:
        tables = support.tables()
        self.assertGreater(len(tables.heroes), 100)
        self.assertGreater(len(tables.skills), 100)
        self.assertIn("轻骑兵", tables.troops)
        self.assertGreater(len(tables.treasures), 10)
        self.assertIsInstance(tables.affix_groups[5], list)

    def test_summary_is_one_line(self) -> None:
        summary = support.tables().summary()
        self.assertIn("将", summary)
        self.assertNotIn("\n", summary)


if __name__ == "__main__":
    unittest.main()

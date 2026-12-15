"""模拟前的严格校验（PLAN §4.5 / §4.6）：缺将 / 缺战法 / 缺宝物 各自报错、全量列出。"""

from __future__ import annotations

import unittest

from stzb_auto import validate

from . import support


def team() -> dict:
    """一支全部对得上引擎的队伍（h24 荀彧 / h807 司马懿 / h23 曹操）。"""
    return {"name": "甲", "morale": 120, "slots": [
        {"heroId": "h24", "level": 41, "redness": 5, "secondaryTroop": "轻骑兵",
         "skills": [{"id": "heneishize", "level": 10}, {"id": "zhongmou_buxie", "level": 10}],
         "mainSkillLevel": 10,
         "treasure": {"treasureId": 1051, "level": 10, "affix": {"name": "筹算", "value": 10}}},
        {"heroId": "h807", "level": 41, "redness": 0, "secondaryTroop": "禁卫",
         "skills": [{"id": "jiuzhan_shumou", "level": 10}, {"id": "shenbing_tianjiang", "level": 10}]},
        {"heroId": "h23", "level": 41, "redness": 0, "secondaryTroop": "轻骑兵",
         "skills": [{"id": "yifudangguan", "level": 10}, {"id": "fanji_zhence", "level": 10}]},
    ]}


class ValidateTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = support.tables()

    def check(self, victim: dict) -> validate.Report:
        return validate.validate_team(victim, self.tables, label="甲方")

    def texts(self, report: validate.Report) -> str:
        return "\n".join(issue.text for issue in report.errors + report.warnings)

    def test_valid_team_has_no_issue(self) -> None:
        report = self.check(team())
        self.assertTrue(report.ok, report.lines())
        self.assertEqual(report.warnings, [])
        self.assertEqual(report.lines(), [])

    def test_point_direction_is_optional_and_must_be_a_known_stat(self) -> None:
        victim = team()
        for direction in ("", None, "attack", "defense", "strategy", "speed"):
            victim["slots"][1]["pointStat"] = direction
            self.assertTrue(self.check(victim).ok, direction)
        victim["slots"][1]["pointStat"] = "unknown"
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("中军 加点方向无效", self.texts(report))

    def test_missing_hero_is_an_error(self) -> None:
        victim = team()
        victim["slots"][0]["heroId"] = "h9999"
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.errors), 1)
        text = report.errors[0].text
        self.assertIn("缺武将：h9999", text)
        self.assertIn("大营", text)
        self.assertIn("[不可模拟] 甲方", "\n".join(report.lines()))

    def test_missing_skill_names_position_and_slot(self) -> None:
        victim = team()
        victim["slots"][1]["skills"][0] = {"id": "no_such_skill", "level": 10}
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("缺战法：no_such_skill", report.errors[0].text)
        self.assertIn("中军", report.errors[0].text)
        self.assertIn("第1槽", report.errors[0].text)

    def test_missing_treasure(self) -> None:
        victim = team()
        victim["slots"][2]["treasure"] = {"treasureId": 99999, "level": 10}
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("缺宝物：99999", report.errors[0].text)
        self.assertIn("前锋", report.errors[0].text)

    def test_affix_must_belong_to_the_treasure(self) -> None:
        victim = team()
        victim["slots"][0]["treasure"] = {"treasureId": 1009, "level": 10,
                                          "affix": {"name": "筹算", "value": 10}}
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("不属于 狰角枪", report.errors[0].text)
        self.assertIn("骁锐", report.errors[0].text)  # 候选词条要列出来

    def test_main_skill_must_not_be_repeated(self) -> None:
        victim = team()
        victim["slots"][0]["skills"].append({"id": "quhu_tunlang", "level": 10})
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("主战法重复", self.texts(report))

    def test_unknown_troop_is_an_error(self) -> None:
        victim = team()
        victim["slots"][1]["secondaryTroop"] = "飞行兵"
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("兵种定不下来：飞行兵", report.errors[0].text)

    def test_slot_count_must_be_three(self) -> None:
        victim = team()
        victim["slots"] = victim["slots"][:2]
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("要 3 个将", report.errors[0].text)

    def test_engine_range_violations_are_warnings_not_errors(self) -> None:
        victim = team()
        victim["slots"][0]["level"] = 38       # 引擎会按 40 算
        victim["slots"][1]["level"] = 60       # 引擎会按 50 算
        victim["slots"][2]["redness"] = 9      # 引擎会按 5 算
        victim["slots"][1]["skills"][0]["level"] = 15   # 引擎按 10 级算
        report = self.check(victim)
        self.assertTrue(report.ok, report.lines())
        text = self.texts(report)
        self.assertIn("等级 38 超出引擎范围 40~50（引擎按 40 算）", text)
        self.assertIn("等级 60 超出引擎范围 40~50（引擎按 50 算）", text)
        self.assertIn("红度 9 超出 0~5（引擎按 5 算）", text)
        self.assertIn("战法等级 15 超出 1~10（引擎按 10 级算）", text)

    def test_bad_redness_type_is_an_error(self) -> None:
        victim = team()
        victim["slots"][0]["redness"] = "很多"
        report = self.check(victim)
        self.assertFalse(report.ok)
        self.assertIn("红度不是整数", report.errors[0].text)

    def test_all_three_gap_kinds_are_listed_together(self) -> None:
        victim = team()
        victim["slots"][0]["heroId"] = "h9999"
        victim["slots"][1]["skills"][0] = {"id": "no_such_skill", "level": 10}
        victim["slots"][2]["treasure"] = {"treasureId": 99999, "level": 10}
        report = self.check(victim)
        self.assertEqual(len(report.errors), 3)
        text = "\n".join(report.lines())
        for piece in ("缺武将：h9999", "缺战法：no_such_skill", "缺宝物：99999"):
            self.assertIn(piece, text)


if __name__ == "__main__":
    unittest.main()

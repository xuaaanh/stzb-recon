"""加点：默认方向、预算、按武将缓存、询问与优先级（PLAN §4.5 的加点口径）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from stzb_auto import points, store

from . import support


def team(**overrides) -> dict:
    """荀彧/司马懿/曹操；默认不带 add。"""
    slots = [
        {"heroId": "h24", "level": 41, "redness": 5, "skills": []},
        {"heroId": "h807", "level": 41, "redness": 0, "skills": []},
        {"heroId": "h23", "level": 41, "redness": 0, "skills": []},
    ]
    for index, patch in overrides.items():
        slots[int(index[-1])]["add"] = patch
    return {"name": "甲", "slots": slots}


class BasisTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = support.tables()

    def test_parse_aliases(self) -> None:
        for token, expected in (("1", "attack"), ("攻", "attack"), ("谋略", "strategy"),
                                ("S", "strategy"), ("speed", "speed"), ("4", "speed")):
            self.assertEqual(points.parse_stat(token), expected, token)
        self.assertIsNone(points.parse_stat("5"))
        self.assertIsNone(points.parse_stat(""))

    def test_budget_male_and_female(self) -> None:
        male = self.tables.hero("h24")       # 荀彧（男）
        female = self.tables.hero("h29")     # 张春华（女）
        self.assertEqual(points.budget(male, 41, 5), 4 * 10 + 5 * 10)
        self.assertEqual(points.budget(male, 41, 0), 40)
        self.assertEqual(points.budget(female, 41, 0), 4 * 15)
        self.assertEqual(points.budget(female, 41, 5), 4 * 15 + 5 * 10)
        self.assertEqual(points.budget(male, None, 0), 40)   # 没填等级：引擎按 40 算

    def test_default_prefers_engine_preset_then_highest_growth(self) -> None:
        self.assertEqual(points.default_stat(self.tables.hero("h23")), ("strategy", "引擎预设"))
        self.assertEqual(points.default_stat(self.tables.hero("h479")), ("attack", "引擎预设"))
        self.assertEqual(points.default_stat(self.tables.hero("h24")), ("strategy", "最高成长"))
        self.assertEqual(points.default_stat({"id": "x", "name": "无数据"}), (None, "引擎表缺成长值"))

    def test_add_summary(self) -> None:
        self.assertEqual(points.add_summary({"strategy": 90}), ("strategy", 90, "谋略"))
        self.assertEqual(points.add_summary({"attack": 40, "speed": 10}), (None, 50, "自定义"))
        self.assertEqual(points.add_summary({"attack": 0}), (None, 0, "未加点"))


class ApplyTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = support.tables()

    def test_json_add_wins_and_is_not_overwritten(self) -> None:
        ready, infos = points.apply_team(team(slot0={"attack": 40}), self.tables, {})
        self.assertEqual(ready["slots"][0]["add"], {"attack": 40})
        self.assertEqual(infos[0]["source"], "指定")
        self.assertEqual((infos[0]["stat"], infos[0]["points"]), ("attack", 40))

    def test_cache_used_before_default(self) -> None:
        ready, infos = points.apply_team(team(), self.tables, {"h24": "speed"})
        self.assertEqual(ready["slots"][0]["add"], {"speed": 90})
        self.assertEqual((infos[0]["source"], infos[0]["stat"]), ("缓存", "speed"))

    def test_non_interactive_uses_default_and_marks_assumed(self) -> None:
        ready, infos = points.apply_team(team(), self.tables, {})
        self.assertEqual(ready["slots"][0]["add"], {"strategy": 90})
        self.assertEqual(ready["slots"][2]["add"], {"strategy": 40})  # 曹操：引擎预设谋略；41 级 0 红
        self.assertTrue(all(info["source"] == "假设" for info in infos))
        self.assertEqual([info["basis"] for info in infos],
                         ["最高成长", "最高成长", "引擎预设"])

    def test_interactive_asks_once_then_uses_cache(self) -> None:
        asked: list[str] = []
        saved: list[tuple[str, str]] = []
        cache: dict[str, str] = {}

        def ask(prompt: str) -> str:
            asked.append(prompt)
            return "2"  # 防

        ready, infos = points.apply_team(
            team(), self.tables, cache, save=lambda hero, stat: saved.append((hero, stat)),
            ask=ask, tell=lambda _line: None, interactive=True, label="对手·")
        self.assertEqual(len(asked), 3)
        self.assertIn("回车=谋略", asked[0])          # 默认方向作为回车值
        self.assertEqual([info["source"] for info in infos], ["本次"] * 3)
        self.assertTrue(all(info["stat"] == "defense" for info in infos))
        self.assertEqual(ready["slots"][0]["add"], {"defense": 90})
        self.assertEqual(sorted(saved), [("h23", "defense"), ("h24", "defense"), ("h807", "defense")])

        asked.clear()
        ready2, infos2 = points.apply_team(
            team(), self.tables, cache, ask=ask, tell=lambda _line: None, interactive=True)
        self.assertEqual(asked, [])
        self.assertTrue(all(info["source"] == "缓存" for info in infos2))

    def test_unknown_hero_is_left_alone(self) -> None:
        victim = team()
        victim["slots"][1]["heroId"] = "h9999"
        ready, infos = points.apply_team(victim, self.tables, {})
        self.assertNotIn("add", ready["slots"][1])
        self.assertEqual(infos[1]["source"], "缺成长")

    def test_line_only_lists_non_specified(self) -> None:
        _ready, infos = points.apply_team(team(), self.tables, {})
        text = points.line("对手", infos)
        self.assertIn("加点 对手", text)
        self.assertIn("荀彧→谋略·最高成长(假设)", text)
        self.assertIn("曹操→谋略·引擎预设(假设)", text)

        _ready, specified = points.apply_team(team(slot0={"attack": 40}, slot1={"attack": 40},
                                                   slot2={"attack": 40}), self.tables, {})
        self.assertIsNone(points.line("对手", specified))


class StoreTest(unittest.TestCase):

    def test_point_fix_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with store.Store(Path(tmp) / "x.sqlite") as db:
                self.assertEqual(db.point_fixes(), {})
                db.set_point_fix("h24", "strategy", at=1700000000)
                self.assertEqual(db.point_fixes(), {"h24": "strategy"})
                db.set_point_fix("h24", "attack")
                self.assertEqual(db.point_fixes(), {"h24": "attack"})
                rows = db.point_fix_rows()
                self.assertEqual(rows[0]["stat"], "attack")
                self.assertTrue(db.remove_point_fix("h24"))
                self.assertFalse(db.remove_point_fix("h24"))
                self.assertEqual(db.point_fixes(), {})


if __name__ == "__main__":
    unittest.main()

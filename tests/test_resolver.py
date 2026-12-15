"""认队：`(玩家, 三兵种) → 候选阵容 + 依据`（PLAN §4.5 的敌方来源）。"""

from __future__ import annotations

import tempfile
import unittest

from stzb_auto import resolver, stack

from . import support

HOME = 6860378
NOW = 1795779730.0


def army(player: str, units: str, user: int = 999, army_id: int = 1, units_key_ids=None):
    row = [0] * 33
    row[1] = user
    row[2] = HOME
    row[3] = HOME
    row[5] = NOW - 3600
    row[9] = 14
    row[16] = units
    one = stack.from_compact(army_id, row, NOW)
    one.name = player
    if units_key_ids:
        one.unit_ids = list(units_key_ids)
    return one


class ResolveTest(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = support.temp_store(self._tmp.name)
        self.db.ingest(support.PROBE, support.tables())
        self.library = resolver.Library(self.db)

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def test_player_units_match_wins(self) -> None:
        result = self.library.resolve(army("测试丨角色甲", "3,23;2,32;3,23;"))
        self.assertEqual(result["basis"], "这人用过")
        self.assertEqual(result["units_key"], "23,23,32")
        profile = result["profile"]
        self.assertEqual(profile["battle_id"], 6274068)
        self.assertEqual([hero["name"] for hero in profile["heroes"]], ["荀彧", "司马懿", "曹操"])
        self.assertEqual(sum(hero["troops"] for hero in profile["heroes"]), 28300)
        self.assertEqual([hero["redness"] for hero in profile["heroes"]], [5, 0, 0])

    def test_unknown_player_falls_back_to_units(self) -> None:
        result = self.library.resolve(army("测试丨戊队", "3,23;1,11;3,23;"))
        self.assertEqual(result["basis"], "兵种全对")
        self.assertEqual([hero["name"] for hero in result["profile"]["heroes"]],
                         ["曹操", "张辽", "诸葛亮"])

    def test_confirmed_lineup_has_priority(self) -> None:
        self.db.set_fix("测试丨戊队", "11,23,23", ["张辽", "曹操", "诸葛亮"])
        self.library.refresh()
        result = self.library.resolve(army("测试丨戊队", "3,23;1,11;3,23;"))
        self.assertEqual(result["basis"], "已确认")
        self.assertEqual([hero["name"] for hero in result["profile"]["heroes"]],
                         ["曹操", "张辽", "诸葛亮"])

    def test_unadvanced_units_say_why(self) -> None:
        result = self.library.resolve(army("路人甲", "", units_key_ids=[1, 2, 3]))
        self.assertEqual(result["candidates"], [])
        self.assertIsNone(result["profile"])
        self.assertIn("进阶", result["why"])
        self.assertIn("进阶", resolver.describe(result))

    def test_describe_mentions_count_and_alternatives(self) -> None:
        result = self.library.resolve(army("测试丨角色甲", "3,23;2,32;3,23;"))
        self.assertIn("这人用过", resolver.describe(result))
        self.assertIn("见过", resolver.describe(result))


if __name__ == "__main__":
    unittest.main()

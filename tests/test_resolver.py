"""认队：`(玩家, 三兵种) → 候选阵容 + 依据`（PLAN §4.5 的敌方来源）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from stzb_auto import resolver, stack, watcher

from . import support
from .test_watcher import compact_row, entities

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

    def test_missing_units_do_not_imply_zero_advancement(self):
        for one in (army("角色乙", ""), stack.Army(1, units=["未知", "骑", "骑"])):
            result = self.library.resolve(one)
            self.assertEqual(result["why"], "未收到完整三兵种")
            self.assertIsNone(result["profile"])

    def test_classes_only_match_the_same_player_and_keep_duplicates(self):
        one = stack.from_detail(dict(armyid=1, facade_ids="0,0,3;0,0,3;0,0,2;"))
        one.name = "角色乙"
        result = self.library.resolve(one)
        self.assertEqual(result["profile"]["battle_id"], 6274070)
        self.assertIn("推测", result["basis"])
        one.name = "陌生人"
        result = self.library.resolve(one)
        self.assertIsNone(result["profile"])
        self.assertIn("暂无对应战报", result["why"])

    def test_map_history_disambiguates_only_matching_army_user_and_reside(self):
        # 合成两支弓弓骑，模拟同一玩家在新地图上不能只凭基础兵种认队。
        self.db.db.execute("UPDATE lineup_obs SET player='样例丁队' WHERE battle_id=6274070 AND side='attack'")
        self.library.refresh()
        old = compact_row(101, HOME, HOME, 30, "1,11;1,21;3,23;", 25)
        folder = Path(self._tmp.name) / "messages"
        folder.mkdir()
        record = {"t": 50, "body": entities(50, [(1, old)])[3]}
        (folder / "0x13A4.jsonl").write_text(json.dumps(record), encoding="utf8")
        tr = watcher.Watcher(live_map=True)
        tr.load_players(folder.parent)
        self.assertFalse(tr.latest)
        for aid, user, reside, when in [(2,101,25,100), (1,102,25,100), (1,101,26,100),
                                        (1,101,25,40), (1,101,25,100)]:
            row = compact_row(user, HOME, HOME, 80, "", reside) + [22, 3]
            row[15] = "0,0,1;0,0,3;0,0,1;"
            tr.feed(when, False, watcher.MAP_ENTITIES, entities(when, [(aid, row)])[3])
            one = tr.latest[aid]
            one.name = "样例丁队"
            result = self.library.resolve(one)
            if (aid, user, reside, when) == (1,101,25,100):
                self.assertEqual(result["profile"]["battle_id"], 6274068)
                self.assertIn("历史兵种推测", result["basis"])
            else:
                self.assertIsNone(result["profile"])
                self.assertIn("多支", result["why"])

    def test_cached_secondary_units_do_not_overwrite_new_classes(self):
        old = army("角色乙", "1,11;3,23;3,23;")
        new = army("角色乙", "")
        new.units = ["骑", "步", "骑"]
        self.db.put_armies([old], NOW)
        self.db.put_armies([new], NOW + 1)
        for one in (new, stack.from_row(self.db.armies_at(HOME)[0]), stack.merge(old, new)):
            self.assertEqual(one.units_key, "")
            self.assertEqual(one.units_text, "骑/步/骑")
            self.assertEqual(self.library.resolve(one)["profile"]["battle_id"], 6274070)

    def test_describe_mentions_count_and_alternatives(self) -> None:
        result = self.library.resolve(army("测试丨角色甲", "3,23;2,32;3,23;"))
        self.assertIn("这人用过", resolver.describe(result))
        self.assertIn("见过", resolver.describe(result))


if __name__ == "__main__":
    unittest.main()

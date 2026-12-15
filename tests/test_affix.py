"""宝物词条解码：`组×10000 + 序号×100 + 档号` 的边界（PLAN §3.3 / §7.2）。"""

from __future__ import annotations

import unittest

from stzb_auto import profiles, teams, validate

from . import support


class AffixDecodeTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables: profiles.Tables = support.tables()

    def test_real_report_codes(self) -> None:
        # 战报 6274068 攻方三件（PLAN §3.3 的原话）
        cases = {
            50603: ("筹算", 5, 6, 3),   # 游飘 · 组5-序号6
            30103: ("灵动", 3, 1, 3),   # 别鸣 · 组3-序号1
            70404: ("沉稳", 7, 4, 4),   # 大将 · 组7-序号4
            10101: ("骁锐", 1, 1, 1),   # 狰角枪 · 组1-序号1
            20204: ("至策", 2, 2, 4),   # 网易 featureId 20201，不能用显示顺序
            20403: ("英勇", 2, 4, 3),
            20301: ("破敌", 2, 3, 1),
        }
        for code, (name, group, index, value) in cases.items():
            with self.subTest(code=code):
                decoded = self.tables.decode_affix(code)
                self.assertEqual(decoded["note"], "")
                self.assertEqual(decoded["affix"]["name"], name)
                self.assertEqual(decoded["affix"]["group"], group)
                self.assertEqual(decoded["affix"]["index"], index)
                self.assertEqual(decoded["affix"]["grade"], value)

    def test_affix_units(self):
        self.assertEqual(self.tables.decode_affix(40402)["affix"]["unit"], "round")
        self.assertEqual(self.tables.decode_affix(30701)["affix"]["unit"], "count")

    def test_mianhe_catalog(self):
        self.assertEqual(self.tables.resolve_skill(200881)["engine"], "mianhe_xinxi")
        self.assertEqual(self.tables.skill("mianhe_xinxi")["type"], "command")

    def test_legacy_team_code_manual_and_unknown(self):
        old = {"treasureId":1051,"level":10,"code":50603,"affix":{"name":"筹算","value":3}}
        manual = {"treasureId":1051,"level":10,"affix":{"name":"筹算","value":12}}
        unknown = {"treasureId":1051,"level":10,"code":50699}
        team = {"slots":[{"treasure":g} for g in (old,manual,unknown)]}
        for _ in range(2):
            teams.refresh_gear(team, self.tables)
            self.assertEqual(old["affix"]["value"], 7)
            self.assertEqual(old["affix"]["grade"], 3)
            self.assertEqual(manual["affix"], {"name":"筹算","value":12})
            self.assertIsNone(unknown["affix"]["value"])
        report = validate.validate_team(team,self.tables)
        self.assertIn("第 99 档",str(report.errors))

    def test_zero_code_means_no_affix(self) -> None:
        decoded = self.tables.decode_affix(0)
        self.assertIsNone(decoded["affix"])
        self.assertIn("无词条", decoded["note"])

    def test_domestic_affix_group_is_refused(self) -> None:
        decoded = self.tables.decode_affix(120102)  # 网易图鉴的内政组
        self.assertIsNone(decoded["affix"])
        self.assertIn("内政", decoded["note"])

    def test_index_out_of_pool(self) -> None:
        decoded = self.tables.decode_affix(50903)  # 组 5 只有 6 条
        self.assertIsNone(decoded["affix"])
        self.assertIn("越界", decoded["note"])

    def test_unknown_group(self) -> None:
        decoded = self.tables.decode_affix(990101)  # 组 99 不存在
        self.assertIsNone(decoded["affix"])
        self.assertIn("不存在", decoded["note"])

    def test_group_table_matches_treasure_pool(self) -> None:
        """每件战斗宝物的 `affixGroup` 都要能在词条组表里找到（组 0 = 内政类，没有战斗词条）。"""
        for treasure in self.tables.treasures:
            with self.subTest(treasure=treasure["id"]):
                group = int(treasure["affixGroup"])
                if group == 0:
                    continue
                self.assertIn(group, self.tables.affix_groups)

    def test_value_range_flag(self) -> None:
        """按词条的档位表换算实效。"""
        decoded = self.tables.decode_affix(50603)
        self.assertEqual(decoded["affix"]["value"], 7)
        self.assertEqual(decoded["affix"]["range"], [5, 15])
        self.assertTrue(decoded["affix"]["value_in_range"])
        for code, value in [(30103,14), (70404,13), (10101,5), (50609,13), (30706,None), (50699,None)]:
            a = self.tables.decode_affix(code)["affix"]
            self.assertEqual(a["value"], value)
            self.assertEqual(a["grade"], code%100)
        self.assertEqual(self.tables.decode_affix(10107)["affix"]["mapping"], "档表存疑")

    def test_affix_definitions_present(self) -> None:
        for group, names in self.tables.affix_groups.items():
            for name in names:
                with self.subTest(group=group, name=name):
                    if name in ("藏锋", "善战"):
                        self.assertIsNone(self.tables.affix(name))
                    else:
                        self.assertIn(name, self.tables.affixes)


if __name__ == "__main__":
    unittest.main()

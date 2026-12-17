"""宝物词条解码：`组×10000 + 序号×100 + 档号` 的边界（PLAN §3.3 / §7.2）。"""

from __future__ import annotations

import unittest

from stzb_auto import affixes, profiles, teams, validate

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
        self.assertIn("50699 未收录", str(report.errors))

    def test_zero_code_means_no_affix(self) -> None:
        decoded = self.tables.decode_affix(0)
        self.assertIsNone(decoded["affix"])
        self.assertIn("无词条", decoded["note"])

    def test_domestic_affix_is_catalogued_only(self) -> None:
        decoded = self.tables.decode_affix(120102)  # 网易图鉴的内政组
        self.assertEqual(decoded["affix"]["name"], "商盈")
        self.assertIn("内政", decoded["note"])
        self.assertFalse(self.tables.treasure(1115)["supported"])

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
                    d = self.tables.affix(name)
                    self.assertTrue(d["desc"])
                    self.assertEqual(d["supported"], group != 12 and name not in ("藏锋", "善战"))

    def test_official_catalog_and_progression(self):
        self.assertEqual(len(self.tables.treasures), 126)
        self.assertEqual(len(self.tables.affixes), 44)
        self.assertEqual(len(self.tables.affix_groups), 16)
        self.assertEqual(sum(map(len, self.tables.affix_groups.values())), 100)
        self.assertEqual(sum(t["supported"] for t in self.tables.treasures), 112)
        visited = set()
        for first in self.tables.treasures:
            if first["quality"] != "精品":
                continue
            item = first
            for quality in ("精品", "罕俦", "稀世"):
                self.assertEqual(item["quality"], quality)
                self.assertEqual(item["affixGroup"], first["affixGroup"])
                self.assertEqual(item["affixPool"], self.tables.affix_groups[item["featureGroup"]])
                visited.add(item["id"])
                item = self.tables.treasure(item["nextGearId"])
            self.assertIsNone(item)
        self.assertEqual(len(visited), 126)

    def test_all_official_variants_round_trip(self):
        self.assertEqual(len(affixes.VARIANTS), 997)
        full = set()
        for code, row in affixes.VARIANTS.items():
            with self.subTest(code=code):
                decoded = self.tables.decode_affix(code)["affix"]
                self.assertEqual(decoded, row)
                self.assertEqual(row["group"] * 10000 + row["index"] * 100 + row["suffix"], code)
                self.assertIn(row["quality"], range(1, 10))
                if row["advance"]:
                    full.add(code // 100)
                    self.assertEqual(row["value"], self.tables.affix(row["name"])["max"])
                if row["value"] is not None:
                    self.assertTrue(row["value_in_range"])
        self.assertEqual(len(full), 100)

    def test_huoyan_control_counts(self):
        from .test_validate import team
        items = [t for t in self.tables.treasures if "惑言" in t["affixPool"]]
        self.assertEqual(len(items), 21)
        self.assertEqual({t["affixGroup"] for t in items}, {3, 8, 9})
        t = team()
        for item in items:
            for n in range(1, 5):
                code = item["affixGroup"] * 10000 + 700 + n
                gear = dict(treasureId=item["id"], level=5, code=code)
                t["slots"][0]["treasure"] = gear
                teams.refresh_gear(t, self.tables)
                self.assertEqual(gear["affix"]["name"], "惑言")
                self.assertEqual(gear["affix"]["value"], n)
                self.assertFalse(validate.validate_team(t, self.tables).errors)
        for n in (0, 1, 4, 5):
            manual = dict(name="惑言", value=n)
            t["slots"][0]["treasure"] = dict(treasureId=1098, level=10, affix=manual)
            self.assertEqual(affixes.label(manual), f"惑言{n}次")
            self.assertEqual(bool(validate.validate_team(t, self.tables).errors), n in (0, 5))

    def test_quality_is_not_the_code_suffix(self):
        for code, quality, advance, value in [
            (30705, 3, 0, None), (30706, 4, 0, None), (80705, 3, 0, None),
            (30305, 3, 0, None), (40405, 3, 0, None), (10506, 2, 0, None),
            (30304, 9, 1, 8), (70704, 5, 0, 6), (70707, 9, 1, 8),
            (30704, 9, 1, 4), (50609, 9, 0, 13), (50610, 9, 0, None),
            (50611, 9, 1, 15), (150605, 9, 1, 7), (160611, 9, 1, 30),
        ]:
            with self.subTest(code=code):
                a = self.tables.decode_affix(code)["affix"]
                self.assertEqual((a["quality"], a["advance"], a["value"]), (quality, advance, value))
                self.assertEqual(a["suffix"], code % 100)
                if value is None:
                    self.assertEqual(a["mapping"], "实效待核")
        self.assertEqual(affixes.label(self.tables.decode_affix(30705)["affix"]), "惑言待核（3档）")
        self.assertEqual(affixes.label(self.tables.decode_affix(30704)["affix"]), "惑言4次（满级推定）")

    def test_catalog_cache_and_export_keep_engine_limits(self):
        old = {"treasures": [{"id": 1051, "maxLevel": 10}], "affixes": {"筹算": {}}}
        exported = affixes.catalog(old, export=True)
        self.assertEqual(exported["affixGrades"]["30705"]["quality"], 3)
        self.assertEqual(exported["affixGrades"]["50611"]["value"], 15)
        for data in (old, exported):
            t = profiles.Tables.from_dict(data)
            self.assertTrue(t.treasure(1051)["supported"])
            self.assertFalse(t.treasure(1054)["supported"])
            self.assertFalse(t.affix("藏锋")["supported"])
            self.assertTrue(t.affix("筹算")["supported"])
            self.assertIsNone(t.decode_affix("x")["affix"])
            self.assertIsNone(t.decode_affix(50603.5)["affix"])
            self.assertEqual(t.decode_affix("50603"), t.decode_affix(50603))

    def test_simulation_guards(self):
        from .test_validate import team
        for gear, message in [
            (dict(treasureId=1029), "仅供查阅"),
            (dict(treasureId=1115), "内政"),
            (dict(treasureId=1135, affix=dict(name="藏锋", value=30)), "尚未支持"),
            (dict(treasureId=1132, code=150605), "尚未支持"),
            (dict(treasureId=1051, code=40303), "不符"),  # 同名筹算，词条组错误
            (dict(treasureId=1051, code=50901), "未解出"),
            (dict(treasureId=1051, code=50610), "实效待核"),
        ]:
            with self.subTest(gear=gear):
                t = team()
                t["slots"][0]["treasure"] = gear
                teams.refresh_gear(t, self.tables)
                self.assertIn(message, str(validate.validate_team(t, self.tables).errors))


if __name__ == "__main__":
    unittest.main()

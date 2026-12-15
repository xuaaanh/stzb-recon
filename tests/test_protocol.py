"""解析回归：字段口径、下标、分隔符、红度三来源（PLAN §3.1 / §3.2 / §7.1）。"""

from __future__ import annotations

import unittest

from stzb_auto import protocol

from . import support


class SlotTest(unittest.TestCase):
    """`all_skill_info`：槽 1-3 攻方三将，槽 4-6 守方**倒序**。"""

    def test_attack_slots_follow_position(self) -> None:
        parsed = protocol.parse(support.report(6274068))
        names = [[skill["name"] for skill in hero["skills"]] for hero in parsed["sides"]["attack"]]
        self.assertEqual(names[0], ["驱虎吞狼", "河内世泽", "众谋不懈"])
        self.assertEqual(names[1], ["其徐如林", "久战熟谋", "神兵天降"])
        self.assertEqual(names[2], ["魏武之世", "一夫当关", "反计之策"])

    def test_defend_slots_are_reversed(self) -> None:
        parsed = protocol.parse(support.report(6274068))
        heroes = parsed["sides"]["defend"]
        self.assertEqual([hero["name"] for hero in heroes], ["张辽", "张春华", "诸葛亮"])
        # 槽 6 = 守方大营（张辽），槽 4 = 前锋（诸葛亮）
        self.assertEqual(heroes[0]["skills"][0]["name"], "其疾如风")
        self.assertEqual(heroes[2]["skills"][0]["name"], "诸葛锦囊")

    def test_skill_levels_kept(self) -> None:
        parsed = protocol.parse(support.report(6274069))
        levels = [skill["level"] for skill in parsed["sides"]["attack"][0]["skills"]]
        self.assertEqual(levels, [7, 5, 10])


class HeroFieldTest(unittest.TestCase):

    def test_identity_level_troops(self) -> None:
        parsed = protocol.parse(support.report(6274068))
        heroes = parsed["sides"]["attack"]
        self.assertEqual([hero["hero_id"] for hero in heroes], [100024, 100807, 100023])
        self.assertEqual([hero["level"] for hero in heroes], [41, 41, 41])
        self.assertEqual([hero["troops"] for hero in heroes], [10100, 9100, 9100])

    def test_units_offset_for_attack_and_reversed_for_defend(self) -> None:
        parsed = protocol.parse(support.report(6274068))
        self.assertEqual([hero["unit_id"] for hero in parsed["sides"]["attack"]], [23, 32, 23])
        self.assertEqual([hero["unit"] for hero in parsed["sides"]["attack"]],
                         ["轻骑兵", "禁卫", "轻骑兵"])
        self.assertEqual([hero["unit"] for hero in parsed["sides"]["defend"]],
                         ["轻骑兵", "长弓兵", "弩兵"])

    def test_defend_list_accepts_both_lengths(self) -> None:
        """守方列表实测有 3 位 / 4 位两种长度，都按 前锋,中军,大营 倒序读。"""
        report = dict(support.report(6274068))
        report["defend_hero_type"] = "21,11,23"
        self.assertEqual(protocol.unit_ids(report, "defend"), [23, 11, 21])
        report["defend_hero_type"] = "21,11,23,23"
        self.assertEqual(protocol.unit_ids(report, "defend"), [23, 11, 21])

    def test_attack_list_without_empty_slot(self) -> None:
        report = dict(support.report(6274068))
        report["attack_hero_type"] = "23,32,23"
        self.assertEqual(protocol.unit_ids(report, "attack"), [23, 32, 23])

    def test_unadvanced_hero_falls_back_to_class(self) -> None:
        parsed = protocol.parse(support.report(6274069))
        third = parsed["sides"]["attack"][2]
        self.assertEqual(third["unit_id"], 199)
        self.assertEqual(third["unit"], "骑")  # 兵种 id 不认识 → 退回基础兵种

    def test_unit_advance(self) -> None:
        parsed = protocol.parse(support.report(6274069))
        self.assertEqual([hero["advance"] for hero in parsed["sides"]["attack"]], [0, 1, 1])
        self.assertEqual([hero["advance"] for hero in parsed["sides"]["defend"]], [1, 1, 0])


class GearTest(unittest.TestCase):

    def test_leading_empty_slot_is_dropped(self) -> None:
        parsed = protocol.parse(support.report(6274068))
        gears = [hero["gear"] for hero in parsed["sides"]["attack"]]
        self.assertEqual([gear["id"] for gear in gears], [1051, 1027, 1072])
        self.assertEqual([gear["code"] for gear in gears], [50603, 30103, 70404])
        self.assertEqual([gear["level"] for gear in gears], [10, 10, 10])

    def test_missing_treasure_is_none(self) -> None:
        parsed = protocol.parse(support.report(6274071))
        self.assertIsNone(parsed["sides"]["attack"][0]["gear"])
        self.assertEqual(parsed["sides"]["attack"][1]["gear"]["id"], 1060)

    def test_hero_without_treasure_keeps_alignment(self) -> None:
        """空槽 `0,0,0` 之后是三位武将；某个将没宝物时是 `0,0,0` 占位，不能整体前移。"""
        report = dict(support.report(6274068))
        report["attacker_gear_info"] = "0,0,0; 0,0,0; 1027,10,30103; 1072,10,70404;"
        parsed = protocol.parse(report)
        gears = [hero["gear"] for hero in parsed["sides"]["attack"]]
        self.assertIsNone(gears[0])
        self.assertEqual([gear["id"] for gear in gears[1:]], [1027, 1072])

    def test_zero_code_is_kept(self) -> None:
        parsed = protocol.parse(support.report(6274068))
        self.assertEqual(parsed["sides"]["defend"][2]["gear"]["code"], 0)


class RednessTest(unittest.TestCase):
    """三来源：协议 → 兵力反推 → 3 红兜底。"""

    def test_protocol_wins_even_with_partial_troops(self) -> None:
        # 6274070 吕布 41 级 8000 兵（残兵，反推不出），协议给 5
        parsed = protocol.parse(support.report(6274070))
        hero = parsed["sides"]["attack"][0]
        self.assertEqual((hero["redness"], hero["redness_src"]), (5, "战报"))
        self.assertIsNone(protocol.redness_from_troops(41, 8000))

    def test_out_of_range_protocol_value_falls_back_to_troops(self) -> None:
        # 6274070 张春华 39 级 9300 兵 → 反推 2；协议那一行给的是 9（越界，不采信）
        parsed = protocol.parse(support.report(6274070))
        hero = parsed["sides"]["attack"][2]
        self.assertEqual((hero["redness"], hero["redness_src"]), (2, "兵力"))

    def test_no_advance_field_uses_troops_then_assumption(self) -> None:
        parsed = protocol.parse(support.report(6274071))
        heroes = parsed["sides"]["attack"]
        self.assertEqual([(hero["redness"], hero["redness_src"]) for hero in heroes],
                         [(2, "兵力"), (3, "兵力"), (3, "假设")])

    def test_reverse_order_reverses_values(self) -> None:
        direct = protocol.redness_from_advance(support.report(6274068), "defend")
        reverse = protocol.redness_from_advance(support.report(6274068), "defend", "reverse")
        self.assertEqual(direct, [3, 2, 0])
        self.assertEqual(reverse, [0, 2, 3])

    def test_troop_capacity_matches_game_numbers(self) -> None:
        self.assertEqual(protocol.troop_capacity(41, 5), 10100)
        self.assertEqual(protocol.troop_capacity(40, 0), 9000)
        self.assertEqual(protocol.redness_from_troops(41, 10100), 5)
        self.assertEqual(protocol.redness_from_troops(41, 9100), 0)
        self.assertIsNone(protocol.redness_from_troops(41, 8900))  # 半档 = 残兵，推不出


class TotalsTest(unittest.TestCase):

    def test_fixture_battle_reports_all_balance(self) -> None:
        for battle_id, report in support.raw_reports().items():
            parsed = protocol.parse(report)
            self.assertEqual(protocol.check_totals(parsed, report), [], f"{battle_id} 兵力合计对不上")

    def test_mismatch_is_reported_not_fixed(self) -> None:
        report = dict(support.report(6274068))
        report["attack_hp"] = report["attack_hp"] + 100
        problems = protocol.check_totals(protocol.parse(report), report)
        self.assertEqual(len(problems), 1)
        self.assertIn("attack", problems[0])


class FoundTest(unittest.TestCase):

    def test_nested_bodies(self) -> None:
        body = {"a": [{"b": {"battle_id": 1, "attack_name": "甲", "defend_name": "乙"}}]}
        self.assertEqual([item["battle_id"] for item in protocol.found(body)], [1])

    def test_body_that_is_a_report(self) -> None:
        body = {"battle_id": 2, "attack_name": "丙", "defend_name": "丁"}
        self.assertEqual([item["battle_id"] for item in protocol.found(body)], [2])

    def test_sides_constant(self) -> None:
        self.assertEqual([side for side, _ in protocol.SIDES], ["attack", "defend"])


if __name__ == "__main__":
    unittest.main()

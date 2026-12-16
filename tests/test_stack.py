"""驻守栈：解析、合并、分组、排序、九宫格（PLAN §1.1 / §4.3）。"""

from __future__ import annotations

import unittest

from stzb_auto import stack

HOME = 6860378
NOW = 1795779732.0


def compact(user, home, target, arrive, hero_type, reside=0):
    row = [0] * 33
    row[1] = user
    row[2] = home
    row[3] = target
    row[4] = arrive - 600
    row[5] = arrive
    row[9] = 14
    row[16] = hero_type
    row[23] = reside
    return row


def detail(army_id, user, home, target, arrive, is_stay, hero_type="3,23;2,32;3,23;", reside=None):
    return {"armyid": army_id, "userid": user, "is_stay": is_stay, "reside_wid": home,
            "target_wid": target, "begin_time": arrive - 600, "end_time": arrive,
            "army_hero_type": hero_type, "shiqi": 120, "speed": 100, "target_type": 14,
            "reside_time": reside}


class ParseTest(unittest.TestCase):

    def test_map_and_detail_read_facade_classes_without_claiming_advancement(self):
        # 12 月 17 日 35 列地图、0x003C 同结构的合成样本。槽 33 是整队代码。
        row = compact(101, HOME, HOME, NOW - 60, "") + [22, 3]
        row[15] = "101174,0,3;0,0,3;0,0,1;"
        body = dict(armyid=1, facade_ids=row[15], new_army_hero_type=22)
        for one in (stack.from_compact(1, row, NOW), stack.from_detail(body, NOW)):
            self.assertEqual(one.unit_slots, ["骑", "骑", "弓"])
            self.assertEqual(one.unit_ids, [])
        row[16] = "1,11;3,53;3,13;"
        self.assertEqual(stack.from_compact(1, row, NOW).unit_ids, [11, 53, 13])

    def test_facade_preserves_empty_slots_and_ignores_old_pairs(self):
        row = compact(101, HOME, HOME, NOW - 60, "") + [18, 1]
        row[15] = "0,0,0;0,0,3;0,0,0;"
        self.assertEqual(stack.from_compact(1, row).unit_slots, ["未知", "骑", "未知"])
        for row[15] in ("0,0;0,0;0,0;", None, "0,0,1;0,0,2;", "x,0,3;0,0,2;0,0,1;"):
            self.assertEqual(stack.from_compact(1, row).units, [])

    def test_compact_reads_units_and_reside_time(self) -> None:
        one = stack.from_compact(86308491, compact(101, HOME, HOME, NOW - 3600,
                                                   "3,23;2,32;3,23;", NOW - 30), NOW)
        self.assertEqual(one.id, 86308491)
        self.assertEqual(one.unit_ids, [23, 32, 23])
        self.assertEqual(one.units, ["轻骑兵", "禁卫", "轻骑兵"])
        self.assertEqual(one.units_key, "23,23,32")
        self.assertEqual(one.reside_time, int(NOW - 30))
        self.assertTrue(one.staying)            # 到达时间在过去 ⇒ 停着
        self.assertEqual(one.state_src, stack.STATE_GUESS)

    def test_compact_marks_marching_army(self) -> None:
        one = stack.from_compact(1, compact(101, HOME, HOME + 1, NOW + 300, "3,23;2,32;3,23;"), NOW)
        self.assertFalse(one.staying)
        self.assertEqual(one.source, "0x13A4")

    def test_compact_without_arrival_does_not_guess(self) -> None:
        row = compact(101, HOME, HOME, NOW, "3,23;2,32;3,23;")
        row[5] = 0  # 这一帧没说到达时间
        one = stack.from_compact(1, row, NOW)
        self.assertIsNone(one.staying)
        self.assertEqual(one.state_src, stack.STATE_UNKNOWN)

    def test_detail_carries_is_stay(self) -> None:
        one = stack.from_detail(detail(86308492, 104, HOME, HOME, NOW - 1800, 0), NOW)
        self.assertFalse(one.staying)
        self.assertEqual(one.state_src, stack.STATE_IS_STAY)
        self.assertEqual(one.source, "0x003C")
        self.assertIsNone(stack.from_detail({"nope": 1}, NOW))

    def test_merge_prefers_is_stay_over_guess(self) -> None:
        old = stack.from_compact(1, compact(101, HOME, HOME, NOW - 60, "3,23;2,32;3,23;", NOW - 60), NOW)
        self.assertTrue(old.staying)
        stack.merge(old, stack.from_detail(detail(1, 101, HOME, HOME, NOW - 60, 0), NOW))
        self.assertFalse(old.staying)
        self.assertEqual(old.state_src, stack.STATE_IS_STAY)

    def test_merge_keeps_is_stay_when_guess_comes_later(self) -> None:
        old = stack.from_detail(detail(1, 101, HOME, HOME, NOW - 60, 0), NOW)
        stack.merge(old, stack.from_compact(1, compact(101, HOME, HOME, NOW - 60,
                                                       "3,23;2,32;3,23;"), NOW))
        self.assertFalse(old.staying)          # 0x13A4 的推定值不许覆盖 is_stay
        self.assertEqual(old.state_src, stack.STATE_IS_STAY)
        self.assertEqual(old.source, "0x003C+0x13A4")

    def test_merge_keeps_reside_time_when_later_frame_has_none(self) -> None:
        old = stack.from_compact(1, compact(101, HOME, HOME, NOW - 60, "3,23;2,32;3,23;", NOW - 600), NOW)
        stack.merge(old, stack.from_detail(detail(1, 101, HOME, HOME, NOW - 60, 1), NOW))
        self.assertEqual(old.reside_time, int(NOW - 600))


class GroupTest(unittest.TestCase):

    def test_four_groups(self) -> None:
        staying = stack.from_detail(detail(1, 101, HOME, HOME, NOW - 60, 1), NOW)
        standby = stack.from_detail(detail(2, 102, HOME, HOME, NOW - 60, 0), NOW)
        outgoing = stack.from_compact(3, compact(101, HOME, HOME + 1, NOW + 120,
                                                 "3,23;2,32;3,23;"), NOW)
        incoming = stack.from_compact(4, compact(105, HOME + 200, HOME, NOW + 300,
                                                 "3,23;1,11;3,23;"), NOW)
        unrelated = stack.from_compact(5, compact(106, HOME + 500, HOME + 600, NOW + 60,
                                                  "3,23;2,32;3,23;"), NOW)
        self.assertEqual(stack.classify(staying, HOME, NOW), stack.GARRISON)
        self.assertEqual(stack.classify(standby, HOME, NOW), stack.STANDBY)
        self.assertEqual(stack.classify(outgoing, HOME, NOW), stack.OUTGOING)
        self.assertEqual(stack.classify(incoming, HOME, NOW), stack.INCOMING)
        self.assertIsNone(stack.classify(unrelated, HOME, NOW))

    def test_army_already_arrived_elsewhere_is_not_outgoing(self) -> None:
        one = stack.from_compact(1, compact(101, HOME, HOME + 1, NOW - 60,
                                            "3,23;2,32;3,23;"), NOW)
        self.assertIsNone(stack.classify(one, HOME, NOW))

    def test_view_depth(self) -> None:
        armies = [stack.from_detail(detail(100 + i, 100 + i, HOME, HOME, NOW - 60, 1), NOW)
                  for i in range(3)]
        groups = stack.view(armies, HOME, NOW)
        self.assertEqual(stack.depth(groups), 3)
        self.assertEqual(groups[stack.STANDBY], [])


class OrderTest(unittest.TestCase):

    def test_latest_reside_time_is_stack_top(self) -> None:
        oldest = stack.from_compact(1, compact(101, HOME, HOME, NOW - 3600, "3,23;2,32;3,23;", NOW - 600), NOW)
        middle = stack.from_compact(2, compact(102, HOME, HOME, NOW - 3600, "3,23;2,32;3,23;", NOW - 120), NOW)
        newest = stack.from_compact(3, compact(103, HOME, HOME, NOW - 3600, "3,23;2,32;3,23;", NOW - 30), NOW)
        rows = stack.garrison_stack([oldest, middle, newest], HOME, NOW)
        self.assertEqual([one.id for one in rows], [3, 2, 1])

    def test_same_second_ties_by_army_id(self) -> None:
        first = stack.from_compact(9, compact(101, HOME, HOME, NOW - 60, "3,23;2,32;3,23;", NOW - 100), NOW)
        second = stack.from_compact(4, compact(102, HOME, HOME, NOW - 60, "3,23;2,32;3,23;", NOW - 100), NOW)
        rows = stack.garrison_stack([first, second], HOME, NOW)
        self.assertEqual([one.id for one in rows], [4, 9])

    def test_unknown_reside_time_goes_last(self) -> None:
        known = stack.from_detail(detail(1, 101, HOME, HOME, NOW - 60, 1, reside=NOW - 30), NOW)
        unknown = stack.from_detail(detail(2, 102, HOME, HOME, NOW - 60, 1), NOW)
        rows = stack.garrison_stack([unknown, known], HOME, NOW)
        self.assertEqual([one.id for one in rows], [1, 2])


class GridTest(unittest.TestCase):

    def test_ring_is_nine_cells_and_keeps_center(self) -> None:
        cells = stack.ring(HOME)
        self.assertEqual(len(cells), 9)
        self.assertIn((686, 378, HOME), cells)

    def test_ring_respects_bounds(self) -> None:
        cells = stack.ring(10000 + 0, bounds=(2000, 2000))  # (1,0)：左边越界
        self.assertEqual(len(cells), 6)

    def test_coverage_counts_each_army_once(self) -> None:
        here = stack.from_detail(detail(1, 101, HOME, HOME, NOW - 60, 1), NOW)
        outgoing = stack.from_compact(2, compact(102, HOME, HOME + 1, NOW + 60,
                                                 "3,23;2,32;3,23;"), NOW)
        cells = {cell["wid"]: cell for cell in stack.coverage([here, outgoing], HOME)}
        # here 的 home 与 target 都是本格：只算一次；出发布队也从本格出发 ⇒ 本格 2 支
        self.assertEqual(cells[HOME]["armies"], 2)
        self.assertEqual(cells[HOME + 1]["armies"], 1)
        self.assertTrue(cells[HOME + 1]["seen"])
        self.assertFalse(cells[HOME - 1]["seen"])
        self.assertIn("已知 2/9 格", stack.coverage_line([here, outgoing], HOME))


if __name__ == "__main__":
    unittest.main()

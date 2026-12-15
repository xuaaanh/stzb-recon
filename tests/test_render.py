"""单行渲染（PLAN §1.3 / §7.5）：逐字段口径、列对齐、`-v` 只追加。"""

from __future__ import annotations

import tempfile
import unittest

from stzb_auto import render, resolver, stack, watcher

from . import support

HEADER = "[19:42:10] 点击 (686,378) 战场   测试丨角色甲 · 示例同盟甲   耐久 84/250   驻守栈 深 3"


class CellTest(unittest.TestCase):

    def test_treasure_cell(self) -> None:
        self.assertEqual(render.treasure_cell(None), "—")
        self.assertEqual(render.treasure_cell(
            {"name": "游飘", "level": 10, "affix": {"name": "筹算", "value": 3}}), "游飘Lv10·筹算3")
        self.assertEqual(render.treasure_cell({"name": "少府", "level": 10, "affix": None}),
                         "少府Lv10·—")
        self.assertEqual(render.treasure_cell({"id": 1098, "level": 10, "affix": None}), "1098Lv10·—")

    def test_skill_cell_shows_level_only_when_not_max(self) -> None:
        hero = {"skills": [{"name": "驱虎吞狼", "level": 10}, {"name": "众谋不懈", "level": 7}]}
        self.assertEqual(render.skill_cell(hero), "驱虎吞狼/众谋不懈7")
        self.assertEqual(render.skill_cell({"skills": []}), "—")

    def test_hero_cell(self) -> None:
        hero = {"name": "荀彧", "level": 41, "gear": {"name": "游飘", "level": 10,
                                                     "affix": {"name": "筹算", "value": 3}},
                "skills": [{"name": "驱虎吞狼", "level": 10}]}
        self.assertEqual(render.hero_cell(hero), "荀彧41 游飘Lv10·筹算3 驱虎吞狼")

    def test_width_counts_chinese_as_two(self) -> None:
        self.assertEqual(render.width("荀彧41"), 6)
        self.assertEqual(render.pad("荀彧", 6), "荀彧  ")


class TileTest(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = support.temp_store(self._tmp.name)
        self.db.ingest(support.PROBE, support.tables())
        self.library = resolver.Library(self.db)
        self.clicks = list(watcher.replay(support.PROBE))
        for click in self.clicks:  # 和 CLI 一样：先入库，再渲染（第 4 次点击要用库里上次见到的）
            self.db.put_armies(click.armies.values(), click.at)

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def lines(self, index: int, verbose: bool = False) -> list[str]:
        click = self.clicks[index]
        groups, stale = render.prepare(click, self.db)
        return render.render(click, groups, self.library, verbose=verbose, stale=stale)

    def test_single_line_per_army(self) -> None:
        lines = self.lines(0)
        self.assertEqual(lines[0], HEADER)
        self.assertEqual(len(lines), 10)          # 头 + 3 驻守 + 3 组标题 + 3 支
        self.assertEqual([line.split("  ")[0] for line in lines[1:4]], ["0", "1", "2"])
        for line in lines[1:4]:
            self.assertRegex(line, r"兵力 \d+  红度 [0-9?]/[0-9?]/[0-9?]$")

    def test_stack_order_matches_reside_time(self) -> None:
        lines = self.lines(0)
        self.assertIn("荀彧41", lines[1])   # 19:41:40 驻守的（最新）在最上层
        self.assertIn("曹操40", lines[2])
        self.assertIn("吕布41", lines[3])

    def test_garrison_rows_line_up_on_the_troop_column(self) -> None:
        rows = self.lines(0)[1:4]
        # 汉字的字符下标和终端列宽不是一回事，得按列宽比
        columns = [render.width(line[:line.index("兵力")]) for line in rows]
        self.assertEqual(len(set(columns)), 1, rows)

    def test_treasure_and_skill_level_are_visible(self) -> None:
        text = "\n".join(self.lines(0))
        self.assertIn("曹操40 — 魏武之世", text)      # 没宝物写 —
        self.assertIn("少府Lv10·—", text)             # 有宝物没词条
        self.assertIn("神兵天降5", text)              # 战法等级 ≠10
        self.assertIn("明其虚实1", text)

    def test_groups_are_labelled(self) -> None:
        lines = self.lines(0)
        self.assertIn("待命 1 支（按到达时间）", lines)
        self.assertIn("出发 1 支（按到达时间）", lines)
        self.assertIn("来袭 1 支（按到达时间）", lines)
        self.assertIn("←测试丨戊队  19:47:10 到", lines[-1])

    def test_verbose_only_appends(self) -> None:
        plain, verbose = self.lines(0), self.lines(0, verbose=True)
        self.assertGreater(len(verbose), len(plain))
        rest = verbose[:]
        for line in plain:                       # 默认那几行一字不改、顺序不变
            self.assertIn(line, rest)
            rest = rest[rest.index(line) + 1:]
        self.assertTrue(any("状态 驻守·is_stay" in line for line in verbose))
        self.assertTrue(any("红度 5（战报）" in line for line in verbose))
        self.assertFalse(any("九宫格" in line for line in verbose))

    def test_click_without_armies_says_so(self) -> None:
        lines = self.lines(2)
        self.assertEqual(len(lines), 2)
        self.assertIn("本次未观测到部队", lines[1])

    def test_fourth_click_falls_back_to_the_store(self) -> None:
        lines = self.lines(3)
        self.assertIn("（本次没回部队数据）", lines[0])
        self.assertTrue(all(line.endswith(render.MARK_STALE) for line in lines[1:4]))
        self.assertIn("驻守栈 深 3", lines[0])
        verbose = self.lines(3, verbose=True)
        self.assertTrue(any("上次记录" in line for line in verbose))
        self.assertTrue(any("上次见到 19:42:10" in line for line in verbose))

    def test_unknown_lineup_is_marked_not_invented(self) -> None:
        tracks = watcher.Watcher()
        tracks.feed(100.0, True, watcher.ASK_TILE, [686, 378])
        row = [0] * 33
        row[1] = 777
        row[2] = row[3] = 6860378
        row[5] = 50
        row[9] = 14
        row[16] = "1,1;2,2;3,3;"      # 三个兵种都没进阶 → 认不出阵容
        tracks.feed(100.2, False, watcher.TILE_ENTITIES, [0, {}, 0, 0, 0, 0, {"1": row}])
        click = tracks.drain(101.0)[0]
        groups, stale = render.prepare(click, self.db)
        lines = render.render(click, groups, self.library, verbose=True, stale=stale)
        self.assertIn("阵容未知", lines[1])
        self.assertIn(render.MARK_UNSEEN, lines[1])
        self.assertIn("兵力 ?  红度 ?/?/?", lines[1])
        self.assertTrue(any("进阶" in line for line in lines))


if __name__ == "__main__":
    unittest.main()

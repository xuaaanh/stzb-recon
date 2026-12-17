"""M4：点击 → 胜率表（fight 的 `f` 与 `stack --measure` 共用 `assess`）。

需要引擎桥；没有引擎整个类跳过（与 `test_sim` 同口径）。
样本仍是**合成抓包**（G1），这里锁的是「驻守栈 → 目标 → 表」这条链的口径，不是真机数值。
"""

from __future__ import annotations

import io
import queue
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from stzb_auto import __main__ as entry
from stzb_auto import assess, bridge, fight, render, resolver, sim, store, watcher
from stzb_auto import teams as teams_module

from . import support
from .test_sim import make_team


def run_cli(*argv: str) -> tuple[int, str]:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = entry.main(list(argv))
    return code, buffer.getvalue()


class AssessTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        try:
            bridge.shared().ping()
        except bridge.BridgeError as exc:
            raise unittest.SkipTest(f"引擎桥不可用：{exc}") from None
        cls.tables = support.tables()

    @classmethod
    def tearDownClass(cls) -> None:
        bridge.close_shared()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.db = store.Store(self.folder / "stzb.sqlite")
        self.db.ingest(support.PROBE, self.tables)
        self.library = resolver.Library(self.db)
        teams_module.save(make_team("甲"), self.folder)
        self.mine = [teams_module.load("甲", self.folder)]
        self.clicks = list(watcher.replay(support.PROBE))
        self.options = sim.Options(db=self.db.path, teams_dir=self.folder, runs=40,
                                   troops="actual", jobs=1)

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    # ---- 工具 ---------------------------------------------------------

    def groups(self, index: int = 0) -> tuple[dict, bool]:
        click = self.clicks[index]
        self.db.put_armies(click.armies.values(), click.at)
        return render.prepare(click, self.db)

    def target_list(self, index: int = 0) -> list[assess.Target]:
        groups, stale = self.groups(index)
        return assess.targets(groups, self.library, self.tables, stale=stale)

    def table(self, target: assess.Target, runs: int | None = None) -> str:
        options = sim.Options(db=self.db.path, teams_dir=self.folder,
                              runs=runs or self.options.runs, troops="actual", jobs=1)
        return "\n".join(assess.lines_for(target, self.mine, options, self.tables, self.db, {}))

    # ---- 目标 ---------------------------------------------------------

    def test_targets_are_the_garrison_stack_only(self) -> None:
        groups, _stale = self.groups(0)
        self.assertEqual(len(groups["待命"]), 1)   # 这三组都存在，但都不该进测算
        self.assertEqual(len(groups["出发"]), 1)
        self.assertEqual(len(groups["来袭"]), 1)
        found = self.target_list()
        self.assertEqual([target.pos for target in found], ["0", "1", "2"])
        self.assertEqual(found[0].label, "驻守#0 测试丨角色甲·战报6274068")
        self.assertEqual([slot["heroId"] for slot in found[0].team["slots"]], ["h24", "h807", "h23"])
        self.assertEqual(found[0].error, "")

    def test_stale_click_is_labelled(self) -> None:
        self.groups(0)                 # 先让库里记下这块地上的部队
        found = self.target_list(3)    # 第四次点击：客户端没回数据，回落库里「上次见到」
        self.assertEqual(len(found), 3)
        self.assertIn("（上次见到）", found[0].label)

    # ---- 表 -----------------------------------------------------------

    def test_table_is_the_sim_format(self) -> None:
        text = self.table(self.target_list()[0])
        for piece in ("对手 驻守#0 测试丨角色甲·战报6274068", "兵力 实际 10100/9100/9100",
                      "我方队伍", "胜率", "胜 / 负 / 平", "场次 40", "仅供参考"):
            self.assertIn(piece, text)

    def test_same_seed_gives_the_same_table(self) -> None:
        target = self.target_list()[0]
        self.assertEqual(self.table(target), self.table(target))

    def test_no_team_is_a_hint_not_a_crash(self) -> None:
        lines = assess.lines_for(self.target_list()[0], [], self.options, self.tables, self.db, {})
        self.assertEqual(len(lines), 1)
        self.assertIn("没有我方队伍", lines[0])
        self.assertIn("t 换队伍", lines[0])

    def test_unknown_lineup_is_not_guessed(self) -> None:
        target = assess.Target(pos="0", label="驻守#0 某人", team=None,
                               error="阵容未知（三兵种 11/23/23）：兵种没进阶，分辨不出阵容")
        lines = assess.lines_for(target, self.mine, self.options, self.tables, self.db, {})
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("  [不可模拟] 驻守#0 某人："), lines[0])

    def test_blocked_enemy_keeps_the_reason(self) -> None:
        """第三支驻守：词条不属于这件宝物 → 校验拦住，原因照写（不换将、不丢词条）。"""
        target = self.target_list()[2]
        # 同玩家同三将的另一份档案兵种不同，不应串到当前目标。
        self.assertIn("6274069", target.label)
        target.team["slots"][0]["treasure"]["affix"] = {"name":"仁心","value":10}
        text = self.table(target)
        self.assertIn("[不可模拟]", text)
        self.assertIn("不属于", text)

    def test_click_without_garrison_says_so(self) -> None:
        groups, stale = self.groups(2)   # (700,400)：一支部队都没回
        lines = assess.run(groups, self.library, self.mine, self.options,
                           self.tables, self.db, {}, stale=stale)
        self.assertEqual(len(lines), 1)
        self.assertIn("尚未观测到驻守部队", lines[0])

    # ---- fight 的后台线程 ----------------------------------------------

    def test_worker_streams_progress_then_table(self) -> None:
        outbox: queue.Queue = queue.Queue()
        fight.measure_worker(self.target_list()[:1], self.mine, self.options,
                             self.tables, str(self.db.path), {}, outbox)
        items = []
        while not outbox.empty():
            items.append(outbox.get())
        self.assertEqual([kind for kind, _payload in items], ["progress", "lines", "done"])
        self.assertIn("测算中 1/1", items[0][1])
        self.assertIn("胜率", "\n".join(items[1][1]))
        self.assertIn("测算完 1 支", items[2][1])

    # ---- 离线重放（stack --measure）------------------------------------

    def test_stack_measure_end_to_end(self) -> None:
        code, out = run_cli("stack", "--probe", str(support.PROBE),
                            "--db", str(self.folder / "cli.sqlite"),
                            "--measure", "--mine", "甲", "--teams-dir", str(self.folder),
                            "--runs", "20")
        self.assertEqual(code, 0, out)
        self.assertIn("对手 驻守#0 测试丨角色甲·战报6274068", out)
        self.assertIn("兵力 满编 10100/9100/9100", out)
        self.assertIn("胜率", out)
        self.assertIn("尚未观测到驻守部队", out)          # 第三次点击一块空地
        self.assertIn("（上次见到）", out)                 # 第四次点击回落库里

    def test_stack_measure_without_teams_is_a_hint(self) -> None:
        code, out = run_cli("stack", "--probe", str(support.PROBE),
                            "--db", str(self.folder / "cli2.sqlite"),
                            "--measure", "--teams-dir", str(self.folder / "空目录"),
                            "--runs", "10")
        self.assertEqual(code, 0, out)
        self.assertIn("没有我方队伍", out)
        self.assertNotIn("对手 驻守", out)


if __name__ == "__main__":
    unittest.main()

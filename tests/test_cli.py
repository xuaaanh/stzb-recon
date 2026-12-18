"""命令行：import / show / gaps 三条命令在样本抓包上真的能跑通。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from stzb_auto import __main__ as cli

from . import support


def run(*argv: str) -> tuple[int, str]:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = cli.main(list(argv))
    return code, buffer.getvalue()


class CommandTest(unittest.TestCase):

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self._tmp.name) / "stzb.sqlite")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_import_then_show_then_gaps(self) -> None:
        code, out = run("import", "--probe", str(support.PROBE), "--db", self.db)
        self.assertEqual(code, 0, out)
        self.assertIn("新增战报 4 份", out)
        self.assertIn("档案 8 条", out)

        code, out = run("show", "--db", self.db)
        self.assertEqual(code, 0, out)
        self.assertIn("6274068", out)
        self.assertIn("测试丨角色甲", out)

        code, out = run("show", "6274068", "--db", self.db)
        self.assertEqual(code, 0, out)
        self.assertIn("游飘Lv10·筹算7%（3档推定）", out)
        self.assertIn("5红·战报", out)

        code, out = run("gaps", "--db", self.db, "--treasures", "--redness")
        self.assertEqual(code, 0, out)
        self.assertNotIn("程昱(100787)", out)
        self.assertIn("神速奔袭(200049)", out)
        self.assertNotIn("1098", out)
        self.assertIn("红度来源", out)

    def test_import_is_idempotent(self) -> None:
        run("import", "--probe", str(support.PROBE), "--db", self.db)
        code, out = run("import", "--probe", str(support.PROBE), "--db", self.db)
        self.assertEqual(code, 0)
        self.assertIn("新增战报 0 份", out)
        self.assertIn("跳过重复 0", out)

    def test_show_unknown_battle(self) -> None:
        run("import", "--probe", str(support.PROBE), "--db", self.db)
        code, out = run("show", "1", "--db", self.db)
        self.assertEqual(code, 1)
        self.assertIn("没有 1", out)

    def test_show_json(self) -> None:
        run("import", "--probe", str(support.PROBE), "--db", self.db)
        code, out = run("show", "6274070", "--db", self.db, "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["battle_id"], 6274070)
        self.assertEqual(data["sides"]["attack"][0]["hero_id"], 100479)

    def test_verbose_shows_engine_resolution(self) -> None:
        run("import", "--probe", str(support.PROBE), "--db", self.db)
        code, out = run("show", "6274069", "--db", self.db, "-v")
        self.assertEqual(code, 0)
        self.assertNotIn("程昱", out)  # 攻方有四星和未收录武将，守方独立保留
        self.assertIn("引擎 h479", out)
        self.assertIn("宝物编码 10101", out)

    def test_gaps_on_empty_db_is_a_hint(self) -> None:
        code, out = run("gaps", "--db", self.db)
        self.assertEqual(code, 1)
        self.assertIn("先 python -m stzb_auto import", out)

    def test_stack_replays_the_four_clicks(self) -> None:
        code, out = run("stack", "--probe", str(support.PROBE), "--db", self.db)
        self.assertEqual(code, 0, out)
        self.assertIn("共 4 次点击｜库 4 战报 / 7 部队", out)
        self.assertIn("[19:42:10] 点击 (686,378) 战场   测试丨角色甲 · 示例同盟甲   耐久 84/250"
                      "   驻守栈 深 3", out)
        self.assertIn("兵力 28300  红度 5/0/0", out)
        self.assertIn("待命 1 支（按到达时间）", out)
        self.assertIn("本次未观测到部队", out)
        self.assertIn("[本次未回数据·上次见到]", out)

    def test_stack_verbose_single_tile(self) -> None:
        code, out = run("stack", "--probe", str(support.PROBE), "--db", self.db, "-v")
        self.assertEqual(code, 0, out)
        self.assertIn("状态 驻守·is_stay", out)
        self.assertIn("依据 这人用过", out)
        self.assertNotIn("九宫格", out)

    def test_stack_on_a_capture_without_clicks(self) -> None:
        folder = Path(self._tmp.name) / "empty"
        (folder / "messages").mkdir(parents=True)
        code, out = run("stack", "--probe", str(folder), "--db", self.db)
        self.assertEqual(code, 1)
        self.assertIn("没有点击", out)


    def test_fix_confirms_a_lineup(self) -> None:
        code, out = run("fix", "--db", self.db, "--player", "测试丨戊队",
                        "--units", "11,23,23", "--lineup", "张辽/曹操/诸葛亮")
        self.assertEqual(code, 0, out)
        self.assertIn("已确认", out)
        code, out = run("fix", "--db", self.db, "--list")
        self.assertEqual(code, 0, out)
        self.assertIn("测试丨戊队  11,23,23  →  张辽/曹操/诸葛亮", out)

    def test_fix_needs_three_heroes(self) -> None:
        code, out = run("fix", "--db", self.db, "--player", "甲", "--units", "1,1,1",
                        "--lineup", "只有两个/将")
        self.assertEqual(code, 2)
        self.assertIn("三个将", out)


    def test_team_list_and_sim_list(self) -> None:
        folder = Path(self._tmp.name) / "teams"
        code, out = run("team", "--list", "--teams-dir", str(folder))
        self.assertEqual(code, 0)
        self.assertIn("还没有队伍", out)

        code, out = run("sim", "--list", "--db", self.db, "--teams-dir", str(folder))
        self.assertEqual(code, 0, out)
        self.assertIn("我方队伍", out)
        self.assertIn("库里的阵容", out)

    def test_sim_rejects_bad_runs_before_touching_the_engine(self) -> None:
        code, out = run("sim", "--runs", "0")
        self.assertEqual(code, 2)
        self.assertIn("场次要 1~2000", out)

    def test_sim_json_needs_an_explicit_enemy(self) -> None:
        code, out = run("sim", "--json")
        self.assertEqual(code, 2)
        self.assertIn("--json 要配 --enemy-json 或 --enemy-battle", out)


    def test_point_cache_set_list_remove(self) -> None:
        code, out = run("point", "--db", self.db)
        self.assertEqual(code, 0, out)
        self.assertIn("加点缓存是空的", out)

        code, out = run("point", "--db", self.db, "--set", "h24=谋略")
        self.assertEqual(code, 0, out)
        self.assertIn("已记下：荀彧(h24) → 谋略", out)

        code, out = run("point", "--db", self.db, "--list")
        self.assertEqual(code, 0, out)
        self.assertIn("h24 荀彧  → 谋略", out)

        code, out = run("point", "--db", self.db, "--remove", "h24")
        self.assertEqual(code, 0, out)
        self.assertIn("已删除：荀彧(h24)", out)

        code, out = run("point", "--db", self.db)
        self.assertIn("加点缓存是空的", out)

    def test_point_rejects_bad_stat(self) -> None:
        code, out = run("point", "--db", self.db, "--set", "h24=暴击")
        self.assertEqual(code, 2)
        self.assertIn("只能是 攻/防/谋/速", out)

    def test_players_lists_and_rebuilds(self) -> None:
        run("import", "--probe", str(support.PROBE), "--db", self.db)
        code, out = run("players", "--db", self.db, "--teams")
        self.assertEqual(code, 0, out)
        self.assertIn("玩家（按最近见到排", out)
        self.assertIn("测试丨角色甲", out)
        self.assertIn("示例同盟甲", out)
        self.assertIn("队伍（玩家 · 三兵种 → 阵容）", out)
        self.assertIn("张辽/曹操/诸葛亮", out)

        code, out = run("players", "--db", self.db, "--rebuild")
        self.assertEqual(code, 0, out)
        self.assertIn("已从 4 份战报重建：玩家 4 人｜队伍 6 支", out)

    def test_players_on_empty_db(self) -> None:
        code, out = run("players", "--db", self.db)
        self.assertEqual(code, 1)
        self.assertIn("还没有玩家", out)
        self.assertIn("按 b 读同盟战报", out)

    def test_startup_switches_between_modes(self) -> None:
        """启动器：sim 里按 m → fight；fight 里按 s → 回到 sim；最后 sim 退出（M4 的互切契约）。"""
        import queue
        from unittest import mock

        from stzb_auto import cli, sim

        with mock.patch("stzb_auto.listen.report_session"), \
                mock.patch("stzb_auto.cli.choose_teams", return_value=["甲"]), \
                mock.patch("stzb_auto.cli.choose_mode", return_value="sim"), \
                mock.patch("stzb_auto.cli.keys", return_value=queue.Queue()), \
                mock.patch("stzb_auto.sim.run",
                           side_effect=[sim.SWITCH_FIGHT, sim.SWITCH_FIGHT]) as sim_run, \
                mock.patch("stzb_auto.fight.run",
                           side_effect=[(0, "sim", ["甲"]), (0, None, ["甲"])]) as fight_run, \
                redirect_stdout(io.StringIO()):
            code = cli.main()
        self.assertEqual(code, 0)
        self.assertEqual(sim_run.call_count, 2)
        self.assertEqual(fight_run.call_count, 2)
        self.assertTrue(all(call.kwargs.get("switch") for call in sim_run.call_args_list))


if __name__ == "__main__":
    unittest.main()

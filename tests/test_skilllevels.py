"""战法等级：插值机制与「1 级 = 满级 × 比例」的口径（PLAN §4.9 / M3.5）。

**当前默认 `LEVEL1_RATIO = 1` ⇒ 等价满级**（不造变体，与直接调引擎逐位一致）。
设 `STZB_LEVEL1_RATIO=0.5` 才启用「1 级减半 + 中间插值」。

三层证据：
  1. 官方数据核对 —— `scripts/skill_extra.json` 647 个战法同时有 `desc` / `desc(level1)`，逐数字比对。
  2. 桥内逻辑单测 —— `tests/ts/skill_levels.mts`，脚本按比例自适应（parity / scaled 两种模式）。
  3. 真打一场 —— 默认两档应当打平；开 0.5 后满级 vs 全 1 级必须明显分开。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import unittest
from pathlib import Path

from stzb_auto import bridge, paths

NUMBER = re.compile(r"-?\d+(?:\.\d+)?")

#: 官方文案里没写「的几率」、但确实是几率的数字（不在「数值减半」这条规律内）
CHANCE_EXCEPTIONS = {"勇将继传"}


class OfficialRatioTest(unittest.TestCase):
    """用户 2026-11-28 的发现：所有战法数值，1 级正好是 10 级的一半。"""

    @classmethod
    def setUpClass(cls) -> None:
        path = paths.ENGINE_PATH / "scripts" / "skill_extra.json"
        if not path.is_file():
            raise unittest.SkipTest(f"引擎里没有 {path}")
        cls.rows = json.loads(path.read_text(encoding="utf-8"))

    def test_every_value_is_exactly_halved(self) -> None:
        halved = unchanged = chance = 0
        broken: list[str] = []
        for row in self.rows:
            full = row.get("desc") or ""
            one = row.get("desc(level1)") or ""
            if not one:
                continue
            before = list(NUMBER.finditer(full))
            after = list(NUMBER.finditer(one))
            if len(before) != len(after):
                continue
            for old, new in zip(before, after):
                was, now = float(old.group()), float(new.group())
                if was == 0:
                    continue
                ratio = now / was
                if abs(ratio - 1) < 1e-9:
                    unchanged += 1         # 距离/回合/次数/目标数：本来就不随等级变
                    continue
                if "几率" in full[old.end():old.end() + 8]:
                    chance += 1            # 几率类各有各的曲线，不在本规律内
                    continue
                if abs(ratio - 0.5) < 1e-9:
                    halved += 1
                elif row.get("name") not in CHANCE_EXCEPTIONS:
                    broken.append(f"{row.get('name')} {was}→{now}（×{ratio:.3f}）")

        self.assertEqual(broken, [], "这些数值不是正好一半，也不是已知的几率例外")
        self.assertGreater(halved, 1000, "可核对的数值应超过 1000 个")
        self.assertGreater(unchanged, 500)
        self.assertGreater(chance, 0)

    def test_halving_covers_most_skills(self) -> None:
        with_level1 = [row for row in self.rows if row.get("desc(level1)")]
        self.assertGreater(len(with_level1), 600)

        def changes(row: dict) -> bool:
            full = row.get("desc") or ""
            one = row.get("desc(level1)") or ""
            before = [float(match.group()) for match in NUMBER.finditer(full)]
            after = [float(match.group()) for match in NUMBER.finditer(one)]
            return any(b and abs(a / b - 1) > 1e-9 for a, b in zip(after, before) if b)

        share = sum(1 for row in with_level1 if changes(row)) / len(with_level1)
        self.assertGreater(share, 0.9, f"只有 {share:.0%} 的战法数值随等级变化")


class BridgeUnitTest(unittest.TestCase):
    """`engine/skillLevels.ts`：白名单、变体、原条目只增不改。"""

    def run_ts(self, ratio: str | None) -> dict:
        prefix = paths.find_tsx()
        if prefix is None:
            self.skipTest("找不到 tsx")
        script = Path(__file__).resolve().parent / "ts" / "skill_levels.mts"
        if not script.is_file():
            self.skipTest("缺少 tests/ts/skill_levels.mts")
        env = {**os.environ, "STZB_ENGINE_PATH": str(paths.ENGINE_PATH)}
        if ratio is None:
            env.pop("STZB_LEVEL1_RATIO", None)
        else:
            env["STZB_LEVEL1_RATIO"] = ratio
        done = subprocess.run([*prefix, str(script)], capture_output=True, text=True,
                              encoding="utf-8", cwd=str(paths.PROJECT_ROOT), env=env, timeout=120)
        self.assertEqual(done.returncode, 0, f"{done.stdout}\n{done.stderr}")
        data = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(data["ok"])
        self.assertGreater(data["anchored"], 300)
        return data

    def test_default_is_parity_with_engine(self) -> None:
        """默认口径：比例 1 ⇒ 不造变体，任何等级都等于满级。"""
        data = self.run_ts(None)
        self.assertEqual(data["mode"], "parity")
        self.assertEqual(data["level1Ratio"], 1)
        self.assertEqual(data["sample"]["v1"], 153)
        self.assertEqual(data["sample"]["v7"], 153)
        self.assertEqual(data["sample"]["idAtLevel1"], "quhu_tunlang")
        self.assertIsNone(data["chain"])

    def test_ratio_half_enables_scaling(self) -> None:
        """机制仍在：给 0.5 就回到「1 级减半、7 级插值、战法链跟着降」。"""
        data = self.run_ts("0.5")
        self.assertEqual(data["mode"], "scaled")
        self.assertEqual(data["level1Ratio"], 0.5)
        self.assertEqual(data["sample"]["v1"], 76.5)
        self.assertEqual(data["sample"]["v7"], 127.5)
        self.assertEqual(data["sample"]["idAtLevel1"], "quhu_tunlang@1")
        self.assertEqual(data["chain"]["children"][0], "luolei@3")
        self.assertAlmostEqual(data["chain"]["luoleiRate"], 148 * 0.5 + (148 * 0.5) * 2 / 9, places=6)


def _team_with(skill_id: str, level: int, troops: list[int]) -> dict:
    """三将都只带同一个战法（用来隔离单个战法的等级效果）。"""
    heroes = [("h24", 5, "轻骑兵"), ("h807", 0, "禁卫"), ("h23", 0, "轻骑兵")]
    return {"slots": [
        {
            "heroId": hero_id,
            "level": 41,
            "redness": redness,
            "secondaryTroop": troop,
            "troops": troops[index],
            "skills": [{"id": skill_id, "level": level}],
        }
        for index, (hero_id, redness, troop) in enumerate(heroes)
    ]}


def _team(level: int, troops: list[int]) -> dict:
    """一支引擎认得的队伍（荀彧魏骑），战法等级统一填 `level`。"""
    skills = [
        ["quhu_tunlang", "heneishize", "zhongmou_buxie"],
        ["qixu_rulin", "jiuzhan_shumou", "shenbing_tianjiang"],
        ["weiwu_zhishi", "yifudangguan", "fanji_zhence"],
    ]
    heroes = [("h24", 5, "轻骑兵"), ("h807", 0, "禁卫"), ("h23", 0, "轻骑兵")]
    return {"slots": [
        {
            "heroId": hero_id,
            "level": 41,
            "redness": redness,
            "secondaryTroop": troop,
            "troops": troops[index],
            "skills": [{"id": skill_id, "level": level} for skill_id in skills[index]],
        }
        for index, (hero_id, redness, troop) in enumerate(heroes)
    ]}


class BattleScalingTest(unittest.TestCase):
    """默认口径（比例 1）：等级填什么都不影响结果，且不登记任何变体。"""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.bridge = bridge.shared()
            cls.bridge.ping()
        except bridge.BridgeError as exc:
            raise unittest.SkipTest(f"引擎桥不可用：{exc}") from None

    @classmethod
    def tearDownClass(cls) -> None:
        bridge.close_shared()

    def simulate(self, mine: dict, enemy: dict, runs: int = 200) -> dict:
        return dict(self.bridge.request("simulate", mine=mine, enemy=enemy,
                                       runs=runs, seed=20261127))

    def test_mianhe_only_on_mixed_factions(self):
        def squad(ids):
            return {"slots":[{"heroId":key,"level":45,"redness":0,"skills":[]} for key in ids]}
        enemy = squad(["h2","h653","h495"])
        for ids, mixed in ((["h24","h23","h27"],False), (["h24","h23","h784"],True),
                           (["h24","h807","h784"],True)):
            mine = squad(ids)
            def samples():
                return self.bridge.request("backtest",mine=mine,enemy=enemy,runs=4,seed=107)["samples"]
            baseline = samples()
            mine["slots"][0]["skills"] = [{"id":"mianhe_xinxi","level":1}]
            low = samples()
            mine["slots"][0]["skills"][0]["level"] = 10
            high = samples()
            self.assertEqual(low != baseline, mixed)
            self.assertEqual(low != high, mixed)

    def test_level_is_ignored_by_default(self) -> None:
        troops = [10100, 9100, 9100]
        forward = self.simulate(_team(10, troops), _team(1, troops))
        backward = self.simulate(_team(1, troops), _team(10, troops))
        self.assertEqual(forward.get("variants"), [], "默认口径不该造变体")
        self.assertAlmostEqual(forward["winRate"], 0.5, delta=0.12, msg=forward)
        self.assertAlmostEqual(backward["winRate"], 0.5, delta=0.12, msg=backward)


class ScaledBattleTest(unittest.TestCase):
    """开 `STZB_LEVEL1_RATIO=0.5` 后：等级要真的生效（单独起一个桥进程，避免污染默认口径）。"""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.bridge = bridge.Bridge(extra_env={"STZB_LEVEL1_RATIO": "0.5"})
            cls.bridge.ping()
        except bridge.BridgeError as exc:
            raise unittest.SkipTest(f"引擎桥不可用：{exc}") from None

    @classmethod
    def tearDownClass(cls) -> None:
        cls.bridge.close()

    def simulate(self, mine: dict, enemy: dict) -> dict:
        return dict(self.bridge.request("simulate", mine=mine, enemy=enemy,
                                       runs=100, seed=20261127))

    def test_level_matters(self) -> None:
        troops = [10100, 9100, 9100]
        forward = self.simulate(_team(10, troops), _team(1, troops))
        backward = self.simulate(_team(1, troops), _team(10, troops))
        self.assertGreater(forward["winRate"], 0.6, forward)
        self.assertLess(backward["winRate"], 0.4, backward)
        self.assertGreater(forward["winRate"] - backward["winRate"], 0.3)

    def test_chained_skills_follow_parent_level(self) -> None:
        """河内世泽的伤害全在子战法里：链上的落雷/迷阵…必须跟着父战法一起降到 4 级。"""
        troops = [10100, 9100, 9100]
        result = self.simulate(_team_with("heneishize", 4, troops),
                               _team_with("heneishize", 10, troops))
        variants = result.get("variants") or []
        self.assertIn("heneishize@4", variants)
        for sub in ("luolei", "mizhen", "kuidi", "jiagong", "famou", "quefu", "huoozi", "duquan"):
            self.assertIn(f"{sub}@4", variants, f"{sub} 应跟着父战法降到 4 级")
        self.assertFalse(any(variant.endswith("@10") for variant in variants))

    def test_variants_are_registered_for_low_levels(self) -> None:
        # 用 3 级这个「这次运行还没用过」的等级，避开变体缓存（同 id+等级只造一次）
        troops = [10100, 9100, 9100]
        result = self.simulate(_team(3, troops), _team(10, troops))
        variants = result.get("variants") or []
        self.assertIn("quhu_tunlang@3", variants)
        self.assertTrue(all(variant.endswith("@3") for variant in variants), variants)
        self.assertFalse(any(variant.endswith("@10") for variant in variants), "满级不该造变体")


if __name__ == "__main__":
    unittest.main()

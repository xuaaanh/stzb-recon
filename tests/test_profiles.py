"""档案：入库口径、引擎解析、缺口登记、红度来源统计（PLAN §3 / §7）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from stzb_auto import profiles, protocol

from . import support


class ArchiveTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = support.tables()

    def test_affix_name_is_attached(self) -> None:
        archived = profiles.archive(protocol.parse(support.report(6274068)), self.tables)
        gear = archived["heroes"]["attack"][0]["gear"]
        self.assertEqual(gear["affix"]["name"], "筹算")
        self.assertEqual(gear["name"], "游飘")
        self.assertEqual(gear["note"], "")

    def test_group_16_is_combat(self) -> None:
        archived = profiles.archive(protocol.parse(support.report(6274069)), self.tables)
        gear = archived["heroes"]["attack"][2]["gear"]  # 1135 奋髯 · 16xxxx
        self.assertEqual(gear["affix"]["name"], "骁锐")
        self.assertEqual(gear["note"], "")

    def test_no_engine_ids_in_archive(self) -> None:
        archived = profiles.archive(protocol.parse(support.report(6274068)), self.tables)
        self.assertNotIn("engine", archived["heroes"]["attack"][0])


class ResolveTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = support.tables()
        cls.parsed = protocol.parse(support.report(6274068))

    def test_resolved_hero_has_engine_id_and_skills(self) -> None:
        hero = self.parsed["sides"]["attack"][0]
        res = profiles.resolve_hero_row(hero, self.tables)
        self.assertEqual(res["hero"], "h24")
        self.assertEqual(res["skills"], ["quhu_tunlang", "heneishize", "zhongmou_buxie"])
        self.assertEqual(res["troop"], "轻骑兵")
        self.assertEqual(res["gaps"], [])

    def test_xp_resolved_but_missing_skill_and_treasure_reported(self) -> None:
        parsed = protocol.parse(support.report(6274069))
        hero = parsed["sides"]["attack"][0]  # 程昱 · 审时定计/神速奔袭 · 1098
        hero["gear"]["id"] = 99999  # 实际 1098 现已支持，用未知 id 验证拒绝
        res = profiles.resolve_hero_row(hero, self.tables)
        kinds = [gap["kind"] for gap in res["gaps"]]
        self.assertEqual(res["hero"], "h787")
        self.assertEqual(kinds, ["skill", "treasure"])
        self.assertEqual([gap["name"] for gap in res["gaps"] if gap["kind"] == "skill"],
                         ["神速奔袭"])


class GapAggregationTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db = support.temp_store(cls._tmp.name)
        cls.db.ingest(support.PROBE, support.tables())
        cls.tables = support.tables()
        cls.gaps = profiles.collect_gaps(cls.db, cls.tables)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        cls._tmp.cleanup()

    def test_missing_heroes(self) -> None:
        self.assertEqual(set(self.gaps["heroes"]), {100149, 100823})
        self.assertTrue(self.gaps["heroes"][100149]["sample"])
        self.assertEqual(self.tables.resolve_hero(100787)["engine"], "h787")

    def test_missing_skills(self) -> None:
        self.assertEqual(set(self.gaps["skills"]), {200049, 200614})

    def test_missing_treasures(self) -> None:
        self.assertEqual(set(self.gaps["treasures"]), set())

    def test_missing_units(self) -> None:
        self.assertEqual(set(self.gaps["units"]), {199})

    def test_affix_notes_are_counted_not_raised(self) -> None:
        notes = self.gaps["notes"]
        self.assertFalse(any("内政" in note for note in notes))
        self.assertTrue(any("越界" in note for note in notes))
        self.assertTrue(any("无词条" in note for note in notes))

    def test_collect_gaps_is_idempotent(self) -> None:
        again = profiles.collect_gaps(self.db, self.tables)
        self.assertEqual(set(again["skills"]), set(self.gaps["skills"]))
        self.assertEqual(again["heroes"][100149]["count"], self.gaps["heroes"][100149]["count"])


class RednessStatsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db = support.temp_store(cls._tmp.name)
        cls.db.ingest(support.PROBE, support.tables())
        cls.stats = profiles.redness_stats(cls.db)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        cls._tmp.cleanup()

    def test_three_sources_are_counted(self) -> None:
        for side in ("attack", "defend"):
            self.assertGreater(sum(self.stats["sources"][side].values()), 0)
        self.assertIn("战报", self.stats["sources"]["attack"])
        self.assertIn("假设", self.stats["sources"]["attack"])

    def test_order_comparison_counts_every_comparable_hero(self) -> None:
        direct_hit, direct_both = self.stats["agree"]["direct"]
        reverse_hit, reverse_both = self.stats["agree"]["reverse"]
        self.assertEqual(direct_both, reverse_both)
        self.assertEqual(direct_both, 10)  # 4 份战报里有 10 个将的兵力能反推红度
        self.assertGreaterEqual(direct_hit, reverse_hit)


if __name__ == "__main__":
    unittest.main()

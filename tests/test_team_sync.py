"""PLAN §9 本人战报同步。以 fixtures/probe 合成攻方档案换位、换战法，模拟后续入库。"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stzb_auto import dashboard, paths, store, teams
from . import support


class PersonalTeamsTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(paths, "TEAMS_DIR", Path(tmp) / "teams"))
        self.db = self.enterContext(store.Store(Path(tmp) / "data.db"))
        self.tables = support.tables()
        self.db.ingest(support.PROBE, self.tables)
        report = self.db.report(6274068)
        self.player, self.heroes = report["attack_name"], report["sides"]["attack"]
        self.team = teams.from_archive(self.heroes, self.tables, "手动队")[0]
        for slot in self.team["slots"]:
            slot.pop("troops")
        self.restart()

    def restart(self):
        if hasattr(self, "app"):
            self.app.close()
        self.app = dashboard.Dashboard(self.db, self.tables)
        self.api = self.app.api

    def tearDown(self):
        self.app.close()

    def select(self, name=None):
        self.api("player", {"name": name or self.player})

    def rows(self):
        return self.api("lists", {})["candidates"]

    def decide(self, row, choice):
        return self.api("lineup-decision", {"choice": choice, "token": row["token"]})

    def add_report(self, battle, heroes, at=None, player=None, side="defend"):
        report = self.db.report(6274068)
        report.update(battle_id=battle, time=at or 2000000000 + battle, attack_name="", defend_name="")
        report[side + "_name"] = player or self.player
        sides = {"attack": [], "defend": []}
        sides[side] = heroes
        self.db._put_report(report, {"heroes": sides})

    def ingest(self, battle, heroes, **kwargs):
        self.add_report(battle, heroes, **kwargs)
        self.db.rebuild_teams()
        with patch.object(self.db, "ingest", return_value={"reports": [battle]}):
            self.app.ingest()

    def test_confirm_only_once_and_discover_new_trio(self):
        self.assertEqual([], self.rows())
        self.select()
        row, = self.rows()
        self.assertEqual("pending", row["status"])
        self.assertEqual([], teams.files())
        self.assertEqual([], self.app.mine)
        self.decide(row, "confirm")
        with self.assertRaises(ValueError):
            self.decide(row, "confirm")
        self.assertEqual([], self.rows())
        self.ingest(1, self.db.report(6274071)["sides"]["attack"])
        new, = self.rows()
        self.assertEqual("defend", new["team"]["source"]["side"])
        self.assertEqual(1, len(teams.files()))
        self.restart()
        self.assertEqual([new], self.rows())
        self.decide(new, "confirm")
        self.assertEqual(2, len(self.app.mine))

    def test_skip_an_observation_ignore_a_team_restore_and_isolate_roles(self):
        self.select()
        self.decide(self.rows()[0], "skip")
        self.restart()
        self.ingest(1, self.heroes, at=1)
        self.assertEqual([], self.rows())
        self.ingest(2, self.heroes[::-1])
        self.decide(self.rows()[0], "ignore")
        self.heroes[0].update(unit_id=33, level=44)
        self.ingest(3, self.heroes)
        self.restart()
        row, = self.rows()
        self.assertEqual("ignored", row["status"])
        self.assertEqual(44, row["team"]["slots"][0]["level"])
        self.select("角色乙")
        self.assertEqual(["pending", "pending"], [r["status"] for r in self.rows()])
        with self.assertRaises(ValueError):
            self.decide(row, "restore")
        self.select()
        self.decide(row, "restore")
        self.assertEqual("pending", self.rows()[0]["status"])
        self.assertEqual([], teams.files())

    def test_manual_team_updates_in_place_and_follows_hero_across_positions(self):
        self.team["morale"] = 111
        self.team["slots"][0].update(add={"speed": 4}, pointStat="defense", skills=[])
        trait = self.tables.troop_traits["禁卫"][:1]
        self.team["slots"][1]["traits"] = trait
        path = teams.save(self.team)
        self.select()
        self.assertEqual([], self.rows())
        self.assertEqual(self.player, self.app.mine[0]["owner"])
        self.assertEqual(2, len(self.app.mine[0]["slots"][0]["skills"]))
        h = self.heroes[0]
        h.update(unit_id=33, level=44, redness=4)
        h["skills"][0]["level"] = 7
        h["skills"][1] = dict(self.heroes[1]["skills"][1], level=8)
        h["gear"]["level"] = 6
        self.ingest(10, self.heroes[::-1])
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(["h23", "h807", "h24"], [s["heroId"] for s in saved["slots"]])
        self.assertEqual(111, saved["morale"])
        self.assertEqual(trait, saved["slots"][1]["traits"])
        slot = saved["slots"][2]
        self.assertEqual((44, 4, 7, "弓骑兵", 6, {"speed": 4}, "defense"),
                         (slot["level"], slot["redness"], slot["mainSkillLevel"], slot["secondaryTroop"],
                          slot["treasure"]["level"], slot["add"], slot["pointStat"]))
        self.assertEqual([{"id": "jiuzhan_shumou", "level": 8},
                          {"id": "zhongmou_buxie", "level": 10}], slot["skills"])
        self.assertNotIn("troops", slot)
        self.assertEqual([], self.rows())
        self.assertEqual([path], teams.files())

    def test_other_character_never_changes_existing_file_or_uses_its_name(self):
        self.select()
        self.decide(self.rows()[0], "confirm")
        path, = teams.files()
        before = path.read_bytes()
        self.select("角色乙")
        self.assertEqual([], self.api("lists", {})["teams"])
        self.assertEqual([], self.app.mine)
        other = self.rows()[1]
        self.assertEqual(path.stem + "（2）", other["team"]["name"])
        self.decide(other, "confirm")
        self.assertEqual(before, path.read_bytes())
        self.select()
        self.assertEqual([path.stem], [t["name"] for t in self.app.mine])

    def test_multiple_presets_require_same_positions_and_skills(self):
        matched = teams.save(self.team)
        alt = copy.deepcopy(self.team)
        alt["slots"][0]["skills"] = []
        others = [teams.save(dict(alt, name="战法不同")),
                  teams.save(dict(self.team, name="站位不同", slots=self.team["slots"][::-1]))]
        before = [p.read_bytes() for p in others]
        self.select()
        self.heroes[0]["skills"][1]["level"] = 8
        self.heroes[0]["level"] = 46
        self.ingest(2, self.heroes)
        slot = teams.load(matched.stem)["slots"][0]
        self.assertEqual((46, 8), (slot["level"], slot["skills"][0]["level"]))
        saved = matched.read_bytes()
        self.heroes[0]["level"] = 47
        self.heroes[0]["skills"][1] = self.heroes[1]["skills"][1]
        self.ingest(3, self.heroes)
        self.assertEqual(before, [p.read_bytes() for p in others])
        self.assertEqual(saved, matched.read_bytes())
        self.assertEqual([], self.rows())

    def test_missing_fields_and_old_reports_cannot_erase_configuration(self):
        self.select()
        self.decide(self.rows()[0], "confirm")
        self.heroes[0].update(redness_src="假设", redness=3, skills=[], unit_id=None, gear=None)
        self.heroes[1]["skills"][1].update(id=9999999, name="未知战法")
        self.ingest(10, self.heroes)
        self.assertEqual(self.team["slots"], self.app.mine[0]["slots"])
        self.heroes[0]["level"] = 45
        self.ingest(9, self.heroes[::-1], at=2000000010)
        self.assertEqual(self.team["slots"], self.app.mine[0]["slots"])
        self.ingest(11, self.heroes[::-1], at=2000000010)
        self.assertEqual(45, self.app.mine[0]["slots"][2]["level"])

    def test_no_stale_confirmation_or_editor_write(self):
        self.select()
        row, = self.rows()
        self.ingest(1, self.heroes[::-1])
        with self.assertRaises(ValueError):
            self.decide(row, "confirm")
        self.assertEqual([], teams.files())
        self.decide(self.rows()[0], "confirm")
        saved, = self.api("lists", {})["teams"]
        self.ingest(2, self.heroes)
        with self.assertRaisesRegex(ValueError, "新战报"):
            self.api("save", dict(team=saved, original=saved["name"], reportSync=saved["reportSync"]))
        self.assertEqual("h24", self.app.mine[0]["slots"][0]["heroId"])

    def test_batch_keeps_last_observed_values_when_newest_report_lacks_fields(self):
        self.select()
        self.decide(self.rows()[0], "confirm")
        self.heroes[0]["skills"][1]["level"] = 6
        self.add_report(20, self.heroes, side="attack")
        self.heroes[0].update(level=48, skills=[])
        self.ingest(21, self.heroes[::-1])
        slot = self.app.mine[0]["slots"][2]
        self.assertEqual((48, 6), (slot["level"], slot["skills"][0]["level"]))
        self.assertEqual(21, self.app.mine[0]["source"]["battle"])

    def test_manual_save_stays_until_next_report_and_replay_is_read_only(self):
        self.select()
        self.team["slots"][0]["skills"] = []
        self.api("save", {"team": self.team})
        self.restart()
        self.assertEqual([], self.rows())
        self.assertEqual([], self.app.mine[0]["slots"][0]["skills"])
        with patch.object(self.app, "replay", support.PROBE):
            self.ingest(3, self.heroes)
            self.assertEqual([], self.app.mine[0]["slots"][0]["skills"])
        self.restart()
        self.assertEqual(2, len(self.app.mine[0]["slots"][0]["skills"]))

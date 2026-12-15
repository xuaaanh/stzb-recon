"""PLAN §9 兵种特性。用 tests/fixtures 的合成战报核验预设与模拟入参。"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stzb_auto import dashboard, store, traits
from . import support


class TraitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.db = store.Store(self.path)
        self.addCleanup(self.db.close)
        self.tables = support.tables()
        self.db.ingest(support.PROBE, self.tables)
        self.app = dashboard.Dashboard(self.db, self.tables)
        self.addCleanup(self.app.close)
        self.request = dict(battle_id=6274068, side="attack")
        self.owner = self.db.report(6274068)["attack_name"]
        self.sample = self.report()
        self.changes = [dict(heroId=s["heroId"], secondaryTroop=s["secondaryTroop"],
                             traits=self.tables.troop_traits[s["secondaryTroop"]][:2])
                        for s in self.sample["slots"]]

    def report(self):
        return self.app.api("report", self.request)["team"]

    def configure_own(self):
        mine = copy.deepcopy(self.sample)
        mine["name"] = "镜像"
        for s, c in zip(mine["slots"], self.changes):
            s["traits"] = c["traits"]
            s["level"] = 50
            s.pop("troops", None)
        self.app.book.configured = [mine]
        self.app.api("player", {"name":self.owner})
        return mine

    def test_new_library_has_no_default_owner(self):
        self.assertEqual("", self.app.api("status", {})["player"])
        self.app.api("player", {"name": self.owner})
        self.assertEqual(self.owner, traits.TraitBook(self.db, self.tables).player)

    def test_own_mirror_and_player_switch(self):
        self.app.api("trait-presets", {"changes":[dict(c,traits=[]) for c in self.changes]})
        mine = self.configure_own()
        result = self.report()
        for s, saved, raw in zip(result["slots"],mine["slots"],self.sample["slots"]):
            self.assertEqual(s["traitSource"],traits.OWN)
            self.assertEqual(s["traits"],saved["traits"])
            for k in ["troops","skills","level","redness"]:
                self.assertEqual(s[k],raw[k])
        with patch.object(dashboard.teams, "load", return_value=mine), patch.object(
                self.app.pool, "submit", return_value=None) as submit:
            self.app.measure(dict(self.request,names=["镜像"],mode="sim",runs=1,troops="full"))
            payload = submit.call_args.args[1][0][2][0]["payload"]
            for a,b in zip(payload["mine"]["slots"],payload["enemy"]["slots"]):
                self.assertEqual(a["traits"],b["traits"])
        proxy = self.app.api("report",dict(self.request,fieldOpponent=True))["team"]
        self.assertTrue(all(s["traitSource"]==traits.PRESET for s in proxy["slots"]))
        self.app.api("player",{"name":"别人"})
        self.assertTrue(all(s["traits"]==[] for s in self.report()["slots"]))

    def test_own_mismatch_and_conflict(self):
        mine = self.configure_own()
        other = copy.deepcopy(mine)
        other["slots"][0]["traits"] = []
        self.app.book.configured.append(other)
        self.assertNotIn("traits",self.report()["slots"][0])
        self.assertEqual(self.report()["slots"][1]["traitSource"],traits.OWN)
        self.app.book.configured = [dict(mine,slots=mine["slots"][::-1])]
        self.assertTrue(all("traits" not in s for s in self.report()["slots"]))

    def test_choose_then_reuse_across_owners_and_restart(self):
        request = dict(self.request,names=["已选"],mode="sim",runs=3,troops="full")
        with patch.object(dashboard.teams, "load",return_value=self.sample):
            result = self.app.api("measure", request)
            self.assertEqual(len(result["traitChoices"]),3)
            self.assertIsNone(self.app.future)
            self.app.api("trait-presets", {"changes":self.changes})
            with patch.object(self.app.pool,"submit",return_value=None) as submit:
                self.assertEqual(self.app.api("measure", request),{})
                enemy = submit.call_args.args[1][0][2][0]["payload"]["enemy"]
                self.assertEqual([s["traits"] for s in enemy["slots"]],[c["traits"] for c in self.changes])
        with store.Store(self.path) as reopened:
            book = traits.TraitBook(reopened,self.tables,[])
            team = book.apply(copy.deepcopy(self.sample),"其他角色")
            self.assertTrue(all(s["traitSource"]==traits.PRESET for s in team["slots"]))
        self.app.api("trait-presets", {"changes":[dict(self.changes[0], traits=None)]})
        self.assertEqual(len(traits.pending(self.report())),1)
        self.assertFalse(any("traits" in s for s in self.db.report(6274068)["sides"]["attack"]))

    def test_explicit_traits_win_and_incompatible_presets_are_ignored(self):
        self.app.book.save(self.changes)
        team = self.sample
        team["slots"][0]["traits"] = ["真实档案值"]
        s = team["slots"][1]
        s["secondaryTroop"] = next(k for k,v in self.tables.troop_traits.items()
                                   if self.changes[1]["traits"][0] not in v)
        self.app.book.apply(team,self.owner)
        self.assertEqual(team["slots"][0]["traits"],["真实档案值"])
        self.assertEqual(traits.pending(team),[s])

    def test_invalid_batch_does_not_write_partial_presets(self):
        a,b,c = self.changes
        for values in (b["traits"]*2, ["错误名称"], [b["traits"][0]]*2, "疾行"):
            with self.assertRaises(ValueError):
                self.app.book.save([a,dict(b,traits=values)])
            self.assertIsNone(self.db.setting(traits.SETTING))

    def test_multiple_targets_only_ask_once(self):
        from stzb_auto.assess import Target
        targets = [Target("1","甲",self.sample), Target("2","乙",self.report()), Target("3","丙",None)]
        self.assertEqual(len(traits.pending_targets(targets)),3)

    def test_cli_choice_persists(self):
        answers = iter(["1 2", "0", "2"])
        self.assertTrue(self.app.book.ask_missing(self.sample,lambda _:next(answers),lambda _:None))
        result = self.report()["slots"]
        self.assertEqual(result[0]["traits"],self.changes[0]["traits"])
        self.assertEqual(result[1]["traits"],[])
        self.assertEqual(result[2]["traits"],self.changes[2]["traits"][1:])

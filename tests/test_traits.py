"""PLAN §9 本人战报与兵种特性。用 tests/fixtures 合成战报核验建队、等级、预设与模拟入参。"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stzb_auto import dashboard, paths, store, teams, traits
from . import support


class TraitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.enterContext(patch.object(paths, "TEAMS_DIR", self.path.parent / "teams"))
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

    def test_new_team_uses_my_side_and_latest_level_across_lineups(self):
        def drafts():
            return self.app.api("my-lineups", {})["lineups"]

        self.assertEqual(drafts(), [])
        self.app.api("player", {"name": "角色乙"})
        rows = drafts()
        self.assertEqual([(r["team"]["source"]["battle"], r["team"]["source"]["side"])
                          for r in rows], [(6274071, "attack"), (6274070, "defend")])
        team = rows[1]["team"]
        self.assertEqual(team["name"], "荀彧·司马懿·曹操")
        self.assertEqual([s["heroId"] for s in team["slots"]], ["h24", "h807", "h23"])
        self.assertEqual(team["slots"][2]["level"], 40)  # 本人下一战大营，非他人同将的 41 级
        self.assertEqual(self.db.report(6274070)["sides"]["defend"][2]["level"], 38)
        self.assertFalse(any("troops" in s or "add" in s for s in team["slots"]))
        self.assertEqual(teams.files(), [])
        self.app.api("player", {"name": self.owner})
        draft, = drafts()
        self.app.api("save", {"team": draft["team"]})
        duplicate, = drafts()
        self.assertEqual(duplicate["saved"], [team["name"]])
        self.assertEqual(duplicate["team"]["name"], team["name"] + "（2）")
        self.assertEqual(len(teams.files()), 1)
        self.app.api("player", {"name": "角色甲"})
        self.assertEqual(drafts(), [])

    def test_sync_all_files_only_changes_level_and_skips_replay(self):
        original = copy.deepcopy(self.sample)
        original["slots"][0].update(level=42, add={"speed": 5}, traits=self.changes[0]["traits"])
        original["slots"][2].update(level=50, heroId="h29")
        original["source"] = {"note": "原始记录"}
        files = [teams.save(dict(original, name=name)) for name in ("一队", "二队")]
        self.app.api("player", {"name": self.owner})
        for path in files:
            expected = copy.deepcopy(original)
            expected["name"] = path.stem
            expected["slots"][0]["level"] = 41
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), expected)
        self.assertEqual(teams.sync_levels(self.app.levels), ([], []))
        self.assertEqual(self.app.book.configured, self.app.mine)
        self.assertEqual(len(self.app.mine), 2)
        with patch.object(self.app, "replay", support.PROBE), patch.object(teams, "sync_levels") as sync:
            self.app.sync_levels()
            sync.assert_not_called()

    def test_ingest_refreshes_saved_level_by_report_time_and_ignores_invalid_level(self):
        self.app.api("player", {"name": self.owner})
        stale = self.app.api("my-lineups", {})["lineups"][0]["team"]
        self.app.api("save", {"team": copy.deepcopy(stale)})
        hero = self.db.report(6274068)["sides"]["attack"][0]
        # 由样例大营构造单将残队，后入库的不一定是最近一战。
        for battle, at, level in [(8, 2000000002, 47), (9, 2000000001, 48), (10, 2000000003, 0)]:
            self.db.db.execute("INSERT INTO lineup_obs(battle_id,side,player,at,heroes_json) VALUES(?,?,?,?,?)",
                               (battle, "defend", self.owner, at, json.dumps([dict(hero, level=level)])))
        self.db.db.commit()
        self.app.cache["old"] = {}
        with patch.object(self.db, "ingest", return_value={"reports": [8, 9, 10]}):
            self.app.ingest()
        self.assertEqual(self.app.cache, {})
        self.assertEqual(self.app.mine[0]["slots"][0]["level"], 47)
        self.app.api("save", {"team": stale, "original": stale["name"]})
        self.assertEqual(teams.load(stale["name"])["slots"][0]["level"], 47)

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

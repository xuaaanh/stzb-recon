"""单格实战、五星识别和 NPC 入库边界。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stzb_auto import paths, listen, recommend, dashboard, resolver, stack, store, watcher, web
from stzb_auto.vendor import reports
from . import support
from .test_watcher import compact_row, entities


class FieldTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.db = store.Store(self.path/"db")
        self.addCleanup(self.db.close)
        self.tables = support.tables()
        self.app = dashboard.Dashboard(self.db,self.tables)
        self.addCleanup(self.app.close)
        self.w = 11350893

    def feed(self, *items):
        for item in items:
            self.app.events.put(item)
        self.app.consume(flush=True)
        return self.app.tile["rows"]

    def snapshot(self, when, units):
        body = entities(when, units)[-1] + [None] * 15
        body[21] = {"71056": [aid for aid, _ in units]}
        return when, False, watcher.MAP_ENTITIES, body

    def test_restart_shows_only_last_snapshot_as_history_until_live_refresh(self):
        unit = compact_row(7, self.w, self.w, 80, "1,21;")
        unit[0] = 5
        folder = self.path / "messages"
        folder.mkdir()
        body = self.snapshot(90, [(1, unit), (2, unit)])[3]
        body[1] = {"7": ["旧记录"]}
        (folder / "0x13A2.jsonl").write_text(json.dumps({"t":90, "body":body})+"\n", encoding="utf8")
        removal = entities(91, [])[3] + [None]*14
        removal[7], removal[20] = [2], [2,71056]
        (folder / "0x13A4.jsonl").write_text(json.dumps({"t":91, "body":removal})+"\n", encoding="utf8")
        self.app.track.load_players(self.path)
        self.assertFalse(self.app.track.latest)
        rows = self.feed((100, True, 21, [1135,893]))
        self.assertTrue(self.app.tile["incompleteMap"])
        self.assertEqual([(r["armyId"],r["player"],r["historical"]) for r in rows], [(1,"旧记录",True)])
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM army_history").fetchone()[0], 0)
        rows = self.feed(self.snapshot(105, [(1, unit)]))
        self.assertFalse(self.app.tile["incompleteMap"])
        self.assertFalse(rows[0]["historical"])
        self.assertEqual(self.feed(self.snapshot(106, [])), [])
        self.assertEqual(self.feed((107, True, 21, [1135,893])), [])

    def test_scoped_delta_before_first_snapshot_not_lost_on_click(self):
        unit = compact_row(7, self.w, self.w, 80, "1,21;")
        unit[0] = 6
        body = entities(95, [(3,unit)])[3] + [None]*14
        body[20] = [2,71056]
        rows = self.feed((95,False,watcher.TILE_ENTITIES,body), (100,True,21,[1135,893]))
        self.assertEqual([r["armyId"] for r in rows], [3])
        self.assertFalse(rows[0]["historical"])
        self.assertTrue(self.app.tile["incompleteMap"])
        self.assertEqual(self.feed(self.snapshot(101, [])), [])
        self.assertFalse(self.app.tile["incompleteMap"])

    def test_map_before_click_replaces_stack_without_history(self):
        w = self.w
        def guard(wid):
            row = compact_row(1,wid,wid,80,"1,21;")
            row[0] = 6
            return row
        units = [(1,guard(w)),(2,guard(w)),(3,guard(w+1))]
        self.app.events.put(self.snapshot(90,units))
        self.app.consume()
        for t,y,expected in [(100,893,{1,2}),(101,894,{3}),(102,893,{1,2})]:
            rows = self.feed((t,True,21,[1135,y]))
            self.assertEqual({r["armyId"] for r in rows},expected)
            self.assertTrue(all(r["source"].startswith("地图 ") for r in rows))
        self.assertEqual(self.db.db.execute("select count(*) from army_history").fetchone()[0],3)
        rows = self.feed(self.snapshot(104,units[:1]))
        self.assertEqual([r["armyId"] for r in rows],[1])
        self.assertEqual(self.feed(self.snapshot(105,[])),[])
        self.assertEqual(self.feed((106,True,21,[1135,893])),[])

    def test_scoped_removal_before_and_after_settlement(self):
        one = compact_row(1,self.w,self.w,80,"1,21;")
        one[0] = 6
        def removal(t,aid):
            body = entities(t,[])[-1] + [None]*14
            body[7],body[20] = [aid],[2,71056]
            return t,False,watcher.TILE_ENTITIES,body
        rows = self.feed(self.snapshot(99,[(1,one),(2,one)]),(100,True,21,[1135,893]),removal(100.1,1))
        self.assertEqual([r["armyId"] for r in rows],[2])
        self.assertEqual(self.feed(removal(103,2)),[])
        self.assertEqual(self.feed((104,True,21,[1135,893])),[])

    def test_live_port_is_reserved_before_capture(self):
        from unittest.mock import Mock
        app = Mock()
        with web.LocalServer(("127.0.0.1",0),web.Handler) as server:
            with self.assertRaises(OSError):
                web.serve(app,server.server_port,False,auto_start=True)
        app.start.assert_not_called()

    def test_preview_before_settlement_and_repeat_click(self):
        w = self.w
        unit = compact_row(1,w,w,80,"1,21;")
        self.feed(entities(90,[(3,unit)]),(100,True,21,[1135,893]),entities(101,[(1,unit),(2,unit)]))
        self.assertEqual(len(self.app.tile["rows"]),2)
        with patch.object(dashboard.time,"time",return_value=102.1):
            self.app.events.put((102,True,21,[1135,893]))
            self.app.consume()
            self.assertEqual(self.app.tile["rows"],[])
            self.app.events.put(entities(102.05,[(1,unit)]))
            self.app.consume()
            self.assertIsNotNone(self.app.track.click)
            self.assertEqual([r["armyId"] for r in self.app.tile["rows"]],[1])
        self.assertEqual(len(self.feed()),1)

    def test_draw_and_march_deadlines(self):
        w = self.w
        draw = compact_row(1,w,w,390,"1,21;")
        draw[0],draw[4] = 7,90
        idle = draw.copy()
        idle[0] = 5
        march = compact_row(2,w+1,w,150,"1,21;")
        rows = self.feed((100,True,21,[1135,893]),entities(101,[(1,draw),(2,idle),(3,march)]))
        self.assertEqual({r["group"]:r["deadline"] for r in rows},{"平局":390,"待命":0,"来袭":150})
        self.assertIsNone(stack.classify(self.app.click.armies[1],w,390))
        rows = self.feed(entities(105,[(1,idle)]))
        self.assertEqual(sum(r["group"]=="待命" for r in rows),2)

    def test_search_keys(self):
        self.assertIn("zhugeliang zgl",dashboard.search_key("诸葛亮"))
        self.assertIn("biqifengmang bqfm",dashboard.search_key("避其锋芒"))

    def test_one_matched_nine_unknown_same_player_separate_marches(self):
        self.db.ingest(support.PROBE,self.tables)
        self.app.library.refresh()
        w = self.w
        a = [(i,compact_row(1,w,w,80,"3,23;1,11;3,23;" if i==1 else "1,21;1,31;1,31;",70+i))
             for i in range(1,11)]
        rows=self.feed((100,True,21,[1135,893]),entities(100.8,a[:7]),entities(101,a[7:]))
        self.assertEqual(len(rows),10)
        self.assertEqual(sum(bool(r["battle"]) for r in rows),1)
        self.assertEqual(sum(r["units"]=="弩兵/死士/死士" for r in rows),9)
        self.assertFalse(any(r["historical"] for r in rows))
        self.assertNotIn("grid",self.app.tile)
        rows=self.feed(entities(110,[(i,compact_row(1,w+1,w,200,"1,21;1,31;1,31;")) for i in (11,12)]))
        self.assertEqual(sum(r["group"]=="来袭" for r in rows),2)
        rows=self.feed(entities(112,[(1,compact_row(1,w,w+1,200,"3,23;1,11;3,23;"))]))
        self.assertEqual(sum(r["group"]=="驻守" for r in rows),9)
        self.assertEqual(sum(r["group"]=="出发" for r in rows),1)
        self.assertEqual(len({r["armyId"] for r in rows}),12)

    def choose_no_traits(self, row):
        self.assertTrue(row["needsTraits"])
        self.app.api("trait-presets", {"changes":[
            dict(heroId=m["heroId"], secondaryTroop=m["secondaryTroop"], traits=[])
            for m in row["members"] if m["traitSource"] == "待选择"]})

    def test_map_batch_after_click_and_dual_advice(self):
        self.db.ingest(support.PROBE, self.tables)
        self.app.library.refresh()
        w = self.w
        idle = compact_row(1, w, w, 80, "3,23;1,11;3,23;")
        idle[0] = 5
        guard = idle.copy()
        guard[0] = 6
        incoming = compact_row(1, w+1, w, 200, "3,23;1,11;3,23;")
        batch = entities(90, [(1, idle), (2, guard)])[-1]
        rows = self.feed((100, True, 21, [1135,893]), (100.8, False, 0x13A2, batch),
                         entities(101, [(3, incoming)]))
        self.app.tick()
        self.assertIsNone(self.app.auto)
        self.assertIn("record", rows[0])
        self.choose_no_traits(rows[0])
        rows = self.app.tile["rows"]
        self.assertEqual([r["group"] for r in rows], ["驻守", "待命", "来袭"])
        self.assertFalse(any(r["historical"] for r in rows))
        self.app.mine = [{"name": "我方", "slots": []}]
        with patch.object(dashboard.sim, "prepare_batch", return_value=[]), patch.object(
                dashboard, "auto_rank", return_value={"rows": []}) as run:
            for _ in range(3):
                self.app.tick()
                if self.app.auto:
                    self.app.auto[1].result()
            self.assertEqual([c.args[2] for c in run.call_args_list], [False, True])
            self.assertTrue(all("record" in r and "monte" in r for r in rows))
            self.assertEqual([c.args[1].runs for c in run.call_args_list], [100,100])
            self.assertEqual([c.args[1].troops for c in run.call_args_list], ["full", "full"])
            self.app.api("auto-runs", {"runs":125})
            self.assertFalse(self.app.cache)
            self.assertTrue(all("record" in r and "monte" not in r for r in rows))
            self.app.tick()
            self.app.auto[1].result()
            self.assertEqual(run.call_args.args[1].runs,125)

    def test_previous_incoming_continues_and_can_be_measured(self):
        self.db.ingest(support.PROBE, self.tables)
        self.app.library.refresh()
        march = compact_row(1,self.w+1,self.w,200,"3,23;1,11;3,23;")
        old = self.feed((100,True,21,[1135,893]),entities(101,[(1,march)]))[0]
        self.choose_no_traits(old)
        old = self.app.tile["rows"][0]
        self.assertEqual(old["group"], "来袭")
        self.assertTrue(old["members"][0]["skills"])
        self.app.mine = [{"name":"我方","slots":[]}]
        with patch.object(dashboard.sim, "prepare_batch", return_value=[]), patch.object(
                dashboard, "auto_rank", return_value={"rows":[]}) as run:
            self.app.tick()
            self.app.auto[1].result()
            self.feed((105,True,21,[1135,895]))
            self.app.tick()
            result = self.app.api("status",{})
            self.assertEqual([t["wid"] for t in result["tiles"]], [self.w+2,self.w])
            self.assertIsNone(self.app.api("status",{"revision":result["revision"]})["tiles"])
            self.assertEqual(old["monte"], {"rows":[]})
            self.assertTrue(run.call_args.args[2])
            request = dict(names=["我方"],mode="fight",wid=self.w,tile=100,runs=1,
                           armyId=1,group="来袭",battle=old["battle"])
            with patch.object(dashboard.teams,"load",return_value=self.app.mine[0]), patch.object(
                    self.app.pool,"submit",return_value=None) as submit:
                self.app.measure(request)
                self.assertTrue(submit.call_args.args[-1])
                self.assertEqual(submit.call_args.args[2].troops, "full")
                self.assertIn("双方满编", self.app.job["label"])
                self.assertIn("(1135,893)",self.app.job["label"])
                self.feed((110,True,21,[1135,893]))
                self.assertEqual([t["wid"] for t in self.app.api("status",{})["tiles"]], [self.w,self.w+2])
                with self.assertRaisesRegex(ValueError,"地块已更新"):
                    self.app.measure(request)

    def test_traits_only_forward_explicit_values(self):
        self.db.ingest(support.PROBE, self.tables)
        heroes = self.db.report(6274068)["sides"]["attack"]
        team, _ = dashboard.teams.from_archive(heroes,self.tables,"测试")
        self.assertFalse(any("traits" in s for s in team["slots"]))
        troop = team["slots"][0]["secondaryTroop"]
        traits = self.tables.troop_traits[troop][:2]
        heroes[0]["traits"] = traits
        team, _ = dashboard.teams.from_archive(heroes,self.tables,"测试")
        self.assertEqual(team["slots"][0]["traits"],traits)
        self.assertNotIn("traits",team["slots"][1])

    def test_progress_and_chunk_seeds(self):
        import queue
        from unittest.mock import Mock
        engine = Mock()
        engine.request.side_effect = lambda *a,**kw: {"samples":[[1,10,20,5,1]]*kw["runs"]}
        updates = queue.SimpleQueue()
        entries = [{"mine":n, "payload":{"mine":{}, "enemy":{}}} for n in ("甲","乙")]
        opts = dashboard.sim.Options(runs=101,seed=77)
        result = dashboard.auto_rank(entries,opts,False,engine=engine,progress=updates)
        self.assertEqual([c.kwargs["seed"] for c in engine.request.call_args_list],[77,177]*2)
        self.assertEqual(updates.get_nowait()["done"],1)
        self.assertEqual(updates.get_nowait()["rows"],result["rows"])
        self.assertEqual(result["rows"][0]["win"],101)

    def test_auto_runs_persist_and_validate(self):
        self.app.api("auto-runs", {"runs": 350})
        for invalid in (0, -1, 2001, True, 20.5, None, "10"):
            with self.assertRaises(ValueError):
                self.app.api("auto-runs", {"runs": invalid})
        reopened = dashboard.Dashboard(self.db, self.tables)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.api("status", {})["autoRuns"], 350)

    def test_sim_edits_are_ephemeral_and_separate(self):
        import copy
        self.db.ingest(support.PROBE, self.tables)
        request = dict(battle_id=6274068, side="attack")
        raw = self.app.api("report", request)["team"]
        original = dict(raw, name="我方")
        mine, foe = copy.deepcopy(original), copy.deepcopy(raw)
        mine["slots"][0].update(add={"attack":5},skills=[{"id":"bubu_weiyin","level":10}],
                                secondaryTroop="轻骑兵",traits=["出奇","疾行"])
        foe["slots"][0].update(add={"defense":3},treasure={"treasureId":1025,"level":5})
        data = dict(names=["我方"],mode="sim",runs=5,direction="defend",
                    overrides={"我方":mine},team=foe,editedEnemy=True)
        before = self.db.point_fixes()
        with patch.object(dashboard.teams, "load",return_value=original), patch.object(
            self.app.pool, "submit", return_value=None) as submit, patch.object(dashboard.teams,"save") as save:
            self.app.measure(data)
            _, batches, opts, defending = submit.call_args.args
            self.assertTrue(defending)
            self.assertEqual(opts.runs, 5)
            payload = batches[0][2][0]["payload"]
            self.assertTrue(all("troops" not in s for side in payload.values() for s in side["slots"]))
            self.assertEqual(payload["mine"]["slots"][0],
                             dict({k:v for k,v in mine["slots"][0].items() if k!="troops"}, add={"attack": 5, "strategy": 85}))
            self.assertEqual(payload["enemy"]["slots"][0],
                             dict({k:v for k,v in foe["slots"][0].items() if k!="troops"}, add={"defense": 3, "strategy": 87}))
            self.app.measure(dict(data, troops="full", enemyTroops=17000))
            custom = submit.call_args.args[1][0][2][0]["payload"]
            self.assertEqual(sum(s["troops"] for s in custom["enemy"]["slots"]), 17000)
            self.assertTrue(all("troops" not in s for s in custom["mine"]["slots"]))
            with self.assertRaisesRegex(ValueError, "满编"):
                self.app.measure(dict(data, troops="actual"))
            self.assertEqual(mine["slots"][0]["add"], {"attack": 5})
            self.assertEqual(foe["slots"][0]["add"], {"defense": 3})
            self.app.measure(dict(data, overrides={}, team=raw, editedEnemy=False, direction="swap"))
            self.assertIsNone(submit.call_args.args[-1])
            plain = submit.call_args.args[1][0][2][0]["payload"]
            self.assertNotEqual(plain["mine"]["slots"][0]["skills"],mine["slots"][0]["skills"])
            with self.assertRaisesRegex(ValueError,"临时调整"):
                self.app.measure(dict(data,mode="fight"))
            with patch.object(self.tables,"troop_traits",{"轻骑兵":["出奇","疾行"]}):
                for invalid in (["出奇","出奇"],["守备"],["出奇","疾行","难测"]):
                    wrong = copy.deepcopy(mine)
                    wrong["slots"][0]["traits"]=invalid
                    with self.assertRaisesRegex(ValueError,"兵种特性"):
                        self.app.api("check-team",{"team":wrong})
            mine["slots"][0]["add"]={"attack":999}
            with self.assertRaisesRegex(ValueError,"加点"):
                self.app.measure(data)
            save.assert_not_called()
        self.assertEqual(self.db.point_fixes(),before)
        self.assertEqual(self.app.api("report", request)["team"],raw)

    def test_setup_recheck_does_not_start_capture_until_ready(self):
        with patch.object(paths, "PROBE_DIR", self.path), patch.object(dashboard, "Capture") as cap, \
                patch.object(listen, "missing_components", side_effect=[["Wireshark", "Npcap"], ["Npcap"], []]):
            self.app.start()
            self.assertEqual(self.app.api("catalog", {})["captureMissing"], ["Wireshark", "Npcap"])
            self.assertFalse(self.app.api("status", {})["active"])
            self.assertEqual(self.app.api("start", {})["captureMissing"], ["Npcap"])
            cap.assert_not_called()
            self.assertEqual(self.app.api("start", {})["captureMissing"], [])
            cap.return_value.start.assert_called_once()
            self.assertTrue(self.app.api("status", {})["active"])
            self.app.stop()

    def test_manual_start_after_each_skip_rechecks_and_reports_current_missing_components(self):
        missing = [["Wireshark（dumpcap）", "Npcap"], ["Npcap"], ["Npcap"]]
        with patch.object(listen, "missing_components", side_effect=missing) as check, \
                patch.object(dashboard, "Capture") as cap:
            self.app.start()
            for expected in missing[1:]:
                self.app.api("skip-setup", {})
                self.assertEqual(self.app.api("start", {})["captureMissing"], expected)
                self.assertFalse(self.app.api("status", {})["active"])
                self.assertEqual(self.db.setting("simulation_only"), "1")
            self.assertEqual(check.call_count, 3)
            cap.assert_not_called()

    def test_skip_setup_is_remembered_until_manual_start_succeeds(self):
        with patch.object(paths, "PROBE_DIR", self.path), patch.object(dashboard, "Capture") as cap, \
                patch.object(listen, "missing_components", return_value=["Npcap"]) as check:
            self.app.start()
            self.app.api("skip-setup", {})
            self.assertEqual(self.app.api("catalog", {})["captureMissing"], [])
            again = dashboard.Dashboard(self.db, self.tables)
            try:
                again.start()
                check.assert_called_once()
                self.assertTrue(again.api("catalog", {})["simulationOnly"])
                self.assertEqual(again.api("start", {})["captureMissing"], ["Npcap"])
                cap.assert_not_called()
                check.return_value = []
                cap.return_value.start.side_effect = RuntimeError("网卡不可用")
                with self.assertRaisesRegex(RuntimeError, "网卡不可用"):
                    again.api("start", {})
                self.assertEqual(self.db.setting("simulation_only"), "1")
                cap.return_value.start.side_effect = None
                again.api("start", {})
                self.assertFalse(again.simulation_only)
                self.assertEqual(self.db.setting("simulation_only"), "0")
            finally:
                again.close()

    def test_auto_sync_both_lists_and_repeat(self):
        from unittest.mock import Mock
        base = reports.read(support.PROBE)[6274068]
        with patch.object(listen, "missing_components", return_value=[]), patch.object(paths, "PROBE_DIR", self.path), patch.object(
                dashboard, "Capture", return_value=Mock()), patch.object(listen, "interface"):
            self.app.start()
            try:
                for mid in (0xA, 0x5C, 0xA):
                    payload = json.dumps([dict(base, battle_id=mid)]).encode()
                    frame = bytes(4) + mid.to_bytes(4, "big") + bytes(4) + bytes([2]) + payload
                    if mid == 0x5C:
                        frame += b" " * listen.probe.MAX_BODY
                    self.app.frames._one(100, False, frame)
                self.app.tick()
                self.assertEqual(self.db.stats()["reports"], 2)
                self.assertEqual(self.db.stats()["observations"], 4)
            finally:
                self.app.stop()

    def test_matchups_across_players_and_both_sides(self):
        self.db.ingest(support.PROBE, self.tables)
        row = self.db.report(6274068)
        a, d = row["sides"].values()
        for side in (a,d):
            for h in side:
                h.update(troops=100, remaining=70, wounded=10)
        d[0].update(remaining=0)
        self.db.db.execute("UPDATE reports SET result=1, attack_hp=300, defend_hp=300 WHERE battle_id=6274068")
        for name, heroes in (("attack", a), ("defend", d)):
            self.db.db.execute("UPDATE lineup_obs SET heroes_json=? WHERE battle_id=6274068 AND side=?",
                               (json.dumps(heroes), name))
        # 换成另两名玩家，反向攻守打一场平局，双方净损分别 30 和 60。
        self.db.db.execute("""INSERT INTO reports
            (battle_id,result,attack_name,defend_name,attack_hp,defend_hp)
            VALUES (777,6,'新玩家甲','新玩家乙',300,300)""")
        for side, heroes, left in (("attack", d, 80), ("defend", a, 70)):
            self.db.db.execute("INSERT INTO lineup_obs (battle_id,side,heroes_json) VALUES (777,?,?)",
                               (side, json.dumps([dict(h,remaining=left) for h in heroes])))
        for mine, enemy, win, ratio in ((a,d,.5,160/120),(d,a,0,120/160)):
            history = recommend.Matchups(self.db, self.tables)
            slots = [{"heroId": x} for x in recommend.lineup(mine, self.tables)]
            teams = [dict(name="测试", slots=slots)]
            result = history.compare(teams, enemy)["exact"][0]
            self.assertEqual(history.compare(teams, enemy[::-1])["exact"], [])
            self.assertEqual(history.compare([dict(name="错位",slots=slots[::-1])], enemy)["exact"], [])
            self.assertEqual(result["runs"], 2)
            self.assertEqual(result["winRate"], win)
            self.assertEqual((result["win"], result["loss"], result["draw"]),
                             (1, 0, 1) if mine is a else (0, 1, 1))
            self.assertAlmostEqual(result["exchange"], ratio)

    def test_allies_self_and_unknown_excluded_from_enemy_recommendations(self):
        self.db.ingest(support.PROBE, self.tables)
        self.app.library.refresh()
        self.app.player = "本人甲"
        def player(name, union):
            return [name]+[0]*11+[[1, 0, union]]
        w = self.w
        army = compact_row(2, w, w, 80, "3,23;1,11;3,23;")
        batch = entities(100, [(1, army)])[-1]
        batch[1] = {"1":player("本人甲","甲盟"), "2":player("同盟乙","甲盟")}
        rows = self.feed((99,True,21,[1135,893]), (100,False,0x13A2,batch))
        r = rows[0]
        self.assertTrue(r["battle"])
        self.assertEqual(r["relation"], "盟友")
        self.app.tick()
        self.assertNotIn("record",r)
        self.assertIsNone(self.app.auto)
        self.app.mine = [dict(name="我方", slots=[])]
        with patch.object(dashboard.teams, "load", return_value=self.app.mine[0]):
            data = dict(names=["我方"], mode="fight", tile=99, runs=1)
            with self.assertRaisesRegex(ValueError, "未观测"):
                self.app.measure(data)
            with self.assertRaisesRegex(ValueError, "排除"):
                self.app.measure(dict(data,armyId=1,group=r["group"],battle=r["battle"]))
        update = entities(105, [])[-1]
        update[1] = {"2":player("同盟乙","乙盟")}
        rows = self.feed((105,False,0x13A4,update))
        self.assertEqual(rows[0]["relation"], "对手")
        self.app.api("player", {"name":"同盟乙"})
        self.assertEqual(self.app.tile["rows"][0]["relation"], "本人")
        self.app.api("player", {"name":"未获取归属"})
        self.assertEqual(self.app.tile["rows"][0]["relation"], "待确认")

    def test_current_arrival_beats_previous_residence(self):
        r=compact_row(1,self.w,self.w,100,"1,11;1,31;1,31;",20)
        r[0],r[4],r[10]=6,70,self.w+2
        one=stack.from_compact(1,r,101)
        self.db.put_armies([one])
        cached=stack.from_row(self.db.armies_at(self.w)[0])
        self.assertEqual(cached.order_time,100)
        self.assertIn("推定",cached.time_source)

    def test_npc_owner_and_reimport(self):
        base=reports.read(support.PROBE)[6274068]
        rows=[dict(base,battle_id=i,defend_name="真人地主",**flags)
              for i,flags in enumerate([{"npc":1},{"world_npc_army":"301,1,0,0"},{"is_ai":1},
                {"defend_all_hero_info":"100457,40,9000;100458,40,9000;100459,40,9000;"},
                {"npc":"0","is_ai":"0"}],start=1)]
        folder=self.path/"messages"
        folder.mkdir()
        (folder/"report.jsonl").write_text(json.dumps({"body":rows})+"\n",encoding="utf-8")
        got=self.db.ingest(self.path,self.tables)
        self.assertEqual((got["reports"],got["npc"]),([5],4))
        self.assertEqual(self.db.stats()["observations"],2)
        self.assertEqual(self.db.player_rows()[0]["reports"],1)
        self.assertEqual(self.db.clean_npc({5:dict(base,npc=1)}),[5])
        self.assertFalse(self.db.team_rows())
        self.assertFalse(self.db.lineup_index()[0])
        self.assertEqual(self.db.stats()["reports"],0)

    def test_mixed_star_not_a_candidate(self):
        self.db.ingest(support.PROBE,self.tables)
        self.assertFalse(self.db.playable(self.db.report(6274069)["sides"]["attack"]))
        self.assertFalse(self.db.playable(self.db.report(6274071)["sides"]["defend"]))
        self.assertIsNone(self.db.newest_lineup("程昱/程昱/荀彧"))
        one=stack.Army(1,unit_ids=[11,23,199],name="角色乙")
        self.assertIsNone(resolver.Library(self.db).resolve(one)["profile"])

    @patch("stzb_auto.dashboard.bridge.shared")
    def test_field_exchange_and_attack_side(self, engine):
        engine.return_value.request.return_value={"samples":[[1,100,300,6,20],[0,300,500,8,10]]}
        payload={"mine":{"name":"本人"},"enemy":{"name":"对手"}}
        a=dashboard.field_stats(payload,2,5,False)
        d=dashboard.field_stats(payload,2,5,True)
        self.assertEqual((a["exchange"],a["win"],a["draw"]),(2,1,1))
        self.assertEqual((d["exchange"],d["loss"],d["draw"]),(.5,1,1))
        self.assertEqual((a["winRate"],d["winRate"]),(.5,0))
        self.assertEqual(engine.return_value.request.call_args.kwargs["mine"]["name"],"对手")

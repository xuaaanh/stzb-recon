"""12 月 13 日真机字段和网页的回归。仅保留断言所需的脱敏数值。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stzb_auto import backtest, dashboard, grid, paths, protocol, render, stack, store, watcher
from . import support
from .test_watcher import entities, compact_row


class Tracking(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name)/"test.sqlite"
        self.wid = 11350893

    def test_local_transition_survives_restart_and_clears_on_departure(self):
        w = self.wid
        with store.Store(self.file) as db:
            db.put_armies([stack.Army(1,user=10,home=w+1,target=w,arrive=100,staying=False)], 80)
            db.put_armies([stack.Army(1,user=10,home=w,target=w,arrive=100,staying=True)], 101)
        with store.Store(self.file) as db:
            one = stack.from_row(db.armies_at(w)[0])
            self.assertEqual(one.order_time, 100)
            self.assertIn("推定",one.time_source)
            db.put_armies([stack.Army(1,user=10,home=w,target=w+1,arrive=230,staying=False)], 130)
            db.put_armies([stack.Army(1,user=10,home=w,target=w,staying=True)], 240)
            self.assertIsNone(stack.from_row(db.armies_at(w)[0]).order_time)

    def test_partial_click_keeps_history_separate(self):
        w = self.wid
        tr = watcher.Watcher()
        tr.feed(*entities(100,[(1,compact_row(1,w,w,30,"3,23;",25))]))
        with store.Store(self.file) as db:
            tr.persist_pending(db)
            tr.feed(120,True,21,[1135,893])
            tr.feed(120.002,True,21,[1135,893])
            tr.feed(*entities(121,[(2,compact_row(2,w,w,90,"3,23;",88))]))
            clicks = tr.drain(125)
            self.assertEqual(len(clicks),1)
            groups, stale = render.prepare(clicks[0],db)
            self.assertFalse(stale)
            self.assertEqual([(o.id,o.stale) for o in groups["驻守"]], [(2,False),(1,True)])
            cells=grid.cells(clicks[0],list(tr.latest.values()))
            self.assertEqual([len(c["rows"]) for c in cells],[0,0,0,0,2,0,0,0,0])

    def test_march_and_stay_inside_one_click(self):
        w=self.wid
        tr=watcher.Watcher()
        tr.feed(99.7,True,21,[1135,893])
        tr.feed(*entities(99.8,[(1,compact_row(1,w+1,w,100,"3,23;"))]))
        tr.feed(*entities(100.1,[(1,compact_row(1,w,w,100,"3,23;"))]))
        with store.Store(self.file) as db:
            tr.persist_pending(db)
            click=tr.drain(102)[0]
            db.put_armies(click.armies.values())
            unit=click.armies[1]
            self.assertEqual(unit.local_stay,100)
            self.assertEqual(stack.position([unit,stack.Army(2,reside_time=100)],0),"同秒")
            self.assertEqual(stack.position([stack.Army(3)],0),"?")

    def test_old_record_cannot_restore_departed_army(self):
        w=self.wid
        with store.Store(self.file) as db:
            db.put_armies([stack.Army(1,home=w,target=w,staying=True,reside_time=20)],50)
            db.put_armies([stack.Army(1,home=w,target=w+1,staying=False,arrive=90)],70)
            db.put_armies([stack.Army(1,home=w,target=w,staying=True,reside_time=20)],60)
            self.assertIsNone(db.armies_at(w)[0]["reside_time"])
            self.assertEqual(db.armies_at(w)[0]["target"],w+1)

    def test_web_replay_and_team_save(self):
        with store.Store(self.file) as db, patch.object(paths,"TEAMS_DIR",Path(self.tmp.name)/"teams"):
            app=dashboard.Dashboard(db,support.tables(),support.PROBE)
            try:
                self.assertEqual(len(app.history),4)
                app.api("history",{"index":0})
                self.assertNotIn("grid",app.api("status",{})["tile"])
                data=app.api("report",{"battle_id":6274068,"side":"attack"})
                team=data["team"]
                team["name"]="复制队"
                app.api("save",{"team":team})
                self.assertNotIn("troops",app.api("lists",{})["teams"][0]["slots"][0])
                with self.assertRaises(ValueError):
                    app.api("save",{"team":team})
                team["name"]="../test"
                with self.assertRaises(ValueError):
                    app.api("save",{"team":team})
                with self.assertRaises(ValueError):
                    app.start()
            finally:
                app.close()


class Evidence(unittest.TestCase):
    def test_review_untrusted_names_and_missing_denominator(self):
        from stzb_auto.review import panel
        row = dict(id=1,team="吕布/木鹿大王/曹操",side="defend",opponent="<script>",
                   actual=1,own=0,enemy=500,ownMean=0,enemyMean=600,exchange=None,
                   predicted=None,interval=[],win=1,draw=0,loss=0,warnings=[])
        html=panel(dict(player="甲",rows=[row],skipped=[dict(id=2,reason="<b>")],runs=1))
        self.assertIn("&lt;script&gt;",html)
        self.assertIn("&lt;b&gt;",html)
        self.assertIn("—",html)
        self.assertNotIn("<script>",html)

    def test_defender_order_with_empty_last(self):
        r={"defend_advance":"1,1,1;3,1,1;0,1,1;0,0,0;",
           "defender_gear_info":"1020,10,20301;0,0,0;1025,5,30403;0,0,0;"}
        self.assertEqual(protocol.redness_from_advance(r,"defend"),[0,3,1])
        self.assertEqual([g and g["id"] for g in protocol.gear_entries(r,"defend")],[1025,None,1020])

    def test_gear_effects_stop_at_current_stage(self):
        t=support.tables()
        for gear,names in [(1025,["稳固"]),(1046,["安贞"]),(1070,["稳固"]),
                           (1071,["稳固","强韧"]),(1020,["破敌","骁锐"])]:
            self.assertEqual(t.treasure(gear)["effects"],names)
        self.assertEqual(t.decode_affix(20403)["affix"]["name"],"英勇")
        self.assertEqual(t.decode_affix(20301)["affix"]["name"],"破敌")

    def test_screenshot_11316331(self):
        report={"defend_all_hero_info":"100034,45,8394,4940,2438;100037,40,6222,0,2497;100703,45,7930,5703,1499;",
                "attack_all_hero_info":"100024,42,9200,2307,4780;100618,42,9200,0,3617;100476,42,9400,0,3628;"}
        own=backtest.losses(protocol.heroes(report,"defend"))
        enemy=backtest.losses(protocol.heroes(report,"attack"))
        self.assertEqual((own,enemy),(5469,13468))
        self.assertAlmostEqual(backtest.ratio(enemy,own),2.4626074)
        self.assertIsNone(backtest.ratio(100,0))

    def test_reject_missing_wounded(self):
        with self.assertRaises(ValueError):
            backtest.losses([{"troops":100,"remaining":60}]*3)

    def test_overall_exchange_is_weighted_by_loss(self):
        rows=[dict(own=x,enemy=y,ownMean=x,enemyMean=y,actual=0,win=0,draw=1,loss=0)
              for x,y in [(0,100),(100,50)]]
        self.assertEqual(backtest.summary(rows)["actualRatio"],1.5)

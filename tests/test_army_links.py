"""按 12 月 17 日实测字段构造同槽换将、地图事件和速度样本，不依赖本地抓包。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stzb_auto import army_links, dashboard, render, resolver, watcher
from . import support
from .test_watcher import compact_row, entities


T = 1795779730
HOME = 5010501
TARGET = 5030503


def march(start, duration, target=TARGET, classes="133", state=3, user=7):
    row = compact_row(user, HOME, target, start + duration, "", 21) + [22, 3]
    row[0], row[4] = state, start
    row[15] = "".join(f"0,0,{i};" for i in classes)
    return entities(start + .5, [(123, row)])


def detail(start, ids, speed, duration=54, target=TARGET, classes="133"):
    return start + .6, False, 60, dict(
        armyid=123, userid=7, state=3, speed=speed, march_show_speed=speed, target_type=14,
        begin_time=start, end_time=start+duration, reside_time=21,
        reside_wid=HOME, target_wid=target,
        facade_ids="".join(f"0,0,{i};" for i in classes),
        base_heroid_u=ids[0], middle_heroid_u=ids[1], front_heroid_u=ids[2])


def battle(at=T, bid=6274068, wid=6860378):
    event = [bid, wid, 0, at] + [""] * 7 + ["123,20000,10000", "456,20000,5000"]
    return at+.5, False, 5028, [None]*13 + [{"87": [10, json.dumps(event)]}]


class ArmyLinksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.db = support.temp_store(tmp.name)
        self.addCleanup(self.db.close)
        self.db.ingest(support.PROBE, support.tables())
        self.library = resolver.Library(self.db)
        self.track = watcher.Watcher()

    def resolve(self, player, aid=123):
        one = self.track.latest[aid]
        one.name = player
        return self.library.resolve(one)

    def save_frames(self, *frames):
        folder = self.path / "messages"
        folder.mkdir(exist_ok=True)
        for t, client, mid, body in frames:
            if mid == watcher.TILE_ENTITIES and isinstance(body[1], dict):
                body[1]["7"] = ["测试丨角色甲"]
            with (folder / f"0x{mid:04X}.jsonl").open("a", encoding="utf8") as f:
                f.write(json.dumps(dict(t=t, body=body, d="C" if client else "S")) + "\n")
        return self.db.ingest(self.path, support.tables())["slot_changes"]

    def test_persistent_slot_survives_restart_speed_and_old_cursor(self):
        self.assertEqual(self.save_frames(march(T-20, 30, classes="233"), battle()), 1)
        self.assertEqual(self.save_frames(), 0)
        from stzb_auto.store import Store
        with Store(self.db.path) as reopened:
            reopened._tables = support.tables()
            self.library = resolver.Library(reopened)
            self.track.feed(*march(T+10, 300, classes="233"))
            self.track.feed(*march(T+400, 20, classes="323"))
            self.assertTrue(self.track.latest[123].slot.warning)
            result = self.resolve("测试丨角色甲")
            self.assertIn("槽位 ID", result["basis"])
            self.assertEqual(result["profile"]["battle_id"], 6274068)
            self.assertIsNone(reopened.slot_lineup(8, 123, "测试丨角色甲"))
            self.assertIsNone(reopened.slot_lineup(7, 123, "其他人"))
            self.track.feed(*march(T+500, 20, classes="113"))
            self.assertIn("兵种已变化", self.resolve("测试丨角色甲")["why"])
        self.save_frames(march(T+500, 20, classes="113"), march(T+600, 20, classes="233"))
        self.assertIsNone(self.db.slot_lineup(7, 123, "测试丨角色甲"))

    def test_arrival_inference_retracted_on_late_duplicate(self):
        frame = march(T-20, 20, target=6860378, classes="233", state=1)
        self.save_frames(frame)
        self.assertEqual(self.db.slot_lineup(7, 123, "测试丨角色甲")["source"], "到达推测")
        row = frame[3][6]["123"]
        self.save_frames(entities(T-10, [(456, row)]))
        self.assertIsNone(self.db.slot_lineup(7, 123, "测试丨角色甲"))
        self.assertIsNone(self.db.slot_lineup(7, 456, "测试丨角色甲"))
        self.save_frames(battle())
        self.assertEqual(self.db.slot_lineup(7, 123, "测试丨角色甲")["source"], "交战")

    def test_instance_link_and_same_classes_replacement(self):
        raw = dict(battle_id=6274068, time=T, wid=6860378, attack_name="测试丨角色甲",
                   defend_name="样例丁队", attack_idu="0,11,12,13,0", attack_hero_type="0,23,32,23,")
        self.save_frames(march(T-10, 30, classes="233"), detail(T+1, (11,12,13), 19000, classes="233"),
                         (T+2, False, 92, [raw]))
        self.assertEqual(self.db.slot_lineup(7, 123, "测试丨角色甲")["source"], "实例")
        self.track.feed(*detail(T+3, (11,12,13), 19000, classes="233"))
        self.assertIn("历史实例", self.resolve("测试丨角色甲")["basis"])
        self.track.feed(*detail(T+4, (21,22,23), 19000, classes="233"))
        self.assertIsNone(self.resolve("测试丨角色甲")["profile"])
        self.save_frames(detail(T+5, (21,22,23), 19000, classes="233"))
        self.assertIsNone(self.db.slot_lineup(7, 123, "测试丨角色甲"))

    def test_event_selects_correct_side_and_battle_over_newer_same_classes(self):
        attack = march(T-20, 30, classes="233")[3][6]["123"]
        defend = march(T-20, 30, classes="113", user=9)[3][6]["123"]
        self.track.feed(*entities(T-10, [(123, attack), (456, defend)]))
        self.track.feed(*battle())
        for aid, name, side in [(123, "测试丨角色甲", "attack"), (456, "样例丁队", "defend")]:
            result = self.resolve(name, aid)
            self.assertEqual(result["basis"], "部队 ID 关联交战战报")
            self.assertEqual((result["profile"]["side"],result["profile"]["battle_id"]), (side,6274068))
        self.assertIsNone(self.resolve("角色乙")["profile"])
        self.track.feed(*march(T+50, 30, classes="323"))
        self.assertIn("历史战报推测", self.resolve("测试丨角色甲")["basis"])
        self.track.feed(*march(T+110, 30, classes="113"))
        self.assertIsNone(self.track.latest[123].slot.previous)

    def test_stale_event_other_user_and_invalid_report_never_confirm(self):
        self.track.feed(*march(T-10, 30, classes="233"))
        self.track.feed(*battle(wid=42))
        self.assertIsNone(self.resolve("测试丨角色甲")["profile"])
        self.track.feed(*march(T+10, 30, classes="233", user=8))
        self.track.feed(*battle())
        self.assertIsNone(self.track.latest[123].slot.battle)
        self.track.feed(*battle(at=T+15, bid=9988))
        self.assertIn("等待", self.resolve("角色乙")["why"])
        self.track.feed(T+17, False, 5028, [None]*13+[{"x":[10,"bad"]}])

    def test_instances_replace_same_classes_and_same_reside_even_when_reports_are_late(self):
        self.track.feed(*detail(T+10, (11,12,13), 19000, classes="233"))
        self.assertIsNone(self.resolve("测试丨角色甲")["profile"])
        raw = dict(battle_id=6274068, time=T, wid=6860378, attack_name="测试丨角色甲",
                   defend_name="样例丁队", attack_idu="0,11,12,13,0", attack_hero_type="0,23,32,23,")
        self.track.feed(T+11, False, 92, [raw])
        self.assertEqual(self.resolve("测试丨角色甲")["profile"]["battle_id"],6274068)
        self.track.feed(*detail(T+90, (14,15,16), 19000, classes="323"))
        self.assertIsNone(self.resolve("测试丨角色甲")["profile"])

    def test_rebuild_from_log_does_not_restore_positions(self):
        folder = self.path / "messages"
        folder.mkdir()
        with (folder / "0x13A4.jsonl").open("w",encoding="utf8") as f:
            for t,c,m,b in (march(T-20,30,classes="233"),battle()):
                f.write(json.dumps(dict(t=t,body=b))+"\n")
        self.track.load_players(folder.parent)
        self.assertFalse(self.track.latest)
        self.track.feed(*march(T+90,30,classes="233"))
        self.assertIn("部队 ID",self.resolve("测试丨角色甲")["basis"])

    def test_speed_detail_and_map_order_arrival_and_warning_in_both_views(self):
        target = 5020502
        first = detail(T,(11,12,13),18793,classes="131")
        second = detail(T+150,(14,15,16),16730,30,target)
        arrival = march(T+150,30,target,state=6)[3][6]["123"]
        arrival[2] = target
        app = dashboard.Dashboard(self.db,support.tables())
        self.addCleanup(app.close)
        for frame in (first,march(T,54,classes="131"),march(T+70,54,state=4),
                      march(T+150,30,target),second,second,(T+179,True,21,[502,502]),
                      entities(T+180,[(123,arrival)])):
            app.events.put(frame)
        app.consume(flush=True)
        one = app.track.latest[123]
        self.assertEqual(one.slot.instances,(14,15,16))
        self.assertIn("187.93",app.tile["rows"][0]["speedWarning"])
        self.assertIn("167.30",one.slot.warning)
        self.assertIn("-20.63",one.slot.warning)
        self.assertIn("阵容可能有误","".join(render.render(app.click,app.groups,self.library)))

    def test_only_map_uses_coordinates_and_time_not_reception_or_return(self):
        first = march(T,54,classes="131")
        for item in (first,first,march(T+60,15,state=4),march(T+120,30,5020502)):
            self.track.feed(*item)
        warning = self.track.latest[123].slot.warning
        self.assertIn("路线估速",warning)
        self.assertIn("188.56",warning)
        self.assertIn("169.71",warning)
        self.track.feed(*march(T+180,30,5020502,user=8))
        self.assertFalse(self.track.latest[123].slot.warning)

    def test_first_sighting_already_stationed_before_click(self):
        # 先收到已驻守地图，半小时后点地。不能用接收时间或点击时间替换协议时间。
        row = compact_row(7, TARGET, TARGET, T+54, "") + [22, 3]
        row[0], row[4], row[10], row[15] = 6, T, HOME, "0,0,1;0,0,3;0,0,3;"
        body = entities(T+100, [(123,row)])[3] + [None]*15
        body[21] = {str(watcher._block(TARGET)): [123]}
        track = watcher.Watcher(live_map=True)
        track.feed(T+100,False,watcher.MAP_ENTITIES,body)
        track.feed(T+1900,True,watcher.ASK_TILE,list(divmod(TARGET,10000)))
        one = track.click.armies[123]
        self.assertEqual((one.home,one.target,one.march_origin),(TARGET,TARGET,HOME))
        self.assertEqual(one.slot.speed_text,"路线估速 185.13–188.56 格/小时")
        self.assertFalse(one.slot.warning)
        track.feed(*entities(T+1901,[(123,row)]))
        self.assertIsNone(track.latest[123].slot.prior_march)

    def test_stationed_keeps_detail_and_invalid_route_does_not_create_speed(self):
        row = compact_row(7,TARGET,TARGET,T+54,"") + [22,3]
        row[0], row[4], row[10], row[15] = 6,T,HOME,"0,0,1;0,0,3;0,0,3;"
        self.track.feed(*detail(T,(1,2,3),18793))
        self.track.feed(*entities(T+60,[(123,row)]))
        self.assertEqual(self.track.latest[123].slot.speed_text,"部队速度 187.93")
        for index,value in [(10,0),(10,TARGET),(4,T+54),(4,0),(0,5),(9,0)]:
            invalid = row.copy()
            invalid[index] = value
            tr = watcher.Watcher()
            tr.feed(*entities(T+60,[(123,invalid)]))
            self.assertEqual(tr.latest[123].slot.speed_text,"")

    def test_small_changes_and_invalid_marches(self):
        before = army_links.March(T,1,2,36,100)
        for speed in (95, 99, 100, 103, 105):
            self.assertFalse(army_links.March(T+1,1,2,36,speed).warning(before))
        for speed in (94.99, 105.01):
            self.assertTrue(army_links.March(T+1,1,2,36,speed).warning(before))
        for item in (march(T,0),march(T+60,20,HOME),march(T+120,20,state=4)):
            self.track.feed(*item)
        self.assertFalse(self.track.links.marches)

    def test_five_points_and_whole_seconds_no_false_alarm(self):
        # 同队同路线加 5 点的实测差值，参数脱敏。只比 30 秒和 29 秒的点估值会误报。
        target = 5020502
        for with_details in (True,False):
            tr = watcher.Watcher()
            for start, duration, speed in ((T,30,16730), (T+60,29,17230)):
                tr.feed(*march(start,duration,target))
                if with_details:
                    tr.feed(*detail(start,(1,2,3),speed,duration,target))
            slot = tr.latest[123].slot
            self.assertFalse(slot.warning)
            self.assertEqual("169.71–175.56" in slot.speed_text,not with_details)
            self.assertEqual("172.30" in slot.speed_text,with_details)
            tr.feed(*march(T+120,25,target))
            self.assertIn("路线估速",tr.latest[123].slot.warning)

    def test_details_bypass_estimate_and_mixed_sources_use_display_speed(self):
        with patch.object(army_links.math,"dist",side_effect=AssertionError("有详情时不能反算")):
            for start in (T,T+60):
                frame = detail(start,(1,2,3),24000,42,5020502)
                frame[3]["march_show_speed"] = 12000
                self.track.feed(*march(start,42,5020502))
                self.track.feed(*frame)
                self.track.feed(start+1,False,5028,march(start,42,5020502)[3])
            slot = self.track.latest[123].slot
            self.assertEqual(slot.speed_text,"部队速度 240.00")
            self.assertFalse(slot.warning)
        self.track.feed(*march(T+120,42,5020502))
        self.assertFalse(self.track.latest[123].slot.warning)

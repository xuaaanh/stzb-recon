"""点击驱动：累积、结算时序、离线重放（PLAN §3.6 / §4.3）。"""

from __future__ import annotations

import unittest

from stzb_auto import stack, watcher

from . import support

HOME = 6860378


def compact_row(user, home, target, arrive, hero_type, reside=0):
    row = [0] * 33
    row[1] = user
    row[2] = home
    row[3] = target
    row[5] = arrive
    row[9] = 14
    row[16] = hero_type
    row[23] = reside
    return row


def entities(when, armies, players=()):
    body = [0, {}, 0, 0, 0, 0, {}]
    for player in players:
        body[1][str(player)] = [f"玩家{player}", 0]
    for army_id, row in armies:
        body[6][str(army_id)] = row
    return when, False, watcher.TILE_ENTITIES, body


class TimingTest(unittest.TestCase):
    """三条结算规则（有部队 0.5s 安静 / 一支部队都没回等 4s / 最多 8s）。"""

    def setUp(self) -> None:
        self.watcher = watcher.Watcher()

    def _click(self, when: float = 100.0) -> None:
        self.watcher.feed(when, True, watcher.ASK_TILE, [686, 378])

    def test_quiet_window_after_armies(self) -> None:
        self._click()
        self.watcher.feed(*entities(100.2, [(1, compact_row(101, HOME, HOME, 50, "3,23;2,32;3,23;"))]))
        self.assertEqual(self.watcher.drain(100.6), [])
        self.assertEqual(len(self.watcher.drain(100.8)), 1)

    def test_wait_longer_when_nothing_came(self) -> None:
        self._click()
        self.assertEqual(self.watcher.drain(103.9), [])
        self.assertEqual(len(self.watcher.drain(104.0)), 1)

    def test_cap_when_frames_keep_coming(self) -> None:
        self._click()
        self.watcher.feed(*entities(100.1, [(1, compact_row(101, HOME, HOME, 50, "3,23;2,32;3,23;"))]))
        for step in range(1, 20):  # 每 0.4s 来一帧，安静窗口永远凑不够
            when = 100.1 + step * 0.4
            self.watcher.feed(*entities(when, []))
            self.assertEqual(self.watcher.drain(when), [], when)
        self.watcher.feed(*entities(108.0, []))
        self.assertEqual(len(self.watcher.drain(108.0)), 1)

    def test_unrelated_frame_does_not_extend(self) -> None:
        self._click()
        self.watcher.feed(*entities(100.2, [(1, compact_row(101, HOME, HOME, 50, "3,23;2,32;3,23;"))]))
        self.watcher.feed(100.5, False, 0x0007, {"x": 1})  # 心跳
        self.assertEqual(len(self.watcher.drain(100.8)), 1)

    def test_incremental_armies_accumulate(self) -> None:
        self._click()
        self.watcher.feed(*entities(100.1, [(1, compact_row(101, HOME, HOME, 50, "3,23;2,32;3,23;")),
                                            (2, compact_row(102, HOME, HOME, 50, "1,11;3,23;3,23;"))]))
        self.watcher.feed(*entities(100.2, [(3, compact_row(103, HOME, HOME, 50, "1,11;1,21;3,23;"))]))
        clicks = self.watcher.drain(100.9)
        self.assertEqual(len(clicks), 1)
        self.assertEqual(sorted(clicks[0].armies), [1, 2, 3])

    def test_second_click_keeps_the_first(self) -> None:
        self._click()
        self.watcher.feed(*entities(100.2, [(1, compact_row(101, HOME, HOME, 50, "3,23;2,32;3,23;"))]))
        self.watcher.feed(100.3, True, watcher.ASK_TILE, [512, 233])
        clicks = self.watcher.flush()
        self.assertEqual([click.wid for click in clicks], [HOME, 5120233])
        self.assertTrue(clicks[0].truncated)

    def test_players_slot_names_the_armies(self) -> None:
        self._click()
        self.watcher.feed(*entities(100.1, [(1, compact_row(101, HOME, HOME, 50, "3,23;2,32;3,23;"))],
                                    players=(101,)))
        click = self.watcher.drain(100.9)[0]
        self.assertEqual(click.armies[1].name, "玩家101")


class ReplayTest(unittest.TestCase):
    """离线重放样本抓包：四次点击，四种情形。"""

    def setUp(self) -> None:
        self.clicks = list(watcher.replay(support.PROBE))

    def test_four_clicks(self) -> None:
        self.assertEqual([click.wid for click in self.clicks], [HOME, 5120233, 7000400, HOME])

    def test_first_click_has_the_whole_stack(self) -> None:
        click = self.clicks[0]
        self.assertEqual(click.tile["name"], "战场")
        self.assertEqual(click.tile["duran"], (84, 250))
        groups = stack.view(click.armies.values(), click.wid, click.at)
        self.assertEqual(stack.depth(groups), 3)
        self.assertEqual([one.id for one in groups[stack.GARRISON]],
                         [86308491, 50500103, 50500104])
        self.assertEqual([one.id for one in groups[stack.STANDBY]], [86308492])
        self.assertEqual([one.id for one in groups[stack.OUTGOING]], [86308493])
        self.assertEqual([one.id for one in groups[stack.INCOMING]], [90001234])

    def test_first_click_keeps_is_stay_over_the_guess(self) -> None:
        click = self.clicks[0]
        standby = click.armies[86308492]
        self.assertFalse(standby.staying)
        self.assertEqual(standby.state_src, stack.STATE_IS_STAY)

    def test_second_click_is_a_single_003c_army(self) -> None:
        click = self.clicks[1]
        self.assertEqual(click.tile["name"], "洛阳")
        self.assertEqual(list(click.armies), [70000001])
        self.assertEqual(click.armies[70000001].name, "角色乙")
        self.assertEqual(click.armies[70000001].source, "0x003C")

    def test_third_click_returns_nothing(self) -> None:
        self.assertEqual(self.clicks[2].armies, {})

    def test_fourth_click_returns_nothing_either(self) -> None:
        self.assertEqual(self.clicks[3].armies, {})
        self.assertEqual(self.clicks[3].frames, 0)

    def test_frames_are_read_in_time_order(self) -> None:
        frames = watcher.read_frames(support.PROBE)
        self.assertEqual(frames, sorted(frames, key=lambda item: item[0]))
        self.assertTrue(frames[0][1])  # 第一帧是客户端点的那个地块
        self.assertEqual(frames[0][2], watcher.ASK_TILE)


if __name__ == "__main__":
    unittest.main()

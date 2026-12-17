"""按玩家和部队号关联本次编队的战报（PLAN §9 同槽换将实验）。

地图 body[13] 类型 10 的 [0,1,3] 是战报号、地块、时间，[11,12] 是攻守部队。
详情中的三将实例号与原始战报 *_idu 对照。只保留索引，不从历史恢复地图成员。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass

from . import protocol

SPEED_TOLERANCE = 5


@dataclass
class March:
    """一次行军只计一次，地图和详情可能以任意顺序到达。"""
    begin: int
    origin: int
    target: int
    seconds: int
    speed: float = 0
    shown: float = 0

    @property
    def route(self):
        if self.shown:
            return self.shown, self.shown
        if self.speed:
            # 详情只给部队速度时，没有可与路线估速直接对照的行军速度。
            return None
        # 五条新版详情都符合耗时向下取整。真实耗时可能比协议秒数多不到一秒。
        distance = math.dist(divmod(self.origin, 10000), divmod(self.target, 10000))
        return distance * 3600 / (self.seconds + 1), distance * 3600 / self.seconds

    @property
    def text(self):
        if self.speed:
            return f"部队速度 {self.speed:.2f}"
        if self.shown:
            return f"行军显示速度 {self.shown:.2f}"
        low, high = self.route
        return f"路线估速 {low:.2f}–{high:.2f} 格/小时"

    def warning(self, previous):
        if not previous:
            return ""
        if self.speed and previous.speed:
            label, before, after = "部队速度", previous.speed, self.speed
            difference = abs(after - before)
            reason = "速度加点或加成也可能导致变化。"
        else:
            old, new = previous.route, self.route
            if not old or not new:
                return ""
            before, after = old[1], new[1]
            difference = max(new[0] - before, old[0] - after, 0)
            if self.shown and previous.shown:
                label, reason = "行军显示速度", "请留意行军加成变化。"
            elif self.shown or previous.shown:
                label = "行军速度"
                reason = "上次为路线估速。" if self.shown else "本次为路线估速。"
            else:
                label, reason = "路线估速", "估速受行军加成和整秒计时影响，短途误差较大。"
        change = after - before
        if difference <= SPEED_TOLERANCE + 1e-9:
            return ""
        return (f"与上次同类出征相比，{label}从 {before:.2f} 变为 {after:.2f}（{change:+.2f}），"
                f"阵容可能有误，请核对。{reason}")


@dataclass(frozen=True, order=True)
class Battle:
    at: int
    bid: int
    side: str
    wid: int


@dataclass
class Slot:
    """同一编队的地图更新共享关联。换将时另建对象，旧地块仍保留原关联。"""
    user: int
    army: int
    since: float
    classes: tuple = ()
    instances: tuple = ()
    reports: dict | None = None
    battle: Battle | None = None
    previous: Battle | None = None
    returning: bool = False
    begin: int = 0
    march: March | None = None
    prior_march: March | None = None

    @property
    def warning(self):
        return self.march.warning(self.prior_march) if self.march else ""

    @property
    def speed_text(self):
        return self.march.text if self.march else ""


def _events(body):
    if len(body) <= 13 or not isinstance(body[13], dict):
        return
    for event in body[13].values():
        if not isinstance(event, list) or len(event) < 2 or event[0] != 10:
            continue
        try:
            data = json.loads(event[1])
        except (TypeError, ValueError):
            continue
        if not isinstance(data, list) or len(data) < 13 or not all(
                type(data[j]) is int and data[j] > 0 for j in (0, 1, 3)):
            continue
        for j, side in ((11, "attack"), (12, "defend")):
            value = data[j]
            if isinstance(value, str):
                aid = value.partition(",")[0]
                if aid.isascii() and aid.isdigit() and len(aid) <= 18:
                    yield int(aid), Battle(data[3], data[0], side, data[1])


class Index:
    def __init__(self):
        self.slots = {}
        self.current = {}
        self.by_instances = {}
        self.marches = {}

    def _speed(self, one, slot):
        # 1 为进攻，3 为前往驻守。状态 6 保留同一行军的槽 10 起点和槽 4、5 时间。
        mode, origin = one.map_state, one.home
        if mode == 6 and one.home == one.target and one.kind == "地块":
            mode, origin = 3, one.march_origin
        if mode not in (1, 3) or not all(
                type(n) in (int, float) and n > 0 for n in (one.begin, one.arrive, origin, one.target)):
            return
        seconds = one.arrive - one.begin
        if seconds <= 0 or origin == one.target:
            return
        key = one.user, one.id, mode, one.kind
        previous, last = self.marches.get(key, (None, None))
        if last and one.begin < last.begin:
            return
        if last and one.begin == last.begin:
            if (origin, one.target) != (last.origin, last.target):
                return
        else:
            previous = last
            last = March(one.begin, origin, one.target, seconds)
            self.marches[key] = previous, last
        if type(one.speed) in (int, float) and one.speed > 0:
            last.speed = one.speed / 100
        if type(one.march_speed) in (int, float) and one.march_speed > 0:
            last.shown = one.march_speed / 100
        slot.march, slot.prior_march = last, previous

    def reports(self, body):
        for raw in protocol.found(body):
            if protocol.npc_battle(raw):
                continue
            if not all(type(raw.get(k)) is int and raw[k] > 0 for k in ("battle_id", "time", "wid")):
                continue
            for side in ("attack", "defend"):
                owner = raw.get(side + "_name")
                value = raw.get(side + "_idu")
                if not isinstance(owner, str) or not owner or not isinstance(value, str):
                    continue
                parts = value.strip(",").split(",")
                if not all(v.isascii() and v.isdigit() and len(v) <= 18 for v in parts):
                    continue
                ids = tuple(int(v) for v in parts if int(v))
                if len(ids) != 3 or len(set(ids)) != 3 or not all(protocol.unit_ids(raw, side)):
                    continue
                battle = Battle(raw["time"], raw["battle_id"], side, raw["wid"])
                matches = self.by_instances.setdefault(ids, {})
                if owner not in matches or matches[owner] < battle:
                    matches[owner] = battle

    def events(self, body):
        changed = False
        for aid, battle in _events(body):
            slot = self.current.get(aid)
            if slot and battle.at >= int(slot.since) and (not slot.battle or slot.battle < battle):
                slot.battle = battle
                changed = True
        return changed

    def observe(self, one):
        """编号定位槽位。新出征、换人、兵种数量变化都不能继续用原关联。"""
        if not one.id or not one.user:
            return False
        key = one.user, one.id
        slot = self.slots.get(key)
        if slot and one.seen_at < slot.since:
            return False
        classes = tuple(sorted(one.units)) if not one.unit_ids else ()
        reset = slot and (
            (classes and slot.classes and slot.classes != classes)
            or (one.instances and slot.instances and one.instances != slot.instances)
            or (slot.returning and one.map_state != 4)
            or (one.map_state in (1, 3, 6) and one.begin and slot.begin and one.begin != slot.begin)
        )
        if not slot or reset:
            old = slot
            slot = self.slots[key] = Slot(one.user, one.id, one.seen_at)
            if old and classes and classes == old.classes and not one.instances:
                slot.previous = old.battle or old.previous
        self.current[one.id] = slot
        slot.begin = one.begin or slot.begin
        slot.returning = one.map_state == 4
        slot.classes = classes or slot.classes
        self._speed(one, slot)
        if one.instances:
            slot.instances = one.instances
            slot.previous = None
            slot.reports = self.by_instances.setdefault(one.instances, {})
        one.slot = slot
        return bool(reset)

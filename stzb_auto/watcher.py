"""点击驱动：`0x0015` 是「点了哪块地」，地图部队可在点击前下发，也可随后增量更新。

一个点击算「答完了」的判据（PLAN §3.6 实测：整条链约 3 秒）：

    有部队        最后一帧之后安静 0.5s 就报
    一支部队都没回 等 4s 再报（实时模式不从历史库补成员）
    一直在刷      最多等 8s，到点就报已收到的

地图批量帧和后续更新都按部队 id 合并，
不是后到覆盖先到；缺格由 `stack.coverage` 只报「未观测」。

两条用法：

    实时   `Watcher.feed(when, client, mid, body)` 挂在 `vendor.probe.Frames.listeners` 上，
           主循环里 `drain(now)` 取已结算的点击；
    离线   `replay(folder)` 按时间戳重放抓包目录，产出同一串 `Click`（M2 的验收就走这条）。
"""

from __future__ import annotations

import heapq
import json
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import army_links, stack

#: 客户端问「这块地上有什么」：body 是 [x, y]
ASK_TILE = 0x0015
#: 一支部队的完整状态（带字段名，含 is_stay）
ONE_ARMY = 0x003C
#: 地块周围的实体（槽 1 是玩家、槽 6 是部队），地图批次与后续更新
MAP_ENTITIES = 0x13A2
TILE_ENTITIES = 0x13A4
#: 一次点击的整条链（约 3 秒）；别的帧（心跳、聊天）不许被当成点击的一部分
RELATED = frozenset({ASK_TILE, ONE_ARMY, MAP_ENTITIES, TILE_ENTITIES, 0x103F, 0x184B, 0x068D})

#: 有部队时：安静这么久就报
SETTLE = 0.5
#: 一支部队都没回：等这么久
WAIT = 4.0
#: 一直在刷：最多等这么久
MAX_WAIT = 8.0


@dataclass
class Click:
    """一次点击，以及在它那几秒里收到的部队。"""

    wid: int
    x: int
    y: int
    at: float
    last: float
    tile: dict | None = None
    armies: dict[int, stack.Army] = field(default_factory=dict)
    frames: int = 0
    #: 上一次点击还没答完就又点了（数据可能混在一起）
    truncated: bool = False
    observed_count: int | None = None
    observed_incoming: int | None = None
    history_ids: set[int] = field(default_factory=set)
    incomplete_map: bool = False

    @property
    def clock(self) -> str:
        return clock(self.at)

    @property
    def empty(self) -> bool:
        return not self.armies

    def observations(self):
        """点击前的地图明细已单独入库，不能在重复点击时重复写流水。"""
        return (one for one in self.armies.values() if not one.stale and one.seen_at >= self.at)

    def due(self, now: float) -> bool:
        elapsed, quiet = now - self.at, now - self.last
        if self.armies:
            return quiet >= SETTLE or elapsed >= MAX_WAIT
        return elapsed >= WAIT

    def why_due(self, now: float) -> str:
        """结算原因（`-v` 里用，免得「为什么这么快就报」说不清）。"""
        elapsed, quiet = now - self.at, now - self.last
        if self.armies and quiet >= SETTLE:
            return f"安静 {quiet:.1f}s"
        if elapsed >= MAX_WAIT:
            return f"到上限 {elapsed:.1f}s"
        return f"等满 {elapsed:.1f}s 没回部队"


def clock(when: float) -> str:
    """游戏时钟（+08:00）的 `HH:MM:SS`。"""
    from datetime import datetime, timedelta, timezone

    if not when:
        return "--:--:--"
    return datetime.fromtimestamp(when, timezone(timedelta(hours=8))).strftime("%H:%M:%S")


def _is_click(body) -> bool:
    return (isinstance(body, list) and len(body) == 2
            and all(isinstance(part, int) for part in body))


def _tile_info(body) -> dict | None:
    """`0x0015` 的应答：`[名字, 所有者, 同盟, ?, 耐久, 耐久上限, …]`（实测 ≥11 位）。"""
    if not (isinstance(body, list) and len(body) > 10):
        return None
    return {
        "name": body[0] if isinstance(body[0], str) else "",
        "owner": body[1] if isinstance(body[1], str) else "",
        "union": body[2] if isinstance(body[2], str) else "",
        "duran": (body[4], body[5]),
    }


def _block(wid: int) -> int:
    """地图槽 21 的 16×16 分区，坐标从 1 开始。"""
    x, y = divmod(wid, 10000)
    return ((x + 15) // 16) * 1000 + (y + 15) // 16


class Watcher:
    """跟着帧走：认点击、攒部队、到点结算。"""

    def __init__(self, *, live_map=False) -> None:
        self.click: Click | None = None
        self.names: dict[int, str] = {}
        self.unions = {}
        self.player_revision = 0
        self.finished: list[Click] = []
        self.pending: list[stack.Army] = []
        self.latest: dict[int, stack.Army] = {}
        self.unit_history: dict[tuple[int, int], tuple[float, int | None, str]] = {}
        self.links = army_links.Index()
        self.live_map = live_map
        self.blocks: dict[int, set[int]] = {}
        self.removed: dict[int, float] = {}
        self.last_request = None
        self.previous_map: dict[int, stack.Army] = {}
        self.full_blocks: set[int] = set()

    # ---- 收帧 -----------------------------------------------------------

    def feed(self, when: float, client: bool, mid: int, body) -> None:
        if client:
            if mid == ASK_TILE and _is_click(body):
                # 双网卡重放可能在同一毫秒收到镜像请求，只开一次窗口。
                if self.last_request and self.last_request[1] == body and abs(when - self.last_request[0]) < .03:
                    return
                self.last_request = (when, body)
                self._open(when, body)
            return
        if mid in (0xA, 0x5C):
            self.links.reports(body)
            return
        click = self.click
        if click is None and mid not in (MAP_ENTITIES, TILE_ENTITIES, ONE_ARMY):
            return
        if click is not None and mid in RELATED:
            click.last = when
            click.frames += 1
        if mid == ASK_TILE:
            info = _tile_info(body)
            if info:
                click.tile = info
        elif mid in (MAP_ENTITIES, TILE_ENTITIES):
            self._entities(click, body, when, mid)
        elif mid == ONE_ARMY:
            one = stack.from_detail(body, when)
            if one:
                self._keep(click, one)

    def _open(self, when: float, body: list) -> None:
        if self.click is not None:  # 上一个还没答完就又点了：先收走，标一下
            self.click.truncated = True
            self.finished.append(self.click)
        x, y = body
        self.click = Click(wid=x * 10000 + y, x=x, y=y, at=when, last=when)
        key = _block(self.click.wid)
        self.click.incomplete_map = self.live_map and key not in self.full_blocks
        for aid in self.blocks.get(key, ()):
            one = self.latest.get(aid) or self.previous_map.get(aid)
            if one and one.seen_at <= when and stack.classify(one, self.click.wid, when):
                self.click.armies[aid] = replace(one)

    def _map_update(self, click, body, when, mid):
        # 0x13A2 也有只含玩家和建筑的分片，不能把这种空槽当作清空名单。
        lost = set()
        if mid == MAP_ENTITIES and len(body) > 21 and isinstance(body[21], dict) and body[21]:
            blocks = {int(k): {int(i) for i in ids if str(i).isdigit()}
                      for k, ids in body[21].items() if str(k).isdigit() and isinstance(ids, list)}
            if not blocks:
                return
            for key, ids in blocks.items():
                lost.update(self.blocks.get(key, set()) - ids)
            self.blocks = blocks
            self.full_blocks = set(blocks)
            if click and _block(click.wid) in blocks:
                click.incomplete_map = False
            # 首个完整批次之前也可能已收到零散的本格驻守。
            for aid, one in self.latest.items():
                if one.home == one.target and _block(one.home) in blocks and aid not in blocks[_block(one.home)]:
                    lost.add(aid)
        elif mid == TILE_ENTITIES:
            scope = body[20] if len(body) > 20 else None
            key = scope[1] if isinstance(scope, list) and len(scope) == 2 and scope[0] == 2 else None
            if len(body) > 7 and isinstance(body[7], list):
                lost = {int(i) for i in body[7] if str(i).isdigit()}
                if key in self.blocks:
                    self.blocks[key].difference_update(lost)
            # 重启后游戏可能只推分区增量。即使尚无全量，也要记住点击前的更新。
            if type(key) is int and key > 0:
                self.blocks.setdefault(key, set()).update(int(i) for i, row in body[6].items()
                                        if str(i).isdigit() and isinstance(row, list) and row)
        for aid in lost:
            # 行军可能跨分区，离开一个分区不代表已经消失。
            if any(aid in ids for ids in self.blocks.values()):
                continue
            self.latest.pop(aid, None)
            self.previous_map.pop(aid, None)
            if click:
                click.armies.pop(aid, None)
            self.removed[aid] = when

    def _entities(self, click: Click | None, body, when: float, mid: int) -> None:
        self._players(body, when)
        if not isinstance(body, list):
            return
        if self.live_map and len(body) > 6 and isinstance(body[6], dict):
            self._map_update(click, body, when, mid)
        for one in self._map_armies(body, when, mid):
            self._keep(click, one)
        if self.links.events(body):
            self.player_revision += 1

    @staticmethod
    def _map_armies(body, when, mid):
        if len(body) > 6 and isinstance(body[6], dict):
            for army_id, row in body[6].items():
                if isinstance(row, list) and row:
                    one = stack.from_compact(army_id, row, when)
                    one.source = f"0x{mid:04X}"
                    yield one

    def _players(self, body, when):
        # 地图玩家槽 1，玩家行 [12][2] 为同盟名，与地块归属无关。
        if not isinstance(body, list) or len(body) < 2 or not isinstance(body[1], dict):
            return
        players = body[1]
        for player_id, held in players.items():
            if isinstance(held, list) and held and isinstance(held[0], str):
                try:
                    uid = int(player_id)
                except (TypeError, ValueError):
                    continue
                name = held[0]
                if not name:
                    continue
                if self.names.get(uid) != name:
                    self.names[uid] = name
                    self.player_revision += 1
                data = held[12] if len(held) > 12 else None
                if isinstance(data, list) and len(data) > 2 and isinstance(data[2], str):
                    old_time, old_name = self.unions.get(name, (0, None))
                    if when >= old_time:
                        self.unions[name] = when, data[2]
                        if old_name != data[2]:
                            self.player_revision += 1

    def _unit_hint(self, one):
        """旧地图仅提供消歧线索，不能据此补成员、位置或驻守状态。"""
        if not one.id or not one.user:
            return
        key = one.user, one.id
        if self.links.observe(one):
            self.unit_history.pop(key, None)
        seen, reside, units = self.unit_history.get(key, (0, 0, ""))
        if one.seen_at < seen:
            return
        if one.unit_ids:
            self.unit_history[key] = one.seen_at, one.reside_time, one.units_key
        elif one.units and reside and reside == one.reside_time:
            one.prior_units_key = units

    def load_players(self, folder):
        """重建识别线索，独立保存最后一份完整视野及后续增量作为历史参考。"""
        def records_for(mid):
            path = Path(folder) / "messages" / f"0x{mid:04X}.jsonl"
            if not path.is_file():
                return
            with path.open(encoding="utf8", errors="replace") as records:
                for line in records:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if (isinstance(record, dict) and record.get("d") != "C"
                            and isinstance(record.get("t"), (float, int))):
                        yield record["t"], mid, record.get("body")

        previous = Watcher(live_map=True) if self.live_map else None
        streams = (records_for(mid) for mid in (MAP_ENTITIES, TILE_ENTITIES, ONE_ARMY, 0xA, 0x5C))
        for when, mid, body in heapq.merge(*streams, key=lambda item: item[0]):
            if mid in (0xA, 0x5C):
                self.links.reports(body)
            elif mid == ONE_ARMY:
                one = stack.from_detail(body, when)
                if one:
                    self._unit_hint(one)
            elif isinstance(body, list):
                self._players(body, when)
                if previous and len(body) > 6 and isinstance(body[6], dict):
                    previous._map_update(None, body, when, mid)
                for one in self._map_armies(body, when, mid):
                    self._unit_hint(one)
                    if previous and one.id:
                        previous.latest[one.id] = one
                self.links.events(body)
        if previous:
            self.blocks = {k: ids for k, ids in previous.blocks.items() if k in previous.full_blocks}
            for ids in self.blocks.values():
                for aid in ids:
                    one = previous.latest.get(aid)
                    if one:
                        self.previous_map[aid] = replace(one, stale=True, name=self.names.get(one.user, ""))
        self.names.clear()

    def _keep(self, click: Click | None, one: stack.Army) -> None:
        if not one.id:
            return
        self._unit_hint(one)
        self.removed.pop(one.id, None)
        self.previous_map.pop(one.id, None)
        one.name = one.name or self.names.get(one.user or 0, "")
        self.latest[one.id] = one
        if click is None:
            self.pending.append(one)
            return
        held = click.armies.get(one.id)
        # 同一点击窗口内也可能由行军转驻守。合并前先保留位置变化的证据。
        if held and held.stale:
            held = None
        if held and (held.home,held.target) != (one.home,one.target):
            self.pending.append(held)
            held = None
        click.armies[one.id] = stack.merge(held, one) if held else one
        self.latest[one.id] = click.armies[one.id]

    def persist_pending(self, db, follow=None):
        """点击间的更新也进库，保留实际接收时刻，不能当成本次点击响应。"""
        completed = bool(follow and follow.incomplete_map and _block(follow.wid) in self.full_blocks)
        if not self.pending and not self.removed and not completed:
            return False
        updates, self.pending = self.pending, []
        removed, self.removed = self.removed, {}
        if updates:
            db.put_armies(updates)
        if not follow or self.click or self.finished:
            return False
        if completed:
            follow.incomplete_map = False
        changed = completed
        nearby = {follow.wid}
        for one in updates:
            if one.seen_at < follow.at:
                continue
            # 离开本格也要刷新。之前只从库里读到的部队可能已移到其他地块。
            previous = follow.armies.get(one.id)
            if previous and previous.seen_at > one.seen_at:
                continue
            if (one.home not in nearby and one.target not in nearby and not previous
                    and one.id not in follow.history_ids):
                continue
            follow.armies[one.id] = one
            follow.last = max(follow.last, one.seen_at)
            changed = True
        for aid, when in removed.items():
            if aid in follow.armies and when >= follow.armies[aid].seen_at:
                del follow.armies[aid]
                follow.last = max(follow.last, when)
                changed = True
        return changed

    # ---- 结算 -----------------------------------------------------------

    def drain(self, now: float) -> list[Click]:
        """把到点的点击取出来（按点击先后），顺手把玩家名字补齐。"""
        ready: list[Click] = []
        while self.finished:
            ready.append(self._finish(self.finished.pop(0)))
        if self.click is not None and self.click.due(now):
            ready.append(self._finish(self.click))
            self.click = None
        return ready

    def flush(self) -> list[Click]:
        """收尾：手上这个点击不论到没到点都交出去（离线重放读完了用）。"""
        ready = [self._finish(click) for click in self.finished]
        self.finished = []
        if self.click is not None:
            ready.append(self._finish(self.click))
            self.click = None
        return ready

    def _finish(self, click: Click) -> Click:
        for one in click.armies.values():  # 名字可能在后面的帧才到
            if not one.name and one.user in self.names:
                one.name = self.names[one.user]
        return click


# --------------------------------------------------------------------------
# 离线重放
# --------------------------------------------------------------------------

def read_frames(folder: Path | str) -> list[tuple[float, bool, int, object]]:
    """抓包目录 → `[(时刻, 是否客户端, 消息 id, body), …]`，按时间排好。

    同一个时刻先放客户端的帧（请求总在应答之前）。
    """
    messages = Path(folder) / "messages"
    records: list[tuple[float, int, int, bool, int, object]] = []
    order = 0
    if messages.is_dir():
        for path in sorted(messages.glob("*.jsonl")):
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    mid = record.get("id")
                    when = record.get("t")
                    if not isinstance(when, (int, float)) or not isinstance(mid, str):
                        continue
                    try:
                        number = int(mid, 16)
                    except ValueError:
                        continue
                    client = record.get("d") == "C"
                    records.append((float(when), 0 if client else 1, order,
                                    client, number, record.get("body")))
                    order += 1
    records.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(when, client, mid, body) for when, _side, _order, client, mid, body in records]


def replay(folder: Path | str, db=None, tracker=None):
    """按时间重放一个抓包目录，逐个产出结算好的 `Click`。"""
    watcher = tracker or Watcher()
    notes = Path(folder) / "garrison_counts.json"
    counts = json.loads(notes.read_text(encoding="utf-8")) if notes.is_file() else {}
    def annotate(click):
        count = counts.get(f"{click.wid}@{click.at:.3f}")
        if isinstance(count, dict):
            incoming = count.get("incoming")
            if type(incoming) is int and 0 <= incoming <= 10000:
                click.observed_incoming = incoming
            count = count.get("garrison")
        if type(count) is int and 0 <= count <= 10000:
            click.observed_count = count
        return click
    for when, client, mid, body in read_frames(folder):
        for click in watcher.drain(when - 1e-6):
            yield annotate(click)
        watcher.feed(when, client, mid, body)
        if db is not None:
            watcher.persist_pending(db)
    for click in watcher.flush():
        yield annotate(click)

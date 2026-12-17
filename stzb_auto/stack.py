"""部队与驻守栈：把 `0x13A4` / `0x003C` 里的部队状态翻成「谁站在哪、先后如何」。

口径全部来自 PLAN §1.1 / §4.3，这里只做四件事：

    解析   两份报文 → `Army`（同一支部队两条来路要合并，`0x003C` 的 `is_stay` 比推定值可信）
    分组   驻守 / 待命 / 出发 / 来袭（每个词都有明确的字段判据，见 `classify`）
    排序   驻守栈按 `reside_time` 降序，同秒按 `army_id`；栈位 0 = 栈顶 = 最先接敌
    九宫格 `ring` / `coverage` —— M2 只统计「已知几格」，**不猜缺格**（M6 才做实验）

`0x13A4` 的结构（warroom 对齐出来的）：body[1] = {玩家 id: [名字, …]}，
body[6] = {部队 id: [33 或 35 列]}；列下标见 `COMPACT`。
`0x003C` 是一条带字段名的 dict（armyid / userid / is_stay / reside_wid / target_wid / …）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import army_links
from .vendor import gamedata
from .vendor.armies import unit_ids as _unit_ids
from .vendor.armies import units as _unit_names

#: `is_stay` 的取值：1 = 驻守在该地块
STAY = 1
#: 12 月 17 日的 35 列地图帧在槽 15 附带基础兵种，槽 16 为空。
COMPACT = {
    "userid": 1,
    "reside_wid": 2,
    "target_wid": 3,
    "begin_time": 4,
    "end_time": 5,
    "target_type": 9,
    "march_origin": 10,
    "facade_ids": 15,
    "army_hero_type": 16,
    "reside_time": 23,
}
#: 目标类型（14 = 地块）；不认识的原样保留
TARGET_KINDS = {14: "地块"}
#: 判「还在路上」时给服务器时钟留的余量（秒），与 warroom 同口径
ARRIVE_GRACE = 5

#: 五个分组名（PLAN §1.1 的术语）
GARRISON = "驻守"
STANDBY = "待命"
OUTGOING = "出发"
INCOMING = "来袭"
DRAW = "平局"
GROUPS = (GARRISON, DRAW, STANDBY, OUTGOING, INCOMING)

#: 部队状态是从哪来的（`-v` 里要如实写出来）
STATE_IS_STAY = "is_stay"      # `0x003C` 明说
STATE_GUESS = "推定"            # 只有 `0x13A4` 的到达时间，按 arrive<=now 推的
STATE_STORED = "上次记录"       # 库里翻出来的旧状态，不保证现在还这样
STATE_UNKNOWN = "未知"


@dataclass
class Army:
    """一支部队。字段名与 PLAN §5 的 `armies` 表对齐，便于直接落库。"""

    id: int
    user: int | None = None
    name: str = ""
    home: int = 0
    target: int = 0
    begin: int = 0
    arrive: int = 0
    unit_ids: list[int] = field(default_factory=list)
    units: list[str] = field(default_factory=list)
    morale: int = 0
    speed: int = 0
    kind: object = None
    #: True = 驻守；False = 停留但未驻守（待命）；None = 不知道
    staying: bool | None = None
    state_src: str = STATE_UNKNOWN
    reside_time: int | None = None
    seen_at: float = 0.0
    source: str = ""
    #: 从库里翻出来的（不是本次抓到的）—— 输出要标「上次见到」
    stale: bool = False
    draw_until: int = 0
    local_stay: int | None = None  # 先见来袭、再见驻守时才记录对应到达秒
    prior_units_key: str = ""  # 同一部队旧地图的二级兵种，仅供消歧
    map_state: int = 0
    march_origin: int = 0
    march_speed: int = 0
    instances: tuple = ()
    slot: army_links.Slot | None = None

    @property
    def order_time(self):
        if self.local_stay and (not self.reside_time or self.reside_time < self.begin):
            return self.local_stay
        return self.reside_time

    @property
    def time_source(self):
        if self.local_stay and self.order_time == self.local_stay:
            return "本格到达时间（推定）"
        if self.reside_time:
            return "协议驻守时间"
        return "驻守时间未知"

    # ---- 展示用 ----------------------------------------------------------

    @property
    def units_key(self) -> str:
        """三兵种 id 的稳定字符串，与 `lineup_obs.units_key` 同口径（升序，保留重复）。"""
        return ",".join(str(unit) for unit in sorted(self.unit_ids))

    @property
    def units_text(self) -> str:
        return "/".join(self.units)

    @property
    def unit_slots(self) -> list[str]:
        """原始顺序，与用于查库的升序 units_key 分开。"""
        return [(u if u and u != "0" else "未知") for u in (self.units + ["未知"]*3)[:3]]

    @property
    def who(self) -> str:
        return self.name or (str(self.user) if self.user else "?")

    @property
    def xy(self) -> tuple[int, int]:
        return self.target // 10000, self.target % 10000

    def dict(self) -> dict:
        return {
            "id": self.id, "user": self.user, "name": self.name,
            "home": self.home, "target": self.target, "begin": self.begin,
            "arrive": self.arrive, "unit_ids": list(self.unit_ids),
            "units": list(self.units), "morale": self.morale, "speed": self.speed,
            "kind": self.kind, "staying": self.staying, "state_src": self.state_src,
            "reside_time": self.reside_time, "seen_at": self.seen_at,
            "source": self.source, "stale": self.stale,
        }


# --------------------------------------------------------------------------
# 解析
# --------------------------------------------------------------------------

def _at(row: list, index: int):
    return row[index] if len(row) > index else 0


def _troops(hero_type, facade):
    """旧帧有二级兵种。新帧只展示每个外观槽第三项的弓步骑，保留空位。

    基础兵种不能写入 unit_ids，否则会被认作明确未进阶的二级兵种记录。
    """
    if isinstance(hero_type, str) and hero_type:
        return _unit_ids(hero_type), _unit_names(hero_type)
    if not isinstance(facade, str):
        return [], []
    slots = facade.rstrip(";").split(";")
    if len(slots) != 3:
        return [], []
    names = []
    for slot in slots:
        parts = slot.split(",")
        if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
            return [], []
        names.append(gamedata.CLASSES[int(parts[2])] if parts[2] in ("1", "2", "3") else "未知")
    return [], names


def from_compact(army_id, row: list, when: float = 0) -> Army:
    """`0x13A2` / `0x13A4` 地图行 → `Army`。

    状态只能**推定**：到达时间在将来 ⇒ 在路上；否则当它停着（`state_src="推定"`）。
    到达时间是 0（这一帧没说）就不猜，留 `staying=None`。
    """
    try:
        army_id = int(army_id)
    except (TypeError, ValueError):
        army_id = 0
    ids, names = _troops(_at(row, COMPACT["army_hero_type"]), _at(row, COMPACT["facade_ids"]))
    home = _at(row, COMPACT["reside_wid"]) or 0
    target = _at(row, COMPACT["target_wid"]) or home
    arrive = _at(row, COMPACT["end_time"]) or 0
    staying, src = None, STATE_UNKNOWN
    if arrive:
        staying = arrive <= (when + ARRIVE_GRACE)
        src = STATE_GUESS
    # 实测状态 7 为同格五分钟再战，状态 5 也可能恰有 300 秒的历史时间差。
    begin = _at(row, COMPACT["begin_time"]) or 0
    draw = home == target and _at(row, 0) == 7
    if draw:
        arrive = begin + 300 if begin else arrive
        staying, src = False, "地图状态 7（推定）"
    # 地图帧槽 0 的 5 与 6 分开处理，不能仅凭到达时间判断驻守。
    if home and home == target and _at(row, 0) in (5, 6):
        staying = _at(row, 0) == 6
        src = f"地图状态 {_at(row, 0)}（推定）"
    reside = _at(row, COMPACT["reside_time"]) or None
    # 皖 21:04:11 同一部队由 3 转 6，槽 23 仍是出发前在别处停留的时间。
    # 驻守后槽 2、3 都是当前地块，槽 10 仍可保留这次出发地。不可把它当作当前位置。
    origin = _at(row, COMPACT["march_origin"])
    landed = (_at(row, 0) == 6 and home == target and 0 < begin < arrive <= when
              and origin not in (0, home) and (not reside or reside < begin))
    return Army(
        id=army_id,
        map_state=_at(row, 0),
        march_origin=origin,
        user=_at(row, COMPACT["userid"]) or None,
        home=home,
        target=target,
        begin=begin,
        arrive=arrive, draw_until=arrive if draw else 0,
        unit_ids=ids, units=names,
        kind=TARGET_KINDS.get(_at(row, COMPACT["target_type"]), _at(row, COMPACT["target_type"])),
        staying=staying,
        state_src=src,
        reside_time=reside, local_stay=arrive if landed else None,
        seen_at=when,
        source="0x13A4",
    )


def from_detail(body: dict, when: float = 0) -> Army | None:
    """`0x003C` 的 dict → `Army`；不是部队报文返回 None。"""
    if not isinstance(body, dict) or not body.get("armyid"):
        return None
    home = body.get("reside_wid") or 0
    target = body.get("target_wid") or home
    ids, names = _troops(body.get("army_hero_type"), body.get("facade_ids"))
    flag = body.get("is_stay")
    instances = tuple(body.get(k + "_heroid_u") for k in ("base", "middle", "front"))
    if not all(type(i) is int and i > 0 for i in instances) or len(set(instances)) != 3:
        instances = ()
    known = flag in (0, 1, "0", "1")
    return Army(
        id=int(body["armyid"]),
        map_state=body.get("state") or 0, instances=instances,
        user=body.get("userid") or None,
        home=home,
        target=target,
        begin=body.get("begin_time") or 0,
        arrive=body.get("end_time") or 0,
        unit_ids=ids, units=names,
        morale=body.get("shiqi") or 0,
        speed=body.get("speed") or 0,
        march_speed=body.get("march_show_speed") or 0,
        kind=TARGET_KINDS.get(body.get("target_type"), body.get("target_type")),
        staying=int(flag) == STAY if known else None,
        state_src=STATE_IS_STAY if known else STATE_UNKNOWN,
        reside_time=body.get("reside_time") or None,
        seen_at=when,
        source="0x003C",
    )


def from_row(row: dict) -> Army:
    """`armies` 表的一行 → `Army`（库里翻出来的，标 `stale`）。"""
    staying = row.get("staying")
    return Army(
        id=int(row["army_id"]),
        user=row.get("user_id") or None,
        name=row.get("user_name") or "",
        home=row.get("home") or 0,
        target=row.get("target") or 0,
        begin=row.get("begin") or 0,
        arrive=row.get("arrive") or 0,
        unit_ids=[int(piece) for piece in str(row.get("units_key") or "").split(",") if piece],
        units=[piece for piece in str(row.get("units_text") or "").split("/") if piece],
        staying=None if staying is None else bool(staying),
        state_src=STATE_STORED if staying is not None else STATE_UNKNOWN,
        reside_time=row.get("reside_time") or None,
        seen_at=row.get("last_seen") or 0,
        source="库",
        local_stay=row.get("local_stay"),
        stale=True,
    )


def merge(old: Army, new: Army) -> Army:
    """同一支部队的两条来路合成一条（`old` 就地更新后返回）。

    规则：`0x003C` 的 `is_stay` 一旦拿到就不再被推定值覆盖；位置/到达时间用后到的
    （部队在动）；`reside_time` 一旦有值就不清空（那条 0x13A4 才有，后面的帧可能不带）。
    """
    if new.slot is not None and new.slot is not old.slot:
        old.instances = ()
        old.prior_units_key = ""
        old.speed = old.march_speed = 0
    old.slot = new.slot
    old.instances = new.instances or old.instances
    old.map_state = new.map_state
    old.march_origin = new.march_origin
    if new.source in ("0x13A2", "0x13A4") or new.home != new.target or new.staying:
        old.draw_until = new.draw_until
    if (old.home, old.target) != (new.home, new.target) or new.staying is False and new.state_src == STATE_IS_STAY:
        old.reside_time = old.local_stay = old.staying = None
        old.state_src = STATE_UNKNOWN
    if new.state_src == STATE_IS_STAY or old.state_src != STATE_IS_STAY:
        if new.staying is not None:
            old.staying, old.state_src = new.staying, new.state_src
    for name in ("home", "target", "begin", "arrive", "morale", "speed", "march_speed"):
        value = getattr(new, name)
        if value:
            setattr(old, name, value)
    if new.kind:
        old.kind = new.kind
    if new.user:
        old.user = new.user
    if new.name:
        old.name = new.name
    if new.unit_ids or new.units:
        old.unit_ids, old.units = list(new.unit_ids), list(new.units)
        old.prior_units_key = new.prior_units_key
    if new.reside_time:
        old.reside_time = new.reside_time
    if new.local_stay:
        old.local_stay = new.local_stay
    old.seen_at = max(old.seen_at, new.seen_at)
    if old.source != new.source:
        old.source = f"{old.source}+{new.source}" if old.source else new.source
    return old


# --------------------------------------------------------------------------
# 分组 / 排序
# --------------------------------------------------------------------------

def classify(one: Army, wid: int, now: float) -> str | None:
    """这支部队相对 `wid` 是哪一组；与这块地无关返回 None。

    判据（PLAN §1.1）：
        驻守  home==target==wid 且 is_stay=1（或状态未知——只有 0x13A4 时按 arrive<=now 推定）
        待命  home==target==wid 且 is_stay=0
        出发  home==wid、target!=wid，且 arrive>now（已经到别处的不算）
        来袭  target==wid、home!=wid，且 arrive>now
    """
    if not wid:
        return None
    if one.home == wid and one.target == wid:
        if one.draw_until:
            return DRAW if one.draw_until > now else None
        return STANDBY if one.staying is False else GARRISON
    if one.home == wid and one.target != wid:
        return OUTGOING if one.arrive and one.arrive > now else None
    if one.target == wid and one.home != wid:
        return INCOMING if one.arrive and one.arrive > now else None
    return None


def order_key(one: Army) -> tuple:
    """驻守栈的排序键（升序即输出顺序）：`reside_time` 降序，同秒按 `army_id`。

    读不到 `reside_time` 的排到最后（不猜它是不是最新），`-v` 里标出来。
    """
    return (0 if one.order_time else 1, -(one.order_time or 0), one.id)


def position(units: list[Army], index: int) -> str:
    """已见序列内的展示序号。同秒或缺时间不强排。"""
    t = units[index].order_time
    if not t:
        return "?"
    if ((index and units[index-1].order_time == t) or
            (index+1 < len(units) and units[index+1].order_time == t)):
        return "同秒"
    return str(index)


def garrison_stack(armies, wid: int, now: float) -> list[Army]:
    """这块地的驻守栈：栈位 0 = 栈顶 = 最先接敌。"""
    rows = [one for one in armies if classify(one, wid, now) == GARRISON]
    return sorted(rows, key=order_key)


def view(armies, wid: int, now: float) -> dict[str, list[Army]]:
    """按五组摊开；驻守栈按先后，其余各组按到达时间（同时间按 id）。"""
    groups: dict[str, list[Army]] = {name: [] for name in GROUPS}
    for one in armies:
        name = classify(one, wid, now)
        if name:
            groups[name].append(one)
    groups[GARRISON].sort(key=order_key)
    for name in (DRAW, STANDBY, OUTGOING, INCOMING):
        groups[name].sort(key=lambda one: (one.arrive or 0, one.id))
    return groups


def depth(groups: dict[str, list[Army]]) -> int:
    """栈深（驻守支数）。"""
    return len(groups.get(GARRISON) or [])


# --------------------------------------------------------------------------
# 九宫格（M2 只统计，不下结论）
# --------------------------------------------------------------------------

def ring(wid: int, size: int = 3, bounds: tuple[int, int] | None = None) -> list[tuple[int, int, int]]:
    """以 `wid` 为中心的 `size×size` 九宫格 → [(x, y, wid), …]，行优先。

    `bounds` 给了就按 (宽, 高) 裁掉地图外的格子；不给就原样列出（地图尺寸未知，不猜）。
    """
    if not wid:
        return []
    cx, cy = wid // 10000, wid % 10000
    half = size // 2
    cells = []
    for x in range(cx - half, cx + half + 1):
        for y in range(cy - half, cy + half + 1):
            if bounds and not (0 <= x < bounds[0] and 0 <= y < bounds[1]):
                continue
            cells.append((x, y, x * 10000 + y))
    return cells


def coverage(armies, wid: int, size: int = 3) -> list[dict]:
    """九宫格里每一格「已知几支部队」。

    注意：某一格 0 支**不等于**那座城是空的——`0x13A4` 是增量下发，没回数据就是没观测。
    所以这里只报数量与「有没有被任何一帧提到过」，不做「空/不空」的结论（那是 M6 E1 的实验）。
    """
    cells = ring(wid, size)
    known = set()
    counts: dict[int, int] = {cell: 0 for _x, _y, cell in cells}
    for one in armies:
        for place in {one.home, one.target} & counts.keys():  # 同一支部队在一格只算一次
            counts[place] += 1
            known.add(place)
    return [{"x": x, "y": y, "wid": cell, "armies": counts[cell], "seen": cell in known}
            for x, y, cell in cells]


def coverage_line(armies, wid: int, size: int = 3) -> str:
    """一行人话：`九宫格 已知 2/9 格有部队（其余未观测）`。"""
    cells = coverage(armies, wid, size)
    if not cells:
        return ""
    seen = sum(1 for cell in cells if cell["seen"])
    return (f"九宫格 已知 {seen}/{len(cells)} 格有部队"
            f"（{len(cells) - seen} 格未观测，0x13A4 增量下发，不代表空）")

"""造「点击抓包」样本（M2 验收用）：`0x0015` / `0x13A4` / `0x003C` 三类帧。

本机没有真实 dump（PLAN 的 G1），所以这三份 jsonl 是**照实测字段结构造的**：
字段名、槽位、下标、分隔符与真实抓包一致（见 `vendor/armies.py` 的 COMPACT 与 `probe/local.py`），
数值是为了锁住「栈位 / 宝物词条 / 红度 / 缺口标注」而设计的。造完的战报侧仍用 `0x005C.jsonl`。

四次点击（时间都在 2026-11-27 19:42 前后，和战报 6274068 同一场）：

    1  (686,378) 战场     整栈：3 支驻守（0x13A4 分两帧增量下发 + 0x003C 补 is_stay）
                          另有待命 1、出发 1、来袭 1；夹一帧心跳（不许被当成点击的一部分）
    2  (512,233) 洛阳     只有 0x003C 的 1 支驻守（没有 0x13A4 的部队槽）
    3  (700,400) 战场     一支部队都没回 → 等满 4s
    4  (686,378) 战场     再点一次同一块地，客户端不重复查询 → 回落库里「上次见到」的

跑法：`python tests/fixtures/build_click_capture.py`（会覆盖 `probe/messages/` 下这三个文件）。
"""

from __future__ import annotations

import json
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "probe" / "messages"
T0 = 1795779730  # 与 0x005C.jsonl 第一份战报同一秒

NAMES = {101: "测试丨角色甲", 102: "角色乙", 103: "样例丙队", 104: "样例丁队", 105: "测试丨戊队"}


def compact(user, home, target, begin, arrive, hero_type, reside=0, kind=14):
    """`0x13A4` 槽 6 的 33 列（只填我们认得的那几列，其余留 0）。"""
    row = [0] * 33
    row[1] = user
    row[2] = home
    row[3] = target
    row[4] = begin
    row[5] = arrive
    row[9] = kind
    row[16] = hero_type
    row[23] = reside
    return row


def entities(when, armies, players=None):
    body = [0, {}, 0, 0, 0, 0, {}]
    for player_id in players or []:
        body[1][str(player_id)] = [NAMES[player_id], 0, 0]
    for army_id, row in armies:
        body[6][str(army_id)] = row
    return {"t": when, "d": "S", "id": "0x13A4", "n": 300, "enc": 2, "ok": True, "body": body}


def detail(when, army_id, user, home, target, arrive, hero_type, is_stay, reside=None,
           begin=None):
    return {"t": when, "d": "S", "id": "0x003C", "n": 900, "enc": 2, "ok": True, "body": {
        "armyid": army_id, "userid": user, "is_stay": is_stay,
        "reside_wid": home, "target_wid": target,
        "begin_time": begin if begin is not None else arrive - 600,
        "end_time": arrive, "army_hero_type": hero_type, "speed": 100, "shiqi": 120,
        "target_type": 14, "reside_time": reside,
    }}


def ask(when, x, y):
    return {"t": when, "d": "C", "id": "0x0015", "n": 60, "enc": 2, "ok": True, "body": [x, y]}


def tile(when, name, owner, union, duran=(0, 0)):
    body = [name, owner, union, 0, duran[0], duran[1], 0, 0, 0, 0, 0, 0]
    return {"t": when, "d": "S", "id": "0x0015", "n": 240, "enc": 2, "ok": True, "body": body}


def other(when, mid, body):
    return {"t": when, "d": "S", "id": mid, "n": 40, "enc": 2, "ok": True, "body": body}


# 三支部队停在地块 6860378（(686,378) 战场）
HOME = 6860378
A = (86308491, compact(101, HOME, HOME, T0 - 4000, T0 - 3600, "3,23;2,32;3,23;", T0 - 30))
B = (50500103, compact(102, HOME, HOME, T0 - 8000, T0 - 7200, "1,11;3,23;3,23;", T0 - 120))
C = (50500104, compact(103, HOME, HOME, T0 - 1000, T0 - 900, "1,11;1,21;3,23;", T0 - 600))
D = (86308492, compact(104, HOME, HOME, T0 - 1900, T0 - 1800, "1,11;1,11;3,23;", T0 - 450))
E = (86308493, compact(101, HOME, 6860379, T0 + 60, T0 + 120, "3,23;2,32;3,23;"))
F = (90001234, compact(105, 6860578, HOME, T0 + 180, T0 + 300, "3,23;1,11;3,23;"))
G = (70000001, compact(102, 5120233, 5120233, T0 - 3000, T0 - 2400, "3,23;2,32;3,23;",
                       T0 - 200))


def main() -> None:
    FIXTURE.mkdir(parents=True, exist_ok=True)

    clicks = [
        ask(T0, 686, 378),
        tile(T0 + 0.3, "战场", "测试丨角色甲", "示例同盟甲", (84, 250)),
        entities(T0 + 0.5, [A, B], players=[101, 102]),
        entities(T0 + 1.0, [C], players=[103]),
        detail(T0 + 1.4, A[0], 101, HOME, HOME, T0 - 3600, "3,23;2,32;3,23;", 1, reside=T0 - 30),
        detail(T0 + 1.8, D[0], 104, HOME, HOME, T0 - 1800, "1,11;1,11;3,23;", 0, reside=T0 - 450),
        entities(T0 + 2.0, [D, E, F], players=[101, 104, 105]),
        other(T0 + 2.3, "0x0007", {"x": 1}),  # 心跳：不属于点击链

        ask(T0 + 5, 512, 233),
        tile(T0 + 5.2, "洛阳", "角色乙", "", (0, 0)),
        entities(T0 + 5.4, [], players=[102]),
        detail(T0 + 5.8, G[0], 102, 5120233, 5120233, T0 - 2400, "3,23;2,32;3,23;", 1,
               reside=T0 - 200),

        ask(T0 + 10, 700, 400),
        tile(T0 + 10.3, "战场", "角色乙", "", (250, 250)),

        ask(T0 + 16, 686, 378),  # 同一块地再来一次：客户端不重复查询，什么都不会回
    ]

    for name, mid in (("0x0015", "0x0015"), ("0x13A4", "0x13A4"), ("0x003C", "0x003C")):
        rows = [record for record in clicks if record["id"] == mid]
        path = FIXTURE / f"{name}.jsonl"
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            for record in rows:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"{path.name}: {len(rows)} 帧")


if __name__ == "__main__":
    main()

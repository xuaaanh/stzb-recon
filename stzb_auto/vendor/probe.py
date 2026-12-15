"""复制自 `stzb-warroom`（solo@211279d，GPL-3.0）——probe.py。

本项目与 stzb-warroom 互相独立：这是**副本**，改动只发生在这里，原仓库不动。
"""
"""Work out the game's protocol from the traffic itself: every frame, kept per message id.

Reads only, like ``capture``: the packets dumpcap sees on the game's port, nothing sent to the
game, nothing uploaded anywhere. The point is to find which message ids carry what — which one
holds a tile's garrison and the armies coming at it — without guessing.

Run it, then in the game do one thing at a time and press Enter in the terminal the moment you
do it (open a tile an enemy is attacking, say). Afterwards:

    s 60          the message ids that moved in the last minute, the busiest first
    d 0x0A3F      the newest bodies of one id, pretty-printed
    w 0x0A3F      print that id live as it arrives (``w`` alone stops)
    f 643 443     the frames whose body holds every one of those numbers (a tile's x and y)

Everything lands under the probe folder: ``timeline.jsonl`` (one line per frame, for grepping)
and ``messages/<id>.jsonl`` (whole bodies).
"""

import json
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .capture import GAME_PORT
from .frames import Splitter, body, message_id
from . import armies, gamedata, lineups, reports

GAME_TZ = timezone(timedelta(hours=8))  # the game's and the players' clock
MAX_BODY = 256 * 1024  # a body larger than this is noted but not kept whole
MAX_DUMP = 4000  # characters of one body shown by ``d``
CLOCK = "%H:%M:%S"
# Ids whose bodies the game sends as a whole list (battle reports): kept, but not shown in a line.
NOISY = (0x0A, 0x5C)


def hexid(mid):
    return f"0x{mid:04X}"


def stamp(when):
    return datetime.fromtimestamp(when, GAME_TZ).strftime(CLOCK)


def compact(value, limit=160):
    """One line for a body: its JSON, cut short."""
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = repr(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."


def size(count):
    if count < 1024:
        return f"{count} B"
    return f"{count / 1024:.1f} K"


def wide(text):
    """How many terminal columns `text` takes: a Chinese character is two."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in str(text))


def pad(text, columns, right=False):
    """`text` padded to `columns` terminal columns."""
    space = " " * max(0, columns - wide(text))
    return space + str(text) if right else str(text) + space


class Frames:
    """Counts every frame by message id and writes it out; called on the capture's reader thread."""

    def __init__(self, folder):
        self.folder = Path(folder)
        (self.folder / "messages").mkdir(parents=True, exist_ok=True)
        self.timeline = (self.folder / "timeline.jsonl").open("a", encoding="utf-8", buffering=1)
        self.files, self.stats, self.lock = {}, {}, threading.Lock()
        self.marks, self.watch, self.total = [], [], 0
        self.listeners = []  # called (when, client, message id, body) for every frame
        self.splitter = Splitter(GAME_PORT)

    def _file(self, mid):
        handle = self.files.get(mid)
        if handle is None:
            handle = self.files[mid] = (self.folder / "messages" / f"{hexid(mid)}.jsonl").open(
                "a", encoding="utf-8", buffering=1)
        return handle

    def _record(self, mid):
        entry = self.stats.get(mid)
        if entry is None:
            entry = self.stats[mid] = {"count": 0, "last": 0, "first": 0, "sizes": 0, "biggest": 0,
                                       "sent": 0, "taken": 0, "json": 0, "sample": "", "mark": 0}
        return entry

    def feed(self, captured_at, linktype, packet):
        """Every frame of the game's connections in one packet."""
        for _ends, when, client, frame in self.splitter.feed(captured_at, linktype, packet):
            self._one(when, client, frame)

    def _one(self, when, client, frame):
        mid = message_id(frame, client)
        encoding, value = body(frame, client)
        for listener in list(self.listeners):
            try:
                listener(when, client, mid, value)
            except Exception as exc:  # 一个听众出错不该让抓包整个停掉
                self.listeners.remove(listener)
                print(f"（监听器出错，已停用它：{exc!r}）", flush=True)
        where = "C" if client else "S"
        line = {"t": round(when, 3), "d": where, "id": hexid(mid), "n": len(frame), "enc": encoding,
                "ok": value is not None}
        if value is not None:
            line["s"] = compact(value, 100)
        record = dict(line)
        record["body"] = value
        if value is not None:
            labels = gamedata.explain(value)
            if labels:
                record["ids"] = labels
        else:
            record["raw"] = frame[:MAX_BODY].hex()
            del record["body"]
        with self.lock:
            self.total += 1
            entry = self._record(mid)
            entry["count"] += 1
            entry["last"] = when
            entry["first"] = entry["first"] or when
            entry["sizes"] += len(frame)
            entry["biggest"] = max(entry["biggest"], len(frame))
            if client:
                entry["sent"] += 1
            else:
                entry["taken"] += 1
            if entry["mark"] == 0 and self.marks:
                entry["mark"] = self.marks[-1]
            if value is not None:
                entry["json"] += 1
                if not entry["sample"]:
                    entry["sample"] = compact(value)
            elif not entry["sample"]:
                entry["sample"] = "(not JSON)"
            self.timeline.write(json.dumps(line, ensure_ascii=False) + "\n")
            if len(frame) <= MAX_BODY:
                self._file(mid).write(json.dumps(record, ensure_ascii=False) + "\n")
            if mid in self.watch:
                print(f"  {stamp(when)} {where} {hexid(mid)} {size(len(frame)):>8}  "
                      + (compact(value, 200) if value is not None else "(not JSON)"), flush=True)

    def mark(self):
        with self.lock:
            self.marks.append(time.time())
            return len(self.marks), stamp(self.marks[-1])

    def summary(self, seconds=None):
        """Lines of the ids seen, busiest first; `seconds`: only those that moved within it."""
        since = time.time() - seconds if seconds else 0
        with self.lock:
            rows = [(mid, entry) for mid, entry in self.stats.items() if entry["last"] >= since]
        rows.sort(key=lambda item: (-item[1]["count"], item[0]))
        if not rows:
            return ["（这段时间里没有抓到帧）"]
        columns = ((8, False), (6, True), (9, False), (7, True), (4, False), (4, False), (5, False))
        head = "  " + " ".join(pad(title, width, right)
                               for title, (width, right) in zip(("id", "次数", "最近", "平均", "方向", "可解", "标记"),
                                                               columns)) + " 样例"
        lines = [head, "  " + "-" * (wide(head) - 2)]
        for mid, entry in rows[:40]:
            where = ("发" if entry["sent"] else "") + ("收" if entry["taken"] else "")
            mean = size(entry["sizes"] // max(1, entry["count"]))
            mark = stamp(entry["mark"]) if entry["mark"] else ""
            cells = (hexid(mid), entry["count"], stamp(entry["last"]), mean, where,
                     "是" if entry["json"] else "否", mark)
            lines.append("  " + " ".join(pad(cell, width, right) for cell, (width, right) in zip(cells, columns))
                         + " " + entry["sample"])
        return lines

    def dump(self, mid, count=3):
        """The newest `count` records of one id, as text."""
        path = self.folder / "messages" / f"{hexid(mid)}.jsonl"
        if not path.is_file():
            return [f"  {hexid(mid)}: 没有这个 id 的记录"]
        with self.lock:
            for handle in self.files.values():
                handle.flush()
        with path.open("r", encoding="utf-8") as handle:
            records = handle.readlines()[-count:]
        lines = []
        for raw in records:
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            lines.append(f"  {stamp(record['t'])} {'C' if record['d'] == 'C' else 'S'} "
                         f"{size(record['n'])} enc={record.get('enc')}")
            value = record.get("body")
            if value is None:
                lines.append("    (没有解出来；raw 前 128 字节：" + str(record.get("raw", ""))[:256] + ")")
            else:
                # An older recording may predate the tables: label it now rather than not at all.
                labels = record.get("ids") or gamedata.explain(value)
                if labels:
                    lines.append("    认出：" + "、".join(f"{k}={v}" for k, v in labels.items()))
                text = json.dumps(value, ensure_ascii=False, indent=2)
                lines += ["    " + line for line in (text[:MAX_DUMP] + ("..." if len(text) > MAX_DUMP else "")
                                                     ).splitlines()]
            lines.append("")
        return lines or [f"  {hexid(mid)}: 记录读不出来"]

    def find(self, words, limit=8):
        """The frames whose body holds every one of `words` (a number matched whole), by id."""
        if not words:
            return ["  用法：f 643 443（在已记下的内容里找同时含这些数字的帧）"]
        patterns = [re.compile("(?<!\\d)" + re.escape(word) + "(?!\\d)") for word in words]
        with self.lock:
            for handle in self.files.values():
                handle.flush()
        hits = {}
        for path in sorted((self.folder / "messages").glob("*.jsonl")):
            with path.open("r", encoding="utf-8") as handle:
                for raw in handle:
                    try:
                        record = json.loads(raw)
                    except ValueError:
                        continue
                    value = record.get("body")
                    if value is None:
                        continue
                    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                    if all(pattern.search(text) for pattern in patterns):
                        hits.setdefault(path.stem, []).append((record["t"], compact(value, 200)))
        if not hits:
            return [f"  记下的内容里没有同时含 {' '.join(words)} 的帧"]
        lines = []
        for mid, found in sorted(hits.items(), key=lambda item: -len(item[1])):
            lines.append(f"  {mid}  命中 {len(found)} 条")
            lines += [f"    {stamp(when)}  {sample}" for when, sample in found[-limit:]]
        return lines

    def close(self):
        with self.lock:
            self.timeline.close()
            for handle in self.files.values():
                handle.close()
            self.files.clear()


def parse_id(text):
    """0x0A3F, 0A3F or 2623 -> 2623; None if it is not one."""
    text = str(text).strip()
    for base in ((16,) if text.lower().startswith("0x") else (16, 10)):
        try:
            return int(text, base)
        except ValueError:
            continue
    return None


BANNER = """\
正在记录 {folder} 下的帧（只读，不上传，不发包）。
先在游戏里做一件事（比如点开一个正在被攻击的地块），然后在这里回车打个标记。

  s [秒]      最近这段时间里动过的消息 id，最忙的在上面（例如 s 60）
  d 0x0A3F    看这个 id 最近几条的完整内容
  w 0x0A3F    这个 id 一来就打印出来（单独输入 w 停止）
  f 643 443   已记下的内容里，哪几帧同时含这两个数（找地块详情就用它）
  a           把抓到的部队列出来（驻守/行军、位置、三将兵种）
  r           把抓到的战报解出来列成表（r <战报id> 看双方阵容）
  m           再打一个标记
  q           退出
"""


def main(folder, interface=None, all_hosts=False, dumpcap=None, stop=None):
    """Capture and let the player look through what arrived; RuntimeError if the capture fails."""
    from .capture import Capture

    frames = Frames(folder)
    events = stop or threading.Event()
    source = Capture(frames.feed, interface=interface, all_hosts=all_hosts,
                     **({"dumpcap": dumpcap} if dumpcap else {}))
    try:
        source.start()
        print(BANNER.format(folder=frames.folder), flush=True)
        guard = threading.Thread(target=_watch, args=(source, events), daemon=True)
        guard.start()
        while not events.is_set():
            try:
                line = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if line in ("q", "quit", "exit"):
                break
            if not line:
                number, clock = frames.mark()
                print(f"  标记 {number} 在 {clock}", flush=True)
            elif line in ("s", "m") or line.startswith("s "):
                seconds = None
                if line.startswith("s "):
                    try:
                        seconds = float(line[2:].strip())
                    except ValueError:
                        seconds = None
                print("\n".join(frames.summary(seconds)), flush=True)
            elif line.startswith("w"):
                value = line[1:].strip()
                frames.watch = [parse_id(value)] if value and parse_id(value) is not None else []
                print(f"  {'只看 ' + hexid(frames.watch[0]) if frames.watch else '不再单独打印'}", flush=True)
            elif line.startswith("d"):
                value = line[1:].strip().split()
                mid = parse_id(value[0]) if value else None
                if mid is None:
                    print("  用法：d 0x0A3F [条数]", flush=True)
                else:
                    count = int(value[1]) if len(value) > 1 and value[1].isdigit() else 3
                    print("\n".join(frames.dump(mid, count)), flush=True)
            elif line.startswith("f"):
                print("\n".join(frames.find(line[1:].split())), flush=True)
            elif line.startswith("a"):
                print("\n".join(armies.listing(frames.folder)), flush=True)
                print(lineups.summary(frames.folder), flush=True)
                for one in armies.read(frames.folder).values():
                    print(f"  {one['id']} {armies.who(one)}", flush=True)
                    print("\n".join(lineups.lines(one["unit_ids"], frames.folder, armies.who(one))),
                          flush=True)
            elif line.startswith("r"):
                argument = line[1:].strip()
                if argument.isdigit():
                    print("\n".join(reports.detail(frames.folder, int(argument))), flush=True)
                else:
                    print("\n".join(reports.listing(frames.folder)), flush=True)
            else:
                print("  s / d <id> / w <id> / f <数字...> / a / r [战报id] / m / q", flush=True)
        print(f"\n共 {frames.total} 帧，按消息 id 存在 {frames.folder}", flush=True)
        print("\n".join(frames.summary(300)), flush=True)
        source.check()
    finally:
        events.set()
        source.close()
        frames.close()


def _watch(source, stop):
    """Keep following the default route; stop the whole run if the capture dies."""
    while not stop.wait(5):
        try:
            source.check()
            source.follow()
        except RuntimeError as exc:
            print(f"\n抓包停了：{exc}", flush=True)
            stop.set()
            return

"""PLAN §4.4 九宫格观测。只统计已见部队，不给跨格接敌次序。"""
from . import stack, watcher


def cells(click, latest):
    # “出发”和“来袭”是行军端点，单独标明，不能当成驻守。
    result = []
    for x, y, wid in stack.ring(click.wid):
        groups = stack.view(latest, wid, click.last)
        rows = [{"name": one.who, "group": name, "time": watcher.clock(one.seen_at),
                 "current": one.id in click.armies, "source": one.state_src}
                for name, group in groups.items() for one in group]
        result.append({"x": x, "y": y, "rows": rows, "center": wid == click.wid,
                       "current": any(item["current"] for item in rows)})
    return result


def run(args):
    track = watcher.Watcher()
    total = direct = rolling = 0
    for click in watcher.replay(args.probe, tracker=track):
        grid = cells(click, list(track.latest.values()))
        seen = sum(bool(cell["rows"]) for cell in grid)
        current = sum(cell["current"] for cell in grid)
        rolling += seen
        direct += current
        total += len(grid)
        print(f"{click.clock} ({click.x},{click.y}) 本次 {current}/9 · 累计 {seen}/9")
        for cell in grid:
            labels = [f"{r['group']} {r['name']} {r['time']}" +
                      ("" if r["current"] else "（上次见到）") for r in cell["rows"]]
            print(f"  ({cell['x']},{cell['y']}) " + ("、".join(labels) or "未观测"))
    if args.measure:
        print(f"覆盖统计 {total//9} 次点击 · 本次 {direct}/{total} 格次 · 累计 {rolling}/{total} 格次"
              f" · 会话共 {len(track.latest)} 支部队。未观测不代表空地，跨格接敌顺序未验证。")
    if not total:
        print("没有地块点击，请检查 --probe 指向的抓包目录。")
        return 1
    return 0

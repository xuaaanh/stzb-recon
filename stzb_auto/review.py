"""本地回测快照。页面和可单独打开的文件共用渲染逻辑。"""
import json
from html import escape
from pathlib import Path

from . import paths
from .backtest import fmt, summary


def table(headers, rows):
    def line(values, tag):
        return "<tr>" + "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values) + "</tr>"
    return ('<div class="scroll"><table><thead>' + line(headers, "th") + '</thead><tbody>'
            + "".join(line(row, "td") for row in rows) + '</tbody></table></div>')


def rates(seq):
    return " / ".join(f"{p:.1%}" for p in seq)


def panel(data):
    rows, skipped = data["rows"], data["skipped"]
    info = (f'{data["player"]} · {len(rows)+len(skipped)} 份战报 · {len(rows)} 场可比'
            f' · 每场模拟 {data["runs"]} 次 · {data.get("setting","战法等级设置未记录")}')
    parts = ['<div class="card"><h2>' + escape(info) + '</h2>']
    if rows:
        groups = []
        def group(name, subset):
            s = summary(subset)
            groups.append([name, s["n"], " / ".join(map(str, s["real"])),
                           f'{s["real"][0]/s["n"]:.1%}', f'{s["expected"][0]/s["n"]:.1%}',
                           fmt(s["actualRatio"]), fmt(s["predictedRatio"])])
            return s
        total = group("全部", rows)
        for name in sorted({r["team"] for r in rows}):
            group(name, [r for r in rows if r["team"] == name])
        parts.append(table(["队伍","场数","胜 / 平 / 负","实战胜率","模拟胜率","实战交换比","模拟交换比"],groups))
        parts.append(f'<p>模拟胜 / 平 / 负为 {rates(v/len(rows) for v in total["expected"])}。'
                     f'我方净损的平均绝对误差为 {total["ownMAE"]:,.0f}，对方为 {total["enemyMAE"]:,.0f}。</p>'
                     '<p>净损 = 战报损失 − 本场伤兵。交换比 = 敌方净损合计 ÷ 我方净损合计。'
                     '我方净损为零时单场比值留空，双方净损仍计入汇总。</p>'
                     '<small>按原攻守和战前兵力回测，保留平局。士气、加点、兵种特性和词条数值可能与实战不同。'
                     '每场只有一次真实结果，小样本胜率仅供对照。</small></div>'
                     '<div class="card"><h2>逐场对照</h2><p>净损均按我方 / 敌方排列。区间为模拟中我方净损大于零的单场交换比第 5 至 95 百分位。</p>')
        detail = []
        for r in sorted(rows,key=lambda r:r["id"],reverse=True):
            detail.append([r["id"],r["team"].split("/")[0]+(" · 攻" if r["side"]=="attack" else " · 守"),
                           r["opponent"],"负平胜"[r["actual"]+1],rates([r["win"],r["draw"],r["loss"]]),
                           f'{r["own"]} / {r["enemy"]}',f'{r["ownMean"]:.0f} / {r["enemyMean"]:.0f}',
                           fmt(r["exchange"]),fmt(r["predicted"])," – ".join(map(fmt,r["interval"])) or "—"])
        parts.append(table(["战报","我方","对手","实战","模拟胜 / 平 / 负","实战净损","模拟平均净损","实战比","模拟比","模拟区间"],detail))
        notes = [[r["id"],"、".join(r["warnings"])] for r in rows if r["warnings"]]
        if notes:
            parts.append('<details><summary>输入数据提示</summary>'+table(["战报","提示"],notes)+'</details>')
    if skipped:
        parts.append(f'<details><summary>排除的 {len(skipped)} 份战报及原因</summary>'
                     +table(["战报","原因"],[[s["id"],s["reason"]] for s in skipped])+'</details>')
    return ''.join(parts)+'</div>'


def page(index):
    files = sorted(paths.STATE_DIR.glob("backtest-*.json"))
    return {"names":[p.stem for p in files],
            "html":panel(json.loads(files[index].read_text(encoding="utf-8"))) if files else
            "<p>尚无回测。运行 backtest 并保存为 state/backtest-日期.json 即可在这里查看。</p>"}


def export(data, path):
    css=(Path(__file__).with_name("static")/"ui.css").read_text(encoding="utf-8")
    Path(path).write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                          '<meta name="viewport" content="width=device-width,initial-scale=1">'
                          '<title>个人战报回测</title><style>'+css+'</style><main class="wrap">'
                          '<div class="lead"><h1>个人战报回测</h1></div>'+panel(data)+'</main></html>',
                          encoding="utf-8")

"""启动流程：先问队伍（可跳过），再问模式（fight / sim），之后两模式可互切。

用户 2026-11-28 口径：
  · 队伍不是必填 —— 没有就只展示、不测算；
  · 两个模式：fight = 抓包 + 点地块；sim = 纯模拟器；
  · 所有交互都在终端，先跑通终端再谈 UI。

切换（M4）：fight 里按 `s`/`m`、sim 里按 `m` 就换模式，队伍与库共用（PLAN §1.5）。
`fight.run` 返回 `(退出码, 下一个模式, 队伍名)`，`sim.run(switch=True)` 按 `m` 时返回
`sim.SWITCH_FIGHT`；这个循环负责把它们接起来。
"""

from __future__ import annotations

import queue
import sys
import threading

from . import bridge, profiles
from . import teams as teams_module

BANNER = """率土 Auto —— 本地抓包认队 + 胜率测算
"""


def keys() -> queue.Queue:
    """整个会话**只用一个**读键线程：fight 要非阻塞取键，sim 要逐行问答。

    两边各自 `input()` 会抢同一个 stdin（切模式后提问会被另一条线程吃掉），
    所以由这里统一读、两边都从这个队列取。
    """
    inbox: queue.Queue = queue.Queue()

    def read() -> None:
        for line in sys.stdin:
            inbox.put(line.strip())
        inbox.put("q")

    threading.Thread(target=read, daemon=True).start()
    return inbox


def asker(inbox: queue.Queue):
    """把队列包成 `input` 那样的可调用：先打提示（不换行），再等一行。"""

    def ask(prompt: str = "") -> str:
        print(prompt, end="", flush=True)
        return inbox.get()

    return ask


_TABLES = None


def _tables():
    """队伍摘要里写武将名用；引擎表拿不到就退回 heroId。"""
    global _TABLES
    if _TABLES is None:
        try:
            _TABLES = profiles.Tables.load()
        except bridge.BridgeError:
            return None
    return _TABLES


def _ask(prompt: str, default: str = "") -> str:
    try:
        return input(prompt).strip() or default
    except (EOFError, KeyboardInterrupt):
        print()
        return default


def choose_teams(folder=None, ask=None, tell=None) -> list[str]:
    """让用户挑这次要用的队伍；返回队伍名列表（可为空）。`n` 现场新建一支。

    `ask` / `tell` 可换成从读键队列取（fight 里按 `t` 换队伍时走这个），默认就是 input/print。
    """
    ask = ask or _ask
    tell = tell or print
    while True:
        available = teams_module.load_all(folder)
        if not available:
            tell("  还没有队伍（可以跳过：fight 模式照样能看敌军，只是不测算）")
            raw = ask("? 要现在新建一支吗（n=新建 / 回车=跳过）: ")
            if raw.lower() in ("n", "new", "新建"):
                if teams_module.wizard(folder=folder, ask=ask, tell=tell):
                    continue
            tell("  也可以把队伍 JSON 放进 teams/（格式见 stzb_auto/teams.py 顶部说明）")
            return []

        tables = _tables()
        for index, team in enumerate(available, start=1):
            tell(f"  {index} {teams_module.describe(team, tables)}")
        raw = ask("? 这次用哪些队伍（序号，空格分隔；回车=全部；n=新建；s=不要队伍）: ")
        if raw.lower() in ("s", "skip"):
            return []
        if raw.lower() in ("n", "new", "新建"):
            if teams_module.wizard(folder=folder, ask=ask, tell=tell):
                continue
            continue
        if not raw:
            return [team["name"] for team in available]

        picked: list[str] = []
        for token in raw.replace(",", " ").split():
            if token.isdigit():
                index = int(token)
                if 1 <= index <= len(available):
                    picked.append(available[index - 1]["name"])
        return picked or [team["name"] for team in available]


def choose_mode() -> str:
    while True:
        raw = _ask("? 进入哪个模式（f=fight 抓包 / s=sim 纯模拟 / q=退出）: ", "q").lower()
        if raw in ("f", "fight", "1"):
            return "fight"
        if raw in ("s", "sim", "2"):
            return "sim"
        if raw in ("q", "quit", "exit"):
            return "quit"
        print("  输入 f 或 s。")


def main() -> int:
    from . import fight, listen, sim

    print(BANNER)
    inbox = None
    while True:
        with listen.report_session():
            if inbox is None:
                team_names = choose_teams()
                mode = choose_mode()
                inbox = keys()
                ask = asker(inbox)
            if mode == "quit":
                return 0
            if mode == "sim":
                result = sim.run(team_names, ask=ask, switch=True)
                if result != sim.SWITCH_FIGHT:
                    return int(result)
        code, mode, team_names = fight.run(team_names, inbox=inbox, ask=ask)
        if mode is None:
            return code

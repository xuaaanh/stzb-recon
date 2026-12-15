"""率土 Auto —— 本地抓包认队 + 战斗胜率测算。

两种模式（`python -m stzb_auto` 启动时选择）：

    fight  抓包 → 在游戏里点地块 → 列出驻守栈 / 待命 / 来袭 → 按键测算
    sim    纯模拟器：不开抓包，直接算两队胜率

参考源（**只读**，一个字节都不改）：
    stzb-battle-sim   战斗引擎（MIT）
    stzb-warroom      抓包与协议解析（GPL-3.0，已复制进 vendor/）
"""

__version__ = "1.0.0"

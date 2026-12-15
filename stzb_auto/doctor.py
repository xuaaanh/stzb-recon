"""`doctor`：开工前先体检——引擎、tsx、Node、dumpcap、数据库各就位没有。

每一项都给人话结论 + 出问题时的下一步，不打印一坨调试信息。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import bridge, paths

OK = "✓"
BAD = "✗"
WARN = "!"


def _engine() -> tuple[str, str]:
    path = paths.ENGINE_PATH
    if not (path / "web" / "heroes.ts").is_file():
        return BAD, f"引擎  {path}（缺 web/heroes.ts）→ 用 STZB_ENGINE_PATH 指到 stzb-battle-sim"
    return OK, f"引擎  {path}"


def _tsx() -> tuple[str, str]:
    prefix = paths.find_tsx()
    if prefix is None:
        return BAD, "tsx   找不到本地 tsx，请用 STZB_TSX 指向已安装的 tsx"
    return OK, f"tsx   {' '.join(prefix)}"


def _node() -> tuple[str, str]:
    exe = paths.find_node()
    if not exe:
        return BAD, "node  未找到，请设置 STZB_NODE 指向 node.exe"
    try:
        version = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return WARN, f"node  在 {exe}，但取版本失败：{exc}"
    return OK, f"node  {version}"


def _ping() -> tuple[str, str]:
    try:
        info = bridge.shared().ping()
    except bridge.BridgeError as exc:
        return BAD, f"桥    {exc}"
    return OK, (
        f"桥    Node {info.get('node')}｜{info.get('heroes')} 将 / {info.get('skills')} 战法"
    )


def _dumpcap() -> tuple[str, str]:
    try:
        from .vendor.capture import find_dumpcap

        found, places = find_dumpcap()
    except Exception as exc:  # noqa: BLE001
        return BAD, f"抓包  载入 capture 模块失败：{exc}"
    if found is None:
        return BAD, "抓包  找不到 dumpcap → 装 Wireshark（勾选 Npcap）或设 ST_DUMPCAP"
    try:
        from .listen import interface
        adapter = interface() or "自动选择"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return WARN, f"抓包  网卡不可用（{exc}），仍可用 sim"
    return OK, f"抓包  {found} · {adapter}"


def _state() -> tuple[str, str]:
    db = paths.DB_PATH
    if not db.is_file():
        return WARN, f"库    {db}（还没建：python -m stzb_auto import）"
    import sqlite3

    try:
        with sqlite3.connect(db) as conn:
            reports = conn.execute("SELECT count(*) FROM reports").fetchone()[0]
            lineups = conn.execute("SELECT count(*) FROM lineup_obs").fetchone()[0]
            armies = conn.execute("SELECT count(*) FROM armies").fetchone()[0]
    except sqlite3.Error as exc:
        return WARN, f"库    {db}（打不开：{exc}）"
    return OK, f"库    {reports} 份战报 / {lineups} 条档案 / {armies} 支部队（{db}）"


def _teams() -> tuple[str, str]:
    files = sorted(paths.TEAMS_DIR.glob("*.json")) if paths.TEAMS_DIR.is_dir() else []
    if not files:
        return WARN, f"队伍  {paths.TEAMS_DIR} 里还没有队伍（可跳过，fight 只看不算）"
    names = []
    for path in files:
        try:
            names.append(json.loads(path.read_text(encoding="utf-8")).get("name") or path.stem)
        except ValueError:
            names.append(f"{path.stem}(格式错)")
    return OK, f"队伍  {len(files)} 支：{'、'.join(names)}"


def run() -> int:
    """打印体检表；有一项 BAD 就返回 1。"""
    print("率土 Auto 体检")
    print("-" * 60)
    checks = [_engine(), _tsx(), _node(), _ping(), _dumpcap(), _state(), _teams()]
    for mark, text in checks:
        print(f" {mark} {text}")
    print("-" * 60)
    bad = sum(1 for mark, _ in checks if mark == BAD)
    warn = sum(1 for mark, _ in checks if mark == WARN)
    if bad:
        print(f" {BAD} {bad} 项不通过，按上面的提示处理后再跑一次。")
        return 1
    if warn:
        print(f" {OK} 可用；{warn} 项待补（不影响启动）。")
        return 0
    print(f" {OK} 全部就绪。")
    return 0

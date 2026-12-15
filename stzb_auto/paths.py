"""路径与外部程序位置：全部可通过环境变量覆盖，默认值只服务本机。"""

import os
import shutil
import sys
from pathlib import Path

# 单文件客户端运行时资源解压到临时目录，持久数据始终跟随 exe。
BUNDLED = getattr(sys, "frozen", False)
RESOURCES = Path(__file__).resolve().parent.parent
PROJECT_ROOT = Path(sys.executable).resolve().parent if BUNDLED else RESOURCES

#: 状态目录：SQLite 库、抓包原始帧都放这里（不含代码）
STATE_DIR = Path(os.environ.get("STZB_STATE_DIR") or (PROJECT_ROOT / "state"))

#: 抓包原始帧（按 msgid 一个 jsonl 一个文件）
PROBE_DIR = Path(os.environ.get("STZB_PROBE_DIR") or (STATE_DIR / "probe"))

#: 本地库
DB_PATH = Path(os.environ.get("STZB_DB") or (STATE_DIR / "stzb_auto.sqlite"))

#: 我方队伍（一支一个 json）
TEAMS_DIR = Path(os.environ.get("STZB_TEAMS_DIR") or (PROJECT_ROOT / "teams"))

#: 战斗引擎（只读引用，不修改）
ENGINE_PATH = Path(
    os.environ.get("STZB_ENGINE_PATH") or (PROJECT_ROOT.parent / "率土之滨" / "stzb-battle-sim")
)

#: Node 侧引擎桥
BRIDGE_SCRIPT = RESOURCES / "engine" / ("bridge.mjs" if BUNDLED else "bridge.mts")


def ensure_dirs() -> None:
    for path in (STATE_DIR, PROBE_DIR, TEAMS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def find_node() -> str | None:
    """双击启动时不继承开发终端的 PATH，优先使用用户指定或系统安装的 Node。"""
    if BUNDLED:
        return str(RESOURCES / "engine" / "node.exe")
    exe = os.environ.get("STZB_NODE") or shutil.which("node")
    if exe or os.name != "nt":
        return exe
    runtime = Path.home() / ".cache/codex-runtimes/codex-primary-runtime"
    try:
        runtime = Path((runtime / "selected-framework").read_text(encoding="utf-8").strip())
    except OSError:
        pass
    node = runtime / "dependencies/node/bin/node.exe"
    return str(node) if node.is_absolute() and node.is_file() else None


def find_tsx() -> list[str] | None:
    """跑 bridge.mts 的命令前缀（`tsx` 优先用引擎自带的，避免联网）。"""
    if BUNDLED:
        return [find_node()]  # 客户端已将桥和引擎编译为一个 ES 模块。
    explicit = os.environ.get("STZB_TSX")
    if explicit:
        return [explicit]
    if os.name == "nt":
        # 直接运行 Node，避免 tsx.cmd 找不到 node 或超时后只关掉 cmd。
        loader = ENGINE_PATH / "node_modules/tsx/dist/loader.mjs"
        node = find_node()
        if node and loader.is_file():
            return [node, "--import", loader.resolve().as_uri()]
        local = ENGINE_PATH / "node_modules" / ".bin" / "tsx.cmd"
    else:
        local = ENGINE_PATH / "node_modules" / ".bin" / "tsx"
    if local.is_file():
        return [str(local)]
    found = shutil.which("tsx")
    if found:
        return [found]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--no-install", "tsx"]
    return None

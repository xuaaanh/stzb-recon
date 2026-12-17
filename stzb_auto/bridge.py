"""Node 引擎桥的 Python 侧：拉起一个长驻进程，按行收发 JSON。

为什么要有这层：战斗数值只能来自 `stzb-battle-sim`（TypeScript 引擎），
我们不改它，只把它当计算器；长驻进程省掉每次 1~2 秒的冷启动。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from . import affixes, paths

LOG_PATH = paths.STATE_DIR / "bridge.log"


class BridgeError(RuntimeError):
    """桥起不来、崩了、或返回 ok=false。"""


class Bridge:
    """一个长驻的 `tsx engine/bridge.mts`，请求/响应一一对应。"""

    def __init__(self, script: Path | None = None, engine: Path | None = None,
                 timeout: float = 300.0, extra_env: dict[str, str] | None = None):
        self.script = Path(script or paths.BRIDGE_SCRIPT)
        self.engine = Path(engine or paths.ENGINE_PATH)
        self.timeout = timeout
        self.extra_env = dict(extra_env or {})
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._next_id = 0
        self._log = None

    # ---- 生命周期 -------------------------------------------------------

    def start(self) -> None:
        if self._proc and self._proc.poll() is None:
            return
        self.close()
        prefix = paths.find_tsx()
        if prefix is None:
            raise BridgeError("找不到 tsx：引擎 node_modules/.bin 与 PATH 里都没有（可用 STZB_TSX 指定）")
        if not self.script.is_file():
            raise BridgeError(f"桥脚本不存在：{self.script}")
        if not paths.BUNDLED and not (self.engine / "web" / "heroes.ts").is_file():
            raise BridgeError(f"引擎路径不对：{self.engine}（缺 web/heroes.ts；可用 STZB_ENGINE_PATH 指定）")

        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._log = LOG_PATH.open("a", encoding="utf-8")
        env = {**os.environ, **self.extra_env, "STZB_ENGINE_PATH": str(self.engine),
               "TSX_DISABLE_CACHE": "1", "npm_config_offline": "true"}
        try:
            self._proc = subprocess.Popen(
                [*prefix, str(self.script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=self._log, text=True, encoding="utf-8", bufsize=1,
                cwd=str(paths.PROJECT_ROOT), env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            self.close()
            raise BridgeError(f"引擎启动失败，请检查 STZB_NODE 和 tsx。{exc}") from exc
        self._lines = queue.Queue()
        threading.Thread(target=self._read, args=(self._proc.stdout, self._lines), daemon=True).start()

    @staticmethod
    def _read(stdout, lines) -> None:
        # 一次启动一个队列，旧进程的结束标记不能唤醒新请求。
        try:
            for line in stdout:
                lines.put(line)
        finally:
            lines.put(None)

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc:
            if proc.poll() is None:
                try:
                    proc.stdin and proc.stdin.write(json.dumps({"id": 0, "cmd": "quit"}) + "\n")
                    proc.stdin and proc.stdin.flush()
                    proc.wait(3)
                except Exception:
                    proc.kill()
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe and pipe.close()
                except Exception:
                    pass
        if self._log:
            self._log.close()
            self._log = None

    # ---- 请求 -----------------------------------------------------------

    def request(self, cmd: str, **payload: object) -> object:
        with self._lock:
            self.start()
            assert self._proc and self._proc.stdin
            self._next_id += 1
            want = self._next_id
            try:
                self._proc.stdin.write(json.dumps({"id": want, "cmd": cmd, **payload}, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except OSError as exc:
                self.close()
                raise BridgeError(f"引擎连接已关闭，请检查 Node 和 {LOG_PATH}") from exc
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise queue.Empty
                    line = self._lines.get(timeout=remaining)
                except queue.Empty:
                    self._proc.kill()
                    self.close()
                    raise BridgeError(f"桥 {self.timeout:.0f}s 没回话（{cmd}）；详见 {LOG_PATH}") from None
                if line is None:
                    self.close()
                    raise BridgeError(f"引擎提前退出，请检查 Node、tsx 和 {LOG_PATH}")
                try:
                    res = json.loads(line)
                except ValueError:
                    continue  # 引擎自己 print 的东西，跳过
                if not isinstance(res, dict) or res.get("id") != want:
                    continue
                if not res.get("ok"):
                    raise BridgeError(str(res.get("error") or "未知错误"))
                return res.get("data")

    def ping(self) -> dict:
        return dict(self.request("ping") or {})

    def catalog(self) -> dict:
        return affixes.catalog(self.request("catalog") or {}, export=True)

    def simulate(self, mine: dict, enemy: dict, runs: int = 300,
                 seed: int = 20261127) -> dict:
        """两队开打；`mine` / `enemy` 是 PLAN §4.7 的队伍形状（引擎 id 口径）。

        未知 id 由桥整批报错（`BridgeError` 的文本会逐条列出），不会静默丢。
        """
        data = self.request("simulate", mine=mine, enemy=enemy, runs=runs, seed=seed)
        return dict(data or {})


_shared: Bridge | None = None


def shared() -> Bridge:
    """全局共用一个桥（CLI 一次运行只起一个 node）。"""
    global _shared
    if _shared is None:
        _shared = Bridge()
    return _shared


def close_shared() -> None:
    global _shared
    if _shared is not None:
        _shared.close()
        _shared = None

"""Windows 单文件客户端的独立替换与回滚（PLAN §9 桌面更新）。无协议字段下标。"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import __version__, paths
from .updater import sha256

PREFIX = ".stzb-update-"
ACK = "STZB_UPDATE_STAGE"


def launch(exe, *args, stage=""):
    # PyInstaller 单文件子进程必须独立解包，旧进程退出时会删除自己的临时目录。
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1", STZB_UPDATE_STAGE=stage)
    no_listen = ["--no-listen"] if "--no-listen" in sys.argv else []
    return subprocess.Popen([str(exe), *args, *no_listen], env=env, cwd=exe.parent)


def prepare(target, package, digest):
    """仅由已确认安装的客户端调用。复制到同卷，保留用户自定义的 EXE 名。"""
    stage = Path(tempfile.mkdtemp(prefix=PREFIX, dir=target.parent))
    try:
        helper = stage / target.name
        payload = stage / "new.bin"
        shutil.copyfile(package, payload)
        if sha256(payload) != digest:
            raise ValueError("更新文件已改变，请重新检查更新。")
        shutil.copyfile(target, helper)
        launch(helper, "--apply-update", digest)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def replace_when_free(source, dest):
    # Windows 旧窗口关闭后，外层 PyInstaller 仍需短暂占用 EXE。
    for attempt in range(240):
        try:
            source.replace(dest)
            return
        except PermissionError:
            if attempt == 239:
                raise
            time.sleep(.25)


def install(helper, digest):
    stage = helper.parent
    target = stage.parent / helper.name
    payload, backup = stage / "new.bin", stage / "previous.bin"
    if (not re.fullmatch(r"\.stzb-update-[a-z0-9_]{8}", stage.name)
            or not re.fullmatch(r"[0-9a-f]{64}", digest) or backup.exists()
            or sha256(helper) != sha256(target) or sha256(payload) != digest):
        raise ValueError("更新文件验证失败，原客户端未更改。")
    shutil.copyfile(target, backup)
    if sha256(backup) != sha256(helper):
        raise ValueError("备份校验失败，原客户端未更改。")
    replace_when_free(payload, target)
    try:
        process = launch(target, stage=stage.name)
        # 启动后由界面首次成功读到本机状态才确认。若进程仍在运行，不强制结束它。
        while not (stage / "ready").exists():
            if process.poll() is not None and not (stage / "ready").exists():
                raise RuntimeError("新版启动失败")
            time.sleep(.25)
    except Exception:
        replace_when_free(backup, target)
        launch(target)
        raise RuntimeError("新版未能启动，已恢复旧版。请稍后重试。") from None
    backup.unlink(missing_ok=True)


def acknowledge():
    """新客户端完成初始化。只清理本次事务已知的文件，避开用户的其他数据。"""
    name = os.environ.get(ACK, "")
    if not re.fullmatch(r"\.stzb-update-[a-z0-9_]{8}", name):
        return
    target = Path(sys.executable)
    stage = target.parent / name
    (stage / "ready").touch()
    os.environ.pop(ACK, None)

    def cleanup():
        for _ in range(120):
            time.sleep(.5)
            if (stage / "previous.bin").exists():
                continue
            try:
                (stage / target.name).unlink(missing_ok=True)
                (stage / "ready").unlink(missing_ok=True)
                stage.rmdir()
                (paths.STATE_DIR / "updates" / f"v{__version__}.bin").unlink(missing_ok=True)
                return
            except OSError:
                continue

    threading.Thread(target=cleanup, daemon=True, name="update-cleanup").start()

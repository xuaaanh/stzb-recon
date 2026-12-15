"""Windows 桌面入口（PLAN §6 M5/M8）。窗口与本地服务同生共止，无协议字段下标。"""
import ctypes
import os
import sys
import threading
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path

from stzb_auto import __version__, bridge, paths, store, update_install, updater, web

TITLE = f"率土 · 战场手册  v{__version__}"
PORT = int(os.environ.get("STZB_DESKTOP_PORT", "8778"))


def activate():
    user = ctypes.windll.user32
    user.FindWindowW.restype = wintypes.HWND
    handle = user.FindWindowW(None, TITLE)
    if not handle:
        return False
    if user.IsIconic(handle):
        user.ShowWindow(handle, 9)  # SW_RESTORE
    user.SetForegroundWindow(handle)
    return True


def backend(ready, stop, listen):
    """数据库连接、收帧和所有写操作都在同一服务线程。"""
    try:
        with store.Store(paths.DB_PATH) as db:
            updates = updater.Updater() if paths.BUNDLED else None
            web.serve(web.Dashboard(db), PORT, False, auto_start=listen, updates=updates,
                      ready=ready.set_result, stop=stop)
    except Exception as exc:
        if not ready.done():
            ready.set_exception(exc)
        raise
    finally:
        bridge.close_shared()


def run():
    if activate():
        return
    paths.ensure_dirs()
    import webview

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StzbAuto.Desktop")
    ready, stop = Future(), threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        service = pool.submit(backend, ready, stop, "--no-listen" not in sys.argv)
        try:
            url = ready.result()
            window = webview.create_window(TITLE, url, width=1280, height=840,
                                           min_size=(800, 560), background_color="#0e141d")
            window.events.closed += stop.set
            if os.environ.get(update_install.ACK):
                def startup_timeout():
                    if os.environ.get(update_install.ACK) and not stop.is_set():
                        window.destroy()

                timer = threading.Timer(90, startup_timeout)
                timer.daemon = True
                timer.start()

            def close_on_exit():
                # 页面点「退出」或服务异常时，连同原生窗口一起关闭。
                service.exception()
                if not stop.is_set():
                    window.destroy()

            webview.start(close_on_exit, gui="edgechromium", private_mode=False,
                          storage_path=str(paths.STATE_DIR / "webview"))
        finally:
            stop.set()
        service.result()


if __name__ == "__main__":
    try:
        if paths.BUNDLED and sys.argv[1:2] == ["--apply-update"]:
            update_install.install(Path(sys.executable), sys.argv[2])
        else:
            run()
    except Exception as exc:
        if getattr(exc, "winerror", None) in (10013, 10048):
            if activate():
                sys.exit(0)
            message = f"本机端口 {PORT} 被占用。若网页版正在运行，请先点网页右上角「退出」，再打开客户端。"
        else:
            message = f"客户端运行失败。{exc}"
        try:
            log = paths.STATE_DIR / "desktop.log"
            with log.open("a", encoding="utf-8") as f:
                traceback.print_exc(file=f)
            message += f"\n详细信息见 {log}"
        except OSError:
            pass
        if not os.environ.get(update_install.ACK):
            ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)
        sys.exit(1)

"""PLAN M8 本机网页。只绑定 IPv4 回环地址，浏览器请求排队交给主线程。"""
import json
import queue
import secrets
import socket
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from . import paths, store
from .dashboard import Dashboard

STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html"), "/ui.js": ("ui.js", "text/javascript"),
         "/ui.css": ("ui.css", "text/css")}


class LocalServer(ThreadingHTTPServer):
    """Windows 上禁止第二个进程复用同一端口，避免页面连到不同的监听实例。"""

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, body, mime="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        return self.headers.get("Host") == self.server.address

    def do_GET(self):
        if not self.local() or self.path not in FILES:
            return self.reply(404, {})
        filename, mime = FILES[self.path]
        body = (STATIC / filename).read_bytes()
        if self.path == "/":
            body = body.replace(b"__SESSION__", self.server.token.encode())
        self.reply(200, body, mime)

    def do_POST(self):
        if (not self.local() or self.headers.get("Origin", self.server.url) != self.server.url
                or self.headers.get("X-Session") != self.server.token
                or self.headers.get_content_type() != "application/json"):
            return self.reply(403, {"error": "请刷新本机页面后重试"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 128 * 1024:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self.reply(400, {"error": "请求格式错误或文件过大"})
        result = queue.Queue(1)
        self.server.requests.put((self.path.removeprefix("/api/"), data, result))
        try:
            self.reply(*result.get(timeout=45))
        except queue.Empty:
            self.reply(503, {"error": "本地服务繁忙，请稍后刷新"})


def serve(app, port, open_browser, *, auto_start=False, ready=None, stop=None, updates=None):
    with LocalServer(("127.0.0.1", port), Handler) as server:
        server.address = f"127.0.0.1:{server.server_port}"
        server.url = "http://" + server.address
        server.token = secrets.token_hex(24)
        server.requests = queue.Queue()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print(f"率土 Auto · {server.url}  按 Ctrl+C 退出本地服务", flush=True)
        try:
            if ready:
                ready(server.url)
            if open_browser:
                webbrowser.open(server.url)
            if updates:
                updates.start()
            if auto_start:
                try:
                    app.start()
                except Exception as exc:
                    app.problem = f"自动监听未启动，请检查网卡后重试。{exc}"
            while stop is None or not stop.is_set():
                app.tick()
                try:
                    action, data, result = server.requests.get(timeout=.05)
                except queue.Empty:
                    continue
                if action == "exit":
                    result.put((200, {}))
                    break
                try:
                    if updates and action == "update":
                        response = updates.action(data)
                    elif updates and action == "update-ready":
                        from .update_install import acknowledge
                        acknowledge()
                        response = {}
                    else:
                        response = app.api(action, data)
                        if updates and action == "status":
                            response["update"] = updates.status()
                    result.put((200, response))
                    if updates and action == "update" and response["phase"] == "installing":
                        break
                except Exception as exc:
                    result.put((400, {"error": str(exc) or "操作失败，请检查输入"}))
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            app.close()


def run(args):
    paths.ensure_dirs()
    try:
        with TemporaryDirectory(dir=paths.STATE_DIR) as tmp:
            db_path = Path(tmp) / "replay.sqlite" if args.replay else paths.DB_PATH
            with store.Store(db_path) as db:
                app = Dashboard(db, replay=args.replay)
                serve(app, args.port, not args.no_open, auto_start=not args.replay)
    except OSError as exc:
        print(f"本地网页启动失败。{exc}。若已启动，请打开 http://127.0.0.1:{args.port}/")
        return 1
    return 0

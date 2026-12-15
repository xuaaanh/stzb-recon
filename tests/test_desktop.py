"""桌面服务生命周期（PLAN §6 M5/M8）。无协议字段下标，不读真实数据库或网卡。"""
import json
import re
import threading
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from unittest.mock import Mock, patch
from urllib.request import ProxyHandler, Request, build_opener

import desktop
from stzb_auto import web


class DesktopTest(unittest.TestCase):
    def test_window_close_stops_server(self):
        app = Mock()
        stop = threading.Event()
        ready = Future()
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(web.serve, app, 0, False, ready=ready.set_result, stop=stop)
            try:
                url = ready.result(timeout=5)
                self.assertTrue(url.startswith("http://127.0.0.1:"))
            finally:
                stop.set()
            worker.result(timeout=5)
        app.start.assert_not_called()
        app.close.assert_called_once()

    def test_exit_uses_same_service_thread(self):
        app = Mock()
        thread_ids = []
        app.start.side_effect = app.close.side_effect = lambda: thread_ids.append(threading.get_ident())
        stop = threading.Event()
        ready = Future()
        http = build_opener(ProxyHandler({}))
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(web.serve, app, 0, False, auto_start=True,
                                 ready=ready.set_result, stop=stop)
            try:
                url = ready.result(timeout=5)
                with http.open(url, timeout=5) as response:
                    html = response.read().decode()
                token = re.search(r'name="session" content="([a-f0-9]+)"', html)[1]
                request = Request(url + "/api/exit", b"{}", headers={
                    "Content-Type": "application/json", "Origin": url, "X-Session": token})
                with http.open(request, timeout=5) as response:
                    self.assertEqual({}, json.load(response))
                worker.result(timeout=5)
            finally:
                stop.set()
        self.assertEqual(2, len(thread_ids))
        self.assertEqual(thread_ids[0], thread_ids[1])

    def test_startup_error_reaches_window(self):
        ready = Future()
        with patch.object(desktop.store, "Store", side_effect=OSError("无法打开战报库")), \
                patch.object(desktop.bridge, "close_shared") as close:
            with self.assertRaisesRegex(OSError, "无法打开战报库"):
                desktop.backend(ready, threading.Event(), False)
            with self.assertRaisesRegex(OSError, "无法打开战报库"):
                ready.result(timeout=1)
            close.assert_called_once()

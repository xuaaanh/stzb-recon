"""引擎子进程异常退出和超时后可以重启。用本地 Python 脚本模拟管道，不依赖 Node。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stzb_auto import bridge, paths


class BridgeExit(unittest.TestCase):
    def test_early_exit_and_restart(self):
        with tempfile.TemporaryDirectory(dir=paths.STATE_DIR) as folder, patch.object(
                paths, "find_tsx", return_value=[sys.executable]):
            root = Path(folder)
            (root/"web").mkdir()
            (root/"web/heroes.ts").touch()
            script = root/"child.py"
            script.write_text("input()", encoding="utf8")
            b = bridge.Bridge(script=script, engine=root, timeout=5)
            try:
                with self.assertRaisesRegex(bridge.BridgeError, "提前退出"):
                    b.ping()
                self.assertIsNone(b._proc)
                script.write_text("import time; input(); time.sleep(15)",encoding="utf8")
                b.timeout = .15
                with self.assertRaisesRegex(bridge.BridgeError, "没回话"):
                    b.ping()
                self.assertIsNone(b._proc)
                b.timeout = 5
                script.write_text("import json; r=json.loads(input()); "
                                  "print(json.dumps(dict(id=r['id'],ok=True,data=dict(ready=True))))", encoding="utf8")
                self.assertEqual(b.ping(), {"ready":True})
            finally:
                b.close()

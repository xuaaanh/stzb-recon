"""桌面更新离线测试（PLAN §9）。使用合成发布数据与临时文件，无协议字段下标。"""
import hashlib
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from stzb_auto import update_install as installer, updater as u

DATA = b"MZclient-test"
DIGEST = hashlib.sha256(DATA).hexdigest()
RELEASE = u.Release("v1.10.0", "更新日志", len(DATA), DIGEST)


def metadata(tag=RELEASE.tag):
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "更新日志",
            "assets": [{"name": f"stzb-recon-{tag}-windows-x64.exe", "state": "uploaded",
                        "size": len(DATA), "digest": "sha256:" + DIGEST}]}


def parse(data):
    with patch.object(u, "fetch", return_value=io.BytesIO(json.dumps(data).encode())):
        return u.latest()


def settle(app):
    end = time.monotonic() + 3
    while app.status()["phase"] in ("checking", "downloading") and time.monotonic() < end:
        time.sleep(.01)
    return app.status()["phase"]


class UpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = u.Updater(self.root / "updates")

    @patch.object(u, "__version__", "1.9.0")
    def test_numeric_versions_and_stable_only(self):
        self.assertEqual(RELEASE, parse(metadata()))
        self.assertTrue(RELEASE.url.endswith("/v1.10.0/stzb-recon-v1.10.0-windows-x64.exe"))
        for tag in ("v1.9.0", "v1.8.99"):
            self.assertIsNone(parse(metadata(tag)))
        for flag in ("draft", "prerelease"):
            self.assertIsNone(parse(dict(metadata(), **{flag: True})))

    def test_reject_malformed_or_missing_assets(self):
        with self.assertRaises(ValueError):
            parse(metadata("v2../path"))
        for changes in ({"name": "wrong.exe"}, {"digest": None}, {"size": -3},
                        {"state": "new"}, {"size": 1024**3}):
            data = metadata("v99.0.0")
            data["assets"][0].update(changes)
            with self.assertRaises(ValueError):
                parse(data)

    def test_redirects_cannot_leave_github_or_use_http(self):
        for url in ("https://github.com.example.org/", "http://github.com/file"):
            with self.assertRaises(ValueError):
                u.GitHubRedirect().redirect_request(None, None, 302, "", {}, url)

    def test_partial_oversize_and_tampered_downloads_do_not_replace_cache(self):
        dest = self.root / "cached.bin"
        dest.write_bytes(b"previous")
        for data in (DATA[:-1], DATA + b"x", DATA[::-1]):
            with patch.object(u, "fetch", return_value=io.BytesIO(data)), self.assertRaises(ValueError):
                u.download(RELEASE, dest, Mock())
            self.assertEqual(b"previous", dest.read_bytes())
            self.assertFalse(dest.with_suffix(".part").exists())

    @patch.object(u, "latest", return_value=RELEASE)
    def test_opt_out_and_skip_survive_restart_manual_check_overrides(self, latest):
        self.app.action(dict(op="settings", autoCheck=False, autoDownload=False))
        app = u.Updater(self.app.folder)
        app.start()
        latest.assert_not_called()
        app.action({"op": "check"})
        self.assertEqual("available", settle(app))
        app.action(dict(op="skip", tag=RELEASE.tag))
        app.action(dict(op="settings", autoCheck=True, autoDownload=True))
        app = u.Updater(self.app.folder)
        app.start()
        self.assertEqual("idle", settle(app))
        app.action({"op": "check"})
        self.assertEqual("available", settle(app))

    @patch.object(u, "latest", return_value=RELEASE)
    def test_auto_download_waits_for_confirmation_and_reuses_verified_cache(self, latest):
        app = self.app
        app.action(dict(op="settings", autoCheck=True, autoDownload=True))
        with patch.object(u, "fetch", return_value=io.BytesIO(DATA)) as fetch, \
                patch.object(installer, "prepare") as prepare:
            app.start()
            self.assertEqual("ready", settle(app))
            self.assertEqual(len(DATA), app.status()["received"])
            app = u.Updater(app.folder)
            app.start()
            self.assertEqual("ready", settle(app))
            fetch.assert_called_once_with(RELEASE.url)
            prepare.assert_not_called()
            with self.assertRaises(ValueError):
                app.action(dict(op="install", tag="v1.0.0"))
            app.action(dict(op="install", tag=RELEASE.tag))
            prepare.assert_called_once()

    def test_offline_and_parallel_actions(self):
        gate = threading.Event()

        def offline():
            gate.wait(2)
            raise OSError("offline")

        with patch.object(u, "latest", side_effect=offline):
            self.app.start()
            try:
                for op in ("check", "download", "install"):
                    with self.assertRaises(ValueError):
                        self.app.action({"op": op})
            finally:
                gate.set()
            self.assertEqual("error", settle(self.app))
        with patch.object(u, "latest", return_value=None):
            self.app.action({"op": "check"})
            self.assertEqual("current", settle(self.app))

    @patch.object(u, "latest", return_value=RELEASE)
    def test_manual_retry_after_failure(self, latest):
        self.app.start()
        self.assertEqual("available", settle(self.app))
        with patch.object(u, "fetch", side_effect=[io.BytesIO(b""), io.BytesIO(DATA)]):
            for phase in ("error", "ready"):
                self.app.action(dict(op="download", tag=RELEASE.tag))
                self.assertEqual(phase, settle(self.app))

    def stage(self):
        target = self.root / "自定义 助手.exe"
        target.write_bytes(b"original")
        package = self.root / "package"
        package.write_bytes(DATA)
        with patch.object(installer, "launch") as launch:
            installer.prepare(target, package, DIGEST)
            helper = launch.call_args.args[0]
        return target, helper

    def test_stage_tampering_blocks_replace(self):
        target, helper = self.stage()
        (helper.parent / "new.bin").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            installer.install(helper, DIGEST)
        self.assertEqual(b"original", target.read_bytes())

    def test_success_preserves_name_and_data(self):
        target, helper = self.stage()
        teams = self.root / "teams"
        teams.mkdir()
        (teams / "team.json").write_bytes(b"keep")

        def ready(exe, stage):
            self.assertEqual(target, exe)
            self.assertEqual(b"original", (self.root / stage / "previous.bin").read_bytes())
            (self.root / stage / "ready").touch()

        with patch.object(installer, "launch", side_effect=ready):
            installer.install(helper, DIGEST)
        self.assertEqual(DATA, target.read_bytes())
        self.assertFalse((helper.parent / "previous.bin").exists())
        self.assertEqual(b"keep", (teams / "team.json").read_bytes())

    def test_failure_rolls_back_and_restarts_original(self):
        for failure in (OSError(), Mock(poll=lambda: 1)):
            target, helper = self.stage()
            with patch.object(installer, "launch", side_effect=[failure, None]) as launch:
                with self.assertRaisesRegex(RuntimeError, "恢复旧版"):
                    installer.install(helper, DIGEST)
                launch.assert_called_with(target)
            self.assertEqual(b"original", target.read_bytes())

    def test_windows_file_lock_retries_before_replacing(self):
        source = Mock()
        source.replace.side_effect = [PermissionError(), None]
        with patch.object(installer.time, "sleep"):
            installer.replace_when_free(source, self.root)
        self.assertEqual(2, source.replace.call_count)

"""Windows 游戏实际连接与默认路由不同，以及监听后重连。"""
import os
import socket
import unittest
from unittest.mock import MagicMock, patch

from stzb_auto import listen


class ComponentTest(unittest.TestCase):
    def test_windows_checks_tools_and_driver_separately_on_each_retry(self):
        with patch.object(listen.os, "name", "nt"), patch.object(
                listen.capture, "find_dumpcap", side_effect=[(None, []), ("dumpcap.exe", []),
                                                            (None, []), ("dumpcap.exe", [])]), patch.object(
                listen, "npcap_installed", side_effect=[False, False, True, True]):
            self.assertEqual(listen.missing_components(), ["Wireshark（dumpcap）", "Npcap"])
            self.assertEqual(listen.missing_components(), ["Npcap"])
            self.assertEqual(listen.missing_components(), ["Wireshark（dumpcap）"])
            self.assertEqual(listen.missing_components(), [])

    def test_npcap_needs_driver_and_runtime(self):
        registry = MagicMock()
        with patch.dict("sys.modules", winreg=registry), patch.dict(os.environ, SystemRoot="Windows"), \
                patch.object(listen.Path, "is_file") as exists:
            registry.OpenKey.side_effect = FileNotFoundError
            self.assertFalse(listen.npcap_installed())
            exists.assert_not_called()
            registry.OpenKey.side_effect = None
            exists.side_effect = [False, False, True, False, True]
            self.assertFalse(listen.npcap_installed())
            self.assertTrue(listen.npcap_installed())
            self.assertTrue(listen.npcap_installed())


class GameInterfaceTest(unittest.TestCase):
    def test_manual_selection_wins(self):
        with patch.dict(os.environ, {"STZB_INTERFACE": "manual"}), patch.object(
                listen, "game_interface") as detect:
            cap = listen.GameCapture(None)
            self.assertEqual(cap.interface, "manual")
            self.assertEqual(listen.interface("explicit"), "explicit")
            cap.next_check = 0
            cap.check()
            detect.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows IPv4 tables")
    def test_established_remote_game_port_only(self):
        port = socket.htons(listen.capture.GAME_PORT)
        rows = [(2, 1, port, 0, 0), (5, 2, 0, 0, socket.htons(443)), (8, 3, 0, 0, port)]
        with patch.object(listen, "_windows_rows", return_value=rows) as read:
            self.assertIsNone(listen.game_interface())
            read.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows live route")
    def test_game_route_over_default_and_reconnect(self):
        with patch.dict(os.environ, {"STZB_INTERFACE": ""}), patch.object(
                listen, "game_interface", side_effect=["WLAN", "WLAN", None, "USB"]), patch.object(
                listen.capture, "default_interface") as default:
            cap = listen.GameCapture(None)
            self.assertEqual(cap.interface, "WLAN")
            default.assert_not_called()
            with patch.object(cap, "close") as close, patch.object(cap, "start") as start:
                for expected in ("WLAN", "WLAN", "USB"):
                    cap.next_check = 0
                    cap.check()
                    self.assertEqual(cap.interface, expected)
                close.assert_called_once()
                start.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows live route")
    def test_no_game_yet_uses_normal_route(self):
        with patch.dict(os.environ, {"STZB_INTERFACE": ""}), patch.object(
                listen, "game_interface", return_value=None), patch.object(
                listen.capture, "default_interface", return_value=("VPN", "198.18.0.1")):
            cap = listen.GameCapture(None)
            self.assertTrue(cap.follows_route)
            self.assertTrue(cap.auto_game)

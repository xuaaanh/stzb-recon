"""实战监听（PLAN §1.4、§1.5）。只保存地块、部队和战报所需帧。"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .vendor import capture, probe

# 只保留点地请求、地块响应、部队列表/详情与两类战报，避免留存登录或聊天。
SERVER_MESSAGES = {0x15, 0x13A2, 0x13A4, 0x3C, 0xA, 0x5C}


def npcap_installed():
    """检查 Windows 驱动注册和运行库，不启动服务或访问网卡。"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\npcap"):
            pass
    except FileNotFoundError:
        return False
    except PermissionError:
        pass  # 当前账户无法读服务键时，继续检查运行库。
    system = Path(os.environ["SystemRoot"]) / "System32"
    return (system / "Npcap" / "wpcap.dll").is_file() or (system / "wpcap.dll").is_file()


def missing_components():
    """仅 Windows 使用 Wireshark 安装向导，每次重试都重新查找安装位置。"""
    if os.name != "nt":
        return []
    missing = []
    if not capture.find_dumpcap()[0]:
        missing.append("Wireshark（dumpcap）")
    if not npcap_installed():
        missing.append("Npcap")
    return missing


class Frames(probe.Frames):
    def _one(self, when, client, frame):
        mid = probe.message_id(frame, client)
        if mid == 0x15 or (not client and mid in SERVER_MESSAGES):
            super()._one(when, client, frame)
            # probe 对超大帧只记时间线，战报列表仍需进入同一个增量读取流程。
            if mid in (0xA, 0x5C) and len(frame) > probe.MAX_BODY:
                _, value = probe.body(frame, client)
                if value is not None:
                    record = dict(t=when, d="S", id=probe.hexid(mid), body=value)
                    with self.lock:
                        self._file(mid).write(json.dumps(record, ensure_ascii=False) + "\n")


class ReportFrames(Frames):
    """终端菜单和模拟模式只保留战报。"""
    def _one(self, when, client, frame):
        if not client and probe.message_id(frame, False) in (0xA, 0x5C):
            super()._one(when, client, frame)


@contextmanager
def report_session():
    """终端等待输入时用独立的入库线程，切换到实战前关闭采集并完成最后一轮同步。"""
    from . import paths, profiles, store

    stop = threading.Event()

    def collect():
        try:
            frames = ReportFrames(paths.PROBE_DIR)
            cap = None
            try:
                cap = GameCapture(frames.feed)
                if stop.is_set():
                    return
                cap.start()
                with store.Store() as db:
                    tables = profiles.Tables.load()
                    while not stop.wait(3):
                        cap.check()
                        db.ingest(paths.PROBE_DIR, tables)
                    cap.close()
                    cap = None
                    db.ingest(paths.PROBE_DIR, tables)
            finally:
                if cap:
                    cap.close()
                frames.close()
        except Exception as exc:
            print(f"  自动同步战报中断，请检查网卡和数据库。{exc}")

    thread = threading.Thread(target=collect, name="report-sync")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def windows_route():
    """部分虚拟网卡的地址未写入注册表，从当前生效的地址表找对应 GUID。"""
    script = r"""
$s = New-Object Net.Sockets.UdpClient
try {
  $s.Connect('223.5.5.5',53)
  $ip = $s.Client.LocalEndPoint.Address.ToString()
  foreach ($nic in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
    foreach ($addr in $nic.GetIPProperties().UnicastAddresses) {
      if ($addr.Address.ToString() -eq $ip) { Write-Output $nic.Id; return }
    }
  }
} finally { $s.Close() }
"""
    # UDP Connect 只查询系统选路，无 Send。
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    guid = capture.adapter_guid(result.stdout.decode("ascii", "ignore"))
    if not guid:
        raise RuntimeError("无法识别上网网卡，请通过 STZB_INTERFACE 指定 dumpcap 网卡编号")
    return "\\Device\\NPF_" + guid


def _windows_rows(fn, layout):
    """读取 Windows IPv4 表，表首为 DWORD 行数，表大小可在两次调用之间变化。"""
    import ctypes
    import struct

    size = ctypes.c_ulong()
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value) if size.value else None
        rc = fn(buf, ctypes.byref(size), False)
        if rc == 122:  # ERROR_INSUFFICIENT_BUFFER
            continue
        if rc:
            raise ctypes.WinError(rc)
        count = struct.unpack_from("<I", buf)[0]
        row = struct.Struct(layout)
        return [row.unpack_from(buf, 4 + i * row.size) for i in range(count)]
    return []


def game_interface():
    """先看已建立的游戏 TCP 连接绑定的本地 IPv4，VPN 默认路由可能与游戏不同。"""
    if os.name != "nt":
        return None
    import ctypes
    import socket
    import uuid

    try:
        api = ctypes.windll.iphlpapi
        # MIB_TCPROW 的端口为网络字节序，5 表示 ESTABLISHED。
        ips = {ip for state, ip, _, _, port in _windows_rows(api.GetTcpTable, "<5I")
               if state == 5 and socket.ntohs(port & 0xffff) == capture.GAME_PORT}
        if not ips:
            return None
        for ip, index in _windows_rows(api.GetIpAddrTable, "<II16x"):
            if ip not in ips:
                continue
            luid = ctypes.c_uint64()
            guid = ctypes.create_string_buffer(16)
            if (api.ConvertInterfaceIndexToLuid(index, ctypes.byref(luid)) == 0
                    and api.ConvertInterfaceLuidToGuid(ctypes.byref(luid), guid) == 0):
                return "\\Device\\NPF_{" + str(uuid.UUID(bytes_le=guid.raw)).upper() + "}"
    except (AttributeError, OSError):
        pass
    return None


def interface(explicit=None):
    chosen = explicit or os.environ.get("STZB_INTERFACE")
    if chosen or os.name != "nt":
        return chosen
    game = game_interface()
    if game:
        return game
    try:
        capture.default_interface()
    except (RuntimeError, OSError):
        return windows_route()
    return None  # 保留原监听器的自动选路


class GameCapture(capture.Capture):
    """游戏晚于监听启动或重连换网时，跟随其实际连接。手动指定的网卡始终优先。"""

    def __init__(self, on_packet, explicit=None):
        self.auto_game = os.name == "nt" and not (explicit or os.environ.get("STZB_INTERFACE"))
        super().__init__(on_packet, interface=interface(explicit))
        self.next_check = time.monotonic() + 3
        self.adapter_label = ""

    def start(self, timeout=15):
        super().start(timeout)
        if os.name == "nt":
            try:
                guid = capture.adapter_guid(str(self.interface))
                self.adapter_label = capture.adapter_names().get(guid, ("", ""))[0]
            except OSError:
                self.adapter_label = ""

    def check(self):
        super().check()
        now = time.monotonic()
        if not self.auto_game or now < self.next_check:
            return
        self.next_check = now + 3
        current = game_interface()
        if not current or current == self.interface:
            return
        self.close()
        self.interface = current
        self.hosts = []
        self.pppoe = self.follows_route = False
        self.start()

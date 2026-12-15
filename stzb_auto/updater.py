"""桌面更新检查、下载和设置（PLAN §9 桌面更新）。无游戏协议字段下标。"""
import hashlib
import json
import sys
import re
import ssl
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from . import __version__, paths

REPO = "xuaaanh/stzb-recon"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
         "objects.githubusercontent.com"}


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in HOSTS:
            raise ValueError("下载地址异常，请到项目发布页核对版本。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url):
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    http = build_opener(GitHubRedirect(), HTTPSHandler(context=context))
    request = Request(url, headers={"User-Agent": "stzb-recon-desktop"})
    for attempt in range(3):
        try:
            return http.open(request, timeout=12)
        except HTTPError as exc:
            exc.close()
            if exc.code < 500 or attempt == 2:
                raise
        except OSError:
            if attempt == 2:
                raise
        time.sleep(attempt + 1)


@dataclass(frozen=True)
class Release:
    tag: str
    notes: str
    size: int
    digest: str

    @property
    def url(self):
        return f"https://github.com/{REPO}/releases/download/{self.tag}/stzb-recon-{self.tag}-windows-x64.exe"


def latest():
    with fetch(LATEST) as response:
        data = json.loads(response.read(1024 * 1024))
    tag = data["tag_name"]
    if data["draft"] or data["prerelease"]:
        return None
    if not re.fullmatch(r"v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag):
        raise ValueError("发布版本号异常。")
    if tuple(map(int, tag[1:].split("."))) <= tuple(map(int, __version__.split("."))):
        return None
    name = f"stzb-recon-{tag}-windows-x64.exe"
    files = [a for a in data["assets"] if a["name"] == name and a["state"] == "uploaded"]
    if len(files) != 1:
        raise ValueError("发布页缺少对应版本的 Windows x64 客户端，请稍后重试。")
    asset = files[0]
    digest, size = asset.get("digest") or "", asset["size"]
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest) or not 0 < size <= 512 * 1024**2:
        raise ValueError("发布文件大小或 SHA-256 信息异常，已停止更新。")
    return Release(tag, (data.get("body") or "").strip()[:4000], size, digest[7:])


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(release, dest, progress):
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_suffix(".part")
    try:
        count, digest = 0, hashlib.sha256()
        with fetch(release.url) as response, temp.open("wb") as out:
            while chunk := response.read(256 * 1024):
                count += len(chunk)
                if count > release.size:
                    raise ValueError("下载文件超出预期大小，已停止更新。")
                digest.update(chunk)
                out.write(chunk)
                progress(count)
        if count != release.size or digest.hexdigest() != release.digest:
            raise ValueError("文件不完整或 SHA-256 校验失败，请重新下载。")
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


class Updater:
    """服务线程接受操作，耗时任务串行在后台运行，不访问战报库。"""

    def __init__(self, folder=None):
        self.folder = folder or paths.STATE_DIR / "updates"
        self.config = self.folder / "settings.json"
        self.lock = threading.RLock()
        self.release = None
        self.phase, self.message, self.received = "idle", "", 0
        self.settings = {"autoCheck": True, "autoDownload": False, "skip": ""}
        try:
            saved = json.loads(self.config.read_text(encoding="utf-8"))
            for key, default in self.settings.items():
                if isinstance(saved.get(key), type(default)):
                    self.settings[key] = saved[key]
        except FileNotFoundError:
            pass
        except (ValueError, OSError, AttributeError):
            self.settings["autoCheck"] = False
            self.message = "无法读取更新设置，请重新设置。"

    @property
    def package(self):
        return self.folder / (self.release.tag + ".bin")

    def status(self):
        with self.lock:
            r = self.release
            return dict(self.settings, current="v" + __version__, phase=self.phase,
                        message=self.message, received=self.received, tag=r.tag if r else "",
                        size=r.size if r else 0, notes=r.notes if r else "")

    def save(self, **changes):
        settings = {**self.settings, **changes}
        self.folder.mkdir(parents=True, exist_ok=True)
        temp = self.config.with_suffix(".tmp")
        temp.write_text(json.dumps(settings), encoding="utf-8")
        temp.replace(self.config)
        self.settings = settings

    def start(self):
        if self.settings["autoCheck"]:
            self.action({"op": "startup"})

    def action(self, data):
        with self.lock:
            op = data.get("op")
            if op == "settings":
                if not all(isinstance(data.get(k), bool) for k in ("autoCheck", "autoDownload")):
                    raise ValueError("更新设置无效。")
                self.save(autoCheck=data["autoCheck"], autoDownload=data["autoDownload"])
            elif self.phase in ("checking", "downloading", "installing"):
                raise ValueError("正在处理更新，请稍候。")
            elif op in ("check", "startup"):
                self.release, self.received = None, 0
                self.begin("checking", lambda: self.check(op == "startup"))
            elif self.release and data.get("tag") == self.release.tag:
                if op == "skip":
                    self.save(skip=self.release.tag)
                    self.phase, self.release, self.message = "idle", None, ""
                elif op == "download":
                    if self.settings["skip"] == self.release.tag:
                        self.save(skip="")
                    self.received = 0
                    self.begin("downloading", self.transfer)
                elif op == "install" and self.phase == "ready":
                    from .update_install import prepare
                    prepare(Path(sys.executable), self.package, self.release.digest)
                    self.phase = "installing"
                else:
                    raise ValueError("请先下载并校验更新。")
            else:
                raise ValueError("请重新检查更新。")
            return self.status()

    def begin(self, phase, task):
        self.phase, self.message = phase, ""

        def run():
            try:
                task()
            except Exception as exc:
                with self.lock:
                    self.phase = "error"
                    self.message = (str(exc) if type(exc) is ValueError else
                                    "更新失败，请检查网络、磁盘空间和目录权限后重试。")

        threading.Thread(target=run, daemon=True, name="desktop-update").start()

    def check(self, automatic):
        release = latest()
        with self.lock:
            if not release:
                self.phase = "current"
                return
            if automatic and release.tag == self.settings["skip"]:
                self.phase = "idle"
                return
            self.release = release
        package = self.package
        if package.is_file() and package.stat().st_size == release.size and sha256(package) == release.digest:
            with self.lock:
                self.phase = "ready"
            return
        with self.lock:
            if not (automatic and self.settings["autoDownload"]):
                self.phase = "available"
                return
            self.phase = "downloading"
        self.transfer()

    def transfer(self):
        def progress(count):
            with self.lock:
                self.received = count

        download(self.release, self.package, progress)
        with self.lock:
            self.phase = "ready"

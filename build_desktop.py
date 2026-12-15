"""打包 Windows 单文件客户端（PLAN §6 M5/M8）。只读引用引擎，无协议字段下标。"""
import json
import os
import re
import subprocess
import sys
import tomllib
from importlib.metadata import distribution
from pathlib import Path

from stzb_auto import __version__, paths

ROOT = paths.PROJECT_ROOT
BUILD = ROOT / ".build"
ENGINE = paths.ENGINE_PATH.resolve()


def version_info():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if project["version"] != __version__:
        raise ValueError("pyproject.toml 和 stzb_auto 版本号不一致")
    numbers = (*map(int, __version__.split(".")), 0)
    path = BUILD / "version.txt"
    path.write_text(f"""VSVersionInfo(
      ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, OS=0x40004, fileType=1),
      kids=[StringFileInfo([StringTable('080404B0', [
        StringStruct('ProductName', '率土助手'),
        StringStruct('FileDescription', '率土助手 · 战场手册'),
        StringStruct('OriginalFilename', '率土助手.exe'),
        StringStruct('ProductVersion', '{__version__}'),
        StringStruct('FileVersion', '{__version__}')
      ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])])""", encoding="utf-8")
    return path


def runtime_licenses():
    yield Path(sys.base_prefix) / "LICENSE.txt", "licenses/python"
    for package in ("pywebview", "pypinyin", "certifi", "pythonnet", "clr_loader", "bottle", "cffi",
                    "pycparser", "typing_extensions", "pyinstaller"):
        dist = distribution(package)
        for item in dist.files or []:
            if ".dist-info/" in str(item) and item.name.upper().startswith(("LICENSE", "COPYING")):
                yield dist.locate_file(item), f"licenses/{package}"


def bundle_bridge(node):
    # 原桥动态指定引擎目录。构建时将这些常量路径交给 esbuild 解析，保留模块单例。
    esbuild = ENGINE / "node_modules/@esbuild/win32-x64/esbuild.exe"
    source = paths.BRIDGE_SCRIPT.read_text(encoding="utf-8")

    def resolve(match):
        module = (ENGINE / match[1]).as_posix()
        return "await import(" + json.dumps(module, ensure_ascii=False) + ")"

    source = re.sub(r"await load\('([^']+)'\)", resolve, source)
    if "await load(" in source:
        raise RuntimeError("存在无法打包的动态引擎引用，请检查 bridge.mts")
    target = BUILD / "bridge.mjs"
    compiled = subprocess.run([esbuild, "--bundle", "--platform=node", "--format=esm",
                               "--loader=ts", "--sourcefile=bridge.mts"], check=True,
                              cwd=paths.BRIDGE_SCRIPT.parent, input=source.encode(),
                              stdout=subprocess.PIPE).stdout
    if not target.exists() or target.read_bytes() != compiled:
        target.write_bytes(compiled)
    probe = subprocess.run([node, target], input=b'{"id":1,"cmd":"ping"}\n',
                           env={**os.environ, "STZB_ENGINE_PATH": "embedded"},
                           stdout=subprocess.PIPE, check=True, timeout=20)
    if not json.loads(probe.stdout)["ok"]:
        raise RuntimeError(probe.stdout.decode())
    return target


def build(output=ROOT):
    BUILD.mkdir(exist_ok=True)
    node = paths.find_node()
    if not node:
        raise RuntimeError("找不到 Node，请设置 STZB_NODE")
    module = bundle_bridge(node)
    licenses = [arg for src, dst in runtime_licenses() for arg in ("--add-data", f"{src};{dst}")]
    os.environ["PYINSTALLER_CONFIG_DIR"] = str(BUILD / "cache")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
        "--name", "率土助手", "--icon", str(ROOT / "desktop.ico"), "--distpath", str(output),
        "--version-file", str(version_info()), "--add-data", f"{ROOT / 'licenses'};licenses",
        *licenses,
        "--workpath", str(BUILD / "work"), "--specpath", str(BUILD),
        "--add-data", f"{ROOT / 'stzb_auto/static'};stzb_auto/static",
        "--add-data", f"{ROOT / 'stzb_auto/vendor/data'};stzb_auto/vendor/data",
        "--collect-data", "pypinyin", "--add-data", f"{node};engine",
        "--add-data", f"{module};engine", "--add-data", f"{ENGINE / 'LICENSE'};engine",
        str(ROOT / "desktop.py"),
    ], cwd=ROOT, check=True)


if __name__ == "__main__":
    build()

# 率土助手 · stzb-recon

用于《率土之滨》的非官方 Windows 本地助手。查看地图上已观测到的部队，从个人或同盟战报整理阵容，用本地战斗引擎比较多支队伍的胜率和战损。

[下载 Windows x64 客户端](https://github.com/xuaaanh/stzb-recon/releases/latest) · [版本记录](https://github.com/xuaaanh/stzb-recon/releases)

## 快速开始

1. 在 Releases 下载文件名带 `windows-x64` 的 EXE，或下载 ZIP 并解压到可写目录。只需一种。双击 EXE 即可打开独立窗口，无需另装 Python 或 Node。
2. 点击「设置我的角色」，填写战报里显示的角色名。进入「我的队伍」新建队伍，或在「战报库」里点「复制建队」。
3. 在游戏中打开个人或同盟战报，等待同步。点击地图地块后，在「战场」查看已识别的部队和历史战绩。展开一支对手队伍可查看测算结果。
4. 在「模拟」里选择对手和己方队伍，按需修改兵力、战法、兵种特性或宝物。临时调整不覆盖保存的队伍。

模拟结果受引擎覆盖范围、兵力、兵种特性和样本量影响。没有观测到的部队不会出现在地图列表中。请把结果作为参考。

## 运行环境与本地数据

- 支持 Windows x64，需要 Microsoft Edge WebView2 运行时。实时监听需要 Wireshark 的 dumpcap 和 Npcap。请仅在本人有权使用的设备和网络上使用。
- 客户端默认开启实时监听。点「停止监听」可单独使用模拟和历史数据，也可以从命令行给 EXE 加 `--no-listen` 参数启动。
- 网页服务仅绑定 `127.0.0.1:8778`。启动客户端前请先退出旧的网页版。关闭客户端窗口或点「退出」会停止本地服务。
- `state/` 保存本地数据库、监听记录、回测快照和窗口缓存。`teams/` 保存个人队伍。目录位于 EXE 旁边，首次启动时自动创建。请勿公开上传这两个目录，反馈问题时请隐去个人信息。
- 升级前关闭客户端并备份这两个目录，替换原 EXE 后重新打开即可。若要从桌面打开，请创建快捷方式。

## 从源码运行

开发环境使用 Python 3.11 以上、Node.js 及 [stzb-battle-sim](https://github.com/xuaaanh/stzb-battle-sim)。在项目根目录运行以下 PowerShell 命令。仅使用发布版的用户可以跳过本节。

```powershell
git clone https://github.com/xuaaanh/stzb-battle-sim.git ../stzb-battle-sim
git -C ../stzb-battle-sim checkout caa64af5746f8e4a965336ef930a9ba99ada3145
npm ci --prefix ../stzb-battle-sim
$env:STZB_ENGINE_PATH = (Resolve-Path ../stzb-battle-sim).Path

python -m venv .build/venv
./.build/venv/Scripts/python.exe -m pip install pypinyin==0.55.0 pyinstaller==6.22.3 pywebview==6.2.1
./.build/venv/Scripts/python.exe -m stzb_auto doctor
./.build/venv/Scripts/python.exe -m stzb_auto web
```

### 测试和打包

在同一 PowerShell 会话中执行。构建使用引擎依赖里的 esbuild，将模拟引擎和桥编译成一个 ES 模块，再将运行时、界面和引擎一起打入根目录的 `率土助手.exe`。构建参考环境为 Windows x64、Python 3.12 和 Node.js 24.24.0。

```powershell
./.build/venv/Scripts/python.exe -m unittest discover -s tests -t .
./.build/venv/Scripts/python.exe build_desktop.py
```

命令行的 `sim` 提供纯模拟，`web --replay tests/fixtures/probe --port 8779` 可用测试样本离线重放，`backtest --player 角色名` 用于个人回测。完整参数见 `python -m stzb_auto --help`。

## 来源与声明

- 战斗模拟使用 [stzb-battle-sim](https://github.com/xuaaanh/stzb-battle-sim/tree/caa64af5746f8e4a965336ef930a9ba99ada3145)，参见 [MIT 许可](licenses/stzb-battle-sim-MIT.txt)和[原项目声明](licenses/stzb-battle-sim-NOTICE.md)。
- `stzb_auto/vendor/` 中的抓包和协议解析模块来源于 [stzb-warroom](https://github.com/xuaaanh/stzb-warroom/tree/211279d360f2db5012c98ca04a7142d29bdb736a)，保留原出处与 [GPL-3.0 许可](licenses/stzb-warroom-GPL-3.0.txt)。
- 本项目与网易公司及其关联方无隶属关系。游戏名称、商标和相关素材归各自权利人所有。

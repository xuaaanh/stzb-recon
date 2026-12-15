# 率土助手 · stzb-recon

用于《率土之滨》的非官方 Windows 本地助手。查看地图上已观测到的部队，从个人或同盟战报整理阵容，用本地战斗引擎比较多支队伍的胜率和战损。

[下载 Windows x64 客户端](https://github.com/xuaaanh/stzb-recon/releases/latest) · [版本记录](https://github.com/xuaaanh/stzb-recon/releases)

## 第一次使用

**实时看地块、同步新战报**需要先安装一次 Wireshark，并在安装时保留 Npcap。以后只需双击助手，无需打开 Wireshark。**只做模拟或查看已有战报**可以跳过第 1 步。

### 1. 安装实时监听组件

1. 打开 [Wireshark 官方下载页](https://www.wireshark.org/download.html)，在稳定版下选择 **Windows x64 Installer**，不要选 PortableApps 便携版。
2. 运行安装程序，保留默认组件。看到 **Install Npcap** 时保持勾选，按提示完成 Npcap 和 Wireshark 两个安装向导。若已装好 Npcap，可沿用现有版本。
3. 若安装程序提示重启，请重启后再开助手。Wireshark 的 Windows 安装包已包含 Npcap，无需单独下载。[查看官方安装说明](https://www.wireshark.org/docs/wsug_html_chunked/ChBuildInstallWinInstall.html)

助手调用 Wireshark 附带的 `dumpcap.exe`，由 Npcap 驱动读取本机流量。仅安装 Npcap 无法启动实时监听。

### 2. 打开助手

在 [Releases](https://github.com/xuaaanh/stzb-recon/releases/latest) 的 **Assets** 里任选一种下载方式。无需下载 Source code，也无需另装 Python 或 Node.js。

- **EXE**　把文件名带 `windows-x64` 的 EXE 放到一个可写的文件夹，双击打开。
- **ZIP**　将文件名带 `windows-x64` 的 ZIP 完整解压，双击里面的 `率土助手.exe`。

点「设置我的角色」，输入战报中显示的角色名。在「我的队伍」新建队伍，或在「战报库」点「复制建队」。首次使用时战报库和队伍列表为空。

### 3. 确认监听成功

1. 在同一台电脑上打开游戏和助手。助手右上角显示「等待游戏数据」时，监听已启动。
2. 在游戏里打开一次个人或同盟战报，再点一个地图地块。右上角变成「已接收 … 帧」，说明助手已收到游戏数据。
3. 在「战报库」查看已同步的战报，在「战场」查看已识别的部队。也可以在「模拟」里选择对手和己方队伍，临时调整兵力、战法、兵种特性或宝物。

模拟结果受引擎覆盖范围、兵力、兵种特性和样本量影响。没有观测到的部队不会出现在地图列表中。请把结果作为参考。

## 常见问题

| 遇到的情况 | 处理方法 |
|---|---|
| 提示找不到 `dumpcap` | 检查默认路径 `C:\Program Files\Wireshark\dumpcap.exe`。若未安装，按第 1 步安装完整版。装好后重新打开助手。 |
| 提示自动监听未启动 | 确认已完成 Npcap 安装，打开游戏并登录，再点「开始监听」。仅做模拟时可忽略此提示。 |
| 一直显示「等待游戏数据」 | 确认游戏在本机运行。切换网络或 VPN 后，点「停止监听」再点「开始监听」，重新打开战报或点击地块。 |
| 收到了数据但地块没有部队 | 将地图拖远再移回来，重新点击地块。服务器可能只下发了地块信息。 |
| 提示 8778 端口被占用 | 先在旧版网页右上角点「退出」。只关闭浏览器标签页不会结束服务。 |
| 提示缺少 WebView2 | 从 [微软官网](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) 下载并安装 WebView2 Runtime，再打开助手。 |

## 运行环境与本地数据

- 支持 Windows x64，需要 Microsoft Edge WebView2 运行时。请仅在本人有权使用的设备和网络上使用。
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

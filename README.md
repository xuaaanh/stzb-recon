# 率土助手 · stzb-recon

用于《率土之滨》的非官方 Windows 本地助手。查看地图上已观测到的部队，从个人或同盟战报整理阵容，用本地战斗引擎比较多支队伍的胜率和战损。

[下载 Windows x64 客户端](https://github.com/xuaaanh/stzb-recon/releases/latest) · [版本记录](https://github.com/xuaaanh/stzb-recon/releases)

## 第一次使用

**实时看地块、同步新战报**需要先安装一次 Wireshark 和 Npcap。助手启动监听前会检查这两项，缺少组件时显示安装引导。点「下载安装」打开 Wireshark 官方下载页。装好后无需单独运行 Wireshark。

**只做模拟或查看已有战报**可以点「跳过，仅使用模拟」。助手会记住选择，下次启动直接进入模拟页。每次在「战场」点「开始监听」都会重新检测，仍缺组件时会再次弹出安装引导。监听成功后，下次启动将恢复自动监听。

### 1. 安装实时监听组件

1. 打开 [Wireshark 官方下载页](https://www.wireshark.org/download.html)，在稳定版下选择 **Windows x64 Installer**，不要选 PortableApps 便携版。
2. 运行安装程序，保留默认组件。到 Npcap 这一步时，**务必勾选 Install Npcap**，按提示完成 Npcap 和 Wireshark 两个安装向导。若已装好 Npcap，可沿用现有版本。
3. 回到助手点「重新检测」，通过后自动开始监听。若安装程序提示重启，请重启后再开助手。Wireshark 的 Windows 安装包已包含 Npcap，无需单独下载。[查看官方安装说明](https://www.wireshark.org/docs/wsug_html_chunked/ChBuildInstallWinInstall.html)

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

## 更新助手

**从 v1.0.0 升级**需要手动更新一次。先关闭旧版，备份 EXE 旁的 `state/` 和 `teams/`，再用新 EXE 替换旧文件，沿用原文件名和目录。使用 ZIP 时只需取出里面的 `率土助手.exe`。不要从临时下载目录运行，否则会看到一份空白数据。

从 v1.1.0 起，Windows 客户端默认在启动时后台检查正式版。点右上角「更新」可以手动检查、关闭启动检查或开启自动下载（默认关闭）。「稍后提醒」会留到下次启动，「跳过此版本」只跳过当前版本，手动检查仍能找到它。

下载时可点「后台下载」继续使用。校验通过后，先保存编辑，再点「重启并更新」。助手会停止监听和测算，在原位置替换 EXE，保留本地数据。若新版在界面就绪前退出，更新程序会尝试恢复并启动旧版。此功能只回滚程序文件，请保留自己的数据备份。

检查和下载仅访问 GitHub 的本仓库发布接口及附件，不上传战报、队伍或角色信息。断网不影响本地功能。失败时可重试或从[发布页](https://github.com/xuaaanh/stzb-recon/releases/latest)手动下载。更新设置和下载缓存位于 `state/updates/`。源码和网页版不会自动检查更新。

## 从本人战报建队

在「我的队伍」设置与战报完全一致的角色名，点「新建队伍」。选择本人攻方或守方的阵容后，核对站位、战法、兵种特性和宝物，再保存。每组采用最近一份完整战报，已有同名队伍会自动给新队名加序号。也可以点「手动新建」。

启动助手、设置角色或收到新战报时，所有已保存队伍的武将等级自动同步。每名武将按本人最近一次有效记录取等级，换队、换站位后仍可同步。没有记录的武将保留原等级。手动加点、红度、战法和宝物等配置保持不变。在「模拟」中可临时调整等级。

每名武将都可以在「余点去向」中选择自动、攻击、防御、谋略或速度。先保留手填点数，再把余点加到所选属性。比如曹操有 50 点，手填速度 5，选择防御就加防御 45。选择「自动」时，依次按武将缓存、引擎预设、最高成长属性决定方向。没有缓存时，曹操按引擎预设加谋略 45。

手填值和指定方向随这支队伍保存，不影响其他队伍里的同名武将。等级或红度变化后重新计算余点。四项全留空或只填 0 都会按所选方向加满。

## 常见问题

| 遇到的情况 | 处理方法 |
|---|---|
| 提示找不到 `dumpcap` | 检查默认路径 `C:\Program Files\Wireshark\dumpcap.exe`。若未安装，按第 1 步安装完整版。装好后重新打开助手。 |
| 提示自动监听未启动 | 确认已完成 Npcap 安装，打开游戏并登录，再点「开始监听」。仅做模拟时可忽略此提示。 |
| 一直显示「等待游戏数据」 | 确认游戏在本机运行。切换网络或 VPN 后，点「停止监听」再点「开始监听」，重新打开战报或点击地块。 |
| 收到了数据但地块没有部队 | 将地图拖远再移回来，重新点击地块。服务器可能只下发了地块信息。 |
| 战场只显示弓、步、骑，看不到三将 | 展开部队查看原因，点「查战报」核对该玩家的队伍。缺战报时，在游戏里打开相关战报并同步。同一玩家有多支同兵种队伍时，仍可能无法确认。 |
| 提示 8778 端口被占用 | 先在旧版网页右上角点「退出」。只关闭浏览器标签页不会结束服务。 |
| 提示缺少 WebView2 | 从 [微软官网](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) 下载并安装 WebView2 Runtime，再打开助手。 |

## 运行环境与本地数据

- 支持 Windows x64，需要 Microsoft Edge WebView2 运行时。请仅在本人有权使用的设备和网络上使用。
- 客户端默认开启实时监听。点「停止监听」可单独使用模拟和历史数据，也可以从命令行给 EXE 加 `--no-listen` 参数启动。
- 网页服务仅绑定 `127.0.0.1:8778`。启动客户端前请先退出旧的网页版。关闭客户端窗口或点「退出」会停止本地服务。
- `state/` 保存本地数据库、监听记录、回测快照和窗口缓存。`teams/` 保存个人队伍。目录位于 EXE 旁边，首次启动时自动创建。请勿公开上传这两个目录，反馈问题时请隐去个人信息。
- 若要从桌面打开，请创建快捷方式。建议定期备份上述两个目录。

## 从源码运行

开发环境使用 Python 3.11 以上、Node.js 及 [stzb-battle-sim](https://github.com/xuaaanh/stzb-battle-sim)。在项目根目录运行以下 PowerShell 命令。仅使用发布版的用户可以跳过本节。

```powershell
git clone https://github.com/xuaaanh/stzb-battle-sim.git ../stzb-battle-sim
git -C ../stzb-battle-sim checkout caa64af5746f8e4a965336ef930a9ba99ada3145
npm ci --prefix ../stzb-battle-sim
$env:STZB_ENGINE_PATH = (Resolve-Path ../stzb-battle-sim).Path

python -m venv .build/venv
./.build/venv/Scripts/python.exe -m pip install pypinyin==0.55.0 pyinstaller==6.22.3 pywebview==6.2.1 certifi==2026.11.20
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

### 发布更新

同步修改 `pyproject.toml` 和 `stzb_auto/__init__.py` 的三段版本号。正式版标签使用 `vX.Y.Z`，将 `stzb-recon-vX.Y.Z-windows-x64.exe`、同名 ZIP 和 `SHA256SUMS.txt` 上传到同一次 GitHub Release，再发布为最新正式版。客户端通过 `updater.py` 校验 EXE 文件名、大小及 GitHub 发布的 SHA-256，通过 `update_install.py` 完成替换和启动确认。

## 来源与声明

- 战斗模拟使用 [stzb-battle-sim](https://github.com/xuaaanh/stzb-battle-sim/tree/caa64af5746f8e4a965336ef930a9ba99ada3145)，参见 [MIT 许可](licenses/stzb-battle-sim-MIT.txt)和[原项目声明](licenses/stzb-battle-sim-NOTICE.md)。
- `stzb_auto/vendor/` 中的抓包和协议解析模块来源于 [stzb-warroom](https://github.com/xuaaanh/stzb-warroom/tree/211279d360f2db5012c98ca04a7142d29bdb736a)，保留原出处与 [GPL-3.0 许可](licenses/stzb-warroom-GPL-3.0.txt)。
- 本项目与网易公司及其关联方无隶属关系。游戏名称、商标和相关素材归各自权利人所有。

# Astra Take Me Away · v1.0.0

在原有 Windows Token 测速浮窗内保留「模型指纹」入口。逐轮核对、取样题、Dubias 抽测和手动计分共用同一个浮窗进程。界面操作见[使用说明](使用说明.md)。

Windows x64 桌面版集成实时速度曲线、上下文构成、额度倒计时和美元估算。抽检默认关闭，启用随机抽检后默认每轮 20%，可设置 1%–100%。每次命中会单独发起一次付费或占用套餐额度的模型请求。独立抽检结果无法证明原对话实际使用的模型或算力。

## 安装和更新

在本仓库的 Releases 中下载 `Astra_Take_me_away-1.0.0-windows-x64.exe`。安装后从桌面打开基础设置，选择主题。打开 Codex 桌面版并进入对话即可使用浮窗。数值抽检依赖本机的 Codex 桌面 CLI 和登录状态。无需另装 Python 和 Node.js。

点击浮窗顶部版本号即可检查更新。启动时和每 12 小时只向 GitHub 获取稳定版清单，发现新版显示蓝点。用户点「更新并重启」后才下载该版本并验证安装包。个人设置和对话记录不会随更新检查发送。如何构建、验证和发布后续版本见[维护者发布说明](installer/RELEASE.md)。

## 从哪里开始

| 任务 | 文件 |
| --- | --- |
| 测速、对话绑定和用量 | [widget.py](hud/widget.py)、[telemetry.py](hud/telemetry.py) |
| 首 Token 延迟、工具计时和上下文 | [turn_stats.py](hud/turn_stats.py) |
| 上下文分类与本地分词 | [context_mix.py](hud/context_mix.py) |
| 浮窗入口和独立详情 | [hud_qt.py](hud/hud_qt.py)、[astra_panel.py](hud/astra_panel.py)、[open_fingerprint.pyw](hud/open_fingerprint.pyw) |
| 档位核对和改路提示 | [astra_watch.py](hud/astra_watch.py) |
| 新对话和自定义概率抽检 | [auto_probe.py](hud/auto_probe.py) |
| 数字取样和本地计分 | [dubias_local.py](hud/dubias_local.py)、[Codex 适配补丁](dubias/lmfpd-codex.patch) |
| 原插件源码及测试 | [hud](hud/)、[hud/tests](hud/tests/) |
| 已安装版本的切换脚本 | [installer/windows](installer/windows/) |

## 开发与验证

以下命令在仓库根目录的 PowerShell 运行。需要 Git、Conda 和 Windows 版 Node.js。已验证的开发组合为 Python 3.11.17、PySide6 Essentials 6.12.1、Node.js 24.11.1 和 npm 11.6.2。首次创建 Python 环境用 `conda env create -f environment.yml`，已有 `codex-usage-astra` 环境可直接复用。

在开发工作树运行[依赖准备脚本](tools/prepare-dubias.ps1)。它优先使用 nvm 已安装的 Node.js 24.11.1，也可通过 `-NodeExe` 指定附带 npm 的 Node.js 22 以上版本。脚本只重建当前工作树的 `dubias/node_modules`、应用本地补丁并复制开发用的 Node。已有完整 npm 缓存时可以加 `-Offline`。脚本不会切换全局 Node 版本、调用模型或更新已安装的浮窗。

```powershell
./tools/prepare-dubias.ps1
conda run -n codex-usage-astra python tools/prepare-context.py
```

第二条命令将公开的 o200k_base 词表准备到工作树下的 `context-runtime/encoding`。较早创建的开发环境需先用 `conda env update -n codex-usage-astra -f environment.yml` 补齐 tiktoken。正式浮窗使用与其解释器匹配的 tiktoken 0.14.0 wheel，独立放在安装副本的 `context-runtime/lib`，与词表一起部署。这些文件均不入库。运行时词表或依赖缺失时只显示原始快照，不能用累计 Token 替代分类数据。

运行测试和演示前先确认准备脚本成功。补丁无法应用时，核对 [npm 锁文件](dubias/package-lock.json) 和 Dubias 启动参数。单独执行 `npm ci` 会移除已应用的补丁。不要直接改用户的全局 Codex 配置。

```powershell
conda run --no-capture-output -n codex-usage-astra python -m unittest discover -s hud/tests -q
conda run --no-capture-output -n codex-usage-astra python hud/widget.py --backend qt --demo --home .data/demo-home --data .data/demo-ui
```

演示窗口用模拟数据，适合验证入口、面板切换和关闭。实际对话核对应在已安装版本中完成。验证日常修改时避免点击会消耗账号额度的独立抽测按钮。

## 来源与后续版本

- `baseline/marketplace-0.20.0` 保留本机市场包中的分发源码、许可和测试，无法由此确定作者的远程提交。
- `baseline/installed-0.20.0` 保留加入指纹前安装缓存的文件。与市场包相差六个运行文件、两个测试文件。
- `main` 的初始快照保存已部署的增强版。查看作者包与安装缓存的区别用 `git diff --stat baseline/marketplace-0.20.0 baseline/installed-0.20.0 -- hud`。查看增强版相对安装缓存的变化用 `git diff --stat baseline/installed-0.20.0 HEAD`。

日常开发在自己的任务分支进行。收到明确的作者版本合入要求后，再按[项目维护说明](.agents/skills/astra-hud-maintenance/SKILL.md)处理。

## 安装边界

独立安装版以当前用户身份安装，程序默认在 `%LOCALAPPDATA%\Programs\Astra_Take_me_away`，新用户资料在 `%LOCALAPPDATA%\Astra_Take_me_away\data`。升级及卸载保留资料。检测到原有 `CodexUsagePixelMeter\astra-watch` 增强版时，沿用其 `data` 并暂停原启动器。旧切换脚本仅用于原有增强版，勿在运行安装版时同时启用旧浮窗。开发仓库、原插件和独立安装版分别管理。

仓库不含账号、对话、抽测结果、个人配置、Node 可执行文件和 `node_modules`。原组件许可见 [Codex Usage Meter](hud/LICENSE) 与 [lmfpd](dubias/LICENSE.lmfpd)。

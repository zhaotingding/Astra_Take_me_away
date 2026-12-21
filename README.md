# Codex 用量浮窗 · Astra 增强版

在原有 Windows Token 测速浮窗内保留「模型指纹」入口。逐轮核对、取样题、Dubias 抽测和手动计分共用同一个浮窗进程。界面操作见[使用说明](使用说明.md)。

当前分支的 `0.20.0+astra.11` 按占用量为上下文前 3 类分色，悬停可查看各段的 Token 数和占比。工作树和正在运行的安装副本分开。编辑、测试和切换 Git 分支不会改变当前浮窗。仓库没有自动接收作者更新的流程。

## 从哪里开始

| 任务 | 文件 |
| --- | --- |
| 测速、对话绑定和用量 | [widget.py](hud/widget.py)、[telemetry.py](hud/telemetry.py) |
| 首 Token 延迟、工具计时和上下文 | [turn_stats.py](hud/turn_stats.py) |
| 上下文分类与本地分词 | [context_mix.py](hud/context_mix.py) |
| 浮窗入口和独立详情 | [hud_qt.py](hud/hud_qt.py)、[astra_panel.py](hud/astra_panel.py)、[open_fingerprint.pyw](hud/open_fingerprint.pyw) |
| 档位核对和改路提示 | [astra_watch.py](hud/astra_watch.py) |
| 新对话和每轮 10% 抽检 | [auto_probe.py](hud/auto_probe.py) |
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

线上浮窗沿用现有用量插件的启动器，程序在 `%LOCALAPPDATA%\CodexUsagePixelMeter\astra-watch`，个人状态在上一级的 `data` 中。切换脚本仅适用于已部署的目录布局，依赖本机生成的 `original-hud.json`，不要从源码树直接运行。原插件的清单和 [README](hud/README.md) 保留其发布版本。原始自动启停命令会改动用户启动配置。

仓库不含账号、对话、抽测结果、个人配置、Node 可执行文件和 `node_modules`。原组件许可见 [Codex Usage Meter](hud/LICENSE) 与 [lmfpd](dubias/LICENSE.lmfpd)。

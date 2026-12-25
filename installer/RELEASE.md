# Astra Take Me Away 开发与发布手册

## 开发环境与验证

在 Windows x64 的 PowerShell 中从仓库根运行。需要 Git、Conda、附带 npm 的 Node.js 22 及以上版本。发布构建使用 Node.js 24.11.1。Python 与 Qt 依赖见 [environment.yml](../environment.yml)。首次创建环境使用第一条命令，已有环境改用 `conda env update -n codex-usage-astra -f environment.yml`。

```powershell
conda env create -f environment.yml
./tools/prepare-dubias.ps1
conda run -n codex-usage-astra python tools/prepare-context.py
conda run --no-capture-output -n codex-usage-astra python -m unittest discover -s hud/tests -q
conda run --no-capture-output -n codex-usage-astra python hud/widget.py --backend qt --demo --home .data/demo-home --data .data/demo-ui
```

依赖脚本重建工作树内的 `dubias/node_modules`、应用[本地补丁](../dubias/lmfpd-codex.patch)并复制 Node。可以用 `-NodeExe` 指定路径，npm 缓存完整时可加 `-Offline`。单独执行 `npm ci` 会移除补丁。词表脚本把 o200k_base 准备到 `context-runtime/encoding`。以上步骤不改变安装版和全局 Codex 配置。

验证抽检隔离时，分别在测试用 Codex 主目录和临时工作目录放置不同的 `AGENTS.md` 标记。用原生 CLI 和本机模拟服务对照请求，确认正常隔离时仅保留题目，符号链接受限时自动沿用原目录且仍排除项目标记，目录创建失败时不发请求。避免使用真实登录向测试服务发请求。只设置 `project_doc_max_bytes=0` 不会移除全局指令。用隔离的 custom 回环服务和虚拟凭据核对模型、档位、三路端点及复算结果。模拟 model_not_found，确认仅该线路暂停、没有换题且错误不含密钥。

v1.1.0 的 [源码入口](../hud/widget.py) 按需加载 [Tk](../hud/tk_hud.py)，[运行时](../hud/runtime.py) 与 [Qt 浮窗](../hud/hud_qt.py) 可独立加载。正式包仅含 Qt。修改渲染时实际操作折叠、缩放、费用明细、上下文与指纹页。演示模式不启动抽检，也不写抽检配置。验证自动抽检时用隔离目录和模拟请求，覆盖每日首轮（含续聊、跨日、重启和同轮去重）、新对话首轮与随机 20%、自动和手动每批并发 3 次、仅被拒的组换语言补测一次、停止后回收子进程、部分样本与低置信度黄灯、关闭后重启和换号停用。

更新[离线基准](../hud/rate_card.py)时，分别核对[企业美元费率](https://help.openai.com/en/articles/20001415-chatgpt-rate-card-for-enterprise-usd-pricing)和[速度倍率](https://learn.chatgpt.com/docs/pricing.md)，同步日期与使用说明。检查初次离线、已有缓存与未知型号，缺价时应提示待定价。

### 窗口采集回归

Windows 安装版用构建机的 .NET Framework 4.8 工具链将 [AstraCapture.cs](../hud/AstraCapture.cs) 编译为 `app/_internal/AstraCapture.exe`。确认打包产物中存在该文件且不带 `capture-visible.ps1`。源码开发通过同目录的 PowerShell 入口加载相同 C# 源文件，受限时应提示 `script_blocked`。安装版运行时不启动 PowerShell 采集，也不在本机编译。勿更改用户、机器或组织的执行策略。

隔离测试资料，关闭自动抽检和额度守护。只给测试进程设置 `PSExecutionPolicyPreference=Restricted`，先确认子进程 Windows PowerShell 的有效策略。验证新装、桌面快捷方式、登录入口和完整退出重开。核对 `widget-status.json` 的 `capture_diagnostic`、`visible_match` 和 `hud.visible`，以及前台切换、最小化和还原。组件不可用时应隐藏旧数据、显示固定诊断码并能重试。不得将会话内容、原始输出或凭据写入诊断。测试后核对策略及已关闭的开关。

### 线路预检

v1.2.2 起，只有对话与配置匹配、使用 Responses 和原生认证且无密钥引用或全局地址覆盖时，才允许自定义线路省略 `base_url`。保留原服务商名，让 CLI 自行解析地址。显式空值和非法地址均停止。检查手动及自动历史中的 `attempts = 0`，与启动抽测后返回的 `model_not_found` 分开验证。

2026-12-22 使用原生 CLI 0.179.0、虚拟 ChatGPT 登录和拒绝转发的本机代理复核了缺省地址。三组会话均保留 `custom`，观察到 ChatGPT 相关连接目标。另用显式回环地址和合成响应验证了三组计分、模型拒绝及不追加请求。上述检查不验证真实账号的模型权限或收费方式。

### 可选的本地防误推

[pre-push](../tools/hooks/pre-push) 供协作者自行安装，默认关闭。启用后会拦截推往 `main`（忽略大小写）及本地记录的 `origin/HEAD` 的操作。混合推送包含受保护目标时整次拒绝。钩子只作用于安装它的本地仓库。

需要时在仓库根目录的 Windows PowerShell 中运行。已有钩子或自定义路径时先人工核对，禁止覆盖。

```powershell
$hook = git rev-parse --git-path hooks/pre-push
if ($LASTEXITCODE -ne 0 -or !$hook) { throw '请先进入项目仓库' }
if ((git config --get core.hooksPath) -or (Test-Path -LiteralPath $hook)) { throw '请检查已有的 Git 钩子' }
Copy-Item -LiteralPath ./tools/hooks/pre-push -Destination $hook -ErrorAction Stop
```

## 更新频道

稳定频道归属 `zhaotingding/Astra_Take_me_away` 的公开 GitHub Releases，两端版本号独立演进：
- **Windows x64**：跟随 GitHub 的 `Latest` 标记，检查地址为 `https://github.com/zhaotingding/Astra_Take_me_away/releases/latest/download/astra-windows-x64.json`，安装包位于 `v{版本}` 标签下。
- **macOS（自 `0.1.0` 起）**：使用独立滚动标签 `macos-latest`，检查地址为 `https://github.com/zhaotingding/Astra_Take_me_away/releases/download/macos-latest/astra-macos-{arm64,x64}.json`，DMG 安装包位于 `macos-v{版本}` 标签下，不改变 Windows 的 `Latest` 指向。

两端共用内置 Ed25519 公钥，只接受同仓库、同平台同架构、内置公钥签署的更高三段数字版本。没有公开发布时检查会提示未发布或不可用。

## 构建

1. 完成[开发环境与验证](#开发环境与验证)，构建时使用 Node.js 24.11.1。安装 Unicode NSIS 3 并把 `makensis.exe` 放入 PATH 或用 `$env:MAKENSIS` 指定绝对路径。首次构建会下载并校验缺少的 Node 和 Qt 许可文本。
2. 维护者签名密钥由本机 Windows 当前用户 DPAPI 保护，位置为 `%USERPROFILE%\.astra-publisher\release.dpapi`。不要上传、提交或发送该文件。公钥固化在 [release.py](../hud/release.py)。原发行版必须一直使用相同私钥。更换账户或重装系统前须另行做好可恢复的密钥迁移，仅复制 DPAPI 文件不足以换机。丢失签名能力后，旧客户端不能自动信任新公钥。独立分叉应先改仓库、应用标识与更新频道，再运行 `python installer/publisher.py` 生成自己的本机密钥并替换公钥。
3. 每次发布同步修改 [release.py](../hud/release.py)、[plugin.json](../hud/plugin.json)、[兼容清单](../hud/.codex-plugin/plugin.json) 的版本及 README。运行单测和本地打包。打包脚本校验两个清单与公钥，构建不会联网发布。

```powershell
conda run --no-capture-output -n codex-usage-astra python -m unittest discover -s hud/tests -q
conda run --no-capture-output -n codex-usage-astra python installer/build.py
```

产物位于 `installer/dist/stable/<版本>/`。只发布同一次构建得到的 EXE 和 JSON，勿上传 work、测试版、密钥或资料目录。JSON 内的 Ed25519 签名覆盖版本、仓库、文件名、大小和 SHA-256。当前 EXE 未做 Windows Authenticode 签名。若以后引入代码签名，需在计算最终 EXE 摘要和签署清单前完成。公开分发前复核第三方组件授权、源码提供及告知要求，见[组件说明](THIRD-PARTY.md)。

## 本地回归

在无旧测试安装和测试资料的干净环境执行。0.9.9 和 1.0.0 是同一份当前源码构建的测试版本号，验证更新流程，不代表真实历史版本间的迁移。测试版使用独立安装 ID、资料目录与签名密钥，测试服务仅监听本机 49261 端口。脚本检查离线费率、Qt 依赖、签名与摘要错误、下载失败和更新后重启。请用 Windows「已安装的应用」中的 `Astra_Take_me_away-Test` 卸载，确认保留测试主题。正式包不包含界面测试驱动。

```powershell
conda run --no-capture-output -n codex-usage-astra python installer/build.py --test-version 0.9.9
conda run --no-capture-output -n codex-usage-astra python installer/build.py --test-version 1.0.0
conda run --no-capture-output -n codex-usage-astra python installer/test_upgrade.py
```

## 获准后发布

在准备好公开源代码、核实提交历史和发布权限后，从对应版本提交创建 Release 草稿。例如 v1.0.0 使用标签 `v1.0.0`，上传 `Astra_Take_me_away-1.0.0-windows-x64.exe` 和 `astra-windows-x64.json`。校验两项附件，发布为正式版本并设为 Latest。后续版本沿用相同 JSON 名称，EXE 名称和标签换成新版本号。已发布的标签和附件保持不变。发布后在旧版上实测公开链接、版本提示、更新重启与资料保留。v1.2.1 起测试所有浮窗视图的蓝色下载箭头，核对定时检查、失败重试与 × 收起。

下载或校验失败时可以在版本窗口重试。安装未完成时先检查占用、磁盘及安装目录。若程序已退出，优先重新启动原程序，必要时用可信安装包手动恢复。勿通过清空资料目录解决安装问题。

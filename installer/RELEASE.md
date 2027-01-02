# Astra Take Me Away 开发与发布手册

## 开发环境与验证

在 Windows x64 的 PowerShell 中从仓库根运行。需要 Git、Conda、WABT 1.0.42 和 Zig 0.14.1。Python 与 Qt 依赖见 [environment.yml](../environment.yml)。首次创建环境使用第一条命令，已有环境改用 `conda env update -n codex-usage-astra -f environment.yml`。

```powershell
conda env create -f environment.yml
conda run -n codex-usage-astra python -s tools/prepare_dubias.py --wabt "$env:WABT_HOME" --zig "$env:ZIG_EXE"
conda run -n codex-usage-astra python tools/prepare-context.py
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py
conda run --no-capture-output -n codex-usage-astra python hud/widget.py --backend qt --demo --home .data/demo-home --data .data/demo-ui
```

`WABT_HOME` 指向含 bin、include、share 的 WABT 目录，`ZIG_EXE` 指向 zig.exe。脚本验证锁定的 lmfpd 包，应用[本地补丁](../dubias/lmfpd-codex.patch)，生成 `dubias/runtime` 并用合成样本复算。离线可追加 `--patched-source dubias/node_modules/lmfpd` 复用已经打补丁的旧源码。`--check` 可直接验证已生成的资源。构建工具和发布端 cryptography 不随安装包分发。词表脚本把 o200k_base 准备到 `context-runtime/encoding`。以上步骤不改变安装版和全局 Codex 配置。

读取压缩日志依赖 `backports.zstd`。升级旧环境后确认安装清单含 Zstd 扩展和许可文件。用同一会话在普通日志和压缩日志之间切换，核对用量不重计，再验[只读会话](../使用说明.md#会话来源)没有沿用本机读数。

验证抽检隔离时，分别在测试用 Codex 主目录和临时工作目录放置不同的 `AGENTS.md` 标记。用原生 CLI 和本机模拟服务对照请求，确认正常隔离时仅保留题目，符号链接受限时自动沿用原目录且仍排除项目标记，目录创建失败时不发请求。避免使用真实登录向测试服务发请求。只设置 `project_doc_max_bytes=0` 不会移除全局指令。用隔离的 custom 回环服务和虚拟凭据核对模型、档位、三路端点及复算结果。模拟 model_not_found，确认仅该线路暂停、没有换题且错误不含密钥。

v1.1.0 的 [源码入口](../hud/widget.py) 按需加载 [Tk](../hud/tk_hud.py)，[运行时](../hud/runtime.py) 与 [Qt 浮窗](../hud/hud_qt.py) 可独立加载。正式包仅含 Qt。修改渲染时实际操作折叠、缩放、费用明细、上下文与指纹页。演示模式不启动抽检，也不写抽检配置。验证自动抽检时用隔离目录和模拟请求，覆盖每日首轮（含续聊、跨日、重启和同轮去重）、新对话首轮与随机 20%、自动和手动每批并发 3 次、仅被拒的组换语言补测一次、停止后回收子进程、部分样本与低置信度黄灯、关闭后重启和换号停用。

更新[离线基准](../hud/rate_card.py)时，分别核对[企业美元费率](https://help.openai.com/en/articles/20001415-chatgpt-rate-card-for-enterprise-usd-pricing)和[速度倍率](https://learn.chatgpt.com/docs/pricing.md)，同步日期与使用说明。检查初次离线、已有缓存与未知型号，缺价时应提示待定价。

星图资源 `hud/sky_catalog.json.gz` 随源码提供，正常构建无需下载。仅在重建星表时，将 [HYG v4.1](https://raw.githubusercontent.com/astronexus/HYG-Database/main/hyg/CURRENT/hygdata_v41.csv) 和 [ConstellationLines](https://raw.githubusercontent.com/MarcvdSluys/ConstellationLines/master/ConstellationLines.dat) 分别保存为 `hygdata_v41.csv` 和 `lines.dat`，放入同一临时目录。从根目录执行 `conda run -n codex-usage-astra python -s tools/prepare_sky_catalog.py <临时目录>`。脚本校验输入摘要。更新数据版本时复核双星编号、88 个星座的连线和[署名](THIRD-PARTY.md)。

### 日常回归

[统一入口](../tools/run_tests.py)默认发现 `hud/tests` 下全部单元测试，不安装软件。保留 `python -m unittest discover -s hud/tests -q` 作为等价的原生入口。指定 `--group` 可分组运行，重复指定时同一文件只跑一次。使用 `-v` 查看用例名和跳过原因。

| 分组 | 覆盖范围 |
| --- | --- |
| `ui` | 真实 Qt 三视图、点击和绘制、定位、主题、缩放，另含 Tk 源码兼容 |
| `fingerprint` | 模型面板、轮次、Dubias 与 ModelBank、自动抽检和额度守护 |
| `telemetry` | 账号、索引、日志、时序、费用、上下文、历史与 MCP |
| `runtime` | 采集和读取恢复、进程、会话路由与窗口状态 |
| `update` | 清单验签、版本排序、下载与更新提示所在的 Qt 面板 |

```powershell
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py --group runtime --group telemetry
```

新增测试文件时同步核对分组。共享事件和模拟价格用 [hud_fixtures.py](../hud/tests/hud_fixtures.py)，测试签名和相对版本用 [release_fixtures.py](../hud/tests/release_fixtures.py)。仅替换失效入口或失效断言，先查现用调用方及等价覆盖。固定日志日期、历史客户端参数、旧设置迁移和跨位数排序可保留有意义的历史值。禁止用真实 API 或用户资料补齐离线用例。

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

稳定频道固定为 `zhaotingding/Astra_Take_me_away` 的 Windows x64 公开 GitHub Releases，跟随 GitHub 的 Latest 标记。检查地址为 `https://github.com/zhaotingding/Astra_Take_me_away/releases/latest/download/astra-windows-x64.json`。只接受同仓库、内置公钥签署的更高三段数字版本。安装包路径由本机按版本与文件名拼接。没有公开发布时检查会提示未发布或不可用。

### Beta 内测频道

**自 v1.4.1-beta.2 起，内测只发布增量 EXE 和签名清单。** 完整包可在本地用来生成清单、对照文件和隔离测试，禁止作为内测附件上传。发布前按来源版本核对每一份增量包，有效增量为空时暂停发布。正式版仍提供完整安装包。

从 v1.4.2-beta.3 起，加入内测后优先读取 `update-channel` 分支的 `beta.json`，无法访问或缺少当前版本的增量时再查询最近 30 个 Release。正式版仍先查 Latest，网络故障时改读 `stable.json`。两份静态文件均为同次发布的原始签名清单。内测预发布必须指向 `Beta`，标签格式为 `vX.Y.Z-beta.N`。同一主次补丁号下正式版高于所有内测版，退出内测不自动降级。

**发布及同步入口**　上传并核对草稿附件后，在对应发布提交上运行 `python -s installer/publish_channel.py --publish-draft <草稿数字ID> <版本号>`，版本号不带 v。脚本使用已登录的 GitHub CLI 核对附件、公开草稿、确认标签，再从公开下载地址读取并验签，单独快进 `update-channel` 分支，无需切换工作区。该分支仅含公开清单，不合入主线。

若发布已完成但索引或下载尚未就绪，确认公开版本后用 `python -s installer/publish_channel.py --sync` 补同步。手动从网页发布也需执行此命令。核对两个静态地址的字节、签名及旧版选包，确认 Latest 及 Beta 标签正确。脚本会拒绝版本回退、同版本清单变化和意外文件，不能覆盖新提交。客户端每次复用本地清单都会重新验签，API 限流仅暂停列表请求。

1. 将已验证的体验版代码同步到 `Beta`，核对本地和远程提交一致。推送分支不会触发更新。
2. 在对应提交上用 `conda run -n codex-usage-astra python -s installer/build.py --beta-version 1.4.1-beta.3 --delta-from 1.4.0 --delta-from 1.4.1-beta.1 --delta-from 1.4.1-beta.2` 构建。版本仅为示例。沿用本机发布密钥，输出在 `installer/dist/beta/<版本>/`。正式版版本文件保持不变。
3. 获得发布授权后，在 GitHub 创建目标为 `Beta` 的预发布草稿，在同一步选择新标签。上传 `astra-windows-x64.json` 与 `release.deltas` 对应的各来源增量 EXE。只有签名清单明确标注 `delta_only=true`、`compat_from` 对应已验收的旧版本、标准文件名的 EXE 确认为增量且拒绝新装时，才同时上传这份兼容增量。不得上传完整包或遍历构建目录。说明所需旧版本和旧版界面标签限制。核对标签提交和附件，标为 Pre-release，保留原稳定版 Latest。发布后核对 `target_commitish` 仍为 `Beta`，并逐包下载核验。
4. 隔离验收使用下方双包流程，分别以 `--test-version 1.3.1` 和 `--test-version 1.3.2-beta.1` 构建，再传入相同的 `--old` 和 `--new`。驱动在测试资料目录内点击加入，检查签名和下载，重启后核对内测偏好。测试包不可上传。

v1.4.0、beta.1 和 beta.2 的发现逻辑要求标准 EXE 文件名。beta.3 起，构建器会生成一份采用该名称的兼容增量，只携带各来源变化文件的并集。新版客户端按版本从高到低核对已上传的专用增量、签名、来源和目标。仅有清单和专用增量也可发现，不匹配则跳过，不向纯增量渠道请求完整包。回环测试应同时覆盖旧版兼容升级和新版不提供标准文件名的升级，不能代替公开验证。

## 构建

**Windows 更新检查。** 正式、内测和本地预览包都通过 [build.py](build.py) 的 `freeze` 收集依赖。PyInstaller 优先搜索当前解释器的 `Library/bin`。构建时比对包内 `libcrypto-3-x64.dll`、`libssl-3-x64.dll` 和该目录中对应文件的大小与 SHA-256，再用受限的 PATH 运行 `AstraHUD.exe --check-https`。任一步失败都会中止打包。

自检只在随包运行时创建默认 TLS 上下文和 HTTPS 处理器，不联网，也不启动浮窗。失败时检查 `work/build/AstraHUD/Analysis-00.toc` 中的 DLL 来源，排除 Conda base 混入后重新构建。联网验收需在安装版点击「检查更新」，确认请求完成并返回版本结果。2027-01-02 实测，1.4.3 本地预览包的 Python 3.11.17 扩展与 base 的 OpenSSL 3.0.16 混用时无法加载，正式包使用项目环境的 3.5.10 后检查正常。

**可选 Rust 上下文计数与长日志排序。** 构建时加 `--rust-token`，与 `--rust-launcher` 独立。先按[原生分词说明](../native/README.md#windows-上下文分词)核对原生计数与 tiktoken。检查 `_internal/AstraToken.dll`、`licenses/RustToken.txt` 及原始离线词表。回环升级验证实际加载的编码器及同一 DLL 的事件排序入口，覆盖缺失时间与相同排序键。保留 tiktoken 和 Python 排序回退路径。

**可选 Rust 登录启动器。** 构建命令加 `--rust-launcher` 时，[打包脚本](build.py)单独构建 [AstraLauncher](../native/astra-launcher/src/main.rs)，并按实际应用 ID 绑定启动互斥锁。完整清单含 `AstraLauncher.exe` 和 `licenses/RustLauncher.txt`。不开此选项时保留 Python 启动器。该开关与采集器选择独立。用户入口、后台主进程、回执和 `--shutdown` 仍由 `AstraHUD.exe` 负责。

登录快捷方式和更新后的自动重启使用启动器。增量包即使不含启动器本体，也按目标完整清单选择登录入口。回滚按恢复目录的受保护清单选择旧入口，不能仅凭同名文件存在就启动。独立原型及其模拟 HUD 不随包发布。

Windows 正式、内测和测试构建默认启用 Rust 采集。按[原生采集说明](../native/README.md)准备 Cargo、Rust 1.89 和链接工具。构建失败时先检查工具链。仅在排查兼容性时使用 `--no-rust-capture`。核对安装清单包含 `AstraCaptureRust.exe`、`AstraCapture.exe` 和 `licenses/Rust.txt`，升级测试确认采集状态已连接且后端为 `rust`。

1. 完成[开发环境与验证](#开发环境与验证)。安装 Unicode NSIS 3 并把 `makensis.exe` 放入 PATH 或用 `$env:MAKENSIS` 指定绝对路径。首次构建会下载并校验缺少的 Qt 许可文本。
2. 维护者签名密钥由本机 Windows 当前用户 DPAPI 保护，位置为 `%USERPROFILE%\.astra-publisher\release.dpapi`。不要上传、提交或发送该文件。公钥固化在 [release.py](../hud/release.py)。原发行版必须一直使用相同私钥。更换账户或重装系统前须另行做好可恢复的密钥迁移，仅复制 DPAPI 文件不足以换机。丢失签名能力后，旧客户端不能自动信任新公钥。独立分叉应先改仓库、应用标识与更新频道，再运行 `python installer/publisher.py` 生成自己的本机密钥并替换公钥。
3. 每次发布同步修改 [release.py](../hud/release.py)、[plugin.json](../hud/plugin.json)、[兼容清单](../hud/.codex-plugin/plugin.json) 的版本及 README。运行单测和本地打包。打包脚本校验两个清单与公钥，构建不会联网发布。

```powershell
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py
conda run --no-capture-output -n codex-usage-astra python -s installer/build.py --rust-capture
```

产物位于 `installer/dist/stable/<版本>/`。安装器使用 LZMA 固实压缩。只发布同次构建的签名 JSON、完整 EXE 及 `release.deltas` 列出的全部增量 EXE（如有），勿上传 work、测试版、密钥或资料目录。JSON 内的 Ed25519 签名覆盖版本、仓库、文件名、大小和 SHA-256。当前 EXE 未做 Windows Authenticode 签名。若以后引入代码签名，需在计算最终 EXE 摘要和签署清单前完成。公开分发前复核第三方组件授权、源码提供及告知要求，见[组件说明](THIRD-PARTY.md)。

### 增量包

发布 v1.4.2 时先传 `--delta-from 1.4.0`，再传 `--delta-from 1.4.1` 和各内测来源。v1.4.0 只读单值字段，v1.4.1 已能按版本从列表选包。签名清单须小于 16 KiB。

保留历史构建的 `work/files.tsv` 和更新清单。默认从稳定、内测两频道各取一个低于目标的最新本地版本。发布前可重复指定 `--delta-from` 选择已发布的基线。正式版只收录比完整包小的增量，无基线时只生成完整包。内测无基线时终止构建。首个有效来源同时写入旧客户端读取的 `release.delta`。测试包只在测试目录选基线，使用独立密钥和应用 ID。

旧版更新器继续读原主文件字段。安装助手从原目录复制已验证的未变文件，在停止旧进程前验证完整暂存目录。增量不适用时返回 31，有完整包时客户端只回退一次。切换或注册失败仍走安装事务恢复。

升级定位失败时检查 `%LOCALAPPDATA%\Astra_Take_me_away\last-install.ini` 和当前桌面进程可见的安装登记。可在独立测试目录使用 `--group installer --missing-registration` 模拟丢失位置和版本，验证清单缺失时拒绝修复、恢复清单后原位升级。不要在正式安装上模拟删除登记。

Windows 桌面与 MSIX 进程可能读到不同的版本登记。增量安装以原目录内 AstraHUD.exe 的实际版本核对来源。登记过期时，校验当前用户保护的文件清单及全部旧文件后再修复。使用 `--group installer --stale-registration` 和独立测试目录验证损坏文件会阻止修复，文件恢复后同一份增量包可以原位升级。

## 本地回归

Windows 打包时由 [steam_material.py](../hud/steam_material.py) 为六张仪表材质生成 `_internal/steam-textures.bin`。与原始 JPEG 和 PNG 一并放入安装清单。更新或替换原图后从同一源重新构建，保留压缩原图以便缺失或损坏时回退。隔离升级检查映射数量，界面回归检查各材质的格式、偏移、像素比和渲染结果。

同一次构建还调用 [原气泡绘制函数](../hud/skin_industrial.py)，为高度 8 和 12 的透明纹理各生成 24 帧，输出 `_internal/steam-bubbles.bin`。隔离升级逐帧核对映射图像和实时绘图。文件缺失、长度或摘要不符、使用其他高度时按原算法实时生成。修改气泡样式后须用相同源码重新构建，勿沿用旧纹理文件。

新包加 `--rust-sky` 时保留 `sky_catalog.json.gz`，另生成 `_internal/sky_catalog.bin`、`_internal/AstraSky.dll` 与 `licenses/RustSky.txt`。按[星图对账](../native/README.md#windows-离线星图投影)验证位置、连线和画面。隔离升级时，测试驱动在新包内调用原生投影并与 Python 比较，无需修改用户的全局主题。源码与安装包的星表授权见[组件说明](THIRD-PARTY.md#offline-sky-atlas)。

用同源的两个完整测试包验证启动器切换时，旧包省略 `--rust-launcher`，新包加此参数。按下方模拟升级流程依次跑普通和 `--recovery` 套件。核对登录链接、实际父进程、退出后两份 EXE 均可替换，以及新 HUD 写出回执后注入故障能恢复旧启动器和设置。对照包版本仅供本地测试。

安装专项使用 Windows 测试 ID `Astra_Take_me_away-Test`、独立签名密钥和本机 49261 端口。它会创建测试注册项和快捷方式，同一用户只运行一个实例。先确认无旧测试安装。每次指定尚不存在的 `--root`，普通套件不会触发这些操作。验收成功后统一入口卸载本次测试应用，检查注册项、快捷方式和偏好保留。失败时保留现场，不直接删除注册表或资料。正式包不包含 [Qt 测试驱动](test_driver.py)。

**真实历史升级**　低版用对应 Git 标签的独立源码快照和该版依赖、Dubias 补丁构建，高版用当前源码构建。两个版本在同一 Windows 用户下使用同一测试密钥和同一个绝对路径 `ASTRA_TEST_DIST`。默认目标取 [release.VERSION](../hud/release.py)，来源取当前历史中比目标低的最高稳定标签，可用 `--old`、`--new` 明确指定。旧标签没有测试驱动或安装协议不兼容时需另行验证，不得将同源码改号记作历史升级。

下面从当前仓库根目录运行。先将 `$oldRoot` 设为已准备好依赖的历史源码目录。构建脚本仅在 `--test-version` 下使用测试标识与测试更新源。

```powershell
$run = Join-Path (Get-Location).Path ("installer/dist/verify-" + [guid]::NewGuid().ToString('N'))
$env:ASTRA_TEST_DIST = Join-Path $run 'packages'
$old = (Select-String -Path (Join-Path $oldRoot 'hud/release.py') -Pattern "^VERSION = '(.+)'").Matches[0].Groups[1].Value
$new = (Select-String -Path 'hud/release.py' -Pattern "^VERSION = '(.+)'").Matches[0].Groups[1].Value
conda run --no-capture-output -n codex-usage-astra python -s "$oldRoot/installer/build.py" --test-version $old
conda run --no-capture-output -n codex-usage-astra python -s installer/build.py --test-version $new --rust-capture
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py --group installer --root "$run/upgrade" --old $old --new $new
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py --group installer --root "$run/recovery" --old $old --new $new --recovery
```

**模拟下一版**　用当前源码和上述 `$new` 测试包，另构建一个更高的测试版本。以 `--old $new` 和 `--new <模拟版本>` 运行，使用另一空目录。不要改动正式版本号、标签或发布清单。以 1.3.0 或更高版本为起点时，用 `--delta-from` 指定该起点，检查成功轮次只传增量。再用新隔离目录加 `--missing-base` 复测缺件时先增量后完整包。安装专项串行执行。

2026-12-26 在 Windows x64 用 v1.2.8 标签源码和 v1.2.9 开发版测试包完成升级和故障恢复，另用 v1.2.9 同源码模拟 1.2.10。覆盖错误签名、下载失败、错误摘要、组件、原位重启、锁定与回滚、卸载保留设置。结果仅适用于本机回环源。

## 获准后发布正式版

在与远程 main 一致的发布提交上，草稿附件校验后执行 `python -s installer/publish_channel.py --publish-draft <草稿数字ID> 1.4.2`。核对 Latest 和 `update-channel` 双频道；若已公开但同步失败，执行 `python -s installer/publish_channel.py --sync`，不要重复发布。

在准备好公开源代码、核实提交历史和发布权限后，从对应版本提交创建 Release 草稿。例如 v1.0.0 使用标签 `v1.0.0`，上传 `Astra_Take_me_away-1.0.0-windows-x64.exe` 和 `astra-windows-x64.json`。逐项校验清单与其列出的完整包、增量包，发布为正式版本并设为 Latest。标签应指向 PR Squash 落地后的主线提交。后续版本沿用相同 JSON 名称，EXE 名称和标签换成新版本号。已发布的标签和附件保持不变。发布后在旧版上实测公开链接、版本提示、更新重启与资料保留。v1.2.1 起测试所有浮窗视图的蓝色下载箭头，核对定时检查、失败重试与 × 收起。

下载或校验失败时可以在版本窗口重试。安装未完成时先检查占用、磁盘及安装目录。若程序已退出，优先重新启动原程序，必要时用可信安装包手动恢复。勿通过清空资料目录解决安装问题。

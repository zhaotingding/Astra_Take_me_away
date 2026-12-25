# Astra Take Me Away · macOS 开发交接

**反重力（Antigravity）负责 macOS，Codex 负责 Windows。** 两端共用一套统计逻辑和 Qt 界面。先让 Mac 用户能打开完整浮窗、手动选择本地会话并看到真实统计，再接入自动跟随。Windows 版继续独立迭代。

[仓库](https://github.com/zhaotingding/Astra_Take_me_away) · [交接基线 d52350e](https://github.com/zhaotingding/Astra_Take_me_away/tree/d52350ea0aac198f1dd675b48d8479a2f078cb72) · [使用说明](../使用说明.md) · [现有四种视图](images/astra-views-v1.2.4.webp)

基线已快进对齐至 Windows `v1.2.6`（`73467f7`），已含中文、英文和跟随系统。**两端功能对齐，版本号独立演进：Windows 当前为 `1.2.6`，macOS 自 `0.1.0` 起算。** 2026-12-25 已在独立工作树（`macos` 分支）完成跨平台解耦、原生 Swift 采集器、可信 CLI 定位、打包更新链路，并在 GitHub Apple Silicon 云端真机（`Apple M1 (Virtual)` `arm64`、macOS `26.7.3` `25G342`、Python `3.11.9`、PySide6 `6.12.1` `QPA=cocoa`、Node `v24.11.1`）通过全部 476 项单测、`AstraCaptureMac` WindowServer 实连握手、独立面板 A → B → A 防串会话与四视图/中英设置框 Cocoa 渲染截图，以及 `0.0.9 → 0.1.0` 双包 `.dmg`（约 `118 MB`，含 `codesign --verify --deep --strict`、单实例复用、签名/断网/SHA-256 拦截与原位升级保留配置）回环验收；**仍待在安装有 macOS Codex Desktop 的本地 Mac 上完成交互式辅助功能（TCC）开关切换与真实客户端 AX 树输入栏锚点实测**。

## 先做这三件事

1. **确认工作区。** 读[协作规范](../AGENTS.md)、[项目维护说明](../.agents/skills/astra-hud-maintenance/SKILL.md)和[开发手册](../installer/RELEASE.md#开发环境与验证)。记录当前分支、提交和未提交改动。若已超出交接基线，保留后续提交。两边并行时避免在同一工作目录切分支或改同一文件。
2. **在 Mac 上跑通 Qt 演示。** 优先验证一台 Apple Silicon Mac。记录芯片、macOS、Codex Desktop、Python 和 Qt 版本。先检查下方命令遇到的第一个平台依赖，再按实际报错修复。演示能打开只说明界面链路可运行。
3. **交付第一个可试用的本地版本。** 无需先开辅助功能，启动后有可见的设置和独立面板入口。用户手动选中会话 A，看到对应统计，再选 B，A 的异步结果不能覆盖 B。没有本地日志时给出原因和重新选择入口。首轮验证禁用模型请求、额度守护和在线升级。

### 起步命令

在仓库根目录执行。Windows 侧继续使用原有 [Conda 环境](../environment.yml)。Mac 侧先检查依赖版本是否适用，尤其是 Qt、tiktoken 和打包工具。下面的启动命令供 Mac 端验证，尚未在 Mac 执行。

```sh
git status -sb
git rev-parse HEAD
git log -1 --oneline
uname -m
sw_vers
# 已安装 Conda 时，首次创建独立开发环境
conda env create -n astra-mac -f environment.yml
conda activate astra-mac
bash tools/prepare-dubias.sh
python tools/prepare-context.py
python -c "import sys, platform, PySide6; print(sys.executable, platform.machine(), PySide6.__version__)"
python hud/widget.py --backend qt --demo --home .data/mac-demo-home --data .data/mac-demo-ui
# 无需先开辅助功能的真实目录独立面板启动
python hud/widget.py --backend qt --standalone
```

演示使用隔离目录。真实日志入口由 [meter.py](../hud/meter.py) 的 `default_home()` 读取 `CODEX_HOME`，未指定时为 `~/.codex`。从 Finder 启动也要核对实际路径。正式应用把可写配置、索引和缓存放在用户目录，建议使用 `~/Library/Application Support/Astra_Take_me_away/`，不要写入应用包。保留现有 `ui-settings.json` 字段和用户自定义文案。

## 分工与共享接口

| 范围 | 负责方与改动边界 |
| --- | --- |
| Windows | Codex 维护 [C# 采集器](../hud/AstraCapture.cs)、PowerShell 源码采集、Win32 窗口行为、MSIX 定位、[NSIS 安装](../installer/windows/setup.nsi)及 Windows 更新。 |
| macOS | 反重力实现应用入口、原生窗口采集、辅助功能授权、登录启动、单实例、CLI 定位、打包和更新。优先用少量平台专用模块，不复制整个 HUD。 |
| 共用部分 | 两边复用 Qt、路由、统计、抽检、偏好及语言词表。修改共享文件前先同步文件名和接口变化，提交中分开平台实现与共享改动。新增界面文字同时补中英文。 |

按个人分支协作。并行开发前先协调谁在使用哪个工作目录和分支。避免两个代理同时提交到 `zhaoting.ding`。提交前检查暂存区，通常经 PR 合入 `main`。本交接不授权推送、发布、改 GitHub 设置或执行消耗额度的抽检。

## 最容易卡住的地方

**先排查三个启动阻点。** `desktop.py` 在模块导入时就读取 `os.environ['LOCALAPPDATA']`，缺失时尚未进入 `main()` 就会失败。绕开它之后，普通 Qt 启动仍需显式显示面板。接入 Mac 采集器时，`capture_loop()` 还直接传入了 Windows 专属的 `subprocess.CREATE_NO_WINDOW`。分别验证导入、显示和子进程启动，不要靠设置假的 Windows 环境变量解决。

| 优先级 | 现有源码与行为 | macOS 端怎么处理 |
| --- | --- | --- |
| 1 | [widget.py](../hud/widget.py) 是源码入口。[hud_qt.py](../hud/hud_qt.py) 的 `QtHUDWindow` 先调用 `hide()`，演示分支主动显示。正式入口 [desktop.py](../hud/desktop.py) 依赖 Windows。 | 独立面板要有自己的显示、关闭和重新打开路径。用实际目录加载数据，不能一直停在演示模式。检查所有入口能否正常退出，重复打开应唤起已有实例。 |
| 2 | [runtime.py](../hud/runtime.py) 的 `start_background_services()` 仅在 `os.name == 'nt'` 时启动采集线程。非 Windows 的 `lock_instance()` 直接返回成功。[routing.py](../hud/routing.py) 的 IPC 读取依赖 Windows 命名管道。 | 单独处理 Mac 单实例和采集启动。初版可用会话选择器与 `bind(ident, manual=True)`，明确显示手动绑定。没有可信 IPC 时保留断开状态。不要为了显示浮窗伪造前台窗口。 |
| 3 | [catalog.py](../hud/catalog.py) 读取 `state_*.sqlite`、`session_index.jsonl` 和本地 rollout。[telemetry.py](../hud/telemetry.py) 解析数据，[hud_model.py](../hud/hud_model.py) 组织显示。 | 在真机核对现有数据结构和路径。保留目录快速加载、后台补分类、切换时旧任务失效。SSH 对话若没有本地记录，明确提示不可用，不借用最近会话。 |
| 4 | [native_window.py](../hud/native_window.py)、[transparent.py](../hud/transparent.py)、[skins.py](../hud/skins.py) 涉及窗口层级、遮挡、取色及主题。 | 初版优先保证不抢焦点、可拖拽、缩放、跟随系统主题和可恢复。取色不可用时采用主题色。检查字体回退、Retina、多屏负坐标、全屏和 Spaces。 |
| 5 | [local_io.py](../hud/local_io.py) 的 `desktop_codex()` 搜索 Windows 安装目录。[dubias_local.py](../hud/dubias_local.py) 用 `node.exe` 和 `CREATE_NO_WINDOW`。 | 从实际安装的 Mac 客户端核对可信 CLI 来源和架构，不假定固定路径，不随意执行 PATH 中同名文件。适配子进程环境、超时、停止及子进程回收。CLI 不可用仍可查看本地统计。 |

共用界面见 [绘制](../hud/qt_painters.py)、[对话框](../hud/qt_dialogs.py)、[指纹面板](../hud/astra_panel.py)和[语言词表](../hud/ui_language.py)。四种模式为 `expanded` 完整面板、`compact` 精简卡、`floating` 胶囊、`auto` 输入栏统计条。默认展开、位置解锁。× 收起且保留恢复入口，右键彻底退出。切窗和重启保留用户的手动选择。

## 自动跟随的接口与验证

建议先做一个小型原生验证，确认 [前台应用](https://developer.apple.com/documentation/appkit/nsworkspace/frontmostapplication)、窗口边界、当前对话标题和输入栏控件各能读到什么。可用 Swift 或 PyObjC。仅知道前台进程无法区分同一应用的多个窗口。需要[辅助功能授权](https://support.apple.com/guide/mac-help/allow-accessibility-apps-to-access-your-mac-mh43185/mac)时，说明用途、提供系统设置和重试入口。拒绝或撤销权限时仍可手动选会话。

沿用现有 `capture_loop() → _post_route_event('frames', value) → pump_queue() → accept_frames() → _route_frame()`。若采用独立采集进程，遵循以下现有协议。

- 子进程先向标准输出写一行 UTF-8 JSON 并刷新。主进程收到有效帧后，向标准输入回一行 `basic` 或 `deep`，可附加 ` composer`。两边都等着先读会卡住。标准输入关闭或宿主退出时结束采集。
- 以下是合成的前台窗口示例。沿用字段名 `hwnd`，Mac 端提供窗口生命周期内稳定且可区分同进程多窗口的整数标识。前台标识必须属于同一套编号。时间戳 `at` 为 Unix 毫秒。
- 输入给 Qt 的 Mac 帧使用一致的逻辑坐标。`work` 和控件 `bounds` 为左、上、右、下，窗口自身为 x、y、宽、高。当前 `_qt_host_frame` 的 Windows 换算不会自动应用于 Mac。

```json
{
  "at": 1800000000000, "foreground_hwnd": 41, "foreground_pid": 3001,
  "targets": 1, "minimized": 0, "failures": [],
  "frames": [{
    "hwnd": 41, "pid": 3001, "is_codex": true, "lightweight": false,
    "title": "Codex", "document_title": "Demo A", "headers": ["Demo A"],
    "header_keys": [], "text": "", "work": [0, 25, 1440, 900],
    "x": 60, "y": 60, "width": 1200, "height": 760,
    "composer_controls": [
      {"role": "permission", "bounds": [280, 730, 390, 758]},
      {"role": "model", "bounds": [830, 730, 980, 758]}
    ]
  }]
}
```

**示例预期结果**　传入断开的 IPC 和唯一名为 `Demo A` 的会话时，`resolve_thread()` 返回该会话 ID。增加第二个同名会话或传入空列表时，返回的 ID 应为 `None`。缺少可信标识时提示手选，禁止按最近修改时间猜测。

上述两项控件经 [free_composer_slot()](../hud/composer.py) 计算得到 `(390, 730, 830, 758)`，去掉任一锚点应返回 `None`。控件只在确认存在时上报。缺锚点、空间不足或无法确认遮挡时回到独立视图，避免压住输入框。不要在日志、诊断或测试产物中记录真实聊天正文、凭据或原始采集帧。

断开采集后清理旧会话显示并退避重试。当前 `accept_frames()` 会把无可用帧的采集错误归入 `uia`，`capture_command()` 只识别两种 Windows 后端。增加 Mac 后端时一并适配 [设置页](../hud/update_panel.py) 的诊断，区分无窗口、最小化、权限不足和进程故障，避免出现 PowerShell 或 Windows 权限提示。

## 抽检、打包与更新

- **抽检和守护**　沿用 [auto_probe.py](../hud/auto_probe.py) 和 [accounts.py](../hud/accounts.py)。验证用隔离配置、假 CLI 和模拟服务，关闭自动抽检和额度守护。正式功能保持服务商与档位校验、三路并发、仅被拒组换语言补一次、同轮去重和账号切换保护。守护仅用本机订阅。不能因为 Mac 适配失败而切换到另一条付费线路。
- **离线资源**　Windows 用 [prepare-dubias.ps1](../tools/prepare-dubias.ps1)，macOS 用 [prepare-dubias.sh](../tools/prepare-dubias.sh) 应用 [本地补丁](../dubias/lmfpd-codex.patch) 并放入 `dubias/node`，只跑 `npm ci` 会漏掉补丁。核对 Mac Node 可执行文件、[ModelBank 浏览器调用](../dubias/modelbank.cjs)、[编码词表](../tools/prepare-context.py)及[第三方声明](../installer/THIRD-PARTY.md)。安装后用户无需自行配置 Python 或 Node。
- **构建**　沿用 [Windows 构建脚本](../installer/build.py) 的资源清单，Mac 构建由 [build_macos.py](../installer/build_macos.py) 编译 [macos_capture.swift](../hud/macos_capture.swift) 为 `AstraCaptureMac`、封装 `.app` 与 `.dmg` 并签署清单。可先触发 [macOS 构建校验工作流](../.github/workflows/macos-build-check.yml) 在 GitHub `macos-latest`（Apple Silicon `arm64`）runner 验证构建与单测，真机再验权限和窗口。对外分发前核对 [Apple 签名与公证](https://developer.apple.com/macos/distribution/)，不把证书或私钥放入仓库。
- **更新**　[release.py](../hud/release.py) 按平台分离版本（Windows `1.2.6`、macOS `0.1.0`）：Windows 保持 `releases/latest/download/astra-windows-x64.json` 和 EXE 不变；macOS 使用独立滚动标签 `releases/download/macos-latest/astra-macos-{arm64,x64}.json` 与版本标签 `macos-v{版本}` 下的 DMG，避免抢占 GitHub 全仓唯一的 `Latest` 标记。[macos_updater.py](../hud/macos_updater.py) 先只读挂载并暂存新 `.app`，校验通过后才通知旧实例退出并支持失败自动回滚。正式交付前在真机验证签名、文件名、大小、SHA-256、拒绝跨平台包、更新失败恢复及升级保留配置。开发预览不要覆盖稳定版清单。

## 每阶段交付给维护者的证据

| 阶段 | 最少要演示的结果 |
| --- | --- |
| 首个可用面板 | 真机冷启动可见，手动切换 A → B → A，标题、速度、上下文和费用不串会话。无日志有说明。退出重开后中英文、视图和自定义项保留。 |
| 窗口跟随 | 拒绝授权 → 手动模式 → 授权后重试 → 自动跟随。双窗口同名不误绑，最小化隐藏，重开 Codex 自动连接。切应用不挡其他窗口，输入框不丢焦点。 |
| 功能对齐 | 四种视图、深浅主题、5 小时与 7 天额度、Dubias 与 ModelBank、额度守护在隔离数据下验证。分别标注哪些是真机结果，哪些是模拟。 |
| 安装与升级 | 干净 Mac 安装后可用，重复启动只有一份实例，登录启动可控，四视图收到更新提示，升级失败可恢复。提交安装包大小、校验值和已知限制。 |

Mac 侧先跑 `python -m unittest discover -s hud/tests -p 'test_routing.py' -v`。再按改动覆盖 [采集恢复](../hud/tests/test_capture_recovery.py)、[输入栏](../hud/tests/test_composer.py)、[界面交互](../hud/tests/test_hud_interaction.py) 和 [更新](../hud/tests/test_updates.py)。共享代码变更由 Windows 侧按开发手册跑完整回归。记录平台专属失败，不能把构建成功当成实机验收。

**首次回传**请附基线提交、Mac 环境、启动命令、独立面板截图、A/B 切换结果、辅助功能实际能读到的字段名，以及需要 Windows 侧配合的共享文件清单。没有 Mac 真机时，先交付已验证部分和待测项，不承诺自动跟随已可用。

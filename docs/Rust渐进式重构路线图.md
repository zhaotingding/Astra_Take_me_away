# Astra Windows 版 · Rust 渐进式重构路线图

**交接入口**　[Antigravity 接手 Astra 后端与 Rust 内存优化](Antigravity接手Astra后端与Rust内存优化.md)。Antigravity 已推进至 6I（`198738f`），本机四进程整组专用工作集在前台常驻与多长会话切换下稳定低于 `80,000,000` 字节。

**2027-01-02 · 整组 80 MB 阶段完成**　在 5A～6G 基础上，6H（`5be0271`）实现事件暂存块零拷贝及时释放、64 位上下文去重键、目录路径宽字符剥离与收起态扩展画布释放；6I（`198738f`）在 `AstraToken.dll` 新增 `VirtualAlloc` 原生单遍日志提纯与延迟上下文分词计数，并恢复 `TurnClock` 快速负等级压缩。查明守护 CLI 第 20 分钟约 3.8 MB 回落源于 `sqlx` SQLite 连接池由 8 线程空闲回收至 3 线程。本机 600 次高频 P50 `75.010 MB`（600/600 `< 80 MB`），回落前 180 次常驻 P50 `75.440 MB`、峰值 `77.472 MB`（180/180 `< 80 MB`），三段长会话驻留切回峰值 `79.688 MB`（35/35 `< 80 MB`）。以 [6I 本机清单及实测](Rust后端性能优化交接.md) 为迈向 30 MB 长期目标的下一基线。

**2027-01-01 后端进展**　4A 至 4P 已更新本机，含原生分词、计时与计价明细优化、静态背景与材质缓存、目录与候选查询优化、Rust 星图投影、全屏缓冲释放、仪表短标签和等待动画排版、预解码材质、长日志分块、按需加载设置控件、去掉 Rust 采集器的隐藏控制台以及前端 `6844308`。整组专用工作集目标低于 100 MB。后续构建显式加 `--rust-launcher --rust-token --rust-sky`。详见[后端交接与实测](Rust后端性能优化交接.md)。

**2026-12-30 历史快照**　｜　正式基线 `v1.4.1`（`6333451`）　｜　公开内测 `v1.4.2-beta.5`（`7907b2e`）　｜　开发快照 `530d778`

窗口采集器 `astra-capture`、登录启动器 `astra-launcher`、上下文分词库 `astra-token` 使用独立 Cargo 工作区。上下文保留 tiktoken 回退。优化窗口采集时建议先拆测深度采集。若目标是解决全局主题卡顿，直接从「全局场景」开始。每次可以只交付一项测量、一个模块或一条回退路径。

## 下次从哪里开始

| 观察到的现象 | 先做哪一小步 | 用什么判断值不值得继续 |
|---|---|---|
| 长对话中打字、切换对话卡顿 | 分开测正文扫描、输入栏定位、回复进度 | 比较各项耗时和调用次数，找出总耗时最大的查询 |
| 项目会话多，自动跟随慢 | 用同一批合成会话比较冷启动、热匹配、单文件追加 | 记录首次确认耗时、界面线程耗时和重读文件数 |
| 只有打开星空或海洋才卡 | 对比关闭全局、静态背景、开启动效三种状态 | 区分场景绘制、跨进程取色和桌面合成的开销 |
| 插件运行越久内存越高 | 分开观察主程序和采集器，逐项开启日志、分词、主题 | 比较各进程专用内存峰值和切回空闲后的保留量 |
| 速度、费用数字异常 | 固定日志回放，先确定旧口径与正确结果 | 将算法纠错与 Rust 移植分开提交，避免把统计变化误认为加速 |

### 建议的第一轮：拆测深度采集

- [ ] 使用同一窗口、同一长对话、相同缩放和前台状态，先记录当前提交、安装包版本和实际采集后端。
- [ ] 分别测 `basic`、`basic composer`、`deep`、`deep composer`、`deep composer progress`。单独记录首帧，热采集建议每组至少 30 次，报告中位数和 P95。
- [ ] 首先核对窗口、文档、控件、正文和回复进度等**该模式应返回的字段**。记录数量和差异，不保存原始窗口文本。若文档标题为空、Codex 或 ChatGPT，基本模式也可能读取正文，需单列。
- [ ] 比较相邻模式的增量开销，必要时在 Rust 内分别计时。同步记录真实使用期间各模式的调用次数。优先处理耗时高且调用频繁的路径。
- [ ] 先把结果写入文末记录。若瓶颈在渲染或系统 UIA 服务，转向对应任务，不为迁移而扩大改动。

## 当前实现与边界

[Cargo 工作区](../native/Cargo.toml) 只有一个成员。打开 [原生采集开发说明](../native/README.md) 可查看工具链、通信协议和回退条件。

**与原 v2.0 六阶段方案的对应关系**　此前先优化 C#、Python 和 Qt，再接入 Rust 采集器。这两轮工作仅覆盖原方案第 3 阶段的采集部分。第 3 阶段的原生窗口宿主、第 1 阶段的数据与计费、第 2 阶段的指纹引擎，以及第 4 至 6 阶段的渲染、副窗口和更新器，均未完成 Rust 迁移。后续记录优先写模块名和提交号，避免单用阶段编号。

```text
Codex 窗口
  └─ Windows 窗口事件、UI Automation（UIA）
       └─ AstraCaptureRust.exe（异常时切回同包 AstraCapture.exe）
            └─ 标准输出逐行 JSON → Python 运行时 → 会话确认与浮窗布局

本地会话目录、SQLite、JSONL / Zstd
  └─ Python 读取与统计 → Token 速率、上下文、额度、费用
                           └─ PySide6 / Qt 浮窗和全局场景
```

| 状态 | 已落地的能力 | 代码入口与约束 |
|---|---|---|
| 已迁移 | 前台切换、最小化、恢复、位置与标题变化唤醒，合并重复通知 | [capture.rs](../native/astra-capture/src/capture.rs) 的 `hooks`、`changed`、`cooldown`。仍保留无事件时的复核，按状态约 650、1100 或 1500 ms |
| 已迁移 | 枚举窗口、核对进程与安装路径、读取窗口尺寸和显示器工作区 | [desktop.rs](../native/astra-capture/src/desktop.rs) 与 [capture.rs](../native/astra-capture/src/capture.rs)。路径验证结果有有效期，不能永久信任 PID |
| 已迁移 | 按窗口复用文档、输入栏控件组和回复容器，按需采集可见文字及生成进度 | [uia.rs](../native/astra-capture/src/uia.rs) 的 `document`、`composer`、`content`、`progress`。控件最长复用 60 秒；输入栏重新查找有 500 ms 冷却 |
| 部分迁移 | Rust 输出窗口事实，Python 决定是否绑定对话、把统计条放在哪里 | [runtime.py](../hud/runtime.py) 的 `_capture_mode` 和 `_route_frame`、[routing.py](../hud/routing.py)、[composer.py](../hud/composer.py)、[message_match.py](../hud/message_match.py) |
| 已优化，仍用原实现 | 后台取色、星图与海洋缓存、局部动效、测速校准、项目消息索引 | [取色](../hud/transparent.py)、[场景缓存](../hud/global_view.py)、[测速](../hud/turn_stats.py)、[项目匹配](../hud/message_match.py)。这些改进单独评估 |

**运行时确认。** 源码的 [版本配置](../hud/release.py) 默认关闭 Rust 采集。自 v1.4.2 正式版起，[构建脚本](../installer/build.py) 默认启用 `--rust-capture`，仅兼容性排查时显式关闭。仅凭版本号、文件存在或进程名，无法判断当前是否发生过回退。Windows 安装版可在 PowerShell 执行以下只读检查。

```powershell
$instance = Get-Content "$env:LOCALAPPDATA/Astra_Take_me_away/instance.json" -Raw -Encoding utf8 | ConvertFrom-Json
$status = Get-Content (Join-Path $instance.data 'widget-status.json') -Raw -Encoding utf8 | ConvertFrom-Json
$instance | Format-List version, pid, exe
$status | Format-List pid, updated_at, ui_backend
$status.capture_diagnostic | Format-List state, backend, targets, last_failure
Get-CimInstance Win32_Process -Filter "ParentProcessId = $($instance.pid)" |
    Where-Object { $_.Name -in 'AstraCaptureRust.exe', 'AstraCapture.exe' } |
    Format-List Name, ProcessId, ParentProcessId, ExecutablePath
```

核对两个 PID 一致、心跳新鲜、父子进程路径正确。后端 `rust` 表示 Rust 正在采集，`bundled` 表示当前使用随包 C#。如已回退，先查失败类型，再决定是否纳入性能对比。

## 历史性能基线

2026-12-30 在同一台 Windows 机器、同一个活动 Codex 窗口下测量。三组分别是原 C#（`e7e3b3d`，采集源码与正式版相同）、优化 C#（`3119530`）和 Rust（`5cc9e8a`）。每种模式先读首帧，再采 7 次。下表为发出请求后读取并解析 JSON 的耗时中位数，不含冷启动和轮询等待。

| 模式 | 原 C# | 优化 C# | Rust | 相对原 C# 耗时降幅 | 相对优化 C# 耗时降幅 |
|---|---:|---:|---:|---:|---:|
| 基本窗口 | 22.45 ms | 5.91 ms | 1.83 ms | 91.8% | 69.0% |
| 窗口与输入栏 | 140.63 ms | 115.40 ms | 5.23 ms | 96.3% | 95.5% |
| 正文、输入栏与回复进度 | 401.10 ms | 348.96 ms | 230.65 ms | 42.5% | 33.9% |

另一组约 15 秒的并行观察中，C# 与 Rust 分别采集 19、22 帧，采集进程工作集为 53.57、17.40 MiB，专用内存为 30.07、2.88 MiB。两者帧数不同，不能据此推算整机 CPU 或帧率提升。**230.65 ms 是三项组合耗时**，尚未分离正文扫描本身的成本。测量不含 Codex 内部 UIA 服务、Qt 绘制或 GPU 合成。

本机原始记录位于仓库内被忽略的 `installer/dist/native-capture-local/`，包括 `active-verification.json`、`process-comparison.json` 和 `performance.md`。其他机器可按上面的步骤重测。Rust 会主动上报，计时前要排除管道中已经排队的旧帧。历史数字只作参考，后续比较应重测同一环境下的改动前版本。

## 可分批推进的任务

以下是候选任务，不是已经实现的功能。方框表示该项是否已完成实现和验证，发布状态单独记在迭代记录里。根据现象选一项即可，不要求按表格顺序迁移。

### 窗口采集与会话跟随

- [ ] **拆测并缩小深度查询范围**　按第一轮方案定位开销。优先验证能否减少 [UIA 正文查询](../native/astra-capture/src/uia.rs) 的遍历范围。用长对话、滚动、同名切窗、按钮增减和多窗口测试；看不到可靠正文时保留原查询路径，不能靠截短文本制造虚假的唯一匹配。
- [ ] **项目消息索引**　从 [VisibleMatch](../hud/message_match.py) 的日志尾部提取和行匹配入手，先保留 Python 的最终绑定判断。比较 160、161、500 个候选会话，验证首次收敛、单文件追加、同名目录、错误归属和冲突拒绝。先对照 [匹配测试](../hud/tests/test_message_match.py)，再比较耗时与内存。
- [ ] **窗口状态和输入栏布局**　仅在测得 Python 布局开销显著时迁移 [空位计算](../hud/composer.py)。核对混合 DPI、多屏负坐标、输入栏新增按钮、最小化恢复和点击收起后重新归位。缓存失效时重新定位，保留现有 [采集回退测试](../hud/tests/test_capture_recovery.py)。

### 全局主题与取色

- [ ] **批量取色**　从 [桌面取色](../hud/transparent.py) 的 `sample` 开始。先比较稀疏逐点读取和局部批量读取，再决定是否接入 Rust。检查窗口遮挡、跨屏、背景校色、切换主题时丢弃迟到结果。保留 [星空与海洋校色测试](../hud/tests/test_global_view.py)，记录每次耗时与每分钟调用次数。
- [ ] **全局场景**　先在一款主题里试验一层绘制，同一分辨率下比较静态、动画、拖动缩放的帧时间和 CPU/GPU 占用。候选方案为 Direct2D 与 DirectComposition。以 [星空](../hud/global_cosmos.py) 和 [海洋](../hud/global_ocean.py) 为视觉基准，核对星位、海浪、粒子、输入穿透和焦点。试验失败时保留 Qt 绘制。
- [ ] **浮窗与副窗口**　完成场景验证后再决定是否替换 [Qt 宿主](../hud/hud_qt.py) 和 [浮窗绘制](../hud/qt_painters.py)。完整面板、胶囊和输入栏分别验收；透明模式覆盖 10 款皮肤与两种全局主题，核对点击、拖动、缩放和文字对比度。保留用户显式取消透明的偏好。

### 数据、统计与计费

- [ ] **日志读取**　先实现离线读取器，只输出可对账的事件摘要。对照 [目录索引](../hud/catalog.py) 和 [SessionTelemetry](../hud/telemetry.py)，覆盖 JSONL、Zstd、分段、重复上报、文件替换、末尾半行和中断。不得重复累计用量或跨会话取数。
- [ ] **测速**　用同一份事件序列对照 [TurnClock](../hud/turn_stats.py) 和 [测速测试](../hud/tests/test_turn_stats.py)。逐轮核对输出量、首包、工具等待并集、计时边界、估算方式及最终显示。长首包、集中写入、并行工具和缺测轮必须单列，不能通过人为限速通过测试。
- [ ] **上下文与分词**　先拆测 [上下文分类](../hud/context_mix.py) 的日志处理、分词和缓存。对照 [现有测试](../hud/tests/test_context_mix.py)，检查压缩前后、媒体、工具调用、隐藏模块与重复读取。输出计数一致后再比较峰值内存。
- [ ] **费用与额度**　将 [费用估算](../hud/costs.py)、[定价](../hud/pricing.py) 和 [账户额度](../hud/accounts.py) 分开迁移。固定价格快照与时间，核对缓存输入、套餐倍率、费用舍入、未知价格、跨日重置及换号隔离。

### 指纹与交付

- [ ] **离线指纹计分**　先对照 [现有计分入口](../hud/score.py) 和 [算法测试](../hud/tests/test_algorithm.py)，使用固定合成样本核对候选顺序、未舍入得分和临界判定。若仅迁移计分，不改变题目、代理、重试或自动抽检策略。
- [ ] **抽检调度**　对照 [自动抽检](../hud/auto_probe.py) 和 [本地执行](../hud/dubias_local.py)，用模拟 CLI 与本机回环服务验证去重、超时、取消、账号切换和全关状态。真实付费抽测另行授权。
- [ ] **安装与更新**　出现新运行库或进程时，核对 [构建脚本](../installer/build.py)、[更新器](../hud/updates.py) 和 [安装事务](../installer/windows/InstallTransaction.cs)。验证增量包复用、签名、错误摘要、配置保留和失败回滚。测试包与公开包分开，内测只发增量和签名清单。

## 每次迭代怎么验收

1. **固定边界**　记录当前提交、实际后端、复现场景和一个主要指标。新模块优先用同一批输入离线比较，避免新旧实现同时执行计费、发请求或写配置。
2. **先验正确性**　原实现与新实现逐项对账。明确要修正的旧错误单列预期，其余差异先查原因。界面任务要实际打开、操作并检查视觉结果。
3. **再验收益**　同机同场景复测，记录样本数、冷启动、热路径、主程序和子进程的资源变化。只改善微基准时，不宣称整机变快。结果不稳定时保留原默认路径。
4. **记录退路和交付状态**　注明如何切回已验证实现，区分源码通过、本机已安装、内测已发布、正式版已发布。遵循[项目协作规范](../AGENTS.md)和[发布手册](../installer/RELEASE.md)，按维护者指示推进各阶段。

### 常用验证命令

在仓库根目录运行。环境要求见 [Rust 工具链说明](../native/README.md) 和 [Python 开发手册](../installer/RELEASE.md#开发环境与验证)。按本次改动选择命令。

```powershell
# 确认当前分支和本轮范围
git status -sb
git log -1 --oneline
git diff --stat v1.4.1 HEAD -- native

# Rust 采集器
cargo fmt --all --manifest-path native/Cargo.toml --check
cargo test --release --locked --manifest-path native/Cargo.toml
cargo build --release --locked --manifest-path native/Cargo.toml

# 日常分组示例。另有 ui、fingerprint、update
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py --group runtime --group telemetry

# 完整回归，不包含安装、升级和回滚专项
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py
```

[统一测试入口](../tools/run_tests.py) 的安装专项会创建测试注册项和快捷方式，按[本地回归说明](../installer/RELEASE.md#本地回归)单独执行。源码测试不能代替启用 Rust 的真实安装包验收。

## 迭代记录

| 版本或提交 | 交付内容 | 验证边界 |
|---|---|---|
| `6333451` · v1.4.1 | Windows 正式版基线，随包采集器为 C# | 对照起点 |
| `e7e3b3d`、`3119530` | Qt 场景缓存、后台取色、C# 文档复用 | 保留作分阶段对比 |
| `66f1800`、`5cc9e8a` · v1.4.2-beta.1 | 接入 Rust 采集器，过滤重复事件，区分工作时间与空闲等待 | 首次进入公开内测，已验证 C# 回退 |
| `7907b2e` · v1.4.2-beta.5 至 `530d778` | 继续使用同一套 Rust 采集源码；后续跟随、重启和透明界面等改动在 Python / Qt 侧 | 开发快照与已发布内测的功能有差异，核查时记录提交号 |
| `7b52056` → `6141a51` · 1A、1B | 建立分词基准，去掉常驻 Python 词表，保留 Rust 编码核心。隔离 Qt 浮窗展开后中位数下降 27.93 MB | 770 项通过，尚未安装或验证整组收益 |
| `c24918f` → `5771a18` · 1C | 隐藏且分词空闲 300 秒后释放编码器。隔离 Qt 浮窗模拟收起 360 秒，工作集中位数 102.97 → 66.79 MB | 774 项通过。新文本会产生一次冷加载，未验证安装版整组收益 |
| `788a171` → `659bea1` · 第二阶段原型 | 同一模拟 HUD 下，Python 源码与 Rust 启动器工作集中位数 9.94 → 0.66 MB，回执可读 78.19 → 24.50 ms | [独立对照](../tools/benchmark_launcher.py)及 60 秒恢复测试通过，未改变安装版入口 |
| `ffed02e` → `9c44255` · 2B | 隔离包接入可选 Rust 登录启动器，整组专用工作集 P50 为 94.92 → 79.89 MB | 通过升级、退出、异常恢复、迁移与卸载。已更新本机开发版，未发布 |
| `bd29a79` → `ea13a6a` · 3A | 保留额度长连接，调整单独子进程的 Tokio 工作线程。守护专用工作集 P50 为 22.02 → 17.45 MB | 776 项通过，回环双窗口读数与重置判定一致。主进程长会话内存仍需按场景调查 |
| `aa2dad6` → `d036852` · 4A | 延迟分配时序容器、复用请求索引。追加 3000 轮的内存增量 22.32 → 18.15 MB | 778 项重跑通过，已更新本机 |
| `d036852` → `22f86ab` · 4B | 大日志排序改用紧凑的内存队列。五分段会话加载后增量 82.46 → 11.46 MB | 779 项通过，首次处理耗时增加约 75 ms，已更新本机 |
| `472c5e5` → `b715c58` · 4C | 可选 Rust 普通分词只读表，同一长日志独立进程专用工作集 77.66 → 40.81 MB | 逐 Token 对账通过，原生与回退各 782 项，已更新本机 |
| `3c69acf` → `5be0271` · 6H | 事件暂存零拷贝计数释放、64 位上下文去重键、目录路径宽字符剥离与收起态画布释放。13 对打包双会话切换后 59.33 → 58.10 MB | 839 项测试与四主题 416 帧画面一致 |
| `5be0271` → `198738f` · 6I | `AstraToken.dll` 新增 `VirtualAlloc` 原生单遍日志提纯与延迟上下文分词计数。本机四进程回落前常驻 P50 75.44 MB、多长会话切换峰值 79.69 MB | 840 项 Python + 17 项 Rust 测试、1.4.44 → 1.4.45 隔离升级通过，已更新本机并通过 `< 80,000,000` 字节验收 |

### 下一次复制此模板

```markdown
### YYYY-MM-DD · 任务名称

- 范围与现象：
- 对照提交 → 新提交：
- 实际后端、机器、窗口尺寸、DPI、场景和样本数：
- 改动前 → 改动后（注明单位、中位数、P95 或峰值）：
- 正确性对账、通过的测试及未覆盖项：
- 结论与证据位置：
- 回退方式：
- 交付状态（本地提交 / 本机安装 / 内测 / 正式版）：
- 下次从这里继续：
```

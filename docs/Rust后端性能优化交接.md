# Astra Windows 后端交接 · 整组内存目标 30 MB 以内

2027-01-01 核对，适用于 Windows x64。原对话负责前端，新对话负责后端与 Rust 性能优化。**先测主进程，首个实验选上下文分词的生命周期。** 现有 Rust 窗口采集器只占约 2 MB。30 MB 是整组目标，当前尚未达标。

## 给新对话的开场白

> 接手 Astra Take Me Away 的 Windows 后端性能优化。先读本仓库 AGENTS.md、项目 Skill、这份交接和 Rust 渐进式重构路线图。目标是在保留现有功能、准确性和视觉效果的前提下，将 Astra 整组进程内存降到 30 MB 以内，优先用 Rust 解决实测瓶颈。先核对本地分支和正在运行的安装版，复测整组、主进程、分词器和守护子进程。提出第一项可回退的对照实验、预期收益范围和验收方法，等我确认后再动手。原对话负责界面。不要覆盖另一对话的修改，不要替我重启 Codex、改真实配置、发模型请求或发布版本。

## 从哪个版本接手

| 项目 | 本次核验结果 |
| --- | --- |
| 仓库 | [Astra_Take_me_away](https://github.com/zhaotingding/Astra_Take_me_away)，在仓库根目录执行下文命令 |
| 本地开发、内测 | 本地 `zhaoting.ding`、本地及远端 `Beta`、[v1.4.3-beta.2](https://github.com/zhaotingding/Astra_Take_me_away/releases/tag/v1.4.3-beta.2) 指向 `1b37f8a`。本文档在该代码基线上新增 |
| 远端个人分支 | 当时 `origin/zhaoting.ding` 仍为 `32e9cbe`。从其他电脑接手先核对提交，不能用较旧远端覆盖本机 |
| 正式版 | `main` 为 `7d55b7c`，v1.4.2。内测构建会替换版本号，源码 [release.py](../hud/release.py) 中的正式版本号不能用于识别当前运行版本 |
| 本机 | 安装登记和实际主 PID 一致，主程序 SHA-256 与本机 beta.2 发布构建一致，采集状态为 `rust / connected`。每次重测都要重新核实 |
| 必须保住的近期修复 | [PR #25](https://github.com/zhaotingding/Astra_Take_me_away/pull/25) 的星空、海洋配色子表与恢复逻辑，以及 `b947756` 的同账号与工作区偏好保护、换号暂停、迟到数据隔离 |

先读 [协作约定](../AGENTS.md)、[项目 Skill](../.agents/skills/astra-hud-maintenance/SKILL.md)、[Rust 路线图](Rust渐进式重构路线图.md)、[采集协议](../native/README.md) 和 [构建与验证](../installer/RELEASE.md)。路线图的旧版耗时用于历史对照，本次新基线见下表。

```powershell
git rev-parse --show-toplevel
git remote get-url origin
git status -sb
git worktree list
git log -4 --oneline
git ls-remote origin refs/heads/Beta refs/heads/zhaoting.ding refs/heads/main
git rev-list --left-right --count HEAD...Beta
```

## 本机实测与预算

用户截图显示 289.9 MB。下表取自另外一次现场采样，安装版 beta.2，保存的全局主题为星空，Rust 采集已连接，额度守护的本地 app-server 正在运行。30 个样本覆盖 51.2 秒，含查询开销。未固定前台负载、窗口尺寸、缩放和运行阶段，不能作为严格空闲基准或泄漏证据。

统一按十进制 MB 记数。主指标为每个时点启动器及其后代的 **WorkingSetPrivate 专用工作集之和**。另列 PrivateBytes 专用提交量。后者包含未驻留部分。任务管理器的分组及显示口径可能不同，截图没有提供可复原的 PID 明细。

| 现场进程角色 | 专用工作集 P50 | P95 | 采样最大 | 专用提交 P50 |
| --- | ---: | ---: | ---: | ---: |
| AstraHUD 启动器 `--startup` | 16.75 | 16.75 | 16.75 | 20.12 |
| AstraHUD 主程序 `--background` | 251.84 | 253.02 | 254.82 | 330.32 |
| AstraCaptureRust | 2.19 | 2.23 | 2.27 | 2.88 |
| Astra 拉起的 codex app-server | 23.22 | 23.35 | 23.35 | 31.75 |
| 采集器的 conhost | 0.88 | 0.88 | 0.88 | 1.28 |
| app-server 的 conhost | 0.81 | 0.81 | 0.81 | 1.20 |
| **整组** | **295.69** | **296.81** | **298.66** | **387.51** |

整组先逐帧求和再取分位数，不能直接加各行分位数。只计 Astra 拉起的子进程，排除用户自己打开的 Codex 主客户端。按中位数估算需减少 **265.69 MB，约 89.9%**。单看启动器与守护子进程，两者中位数合计已约 40 MB。即便主程序大幅瘦身，仍须解决这两项的常驻成本。

### 两个最小实验

在 `codex-usage-astra` 环境用 Python 3.11.17、PySide6 Essentials 6.12.1、tiktoken 0.14.0，每组启动 3 个独立的全新解释器，逐次执行。每一步执行 `gc.collect()` 后暂停，由父进程按 PID 读取同一 Windows 计数器。仅使用本地词表和合成字符串，没有读取真实对话。下表为专用工作集。

| 隔离实验 | 起点 P50 | 中间 P50 | 终点 P50 |
| --- | ---: | ---: | ---: |
| 导入 context_mix → 调用 local_encoder() → 编码一段短文本 | 6.57 MB | 77.16 MB | 77.48 MB |
| 空解释器加 gc、sys → 创建 QApplication → 导入 hud_qt、update_panel | 3.90 MB | 16.71 MB | 42.70 MB |

分词器初始化前后的**配对差值中位数约 70.59 MB**。第二组尚未创建浮窗或全局场景，包含界面模块传递导入的后端依赖。它提示仅替换计算函数难以达标，但不能据此断言 Qt 本身需要 42.70 MB。两组均为源码环境的独立实验，不能相加、从安装版直接扣减或当作已经实现的节省量。

## 前后端怎么协作

| 责任方 | 主责范围 | 约束 |
| --- | --- | --- |
| 原对话 · 前端 | [浮窗交互](../hud/hud_qt.py)、[绘制](../hud/qt_painters.py)、[对话框](../hud/qt_dialogs.py)、皮肤、[星空](../hud/global_cosmos.py)、[海洋](../hud/global_ocean.py)、点击穿透和视觉验收 | 保持输入栏统计条、独立胶囊、常驻完整面板及跨主题透明的交互与视觉效果 |
| 新对话 · 后端 | [Rust 工作区](../native/Cargo.toml)、[会话统计](../hud/telemetry.py)、[分词](../hud/context_mix.py)、[测速](../hud/turn_stats.py)、[会话匹配](../hud/message_match.py)、[账号](../hud/accounts.py)、[抽检](../hud/auto_probe.py) | 对照现有实现，独立测性能、正确性、异常恢复和数据隔离。先用合成数据 |
| 共同维护 | [启动器](../hud/desktop.py)、[运行时](../hud/runtime.py)、[视图数据](../hud/hud_model.py)、hud_qt.py 中的 GuardPoller 和上下文开关、[打包](../installer/build.py) | 每次先说明需要改哪些文件和字段，由一边负责落地，另一边等提交后接续。只调整计算实现时保持现有显示字段、单位、缺失值和时序 |

两个对话共享同一工作区。每轮开始先看工作区和暂存区，报出基准提交及准备修改的文件。涉及同一文件、切分支、打包、安装或发布时串行操作。不要直接恢复整棵工作树、批量暂存、清空另一方的修改或提交本机 Skill。交接时给出提交号、变更范围、回放结果和下一步。需要改接口时先写一份旧输入和新旧输出的对照用例。

**关键数据流**　Rust 采集器以逐行 JSON 上报窗口事实，Python 负责会话归属和输入栏定位。SessionTelemetry 读取会话日志，TurnClock 与 ContextMix 生成统计数据，经 runtime 和 hud_model 提供给 Qt。UI 线程不得同步等待大词表加载、长日志解析或进程通信。新结果须核对会话、账号和请求代次，切换后丢弃旧结果。

## 建议推进顺序

1. **复现并拆分内存。** 在可控的测试实例中从冷启动开始，分别记录载入 Qt、进入浮窗、首次显示上下文、关闭上下文、启用守护、打开全局场景、长对话回放和返回空闲后的变化。一次只变一项。先检查 [上下文开关](../hud/hud_qt.py) 的 `_needs_context_mix`、[运行时](../hud/runtime.py) 的 `track_context` 和 [分词器](../hud/context_mix.py) 的 `@lru_cache(maxsize=1)`。停止计数后，已有词表是否释放需要实测。
2. **第一个原型做分词。** 保留原版作为离线对照，先试按需加载、批处理及空闲后释放。比较短寿命隔离进程与 Rust 实现。现有安装版已加载原生 `_tiktoken` 扩展，仅换一层语言调用不保证省内存。Rust 原型应实测词表结构、重复解析和进程通信成本。保留本地 `o200k_base`、`encode_ordinary` 语义及原分类，逐项对账中文、英文、代码、emoji、工具、媒体、压缩和重复事件。只输出计数、耗时与摘要。若只降低空闲内存却抬高峰值或响应时间，单独报告。
3. **压低两个常驻进程的固定开销。** [launch_resident](../hud/desktop.py) 负责启动互斥和崩溃重拉。比较轻量 Rust 启动器与现状，必须验证正常退出、升级替换、崩溃退避、单实例和开机启动。额度侧区分常驻 [GuardPoller](../hud/hud_qt.py) 与短时 [read_account_key](../hud/accounts.py)。用模拟服务比较长连接与按需读取的总成本，记录唤醒、CPU、连接延迟与峰值。不要靠频繁重启 CLI 或关闭守护压低数字。
4. **按实测继续迁移。** 对日志流式解析、索引和缓存做差分剖析，先验证 JSONL、Zstd、半行追加、截断、同名会话、并行工具与中断轮次。迁移前后用相同事件逐轮核对 Token、首包、生成时长、费用和额度。已有 [Rust 采集](../native/astra-capture/src/capture.rs) 及 C# 回退保留，避免引入双份常驻状态。
5. **需要前端协同时明确交接。** 若卸载可选后端后，空壳主进程和必要子进程仍超预算，由前端对话接手 Qt 导入、布局与全屏缓冲测量。列出 [场景缓存](../hud/global_view.py) 中各 QImage 的物理尺寸、份数、生命周期和实际提交量。例如 3840 × 2160 的单张 32 位像素裸数据约 33.18 MB，实际驻留量需测。再评估懒加载副面板、分块缓存或原生轻量宿主。涉及 UI 替换、视觉取舍和新部署方式先交给用户决定。

## 验收与回退

- **目标不缩水。** 建议以整组专用工作集 ≤ 30,000,000 字节为主指标。首轮记录冷启动、稳定空闲、正常活动、峰值和回落时间。逐场景报告 P50、P95、最大值和超限次数。有超限就标注发生阶段，不能只挑最低点宣称达标。短周期峰值另用更高频计数器或性能跟踪复核。
- **建议对照矩阵。** 固定电脑、电源计划、分辨率、DPI、窗口和数据集。先测前台静置 5 分钟，再测连续操作 5 分钟，并在返回空闲后观察 5 分钟。每组至少重复 3 次。覆盖三种视图、全局关闭／星空／海洋、动画、透明、上下文首次打开与重复收放、额度守护、长对话滚动和切换。另做长时观察确认无持续增长。未测的组合明确列出。
- **防止转移成本。** 同报总 CPU 时间、输入响应与首次显示延迟、采集耗时、专用提交和 GPU 占用。保留全部子进程，短时助手补记峰值。不能通过强制裁剪工作集、关动效、少计 Token、遗漏子进程或牺牲账号隔离达标。
- **账号与数据。** 不读取或复制 auth.json 正文，不记录原始对话、UIA 文本、账号标识或令牌。相同账号和工作区保留设置，身份不明或变更时暂停原账号任务。禁止擅自开抽检、发 HELLO 或启动付费请求。测试使用合成日志、模拟 CLI 与隔离资料目录。
- **回退与发布。** 分模块对账，先离线验证再替换热路径。记录可单独回退的提交，保留既有 C# 采集回退。验证通过后按用户指示依次推进本机、Beta、正式版。交接不授权推送、安装、重启、发版或删标签。内测仍只发增量包和签名清单。

## 可重复的只读采样

在 Windows PowerShell 环境执行。用真实运行的安装版，先核对心跳和前后台状态。脚本按父 PID 追踪整棵树，不读取命令行和业务文本。首轮样本数为 30，每轮查询后等待 1 秒，实际间隔还包含查询耗时。扩大样本量时记录总时长。角色以 PID 区分，进程名的 # 序号会变化。进程退出或 PID 复用时重新核实归属，后台助手太短可能漏采。

```powershell
$ErrorActionPreference = 'Stop'
$count = 30
$instance = Get-Content "$env:LOCALAPPDATA/Astra_Take_me_away/instance.json" -Raw -Encoding utf8 | ConvertFrom-Json
$status = Get-Content (Join-Path $instance.data 'widget-status.json') -Raw -Encoding utf8 | ConvertFrom-Json
$main = Get-Process -Id $status.pid
if ($main.Path -ne $instance.exe -or $main.Id -ne $instance.pid) { throw '核对安装记录与当前 PID' }
$hostInfo = Get-CimInstance Win32_Process -Filter "ProcessId=$($main.Id)"
$parent = Get-Process -Id $hostInfo.ParentProcessId -ErrorAction SilentlyContinue
$rootId = if ($parent -and $parent.Path -eq $main.Path -and $parent.StartTime -le $main.StartTime) { $parent.Id } else { $main.Id }
$watch = [Diagnostics.Stopwatch]::StartNew()
$rows = for ($i=0; $i -lt $count; $i++) {
    if ($main.HasExited) { throw '进程已切换，请分段重测' }
    $all = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process
    $ids = @($rootId)
    do {
        $nextIds = @($all | Where-Object { $_.CreatingProcessID -in $ids -and $_.IDProcess -notin $ids -and $_.IDProcess -gt 0 } | ForEach-Object IDProcess)
        $ids += $nextIds
    } while ($nextIds.Count)
    $group = @($all | Where-Object { $_.IDProcess -in $ids })
    if ($main.Id -notin $group.IDProcess -or $rootId -notin $group.IDProcess) { throw '采样不完整' }
    foreach ($p in $group) {
        [pscustomobject]@{Sample=$i;Role="$($p.Name)@$($p.IDProcess)";WS=[long]$p.WorkingSetPrivate;Commit=[long]$p.PrivateBytes}
    }
    [pscustomobject]@{Sample=$i;Role='TOTAL';WS=($group|Measure-Object WorkingSetPrivate -Sum).Sum;Commit=($group|Measure-Object PrivateBytes -Sum).Sum}
    if ($i+1 -lt $count) { Start-Sleep -Milliseconds 1000 }
}
"$($instance.version) main=$($main.Id) backend=$($status.capture_diagnostic.backend) elapsed=$([math]::Round($watch.Elapsed.TotalSeconds,1))s"
$rows | Group-Object Role | ForEach-Object {
    $a = @($_.Group.WS | Sort-Object)
    $b = @($_.Group.Commit | Sort-Object)
    $n = $a.Count
    [pscustomobject]@{Role=$_.Name;N=$n;MinMB=[math]::Round($a[0]/1e6,2);P50MB=[math]::Round($a[[math]::Ceiling(.50*$n)-1]/1e6,2);P95MB=[math]::Round($a[[math]::Ceiling(.95*$n)-1]/1e6,2);MaxMB=[math]::Round($a[-1]/1e6,2);PrivateP50MB=[math]::Round($b[[math]::Ceiling(.50*$n)-1]/1e6,2)}
} | Format-Table -AutoSize
```

查看原始字节是否超限，使用同一 PowerShell 会话中的 `$rows`，避免用四舍五入后的值判定。

```powershell
@($rows | Where-Object { $_.Role -eq 'TOTAL' -and $_.WS -gt 30000000 }).Count
```

### 回归入口

按 [开发手册](../installer/RELEASE.md) 恢复环境。使用 Rust 1.89 与锁定的依赖，Python 使用专用 Conda 环境。下列为后续开发命令，本次交接未重新运行整套回归。

```powershell
cargo fmt --all --manifest-path native/Cargo.toml --check
cargo test --release --locked --manifest-path native/Cargo.toml
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py --group runtime --group telemetry
conda run --no-capture-output -n codex-usage-astra python -s tools/run_tests.py
```

重点用例见 [上下文](../hud/tests/test_context_mix.py)、[日志](../hud/tests/test_telemetry.py)、[测速](../hud/tests/test_turn_stats.py)、[会话匹配](../hud/tests/test_message_match.py)、[账号与抽检](../hud/tests/test_auto_probe.py)、[采集回退](../hud/tests/test_capture_recovery.py)、[主题恢复](../hud/tests/test_scene_restart.py)。安装与升级需按发布手册另做隔离验证。

下一次交付请附一张对照表，按“场景、提交、进程树、样本数、P50、P95、最大值、超限次数、CPU、响应时间、正确性差异、回退方法”填写。第一轮最需要回答的是 **主进程约 252 MB 中，分词、日志和渲染各有多少可释放的常驻内存**。

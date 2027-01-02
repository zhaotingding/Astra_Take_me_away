# Antigravity 接手 Astra Windows 后端与 Rust 内存优化

2027-01-02 更新（接手基线为 2027-01-01 22:16 6G）。**本机已完成 6H（`5be0271`）与 6I（`198738f`）原位升级验证，整组四进程专用工作集在前台常驻（P50 `75.440 MB`、峰值 `77.472 MB`，`180/180` 达标）、600 次高频（P50 `75.010 MB`、`600/600` 达标）及多长会话同时缓存切回且守护尚未发生 20 分钟回落（P50 `78.496 MB`、峰值 `79,687,680` 字节，`35/35` 达标）下均稳定低于 `80,000,000` 字节阶段目标；下一阶段继续向 `60 MB → 30 MB` 长期目标推进。**

## 1. 复测环境

本文记录 6G 至 6I 的阶段性数据。请从 Windows 仓库根目录运行末尾的验证命令，按实际安装收据和当前进程复核版本。历史基线仅用于对照。

## 2. 用户目标和验收口径

- 原始整组约 296 MB，长期目标 30 MB。**本阶段要求整组专用工作集严格小于 80,000,000 字节**。使用十进制 MB。以 Astra 启动器为根，递归计入主进程、Rust 采集器、额度守护及所有临时辅助进程。记录启动和额外进程峰值。另列提交量，不混用含共享页的普通工作集。
- 优先降低主进程与额度守护内存，兼顾 CPU 和响应延迟。有明确实测收益时优先用 Rust。每一步先对照，再独立验证、提交和保留回退路径。不可缩短历史、丢弃请求、关闭守护、降动画帧率或通过人为清空工作集达标。
- 对齐进程年龄、会话、是否生成、已加载历史、主题、缩放和可见性。报告 P50、P95、峰值、低于目标次数、分进程内存及 CPU。CPU 按进程树累计 CPU 秒差除以采样秒数与逻辑处理器数，本机为 16。PID 变化分段统计，不能跨重启相减。
- 分开报告缺少守护、首次读数尚未返回、错误退避、恢复、正常运行及额外任务。不能把辅助进程缺失时的低值当成达标。现有守护每 30 秒读取一次，核对实际读数、重置时间、待执行数量、去重、换号和失败恢复。保留用户现有自动设置，不人为触发付费行为。

## 3. 当前实际成绩

6F 和 6G 都采集了 95 次同一可见活跃会话，6G 前两次尚无首次订阅读数。下表仅列完整进程树且订阅正常的样本，各列独立取中位数。

| 指标 | 6F | 6G |
| --- | ---: | ---: |
| 主进程 MB | 69.448 | 62.071 |
| 守护 CLI MB | 15.843 | 15.360 |
| Rust 采集器 MB | 2.646 | 2.253 |
| Rust 启动器 MB | 0.610 | 0.602 |
| 整组 P50 / P95 / 峰值 MB | 88.637 / 89.084 / 89.141 | 80.990 / 82.428 / 82.555 |
| 整组 CPU | 0.667% | 0.365% |
| 低于 80 MB | 0/95 | 8/93 |

**实际差额不能全部归于代码。** 6F 已开过两个长会话，进程年龄 1887～2254 秒。6G 只加载了当前会话，进程年龄 17～371 秒。6G 守护 12 次不同读数间隔 30.004～31.019 秒，无新错误。启动 32 秒峰值 86.098 MB，含一次五进程样本。随后 600 次高频采样整组 P50 为 82.207 MB，全部超标。

更适合归因的是 13 对独立打包回放。固定相同的两段长会话，每次切换 12 次，13 对工作集增量都下降，配对差值中位数为 −1.397 MB。切换后主进程 61.571 → 60.236 MB。热切换单次 CPU 的分组中位数 22.14 → 27.34 ms，追加五对均为 22.14 ms，仍需关注这一代价。单轮 2200 请求的基础测速边界校验 CPU 0.2695 → 0.0039 ms，该数字不代表整组加速比。

## 4. 已完成的后端工作

| 位置 | 已有实现与应保留的行为 |
| --- | --- |
| [Rust 工作区](../native/README.md) | `astra-capture` 采集、`astra-launcher` 单实例与守护启动、`astra-token` 原生分词和连续事件索引排序、`astra-sky` 星图投影。构建显式保留 `--rust-launcher --rust-token --rust-sky`，Rust 采集默认启用 |
| [运行时](../hud/runtime.py)、[上下文](../hud/context_mix.py)、[目录](../hud/catalog.py) | 会话增量游标、切换与取消、最多八份会话缓存、长标题复用、延后分词、普通与 Zstd 日志兼容 |
| [统计](../hud/telemetry.py)、[测速](../hud/turn_stats.py)、[费用](../hud/costs.py)、[指纹](../hud/astra_watch.py) | 6G 合并逐轮用量和计价记录，保留跨轮插入顺序、缺失与零、超宽整数和迟到补报。活动轮缓存样本，完成后按需恢复，首次有效测速时间与计价时间可不同 |
| [额度守护](../hud/hud_qt.py)、[账号](../hud/accounts.py) | GuardPoller 使用官方 CLI 的 app-server 长连接、显式管道、独立临时日志目录、单个 Tokio 工作线程。保留官方登录与状态库、账号核对、超时和退避 |
| [场景](../hud/skin_scene.py)、[材质](../hud/steam_material.py) | 已做延迟导入、字体回退优化、材质与气泡映射。6F 无绘制任务时释放约 1.286 MB 的静止画布，活动动画保留。已有 416 组像素和点击区域回归 |

6G 通过 839 项回归。3000 轮、5142 个请求、369 条拒绝记录逐项对照 21064 项一致。普通日志与 Zstd 各验证 43194 条原生排序记录和 15017 项结果。隔离测试包 `1.4.43 → 1.4.44` 的安装、升级、原生组件、偏好、重启 Astra 与卸载通过。测试版本号仅用于隔离环境。

## 5. 已解决事项与下一阶段（迈向 30 MB）接续顺序

1. **已查明守护第 20 分钟回落根因并完成 6J 标志位验证。** 在 6G 与 6I 守护上均复现验证：`codex.exe app-server` 启动期并发建立 8 个 `sqlx-sqlite-worker` 连接线程，在第 602 秒与第 1210 秒分两级回收空闲连接至 3 个常驻线程（`[1, 4, 8]`），释放约 2.09 MB 线程栈与 1.7～2.2 MB 连接缓存（合计约 3.8 MB 专用工作集）。隔离回环实测表明 `--disable plugins/apps/memories/shell_snapshot --enable skip_host_skill_discovery` 不减少连接池线程与工作集（`11.731 → 11.956 MB`），故保留现有 `GuardPoller` 稳定参数。注意：若旧实例曾由 Codex MSIX 容器内安装，宿主机非虚拟化注册表 `DisplayVersion` 与 `instance.json` 可能滞后，容器外运行增量包前用 `AstraSetup.exe repair "<InstallDir>" "0"` 对齐即可。
2. **已完成 6H 与 6I 并通过整组 `< 80,000,000` 字节验收。** `AstraToken.dll` 新增 `astra_rollout_*_v1` 在独立 `VirtualAlloc` 页块内完成单遍日志过滤、大字段剥离与 `o200k_base` 延迟分词，结束后整块 `VirtualFree`；配合 `_EventBlock` 零拷贝释放、64 位上下文去重键、目录路径宽字符剥离及 `TurnClock` 快速负等级压缩，双长会话打包切换后主进程降至 `57.512 MB`（较 6G 降 `2.724 MB`），本机前台常驻整组 P50 `75.440 MB`、多长会话切换回落前峰值 `79,687,680` 字节（100% `< 80,000,000` 字节），回落后回至 `75.538 MB`。
3. **下一步（6K）：原生紧凑会话账本（目标整组 `< 72 MB`，8 会话缓存零膨胀）。** 当前两段长会话仍在 Python 内持有约 `3.62 MB` 常驻对象（其中 `_TurnRequests` 请求键与记录约 `1.65 MB`、`TurnClock` 约 `0.55 MB`）。将其迁入 `AstraToken.dll` 的原生紧凑结构并在会话淘汰时直接释放系统页，可进一步压低多会话切换水位 `2～3.5 MB`。
4. **中长期（7A+）：原生轻量浮窗宿主（目标整组 `≤ 30 MB`）。** Python 3.11 + PySide6/Qt6 空载私有工作集约 `47.6 MB`，加上官方守护 CLI（`12.4～15.4 MB`）决定了混合架构的物理下限在 `~60 MB`。将常驻浮窗宿主、采集与统计渲染逐步迁至 Rust Win32/Direct2D/DirectComposition 原生进程（仅在打开设置或指纹详情时按需启动辅助界面），即可从 `~60 MB` 跨越至 `30 MB` 以内。

## 6. 本机证据与回退

下列路径相对后端工作树，位于 Git 忽略目录，换机或新克隆不会带走。保留原始证据，新实验另建目录。脚本内可能固定了旧进程、日志长度、路径或基线，阅读后再复用，尤其不能直接重跑旧安装脚本。

| 路径 | 用途 |
| --- | --- |
| `installer/dist/phase6i/local/work/files.tsv` | **6I 阶段 167 项安装清单**。构建下一版前对照实际程序文件 |
| `installer/dist/phase6i/local/rollback/Astra-restore-6G.exe` | **6I 回退到 6G**，已验证反向清单、长度和 SHA-256，未实际执行 |
| `installer/dist/phase6i/` | `after.json`、`high.jsonl`、`soak.json`、`follow.json`、`post20.json`、`stage.json`、`totals.json`、`pages.log`、`apps.json`、`upgrade.log` 为 6I 本机与打包验收记录 |
| `installer/dist/phase6h/`、`installer/dist/phase6j/` | 6H 13 对打包回放与 416 帧视觉核验（`apps.json`），以及 6J 守护 CLI 标志位隔离对照（`guard_flags.json`） |
| `installer/dist/phase6g/local/work/files.tsv` | 6G 历史 167 项清单与 `before.json`、`after.json`、`guard-watch.jsonl` 对照记录 |
| `installer/dist/phase6f/`、`installer/dist/phase5y/` | 旧回落证据 `transition.json`、`recovery-compare.json`，以及虚拟账号、回环服务和合成数据库实验脚本 |

先读 [项目工作约定](../AGENTS.md)、[项目 Skill](../.agents/skills/astra-hud-maintenance/SKILL.md)、[性能实测全记录](Rust后端性能优化交接.md)、[渐进式路线图](Rust渐进式重构路线图.md)、[安装与验证](../installer/RELEASE.md)。本机使用 Conda 环境 `codex-usage-astra`、Rust 1.89 Windows GNU 工具链。以下为后续开发者的回归入口，安装和回滚走独立隔离验收。

```powershell
conda run --no-capture-output -n codex-usage-astra python -B -s tools/run_tests.py
cargo fmt --all --manifest-path native/Cargo.toml --check
cargo test --release --locked --manifest-path native/Cargo.toml
```

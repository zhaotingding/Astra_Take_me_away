# Windows 窗口采集

在 Windows x64 下使用 Rust 1.89、Cargo 和 Windows 链接工具。GNU 工具链还需要对应的 MinGW 汇编器。仓库根目录下的验证命令如下。

```powershell
cargo fmt --all --manifest-path native/Cargo.toml --check
cargo test --release --locked --manifest-path native/Cargo.toml
cargo build --release --locked --manifest-path native/Cargo.toml
```

自 v1.4.2 正式版起，安装构建默认启用 `--rust-capture`，打包 `AstraCaptureRust.exe`、依赖许可和同包 C# 回退程序 `AstraCapture.exe`。构建失败会直接报错。仅排查兼容性时使用 `--no-rust-capture` 构建纯 C# 采集包。源码直接运行仍使用原采集方式。构建机需要 Rust 工具链，用户端无需安装。

## 运行约定

- [运行时](../hud/runtime.py) 以 `DETACHED_PROCESS` 启动 Rust 采集器，显式重定向标准输入、标准输出和错误流。验收时核对双向管道、关闭输入后退出和进程树，采集器不应再带一个常驻的 `conhost.exe`。C# 和 PowerShell 保留原启动方式。[额度守护](../hud/hud_qt.py) 也通过显式管道独立运行，整组统计仍须纳入实际出现的全部后代。
- 父进程传入自身 PID，标准输入只发 `basic` 或 `deep`，可附加 `composer` 和 `progress`。前缀 `now` 会唤醒采集器。标准输入关闭时退出。
- 标准输出每行一帧 UTF-8 JSON。帧包含对话标题，深度查询还可能包含可见文字。不要将原始帧保存到日志。诊断时只比较字段、数量、耗时与错误类别。
- Windows 事件线程只负责唤醒。前台切换、最小化、目标窗口移动和标题变化共用容量为一的队列。独立 MTA 负责 UI Automation。无事件时仍周期核对状态，补偿遗漏的事件。
- 文档、输入栏和回复区域按窗口和进程隔离。复用期间仍检查文档可见性、标题、尺寸以及输入栏同排控件，避免覆盖新增按钮。窗口消失、最小化、控件失效或标题变化后重新定位。
- 安装版启动失败、退出、输出格式错误、连续三次 UIA 整帧失败或看门狗回收后，本次运行切至同包 C#。正常最小化和找不到目标窗口不会触发降级。查看 `widget-status.json` 的 `capture_diagnostic.backend`，`rust` 和 `bundled` 分别代表两种实现。

对比时保持同一窗口、页面和模式，分开统计首帧与热采集。Rust 会主动发帧，避免将管道内已有的帧误算为一次请求的耗时。采集耗时不能直接换算成 Codex 帧率。

## Rust 登录启动器（Windows x64）

[astra-launcher](astra-launcher/src/main.rs) 使用自己的 Cargo 工作区和锁文件，采集器构建不会带上它。它只接受 `--startup`，只启动自身目录下的 `AstraHUD.exe --background`。单独构建时默认使用实验 ID `Astra_Take_me_away-LauncherLab`，用下方驱动在临时目录验证。通过[打包器](../installer/RELEASE.md#构建)选择 `--rust-launcher` 后，编译时绑定当前应用 ID，沿用 [desktop.py](../hud/desktop.py) 的启动互斥锁和退出协议。不要将独立实验产物直接拷入安装目录。

```powershell
$m = 'native/astra-launcher/Cargo.toml'
cargo fmt --manifest-path $m --check
cargo test --release --locked --manifest-path $m
cargo build --release --locked --manifest-path $m --bins --examples
conda run --no-capture-output -n codex-usage-astra python -B -s tools/benchmark_launcher.py --runs 12 --stable
```

[对照驱动](../tools/benchmark_launcher.py)从默认 target 目录取两个二进制文件，给测试进程单独设置 LOCALAPPDATA。它交替启动源码 Python 监督逻辑和 Rust 原型，均运行[模拟 HUD](astra-launcher/examples/mock_hud.rs)。启动耗时截至模拟回执可读，每轮就绪后测 20 次专用工作集、提交量和 CPU 时间。先确定功能检查通过，再对比 JSON 中的各轮结果。要求系统支持 PROCESS_MEMORY_COUNTERS_EX2。可省略 `--stable` 跳过额外约 68 秒的实钟退避重置测试。

跨语言互斥和退出测试调用原 Python 退出路径，模拟 HUD 负责确认请求。安装、升级和异常回滚另见[隔离验收](../installer/RELEASE.md#本地回归)。Windows 真实登录自启动需另验。

## Windows 上下文分词

[astra-token](astra-token/src/lib.rs) 实现固定 o200k_base 的普通文本编码与计数。构建时由 [build_table.py](astra-token/build_table.py) 验证本地词表摘要，生成只读查找表。[build.rs](astra-token/build.rs) 展开 Unicode 类别。DLL 不联网，也不创建子进程。分词时调用方先校验本地原始词表。DLL 缺失、无法加载或自检失败时仍可使用原版 tiktoken。缺失或损坏原始词表时沿用分项不可用的逻辑。

同一 DLL 的 [事件排序接口](astra-token/src/events.rs) 与 [原生日志提纯接口](astra-token/src/rollout.rs) 独立处理 [长日志索引与延迟上下文分词](../hud/telemetry.py)。`astra_order_v1` 在调用方独占的连续字节区原位排序，每条 `<dqQII` 记录占 32 字节，依次保存时间、序号、原始顺序、块内起止位置。时间缺失用 NaN 标记，按 0 排序，读出时还原缺失。相同键保留跨分段的读入顺序。`astra_rollout_*_v1` 在独立 `VirtualAlloc` 页块内单遍过滤无关事件、剥离工具输出与压缩历史大字段并按固定词表完成上下文分项计数，结束后立即整块归还系统，避免临时 JSON 字符串碎片化 Python 小对象池。短追加、调试桩、旧 DLL 或没有原生库时沿用 Python 原路径。非整数及超出有符号 64 位的序号不截断，使用原比较规则。修改布局时同步检查 Python、Rust 及安装包回环用例。

使用已有项目 Conda 环境，在仓库根目录依次运行以下命令。工具链与采集器相同。测试时使用独立 target 目录，避免 Windows 在 DLL 正被加载时覆盖该文件。

```powershell
$m = 'native/astra-token/Cargo.toml'
$target = 'native/target'
cargo fmt --manifest-path $m --check
conda run --no-capture-output -n codex-usage-astra cargo test --release --locked --manifest-path $m --target-dir $target
conda run --no-capture-output -n codex-usage-astra cargo build --release --locked --manifest-path $m --target-dir $target
conda run --no-capture-output -n codex-usage-astra python -s tools/check_native_encoder.py native/target/release/astra_token.dll
```

[差分工具](../tools/check_native_encoder.py) 直接比较普通文本 Token 序列与计数，覆盖本地词表、随机组合、Unicode 和长重复片段。更新 tiktoken、词表或 Unicode 分类依赖时需重新对账。实测同时记录总工作集和专用工作集，以纳入 DLL 文件映射页的影响。

## Windows 离线星图投影

[astra-sky](astra-sky/src/lib.rs) 批量投影双精度恒星向量。星图轴向、星等阈值、视野、连线顺序和 Qt 绘图沿用 [sky_atlas.py](../hud/sky_atlas.py) 与 [global_cosmos.py](../hud/global_cosmos.py)。每次调用分别分配可见星点与连线节点的输出空间。节点可能在屏幕外，不能直接从可见星点推导。

```powershell
$m = 'native/astra-sky/Cargo.toml'
cargo fmt --manifest-path $m --check
cargo test --locked --release --manifest-path $m --target-dir native/target
cargo build --locked --release --manifest-path $m --target-dir native/target
conda run --no-capture-output -n codex-usage-astra python -B -s tools/check_native_sky.py native/target/release/astra_sky.dll
```

[差分工具](../tools/check_native_sky.py) 从仓库现有星表生成临时二进制表，核对逐行数据、不同时间和观察位置的星点、星座线段与完整图像。使用 [构建选项](../installer/RELEASE.md#本地回归) `--rust-sky`。DLL 缺失时在紧凑表上用 Python 投影。数据表缺失、损坏、版本不同或与源星表不匹配时用原始 gzip 数据。关闭星空释放缓存，临时失焦保留。

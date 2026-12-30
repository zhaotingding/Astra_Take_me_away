# Windows 窗口采集

在 Windows x64 下使用 Rust 1.89、Cargo 和 Windows 链接工具。GNU 工具链还需要对应的 MinGW 汇编器。仓库根目录下的验证命令如下。

```powershell
cargo fmt --all --manifest-path native/Cargo.toml --check
cargo test --release --locked --manifest-path native/Cargo.toml
cargo build --release --locked --manifest-path native/Cargo.toml
```

自 v1.4.2 正式版起，安装构建默认启用 `--rust-capture`，打包 `AstraCaptureRust.exe`、依赖许可和同包 C# 回退程序 `AstraCapture.exe`。构建失败会直接报错。仅排查兼容性时使用 `--no-rust-capture` 构建纯 C# 采集包。源码直接运行仍使用原采集方式。构建机需要 Rust 工具链，用户端无需安装。

## 运行约定

- 父进程传入自身 PID，标准输入只发 `basic` 或 `deep`，可附加 `composer` 和 `progress`。前缀 `now` 会唤醒采集器。标准输入关闭时退出。
- 标准输出每行一帧 UTF-8 JSON。帧包含对话标题，深度查询还可能包含可见文字。不要将原始帧保存到日志。诊断时只比较字段、数量、耗时与错误类别。
- Windows 事件线程只负责唤醒。前台切换、最小化、目标窗口移动和标题变化共用容量为一的队列。独立 MTA 负责 UI Automation。无事件时仍周期核对状态，补偿遗漏的事件。
- 文档、输入栏和回复区域按窗口和进程隔离。复用期间仍检查文档可见性、标题、尺寸以及输入栏同排控件，避免覆盖新增按钮。窗口消失、最小化、控件失效或标题变化后重新定位。
- 安装版启动失败、退出、输出格式错误、连续三次 UIA 整帧失败或看门狗回收后，本次运行切至同包 C#。正常最小化和找不到目标窗口不会触发降级。查看 `widget-status.json` 的 `capture_diagnostic.backend`，`rust` 和 `bundled` 分别代表两种实现。

对比时保持同一窗口、页面和模式，分开统计首帧与热采集。Rust 会主动发帧，避免将管道内已有的帧误算为一次请求的耗时。采集耗时不能直接换算成 Codex 帧率。

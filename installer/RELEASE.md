# Astra_Take_me_away 发布手册

## 使用边界

稳定频道固定为 `zhaotingding/Astra_Take_me_away` 的 Windows x64 公开 GitHub Releases，跟随 GitHub 的 Latest 标记。检查地址为 `https://github.com/zhaotingding/Astra_Take_me_away/releases/latest/download/astra-windows-x64.json`。只接受同仓库、内置公钥签署的更高三段数字版本。安装包路径由本机按版本与文件名拼接。没有公开发布时检查会提示未发布或不可用。

## 构建

1. 在 Windows x64 上按[项目首页](../README.md)准备 Conda 环境、词表、Dubias 与 Node.js 24.11.1。安装 Unicode NSIS 3 并把 `makensis.exe` 放入 PATH 或用 `$env:MAKENSIS` 指定绝对路径。首次构建会下载并校验缺少的 Node 和 Qt 许可文本。原有环境运行 `conda env update -n codex-usage-astra -f environment.yml`。
2. 维护者签名密钥由本机 Windows 当前用户 DPAPI 保护，位置为 `%USERPROFILE%\.astra-publisher\release.dpapi`。不要上传、提交或发送该文件。公钥固化在 [release.py](../hud/release.py)。原发行版必须一直使用相同私钥。更换账户或重装系统前须另行做好可恢复的密钥迁移，仅复制 DPAPI 文件不足以换机。丢失签名能力后，旧客户端不能自动信任新公钥。独立分叉应先改仓库、应用标识与更新频道，再运行 `python installer/publisher.py` 生成自己的本机密钥并替换公钥。
3. 每次发布同步修改 [release.py](../hud/release.py)、[plugin.json](../hud/plugin.json)、[兼容清单](../hud/.codex-plugin/plugin.json) 的版本及 README。运行单测和本地打包。打包脚本校验两个清单与公钥，构建不会联网发布。

```powershell
conda run --no-capture-output -n codex-usage-astra python -m unittest discover -s hud/tests -q
conda run --no-capture-output -n codex-usage-astra python installer/build.py
```

产物位于 `installer/dist/stable/<版本>/`。只发布同一次构建得到的 EXE 和 JSON，勿上传 work、测试版、密钥或资料目录。JSON 内的 Ed25519 签名覆盖版本、仓库、文件名、大小和 SHA-256。当前 EXE 未做 Windows Authenticode 签名。若以后引入代码签名，需在计算最终 EXE 摘要和签署清单前完成。公开分发前复核第三方组件授权、源码提供及告知要求，见[组件说明](THIRD-PARTY.md)。

## 本地回归

在无旧测试安装和测试资料的干净环境执行。测试版使用独立安装 ID、资料目录与签名密钥，测试服务仅监听本机 49261 端口。自动测试保留升级后的测试安装供检查目录选择、迁移和卸载。请用 Windows「已安装的应用」中的 `Astra_Take_me_away-Test` 卸载，确认保留测试主题。正式包不包含界面测试驱动。

```powershell
conda run --no-capture-output -n codex-usage-astra python installer/build.py --test-version 0.9.9
conda run --no-capture-output -n codex-usage-astra python installer/build.py --test-version 1.0.0
conda run --no-capture-output -n codex-usage-astra python installer/test_upgrade.py
```

## 获准后发布

在准备好公开源代码、核实提交历史和发布权限后，从对应版本提交创建 Release 草稿。例如 v1.0.0 使用标签 `v1.0.0`，上传 `Astra_Take_me_away-1.0.0-windows-x64.exe` 和 `astra-windows-x64.json`。校验两项附件，发布为正式版本并设为 Latest。后续版本沿用相同 JSON 名称，EXE 名称和标签换成新版本号。已发布的标签和附件保持不变。发布后在旧版上实测公开链接、蓝点、更新重启与资料保留。

下载或校验失败时可以在版本窗口重试。安装未完成时先检查占用、磁盘及安装目录。若程序已退出，优先重新启动原程序，必要时用可信安装包手动恢复。勿通过清空资料目录解决安装问题。

---
name: astra-hud-maintenance
description: 在本仓库维护 Token 测速与模型指纹浮窗、处理个人协作分支、恢复检测依赖、核对部署差异、构建与发布升级或按用户要求合入作者更新时使用。
---

# 一体化浮窗维护

## 方案与边界

2026-12-21，用户明确选择保留方案 1。模型指纹入口继续嵌在 Token 测速面板里，详情与测速共用一个 Qt 进程。二次开发基于本地增强版。只有用户明确要求接收作者更新时才比较并整合指定版本，不自动拉取、跟版、重置或把启动器切回作者版本。保留项目独立于安装目录的源码和本地 Git 历史。用户对向外发布、推送和合并的授权分别处理。

## 个人开发与文档

按 [AGENTS.md](../../../AGENTS.md) 核对分支归属与评审要求。2026-12-21 已核实 GitHub 默认分支为 `main`。维护者在 `zhaoting.ding` 上连续迭代，不为小改动新开工作树或分支。通常通过 PR 交开发团队审批，单次直推许可不沿用。维护者要求不拦截自己的推送，勿在其工作副本安装防误推钩子或自动改 GitHub 设置。

根 README 同页维护中文和英文入口，详细操作只在随安装包分发的[使用说明](../../../使用说明.md)维护。

## 查清来源再整合

- 原版 0.20.0 的来源按历史提交追溯。[市场包快照](https://github.com/zhaotingding/Astra_Take_me_away/commit/7476e5551f031f5e93748f2ddfb51912f54859bd) 为 `7476e55`，[安装缓存快照](https://github.com/zhaotingding/Astra_Take_me_away/commit/21bdd5a6e750bfee7a7c50e15bd42a3687ffb967) 为 `21bdd5a`。二者同版本，但有六个运行文件和两个测试文件不同。都不代表已核实的作者远程提交。
- 初始增强版 `0.20.0+astra.4` 沿用缓存版的改动。用 `git diff 7476e55 21bdd5a -- hud` 比较原版快照，用 `git diff 21bdd5a...HEAD -- hud` 识别增强侧变化。合入作者版本前特别留意窗口可见性、定位、目录匹配和对应测试。
- 获得指定版本时先核实来源和共同基线。在独立分支导入干净的作者源码，在任务分支比较三方差异。不要直接复制作者目录覆盖工作树。找不到共同版本时先核实，不能用版本号相同推断文件相同。遵守[项目协作约定](../../../AGENTS.md)，不自动更新正在运行的副本。
- 旧脚本版在 `%LOCALAPPDATA%\CodexUsagePixelMeter\astra-watch`。独立安装版通过 `stop.request` 暂停这套启动器并沿用原资料。旧的 supervisor-state.json 会停在旧版，不代表它还在运行。核对新版本时检查已安装应用、`%LOCALAPPDATA%\Astra_Take_me_away\instance.json`、进程路径和实际资料目录的 widget-status.json。普通 Git 切换不会改变部署。

## 独立发布与更新

GitHub 仓库 `Astra_Take_me_away` 独立发布，按[发布手册](../../../installer/RELEASE.md)维护版本、签名及附件，不上传私钥或测试版。自动抽检新装默认关闭，随机概率默认 20%。

2026-12-21 实测 v1.0.5 重启读回同一登录的 4 条抽检摘要，上限 30 条。灯色比较当前对话最近独立抽检的首选与目标，绿一致、红不同、黄可重试。日志核对和粘贴计分不点灯。见[使用说明](../../../使用说明.md#自动抽检)。

同日使用独立回环频道和两套真实安装包验证 0.9.9 → 1.0.0，含错误签名、下载 503、摘要不符、重启读回、卸载保留设置。该结果不覆盖公开 GitHub 下载。Windows 打包宿主可能重定向 LocalAppData，实例通信和 Meter 需按同一个 resolve 后的 home 创建互斥量。

## 开发验证

- 安装版从 [desktop.py](../../../hud/desktop.py) 启动。测速与对话绑定见 [widget.py](../../../hud/widget.py) 和 [telemetry.py](../../../hud/telemetry.py)，计时与上下文见 [turn_stats.py](../../../hud/turn_stats.py) 和 [context_mix.py](../../../hud/context_mix.py)。
- 浮窗与模型面板见 [hud_qt.py](../../../hud/hud_qt.py) 和 [astra_panel.py](../../../hud/astra_panel.py)。逐轮核对、抽检调度、数字计分分别见 [astra_watch.py](../../../hud/astra_watch.py)、[auto_probe.py](../../../hud/auto_probe.py)、[dubias_local.py](../../../hud/dubias_local.py)。

按[开发环境与验证](../../../installer/RELEASE.md#开发环境与验证)恢复锁定依赖。Dubias 的 Codex 适配是独立补丁。2026-12-21 实测桌面专用配置键会使原 CLI 严格检查失败，抽测进程单独使用 `--ignore-user-config`，保留严格检查、只读沙箱、禁用网页搜索和显式模型档位。不要改全局配置来消除此错误。

先验证日志归属、空白期、改路、窗口打开与单样本排名。被动监测不能自动产生收费请求。数字指纹是库内候选排序，设置与用量字段不能证明服务端的实际模型或算力。真实三请求抽测需要用户授权。

v1.0.1 自动抽检按会话和轮次匹配 `turn_context`，手动抽测使用当前对话最近记录的档位。2026-12-21 实际日志回放验证 High，单样本特征拒绝用离线数据复现。只对 `not_model` 进行可选补抽，默认 0 次，最多 2 次，禁止在 CLI 层重复重试。

额度 UI 按[使用说明](../../../使用说明.md#额度与重置)验收。2026-12-21 用模拟 Plus 快照核对上排 5 格、下排 7 格（横条内线 4、6 道），本机 Pro 仅有 7 天。v1.0.3 颜色按剩余额度与剩余时间的百分点差判断，±10 都是黄色。快照时间取有效读数的记录时间。标题只显示 Astra-Take-me-away，常驻估算说明移入费用明细。
